"""文件对话框控制器测试（app._file_dialogs）。

覆盖：
- open_input_dialog：每次弹窗 instance 递增（作为 FileActionDialog 的 key
  触发重挂载，重置输入框 state）；新建文件/文件夹 input_value 为空，
  重命名保留当前文件名
- open_delete_dialog：confirm 模式携带递增 instance
"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cs_markdown_editor.parser as parser
from cs_markdown_editor.app._file_dialogs import build_file_dialogs


def _make_ctx():
    """最小 ctx：open_input_dialog / open_delete_dialog 仅写 file_dialog state。"""
    return SimpleNamespace(set_file_dialog=MagicMock())


def test_open_input_dialog_instance_increases_and_value_reset():
    """每次弹窗 instance 递增；新建文件/文件夹 input_value 为空（不保留上次输入）。"""
    ctx = _make_ctx()
    cbs = build_file_dialogs(ctx)

    cbs["open_input_dialog"](
        "new_file", "新建文件", "icon", "文件名", "输入文件名", "",
        "在 D:/x 创建", "创建", "D:/x",
    )
    first = ctx.set_file_dialog.call_args[0][0]
    assert first["mode"] == "input"
    assert first["action"] == "new_file"
    assert first["input_value"] == ""
    assert first["instance"] >= 1

    # 连续再次打开新建对话框：instance 递增 → 组件 key 变化 → 输入框重挂载重置
    cbs["open_input_dialog"](
        "new_folder", "新建文件夹", "icon", "文件夹名", "输入文件夹名", "",
        "在 D:/x 创建", "创建", "D:/x",
    )
    second = ctx.set_file_dialog.call_args[0][0]
    assert second["instance"] == first["instance"] + 1
    assert second["input_value"] == ""


def test_open_input_dialog_rename_keeps_current_name():
    """重命名保留当前文件名作为默认值（仅新建场景重置为空）。"""
    ctx = _make_ctx()
    cbs = build_file_dialogs(ctx)
    cbs["open_input_dialog"](
        "rename", "重命名", "icon", "新名称", "输入新名称", "old.md",
        "位置：D:/x", "重命名", "D:/x/old.md",
    )
    state = ctx.set_file_dialog.call_args[0][0]
    assert state["action"] == "rename"
    assert state["input_value"] == "old.md"
    assert state["instance"] >= 1


def test_open_delete_dialog_has_instance():
    """删除确认对话框同样携带递增 instance（key 重挂载，无输入残留问题）。"""
    ctx = _make_ctx()
    cbs = build_file_dialogs(ctx)
    cbs["open_delete_dialog"]("D:/x/a.md", False)
    state = ctx.set_file_dialog.call_args[0][0]
    assert state["mode"] == "confirm"
    assert state["action"] == "delete"
    assert state["instance"] >= 1


def test_reload_external_switches_to_tab(tmp_path):
    """外部修改「重新加载」：文档刷新为磁盘最新内容、清脏，并切换到对应文件。"""
    f = tmp_path / "a.md"
    f.write_text("外部新内容\n第二行", encoding="utf-8")
    tab = {
        "type": "editor",
        "file_path": str(f),
        "document": None,
        "dirty": True,
        "_last_known_mtime": None,
    }
    ctx = SimpleNamespace(
        file_dialog={
            "mode": "confirm",
            "action": "reload_external",
            "target": str(f),
            "target_tab_index": 0,
        },
        tabs_ref=SimpleNamespace(current=[tab]),
        set_file_dialog=MagicMock(),
        set_tabs=MagicMock(),
        bump_tab_session=MagicMock(),
        select_tab=MagicMock(),
        show_snack=MagicMock(),
        page_ref=SimpleNamespace(current=None),
    )
    cbs = build_file_dialogs(ctx)
    cbs["on_file_dialog_confirm"]()

    # 标签文档已刷新为磁盘内容并清脏
    new_tab = ctx.tabs_ref.current[0]
    assert new_tab["dirty"] is False
    assert new_tab["file_path"] == str(f)
    body = parser.serialize(new_tab["document"])
    assert "外部新内容" in body
    assert "第二行" in body
    assert new_tab["_last_known_mtime"] == f.stat().st_mtime
    # 重新加载后切换到对应文件
    ctx.select_tab.assert_called_once_with(0)


def test_force_save_action_dispatches_async_handler():
    """保存失败弹窗点「强制保存」：交给 run_task 的 handler 必须是协程函数。

    回归：``page.run_task(ctx.force_save_doc, ...)`` 曾因 force_save_doc 是同步
    函数直接抛 ``TypeError: handler must be a coroutine function``。
    """
    import asyncio
    import inspect as _inspect

    called: list[int | None] = []

    async def force_save_doc(tab_index):
        called.append(tab_index)
        return True

    class _Page:
        def __init__(self):
            self.coros = []

        def run_task(self, handler, *args):
            # flet 的真实约束：handler 不是协程函数直接抛 TypeError
            if not _inspect.iscoroutinefunction(handler):
                raise TypeError("handler must be a coroutine function")
            self.coros.append(handler(*args))

    page = _Page()
    ctx = SimpleNamespace(
        file_dialog={"mode": "confirm", "action": "force_save", "target_tab_index": 0},
        set_file_dialog=MagicMock(),
        page_ref=SimpleNamespace(current=page),
        force_save_doc=force_save_doc,
    )
    cbs = build_file_dialogs(ctx)
    cbs["on_file_dialog_confirm"]()

    assert page.coros, "未调度强制保存任务"
    asyncio.run(page.coros[0])
    assert called == [0]


def test_force_save_action_tolerates_sync_handler():
    """装配未就绪时 force_save_doc 的默认实现是同步 lambda：不崩溃、不白屏。"""
    import asyncio

    class _Page:
        def __init__(self):
            self.coros = []

        def run_task(self, handler, *args):
            self.coros.append(handler(*args))

    page = _Page()
    ctx = SimpleNamespace(
        file_dialog={"mode": "confirm", "action": "force_save", "target_tab_index": 0},
        set_file_dialog=MagicMock(),
        page_ref=SimpleNamespace(current=page),
        force_save_doc=lambda tab_index: False,
    )
    cbs = build_file_dialogs(ctx)
    cbs["on_file_dialog_confirm"]()

    assert page.coros
    asyncio.run(page.coros[0])


# ---- 对话框按钮可读性：文字与背景对比度 ----
def _relative_luminance(hex_color: str) -> float:
    if hex_color == "white":
        hex_color = "#FFFFFF"
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))

    def _lin(ch: float) -> float:
        return ch / 12.92 if ch <= 0.03928 else ((ch + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast(fg: str, bg: str) -> float:
    a, b = _relative_luminance(fg), _relative_luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def test_confirm_button_text_contrast_meets_aa():
    """删除（危险）与普通确认按钮都是白字 + 深底，对比度 ≥ 4.5:1。

    回归：危险按钮曾把文字色与背景色都设为同一个红，文字直接不可见。
    """
    import ui

    from cs_markdown_editor.views.file_dialogs import (
        _DANGER_BG,
        _DANGER_COLOR,
        _confirm_button_colors,
    )

    assert _DANGER_BG.lower() != _DANGER_COLOR.lower()
    for mode in (ui.ThemeMode.LIGHT, ui.ThemeMode.DARK):
        for danger in (True, False):
            fg, bg = _confirm_button_colors(danger, mode)
            assert _contrast(fg, bg) >= 4.5, (mode, danger, fg, bg)


def test_dialog_secondary_button_text_contrast_meets_aa():
    """弹窗次级按钮（取消/跳过等）文字在工具栏底上 ≥ 4.5:1。"""
    from cs_markdown_editor.styles import get_colors

    import ui

    for mode in (ui.ThemeMode.LIGHT, ui.ThemeMode.DARK):
        c = get_colors(mode)
        assert _contrast(c.muted_strong, c.toolbar_bg) >= 4.5, (
            mode, c.muted_strong, c.toolbar_bg
        )
