"""文件 IO 控制器（从 main.py 闭包抽取）。

闭包组：push_recent_file / open_file_by_path / reopen_closed_tab / new_doc /
open_doc / open_folder / save_doc / save_as_doc / export_doc / set_status_message /
backup_tab_before_overwrite / check_external_change

跨组依赖（通过 ctx 装配槽，调用时读取）：
- settings_controller 组：update_setting（push_recent_file 持久化最近文件；
  open_folder 写入 workspace_folder 并展开侧边栏）
- file_dialogs 组：show_snack（错误/成功提示）
- tab_management 组：update_active（复用空白标签时不可变更新）

设计要点：
- 所有标签写操作基于 tabs_ref.current 最新值计算，保证批量保存时不互相覆盖。
- 对比标签分别保存两侧脏文档到各自路径；普通标签走单文档保存。
- save_doc / save_as_doc 采用 write_text_atomic 原子写入，覆盖原文件前
  生成一份历史副本到备份目录（防止误覆盖后无法找回）。
- save_doc 返回 bool：用户取消另存对话框或失败时返回 False，供
  save_and_close_pending 中止批量关闭。
- 文件路径打开时去重：已在某普通编辑标签打开则直接切换，避免重复开。
- 写入失败兜底：将当前内容写入备份目录，确保数据不丢失；状态栏醒目提示失败原因。
- 外部修改检测：保存前检查文件 mtime，若被外部程序修改弹出重载确认对话框。

依赖项：
- os / parser（解析/序列化）
- services.document_loader（load_document：按扩展名选 Markdown 行结构 / 纯文本单代码块）
- services.file_io（read_text_auto / write_text_atomic）
- services.backup（write_backup：覆盖前历史副本 + 写入失败兜底）
- services.export（export_to_html / export_to_docx / export_to_pdf：pandoc 多格式导出）
- app._tab_helpers（is_blank_untitled）
- utils.file_helpers（file_name）
- utils.text_formats（可编辑文本类型判定：.md / .txt / .py / .cpp …）
- flet（FilePickerFileType）
"""

import asyncio
import contextlib
import logging
import os

import ui

import cs_markdown_editor.parser as parser
from cs_markdown_editor.app._contracts import FileIoEnv
from cs_markdown_editor.app._tab_helpers import is_blank_untitled, tab_group
from cs_markdown_editor.config.settings import save_settings
from cs_markdown_editor.services import shortcut
from cs_markdown_editor.services.backup import write_backup
from cs_markdown_editor.services.document_loader import UnsupportedFileType, load_document
from cs_markdown_editor.services.export import export_to_docx, export_to_html, export_to_pdf
from cs_markdown_editor.services.file_io import read_text_auto, write_text, write_text_atomic
from cs_markdown_editor.utils import diagnostics, text_formats
from cs_markdown_editor.utils.file_helpers import file_name

# 内存绝对保护上限：异步加载已避免 UI 卡死，但仍需防止极端大文件
# （如误选 GB 级二进制文件）导致内存爆炸。超过此值拒绝打开。
_MAX_FILE_BYTES = 100 * 1024 * 1024  # 100 MB

log = logging.getLogger(__name__)


def _capture_write_snapshot(doc) -> tuple[tuple[str, ...], str]:
    """在**调用线程**抓写盘快照：``(各行 raw 元组, 换行符)``。

    只做指针级快照（tuple 拷贝 line.raw 引用，O(行数) 且不做字符串拼接），
    随后把 join + 换行还原 + 编码/哈希/写盘整段交给后台线程。原实现在事件
    循环上直接 ``parser.serialize`` 拼出整篇文本，大文档保存会同步阻塞 UI
    （自动保存路径尤其明显）。
    """
    raws = tuple(line.raw for line in doc.lines)
    eol = getattr(doc, "eol", "\n") if getattr(doc, "plain", False) else "\n"
    return raws, eol


def _text_from_snapshot(snapshot: tuple[tuple[str, ...], str]) -> str:
    """把写盘快照拼回文本（可在后台线程执行）。"""
    raws, eol = snapshot
    text = "\n".join(raws)
    if eol and eol != "\n":
        text = text.replace("\n", eol)
    return text


def _text_for_write(doc) -> str:
    """写盘文本（同步路径用）：模型层是 "\n"，纯文本按原文件换行风格还原。

    为什么必须还原：代码块内部按 "\n" 切行（行号 / 光标 / 折行都依赖它），
    但用户磁盘上的 .py / .txt 很可能是 CRLF。直接写 "\n" 会把整个文件的换行
    风格改掉 —— 对 git 仓库来说是"全文件重写"，diff 全红，而内容其实没变。
    """
    return _text_from_snapshot(_capture_write_snapshot(doc))


def _is_plain(doc) -> bool:
    """文档是否纯文本模式（整篇一个代码块）。"""
    return bool(getattr(doc, "plain", False))


def _encoding_for_write(doc) -> str:
    """写盘编码：纯文本文档按原编码写回，Markdown 恒为 UTF-8。

    为什么必须还原编码：中文 Windows 上的 .py / .txt 常见 GBK，而 .py 里若写着
    `# -*- coding: gbk -*-`，按 UTF-8 写回会让 Python 解析时直接抛 SyntaxError
    （声明与字节不符）。Markdown 保持既有"UTF-8 文档"契约不变。
    """
    if not _is_plain(doc):
        return "utf-8"
    return getattr(doc, "encoding", "utf-8") or "utf-8"


def _save_dialog_exts(doc, path: str | None) -> list[str]:
    """保存对话框的扩展名过滤：沿用原文件扩展名，未命名纯文本默认 txt。"""
    if not _is_plain(doc):
        return ["md"]
    ext = os.path.splitext(path or "")[1].lstrip(".").lower()
    return [ext] if ext else ["txt"]


def _persist_document(
    path: str,
    text_or_snapshot: str | tuple[tuple[str, ...], str],
    encoding: str,
    backup: tuple[dict, dict] | None = None,
) -> str:
    """同步落盘：覆盖前历史备份 → 原子写入目标文件。**只在后台线程调用**。

    两次写盘都是 O(全文) 的磁盘 IO（大文档数十毫秒），留在事件循环里会让保存
    期间界面停摆——这与 AGENT「async def 里禁止同步长调用」是同一条理由。
    备份部分沿用原 ``_backup_before_overwrite`` 语义：仅原文件存在时做、
    尽力而为、失败只留痕不阻断保存（读原文件同样是一次全文 IO）。

    text_or_snapshot 接收 ``(raws, eol)`` 快照时，整篇拼接与换行还原也在本
    线程完成（保存路径不再在事件循环拼全文）。参数全为快照值（tuple / str /
    dict），不读 observable 对象，线程安全。返回最终写盘文本供失败兜底复用。
    """
    if isinstance(text_or_snapshot, str):
        text = text_or_snapshot
    else:
        text = _text_from_snapshot(text_or_snapshot)
    if backup is not None:
        settings, tab_data = backup
        try:
            if os.path.isfile(path):
                original, _eol = read_text_auto(path)
                if original:
                    write_backup(settings, tab_data, original)
        except Exception:
            log.warning("覆盖前备份失败 path=%s", path, exc_info=True)
    write_text_atomic(path, text, encoding=encoding)
    return text


def _force_write_snapshot(
    path: str,
    snapshot: tuple[tuple[str, ...], str],
    encoding: str,
    settings: dict,
    tab_data: dict,
) -> None:
    """强制保存落盘（**只在后台线程调用**）：整篇拼接 + 直接覆盖写。

    保存失败弹窗的「强制保存」走这里：跳过临时文件 / SHA256 校验，直接
    ``write_text`` 覆盖（等价用户确认后放弃原子写入）。失败时把当前内容兜底
    备份到恢复目录（尽力而为），再由调用方给出提示。
    """
    text = _text_from_snapshot(snapshot)
    try:
        write_text(path, text, encoding=encoding)
    except Exception:
        try:
            write_backup(settings, tab_data, text)
        except Exception:
            log.warning("强制保存失败后的兜底备份也失败 path=%s", path, exc_info=True)
        raise


def build_file_io_ops(ctx: FileIoEnv):
    """构造文件 IO 控制器闭包组。

    返回 dict[str, Callable]：
    push_recent_file / open_file_by_path / reopen_closed_tab / new_doc /
    open_doc / open_folder / save_doc / save_as_doc / export_doc /
    set_status_message / backup_tab_before_overwrite / check_external_change
    """
    # 正在异步加载的文件路径集合：防止用户在加载期间重复点击同一文件
    # 触发多次加载（加载完成时从集合移除）。
    _loading_paths: set[str] = set()

    def push_recent_file(path: str):
        """把 path 加入最近文件列表头部（去重、截断 10 条）并持久化。"""
        if not path:
            return
        recent = list(ctx.settings.get("recent_files", []))
        if path in recent:
            recent.remove(path)
        recent.insert(0, path)
        recent = recent[:10]
        ctx.update_setting("recent_files", recent)

    def open_file_by_path(
        path: str,
        jump_to: tuple[int, int | None] | None = None,
        display_name: str | None = None,
    ):
        """从绝对路径打开文件（供侧边栏文件树点击 / open_doc / reopen_closed_tab 复用）。

        异步加载：read_text + parse_markdown 在后台线程执行，不阻塞 UI 事件循环，
        加载期间用户可继续编辑当前文档。加载完成后基于最新 tabs 状态决定复用
        空白标签还是追加新标签。

        - 该路径已打开过 → 同步切换到对应标签，不重复开
        - 正在加载中 → 忽略重复请求
        - 否则 → 启动异步加载，状态栏提示「正在打开...」

        jump_to=(li, off) 非空时，打开后跳转到指定行 offset（侧边栏跨文件搜索结果点击）。
        时序：open 触发 session 变化重建 MarkdownEditor，EditorActions 写入 nav_ref 后，
        _fire_pending_jump effect 消费 pending_jump_ref 调用 jump_to_line(li, off)。
        文件已是当前 tab 时 session 不变，靠 pending_jump_sig 递增触发 effect。

        快捷方式支持（资源管理器直觉）：
        - .lnk 指向 .md/.markdown → 打开/编辑目标文档（最近文件记录目标路径）
        - .lnk 指向其他类型 → 交系统默认程序打开快捷方式（启动目标程序）
        - .lnk 目标失效（被移动/删除）→ SnackBar 提示，不打开

        display_name：标签显示名覆盖（仅 reopen_closed_tab 传入，用于恢复 .lnk
        标签原本的链接文件名显示）；path 本身是 .lnk 时仍以链接文件名为准。
        """
        diagnostics.mark("请求打开文件", 文件=os.path.basename(path) or path)
        # 先登记 pending jump（无论后续 session 是否变化，effect 都会触发）
        if jump_to is not None:
            ctx.pending_jump_ref.current = jump_to
            ctx.set_pending_jump_sig(ctx.pending_jump_sig + 1)

        # 快捷方式解析：统一入口分流（侧边栏点击 / 右键打开 / 最近文件 / Ctrl+O）
        if shortcut.is_shortcut(path):
            target = shortcut.resolve_shortcut_target(path)
            # 目标为任意可编辑文本（.md / .py / .txt…）→ 打开目标文档；
            # 指向其它类型（图片 / 压缩包…）→ 交系统默认程序打开快捷方式本身
            if target and text_formats.is_supported_text_path(target):
                if not os.path.isfile(target):
                    ctx.show_snack(
                        f"快捷方式目标不存在：{os.path.basename(target)}（可能已被移动或删除）"
                    )
                    return
                # 标签栏显示链接文件名（而非目标文件名）：file_path 仍存目标路径，
                # 编辑/保存/去重/外部修改监测都作用于目标文档，仅显示名用 .lnk 名。
                display_name = os.path.basename(path)
                path = target
            else:
                # 非文本目标 / 解析失败：交系统打开快捷方式本身（启动目标或提示无效）
                ctx.open_external(path)
                return

        # 非文本类型（图片 / 压缩包 / 二进制）不进程编辑器：交系统默认程序。
        # 侧边栏点击已分流过，这里兜住拖拽 / 最近文件 / 快捷方式之外的其它入口，
        # 避免把 PNG 之类当 UTF-8 硬解（结果是"打开失败"，用户却看不出原因）。
        if not text_formats.is_supported_text_path(path):
            if os.path.isfile(path):
                ctx.open_external(path)
            else:
                ctx.show_snack(f"打开失败：文件不存在（{os.path.basename(path)}）")
            return

        # 组内去重（左右标签完全独立）：目标组（焦点侧组）已打开该路径 → 激活
        # 该组标签；仅另一组打开时在目标组开独立副本——同文件左右各一份，
        # 光标 / 撤销历史 / 脏状态互不影响。对比标签不算重复打开。
        g = 1 if (ctx.split_editor and ctx.active_pane_ref.current == 1) else 0
        for i, t in enumerate(ctx.tabs_ref.current):
            if t.get("file_path") == path and tab_group(t) == g:
                ctx.activate_index(i)
                # 同 tab 也需触发 jump —— pending_jump_sig 已递增，effect 会跑
                return
        # 正在加载中：忽略重复请求（防止用户快速双击文件树触发多次加载）
        if path in _loading_paths:
            return
        # 内存绝对保护：防止误选超大文件导致内存爆炸
        try:
            file_size = os.path.getsize(path)
        except OSError as e:
            ctx.show_snack(f"打开失败：{e}")
            return
        if file_size > _MAX_FILE_BYTES:
            size_mb = file_size / (1024 * 1024)
            ctx.show_snack(
                f"文件过大（{size_mb:.1f} MB），超出内存保护上限"
                f"（{_MAX_FILE_BYTES // (1024 * 1024)} MB）"
            )
            return
        # 启动异步加载：不阻塞 UI 事件循环，用户可继续编辑当前文档
        _loading_paths.add(path)
        page = ctx.page_ref.current
        if page is not None:
            page.run_task(_async_open_file, path, display_name)
        else:
            # page 未就绪兜底：同步降级加载（启动初期极少触发）
            _loading_paths.discard(path)
            _do_sync_load(path, display_name)

    async def _async_open_file(path: str, display_name: str | None = None):
        """异步加载文件：read_text + parse_markdown 在后台线程执行。

        加载期间 UI 事件循环保持响应，用户可继续编辑其他标签。加载完成后
        基于 tabs_ref.current（最新 tabs）决定复用空白标签还是追加新标签，
        避免加载期间用户操作导致的竞态。目标组 = 完成时的焦点侧组
        （拆分下打开到正在编辑的那一侧）。
        """
        fname = os.path.basename(display_name or path)
        set_status_message(f"正在打开 {fname}...", "info")
        try:
            # 后台线程执行 IO + 解析（asyncio.to_thread 在 Python 3.9+ 可用），
            # 不阻塞 Flet 事件循环。load_document 按扩展名选解析器（Markdown
            # 行结构 / 其它文本整篇一个代码块），并做编码探测与换行归一，
            # 均为纯函数（无共享可变状态），线程安全。
            with diagnostics.timed("打开 · 读取解析", inflight=False, 文件=fname):
                doc = await asyncio.to_thread(load_document, path)
        except UnsupportedFileType as e:
            _loading_paths.discard(path)
            ctx.show_snack(str(e))
            set_status_message(None)
            return
        except Exception as e:
            _loading_paths.discard(path)
            ctx.show_snack(f"打开失败：{e}")
            set_status_message(None)
            return
        # 加载完成：基于最新 tabs_ref.current 更新 state（避免加载期间用户
        # 切换标签/打开其他文件导致的竞态）
        doc.file_path = path
        try:
            last_mtime = os.path.getmtime(path)
        except OSError:
            last_mtime = None
        # 目标组 = 完成时焦点侧组：组内去重（另一组的副本不算重复，独立打开）
        g = 1 if (ctx.split_editor and ctx.active_pane_ref.current == 1) else 0
        for t in ctx.tabs_ref.current:
            if t.get("file_path") == path and tab_group(t) == g:
                _loading_paths.discard(path)
                set_status_message(None)
                return
        # 同文件实时同步：另一组已打开该路径 → 共享其 document 对象（含
        # 未保存修改），两侧编辑实时互见；丢弃刚 parse 的独立副本
        for t in ctx.tabs_ref.current:
            if t.get("file_path") == path and t.get("document") is not None:
                doc = t["document"]
                last_mtime = t.get("_last_known_mtime")
                _shared_doc_dirty = bool(t.get("dirty"))
                break
        else:
            _shared_doc_dirty = False
        # 空白复用仅限目标组的激活标签（另一组的空白不动）
        ts = ctx.tabs_ref.current
        gi = ctx.active_index_right_ref.current if g == 1 else ctx.active_index_left_ref.current
        cur = ts[gi] if 0 <= gi < len(ts) else None
        if cur is not None and is_blank_untitled(cur):
            # 复用目标组空白标签：document 整体替换 → 显式重建该组编辑器
            ctx.update_tab(gi, document=doc, file_path=path,
                           display_name=display_name,
                           dirty=_shared_doc_dirty,
                           _last_known_mtime=last_mtime)
            ctx.activate_index(gi)
            ctx.bump_tab_session(gi)
        else:
            ctx.append_and_activate({
                "document": doc, "file_path": path, "display_name": display_name,
                "dirty": _shared_doc_dirty,
                "_last_known_mtime": last_mtime, "group": g,
            })
        push_recent_file(path)
        _loading_paths.discard(path)
        set_status_message(f"已打开 {fname}", "success")

    def _do_sync_load(path: str, display_name: str | None = None):
        """同步降级加载（page 未就绪时使用，启动初期极少触发）。"""
        try:
            with diagnostics.timed("打开 · 读取解析（同步降级）", 文件=os.path.basename(path)):
                doc = load_document(path)
        except Exception as e:
            log.warning("同步加载失败 path=%s", path, exc_info=True)
            ctx.show_snack(f"打开失败：{e}")
            return
        doc.file_path = path
        try:
            last_mtime = os.path.getmtime(path)
        except OSError:
            last_mtime = None
        # 目标组 = 焦点侧组：组内去重（另一组的副本不算重复，独立打开）
        g = 1 if (ctx.split_editor and ctx.active_pane_ref.current == 1) else 0
        ts = ctx.tabs_ref.current
        for t in ts:
            if t.get("file_path") == path and tab_group(t) == g:
                return
        # 同文件实时同步：另一组已打开该路径 → 共享其 document 对象
        _shared_doc_dirty = False
        for t in ts:
            if t.get("file_path") == path and t.get("document") is not None:
                doc = t["document"]
                last_mtime = t.get("_last_known_mtime")
                _shared_doc_dirty = bool(t.get("dirty"))
                break
        gi = ctx.active_index_right_ref.current if g == 1 else ctx.active_index_left_ref.current
        cur = ts[gi] if 0 <= gi < len(ts) else None
        if cur is not None and is_blank_untitled(cur):
            ctx.update_tab(gi, document=doc, file_path=path,
                           display_name=display_name,
                           dirty=_shared_doc_dirty,
                           _last_known_mtime=last_mtime)
            ctx.activate_index(gi)
            ctx.bump_tab_session(gi)
        else:
            ctx.append_and_activate({
                "document": doc, "file_path": path, "display_name": display_name,
                "dirty": _shared_doc_dirty,
                "_last_known_mtime": last_mtime, "group": g,
            })
        push_recent_file(path)

    def new_doc():
        """新建标签：焦点侧组激活标签为空白未命名时复用，否则在该组追加空标签。"""
        g = 1 if (ctx.split_editor and ctx.active_pane_ref.current == 1) else 0
        ts = ctx.tabs_ref.current
        gi = ctx.active_index_right_ref.current if g == 1 else ctx.active_index_left_ref.current
        cur = ts[gi] if 0 <= gi < len(ts) else None
        if cur is not None and is_blank_untitled(cur):
            return  # 该组已是空文档，无需新增
        ctx.append_and_activate({
            "document": parser.parse_markdown(""), "file_path": None,
            "dirty": False, "group": g,
        })

    async def open_doc():
        picker = ctx.picker_holder.current
        if picker is None:
            return
        files = await picker.pick_files(
            dialog_title="打开文件",
            # 任意文件类型：编辑器支持 Markdown 与各类纯文本（.txt/.py/.cpp…），
            # 逐个列扩展名会在 Windows 对话框里堆成几十项。选到非文本类型时
            # 由 open_file_by_path 分流（交系统默认程序）并给出提示。
            file_type=ui.FilePickerFileType.ANY,
        )
        if not files:
            return
        open_file_by_path(files[0].path)

    async def open_folder():
        """打开文件夹作为工作区：锚定侧边栏文件树根目录为该文件夹。

        - 通过 FilePicker.get_directory_path 选择目录
        - 持久化到 settings.workspace_folder（跨会话保留）
        - 自动展开侧边栏并切到「文件」面板，确保用户立即看到文件树
        - 在该文件夹内打开子目录文件时，文件树仍以工作区根为锚点
          （open_file_by_path 不再改写 workspace_folder）

        单次原子合并：一次性写入 workspace_folder + sidebar_open + sidebar_panel。
        三个键同属一次提交，只需一次 save_settings 写盘 + 一次布局刷新。
        """
        picker = ctx.picker_holder.current
        if picker is None:
            return
        folder = await picker.get_directory_path(dialog_title="打开文件夹")
        if not folder:
            return
        # 原子合并：基于最新 ctx.settings 一次性写入三个键
        next_settings = dict(ctx.settings)
        next_settings["workspace_folder"] = folder
        next_settings["sidebar_open"] = True
        next_settings["sidebar_panel"] = "files"
        ctx.set_settings(next_settings)
        save_settings(next_settings)
        ctx.apply_content_layout()
        ctx.show_snack(f"已打开文件夹：{os.path.basename(folder) or folder}")

    def set_status_message(msg: str, kind: str = "info"):
        """推送轻量状态栏消息（如「已自动保存」「保存失败」）。

        - kind: "info" / "success" / "warn" / "error"，影响颜色与持续时间
        - 消息在状态栏轻量展示，3 秒后自动清空（由 StatusBar 内部计时器清理）
        """
        try:
            ctx.set_status_message(msg, kind)
        except Exception:
            log.debug("状态栏消息推送失败（装配未就绪？）msg=%r", msg, exc_info=True)

    def _backup_before_overwrite(path: str, content: str, tab_data: dict) -> None:
        """覆盖前备份：原文件存在时生成一份历史副本到备份目录。

        防止误覆盖后无法找回。失败静默忽略（不阻塞保存流程）。
        """
        if not path or not os.path.isfile(path):
            return
        try:
            # 读原文件内容作为历史副本（编码探测：GBK 的 .py/.txt 也要能备份）
            original, _eol = read_text_auto(path)
            if not original:
                return
            # 用原文件内容 + 当前 tab 元信息生成历史备份
            write_backup(ctx.settings, tab_data, original)
        except Exception:
            # 覆盖前备份失败不阻塞保存，但必须留痕：用户事后「找不回原内容」时
            # 这是唯一能说明「备份当时没做成功」的证据。
            log.warning("覆盖前备份失败 path=%s", path, exc_info=True)

    async def save_doc(tab_index: int | None = None, force: bool = False) -> bool:
        """保存指定标签（默认激活标签）。返回是否真正保存成功（用户取消另存则 False）。

        基于 tabs_ref.current 读取/更新，保证批量保存（确认弹层）时不互相覆盖。
        对比标签分别保存两侧脏文档到各自路径；普通标签走单文档保存。

        写入规范：
        - 采用 write_text_atomic 原子写入（临时文件 → 校验 → 替换原文件）。
        - 覆盖原文件前先生成一份历史副本到备份目录（_backup_before_overwrite）。
        - 写入失败时兜底备份当前内容到备份目录，状态栏醒目提示失败原因。
        - 保存前检测外部修改：若原文件被外部程序修改，弹确认对话框。
          force=True 时跳过检测（用户在对话框中选择「保留本地版本」后强制覆盖）。
        """
        if tab_index is None:
            tab_index = ctx.active_index_ref.current
        ts = ctx.tabs_ref.current
        if not (0 <= tab_index < len(ts)):
            return False
        tab = ts[tab_index]

        # ---- 对比标签：分别保存左右两侧脏文档 ----
        if tab.get("type") == "diff":
            left_doc = tab.get("left_doc")
            right_doc = tab.get("right_doc")
            left_path = tab.get("left_path")
            right_path = tab.get("right_path")
            left_dirty = tab.get("left_dirty", False)
            right_dirty = tab.get("right_dirty", False)
            if not left_dirty and not right_dirty:
                return True  # 两侧均无修改，无需保存
            # 保存左侧
            if left_dirty and left_path and left_doc is not None:
                saved = await _save_one_side_atomic(left_path, left_doc, tab, "left", tab_index)
                if not saved:
                    return False
            # 保存右侧
            if right_dirty and right_path and right_doc is not None:
                saved = await _save_one_side_atomic(right_path, right_doc, tab, "right", tab_index)
                if not saved:
                    return False
            latest = list(ctx.tabs_ref.current)
            latest[tab_index] = {
                **latest[tab_index],
                "left_dirty": False,
                "right_dirty": False,
            }
            ctx.set_tabs(latest)
            ctx.tabs_ref.current = latest
            set_status_message("已保存", "success")
            return True

        # ---- 普通编辑标签：单文档保存 ----
        doc = tab.get("document")
        path = tab.get("file_path")
        if doc is None:
            return False
        _is_new_file = not path  # 另存为：原 path 为空，写盘后新增文件需刷新侧边栏文件树
        _plain = _is_plain(doc)
        if not path:
            picker = ctx.picker_holder.current
            if picker is None:
                return False
            path = await picker.save_file(
                dialog_title="保存文件",
                file_name="未命名.txt" if _plain else "未命名.md",
                allowed_extensions=_save_dialog_exts(doc, path),
                file_type=ui.FilePickerFileType.CUSTOM,
            )
            if not path:
                return False
            # 纯文本文档沿用用户选的扩展名（.py / .txt…）：强补 .md 会把源码存成
            # Markdown 文件，之后打开就变成"一堆段落"而不是代码块。
            if not _plain and not path.lower().endswith(".md"):
                path += ".md"
        # 外部修改检测：保存前若文件被外部修改，弹出重载确认
        # force=True 时跳过（用户在对话框中选择「保留本地版本」后强制覆盖）
        if not _is_new_file and not force and ctx.settings.get("detect_external_changes", True):
            ext_check = _check_external_modification(tab, path)
            if ext_check == "modified":
                # 触发外部修改确认对话框（设置 file_dialog state）
                ctx.set_file_dialog({
                    "mode": "confirm",
                    "title": "文件已被外部修改",
                    "message": f"{os.path.basename(path)} 已在外部被修改。\n是否重新加载最新内容？\n（选择「保留本地版本」将用本地内容覆盖外部修改）",
                    "confirm_label": "重新加载",
                    "cancel_label": "保留本地版本",
                    "action": "reload_external",
                    "target": path,
                    "target_tab_index": tab_index,
                })
                return False
        snapshot = _capture_write_snapshot(doc)
        # 写盘（拼接 / 换行还原 / 覆盖前备份 / 原子写入）整段搬进后台线程：
        # 都是 O(全文) 的 CPU 与磁盘工作，留在事件循环会让「保存大文档」停摆。
        try:
            await asyncio.to_thread(
                _persist_document,
                path,
                snapshot,
                _encoding_for_write(doc),
                None if _is_new_file else (ctx.settings, tab),
            )
        except Exception as e:
            log.warning("保存失败 path=%s", path, exc_info=True)
            # 写入失败兜底：将当前内容写入备份目录，确保数据不丢失
            text = await asyncio.to_thread(_text_from_snapshot, snapshot)
            await asyncio.to_thread(write_backup, ctx.settings, tab, text)
            set_status_message(f"保存失败：{e}", "error")
            # 弹「强制保存」对话框：用户可选择跳过原子校验，直接以当前内容写入
            ctx.set_file_dialog({
                "mode": "confirm",
                "title": "保存失败",
                "icon": ui.Icons.SAVE_OUTLINED,
                "message": (
                    f"保存 {os.path.basename(path)} 时出错：\n{e}\n\n"
                    "当前内容已自动备份到恢复目录。\n"
                    "是否强制以当前内容直接写入文件？（跳过完整性校验）"
                ),
                "confirm_label": "强制保存",
                "cancel_label": "取消",
                "action": "force_save",
                "target": path,
                "target_tab_index": tab_index,
            })
            return False
        doc.file_path = path
        doc.dirty = False
        # 记录保存后的 mtime，用于后续外部修改检测
        with contextlib.suppress(OSError):
            tab["_last_known_mtime"] = os.path.getmtime(path)
        # 不可变更新该 tab，基于最新 tabs_ref 避免批量保存时覆盖前序结果；
        # 共享同一 document 的其他标签（同文件另一组副本）同步 dirty=False /
        # mtime / 路径——内容实时同步，保存状态也必须一致
        latest = list(ctx.tabs_ref.current)
        for j in range(len(latest)):
            if (j == tab_index
                    or (latest[j].get("document") is doc
                        and latest[j].get("type") != "diff")):
                latest[j] = {
                    **latest[j],
                    "file_path": path,
                    "dirty": False,
                    "_last_known_mtime": tab.get("_last_known_mtime"),
                }
        ctx.set_tabs(latest)
        ctx.tabs_ref.current = latest
        push_recent_file(path)
        if _is_new_file:
            ctx.bump_fs_version()  # 新文件入树，刷新侧边栏
        set_status_message("已保存", "success")
        return True

    def save_doc_sync(tab_index: int | None = None, force: bool = True) -> bool:
        """同步静默保存指定标签（自动保存事件：切换/关闭/退出前调用）。

        与 save_doc 的区别：
        - 同步执行（阻塞写盘完成后返回），调用方无需 await 即可读取更新后的
          dirty / mtime，适合事件回调中需要「保存完成后再继续」的场景；
        - 全程无对话框：未命名标签（无路径）直接返回 False（不弹另存对话框），
          外部修改检测跳过（force=True 语义，静默覆盖）；
        - 写入失败时不弹「强制保存」对话框，仅兜底备份到恢复目录并返回 False。

        对比标签分别保存两侧脏文档；普通标签走单文档保存。返回是否成功
        （未命名标签 / 写入失败返回 False，非脏标签返回 True）。
        """
        if tab_index is None:
            tab_index = ctx.active_index_ref.current
        ts = ctx.tabs_ref.current
        if not (0 <= tab_index < len(ts)):
            return False
        tab = ts[tab_index]

        # ---- 对比标签：分别保存左右两侧脏文档 ----
        if tab.get("type") == "diff":
            ok = True
            for side in ("left", "right"):
                doc = tab.get(f"{side}_doc")
                p = tab.get(f"{side}_path")
                if not (tab.get(f"{side}_dirty", False) and p and doc is not None):
                    continue
                text = _text_for_write(doc)
                _backup_before_overwrite(p, text, tab)
                try:
                    write_text_atomic(p, text, encoding=_encoding_for_write(doc))
                    doc.dirty = False
                except Exception:
                    # 写入失败兜底：备份到恢复目录，不弹对话框（自动保存静默）
                    log.warning("自动保存失败（对比标签 %s 侧）path=%s", side, p, exc_info=True)
                    write_backup(ctx.settings, tab, text)
                    ok = False
            if not ok:
                return False
            latest = list(ctx.tabs_ref.current)
            latest[tab_index] = {
                **latest[tab_index],
                "left_dirty": False,
                "right_dirty": False,
            }
            ctx.set_tabs(latest)
            ctx.tabs_ref.current = latest
            return True

        # ---- 普通编辑标签：单文档保存 ----
        doc = tab.get("document")
        path = tab.get("file_path")
        if doc is None or not path:
            return False  # 未命名文档无法自动保存
        if not tab.get("dirty"):
            return True  # 已干净，无需写盘
        text = _text_for_write(doc)
        # 覆盖前备份：原文件存在时生成历史副本
        _backup_before_overwrite(path, text, tab)
        try:
            write_text_atomic(path, text, encoding=_encoding_for_write(doc))
        except Exception as e:
            # 写入失败兜底：备份到恢复目录，静默失败（自动保存不打断流程）
            log.error("自动保存失败 path=%s", path, exc_info=True)
            write_backup(ctx.settings, tab, text)
            set_status_message(f"自动保存失败：{e}", "error")
            return False
        doc.file_path = path
        doc.dirty = False
        # 记录保存后的 mtime，用于后续外部修改检测
        with contextlib.suppress(OSError):
            tab["_last_known_mtime"] = os.path.getmtime(path)
        # 共享同一 document 的其他标签（同文件另一组副本）同步 dirty=False / mtime
        latest = list(ctx.tabs_ref.current)
        for j in range(len(latest)):
            if (j == tab_index
                    or (latest[j].get("document") is doc
                        and latest[j].get("type") != "diff")):
                latest[j] = {
                    **latest[j],
                    "file_path": path,
                    "dirty": False,
                    "_last_known_mtime": tab.get("_last_known_mtime"),
                }
        ctx.set_tabs(latest)
        ctx.tabs_ref.current = latest
        return True

    async def _save_one_side_atomic(
        path: str, doc, tab_data: dict, side: str, tab_index: int
    ) -> bool:
        """对比标签单侧保存（原子写入 + 覆盖前备份）。返回是否成功。

        side="left" / "right"，用于错误提示；tab_index 供失败弹窗定位标签。
        """
        snapshot = _capture_write_snapshot(doc)
        # 覆盖前备份 + 原子写入均放后台线程（同 save_doc：全文处理不阻塞 UI）
        try:
            await asyncio.to_thread(
                _persist_document, path, snapshot, _encoding_for_write(doc),
                (ctx.settings, tab_data),
            )
            doc.dirty = False
            return True
        except Exception as e:
            log.warning("对比标签保存失败 path=%s side=%s", path, side, exc_info=True)
            # 写入失败兜底
            text = await asyncio.to_thread(_text_from_snapshot, snapshot)
            await asyncio.to_thread(write_backup, ctx.settings, tab_data, text)
            side_label = "左侧" if side == "left" else "右侧"
            set_status_message(f"{side_label}保存失败：{e}", "error")
            # 弹「强制保存」对话框（对比标签：force_save_doc 会分别处理脏侧）
            ctx.set_file_dialog({
                "mode": "confirm",
                "title": "保存失败",
                "icon": ui.Icons.SAVE_OUTLINED,
                "message": (
                    f"保存 {file_name(path)}（{side_label}）时出错：\n{e}\n\n"
                    "当前内容已自动备份到恢复目录。\n"
                    "是否强制以当前内容直接写入文件？（跳过完整性校验）"
                ),
                "confirm_label": "强制保存",
                "cancel_label": "取消",
                "action": "force_save",
                "target": path,
                "target_tab_index": tab_index,
            })
            return False

    async def force_save_doc(tab_index: int | None = None) -> bool:
        """强制以当前编辑器内容保存（跳过原子写入与完整性校验）。

        保存失败弹窗中用户选择「强制保存」后调用：write_text 直接写入目标
        文件（不经临时文件/SHA256 校验）。进入此路径前，失败方已将当前
        内容自动备份到恢复目录，数据安全有兜底。

        必须是**协程函数**：调用方通过 ``page.run_task`` 调度（flet 的
        run_task 要求 handler 是 coroutine function，否则点击回调直接抛
        ``TypeError: handler must be a coroutine function``）。整篇拼接与写盘
        同样放后台线程（与 save_doc 一致，不阻塞 UI）。
        """
        if tab_index is None:
            tab_index = ctx.active_index_ref.current
        ts = ctx.tabs_ref.current
        if not (0 <= tab_index < len(ts)):
            return False
        tab = ts[tab_index]

        # ---- 对比标签：分别强制保存脏侧 ----
        if tab.get("type") == "diff":
            all_ok = True
            for side in ("left", "right"):
                doc = tab.get(f"{side}_doc")
                p = tab.get(f"{side}_path")
                if not (tab.get(f"{side}_dirty", False) and p and doc is not None):
                    continue
                snapshot = _capture_write_snapshot(doc)
                try:
                    await asyncio.to_thread(
                        _force_write_snapshot,
                        p,
                        snapshot,
                        _encoding_for_write(doc),
                        ctx.settings,
                        tab,
                    )
                    doc.dirty = False
                except Exception as e:
                    all_ok = False
                    side_label = "左侧" if side == "left" else "右侧"
                    set_status_message(f"{side_label}强制保存失败：{e}", "error")
            if all_ok:
                latest = list(ctx.tabs_ref.current)
                latest[tab_index] = {
                    **latest[tab_index],
                    "left_dirty": False,
                    "right_dirty": False,
                }
                ctx.set_tabs(latest)
                ctx.tabs_ref.current = latest
                set_status_message("已强制保存", "success")
            return all_ok

        # ---- 普通编辑标签 ----
        doc = tab.get("document")
        path = tab.get("file_path")
        if doc is None or not path:
            return False
        snapshot = _capture_write_snapshot(doc)
        try:
            await asyncio.to_thread(
                _force_write_snapshot,
                path,
                snapshot,
                _encoding_for_write(doc),
                ctx.settings,
                tab,
            )
        except Exception as e:
            set_status_message(f"强制保存失败：{e}", "error")
            ctx.show_snack(f"强制保存失败：{e}（当前内容已备份到恢复目录）")
            return False
        doc.file_path = path
        doc.dirty = False
        try:
            last_mtime = os.path.getmtime(path)
        except OSError:
            last_mtime = None
        latest = list(ctx.tabs_ref.current)
        latest[tab_index] = {
            **latest[tab_index],
            "dirty": False,
            "_last_known_mtime": last_mtime,
        }
        ctx.set_tabs(latest)
        ctx.tabs_ref.current = latest
        set_status_message("已强制保存", "success")
        return True

    def _check_external_modification(tab: dict, path: str) -> str:
        """检测原文件是否被外部程序修改。
        返回值：
        - "modified"：文件被外部修改（mtime 大于上次记录）
        - "unchanged"：未变化
        - "missing"：文件已被删除

        通过 _last_known_mtime 字段记录上次保存 / 加载时的 mtime。
        """
        if not os.path.isfile(path):
            return "missing"
        try:
            current_mtime = os.path.getmtime(path)
        except OSError:
            return "unchanged"
        last_mtime = tab.get("_last_known_mtime")
        if last_mtime is None:
            # 首次检查：记录当前 mtime，不视为修改
            tab["_last_known_mtime"] = current_mtime
            return "unchanged"
        if current_mtime > last_mtime:
            return "modified"
        return "unchanged"

    async def save_as_doc(tab_index: int | None = None) -> bool:
        """另存为新文件（Ctrl+Shift+S）。

        始终弹出保存对话框，让用户指定新路径；保存后当前编辑上下文切换到新文件路径。
        对比标签不支持另存为（两侧均可独立保存，请切到对应编辑标签）。
        """
        if tab_index is None:
            tab_index = ctx.active_index_ref.current
        ts = ctx.tabs_ref.current
        if not (0 <= tab_index < len(ts)):
            return False
        tab = ts[tab_index]
        if tab.get("type") == "diff":
            ctx.show_snack("对比标签不支持另存为，请切换到普通编辑标签")
            return False
        doc = tab.get("document")
        if doc is None:
            return False
        picker = ctx.picker_holder.current
        if picker is None:
            return False
        # 默认文件名：原文件名 / 未命名.md（纯文本未命名默认 .txt）
        cur_path = tab.get("file_path")
        _plain = _is_plain(doc)
        default_name = (
            os.path.basename(cur_path) if cur_path else ("未命名.txt" if _plain else "未命名.md")
        )
        new_path = await picker.save_file(
            dialog_title="另存为",
            file_name=default_name,
            allowed_extensions=_save_dialog_exts(doc, cur_path),
            file_type=ui.FilePickerFileType.CUSTOM,
        )
        if not new_path:
            return False
        # 纯文本文档不补 .md：沿用用户选的扩展名（.py / .txt…），
        # 否则源码会被存成 Markdown 文件，下次打开就成了"一堆段落"
        if not _plain and not new_path.lower().endswith(".md"):
            new_path += ".md"
        # 如果与原路径不同且新路径已存在，先做覆盖前备份（与写入一起放后台线程）
        snapshot = _capture_write_snapshot(doc)
        try:
            await asyncio.to_thread(
                _persist_document,
                new_path,
                snapshot,
                _encoding_for_write(doc),
                (ctx.settings, tab) if (new_path != cur_path and os.path.isfile(new_path)) else None,
            )
        except Exception as e:
            log.warning("另存失败 path=%s", new_path, exc_info=True)
            # 写入失败兜底备份
            text = await asyncio.to_thread(_text_from_snapshot, snapshot)
            await asyncio.to_thread(write_backup, ctx.settings, tab, text)
            set_status_message(f"另存失败：{e}", "error")
            ctx.show_snack(f"另存失败：{e}")
            return False
        doc.file_path = new_path
        doc.dirty = False
        # 记录新路径的 mtime
        with contextlib.suppress(OSError):
            tab["_last_known_mtime"] = os.path.getmtime(new_path)
        # 切换当前编辑上下文到新路径
        latest = list(ctx.tabs_ref.current)
        latest[tab_index] = {
            **latest[tab_index],
            "file_path": new_path,
            "dirty": False,
            "_last_known_mtime": tab.get("_last_known_mtime"),
        }
        ctx.set_tabs(latest)
        ctx.tabs_ref.current = latest
        push_recent_file(new_path)
        ctx.bump_fs_version()  # 新文件入树
        set_status_message("已另存", "success")
        return True

    async def export_doc(fmt: str = "html"):
        """导出为指定格式（html/docx/pdf）。

        fmt: html / docx / pdf（默认 html）
        对比标签不支持导出（两侧均可独立导出，请切到对应编辑标签）。
        pandoc 不可用时，HTML 回退纯 Python 渲染，docx/pdf 给出安装提示。
        """
        if ctx.is_diff_tab_ref.current:
            ctx.show_snack("对比标签不支持导出，请切换到普通编辑标签")
            return
        if fmt not in ("html", "docx", "pdf"):
            fmt = "html"

        md_text = parser.serialize(ctx.document)
        # 文档标题 / 默认文件名：取文件名去扩展名（纯文本文档没有 .md 可截，
        # 统一走 splitext，避免 "main.py.html" 这种叠扩展名）
        base_name = file_name(ctx.file_path) if ctx.file_path else "文档.md"
        stem = os.path.splitext(base_name)[0] or base_name
        title = stem

        ext_map = {"html": "html", "docx": "docx", "pdf": "pdf"}
        ext = ext_map[fmt]
        default_name = f"{stem}.{ext}"

        picker = ctx.picker_holder.current
        if picker is None:
            return
        dialog_title_map = {"html": "导出 HTML", "docx": "导出 Word", "pdf": "导出 PDF"}
        path = await picker.save_file(
            dialog_title=dialog_title_map[fmt],
            file_name=default_name,
            allowed_extensions=[ext],
            file_type=ui.FilePickerFileType.CUSTOM,
        )
        if not path:
            return
        if not path.lower().endswith(f".{ext}"):
            path += f".{ext}"

        try:
            # 导出走后台线程：docx/pdf 要 spawn pandoc（网络? 不，但启动子进程 +
            # 全文渲染可达秒级），留在事件循环里会把界面锁死。HTML 同样 O(全文)。
            with diagnostics.timed("导出文档", inflight=False, 格式=fmt):
                if fmt == "html":
                    await asyncio.to_thread(export_to_html, md_text, path, title)
                elif fmt == "docx":
                    await asyncio.to_thread(export_to_docx, md_text, path)
                elif fmt == "pdf":
                    await asyncio.to_thread(export_to_pdf, md_text, path, title)
        except RuntimeError as e:
            # pandoc 不可用 / 转换失败：错误消息含安装指引
            log.warning("导出失败（可预期的环境问题）fmt=%s path=%s: %s", fmt, path, e)
            ctx.show_snack(str(e))
            return
        except Exception as e:
            log.error("导出失败 fmt=%s path=%s", fmt, path, exc_info=True)
            ctx.show_snack(f"导出失败：{e}")
            return

        # 成功提示含格式与路径
        size_kb = os.path.getsize(path) // 1024
        ctx.show_snack(f"已导出 {ext.upper()}（{size_kb} KB）")

    def reopen_closed_tab():
        """Ctrl+Shift+T：恢复最近关闭的标签（LIFO 栈，连续按可逐个向前恢复）。

        - 有路径的标签：从磁盘重新打开，复用 open_file_by_path 的组内去重 /
          快捷方式显示名 / 最近文件记录 / 外部修改监测；文件已被移动或删除时
          提示并继续弹下一个快照（不让一个失效项挡住后面的历史）。
        - 未命名草稿：内容不在磁盘上，直接用快照里的 document 追加到焦点组，
          未保存内容原样还原。
        - 栈空：SnackBar 提示，不抛异常。
        """
        stack = ctx.closed_tabs_ref.current
        while stack:
            snap = stack.pop()
            path = snap.get("file_path")
            if path:
                if not os.path.isfile(path):
                    ctx.show_snack(
                        f"无法重新打开：{os.path.basename(path)} 已被移动或删除"
                    )
                    continue
                open_file_by_path(path, display_name=snap.get("display_name"))
                return
            # 未命名草稿：恢复到焦点侧组，丢弃旧 _tid / group（组可能已随拆分收起变化）
            gi = 1 if (ctx.split_editor and ctx.active_pane_ref.current == 1) else 0
            fields = {k: v for k, v in snap.items() if k not in ("_tid", "group")}
            fields["group"] = gi
            ctx.append_and_activate(fields)
            return
        ctx.show_snack("没有可重新打开的已关闭标签")

    return {
        "push_recent_file": push_recent_file,
        "open_file_by_path": open_file_by_path,
        "reopen_closed_tab": reopen_closed_tab,
        "new_doc": new_doc,
        "open_doc": open_doc,
        "open_folder": open_folder,
        "save_doc": save_doc,
        "save_doc_sync": save_doc_sync,
        "force_save_doc": force_save_doc,
        "save_as_doc": save_as_doc,
        "export_doc": export_doc,
        "set_status_message": set_status_message,
    }
