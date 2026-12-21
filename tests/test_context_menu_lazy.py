"""文件功能区右键菜单「按需构建 + 页面浮层」护栏（参考标签右键效果，极速响应）。

背景与演进：
1. 最早每行预建一套原生 ``ContextMenu``（300 个文件 ≈ 1.5 万控件，首次渲染 ~1.2s）；
2. 随后改为「零尺寸共享 ContextMenu 载体 + effect 异步 open()」，菜单项按需构建，
   但响应仍要绕「右键 → 重渲染 Sidebar → effect → 异步 open → 原生弹窗动画」；
3. 现在与标签右键菜单（cs-ui ``AdvancedTabs``）同一路：右键只写 ``@ui.observable``
   的 ``FileMenuState`` → 仅浮层组件 ``FileContextMenuLayer`` 重渲染 → 由
   ``ui.use_float_layer`` 在页面 overlay 上直接画出面板（无原生弹窗开销），
   位置按指针并夹进视口。

本文件守护：
1. 未右键时不预建任何菜单控件 / 不调条目工厂，页面浮层为空；
2. 右键某行 → 才构该行条目 → 下一帧页面浮层出现同款面板（标签菜单同档：212 宽 /
   32 行高 / 8 分隔），位置在指针处并夹进视口；点菜单项先收起浮层再执行动作；
3. 点击浮层外遮罩（on_dismiss）后浮层移除、条目清空；
4. 行右键关闭后，空白区域右键仍能弹出空白区菜单（inner_active 已复位）。
"""

import inspect
import sys
import time
import types
from pathlib import Path
from unittest.mock import patch

import pytest
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.app import App
from cs_markdown_editor.styles import Radius
from cs_markdown_editor.views import _file_menu, _widgets
from cs_markdown_editor.views._menu_items import MENU_PANEL_PAD, MENU_WIDTH
from tests.harness import RenderHarness, invoke, walk

_SANDBOX = Path(__file__).resolve().parent / ".context-menu-lazy-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"


def _host(h: RenderHarness):
    for node in walk(h.tree):
        if type(node).__name__ == "Component":
            ref = node._state.last_kwargs.get("host")
            if ref is not None and getattr(ref, "current", None) is not None:
                return ref.current
    raise AssertionError("渲染树里找不到 AppContext")


def _settle(h: RenderHarness, rounds: int = 5, delay: float = 0.08) -> None:
    for _ in range(rounds):
        time.sleep(delay)
        h.pump()


@pytest.fixture
def app(monkeypatch, tmp_path):
    """真实 App + 临时工作区（3 个文件），侧边栏文件面板打开。"""
    _SETTINGS_FILE.unlink(missing_ok=True)
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SETTINGS_FILE))
    for name in ("alpha.md", "beta.md", "gamma.md"):
        (tmp_path / name).write_text(f"# {name}\n", encoding="utf-8")
    with patch(
        "cs_markdown_editor.services.ui_feedback.show_snack", lambda page, msg: None
    ):
        h = RenderHarness()
        h.render(App)
        _settle(h)
        ctx = _host(h)
        h.interact(
            lambda: ctx.set_settings(
                {
                    **ctx.settings,
                    "workspace_folder": str(tmp_path),
                    "sidebar_open": True,
                    "sidebar_panel": "files",
                }
            )
        )
        _settle(h)
        try:
            yield h, ctx, tmp_path
        finally:
            h.dispose()


def _row_trigger(h: RenderHarness, name: str):
    """含该文件名的行右键触发器（GestureDetector，同步回调）。"""
    for node in walk(h.tree):
        if (
            not isinstance(node, ft.GestureDetector)
            or node.on_secondary_tap_down is None
            or inspect.iscoroutinefunction(node.on_secondary_tap_down)
            or getattr(node.on_secondary_tap_down, "__name__", "")
            == "_on_blank_secondary_down"
        ):
            continue
        values = [getattr(n, "value", None) for n in walk(node)]
        if name in values:
            return node
    return None


def _sidebar_body(h: RenderHarness):
    """Sidebar 组件当前渲染出的视图控件（用于断言右键不重建 Sidebar 本体）。"""
    for node in walk(h.tree):
        if type(node).__name__ == "Component" and (
            getattr(getattr(node, "fn", None), "__name__", "") == "Sidebar"
        ):
            return node._b
    raise AssertionError("渲染树里找不到 Sidebar 组件")


def _blank_trigger(h: RenderHarness):
    """空白区右键触发器（Sync GestureDetector，回调名 ``_on_blank_secondary_down``）。"""
    for node in walk(h.tree):
        if (
            isinstance(node, ft.GestureDetector)
            and node.on_secondary_tap_down is not None
            and getattr(node.on_secondary_tap_down, "__name__", "")
            == "_on_blank_secondary_down"
        ):
            return node
    return None


def _evt(x: float = 120.0, y: float = 220.0):
    return types.SimpleNamespace(
        global_position=types.SimpleNamespace(x=x, y=y)
    )


def _overlay_stack(h: RenderHarness):
    """页面浮层里当前显示的菜单 Stack（无菜单时为 None）。"""
    for node in h.page.overlay:
        if isinstance(node, ft.Stack) and len(node.controls) >= 2:
            return node
    return None


def _overlay_panel(h: RenderHarness):
    stack = _overlay_stack(h)
    assert stack is not None, "页面浮层里应有菜单"
    return stack.controls[-1].content


def _overlay_position(h: RenderHarness) -> tuple[float, float]:
    stack = _overlay_stack(h)
    assert stack is not None
    box = stack.controls[-1]
    return float(box.left or 0), float(box.top or 0)


def _overlay_labels(h: RenderHarness) -> list[str]:
    panel = _overlay_panel(h)
    labels: list[str] = []
    for row in panel.content.controls:
        texts = [getattr(n, "value", None) for n in walk(row)]
        text_values = [v for v in texts if isinstance(v, str) and v]
        # 分隔线行里没有文字；普通行最后一个 Text 是标签
        if text_values:
            labels.append(text_values[-1])
    return labels


def _overlay_row(h: RenderHarness, label: str):
    """浮层面板里标签为 label 的那一行（可点击 Container）。"""
    panel = _overlay_panel(h)
    for row in panel.content.controls:
        if label in [getattr(n, "value", None) for n in walk(row)]:
            return row
    raise AssertionError(f"浮层菜单里找不到「{label}」")


def test_no_prebuilt_context_menu_before_right_click(app):
    """未右键时：树里没有任何原生 ContextMenu，也没有文件菜单条目预建。"""
    h, _ctx, _ws = app
    assert not [
        n for n in walk(h.tree) if isinstance(n, ft.ContextMenu)
    ], "文件功能区不应再挂原生 ContextMenu（改走页面浮层）"
    assert h.page.overlay == [], "未右键时页面浮层应为空"
    # 菜单文字不应随文件树常驻构建
    values = {getattr(n, "value", None) for n in walk(h.tree)}
    assert "选择以进行比较" not in values
    assert "打开文件位置" not in values


def test_right_click_row_builds_overlay_menu_at_pointer_and_action_works(app):
    """右键某行 → 才构条目 → 页面浮层出现在指针处 → 点项先收起再执行动作。"""
    h, _ctx, ws = app
    calls: list[tuple[str, bool]] = []
    real_factory = _file_menu.file_context_items

    def _spy(path, is_dir, on_action, compare_source=None):
        calls.append((path, is_dir))
        return real_factory(path, is_dir, on_action, compare_source)

    trigger = _row_trigger(h, "alpha")
    assert trigger is not None, "找不到 alpha 行的右键触发器"
    sidebar_before = _sidebar_body(h)

    with patch.object(_file_menu, "file_context_items", _spy):
        h.interact(invoke, trigger.on_secondary_tap_down, _evt(120.0, 220.0))
        assert _sidebar_body(h) is sidebar_before, (
            "右键只应重渲染浮层组件；Sidebar 本体 / 文件树不跟着重建（极速响应）"
        )
        assert len(calls) == 1 and calls[0][0].endswith("alpha.md"), calls
        labels = _overlay_labels(h)
        assert labels[0] == "打开" and labels[-1] == "删除", labels
        assert "重命名" in labels and "选择以进行比较" in labels

        # 指针位置（页面尺寸未知时原样贴合指针；已知时夹进视口）
        px, py = _overlay_position(h)
        assert (px, py) == pytest.approx((120.0, 220.0))

        # 点「打开」：浮层先收起，动作照常打开该文件
        row_open = _overlay_row(h, "打开")
        h.interact(invoke, row_open.on_click, None)
        assert _overlay_stack(h) is None, "点击条目后浮层应收起"
        _settle(h, rounds=12, delay=0.1)  # 打开文件是异步读盘 → 多等几拍
        assert _host(h).file_path == str(ws / "alpha.md")


def test_overlay_menu_clamps_position_into_viewport(app):
    """面板位置按标签菜单同口径夹进视口（右下角放不下时向回缩，保留 8px 边距）。"""
    h, _ctx, _ws = app
    h.page.width = 500
    h.page.height = 600
    trigger = _row_trigger(h, "beta")
    h.interact(invoke, trigger.on_secondary_tap_down, _evt(495.0, 595.0))

    panel = _overlay_panel(h)
    # 面板高度 = 上下内边距 + 10 行×32 + 4 条分隔×8 = 360（用于夹进视口）
    height = 2 * MENU_PANEL_PAD + 10 * 32 + 4 * 8  # = 360
    assert panel.width == MENU_WIDTH
    assert len(panel.content.controls) == 14
    assert panel.border_radius == Radius.LG
    assert panel.bgcolor == ft.Colors.SURFACE_CONTAINER_LOWEST
    assert panel.content.spacing == 0

    px, py = _overlay_position(h)
    assert px == pytest.approx(500 - MENU_WIDTH - 8)
    assert py == pytest.approx(600 - height - 8)


def test_dismiss_removes_overlay_and_then_blank_menu_still_opens(app):
    """点击外部（on_dismiss）→ 浮层移除；随后右键空白区仍能弹出空白区菜单。"""
    h, _ctx, _ws = app
    trigger = _row_trigger(h, "beta")
    h.interact(invoke, trigger.on_secondary_tap_down, _evt())
    assert _overlay_stack(h) is not None, "右键后应出现菜单浮层"

    stack = _overlay_stack(h)
    barrier = stack.controls[0]
    assert barrier.on_click is not None
    h.interact(invoke, barrier.on_click, None)
    assert _overlay_stack(h) is None, "点击浮层外遮罩后应收起"
    assert h.page.overlay == [], "收起后浮层节点应从 page.overlay 摘除"

    blank_gd = _blank_trigger(h)
    assert blank_gd is not None, "找不到空白区右键触发器"
    h.interact(invoke, blank_gd.on_secondary_tap_down, _evt(50.0, 600.0))
    labels = _overlay_labels(h)
    assert labels == ["新建文件", "新建文件夹", "复制路径", "打开文件位置"], labels
    px, py = _overlay_position(h)
    assert (px, py) == pytest.approx((50.0, 600.0))


def test_row_trigger_gd_sets_flag_and_reports_event():
    """`_wrap_context_menu` 触发器：右键 → 置 inner_active、先聚焦该行、上报事件。"""
    state = {"inner_active": False}
    got: list = []
    focused: list = []
    gd = _widgets._wrap_context_menu(
        ft.Container(),
        lambda e: got.append(e),
        menu_state=state,
        on_focus=lambda: focused.append(1),
    )
    assert isinstance(gd, ft.GestureDetector)
    evt = _evt(1.0, 2.0)
    gd.on_secondary_tap_down(evt)
    assert got == [evt]
    assert state["inner_active"] is True
    assert focused == [1]
    # 触发器本身不携带菜单项（菜单由浮层在右键时按需构建）
    assert not hasattr(gd, "secondary_items")


def test_blank_trigger_skips_when_row_flag_set():
    """空白区触发器：行右键已置位 inner_active 时跳过并复位（不双弹菜单）。"""
    state = {"inner_active": True}
    got: list = []
    gd = _widgets._wrap_blank_context_menu(
        ft.Container(), lambda e: got.append(e), state
    )
    gd.on_secondary_tap_down(_evt(1.0, 2.0))
    assert got == []
    assert state["inner_active"] is False


def test_file_menu_state_is_observable_not_widget_state():
    """菜单状态是 @ui.observable 小对象（只驱动浮层组件重渲染，Sidebar 不重建）。"""
    assert hasattr(_file_menu.FileMenuState, "subscribe"), (
        "FileMenuState 应是 @ui.observable（右键只通知浮层组件）"
    )
    state = _file_menu.FileMenuState()
    seen: list = []

    def _listener(_sender, field):
        seen.append(field)

    state.subscribe(_listener)
    state.open_row("/ws/a.md", False, _evt(10.0, 20.0))
    assert state.kind == "row" and state.path == "/ws/a.md" and state.seq == 1
    assert seen, "写状态应通知订阅者"
    state.close()
    assert state.kind == "" and state.seq == 1
    # 重复 close 不再通知
    before = len(seen)
    state.close()
    assert len(seen) == before


def test_file_layer_component_uses_float_layer():
    """浮层组件走 ui.use_float_layer（与标签右键菜单同一路径），不是原生 ContextMenu。"""
    src = inspect.getsource(_file_menu.FileContextMenuLayer)
    assert "ui.use_float_layer(" in src
    assert "ui.ContextMenu" not in src
    assert "use_effect(" in src
