"""状态栏「源码」开关测试（源码模式切换 + 状态同步）。

验证：
- 状态栏右侧（拆分开关右边）默认显示「源码: 关」；
- 点击「源码: 关」→ 进入源码模式，状态栏显示「源码: 开」，编辑器渲染 RawEditor；
- 再点 → 退出源码模式，状态栏回到「源码: 关」；
- 不经状态栏的切换（EditorActions.toggle_raw，对应 Ctrl+/）也会同步到状态栏。
"""

import sys
from pathlib import Path

import pytest
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.app import App
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".status-raw-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"


@pytest.fixture(autouse=True)
def _isolate_settings(monkeypatch):
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SETTINGS_FILE))


def _texts(h) -> list[str]:
    return [
        n.value for n in walk(h.tree)
        if isinstance(n, ft.Text) and isinstance(getattr(n, "value", None), str)
    ]


def _raw_toggle(h):
    """状态栏「源码」项：子树里带 "源码" 文本的可点击控件。"""
    for b in h.buttons():
        if any(
            isinstance(n, ft.Text)
            and isinstance(getattr(n, "value", None), str)
            and n.value.startswith("源码")
            for n in walk(b)
        ):
            return b
    raise AssertionError("没找到状态栏「源码」项")


def _has_raw_editor(h) -> bool:
    """源码视图 = RawEditor 内的多行 TextField。"""
    return any(
        isinstance(n, ft.TextField) and getattr(n, "multiline", False)
        for n in walk(h.tree)
    )


def test_status_bar_raw_toggle_roundtrip():
    _SETTINGS_FILE.unlink(missing_ok=True)
    h = RenderHarness()
    h.render(App)
    try:
        assert not _has_raw_editor(h), "初始不应处于源码模式"
        assert "源码: 关" in _texts(h), "状态栏缺少「源码: 关」"

        # 位置：在「拆分」开关的右侧（同一行内索引更大）
        bar = next(
            b for b in h.find(lambda n: isinstance(n, ft.Row))
            if "行 " in " ".join(
                n.value for n in walk(b)
                if isinstance(n, ft.Text) and isinstance(getattr(n, "value", None), str)
            )
        )
        labels = [
            n.value for n in walk(bar)
            if isinstance(n, ft.Text) and isinstance(getattr(n, "value", None), str)
        ]
        split_i = next(i for i, t in enumerate(labels) if t.startswith("拆分"))
        raw_i = next(i for i, t in enumerate(labels) if t.startswith("源码"))
        assert raw_i == split_i + 1, f"「源码」应紧邻「拆分」右侧：{labels}"

        toggle = _raw_toggle(h)
        h.interact(lambda: toggle.on_click(None))
        assert "源码: 开" in _texts(h), "点击后状态栏未变为「源码: 开」"
        assert "源码: 关" not in _texts(h)
        assert _has_raw_editor(h), "点击后未进入源码编辑视图"

        toggle = _raw_toggle(h)
        h.interact(lambda: toggle.on_click(None))
        assert "源码: 关" in _texts(h), "再次点击后状态栏未回到「源码: 关」"
        assert not _has_raw_editor(h), "再次点击后未退出源码视图"

        # 非状态栏路径切换（Ctrl+/ 走 EditorActions.toggle_raw）也要同步
        handler = h.page.on_keyboard_event
        ctx = next(
            c.cell_contents for c in handler.__closure__
            if type(c.cell_contents).__name__ == "AppContext"
        )
        h.interact(lambda: ctx.nav_ref.current.toggle_raw())
        assert "源码: 开" in _texts(h), "EditorActions.toggle_raw 后状态栏未同步"
        h.interact(lambda: ctx.nav_ref.current.toggle_raw())
        assert "源码: 关" in _texts(h), "再次 toggle_raw 后状态栏未同步"
    finally:
        h.dispose()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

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


def test_split_mode_raw_toggle_tracks_active_pane():
    """拆分下源码开关跟随焦点视口：切到另一侧应显示那一侧的状态。"""
    _SETTINGS_FILE.unlink(missing_ok=True)
    h = RenderHarness()
    h.render(App)
    try:
        handler = h.page.on_keyboard_event
        ctx = next(
            c.cell_contents for c in handler.__closure__
            if type(c.cell_contents).__name__ == "AppContext"
        )
        split = _split_toggle(h)
        h.interact(lambda: split.on_click(None))
        assert "拆分: 开" in _texts(h)
        # 拆分聚焦新打开的右视口（VSCode「向右拆分」语义）
        assert ctx.host_ref.current.active_pane == 1
        assert "源码: 关" in _texts(h)

        # 右视口打开源码
        toggle = _raw_toggle(h)
        h.interact(lambda: toggle.on_click(None))
        assert "源码: 开" in _texts(h)

        # 切到左视口（未开源码）：状态栏应显示左视口的「关」
        h.interact(lambda: ctx.set_active_pane(0))
        assert "源码: 关" in _texts(h), "切换焦点视口后状态栏未跟随左侧状态"

        # 左视口打开源码，再切回右视口：显示右侧仍为「开」
        toggle = _raw_toggle(h)
        h.interact(lambda: toggle.on_click(None))
        assert "源码: 开" in _texts(h)
        h.interact(lambda: ctx.set_active_pane(1))
        assert "源码: 开" in _texts(h)
    finally:
        h.dispose()
