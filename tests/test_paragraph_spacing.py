"""段落间距（settings.paragraph_spacing）测试。

口径：**段落块之间**额外留出的垂直空白（以正文单行行高为 1 行），默认 0.0。
每个段落块上下各加一半 → 相邻两块之间正好空出「段间距 × 正文字号 × 行高」。

覆盖五层（每层只断言「可复算的口径」，不靠"改前长什么样"）：

1. **纯函数**（utils/paragraph_spacing.py）：设置键 / 默认值 / 归一化钳制 /
   两块间距公式 / 「同一视觉块」判定（连续引用、同一张提示卡、同一个列表的
   连续列表项）/ 每行 (上, 下) 额外内边距（空行 / 表格不加；不占行的行不参与判定）。
2. **渲染**（views/line_view.py + _block_frame）：额外留白落到块级 Container 的
   padding 上（0 时 padding 与改前逐位相同）。
3. **命中与滚动估算**（views/pixel_layout.py / editor/_scroll.py）：布局缓存高度、
   命中落点、行高估算与渲染同一把尺子；估算 memo 指纹含段间距。
4. **设置面板**：外观 tab 的「段间距」滑杆（范围 / 档位 / 数值显示 / 回调键名 /
   行内「恢复默认」按钮）。
5. **真实 App 端到端**：默认 0.0 不额外留白；拖滑杆后**相邻段落**（无空行）
   立刻拉开、空行不变、落盘到 settings.json；点「恢复默认」回到 0.0。
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from ui import ft

import cs_text_editor.app as app_module
import cs_text_editor.config.settings as cs
from cs_text_editor.app import App
from cs_text_editor.config.settings import DEFAULT_SETTINGS
from cs_text_editor.parser import parse_markdown
from cs_text_editor.services.shortcuts import ShortcutManager
from cs_text_editor.styles import Spacing
from cs_text_editor.utils.line_index import LineIndex
from cs_text_editor.utils.paragraph_spacing import (
    DEFAULT_PARAGRAPH_SPACING,
    MAX_PARAGRAPH_SPACING,
    MIN_PARAGRAPH_SPACING,
    PARAGRAPH_SPACING_SETTING_KEY,
    PARAGRAPH_SPACING_STEP,
    block_gap_px,
    block_padding_extra,
    normalize_paragraph_spacing,
    paragraph_spacing_from_settings,
    same_visual_block,
)
from cs_text_editor.views import settings_dialog as sd
from cs_text_editor.views.editor._scroll import (
    _HEIGHT_MEMO,
    _ISLAND_HEIGHT_MEMO,
    build_scroll,
)
from cs_text_editor.views.line_view import LineView
from cs_text_editor.views.pixel_layout import LineLayoutCache
from tests.harness import RenderHarness, invoke, walk

LINE_HEIGHT = 1.6
BODY = 16
HALF_AT_ONE = BODY * LINE_HEIGHT / 2  # 段间距 1.0 时每侧 12.8px

# 文档：相邻段落（无空行）+ 空行分隔段落 + 连续引用 + 列表 + 提示卡
MD = (
    "段落一\n"
    "段落二\n"
    "\n"
    "段落三\n"
    "> 引用一\n"
    "> 引用二\n"
    "\n"
    "- 列表一\n"
    "- 列表二\n"
    "\n"
    "> [!NOTE] 标题\n"
    "> 卡内一\n"
    "> 卡内二\n"
    "\n"
    "结尾\n"
)


@pytest.fixture(autouse=True)
def _clear_height_memo():
    """行高估算 memo 是模块级缓存：跨用例必须清空（同 test_scroll_extent 的做法）。"""
    _HEIGHT_MEMO.clear()
    _ISLAND_HEIGHT_MEMO.clear()
    yield
    _HEIGHT_MEMO.clear()
    _ISLAND_HEIGHT_MEMO.clear()


def _lines(md: str = MD):
    return parse_markdown(md).lines


def _extras(md: str = MD, spacing: float = 1.0, **kw):
    """整篇每行的 (上, 下) 额外内边距。"""
    lines = _lines(md)
    return [
        block_padding_extra(lines, i, spacing, BODY, LINE_HEIGHT, **kw)
        for i in range(len(lines))
    ]


# ---------------------------------------------------------------------------
# 1. 纯函数：口径与钳制
# ---------------------------------------------------------------------------


def test_setting_key_and_default_are_declared_once():
    """设置键名与默认值的唯一真相：settings.py 与 paragraph_spacing.py 同值。

    默认 0.0 = 不留额外空白（与未开放本设置之前逐像素一致）；
    它必须落在滑杆档位上（否则「恢复默认」按钮回到的值滑杆显示不出来）。
    """
    assert PARAGRAPH_SPACING_SETTING_KEY == "paragraph_spacing"
    assert DEFAULT_PARAGRAPH_SPACING == 0.0
    assert DEFAULT_SETTINGS[PARAGRAPH_SPACING_SETTING_KEY] == DEFAULT_PARAGRAPH_SPACING
    assert MIN_PARAGRAPH_SPACING <= DEFAULT_PARAGRAPH_SPACING <= MAX_PARAGRAPH_SPACING
    divisions = (MAX_PARAGRAPH_SPACING - MIN_PARAGRAPH_SPACING) / PARAGRAPH_SPACING_STEP
    assert divisions == int(divisions)
    steps = (DEFAULT_PARAGRAPH_SPACING - MIN_PARAGRAPH_SPACING) / PARAGRAPH_SPACING_STEP
    assert steps == int(steps), "默认值必须落在滑杆档位上"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (0.0, 0.0),
        (0.5, 0.5),
        ("1.3", 1.3),  # 手改 settings.json 写成字符串也能读
        (-1.0, MIN_PARAGRAPH_SPACING),  # 低于下界 → 钳到 0.0
        (9.0, MAX_PARAGRAPH_SPACING),  # 高于上界 → 钳到 2.0
        (0.24, 0.2),  # 取 1 位小数（滑杆步长 0.1）
        (None, DEFAULT_PARAGRAPH_SPACING),
        ("abc", DEFAULT_PARAGRAPH_SPACING),
        (float("nan"), DEFAULT_PARAGRAPH_SPACING),
        (float("inf"), DEFAULT_PARAGRAPH_SPACING),
    ],
)
def test_normalize_clamps_rounds_and_falls_back(raw: object, expected: float) -> None:
    assert normalize_paragraph_spacing(raw) == expected


def test_from_settings_defaults_when_key_missing_or_broken():
    """老 settings.json 缺键 / 非字典 → 回退默认值。"""
    assert paragraph_spacing_from_settings({}) == DEFAULT_PARAGRAPH_SPACING
    assert paragraph_spacing_from_settings(None) == DEFAULT_PARAGRAPH_SPACING
    assert paragraph_spacing_from_settings({"paragraph_spacing": 0.8}) == 0.8
    assert paragraph_spacing_from_settings({"paragraph_spacing": 99}) == MAX_PARAGRAPH_SPACING


def test_block_gap_px_formula():
    """两块之间额外空出的总高 = 段间距 × 正文字号 × 行高。"""
    assert block_gap_px(0.0, BODY, LINE_HEIGHT) == 0.0
    assert block_gap_px(0.5, BODY, LINE_HEIGHT) == pytest.approx(12.8)
    assert block_gap_px(1.0, BODY, LINE_HEIGHT) == pytest.approx(25.6)
    # 与字号 / 行高联动（界面缩放改的是 body_font_size）
    assert block_gap_px(1.0, BODY * 2, LINE_HEIGHT) == pytest.approx(51.2)
    assert block_gap_px(1.0, BODY, LINE_HEIGHT * 2) == pytest.approx(51.2)


def test_same_visual_block_rules():
    """「连续引用」「同一张提示卡」「同一个列表的连续列表项」算同一块（块内不加段间距）。"""
    lines = _lines()
    quote_a, quote_b = lines[4], lines[5]
    card_header, card_body = lines[10], lines[11]
    para, list_a, list_b = lines[0], lines[7], lines[8]
    assert same_visual_block(quote_a, quote_b) is True
    assert same_visual_block(card_header, card_body) is True
    assert same_visual_block(card_body, lines[12]) is True
    assert same_visual_block(list_a, list_b) is True  # 同一个列表：列表是一个块
    assert same_visual_block(para, para) is False  # 相邻两个段落各自成块
    assert same_visual_block(para, quote_a) is False
    assert same_visual_block(quote_b, list_a) is False
    assert same_visual_block(quote_a, card_header) is False  # 普通引用 ≠ 提示卡


def test_same_visual_block_keeps_different_list_kinds_apart():
    """无序列表紧跟有序列表 = 两个块（列表种类不同就分开）。"""
    lines = _lines("- a\n- b\n\n1. x\n2. y\n")
    unordered, ordered = lines[0], lines[3]
    assert same_visual_block(unordered, lines[1]) is True
    assert same_visual_block(ordered, lines[4]) is True
    assert same_visual_block(unordered, ordered) is False


def test_same_visual_block_mixes_list_into_paragraph_boundary():
    """列表最后一项与紧随其后的正文段落是两个块（两侧各出半）。"""
    lines = _lines("- a\n- b\n结尾\n")
    assert same_visual_block(lines[1], lines[2]) is False


def test_extras_pair_up_between_blocks():
    """相邻两块各出半个间距 → 合计一个段间距；块内只在外缘出。"""
    lines = _lines()
    ex = _extras(spacing=1.0)
    half = HALF_AT_ONE

    assert ex[0] == (half, half)  # 段落一（相邻段落二）上下各半
    assert ex[1] == (half, half)  # 段落二（上一段同块？不——相邻段落各自成块）
    assert ex[2] == (0.0, 0.0)  # 空行不加
    assert ex[3] == (half, half)  # 段落三
    # 连续引用：整段引用只在首行上方、末行下方出
    assert ex[4] == (half, 0.0)
    assert ex[5] == (0.0, half)
    # 列表：整张列表一个块，只在首项上方、末项下方出（项间不空段间距）
    assert ex[7] == (half, 0.0)
    assert ex[8] == (0.0, half)
    # 提示卡：卡内行不加，只在卡片首尾
    assert ex[10] == (half, 0.0)
    assert ex[11] == (0.0, 0.0)
    assert ex[12] == (0.0, half)
    assert ex[14] == (half, half)
    # 所有行的额外留白都不超过「上下各半」
    assert all(t in (0.0, half) and b in (0.0, half) for t, b in ex)
    assert lines[10].callout_role == "header" and lines[11].callout_role == "body"


def test_extras_are_zero_when_spacing_is_zero():
    """段间距 0.0：整篇额外留白恒为 0（与未开放本设置前逐像素一致）。"""
    assert all(pair == (0.0, 0.0) for pair in _extras(spacing=0.0))


def test_extras_scale_linearly_with_spacing():
    ex_half = _extras(spacing=0.5)
    ex_one = _extras(spacing=1.0)
    for (t1, b1), (t2, b2) in zip(ex_half, ex_one, strict=True):
        assert t2 == pytest.approx(t1 * 2)
        assert b2 == pytest.approx(b1 * 2)


def test_extras_skip_zero_height_lines():
    """不占行的行（收起的对齐标签行 / 收起的提示卡正文行）不参与块判定。

    收起的提示卡：正文行不占行 → 标题行（卡片首行）也应拿到下方留白，
    否则整张卡片底部会少半截间距。
    """
    lines = _lines("> [!NOTE] 标题\n> 卡内一\n> 卡内二\n\n结尾\n")
    hidden = {1, 2}  # 收起的正文行
    ex = [
        block_padding_extra(
            lines, i, 1.0, BODY, LINE_HEIGHT, lambda j: j in hidden
        )
        for i in range(len(lines))
    ]
    assert ex[0] == (HALF_AT_ONE, HALF_AT_ONE)  # 卡片只有标题行可见 → 上下都出
    assert ex[1] == (0.0, 0.0)  # 被隐藏的行不加
    assert ex[2] == (0.0, 0.0)
    assert ex[4] == (HALF_AT_ONE, HALF_AT_ONE)  # 结尾段落照常


def test_extras_for_table_lines_are_zero():
    """表格整组由 TableView 自管留白：表格行不加（两侧段落各出一半）。"""
    lines = _lines("段落\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n结尾\n")
    table_rows = [i for i, ln in enumerate(lines) if ln.block_type.name == "TABLE"]
    assert table_rows, "样例里应有表格行"
    ex = _extras("段落\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n结尾\n", spacing=1.0)
    assert all(ex[i] == (0.0, 0.0) for i in table_rows)


def test_extras_out_of_range_index_is_zero():
    lines = _lines()
    assert block_padding_extra(lines, -1, 1.0, BODY, LINE_HEIGHT) == (0.0, 0.0)
    assert block_padding_extra(lines, len(lines), 1.0, BODY, LINE_HEIGHT) == (0.0, 0.0)
    assert block_padding_extra([], 0, 1.0, BODY, LINE_HEIGHT) == (0.0, 0.0)


# ---------------------------------------------------------------------------
# 2. 渲染：额外留白落到块级 Container 的 padding 上
# ---------------------------------------------------------------------------


def _render_line(line, *, pad_extra: tuple[float, float] = (0.0, 0.0)):
    index = LineIndex()
    index.reset([line])
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                line,
                index,
                content_width=800.0,
                body_font_size=BODY,
                line_height=LINE_HEIGHT,
                pad_extra=pad_extra,
                theme_mode=ft.ThemeMode.LIGHT,
            )
        )
        return harness, tree
    except BaseException:
        harness.dispose()
        raise


def _block_padding_of(tree: object) -> tuple[float, float]:
    """行块最外层 Container（key=line-*）的 (上, 下) padding。"""
    for node in walk(tree):
        key = getattr(node, "key", None)
        if isinstance(key, str) and key.startswith("line-") and isinstance(node, ft.Container):
            pad = getattr(node, "padding", None)
            if pad is not None:
                return (float(pad.top), float(pad.bottom))
    raise AssertionError("渲染树里找不到行块 Container")


def test_line_view_default_pad_extra_keeps_block_padding():
    """默认 (0, 0)：块级 padding 仍是 Spacing.XS（与改前逐位相同）。"""
    harness, tree = _render_line(_lines()[0])
    try:
        assert _block_padding_of(tree) == (float(Spacing.XS), float(Spacing.XS))
    finally:
        harness.dispose()


def test_line_view_adds_pad_extra_on_top_of_block_padding():
    """pad_extra 叠在块级内边距之上：2 + 12.8 = 14.8。"""
    harness, tree = _render_line(_lines()[0], pad_extra=(12.8, 6.4))
    try:
        top, bottom = _block_padding_of(tree)
        assert top == pytest.approx(Spacing.XS + 12.8)
        assert bottom == pytest.approx(Spacing.XS + 6.4)
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 3. 命中 / 布局缓存 / 滚动估算：与渲染同一把尺子
# ---------------------------------------------------------------------------


def _render_contract_height(lines, li: int, spacing: float) -> float:
    """渲染端该行的整块高度 = 文字行框 + 块内边距 + 段间距额外留白。"""
    from cs_text_editor.styles import block_text_size
    from cs_text_editor.views.pixel_layout import _block_padding

    line = lines[li]
    base = block_text_size(line.block_type, line.level, BODY)
    pad_top, pad_bottom, _left = _block_padding(line)
    extra_top, extra_bottom = block_padding_extra(
        lines, li, spacing, BODY, LINE_HEIGHT
    )
    return base * LINE_HEIGHT + pad_top + pad_bottom + extra_top + extra_bottom


def test_layout_cache_row_height_matches_render_contract():
    lines = _lines()
    for spacing in (0.0, 0.5, 1.0):
        cache = LineLayoutCache(lines, 800.0, LINE_HEIGHT, BODY, paragraph_spacing=spacing)
        for li in (0, 1, 3, 4, 5, 10, 11):
            layout = cache.get(li)
            assert layout is not None
            assert layout.height == pytest.approx(_render_contract_height(lines, li, spacing))


def test_layout_cache_hit_test_lands_on_block_inside_its_own_extra_gap():
    """落在额外留白里的 Y 仍归到该段落的块上（不会漏到相邻段落）。"""
    lines = _lines()
    cache = LineLayoutCache(lines, 800.0, LINE_HEIGHT, BODY, paragraph_spacing=1.0)
    para2 = cache.get(1)
    assert para2 is not None
    # 段落二的顶部留白区（2 + 12.8 高）里点一下
    hit = cache.hit_test(10.0, para2.top + 1.0)
    assert hit is not None and hit[0] == 1
    # 段落二文字区
    hit_text = cache.hit_test(10.0, para2.text_top + 2.0)
    assert hit_text is not None and hit_text[0] == 1


def test_default_spacing_layout_cache_is_unchanged():
    """默认 0.0：不传 paragraph_spacing 与传 0.0 的行高逐位相同（向后兼容）。"""
    lines = _lines()
    default_cache = LineLayoutCache(lines, 800.0, LINE_HEIGHT, BODY)
    explicit_cache = LineLayoutCache(lines, 800.0, LINE_HEIGHT, BODY, paragraph_spacing=0.0)
    for li in range(len(lines)):
        a, b = default_cache.get(li), explicit_cache.get(li)
        assert a is not None and b is not None
        assert (a.top, a.height) == (b.top, b.height)


def _scroll_ctx(doc, *, paragraph_spacing: float = 0.0):
    """构造 build_scroll 需要的最小 ctx（照 tests/test_scroll_extent.py 的手法）。"""
    ctx = MagicMock()
    ctx.document = doc
    ctx.body_font_size = BODY
    ctx.line_height = LINE_HEIGHT
    ctx.paragraph_spacing = paragraph_spacing
    ctx.content_width = 800.0
    ctx.viewport_h_ref.current = 600.0
    ctx.layout_cache_ref.current = None
    ctx.line_heights_ref.current = {}
    ctx.offset_prefix_ref.current = None
    for slot, fn in build_scroll(ctx).items():
        setattr(ctx, slot, fn)
    return ctx


def test_scroll_estimate_equals_render_contract():
    """滚动估算 == 渲染口径：段落块的估算高随段间距变化，空行不受影响。"""
    doc = parse_markdown(MD)
    for spacing in (0.0, 0.5, 1.0):
        ctx = _scroll_ctx(doc, paragraph_spacing=spacing)
        for li in (0, 1, 3, 4, 5, 10, 11):
            assert ctx.estimate_line_height(li) == pytest.approx(
                _render_contract_height(doc.lines, li, spacing)
            )
        # 空行不加段间距：与 0.0 时同高
        assert ctx.estimate_line_height(2) == pytest.approx(
            BODY * LINE_HEIGHT + 2 * Spacing.XS
        )


def test_scroll_estimate_memo_invalidates_when_spacing_changes():
    """行高估算 memo 的指纹含段间距：同一个 ctx 改段间距后必须重算。"""
    doc = parse_markdown(MD)
    ctx = _scroll_ctx(doc, paragraph_spacing=0.0)
    before = ctx.estimate_line_height(0)
    ctx.paragraph_spacing = 1.0
    after = ctx.estimate_line_height(0)
    assert after == pytest.approx(before + 2 * HALF_AT_ONE)
    assert after == pytest.approx(_render_contract_height(doc.lines, 0, 1.0))


def test_layout_cache_built_by_scroll_group_uses_ctx_paragraph_spacing():
    """build_scroll 建缓存时必须把 ctx.paragraph_spacing 传进去（否则命中错位）。"""
    doc = parse_markdown(MD)
    ctx = _scroll_ctx(doc, paragraph_spacing=1.0)
    cache = ctx.get_layout_cache()
    layout = cache.get(0)
    assert layout is not None
    assert layout.height == pytest.approx(_render_contract_height(doc.lines, 0, 1.0))


def test_island_measured_height_is_not_double_counted():
    """目录 / 公式的**实测**高度已含段间距留白 → 估算不得再叠一次。

    实测值走 `_ISLAND_HEIGHT_MEMO`（按内容签名记忆）：键里带了段间距，
    改段间距后旧实测自动作废、回到占位估算 + 新留白。
    """
    doc = parse_markdown("[toc]\n\n## 章节一\n\n## 章节二\n\n段落\n")
    ctx = _scroll_ctx(doc, paragraph_spacing=1.0)
    cbs = build_scroll(ctx)
    toc_li = 0
    cbs["on_line_size_change"](toc_li, 260.0)  # 实测（整块高度，已含段间距）
    assert cbs["estimate_line_height"](toc_li) == pytest.approx(260.0)

    # 实测值已含段间距留白：清空实测缓存后从「岛屿记忆」取回的仍是 260（不叠 extra）
    cbs["reset_line_heights"]()
    assert cbs["estimate_line_height"](toc_li) == pytest.approx(260.0)

    # 改段间距：旧实测不再沿用（键里带段间距），回到占位估算 + 新留白
    ctx.paragraph_spacing = 0.0
    cbs["reset_line_heights"]()
    placeholder = BODY * LINE_HEIGHT + 4
    assert cbs["estimate_line_height"](toc_li) == pytest.approx(placeholder)


def test_hit_test_xy_respects_extra_padding():
    """跨行拖选命中：Y 落在额外留白里也落到对应的段落块上。"""
    doc = parse_markdown(MD)
    ctx = _scroll_ctx(doc, paragraph_spacing=1.0)
    line0_h = _render_contract_height(doc.lines, 0, 1.0)
    # anchor 行（0）内容坐标里 y=0 落在行首 → 行 0
    hit0 = ctx.hit_test_xy(0, 10.0, 0.0)
    assert hit0 is not None and hit0[0] == 0
    # 行 0 的整块高度（含其底部留白）之后 → 落到行 1（段落二）
    hit1 = ctx.hit_test_xy(0, 10.0, line0_h - Spacing.XS)
    assert hit1 is not None and hit1[0] == 1


# ---------------------------------------------------------------------------
# 4. 设置面板
# ---------------------------------------------------------------------------


def _dialog_settings(**overrides) -> dict:
    out = {}
    for key, value in DEFAULT_SETTINGS.items():
        out[key] = dict(value) if isinstance(value, dict) else value
    out.update(overrides)
    return out


def _slider_in_row(tree: object, label: str) -> ft.Slider:
    rows = [
        n
        for n in walk(tree)
        if isinstance(n, ft.Row)
        and label in [t.value for t in walk(n) if isinstance(t, ft.Text)]
        and any(isinstance(x, ft.Slider) for x in walk(n))
    ]
    assert rows, f"未找到「{label}」滑杆行"
    row = min(rows, key=lambda n: len(list(walk(n))))
    return next(x for x in walk(row) if isinstance(x, ft.Slider))


def _reset_button(tree: object, label: str) -> object:
    """滑杆行里的「恢复默认」按钮（按标签找到行，再取行内带 tooltip 的按钮）。"""
    rows = [
        n
        for n in walk(tree)
        if isinstance(n, ft.Row)
        and label in [t.value for t in walk(n) if isinstance(t, ft.Text)]
        and any(isinstance(x, ft.Slider) for x in walk(n))
    ]
    row = min(rows, key=lambda n: len(list(walk(n))))
    buttons = [
        n
        for n in walk(row)
        if isinstance(n, ft.Container) and getattr(n, "tooltip", None)
    ]
    assert len(buttons) == 1, f"「{label}」行应恰好一个恢复默认按钮，实际 {len(buttons)}"
    return buttons[0]


def _row_texts(tree: object, label: str) -> list[str]:
    rows = [
        n
        for n in walk(tree)
        if isinstance(n, ft.Row)
        and label in [t.value for t in walk(n) if isinstance(t, ft.Text)]
        and any(isinstance(x, ft.Slider) for x in walk(n))
    ]
    row = min(rows, key=lambda n: len(list(walk(n))))
    return [t.value for t in walk(row) if isinstance(t, ft.Text) and isinstance(t.value, str)]


def _render_appearance(settings: dict):
    calls: list[tuple[str, object]] = []
    mgr = ShortcutManager(settings, lambda k, v: calls.append((k, v)))
    harness = RenderHarness()
    tree = harness.render(
        lambda: sd.SettingsDialog(
            open_state=True,
            tab="appearance",
            settings=settings,
            theme_mode=ft.ThemeMode.LIGHT,
            shortcut_focus=(None, None),
            shortcut_mgr=mgr,
            on_close=lambda: None,
            on_select_tab=lambda _tab: None,
            on_update=lambda k, v: calls.append((k, v)),
            on_reset_all=lambda: None,
            on_reset_shortcuts=lambda: None,
            on_import=lambda: None,
            on_export=lambda: None,
        )
    )
    return harness, tree, calls


def test_appearance_panel_exposes_paragraph_spacing_slider():
    """外观 → 字体与排版：段间距滑杆的范围 / 档位 / 数值显示 / 回调键名。"""
    settings = _dialog_settings()
    harness, tree, calls = _render_appearance(settings)
    try:
        slider = _slider_in_row(tree, "段间距")
        assert (slider.min, slider.max, slider.divisions) == (
            MIN_PARAGRAPH_SPACING,
            MAX_PARAGRAPH_SPACING,
            20,
        )
        assert slider.value == DEFAULT_PARAGRAPH_SPACING
        assert f"{DEFAULT_PARAGRAPH_SPACING} 行" in _row_texts(tree, "段间距")
        harness.interact(
            invoke,
            slider.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=1.2)),
        )
        assert ("paragraph_spacing", 1.2) in calls
    finally:
        harness.dispose()


def test_slider_shows_normalized_value_for_out_of_range_setting():
    """手改成越界值：滑杆显示钳制后的值（不出现 2.0 以上 / 0 以下的空档）。"""
    settings = _dialog_settings(paragraph_spacing=9)
    harness, tree, _calls = _render_appearance(settings)
    try:
        assert _slider_in_row(tree, "段间距").value == MAX_PARAGRAPH_SPACING
        assert "2.0 行" in _row_texts(tree, "段间距")
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 5. 真实 App 端到端
# ---------------------------------------------------------------------------


def _line_view_props(tree: object) -> list[tuple[str, tuple[float, float]]]:
    """渲染树里每个行控件（LineView）的 (块类型, 段间距额外留白)。"""
    out: list[tuple[str, tuple[float, float]]] = []
    for node in walk(tree):
        key = getattr(node, "key", None)
        if (
            isinstance(key, str)
            and key.startswith("line-")
            and type(node).__name__ == "Component"
            and isinstance(getattr(node, "kwargs", None), dict)
            and "pad_extra" in node.kwargs
        ):
            line = node.kwargs["line"]
            out.append((line.block_type.name, node.kwargs["pad_extra"]))
    return out


APP_MD = "段落一\n段落二\n\n段落三\n"


def test_app_default_settings_leave_layout_untouched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """老 settings.json（缺 paragraph_spacing）→ 走默认 0.0：整篇不加额外留白。"""
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"sample_shown": False, "sidebar_open": False}), encoding="utf-8"
    )
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(path))
    monkeypatch.setattr(app_module, "SAMPLE_MD", APP_MD)
    harness = RenderHarness()
    try:
        harness.render(App)
        props = _line_view_props(harness.tree)
        assert props, "未渲染出任何行控件"
        assert all(extra == (0.0, 0.0) for _kind, extra in props)
    finally:
        harness.dispose()


def test_app_setting_change_adds_gap_between_adjacent_paragraphs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """真实 App 端到端：拖「段间距」滑杆 → **相邻段落**也立刻拉开，空行不变，且落盘。"""
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"sample_shown": False, "sidebar_open": False}), encoding="utf-8"
    )
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(path))
    monkeypatch.setattr(app_module, "SAMPLE_MD", APP_MD)
    harness = RenderHarness()
    try:
        harness.render(App)
        props = _line_view_props(harness.tree)
        assert all(extra == (0.0, 0.0) for _kind, extra in props), "默认 0.0 不该留白"

        handler = harness.page.on_keyboard_event
        assert handler is not None
        harness.interact(
            handler,
            types.SimpleNamespace(key=",", ctrl=True, shift=False, alt=False, meta=False),
        )
        # 「段间距」在外观 tab：先点左侧导航切过去
        items = [
            n
            for n in walk(harness.tree)
            if isinstance(n, ft.Container)
            and getattr(n, "on_click", None) is not None
            and "外观" in [t.value for t in walk(n) if isinstance(t, ft.Text)]
        ]
        assert items, "未找到设置导航项「外观」"
        harness.interact(invoke, min(items, key=lambda n: len(list(walk(n)))).on_click, None)

        slider = _slider_in_row(harness.tree, "段间距")
        harness.interact(
            invoke,
            slider.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=1.0)),
        )

        # 1.0 行 × 16 × 1.6 = 25.6 → 每侧 12.8
        props = _line_view_props(harness.tree)
        assert {extra for kind, extra in props if kind == "PARAGRAPH"} == {(12.8, 12.8)}
        assert {extra for kind, extra in props if kind == "BLANK"} == {(0.0, 0.0)}
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["paragraph_spacing"] == 1.0

        # 点「恢复默认」按钮 → 回到默认 0.0（不再留白）并落盘
        harness.interact(
            invoke,
            _reset_button(harness.tree, "段间距").on_click,
            types.SimpleNamespace(control=None),
        )
        props = _line_view_props(harness.tree)
        assert all(extra == (0.0, 0.0) for _kind, extra in props)
        assert json.loads(path.read_text(encoding="utf-8"))["paragraph_spacing"] == (
            DEFAULT_PARAGRAPH_SPACING
        )
        # 面板跟着状态走：滑杆回落到默认档，按钮回到置灰不可点
        assert _slider_in_row(harness.tree, "段间距").value == DEFAULT_PARAGRAPH_SPACING
        assert _reset_button(harness.tree, "段间距").on_click is None
    finally:
        harness.dispose()
