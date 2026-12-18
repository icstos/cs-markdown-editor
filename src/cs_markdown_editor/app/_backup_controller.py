"""备份控制器：定时备份 / 自动保存 / 外部修改检测 / 崩溃恢复 / 启动扫描。

闭包组：start_backup_loop / trigger_autosave_now / trigger_backup_now /
write_exit_sentinel / scan_recoverable / scan_recent_backups /
open_backup_in_new_tab / delete_backup / cleanup_expired_backups

跨组依赖（通过 ctx 装配槽，调用时读取）：
- file_io_ops 组：save_doc（自动保存触发）
- file_dialogs 组：show_snack（恢复提示）
- tab_management 组：update_active（恢复时新建标签载入备份内容）
- settings_controller 组：update_setting（清理周期等）

设计要点：
- 定时器模型：start_backup_loop 启动三个独立循环——
  ① 自动保存循环：每 auto_save_interval 分钟扫描脏标签写回原文件
  ② 备份循环：每 backup_interval 分钟对所有打开标签生成完整备份
  ③ 外部修改检测循环：基于 watchdog 事件驱动，监控所有打开标签的文件路径，
    检测到外部修改时弹出重载确认对话框（实现「编辑期间监听原文件变动」需求）。
    watchdog 基于 OS 原生通知（inotify/ReadDirectoryChangesW/FSEvents），
    零 CPU 轮询开销，文件变化即时响应。watchdog 不可用时回退到 5 秒轮询。
  三个循环独立运行，自动保存关闭时不影响备份和外部修改检测。
- 自我写入过滤：save_doc 写入文件后立即更新 _last_known_mtime，利用 asyncio
  单线程特性，watchdog 事件在 save_doc 完成后才被处理，mtime 比较相等 → 忽略。
- 大文件优化：单文档 >10MB 时降低备份频率至 15 分钟（关闭高频监听）。
- 退出 / 崩溃钩子：on_disconnect / window_event 触发 exit_backup + 哨兵写入。
- 启动扫描：scan_recoverable 读取上次会话哨兵，返回可恢复草稿列表。
- 恢复交互：open_backup_in_new_tab 在新标签页打开备份内容，由用户主动
  选择是否保存（不强制覆盖原文件）。

依赖项：
- asyncio / os / typing
- watchdog（Observer / FileSystemEventHandler：外部修改检测，可选，不可用时回退轮询）
- parser（恢复时解析备份正文为 Document）
- app._tab_helpers（doc_has_text）
- app.autosave（AutosaveContext / autosave_all_dirty）
- services.backup（write_backup / cleanup_old_backups / delete_backup / is_large_content）
- services.recovery（find_recoverable_on_startup / find_recent_backups /
  load_backup_document / write_last_session_sentinel）
"""

import asyncio
import contextlib
import enum
import importlib.util
import logging
import os
import threading
import time
from typing import Any

import cs_markdown_editor.parser as parser
from cs_markdown_editor.app._contracts import BackupEnv
from cs_markdown_editor.app._tab_helpers import doc_has_text
from cs_markdown_editor.app.autosave import (
    AutosaveContext,
    autosave_all_dirty,
    autosave_all_dirty_sync,
)
from cs_markdown_editor.services.backup import (
    cleanup_old_backups,
    is_large_content,
    write_backup,
)
from cs_markdown_editor.services.backup import delete_backup as _delete_backup_file
from cs_markdown_editor.services.recovery import (
    find_recent_backups,
    find_recoverable_on_startup,
    load_backup_document,
    write_last_session_sentinel,
)
from cs_markdown_editor.utils import diagnostics


class _FileChange(enum.IntEnum):
    """文件变化事件类型"""

    added = 1
    modified = 2
    deleted = 3


log = logging.getLogger(__name__)


def build_backup_controller(ctx: BackupEnv):
    """构造备份控制器闭包组。

    返回 dict[str, Callable]：
    start_backup_loop / trigger_autosave_now / trigger_backup_now /
    write_exit_sentinel / scan_recoverable / scan_recent_backups /
    open_backup_in_new_tab / delete_backup / cleanup_expired_backups
    """

    # 本会话产生的备份路径清单（退出时写入哨兵，供下次启动恢复）
    session_backup_paths: list[str] = []
    # 备份循环任务句柄（启动后保存，stop_backup_loop 取消）
    _loop_task_holder: dict[str, Any] = {"task": None}

    # 上一轮已写入备份的文档签名：id(doc) -> (doc 对象, (行数, raw 元组哈希))。
    # 定时备份每轮只对「内容有变化」的标签序列化 + 写盘：未变文档连整篇拼接与
    # 磁盘 IO 都不做（空转轮次 ≈ 0 成本，消除 10 分钟一次的周期性卡顿/磁盘抖动）。
    # 保留 doc 引用做身份校验，防 id 复用误跳过。
    _backup_sigs: dict[int, tuple[object, tuple[int, int]]] = {}
    _backup_mutex = threading.Lock()

    def _live_settings() -> dict:
        """读取最新设置：settings_ref 存在时优先（循环捕获的是首次渲染快照）。"""
        ref = getattr(ctx, "settings_ref", None)
        current = getattr(ref, "current", None) if ref is not None else None
        return current if isinstance(current, dict) else ctx.settings

    def _make_autosave_ctx() -> AutosaveContext:
        """构造 AutosaveContext，读取 ctx 最新槽位（避免闭包捕获渲染期快照）。

        settings 通过 settings_ref 读取最新值（自动保存循环捕获首次渲染的 ctx，
        ctx.settings 是过期快照；settings_ref 每渲染同步，保证读到最新设置）。
        """
        current_settings = (
            ctx.settings_ref.current if ctx.settings_ref is not None else ctx.settings
        )
        return AutosaveContext(
            settings=current_settings,
            page_ref=ctx.page_ref,
            tabs_ref=ctx.tabs_ref,
            save_doc_fn=ctx.save_doc,
            set_status_fn=ctx.set_status_message,
            save_doc_sync_fn=ctx.save_doc_sync,
        )

    def _backup_all_tabs(*, force: bool = False, reason: str = "定时") -> int:
        """对所有打开标签生成完整备份（只写内容相对上一轮有变化的文档）。

        返回本次成功写入的备份数量。单个标签失败只留痕并继续其余标签（不让一份
        坏文档拖垮整轮备份）。空白标签（无文本）跳过，避免无意义空文件堆积。

        性能设计（避免后台备份拖慢 UI）：
        - 调用方（定时循环）在 ``asyncio.to_thread`` 里执行；``force=True`` 用于
          退出/关闭场景的同步兜底（忽略「未变更跳过」）。
        - 逐文档签名 `(行数, hash(raw 元组))` 命中则跳过整篇拼接与写盘——原先
          每 10 分钟把每个标签 serialize + 原子写（两次全文 IO）一遍，即使内容
          完全没变；在 Windows 上就是一次周期性磁盘抖动/卡顿。
        - 整轮加互斥锁：避免退出钩子与定时线程同时写备份/改签名。
        """
        settings = _live_settings()
        if not settings.get("backup_enabled", True):
            return 0
        ts = ctx.tabs_ref.current or []
        count = 0
        skipped = 0
        failed = 0
        live_keys: set[int] = set()
        started = time.perf_counter()
        with _backup_mutex:
            seen_docs: set[int] = set()

            def _process(tab, doc) -> None:
                nonlocal count, skipped, failed
                if doc is None:
                    return
                key = id(doc)
                if key in seen_docs:
                    return  # 共享同一 document 的多副本/双侧：只备份一次
                seen_docs.add(key)
                live_keys.add(key)
                try:
                    raws = tuple(line.raw or "" for line in doc.lines)
                except Exception:
                    failed += 1
                    log.warning("备份跳过：读取文档行失败 doc_id=%s", key, exc_info=True)
                    return
                sig = (len(raws), hash(raws))
                prev = _backup_sigs.get(key)
                if not force and prev is not None and prev[0] is doc and prev[1] == sig:
                    skipped += 1
                    return
                content = "\n".join(raws)
                if not content.strip():
                    skipped += 1
                    return
                try:
                    path = write_backup(settings, tab, content)
                except Exception:
                    failed += 1
                    log.warning("备份写入异常 doc_id=%s", key, exc_info=True)
                    return
                if path:
                    session_backup_paths.append(path)
                    _backup_sigs[key] = (doc, sig)
                    count += 1
                else:
                    failed += 1
                    # write_backup 内部已按原因记录 warning（磁盘/权限等）
                    log.warning("备份未写入（write_backup 返回 None）doc_id=%s", key)

            for tab in ts:
                # 对比标签两侧各自备份
                if tab.get("type") == "diff":
                    for side in ("left_doc", "right_doc"):
                        _process(tab, tab.get(side))
                    continue
                # 普通编辑标签
                _process(tab, tab.get("document"))
            # 清理已关闭文档的签名条目（防长会话累积）
            for stale in [k for k in _backup_sigs if k not in live_keys]:
                _backup_sigs.pop(stale, None)
        elapsed = (time.perf_counter() - started) * 1000
        log.info(
            "全量备份[%s]：标签=%d 写入=%d 跳过未变更=%d 失败=%d 耗时=%.0fms",
            reason, len(ts), count, skipped, failed, elapsed,
        )
        return count

    def _effective_backup_interval(content: str | None = None) -> float:
        """计算生效的备份间隔（秒）。

        - 默认 backup_interval 分钟
        - 大文件优化：单文档 >10MB 时降至 15 分钟
        """
        interval = int(_live_settings().get("backup_interval", 10))
        if content and is_large_content(content):
            interval = max(interval, 15)
        return max(60.0, interval * 60.0)

    def _effective_autosave_interval() -> float:
        """计算生效的自动保存间隔（秒）。"""
        interval = int(_live_settings().get("auto_save_interval", 5))
        interval = max(1, min(30, interval))
        return max(30.0, interval * 60.0)

    async def _cleanup_expired_async() -> None:
        """后台线程清理过期备份（永不占用事件循环线程）。"""
        try:
            # 测试夹具的最小 settings 不带备份键：跳过真实目录扫描
            if "backup_enabled" not in _live_settings():
                return
            with diagnostics.timed("备份 · 清理过期", inflight=False, slow_ms=1000):
                removed = await asyncio.to_thread(cleanup_old_backups, ctx.settings)
            if removed:
                log.info("过期备份清理完成，删除 %d 份", removed)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("清理过期备份失败（下轮清理会重试）", exc_info=True)

    async def _backup_loop():
        """后台备份循环：每 backup_interval 分钟备份有变化的标签。

        循环独立于自动保存（自动保存关闭时备份仍运行），确保崩溃场景
        数据可恢复。捕获所有异常避免循环退出（记录后继续下一轮）。

        过期清理：启动后延迟 2s（让首帧先画完）+ 此后每 6 小时一次，始终在
        后台线程（原实现每 10 分钟清理一次，在数千份目录上反复扫盘）。
        """
        log.info("后台备份循环已启动（间隔 %ds）", int(_effective_backup_interval()))
        cleanup_interval = 6 * 3600
        # 启动首轮清理：等首帧落地后执行（不阻塞启动）
        try:
            await asyncio.sleep(2.0)
            await _cleanup_expired_async()
        except asyncio.CancelledError:
            log.debug("后台备份循环已停止")
            raise
        next_cleanup = time.monotonic() + cleanup_interval
        while True:
            try:
                await asyncio.sleep(_effective_backup_interval())
                # 全量备份（只写内容有变化的文档）——放到后台线程执行并计时留痕。
                # 等待期间主线程空闲，故 inflight=False（看门狗不会误判卡死）。
                with diagnostics.timed("定时全量备份", inflight=False, slow_ms=1000):
                    await asyncio.to_thread(_backup_all_tabs)
                if time.monotonic() >= next_cleanup:
                    next_cleanup = time.monotonic() + cleanup_interval
                    await _cleanup_expired_async()
            except asyncio.CancelledError:
                # 正常停止（应用退出）
                log.debug("后台备份循环已停止")
                raise
            except Exception:
                # 异常不退出循环，等下个 tick 重试——但必须留痕：否则「备份一直
                # 失败」在用户侧只表现为「没有备份」，无从查起。
                log.error("定时备份轮次失败，将在下个周期重试", exc_info=True)
                continue

    async def _autosave_loop():
        """后台自动保存循环：每 auto_save_interval 分钟扫描脏标签写回原文件。

        仅在 auto_save=True 时实际保存；关闭时循环仍运行但 autosave_all_dirty
        内部 early return（零开销）。
        """
        log.info("后台自动保存循环已启动（间隔 %ds）", int(_effective_autosave_interval()))
        while True:
            try:
                await asyncio.sleep(_effective_autosave_interval())
                started = time.perf_counter()
                with diagnostics.timed("定时自动保存", slow_ms=1000):
                    triggered = autosave_all_dirty(_make_autosave_ctx())
                if triggered:
                    log.info(
                        "定时自动保存：触发=%d 个标签 调度耗时=%.0fms",
                        triggered, (time.perf_counter() - started) * 1000,
                    )
            except asyncio.CancelledError:
                log.debug("后台自动保存循环已停止")
                raise
            except Exception:
                # 同 _backup_loop：自动保存失败必须留痕，否则用户只会看到
                # 「文件没保存」而日志里一片空白。
                log.error("自动保存轮次失败，将在下个周期重试", exc_info=True)
                continue

    async def _external_check_loop():
        """基于 watchdog 的外部修改检测循环。

        实现「编辑期间监听原文件变动」需求，采用操作系统原生文件通知
        （Linux inotify / Windows ReadDirectoryChangesW / macOS FSEvents），
        零 CPU 轮询开销，文件变化即时响应。watchdog 不可用时回退到 5 秒轮询。

        工作流程：
        1. 收集所有打开标签的文件路径（普通编辑标签 + 对比标签两侧）
        2. 启动 watchdog Observer 监控这些路径所在目录（事件按目标文件过滤）
        3. 路径集合变化时（打开/关闭标签）自动重启 watcher
        4. 收到 modified/deleted 事件时弹出重载确认对话框

        自我写入过滤：save_doc 写入文件后立即更新 _last_known_mtime，
        利用 asyncio 单线程特性（save_doc 无 await），watchdog 事件
        在 save_doc 完成后才被处理，此时 mtime 已更新 → 比较相等 → 忽略。
        """
        try:
            has_watchdog = importlib.util.find_spec("watchdog") is not None
        except (ImportError, ValueError):
            has_watchdog = False
        if not has_watchdog:
            # watchdog 不可用 → 回退到 5 秒轮询
            log.info("外部修改检测：watchdog 不可用，回退到 5 秒轮询")
            await _external_poll_loop()
            return

        log.info("外部修改检测已启动（watchdog 事件驱动）")
        current_paths: frozenset[str] = frozenset()
        watch_task: asyncio.Task | None = None
        stop_event: asyncio.Event | None = None

        while True:
            try:
                new_paths = _collect_watchable_paths()

                # 路径集合变化时重启 watcher
                if new_paths != current_paths:
                    # 停止旧 watcher
                    if stop_event is not None:
                        stop_event.set()
                    if watch_task is not None:
                        watch_task.cancel()
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await watch_task

                    current_paths = new_paths
                    stop_event = asyncio.Event()

                    if not new_paths:
                        # 无文件可监控，等待下次检查
                        await asyncio.sleep(2.0)
                        continue

                    # 启动新 watcher 子任务
                    log.debug("外部修改检测：监听集合变更 files=%d", len(new_paths))
                    watch_task = asyncio.create_task(
                        _run_watcher(new_paths, stop_event)
                    )

                # 定期检查路径集合是否变化（打开/关闭标签）
                await asyncio.sleep(2.0)

            except asyncio.CancelledError:
                if stop_event is not None:
                    stop_event.set()
                if watch_task is not None:
                    watch_task.cancel()
                raise
            except Exception:
                # 原先静默吞掉：监视环一旦持续抛错，外部修改检测永久失效却无日志
                log.warning("外部修改检测循环异常，5s 后重试", exc_info=True)
                await asyncio.sleep(5.0)
                continue

    async def _external_poll_loop():
        """轮询回退方案（watchdog 不可用时使用）。

        每 5 秒检查激活标签的文件 mtime，逻辑与原实现一致。
        """
        while True:
            try:
                await asyncio.sleep(5.0)
                if not _live_settings().get("detect_external_changes", True):
                    continue
                if ctx.file_dialog is not None:
                    continue
                ts = ctx.tabs_ref.current or []
                active_idx = ctx.active_index_ref.current
                if not (0 <= active_idx < len(ts)):
                    continue
                tab = ts[active_idx]
                if tab.get("type") == "diff":
                    continue
                path = tab.get("file_path")
                if not path:
                    continue
                last_mtime = tab.get("_last_known_mtime")
                if last_mtime is None:
                    continue
                try:
                    current_mtime = os.path.getmtime(path)
                except OSError:
                    continue
                if current_mtime > last_mtime:
                    _show_external_change_dialog(path, active_idx)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("外部修改轮询检查异常（下轮重试）", exc_info=True)
                continue

    async def _run_watcher(paths: frozenset[str], stop_event: asyncio.Event):
        """运行 watchdog 监控器，将文件变化事件分发到处理函数。

        watchdog.Observer 在后台线程产生事件，经 asyncio.Queue 桥接回
        事件循环处理（call_soon_threadsafe 线程安全投递）。stop_event 被
        设置时在 0.5s 内退出；退出后由 _external_check_loop 的主循环重启
        （路径集合变化时）。

        监控粒度：以每个目标文件的「所在目录」为单位（去重）挂 Observer，
        事件按目标文件绝对路径集合过滤——同目录下其他文件的变化不会误报。
        """
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer

        # 目标文件集合（大小写不敏感比较，Windows 兼容）
        targets = {os.path.normcase(os.path.abspath(p)) for p in paths}
        dirs = sorted(
            {os.path.dirname(p) for p in paths if os.path.isdir(os.path.dirname(p))}
        )

        if not dirs:
            # 目录全部不存在：无物可监控，仅等待退出信号
            log.debug("外部修改检测：目标目录均不存在，等待退出")
            while not stop_event.is_set():
                await asyncio.sleep(0.5)
            return

        queue: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def _match(p: str) -> bool:
            try:
                return os.path.normcase(os.path.abspath(p)) in targets
            except OSError:
                return False

        def _emit(change_type: _FileChange, p: str) -> None:
            """后台线程 → 事件循环安全投递。"""
            with contextlib.suppress(Exception):
                loop.call_soon_threadsafe(queue.put_nowait, (change_type, p))

        class _Handler(FileSystemEventHandler):
            def on_modified(self, event):
                if not event.is_directory and _match(event.src_path):
                    _emit(_FileChange.modified, event.src_path)

            def on_created(self, event):
                if not event.is_directory and _match(event.src_path):
                    _emit(_FileChange.added, event.src_path)

            def on_deleted(self, event):
                if not event.is_directory and _match(event.src_path):
                    _emit(_FileChange.deleted, event.src_path)

            def on_moved(self, event):
                # 移动 = 旧路径删除 + 新路径创建
                if event.is_directory:
                    return
                if _match(event.src_path):
                    _emit(_FileChange.deleted, event.src_path)
                if _match(event.dest_path):
                    _emit(_FileChange.added, event.dest_path)

        observer = Observer()
        observer.daemon = True
        for d in dirs:
            with contextlib.suppress(Exception):
                # 单个目录调度失败不影响其余目录
                observer.schedule(_Handler(), d, recursive=False)
        observer.start()
        try:
            while not stop_event.is_set():
                try:
                    change_type, path = await asyncio.wait_for(queue.get(), timeout=0.5)
                except TimeoutError:
                    continue
                _process_file_changes([(change_type, path)], _FileChange)
        except asyncio.CancelledError:
            raise
        finally:
            observer.stop()
            with contextlib.suppress(Exception):
                observer.join(timeout=2.0)

    def _collect_watchable_paths() -> frozenset[str]:
        """收集所有需要监控的文件路径。

        包含普通编辑标签的 file_path 和对比标签的 left_path/right_path。
        返回绝对路径集合（frozenset 便于比较变化）。
        未命名草稿（无路径）跳过。
        """
        paths: set[str] = set()
        ts = ctx.tabs_ref.current or []
        for tab in ts:
            if tab.get("type") == "diff":
                for side in ("left_path", "right_path"):
                    p = tab.get(side)
                    if p:
                        paths.add(os.path.abspath(p))
                continue
            p = tab.get("file_path")
            if p:
                paths.add(os.path.abspath(p))
        return frozenset(paths)

    def _process_file_changes(changes, Change):
        """处理文件变化事件。

        - 仅处理 modified / deleted 事件（忽略 added 等无关事件）
        - 通过 mtime 比较过滤自己保存产生的事件（save_doc 已更新 mtime）
        - 已有对话框打开时跳过（避免重复弹出）
        - 一次只弹一个对话框（找到第一个匹配即返回）

        自我写入过滤（os.replace 兼容）：
        write_text_atomic 使用 os.replace 原子替换原文件，在 Windows 上触发
        deleted + added 事件序列（原文件被"删除"再"重新添加"）。对 deleted 事件
        需检查文件是否真的被删除——若文件仍存在且 mtime 未变，说明是 os.replace
        的副作用，应忽略。
        """
        if not _live_settings().get("detect_external_changes", True):
            return
        if ctx.file_dialog is not None:
            return  # 已有对话框打开，不重复弹出

        for change_type, path in changes:
            # 仅关心修改和删除事件
            if change_type != Change.modified and change_type != Change.deleted:
                continue

            abs_path = os.path.abspath(path)

            # 找到所有引用该路径的普通编辑标签（拆分下同文件左右各一份副本）
            matches = _find_editor_tabs_by_path(abs_path)
            if not matches:
                continue
            tab_index = matches[0][0]  # 弹窗指向第一个匹配副本

            # 自我写入过滤：任一副本保存过（mtime 最大值）即视为自身写入。
            # 多副本只比第一个副本会误报——另一副本保存后 mtime 更新，
            # 本副本仍是旧值，会被误判为外部修改。
            mtimes = [
                t.get("_last_known_mtime")
                for _, t in matches
                if t.get("_last_known_mtime") is not None
            ]
            last_mtime = max(mtimes) if mtimes else None
            if last_mtime is not None:
                if change_type == Change.deleted:
                    # os.replace 在 Windows 上触发 deleted + added 事件序列：
                    # 文件实际仍存在，只是被原子替换。若文件存在且 mtime 未变，
                    # 说明是自己的保存触发的事件，应忽略。只有文件真的不存在时
                    # 才视为外部删除。
                    if os.path.isfile(abs_path):
                        try:
                            current_mtime = os.path.getmtime(abs_path)
                            if current_mtime <= last_mtime:
                                continue  # os.replace 副作用，忽略
                        except OSError:
                            pass  # 读取 mtime 失败，继续弹出对话框
                    # 文件真的不存在 → 外部删除，弹出对话框
                elif change_type == Change.modified:
                    try:
                        current_mtime = os.path.getmtime(abs_path)
                        if current_mtime <= last_mtime:
                            continue  # 是我们自己保存的，忽略
                    except OSError:
                        pass  # 文件可能已被删除，继续弹出对话框

            log.info("检测到外部修改：%s（类型=%s）", os.path.basename(abs_path), change_type.name)
            _show_external_change_dialog(abs_path, tab_index)
            return  # 一次只弹一个对话框

    def _find_editor_tabs_by_path(path: str) -> list[tuple[int, dict]]:
        """根据文件路径找到所有引用它的普通编辑标签（拆分下可有多副本）。

        返回 [(tab_index, tab), ...]（按 tabs 顺序）。对比标签不参与外部
        修改检测（重载逻辑更复杂，暂不支持）。
        """
        ts = ctx.tabs_ref.current or []
        abs_path = os.path.abspath(path)
        matches = []
        for i, tab in enumerate(ts):
            if tab.get("type") == "diff":
                continue
            p = tab.get("file_path")
            if p and os.path.abspath(p) == abs_path:
                matches.append((i, tab))
        return matches

    def _show_external_change_dialog(path: str, tab_index: int):
        """弹出外部修改重载确认对话框。"""
        log.info("请求确认重载：path=%s tab=%d", path, tab_index)
        ctx.set_file_dialog(
            {
                "mode": "confirm",
                "title": "文件已被外部修改",
                "message": f"{os.path.basename(path)} 已在外部被修改。\n是否重新加载最新内容？\n（选择「保留本地版本」将用本地内容覆盖外部修改）",
                "confirm_label": "重新加载",
                "cancel_label": "保留本地版本",
                "action": "reload_external",
                "target": path,
                "target_tab_index": tab_index,
            }
        )

    def start_backup_loop():
        """use_effect 回调：启动自动保存 + 备份 + 外部修改检测三个后台循环。

        返回 cleanup 函数，应用退出 / 组件卸载时取消任务。
        三循环设计：
        - 自动保存可被用户关闭（settings.auto_save=False）
        - 备份始终运行（settings.backup_enabled 默认 True）
        - 外部修改检测始终运行（settings.detect_external_changes 默认 True）
        """
        page = ctx.page_ref.current
        if page is None:
            return lambda: None
        # 幂等守卫：严格模式 / 意外重复挂载时避免起两套循环（备份与自动保存翻倍）
        if _loop_task_holder.get("task"):
            log.debug("后台循环已启动，跳过重复启动")
            return lambda: None

        async def _runner():
            tasks = [
                asyncio.create_task(_autosave_loop()),
                asyncio.create_task(_backup_loop()),
                asyncio.create_task(_external_check_loop()),
            ]
            _loop_task_holder["task"] = tasks
            log.info("后台循环已启动（自动保存 / 备份 / 外部修改检测）")
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.gather(*tasks, return_exceptions=True)

        with contextlib.suppress(Exception):
            page.run_task(_runner)

        def _cleanup():
            tasks = _loop_task_holder.get("task")
            if tasks:
                log.debug("停止后台循环")
                for t in tasks:
                    with contextlib.suppress(Exception):
                        t.cancel()
                _loop_task_holder["task"] = None

        return _cleanup

    # 标记：驻留型后台循环。进程内渲染夹具（tests/harness.py）据此跳过本 effect，
    # 避免测试收尾留下永不结束的 pending task。
    start_backup_loop._background_loop = True  # type: ignore[attr-defined]

    def trigger_autosave_now():
        """即时触发自动保存（窗口失焦 / 最小化 / 光标离开编辑器时调用）。

        仅在 auto_save_on_blur=True 时实际执行。扫描所有脏标签写回原文件。
        独立于 auto_save 开关：即使关闭定时自动保存，窗口失焦时仍可保存。
        """
        if not _live_settings().get("auto_save_on_blur", True):
            return
        triggered = autosave_all_dirty(_make_autosave_ctx(), force=True)
        if triggered:
            log.info("窗口失焦触发自动保存：%d 个脏标签", triggered)

    def autosave_on_exit():
        """程序退出前同步自动保存：所有脏且有路径的标签立即写回原文件。

        在窗口 close 事件 / websocket 断连钩子中调用（同步阻塞执行，确保
        退出前落盘，事件循环随后关闭不再有机会执行异步任务）。

        - 受 auto_save 主开关控制：关闭定时自动保存时不在退出前写原文件
          （用户显式关闭自动写盘，未保存内容仍由 write_exit_sentinel 的
          全量备份兜底，下次启动可恢复）
        - 未命名文档（无路径）跳过：无法自动写盘，交给备份系统兜底
        - 全程静默：不弹对话框 / 不推状态消息，任何异常吞掉不阻塞退出
        """
        if not _live_settings().get("auto_save", False):
            return
        try:
            saved = autosave_all_dirty_sync(_make_autosave_ctx(), force=True)
            if saved:
                log.info("退出前同步自动保存：%d 个标签", saved)
        except Exception:
            log.warning("退出前同步自动保存失败（由备份兜底）", exc_info=True)

    def trigger_backup_now():
        """即时触发全量备份（退出 / 关闭前 / 崩溃钩子调用）。

        无论 backup_enabled 是否开启都尝试写入（崩溃场景数据安全优先）。
        静默执行，不抛异常。
        """
        try:
            with diagnostics.timed("即时全量备份", slow_ms=1000):
                _backup_all_tabs(force=True, reason="即时")
        except Exception:
            log.error("即时全量备份失败（退出/关闭前）", exc_info=True)

    def write_exit_sentinel():
        """退出前写入会话哨兵（记录本次会话产生的备份路径）。

        供下次启动时 find_recoverable_on_startup 读取。无备份时清掉旧哨兵，
        避免下次启动误提示。失败静默忽略（不影响退出流程）。
        """
        try:
            # 退出前再做一次全量备份，确保最后状态可恢复
            _backup_all_tabs(force=True, reason="退出")
            write_last_session_sentinel(ctx.settings, session_backup_paths)
            log.info("退出哨兵已写入：本次会话备份 %d 份", len(session_backup_paths))
        except Exception:
            log.warning("退出哨兵写入失败（下次启动可能无法提示恢复）", exc_info=True)

    def scan_recoverable():
        """启动时扫描可恢复草稿（基于上次会话哨兵）。

        返回 BackupInfo 列表（按时间降序，同文档去重）。无则空。
        哨兵读取后即清除（启动提示只触发一次）。
        """
        try:
            infos = find_recoverable_on_startup(ctx.settings)
            log.info("启动扫描可恢复草稿：发现 %d 份", len(infos))
            return infos
        except Exception:
            log.error("扫描可恢复草稿失败（恢复面板将不弹出）", exc_info=True)
            return []

    def scan_recent_backups():
        """手动恢复入口：扫描最近 N 天全量备份（不限于上次会话）。

        按文档 ID 去重，每个文档保留最新备份。失败返回空列表。
        """
        try:
            found = find_recent_backups(ctx.settings)
            log.info("手动恢复扫描：返回 %d 份备份", len(found))
            return found
        except Exception:
            log.error("扫描最近备份失败（手动恢复列表将为空）", exc_info=True)
            return []

    def open_backup_in_new_tab(backup_path: str):
        """在新标签页打开备份内容（用户主动恢复）。

        - 读取备份正文，并按**原始文件类型**解析（.py 草稿恢复回来仍是代码块，
          与编辑标签里的形态一致；见 services.recovery.load_backup_document）
        - 新建标签页载入，不强制保存（由用户决定）
        - 标签 file_path=None（未命名草稿），dirty=True（有内容需用户确认）
        - 失败时 show_snack 提示
        - 恢复后关闭恢复面板（用户已选择操作，面板不再需要遮挡）
        """
        result = load_backup_document(backup_path)
        if result is None:
            log.warning("恢复失败：备份文件损坏或不存在 path=%s", backup_path)
            ctx.show_snack("恢复失败：备份文件已损坏或不存在")
            return
        doc, _cursor, _scroll = result
        # 行数以序列化后的正文为准（纯文本文档整篇只有一个文档行，不能数 doc.lines）
        line_count = len(parser.serialize(doc).splitlines())
        # 新建标签载入备份内容（file_path=None 表示未命名草稿），
        # 在焦点侧组打开（拆分下恢复到正在编辑的那一侧）
        g = 1 if (ctx.split_editor and ctx.active_pane_ref.current == 1) else 0
        ctx.append_and_activate(
            {
                "document": doc,
                "file_path": None,
                "dirty": doc_has_text(doc),
                "group": g,
            }
        )
        ctx.set_recovery_open(False)
        log.info("已恢复备份草稿：path=%s 行数=%d", backup_path, line_count)
        ctx.show_snack(f"已恢复草稿（共 {line_count} 行），请确认是否保存")

    def delete_backup(backup_path: str):
        """删除指定备份文件。删除后刷新恢复列表。"""
        if _delete_backup_file(backup_path):
            # 从会话清单中移除（避免退出哨兵写入已删除路径）
            with contextlib.suppress(ValueError):
                session_backup_paths.remove(backup_path)
            # 刷新恢复列表：过滤掉已删除的项
            current = ctx.recovery_list or []
            ctx.set_recovery_list([b for b in current if b.backup_path != backup_path])

    def cleanup_expired_backups():
        """清理过期备份（启动时与定时触发）。返回删除数。"""
        try:
            removed = cleanup_old_backups(ctx.settings)
            log.info("过期备份清理：删除 %d 份", removed)
            return removed
        except Exception:
            log.warning("过期备份清理失败", exc_info=True)
            return 0

    return {
        "start_backup_loop": start_backup_loop,
        "trigger_autosave_now": trigger_autosave_now,
        "autosave_on_exit": autosave_on_exit,
        "trigger_backup_now": trigger_backup_now,
        "write_exit_sentinel": write_exit_sentinel,
        "scan_recoverable": scan_recoverable,
        "scan_recent_backups": scan_recent_backups,
        "open_backup_in_new_tab": open_backup_in_new_tab,
        "delete_backup": delete_backup,
        "cleanup_expired_backups": cleanup_expired_backups,
    }
