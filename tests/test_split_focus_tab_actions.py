"""拆分模式下焦点切换与「当前标签」类操作（Ctrl+W 等）对齐。

回归场景：拆分开启后，标签焦点原本在左侧；用户把焦点/光标移到右侧编辑器
（右侧成为主编辑器）再按 Ctrl+W，应关闭右侧标签而不是左侧标签。

根因：set_active_pane 只更新 active_pane，不同步 active_index；而 Ctrl+W /
Ctrl+S / 关闭当前标签等以 active_index_ref 为「当前标签」的逻辑就会错位。
"""

import os
import sys
import types
from pathlib import Path

import pytest
from ui import ft

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.app import App
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".split-focus-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"


@pytest.fixture(autouse=True)
def _isolate_settings(monkeypatch):
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SETTINGS_FILE))


def _app_ctx(h):
    handler = h.page.on_keyboard_event
    return next(
        c.cell_contents for c in handler.__closure__
        if type(c.cell_contents).__name__ == "AppContext"
    )


def _split_toggle(h):
    for b in h.buttons():
        if any(
            isinstance(n, ft.Text)
            and isinstance(getattr(n, "value", None), str)
            and n.value.startswith("拆分")
            for n in walk(b)
        ):
            return b
    raise AssertionError("没找到状态栏「拆分」项")


def _press(h, key, ctrl=False):
    handler = h.page.on_keyboard_event
    event = types.SimpleNamespace(key=key, ctrl=ctrl, shift=False, alt=False, meta=False)
    h.interact(handler, event)


def test_ctrl_w_closes_focused_right_tab_after_focus_moves_to_right():
    _SETTINGS_FILE.unlink(missing_ok=True)
    h = RenderHarness()
    h.render(App)
    try:
        ctx = _app_ctx(h)
        split = _split_toggle(h)
        h.interact(lambda: split.on_click(None))

        tabs = ctx.tabs_ref.current
        assert len(tabs) == 2, f"拆分后应有左右两个标签，实际 {len(tabs)}"
        left_tab, right_tab = tabs[0], tabs[1]
        assert left_tab["group"] == 0 and right_tab["group"] == 1

        # 焦点先回到左侧（模拟用户点左侧标签），再聚焦/编辑右侧文档
        h.interact(lambda: ctx.set_active_pane(0))
        assert ctx.active_index_ref.current == 0
        h.interact(lambda: ctx.set_active_pane(1))
        assert ctx.active_pane_ref.current == 1
        # 不变式：active_index 跟随焦点侧组的激活标签
        assert ctx.active_index_ref.current == 1, "聚焦右侧后 active_index 未同步到右组"

        # Ctrl+W 应关闭右侧（当前聚焦）标签，左侧标签保留
        _press(h, "W", ctrl=True)
        remaining = ctx.tabs_ref.current
        assert len(remaining) == 1, f"Ctrl+W 后应只剩左侧标签，实际 {len(remaining)}"
        assert remaining[0] is left_tab, "Ctrl+W 错关成了左侧标签"
        assert remaining[0].get("_tid") != right_tab.get("_tid")
    finally:
        h.dispose()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
