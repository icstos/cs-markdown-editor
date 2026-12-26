"""选区悬浮工具条测试（项声明 / 几何纯函数 / 激活态 / props 计算 / 组件与 App 接线）。

对应实现：
- `views/selection_toolbar.py`：项声明 `SELECTION_TOOLBAR_ITEMS`、宽度
  `toolbar_width`、摆放 `place_selection_toolbar`、组件 `SelectionToolbar`；
- `views/editor/_selection_toolbar.py`：激活态 `active_formats`、渲染期 props
  `selection_toolbar_props`、动作分发 `build_selection_toolbar`。
"""

import os
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui import ft

from cs_markdown_editor.models.document import Document, Line
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.services.shortcuts import ACTION_REGISTRY, ShortcutManager
from cs_markdown_editor.views.editor._selection_toolbar import (
    SelectionToolbarProps,
    active_formats,
    selection_toolbar_props,
)
from cs_markdown_editor.views.selection_toolbar import (
    EDGE_GAP,
    FORMAT_KEYS,
    SELECTION_TOOLBAR_ITEMS,
    TOOLBAR_BTN,
    TOOLBAR_GAP,
    TOOLBAR_H,
    TOOLBAR_PAD_X,
    SelectionToolbar,
    place_selection_toolbar,
    toolbar_width,
)
from tests._flet_internals import Component
from tests.harness import RenderHarness, walk


class _FakeRef:
    """最小 Ref 桩（避免 flet.Ref 的 weakref 限制）。"""

    def __init__(self, current=None):
        self.current = current


# ================ 项声明：唯一真源的不变量 ================

def test_items_cover_clipboard_and_common_inline_formats():
    keys = [item.key for item in SELECTION_TOOLBAR_ITEMS]
    assert len(keys) == len(set(keys)), "工具条项的 key 必须唯一"
    assert {"copy", "cut", "paste"} <= set(keys), "剪贴板三件套必须齐备"
    assert {"bold", "highlight"} <= set(keys), "常用语法（加粗 / 高亮）必须齐备"
    assert set(FORMAT_KEYS) == {item.key for item in SELECTION_TOOLBAR_ITEMS if item.kind == "format"}


def test_every_item_action_id_is_registered_with_a_shortcut():
    """每个按钮都能在快捷键表里找到同名动作，且有 edit 层键位（tooltip 才能显示）。"""
    registry = {action.id: action for action in ACTION_REGISTRY}
    for item in SELECTION_TOOLBAR_ITEMS:
        action = registry.get(item.action_id)
        assert action is not None, f"{item.key} 的动作 id {item.action_id} 不在 ACTION_REGISTRY"
        assert "edit" in action.default, f"{item.action_id} 缺少 edit 层默认键位"


def test_toolbar_width_matches_laid_out_controls():
    """宽度口径 = 内边距 + 控件宽 + 间距（与 Row 实际控件序列一致）。"""
    widths = []
    for item in SELECTION_TOOLBAR_ITEMS:
        if item.divider_before:
            widths.append(1)
        widths.append(TOOLBAR_BTN)
    expected = 2 * TOOLBAR_PAD_X + sum(widths) + TOOLBAR_GAP * (len(widths) - 1)
    assert toolbar_width() == expected
    # 空项序列退化为「只有内边距」
    assert toolbar_width(()) == 2 * TOOLBAR_PAD_X


# ================ 摆放纯函数 ================

def _place(**kw) -> tuple[float, float]:
    base = {
        "anchor_x": 100.0,
        "anchor_x_end": 160.0,
        "anchor_top": 300.0,
        "anchor_bottom": 326.0,
        "viewport_w": 800.0,
        "viewport_h": 600.0,
        "toolbar_w": 300.0,
    }
    base.update(kw)
    return place_selection_toolbar(**base)


def test_prefers_above_when_there_is_room():
    left, top = _place()
    assert top == 300.0 - TOOLBAR_H - EDGE_GAP
    # 区间中心 130 → 300 宽浮条左边缘 -20 → 钳到视口左边缘
    assert left == EDGE_GAP


def test_centers_over_selected_span_when_room_on_both_sides():
    left, _top = _place(anchor_x=300.0, anchor_x_end=420.0)
    assert left == (300.0 + 420.0) / 2.0 - 150.0


def test_clamps_right_edge_inside_viewport():
    left, _top = _place(anchor_x=700.0, anchor_x_end=760.0)
    assert left == 800.0 - 300.0 - EDGE_GAP


def test_flips_below_when_no_room_above():
    _left, top = _place(anchor_top=20.0, anchor_bottom=46.0)
    assert top == 46.0 + EDGE_GAP


def test_clamps_bottom_inside_short_viewport():
    _left, top = _place(anchor_top=20.0, anchor_bottom=46.0, viewport_h=80.0)
    assert top == 80.0 - TOOLBAR_H - EDGE_GAP


def test_no_vertical_clamp_before_viewport_is_measured():
    """viewport_h <= 0（首屏尚未量到尺寸）：不做垂直钳制，贴近选区上方。"""
    _left, top = _place(anchor_top=300.0, viewport_h=0.0)
    assert top == 300.0 - TOOLBAR_H - EDGE_GAP


# ================ 激活态（选区当前已包裹的格式） ================

def _line_of(raw: str) -> Line:
    return parse_markdown(raw).lines[0]


def test_active_formats_single_bold():
    line = _line_of("**加粗** 普通")
    # 选区落在加粗内容「加粗」上（** 之后）
    assert active_formats([line], (0, 2, 0, 4)) == ("bold",)


def test_active_formats_nested_reports_both_in_toolbar_order():
    line = _line_of("***粗斜***")
    active = active_formats([line], (0, 3, 0, 5))
    assert set(active) == {"bold", "italic"}
    assert list(active) == [k for k in FORMAT_KEYS if k in active]


def test_active_formats_leaf_wrappers_codespan_and_inline_math():
    """行内代码 / 行内公式的 marks 为空、类型即自身 → 仍要能点亮。"""
    assert active_formats([_line_of("`code` x")], (0, 1, 0, 5)) == ("code",)
    assert active_formats([_line_of("$m$ x")], (0, 1, 0, 2)) == ("inline_math",)


def test_active_formats_cross_segment_or_multiline_is_empty():
    line = _line_of("**粗** 普通")
    assert active_formats([line], (0, 0, 0, 8)) == ()  # 跨段
    assert active_formats([line, _line_of("b")], (0, 0, 1, 1)) == ()  # 跨行
    assert active_formats([line], (0, 2, 0, 2)) == ()  # 空选区
    assert active_formats([line], None) == ()


def test_active_formats_fence_line_is_empty():
    doc = parse_markdown("```py\nx = 1\n```")
    fence = doc.lines[0]
    assert active_formats([fence], (0, 0, 0, 3)) == ()


# ================ 渲染期 props 计算（位置 / 可见性） ================

_FS = 16
_LH = 1.6
_PAD = 36
_PAD_TOP = 24


def _mock_props_ctx(
    doc: Document,
    sel: tuple[int, int, int, int] | None,
    *,
    scroll: float = 0.0,
    vh: float = 600.0,
    raw_mode: bool = False,
    dragging: bool = False,
    shift_held: bool = False,
) -> types.SimpleNamespace:
    """只含 selection_toolbar_props 所需槽的最小 ctx 桩。"""
    row_h = _FS * _LH + 4  # 单视觉行段落行高（与 _estimate_line_height 同口径）
    return types.SimpleNamespace(
        outward_sel=sel,
        raw_mode=raw_mode,
        document=doc,
        content_width=800.0 - 2 * _PAD,
        estimate_line_offset=lambda li: li * row_h,
        scroll_offset_ref=_FakeRef(scroll),
        viewport_w=800.0,
        viewport_w_ref=_FakeRef(800.0),
        viewport_h_ref=_FakeRef(vh),
        content_padding=_PAD,
        content_padding_top=_PAD_TOP,
        body_font_size=_FS,
        line_height=_LH,
        outward_drag_ref=_FakeRef(dragging),
        shift_pressed_ref=_FakeRef(shift_held),
    )


def _doc_with(text: str) -> Document:
    return parse_markdown(text)


def test_props_visible_and_placed_below_near_top():
    doc = _doc_with("hello world")
    props = selection_toolbar_props(_mock_props_ctx(doc, (0, 0, 0, 5)))
    assert isinstance(props, SelectionToolbarProps)
    # 行 0 文字顶 = 顶部留白 24 + pad_top 2 = 26：上方放不下 → 翻到行下方
    assert props.top == pytest.approx(26.0 + _FS * _LH + EDGE_GAP)
    assert props.left == EDGE_GAP  # 选区在行首：左边缘钳在视口边距
    assert props.width == toolbar_width()
    assert props.active == ()


def test_props_follow_scroll_offset():
    doc = _doc_with("\n".join(f"line {i}" for i in range(40)))
    sel = (30, 0, 30, 5)
    base = selection_toolbar_props(_mock_props_ctx(doc, sel, scroll=700.0))
    scrolled = selection_toolbar_props(_mock_props_ctx(doc, sel, scroll=800.0))
    assert base is not None and scrolled is not None
    assert base.top - scrolled.top == pytest.approx(100.0)


def test_props_hidden_when_anchor_line_scrolled_out_of_view():
    doc = _doc_with("\n".join(f"line {i}" for i in range(40)))
    sel = (30, 0, 30, 5)
    # 行 30 顶 ≈ 24 + 30 * 29.6 = 912；滚动 1200 后完全在视口上方
    assert selection_toolbar_props(_mock_props_ctx(doc, sel, scroll=1200.0)) is None


@pytest.mark.parametrize(
    ("sel", "raw_mode"),
    [
        (None, False),  # 无选区
        ((0, 3, 0, 3), False),  # 零长度选区（拖拽刚按下）
        ((0, 0, 0, 5), True),  # 源码模式
    ],
)
def test_props_hidden_for_non_selection_states(sel, raw_mode):
    doc = _doc_with("hello")
    assert selection_toolbar_props(_mock_props_ctx(doc, sel, raw_mode=raw_mode)) is None


def test_props_hidden_when_anchor_is_fence():
    doc = parse_markdown("```py\nx = 1\n```")
    assert selection_toolbar_props(_mock_props_ctx(doc, (0, 0, 0, 3))) is None


def test_props_multiline_selection_supports_formats_and_reflects_active():
    doc = _doc_with("first\nsecond\nthird")
    props = selection_toolbar_props(_mock_props_ctx(doc, (1, 0, 2, 3)))
    assert props is not None
    assert props.active == ()

    bold_doc = _doc_with("**first**\n**second**\nthird")
    props = selection_toolbar_props(_mock_props_ctx(bold_doc, (0, 2, 1, 8)))
    assert props is not None
    assert props.active == ("bold",)


def test_props_single_line_active_bold_reflected():
    doc = _doc_with("**bold** x")
    props = selection_toolbar_props(_mock_props_ctx(doc, (0, 2, 0, 6)))
    assert props is not None
    assert props.active == ("bold",)


def test_props_hidden_while_dragging_and_until_pan_end():
    """拖选过程中（仍在拖动）不弹；松手（drag=False）才显示 —— 避免过程扰乱观感。"""
    doc = _doc_with("hello world")
    sel = (0, 0, 0, 5)
    assert selection_toolbar_props(_mock_props_ctx(doc, sel, dragging=True)) is None
    visible = selection_toolbar_props(_mock_props_ctx(doc, sel, dragging=False))
    assert visible is not None and visible.left == EDGE_GAP


def test_props_hidden_while_shift_is_held():
    """Shift+方向键 / Shift+点击 扩展选区期间（Shift 还按着）不弹，松开 Shift 才弹。"""
    doc = _doc_with("hello world")
    sel = (0, 0, 0, 5)
    assert selection_toolbar_props(_mock_props_ctx(doc, sel, shift_held=True)) is None
    visible = selection_toolbar_props(_mock_props_ctx(doc, sel, shift_held=False))
    assert visible is not None


def test_pan_start_and_end_drive_drag_flag_and_refresh():
    """拖选起止：pan_start 置拖选标志（不出浮条）→ pan_end 清标志并立即刷新（弹出）。"""
    from cs_markdown_editor.views.editor._outward import build_outward

    doc = _doc_with("hello world")
    calls: list[tuple] = []
    ctx = types.SimpleNamespace(
        document=doc,
        cursor_li=None,
        outward_sel=None,
        outward_sel_ref=_FakeRef(None),
        outward_drag_ref=_FakeRef(False),
        suppress_blur=_FakeRef(False),
        set_outward_sel=lambda v: (
            setattr(ctx, "outward_sel", v),
            setattr(ctx.outward_sel_ref, "current", v),
        ),
        cursor_base=lambda: 0,
        set_cursor_li=lambda li: None,
        refresh_selection_toolbar=lambda immediate=False: calls.append(("refresh", immediate)),
    )
    cbs = build_outward(ctx)
    assert "on_pan_end_outward" in cbs

    cbs["on_pan_start_outward"](0, 0)
    assert ctx.outward_drag_ref.current is True
    assert ctx.outward_sel == (0, 0, 0, 0)

    cbs["on_extend_outward"](0, 5)  # pan_update
    assert ctx.outward_sel == (0, 0, 0, 5)
    assert ctx.outward_drag_ref.current is True
    assert calls == [], "拖选过程中不应触发刷新（浮条保持隐藏）"

    cbs["on_pan_end_outward"]()
    assert ctx.outward_drag_ref.current is False
    assert calls == [("refresh", True)], "松手后立即刷新（immediate=True）让浮条弹出"
    assert ctx.outward_sel == (0, 0, 0, 5), "松手只清拖选标志，不动选区"


def test_pan_end_without_drag_is_noop():
    """没在拖选（outward_drag_ref 为 False）时 pan_end 不重复刷新。"""
    from cs_markdown_editor.views.editor._outward import build_outward

    calls: list[tuple] = []
    ctx = types.SimpleNamespace(
        document=_doc_with("x"),
        cursor_li=None,
        outward_sel=None,
        outward_sel_ref=_FakeRef(None),
        outward_drag_ref=_FakeRef(False),
        suppress_blur=_FakeRef(False),
        set_outward_sel=lambda v: None,
        cursor_base=lambda: 0,
        set_cursor_li=lambda li: None,
        refresh_selection_toolbar=lambda immediate=False: calls.append(("refresh", immediate)),
    )
    cbs = build_outward(ctx)
    cbs["on_pan_end_outward"]()
    assert calls == []


def test_key_dispatcher_shift_release_refreshes_toolbar():
    """Shift 松开（页面事件 e.shift=False）→ 同步标志并立即刷新浮条（选区完成）。"""
    from cs_markdown_editor.views.key_bindings import KeyDispatcher

    calls: list[str] = []
    actions = types.SimpleNamespace(
        shift_pressed_ref=_FakeRef(True),
        refresh_selection_toolbar=lambda: calls.append("refresh"),
    )
    e = types.SimpleNamespace(shift=False, ctrl=False, alt=False)
    KeyDispatcher._sync_modifier_keys(None, e, actions)
    assert actions.shift_pressed_ref.current is False
    assert calls == ["refresh"]

    # 本来就没按着 Shift（False → False）：不算「松开」，不刷新
    actions2 = types.SimpleNamespace(
        shift_pressed_ref=_FakeRef(False),
        refresh_selection_toolbar=lambda: calls.append("refresh-2"),
    )
    KeyDispatcher._sync_modifier_keys(None, e, actions2)
    assert calls == ["refresh"]


# ================ 组件渲染（独立渲染 SelectionToolbar） ================

def _render_toolbar(**overrides):
    """独立渲染 SelectionToolbar，返回 (harness, body Container)。"""
    settings = {}
    mgr = ShortcutManager(settings, lambda k, v: None)
    kwargs = {
        "visible": True,
        "left": 40.0,
        "top": 60.0,
        "width": toolbar_width(),
        "active": ("bold",),
        "on_action": lambda key: None,
        "shortcut_mgr": mgr,
        "theme_mode": ft.ThemeMode.LIGHT,
    }
    kwargs.update(overrides)
    harness = RenderHarness()
    harness.render(lambda: SelectionToolbar(**kwargs))
    body = next(n for n in walk(harness.tree) if isinstance(n, ft.Container) and n.height == TOOLBAR_H)
    return harness, body


def test_component_renders_one_button_per_item_with_tooltips():
    harness, body = _render_toolbar()
    try:
        assert body.visible is True
        assert (body.left, body.top) == (40.0, 60.0)
        assert body.width == toolbar_width()
        row = body.content
        controls = row.controls
        assert len(controls) == len(SELECTION_TOOLBAR_ITEMS) + 1  # +1 条组间分隔线
        tooltips = [c.tooltip for c in controls if c.tooltip]
        assert "加粗  Ctrl+B" in tooltips, tooltips
        assert "复制  Ctrl+C" in tooltips
    finally:
        harness.dispose()


def test_component_highlights_active_format_button():
    harness, body = _render_toolbar(active=("bold",))
    try:
        buttons = [c for c in body.content.controls if c.tooltip and c.width == TOOLBAR_BTN]
        by_tip = {c.tooltip.split("  ")[0]: c for c in buttons}
        assert by_tip["加粗"].bgcolor is not None  # 激活态有主题色淡底
        assert by_tip["斜体"].bgcolor is None
    finally:
        harness.dispose()


def test_component_all_buttons_clickable_for_multiline_selection():
    harness, body = _render_toolbar()
    try:
        buttons = [c for c in body.content.controls if c.tooltip]
        assert len(buttons) == len(SELECTION_TOOLBAR_ITEMS)
        for c in buttons:
            assert c.on_click is not None, f"{c.tooltip} 应可点（跨行选区同样支持行内语法）"
            assert "仅支持单行选区" not in c.tooltip
    finally:
        harness.dispose()


def test_component_click_invokes_on_action_with_item_key():
    calls: list[str] = []
    harness, body = _render_toolbar(on_action=calls.append)
    try:
        buttons = [c for c in body.content.controls if c.tooltip]
        bold_btn = next(c for c in buttons if c.tooltip.startswith("加粗"))
        bold_btn.on_click(None)
        assert calls == ["bold"]
    finally:
        harness.dispose()


def test_component_hidden_has_no_hit_area():
    harness, body = _render_toolbar(visible=False)
    try:
        assert body.visible is False
    finally:
        harness.dispose()


# ================ App 级接线：选区 → 显示 → 点击动作 ================

class _FakeClipboard:
    """最小剪贴板桩：text 值 + 无图片/文件。"""

    def __init__(self, value: str = "") -> None:
        self.value = value

    async def set(self, text: str) -> None:
        self.value = text

    async def get(self) -> str:
        return self.value

    async def get_files(self):
        return None

    async def get_image(self):
        return None


def _app_harness(monkeypatch, tmp_path: Path):
    """渲染真实 App 并打开一份单行文档；返回 (harness, ctx, 文档, 文件路径)。"""
    import cs_markdown_editor.config.settings as cs
    from cs_markdown_editor.app import App

    monkeypatch.setattr(cs, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(
        "cs_markdown_editor.services.clipboard.get_clipboard_html_async",
        _no_html_available,
    )
    doc_path = tmp_path / "doc.md"
    doc_path.write_text("hello world\nsecond line", encoding="utf-8")
    harness = RenderHarness()
    harness.render(App)
    _settle(harness, 6)
    ctx = None
    for node in walk(harness.tree):
        if isinstance(node, Component):
            ref = node._state.last_kwargs.get("host")
            if ref is not None and getattr(ref, "current", None) is not None:
                ctx = ref.current
                break
    assert ctx is not None
    harness.interact(lambda: ctx.open_file_by_path(str(doc_path)))
    _settle(harness, 10)
    return harness, ctx, ctx.cur_tab_fn()["document"]


async def _no_html_available() -> None:
    """测试环境强制走纯文本回退（不读真实系统剪贴板的 HTML Format）。"""
    return None


def _settle(harness: RenderHarness, rounds: int = 5) -> None:
    for _ in range(rounds):
        time.sleep(0.05)
        harness.pump()


def _select_first_word(harness: RenderHarness, ctx) -> None:
    """选中首行首词 "hello"（outward 选区 (0, 0, 0, 5)）。"""
    harness.interact(lambda: ctx.nav_ref.current.jump_to_line(0, 0))
    _settle(harness, 3)
    for _ in range(5):
        harness.interact(lambda: ctx.nav_ref.current.extend_outward_right())
        _settle(harness, 2)


def _toolbar_component(harness: RenderHarness) -> Component:
    comps = [
        node
        for node in walk(harness.tree)
        if isinstance(node, Component) and node.fn.__name__ == "SelectionToolbar"
    ]
    assert comps, "渲染树里没有选区悬浮工具条"
    return comps[0]


def _toolbar_action(harness: RenderHarness, key: str) -> None:
    _toolbar_component(harness)._state.last_kwargs["on_action"](key)


def _toolbar_kwargs(harness: RenderHarness) -> dict:
    return _toolbar_component(harness)._state.last_kwargs


def test_app_toolbar_shows_on_selection_and_bold_toggles(monkeypatch, tmp_path):
    harness, ctx, doc = _app_harness(monkeypatch, tmp_path)
    try:
        assert _toolbar_kwargs(harness)["visible"] is False, "未选举时不应显示"
        _select_first_word(harness, ctx)
        kw = _toolbar_kwargs(harness)
        assert kw["visible"] is True
        assert kw["width"] == toolbar_width()
        assert kw["active"] == ()

        harness.interact(lambda: _toolbar_action(harness, "bold"))
        _settle(harness, 3)
        assert doc.lines[0].raw == "**hello** world"
        assert _toolbar_kwargs(harness)["active"] == ("bold",)

        # 再点一次：按激活态取消（toggle），选区仍在内容上
        harness.interact(lambda: _toolbar_action(harness, "bold"))
        _settle(harness, 3)
        assert doc.lines[0].raw == "hello world"
        assert _toolbar_kwargs(harness)["active"] == ()
    finally:
        harness.dispose()


def test_app_toolbar_copy_then_cut_hides_toolbar(monkeypatch, tmp_path):
    harness, ctx, doc = _app_harness(monkeypatch, tmp_path)
    try:
        clip = _FakeClipboard()
        ctx.clipboard_holder.current = clip
        _select_first_word(harness, ctx)
        harness.interact(lambda: _toolbar_action(harness, "copy"))
        _settle(harness, 5)
        assert clip.value == "hello"
        assert _toolbar_kwargs(harness)["visible"] is True, "复制后选区仍在，浮条保持"

        harness.interact(lambda: _toolbar_action(harness, "cut"))
        _settle(harness, 6)
        assert clip.value == "hello"
        assert doc.lines[0].raw == " world"
        assert _toolbar_kwargs(harness)["visible"] is False, "剪切后选区消失，浮条隐藏"
    finally:
        harness.dispose()


def test_app_toolbar_paste_replaces_selection(monkeypatch, tmp_path):
    harness, ctx, doc = _app_harness(monkeypatch, tmp_path)
    try:
        clip = _FakeClipboard("HI")
        ctx.clipboard_holder.current = clip
        _select_first_word(harness, ctx)
        harness.interact(lambda: _toolbar_action(harness, "paste"))
        _settle(harness, 8)
        assert doc.lines[0].raw == "HI world"
        assert _toolbar_kwargs(harness)["visible"] is False
    finally:
        harness.dispose()


def test_app_toolbar_hidden_while_dragging_then_shows_on_release(monkeypatch, tmp_path):
    """鼠标拖选：拖动过程（pan_start..pan_update）不弹，松手（pan_end）才弹。"""
    harness, ctx, _doc = _app_harness(monkeypatch, tmp_path)
    try:
        gds = [
            n
            for n in walk(harness.tree)
            if isinstance(n, ft.GestureDetector)
            and n.on_pan_start is not None
            and n.on_pan_update is not None
            and n.on_pan_end is not None
            and n.on_tap is not None
        ]
        assert gds, "行渲染的 GestureDetector 没有接 on_pan_end"
        gd = gds[0]  # 首行的渲染手势（hello world）
        assert gd.on_pan_cancel is not None, "手势取消也要当作选区完成（防拖选标志卡住）"

        def _drag_event(x: float) -> types.SimpleNamespace:
            return types.SimpleNamespace(local_position=types.SimpleNamespace(x=x, y=5.0))

        harness.interact(lambda: gd.on_pan_start(_drag_event(1.0)))
        _settle(harness, 2)
        harness.interact(lambda: gd.on_pan_update(_drag_event(45.0)))
        _settle(harness, 2)
        sel = ctx.nav_ref.current.outward_sel
        assert sel is not None and sel[0:2] != sel[2:4], "拖选应已产生选区"
        assert _toolbar_kwargs(harness)["visible"] is False, "拖动过程中不应弹出浮条"

        harness.interact(lambda: gd.on_pan_end(types.SimpleNamespace()))
        _settle(harness, 3)
        assert _toolbar_kwargs(harness)["visible"] is True, "松手后应弹出浮条"
    finally:
        harness.dispose()


def test_app_toolbar_waits_for_selection_gesture_to_finish(monkeypatch, tmp_path):
    """选区手势进行中不弹：Shift 按住扩展时隐藏，松开 Shift 立即弹出。"""
    harness, ctx, _doc = _app_harness(monkeypatch, tmp_path)
    try:
        actions = ctx.nav_ref.current
        actions.shift_pressed_ref.current = True  # 模拟 Shift 按住
        _select_first_word(harness, ctx)
        assert _toolbar_kwargs(harness)["visible"] is False, "Shift 按住期间不应弹出"

        actions = ctx.nav_ref.current
        actions.shift_pressed_ref.current = False  # 松开 Shift
        harness.interact(lambda: actions.refresh_selection_toolbar())
        _settle(harness, 3)
        assert _toolbar_kwargs(harness)["visible"] is True, "松开 Shift 后应立即弹出"
    finally:
        harness.dispose()


def test_app_toolbar_multiline_selection_bold_applies_to_all_lines(monkeypatch, tmp_path):
    harness, ctx, doc = _app_harness(monkeypatch, tmp_path)
    try:
        harness.interact(lambda: ctx.nav_ref.current.jump_to_line(0, 0))
        _settle(harness, 3)
        for _ in range(15):  # 跨过行尾换行到第二行
            harness.interact(lambda: ctx.nav_ref.current.extend_outward_right())
            _settle(harness, 2)
        kw = _toolbar_kwargs(harness)
        assert kw["visible"] is True
        assert kw["active"] == ()
        assert ctx.nav_ref.current.outward_sel == (0, 0, 1, 3)

        harness.interact(lambda: _toolbar_action(harness, "bold"))
        _settle(harness, 3)
        assert doc.lines[0].raw == "**hello world**"
        assert doc.lines[1].raw == "**sec**ond line"
        assert _toolbar_kwargs(harness)["active"] == ("bold",)

        # 再点一次：全部取消（toggle），选区回到原内容区间
        harness.interact(lambda: _toolbar_action(harness, "bold"))
        _settle(harness, 3)
        assert doc.lines[0].raw == "hello world"
        assert doc.lines[1].raw == "second line"
        assert _toolbar_kwargs(harness)["active"] == ()
    finally:
        harness.dispose()
