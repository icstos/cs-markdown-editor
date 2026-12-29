"""重渲染预算护栏：固定成本控件树必须跨 App 重渲染复用（memo）。

背景：App 每次状态变化都会重建自己的渲染体，而渲染体里挂着的子组件如果没有
``@ui.memo``、或者 props 里混了「每次渲染都新建的闭包」，就会跟着整棵重建。
两处实测成本（3000 行文档、334 个标题）：

- 全局菜单（~150 个控件）：单次 12–34ms，占空文档首帧渲染的 15%
- 大纲行（每个标题一行）：整批 74ms

现在两者的 props 都只含**数据**，回调经 ``host`` / ``jump_ref`` 在点击时读取最新
装配槽。本文件守护三件事，任一退化都会让「点侧边栏 / 切标签 / 弹对话框」重新
变成几十毫秒的重建：

1. 控件树身份：无关的 App 重渲染后，菜单 / 大纲行的控件对象**还是同一个**；
2. 失效边界：真正改变外观的 props（主题）必须让缓存失效（否则切主题不换色）；
3. 回调新鲜度：缓存下来的控件点击时必须调用**最新**回调（memo 不能把旧闭包
   一起冻结，否则"设置改了但按钮还在按老行为跑"）。
"""

from __future__ import annotations

import json
import types
from pathlib import Path

import pytest
from ui import ft

import cs_text_editor.config.settings as cs
from cs_text_editor.app import App
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".memo-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)

_SAMPLE = "# 一级\n\n正文\n\n## 二级\n\n正文\n\n### 三级\n"


@pytest.fixture
def harness(monkeypatch):
    """渲染真实 App（固定示例文档），退出时释放后台事件循环。"""
    settings_path = _SANDBOX / "settings.json"
    if settings_path.exists():
        settings_path.unlink()
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(settings_path))
    import cs_text_editor.app as app_mod

    monkeypatch.setattr(app_mod, "SAMPLE_MD", _SAMPLE)

    h = RenderHarness()
    h.render(App)
    try:
        yield h
    finally:
        h.dispose()


def press(h: RenderHarness, key: str, *, ctrl=False, shift=False, alt=False) -> None:
    handler = h.page.on_keyboard_event
    assert handler is not None
    event = types.SimpleNamespace(key=key, ctrl=ctrl, shift=shift, alt=alt, meta=False)
    h.interact(handler, event)


def menus(h: RenderHarness) -> list:
    return h.find(lambda n: isinstance(n, ft.MenuBar))


def outline_rows(h: RenderHarness) -> dict:
    return {
        n.key: n
        for n in walk(h.tree)
        if isinstance(getattr(n, "key", None), str) and n.key.startswith("toc-")
    }


def menu_item(h: RenderHarness, label: str):
    """按文字标签找菜单项（MenuItemButton 的内容行里第一个 Text 就是标签）。"""
    for node in walk(h.tree):
        if not isinstance(node, ft.MenuItemButton):
            continue
        texts = [
            getattr(c, "value", None)
            for c in getattr(getattr(node, "content", None), "controls", [])
        ]
        if label in texts:
            return node
    return None


def host_ctx(h: RenderHarness):
    """取**最新** AppContext：全局菜单收到的 host ref 由 App 每次渲染改写成新快照。"""
    comp = _find_component(h, "GlobalMenu")
    assert comp is not None, "渲染树里找不到 GlobalMenu 组件"
    ref = comp._state.last_kwargs.get("host")
    assert ref is not None and ref.current is not None, "GlobalMenu 没拿到 host ref"
    return ref.current


# ---------------------------------------------------------------------------
# 1. 控件树身份：无关重渲染不重建
# ---------------------------------------------------------------------------


def test_menu_is_reused_across_unrelated_app_rerender(harness):
    """开合侧边栏（菜单内容完全没变）→ 菜单控件对象复用。"""
    before = menus(harness)
    assert len(before) == 1, "渲染树里应恰有一个全局菜单"

    press(harness, "B", ctrl=True, shift=True)

    after = menus(harness)
    assert len(after) == 1
    assert after[0] is before[0], "全局菜单被重建（memo 未生效）"


def test_outline_rows_are_reused_across_unrelated_app_rerender(harness):
    """开合侧边栏 → 大纲行控件对象复用（334 个标题时这是 74ms 的差距）。"""
    before = outline_rows(harness)
    assert before, "示例文档应渲染出大纲行"

    press(harness, "B", ctrl=True, shift=True)

    after = outline_rows(harness)
    assert set(after) == set(before)
    for key, control in before.items():
        assert after[key] is control, f"大纲行 {key} 被重建（行缓存未生效）"


# ---------------------------------------------------------------------------
# 2. 失效边界：影响外观的 props 必须让缓存失效
# ---------------------------------------------------------------------------


def test_menu_rebuilds_when_theme_changes(harness):
    """切主题必须重建菜单（否则整个菜单停在旧配色）。"""
    before = menus(harness)[0]
    press(harness, "T", alt=True)
    after = menus(harness)[0]
    assert after is not before, "切主题后菜单没有换色（memo 缓存过头）"


def test_outline_rows_rebuild_when_theme_changes(harness):
    """切主题必须重建大纲行（`test_outline_color` 的另一面：颜色不能被缓存冻住）。"""
    before = outline_rows(harness)
    press(harness, "T", alt=True)
    after = outline_rows(harness)
    assert set(after) == set(before)
    assert any(after[k] is not before[k] for k in before), "大纲行颜色没有随主题更新"
    colors = {
        span.color
        for row in after.values()
        for span in walk(row)
        if isinstance(span, ft.Text)
    }
    assert colors, "大纲行缺少文字控件"


# ---------------------------------------------------------------------------
# 3. 回调新鲜度：缓存控件调用最新装配槽
# ---------------------------------------------------------------------------


def _ref_currents(component) -> list:
    """组件 hook 表里所有 Ref 的 current 值（用于断言"ref 指向最新回调"）。"""
    from flet.components.hooks.use_ref import RefHook

    return [h.ref.current for h in component._state.hooks if isinstance(h, RefHook)]


def _find_component(h: RenderHarness, fn_name: str):
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        if getattr(getattr(node, "fn", None), "__name__", "") == fn_name:
            return node
    return None


def test_menu_resolves_callbacks_at_click_time(harness):
    """菜单组件体只认 host：组件存活的 host ref 必须指向**最新** AppContext。

    这条断言守护"memo + ref"的组合本身：菜单控件树被复用，但每次 App 重渲染
    都把 host_ref.current 换成新 ctx，因此点击时拿到的是最新装配槽（旧闭包
    会表现为"改了设置但按钮还按老行为跑"）。
    """
    press(harness, "B", ctrl=True, shift=True)  # 一次无关重渲染（memo 命中）

    # host ref 指向的必须是**本次渲染**的 AppContext 快照：侧边栏刚被打开，
    # 旧快照里这个值是 False（菜单就会按"当前没开"去执行，行为错位）。
    assert host_ctx(harness).settings.get("sidebar_open") is True, (
        "菜单的 host ref 停在旧 AppContext 快照"
    )


def test_outline_row_callback_ref_points_to_latest(harness):
    """大纲行被缓存后，行内跳转 ref 必须指向**最新**的 on_jump_to_line prop。

    注意这里比的是「本次渲染传给 OutlinePanel 的回调」而不是 ctx.jump_to_line：
    App 传给大纲的是包装后的 `_outline_jump`（跳转 + 把键盘焦点交还编辑器）。
    """
    comp = _find_component(harness, "OutlinePanel")
    assert comp is not None, "渲染树里找不到 OutlinePanel 组件"

    press(harness, "B", ctrl=True, shift=True)  # 无关重渲染：行控件被复用

    comp = _find_component(harness, "OutlinePanel")
    latest = comp.kwargs["on_jump_to_line"]
    assert latest in _ref_currents(comp), (
        "大纲行的跳转 ref 没有指向最新回调（缓存控件会跳到旧视口）"
    )


def test_menu_sidebar_item_toggles_setting(harness):
    """端到端：菜单「切换侧边栏」点击真的写设置（ref 分派链路完整）。"""
    item = menu_item(harness, "切换侧边栏")
    assert item is not None
    before = json.loads((_SANDBOX / "settings.json").read_text(encoding="utf-8"))[
        "sidebar_open"
    ]
    harness.interact(item.on_click, None)
    after = json.loads((_SANDBOX / "settings.json").read_text(encoding="utf-8"))[
        "sidebar_open"
    ]
    assert after != before, "菜单项点击没有生效"
