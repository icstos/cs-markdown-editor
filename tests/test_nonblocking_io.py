"""「长任务不占 UI 线程」护栏：保存 / 导出 / 字数统计必须在后台线程执行。

为什么单独成文件：这三条路径的耗时都是 **O(全文) 或子进程**，而它们都写在
``async def`` 里。``async`` 只说明"可被调度"，不说明"不阻塞"——把同步 IO 留在
协程里，事件循环（= Flet 主线程）会被整段占住：心跳停摆、看门狗报"界面未响应"、
鼠标连拖动都不跟手。本文件用「记录执行线程」的方式把这类退化变成机器可验的断言。

三类被守护的路径（逐一对应一个曾经的真实阻塞点）：

1. ``save_doc`` / ``save_as_doc`` / 对比标签单侧保存 → 覆盖前备份 + 原子写盘
2. ``export_doc`` → HTML 渲染 / pandoc 子进程（秒级）
3. 状态栏字数统计 ``_compute_counts`` → serialize + 正则扫全文（20k 行 52ms）

判据：被监测的同步函数**不得**在 ``MainThread`` 上执行。
"""

from __future__ import annotations

import asyncio
import inspect
import os
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.app as app_mod
import cs_markdown_editor.app._file_io_ops as fio
from cs_markdown_editor.models.document import BlockType, Document, Line, Segment, SegType

_MAIN = threading.main_thread()


@pytest.fixture(autouse=True)
def _restore_page_context():
    """还原 flet 的页面上下文。

    flet 的 ``Page.run_task`` 会在**调用线程**上 ``_context_page.set(page)`` 且不还原
    （真实应用里主线程就是事件循环，这个指针本来就该一直指向页面）。测试若在
    主线程触发 ``run_task``，这个指针会漏到后续用例里，让「无 Flet 上下文」的
    降级分支意外走到「有 page 但控件未挂载」的路径。这里用完即还原。
    """
    from tests._flet_internals import _context_page

    prev = _context_page.get(None)
    try:
        yield
    finally:
        _context_page.set(prev)


class _Ref:
    def __init__(self, value=None) -> None:
        self.current = value


def _doc(text: str = "hello") -> Document:
    line = Line(block_type=BlockType.PARAGRAPH, raw=text)
    line.segments = [Segment(SegType.TEXT, text, text)]
    return Document(lines=[line])


def _fake_ctx(tmp_path: Path, *, tab: dict | None = None):
    """``build_file_io_ops`` 所需的最小上下文（只用到读/写装配槽）。"""
    tab = tab or {
        "document": _doc(),
        "file_path": str(tmp_path / "a.md"),
        "dirty": True,
        "_last_known_mtime": os.path.getmtime(tmp_path / "a.md")
        if (tmp_path / "a.md").exists()
        else None,
    }
    tabs = [tab]
    status: list[tuple] = []
    ctx = types.SimpleNamespace(
        active_index_ref=_Ref(0),
        tabs_ref=_Ref(tabs),
        set_tabs=lambda ts: None,
        settings={"detect_external_changes": False, "backup_enabled": True, "recent_files": []},
        set_file_dialog=lambda d: None,
        show_snack=lambda msg: None,
        set_status_message=lambda msg, kind="info": status.append((msg, kind)),
        picker_holder=_Ref(None),
        bump_fs_version=lambda: None,
        update_setting=lambda k, v: None,
        is_diff_tab_ref=_Ref(False),
        document=tab["document"],
        file_path=tab["file_path"],
        status=status,
        tab=tab,
    )
    return ctx


# ---------------------------------------------------------------------------
# 1. 保存：备份 + 原子写盘
# ---------------------------------------------------------------------------


def test_save_doc_writes_off_main_thread(tmp_path, monkeypatch):
    """保存的两次写盘（覆盖前备份 / 原子写入）都在工作线程执行。"""
    target = tmp_path / "a.md"
    target.write_text("old", encoding="utf-8")
    ctx = _fake_ctx(tmp_path)
    seen: list[str] = []

    def _record(name):
        assert threading.current_thread() is not _MAIN, f"{name} 在主线程执行（会卡住 UI）"
        seen.append(name)

    real_atomic, real_read, real_backup = (
        fio.write_text_atomic,
        fio.read_text_auto,
        fio.write_backup,
    )

    def fake_atomic(path, text, encoding="utf-8"):
        _record("atomic")
        return real_atomic(path, text, encoding=encoding)

    def fake_read(path):
        _record("backup_read")
        return real_read(path)

    def fake_backup(settings, tab, content, *a, **kw):
        _record("backup_write")
        return real_backup(settings, tab, content, *a, **kw)

    monkeypatch.setattr(fio, "write_text_atomic", fake_atomic)
    monkeypatch.setattr(fio, "read_text_auto", fake_read)
    monkeypatch.setattr(fio, "write_backup", fake_backup)

    ok = asyncio.run(fio.build_file_io_ops(ctx)["save_doc"]())

    assert ok is True, "保存应成功"
    assert "atomic" in seen, "写盘没有发生"
    assert "backup_read" in seen and "backup_write" in seen, "覆盖前备份没有发生"
    assert target.read_text(encoding="utf-8") == "hello", "内容未落盘"


def test_save_as_doc_writes_off_main_thread(tmp_path, monkeypatch):
    """另存为：覆盖前备份 + 原子写入同样走工作线程。"""
    src = tmp_path / "a.md"
    src.write_text("old", encoding="utf-8")
    new = tmp_path / "b.md"
    new.write_text("existing", encoding="utf-8")
    ctx = _fake_ctx(tmp_path)

    class _Picker:
        async def save_file(self, **_kw):
            return str(new)

    ctx.picker_holder.current = _Picker()
    seen: list[str] = []

    def fake_atomic(path, text, encoding="utf-8"):
        assert threading.current_thread() is not _MAIN, "另存为的原子写入在主线程"
        seen.append(path)
        Path(path).write_text(text, encoding=encoding)

    monkeypatch.setattr(fio, "write_text_atomic", fake_atomic)
    monkeypatch.setattr(fio, "read_text_auto", lambda p: ("old", "\n"))
    monkeypatch.setattr(fio, "write_backup", lambda *a, **kw: str(tmp_path / "bk"))

    ok = asyncio.run(fio.build_file_io_ops(ctx)["save_as_doc"]())

    assert ok is True
    assert seen == [str(new)], f"写盘路径异常：{seen}"


def test_force_save_doc_is_async_and_runs_off_main_thread(tmp_path, monkeypatch):
    """「强制保存」必须是协程函数（page.run_task 要求）且写盘不占主线程。

    回归：force_save_doc 曾是同步函数，被 page.run_task 调度后单击「强制保存」
    立即抛 TypeError: handler must be a coroutine function（保存未执行）。
    """
    target = tmp_path / "a.md"
    target.write_text("old", encoding="utf-8")
    ctx = _fake_ctx(tmp_path)
    force = fio.build_file_io_ops(ctx)["force_save_doc"]

    assert inspect.iscoroutinefunction(force), "force_save_doc 必须是协程函数"

    real_write = fio.write_text
    seen: list[str] = []

    def spy_write(path, text, encoding="utf-8"):
        assert threading.current_thread() is not _MAIN, "强制保存写盘在主线程执行"
        seen.append(path)
        return real_write(path, text, encoding=encoding)

    monkeypatch.setattr(fio, "write_text", spy_write)
    monkeypatch.setattr(fio, "write_backup", lambda *a, **kw: None)

    ok = asyncio.run(force(0))

    assert ok is True
    assert seen == [str(target)], f"强制保存写盘路径异常：{seen}"
    assert target.read_text(encoding="utf-8") == "hello"
    assert ctx.tabs_ref.current[0]["dirty"] is False


# ---------------------------------------------------------------------------
# 2. 导出：HTML 渲染 / pandoc 子进程
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["html", "docx", "pdf"])
def test_export_runs_off_main_thread(tmp_path, monkeypatch, fmt):
    """导出（含 pandoc 子进程）不在主线程执行。"""
    ctx = _fake_ctx(tmp_path)
    out = tmp_path / f"out.{fmt}"
    ran: list[str] = []

    class _Picker:
        async def save_file(self, **_kw):
            return str(out)

    ctx.picker_holder.current = _Picker()

    def _fake_export(*_a, **_kw):
        assert threading.current_thread() is not _MAIN, f"{fmt} 导出在主线程执行"
        ran.append(fmt)
        out.write_text("x", encoding="utf-8")

    monkeypatch.setattr(fio, "export_to_html", _fake_export)
    monkeypatch.setattr(fio, "export_to_docx", _fake_export)
    monkeypatch.setattr(fio, "export_to_pdf", _fake_export)

    asyncio.run(fio.build_file_io_ops(ctx)["export_doc"](fmt))

    assert ran == [fmt], f"导出未执行（fmt={fmt}）"


# ---------------------------------------------------------------------------
# 3. 状态栏字数统计（真实 App 组件树）
# ---------------------------------------------------------------------------


def test_status_counts_computed_off_main_thread(tmp_path, monkeypatch):
    """字数统计（serialize + 全文正则）在后台线程计算，不阻塞事件循环。"""
    import cs_markdown_editor.config.settings as cs
    from tests.harness import RenderHarness

    cs.SETTINGS_PATH = str(tmp_path / "settings.json")
    real = app_mod._compute_counts
    calls: list[str] = []

    def spy(document):
        calls.append(threading.current_thread().name)
        assert threading.current_thread() is not _MAIN, "字数统计在主线程执行（会卡住 UI）"
        return real(document)

    monkeypatch.setattr(app_mod, "_compute_counts", spy)

    h = RenderHarness()
    try:
        h.render(app_mod.App)
        # 取 AppContext（全局菜单组件的 host ref 持有最新 ctx）
        host = None
        for node in h.find(lambda n: type(n).__name__ == "Component"):
            ref = node._state.last_kwargs.get("host")
            if ref is not None and getattr(ref, "current", None) is not None:
                host = ref.current
                break
        assert host is not None, "未找到 AppContext"

        host.schedule_status_count_update()
        deadline = time.monotonic() + 5.0
        while not calls and time.monotonic() < deadline:
            time.sleep(0.05)
        assert calls, "防抖后的字数统计没有触发"
    finally:
        h.dispose()
