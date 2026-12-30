"""文件树领域服务：扫描 / 签名 / 过滤 / 扁平化 / 路径收集（纯逻辑，无 UI）。

从 views/sidebar.py 迁出：侧边栏文件面板原先同时承载 UI 与文件系统逻辑，
使搜索浮层与测试需要反向依赖视图模块的私有函数。图标映射与文件类型判断
属于「文件树如何被描述」，一并置于此。

对外接口：scan_files / tree_signature / watch_fs_changes / poll_fs_changes /
filter_tree / flatten_tree / collect_text_paths / file_icon / file_row_icon_data /
FILE_ICON_MAP。

外部变化监测两条路径：`watch_fs_changes`（事件驱动，watchdog 原生通知，
空闲零开销）优先；watchdog 不可用时自动回退 `poll_fs_changes`（低频轮询）。
"""

import asyncio
import contextlib
import logging
import os
from collections.abc import Callable

import ui

from cs_text_editor.services import shortcut
from cs_text_editor.utils import text_formats

log = logging.getLogger(__name__)

MAX_DEPTH = 8  # 扫描最大深度（VSCode 风格全类型扫描，8 层覆盖典型项目结构）
MAX_FILES = 5000  # 单次扫描文件数上限保护（防止 node_modules 拖慢 UI）
WATCH_INTERVAL = 2.0  # 回退轮询间隔（秒）：事件监测不可用时的兜底
FS_EVENT_DEBOUNCE = 0.3  # 文件事件合并窗口（秒）：编辑器自身保存/批处理会产生事件风暴
# 自愈重算间隔（秒）：事件驱动下的一次「全树签名重算」只用于兜住平台漏事件，
# 必须远大于事件延迟（否则等于把 2s 轮询原样装回来）。60s 一次 ≈ 空闲零开销，
# 又能在事件真的丢失时于 1 分钟内自愈。
FS_RECONCILE_INTERVAL = 60.0

# 忽略目录名（scan_files 与事件监测共用同一份来源，避免两处漂移）。
# 只忽略版本库元数据与依赖/缓存目录：以 `.` 开头的普通隐藏项（.github / .vscode /
# .env / .gitignore 等）必须照常显示在文件树里（VSCode 资源管理器同口径：默认
# 只排除 .git，不按「点开头」一刀切隐藏）。
IGNORED_DIR_NAMES = frozenset({"__pycache__", "node_modules", ".git"})


def is_ignored_name(name: str) -> bool:
    """忽略的目录名：既不进文件树，也不触发事件驱动重扫。

    不再按 `.` 前缀过滤——隐藏文件 / 文件夹与普通项一样可见可操作；
    仅排除 ``IGNORED_DIR_NAMES`` 里的版本库元数据与依赖/缓存目录。
    """
    return name in IGNORED_DIR_NAMES


FILE_ICON_MAP: dict[str, str] = {
    # Markdown 文档
    ".md": ui.Icons.DESCRIPTION,
    ".markdown": ui.Icons.DESCRIPTION,
    # 图片
    ".png": ui.Icons.IMAGE,
    ".jpg": ui.Icons.IMAGE,
    ".jpeg": ui.Icons.IMAGE,
    ".gif": ui.Icons.IMAGE,
    ".svg": ui.Icons.IMAGE,
    ".webp": ui.Icons.IMAGE,
    ".bmp": ui.Icons.IMAGE,
    ".ico": ui.Icons.IMAGE,
    # 代码 / 配置
    ".py": ui.Icons.CODE,
    ".json": ui.Icons.CODE,
    ".yaml": ui.Icons.CODE,
    ".yml": ui.Icons.CODE,
    ".toml": ui.Icons.CODE,
    ".ini": ui.Icons.CODE,
    ".cfg": ui.Icons.CODE,
    ".js": ui.Icons.JAVASCRIPT,
    ".ts": ui.Icons.JAVASCRIPT,
    ".html": ui.Icons.HTML,
    ".css": ui.Icons.CSS,
    ".txt": ui.Icons.INSERT_DRIVE_FILE_OUTLINED,
    # 文档
    ".pdf": ui.Icons.PICTURE_AS_PDF,
    ".doc": ui.Icons.INSERT_DRIVE_FILE_OUTLINED,
    ".docx": ui.Icons.INSERT_DRIVE_FILE_OUTLINED,
    # 压缩包
    ".zip": ui.Icons.FOLDER_ZIP,
    ".tar": ui.Icons.FOLDER_ZIP,
    ".gz": ui.Icons.FOLDER_ZIP,
    ".7z": ui.Icons.FOLDER_ZIP,
    ".rar": ui.Icons.FOLDER_ZIP,
    # 音视频
    ".mp3": ui.Icons.MUSIC_NOTE,
    ".wav": ui.Icons.MUSIC_NOTE,
    ".flac": ui.Icons.MUSIC_NOTE,
    ".mp4": ui.Icons.MOVIE,
    ".mov": ui.Icons.MOVIE,
    ".avi": ui.Icons.MOVIE,
    # Windows 快捷方式：一律 SHORTCUT 主图标（与 .md 的 DESCRIPTION 在形状上区分），
    # 指向 .md 的快捷方式在行渲染处改用 link 主题色（见 file_row_icon_data）
    ".lnk": ui.Icons.SHORTCUT,
}


def file_icon(name: str, c) -> tuple[str, str]:
    """按文件扩展名返回 (图标名, 颜色)。

    .md/.markdown 用 c.link 主题色标出「一等文档类型」（行结构 + 所见即所得）。
    其余类型统一 c.muted：编辑器现在也能打开 .py/.txt 等纯文本文件，但那样几乎
    每个文件都算「可编辑」，全用主题色会让颜色失去区分度（色彩过载）。
    未知扩展名兜底 INSERT_DRIVE_FILE_OUTLINED。扩展名匹配大小写不敏感。
    .lnk 快捷方式用 SHORTCUT 图标，与 .md 的 DESCRIPTION 文档图标在形状上区分。
    """
    lower = name.lower()
    _, ext = os.path.splitext(lower)
    icon = FILE_ICON_MAP.get(ext, ui.Icons.INSERT_DRIVE_FILE_OUTLINED)
    color = c.link if text_formats.is_markdown_path(lower) else c.muted
    return icon, color


def file_row_icon_data(
    name: str, abspath: str | None, c
) -> tuple[str, str, str | None]:
    """按文件扩展名返回 (图标名, 颜色, tooltip)。

    与 file_icon 的区别：.lnk 一律用 SHORTCUT 主图标（不随目标类型变化），
    确保链接与文档在图标形状上一眼可分；指向可编辑文本（.md / .txt / .py …）
    的快捷方式用 c.link 主题色提示「可在编辑器中打开」，tooltip 显示目标路径
    （资源管理器直觉）。其余文件直接委托 file_icon，tooltip 为 None。
    """
    if abspath and shortcut.is_shortcut(name):
        lnk_target = shortcut.resolve_text_target(abspath)
        icon = ui.Icons.SHORTCUT
        color = c.link if lnk_target is not None else c.muted
        tooltip = f"→ {lnk_target}" if lnk_target is not None else None
        return icon, color, tooltip
    icon, color = file_icon(name, c)
    return icon, color, None


# ---- 数据派生 ----


def scan_files(
    root: str,
    max_depth: int = MAX_DEPTH,
    max_files: int = MAX_FILES,
) -> list:
    """递归扫描 root 下的全类型文件，返回嵌套结构（VSCode 风格资源管理器）。

    元素格式：
      ("dir", name, children_list)
      ("file", name, abs_path)
    目录在前、字母序排序；跳过 IGNORED_DIR_NAMES 中的忽略目录。失败时返回 []。

    与旧 _scan_markdown_files 的差异：
    - 收录所有类型文件（不再按 Markdown 扩展名过滤），让用户看到图片/代码等资源
    - 保留空目录（VSCode 显示空目录，移除旧 `if children:` 过滤）
    - max_files 上限保护：闭包计数器超限即停止追加，防止 node_modules 等巨型目录拖慢 UI
    """
    if not root or not os.path.isdir(root):
        return []
    counter = [0]  # 闭包计数器，跨递归层累计

    def _walk(dir_path: str, depth: int) -> list:
        if depth > max_depth or counter[0] >= max_files:
            return []
        try:
            entries = sorted(
                os.scandir(dir_path),
                key=lambda e: (not e.is_dir(), e.name.lower()),
            )
        except OSError:
            return []
        result: list = []
        for entry in entries:
            if counter[0] >= max_files:
                break
            if is_ignored_name(entry.name):
                continue
            if entry.is_dir():
                children = _walk(entry.path, depth + 1)
                # 空目录也保留（VSCode 显示空目录），不再过滤 children 为空的目录
                result.append(("dir", entry.name, children))
            elif entry.is_file():
                result.append(("file", entry.name, entry.path))
                counter[0] += 1
        return result

    return _walk(root, 0)


def tree_signature(tree: list) -> str:
    """文件树内容签名：递归拼接「目录相对路径 + 文件绝对路径」。

    目录节点仅存 name（scan_files 格式），walk 时按「父/子」累积相对路径；
    文件节点用绝对路径。签名与树内容一一对应，供轮询 watcher 做变更比较。
    返回 str（而非 list/tuple）：ft.Ref 内部用 weakref 存值，内置容器不可弱引用。
    """
    parts: list[str] = []

    def _walk(node, dir_path: str):
        if node[0] == "file":
            parts.append("f:" + node[2])
        else:
            d = dir_path + "/" + node[1]
            parts.append("d:" + d)
            for child in node[2]:
                _walk(child, d)

    for n in tree:
        _walk(n, "")
    return "\n".join(parts)


async def poll_fs_changes(
    root_dir: str,
    interval: float,
    base_holder,
    on_change: Callable[[], None],
    should_stop: Callable[[], bool] | None = None,
) -> None:
    """轮询监测 root_dir 文件树变化，变化时调用 on_change()（模块级便于单测）。

    覆盖外部程序对文件夹的创建/删除/重命名（文件内容修改不影响树结构，不触发）。
    每轮在后台线程重扫（与 scan_files 同源同限：深度/数量/忽略目录一致），
    签名 != base_holder.current 时更新基准并上报（天然按 interval 节流）。

    base_holder.current 为 None 时先做一次基准扫描；调用方在应用内文件操作
    触发重扫后把最新签名写入 base_holder，避免轮询对同一变更重复上报。
    should_stop() 返回 True 时退出（任务 cancel 的兜底，防目录切换后旧轮询残留）。
    """
    if base_holder.current is None:
        base_holder.current = tree_signature(
            await asyncio.to_thread(scan_files, root_dir)
        )
    while True:
        await asyncio.sleep(interval)
        if should_stop is not None and should_stop():
            return
        sig = tree_signature(await asyncio.to_thread(scan_files, root_dir))
        if sig != base_holder.current:
            base_holder.current = sig
            on_change()


def _watchdog_modules():
    """取 watchdog 的 (Observer, FileSystemEventHandler)；不可用时返回 None。

    提成函数只为可测：测试可 monkeypatch 本函数模拟「未安装 watchdog」的
    回退路径。现在是惰性导入——首次监视文件夹时才扛 watchdog。
    """
    try:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer
    except Exception:  # ImportError / 平台不支持
        return None
    return Observer, FileSystemEventHandler


def _event_touches_tree(event) -> bool:
    """该事件是否能改变文件树结构（内容修改不算）。

    - 目录事件：created / deleted / moved（moved = 删除+创建）
    - 文件事件：created / deleted / moved
    - 内容修改（modified / closed / opened）不改变树，丢弃，避免编辑器保存时
      自身产生的写盘事件引起无意义重扫。
    """
    if getattr(event, "is_directory", False) and event.event_type == "modified":
        return False
    return event.event_type in ("created", "deleted", "moved")


async def watch_fs_changes(
    root_dir: str,
    base_holder,
    on_change: Callable[[], None],
    *,
    debounce: float = FS_EVENT_DEBOUNCE,
    reconcile_interval: float = FS_RECONCILE_INTERVAL,
    fallback_interval: float = WATCH_INTERVAL,
    should_stop: Callable[[], bool] | None = None,
) -> None:
    """监测 root_dir 文件树变化：**事件驱动优先**，watchdog 不可用时回退轮询。

    为什么不用轮询：``poll_fs_changes`` 每 2 秒把整棵树重扫一遍（只为算签名），
    即使没任何变化也持续占 CPU/IO，大目录或网络盘上尤其明显。watchdog 走
    OS 原生通知（ReadDirectoryChangesW / inotify / FSEvents），空闲时**零开销**，
    外部新建/删除/重命名**毫秒级**就能响应（原轮询最坏延迟 2s）。

    语义与 ``poll_fs_changes`` 保持一致（多个回归测试共用同一套断言）：
    - 只在**树结构**变化时上报（内容修改不触发）；
    - ``base_holder.current`` 为基准签名，应用内自行重扫后写回，不重复上报；
    - ``should_stop()`` 为 True 时退出（目录切换 / 卸载时旧任务自行收尾）。

    事件风暴合并：编辑器自身保存、批量重命名会产生连续事件，先按 ``debounce``
    静默窗口合并，再重算一次签名决定是否真的上报（不做「事件越多重扫越多」）。

    额外保底：即使事件丢失，每 ``reconcile_interval``（默认 60s）也重算一次签名——
    这是「自愈」而不是「轮询」：60s 一次全树扫描 ≈ 空闲零开销，又能兜住平台漏事件。
    ``fallback_interval`` 只用于 watchdog 不可用时的降级轮询（保持旧语义）。
    """
    mods = _watchdog_modules()
    if mods is None:
        # 未安装 watchdog / 平台不支持 → 回退到既有轮询实现（行为不变）
        log.info("文件树监测：watchdog 不可用，回退轮询 root=%s interval=%.1fs",
                 root_dir, fallback_interval)
        await poll_fs_changes(root_dir, fallback_interval, base_holder, on_change, should_stop)
        return
    Observer, FileSystemEventHandler = mods
    loop = asyncio.get_running_loop()
    events: asyncio.Queue = asyncio.Queue()

    class _Handler(FileSystemEventHandler):
        """把原生事件桥接回事件循环（handler 运行在 watchdog 工作线程）。"""

        def on_any_event(self, event):
            if not _event_touches_tree(event):
                return
            src = getattr(event, "src_path", "") or ""
            # 忽略常见大目录 / 版本库元数据（与 scan_files 同一份规则）
            try:
                rel = os.path.relpath(src, root_dir)
            except ValueError:
                return
            if rel.startswith(".."):
                return
            if any(is_ignored_name(part) for part in rel.replace("\\", "/").split("/") if part):
                return
            # 事件循环已关闭（应用退出 / 目录切换竞态）时丢弃这一笔即可：
            # watchdog 线程不能因为投递失败而抛栈。
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(events.put_nowait, event)

    def _baseline() -> None:
        if base_holder.current is None:
            base_holder.current = tree_signature(scan_files(root_dir))

    async def _rescan_if_changed() -> None:
        sig = tree_signature(await asyncio.to_thread(scan_files, root_dir))
        if sig != base_holder.current:
            base_holder.current = sig
            on_change()

    # 基准就绪后才开始观察：否则首次挂载会把「当前已有内容」误判为新增
    await asyncio.to_thread(_baseline)
    observer = Observer()
    try:
        observer.schedule(_Handler(), root_dir, recursive=True)
        observer.start()
    except Exception:
        # 监视失败（权限 / 路径被删 / 平台限制）→ 优雅退化为轮询
        log.warning("文件树监测：watchdog 启动失败，降级轮询 root=%s", root_dir, exc_info=True)
        with contextlib.suppress(Exception):
            observer.stop()
        await poll_fs_changes(root_dir, fallback_interval, base_holder, on_change, should_stop)
        return

    try:
        while True:
            if should_stop is not None and should_stop():
                return
            try:
                await asyncio.wait_for(events.get(), timeout=reconcile_interval)
            except TimeoutError:
                # 自愈重算（60s 一次）：漏事件 / 平台事件丢失时不至于永久失同步，
                # 同时兼作 should_stop 的心跳检查点。
                await _rescan_if_changed()
                continue
            # 事件风暴合并：静默 debounce 秒内的后续事件一并吃掉
            while True:
                try:
                    await asyncio.wait_for(events.get(), timeout=debounce)
                except TimeoutError:
                    break
            await _rescan_if_changed()
    finally:
        # observer 是独立线程：不 stop 会在目录切换后留下监听线程（句柄泄漏）
        with contextlib.suppress(Exception):
            observer.stop()
        with contextlib.suppress(Exception):
            await asyncio.to_thread(observer.join, 2.0)


def filter_tree(tree: list, query: str) -> list:
    """子串过滤文件树（大小写不敏感），保留含匹配项的父目录。"""
    if not query.strip():
        return tree
    q = query.strip().lower()

    def _filter(node):
        if node[0] == "file":
            return node if q in node[1].lower() else None
        children = [c for c in (_filter(x) for x in node[2]) if c]
        if children or q in node[1].lower():
            return ("dir", node[1], children)
        return None

    return [c for c in (_filter(x) for x in tree) if c]


def flatten_tree(
    tree: list,
    depth: int = 0,
    root_dir: str = "",
    expanded: frozenset[str] | None = None,
    force_expand: bool = False,
) -> list[tuple[str, str, str | None, int]]:
    """扁平化为 [(type, name, abspath_or_None, depth), ...]，便于一次性渲染。

    目录的 abspath 由 root_dir + 目录名拼接（供右键菜单与展开/折叠状态匹配使用）。

    展开/折叠控制（VSCode 风格动态扁平化）：
    - expanded=None：全展开（无状态渲染 / 测试用，不保留折叠状态）
    - force_expand=True：强制全展开（过滤模式下显示所有匹配项，忽略折叠状态）
    - 否则：仅当 dir_path ∈ expanded 时递归展开子层，实现点击 toggle 展开/折叠
    目录节点本身始终输出（让用户能看到折叠的目录并点击展开）。
    """
    out: list[tuple[str, str, str | None, int]] = []
    for node in tree:
        if node[0] == "file":
            out.append(("file", node[1], node[2], depth))
        else:
            dir_path = os.path.join(root_dir, node[1]) if root_dir else node[1]
            out.append(("dir", node[1], dir_path, depth))
            should_recurse = force_expand or expanded is None or dir_path in expanded
            if should_recurse:
                out.extend(flatten_tree(
                    node[2], depth + 1, dir_path, expanded, force_expand,
                ))
    return out


def collect_text_paths(tree: list) -> list[str]:
    """从嵌套文件树提取所有可在编辑器中打开的文本文件绝对路径（深度优先，字母序）。

    复用 scan_files 产出的全类型树结构，供跨文件搜索使用。
    扫描是全类型的，此处必须按 `text_formats.is_supported_text_path` 过滤：
    否则跨文件搜索会尝试读取图片/二进制（search_in_file 的解码兜底会静默
    跳过，但浪费 IO 且语义不符）。
    收录范围与「点击能否进编辑器」完全一致（Markdown + 纯文本 + 源码），
    避免出现"能打开却搜不到"或"能搜到却打不开"的错位。
    快捷方式：指向可编辑文本的 .lnk 以目标路径参与搜索（搜索目标内容，点击
    打开目标文件）；目标与树内文件重复时去重保序。
    """
    paths: list[str] = []

    def _walk(node):
        if node[0] == "file":
            if shortcut.is_shortcut(node[1]):
                target = shortcut.resolve_text_target(node[2])
                if target:
                    paths.append(target)
            elif text_formats.is_supported_text_path(node[2]):
                paths.append(node[2])
        else:
            for child in node[2]:
                _walk(child)

    for node in tree:
        _walk(node)
    return list(dict.fromkeys(paths))  # 去重保序
