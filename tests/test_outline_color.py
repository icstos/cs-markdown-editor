"""大纲配色守卫：侧栏**不**用级别色，层级只靠缩进 + 字重；卡片仍与正文同源。

历史与现状（读这行之前先记住这是**有意为之的取舍**，不是漏改）：

2026-09 曾让侧栏大纲的文字与色条逐级取 `styles.heading_text_color(level)`，
使「大纲这一条」与「正文那行标题」颜色一致。2026-12 起改为**光标跟随高亮**
（见 tests/test_outline_active.py）：侧栏是导航栏，一个列表里同时用六级彩色
文字，会和唯一真正需要跳出来的信号——「你现在在这一节」——抢注意力。于是：

1. **侧栏条目不按级别换色**：所有条目的文字都是正文色 `c.text`（唯一的例外是
   当前章节那一条，用主题色 `c.link`——那是「当前位置」信号，不是级别信号）；
2. **层级仍逐级可辨**：缩进 (lvl-1)*14px + 字号 `outline_heading_size(lvl)`
   （13.5→11 等差 -0.5）+ 字重 `outline_heading_weight(lvl)`（= 编辑区字重整体降一档）。
   三者同向递减：级别越高越靠左、越大、越粗；
3. **文档内 `[toc]` 卡片保持不变**：它嵌在正文里、与标题同处一个阅读上下文，
   仍按级别着色，且与编辑区标题**同源**（同一取色口 `heading_text_color`）。

本文件把这三条钉死，防止以后有人「顺手把侧栏颜色加回来」或者「顺手把卡片也
改成单色」——两者都会破坏上面这套分工。
"""

import itertools
import sys
from pathlib import Path

import pytest
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.models.document import BlockType
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.styles import (
    _HEADING_WEIGHTS,
    _OUTLINE_HEADING_SIZES,
    _OUTLINE_HEADING_WEIGHTS,
    block_text_size,
    get_colors,
    heading_text_color,
    outline_heading_size,
    outline_heading_weight,
)
from cs_markdown_editor.utils.toc import compute_toc
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.segment_view import raw_to_visible_spans
from cs_markdown_editor.views.toc import render_outline_panel
from tests.harness import RenderHarness, walk

LEVELS = (1, 2, 3, 4, 5, 6)
MODES = (ft.ThemeMode.LIGHT, ft.ThemeMode.DARK)


# ---------------------------------------------------------------------------
# 取材
# ---------------------------------------------------------------------------


def _heading_doc():
    """一篇每个级别各一个标题的文档（含一个 [toc] 目录块）。"""
    body = "\n\n".join(f"{'#' * lv} 标题{lv}" for lv in LEVELS)
    return parse_markdown(f"{body}\n\n[toc]\n")


def _editor_heading_styles(doc) -> dict[int, tuple[str, ft.FontWeight]]:
    """编辑区渲染路径（raw_to_visible_spans）产出的 (色, 字重)，按级别索引。

    走的是 RenderedLine 用的同一个入口，因此这里比对的是**真实渲染结果**，
    而不是「两边都读同一个常量」这种同义反复。
    """
    out: dict[int, tuple[str, ft.FontWeight]] = {}
    for line in doc.lines:
        if line.block_type != BlockType.HEADING:
            continue
        size = block_text_size(BlockType.HEADING, line.level)
        spans = raw_to_visible_spans(line, size, None, line.level)
        text = line.raw.lstrip("#").strip()
        span = next((s for s in spans if s.text == text), None)
        assert span is not None and span.style is not None, (
            f"H{line.level} 未渲染出内容 span：{[s.text for s in spans]}"
        )
        out[line.level] = (span.style.color, span.style.weight)
    assert sorted(out) == list(LEVELS), f"取材文档不完整：{sorted(out)}"
    return out


def _outline_rows(mode, active: int | None = None):
    """渲染侧栏大纲，按行返回 (文字, 文字色, 字重, 左缩进, 底色, 字号)。"""
    doc = _heading_doc()
    entries = compute_toc(doc)

    @ft.component
    def _Root():
        return render_outline_panel(entries, active, lambda _i: None, mode)

    harness = RenderHarness()
    try:
        harness.page.theme_mode = mode
        harness.render(_Root)
        rows = {}
        for node in walk(harness.tree):
            if isinstance(node, ft.Container) and str(node.key or "").startswith("toc-"):
                text = next(t for t in walk(node) if isinstance(t, ft.Text))
                rows[node.key] = (
                    str(text.value),
                    text.color,
                    text.weight,
                    node.padding.left,
                    node.bgcolor,
                    text.size,
                )
        return [rows[k] for k in sorted(rows, key=lambda k: int(k.split("-")[1]))]
    finally:
        harness.dispose()


def _toc_card_styles(mode) -> dict[str, tuple[str, ft.FontWeight]]:
    """渲染文档内 [toc] 卡片，返回 {标题文本: (色, 字重)}。

    卡片内部与真实 App 一致地走 `_current_colors()`（读 page.theme_mode），
    因此这里设页面主题而不是把配色塞进去。
    """
    doc = _heading_doc()
    entries = compute_toc(doc)
    line = next(ln for ln in doc.lines if ln.block_type == BlockType.TOC)

    @ft.component
    def _Root():
        return LineView(line, 0, toc_entries=entries, on_jump_to=lambda _i: None)

    harness = RenderHarness()
    try:
        harness.page.theme_mode = mode
        harness.render(_Root)
        return {
            str(node.value): (node.color, node.weight)
            for node in harness.find(
                lambda n: isinstance(n, ft.Text) and str(n.value or "").startswith("标题")
            )
        }
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 1. 侧栏：一个中性色，级别不再占颜色
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_outline_text_is_one_neutral_color_regardless_of_level(mode):
    """六级标题在大纲里取到**同一个**正文色（不按级别分色）。"""
    rows = _outline_rows(mode)
    assert [r[0] for r in rows] == [f"标题{lv}" for lv in LEVELS]
    colors = {r[1] for r in rows}
    assert colors == {get_colors(mode).text}, f"大纲文字色应统一为正文色：{colors}"


@pytest.mark.parametrize("mode", MODES)
def test_outline_has_no_level_color_bars(mode):
    """侧栏不再有级别色条：行内除文字外没有任何着色块（唯一的例外是高亮底）。"""
    doc = _heading_doc()
    entries = compute_toc(doc)

    @ft.component
    def _Root():
        return render_outline_panel(entries, None, lambda _i: None, mode)

    harness = RenderHarness()
    try:
        harness.page.theme_mode = mode
        harness.render(_Root)
        colored = [
            node
            for node in walk(harness.tree)
            if isinstance(node, ft.Container)
            and node.bgcolor is not None
            and not str(node.key or "").startswith("toc-")
        ]
        assert colored == [], f"大纲里出现了多余的着色块：{[c.bgcolor for c in colored]}"
    finally:
        harness.dispose()


@pytest.mark.parametrize("mode", MODES)
def test_outline_active_row_is_the_only_colored_one(mode):
    """当前章节那一行用主题色底 + 主题色文字；其余行中性色。"""
    c = get_colors(mode)
    rows = _outline_rows(mode, active=2)
    assert rows[2][1] == c.link, f"当前章节文字应为主题色：{rows[2][1]}"
    assert rows[2][4] == ft.Colors.with_opacity(0.12, c.link), (
        f"当前章节底色应为 12% 主题色：{rows[2][4]}"
    )
    for i, row in enumerate(rows):
        if i == 2:
            continue
        assert row[1] == c.text, f"第 {i} 行不该跟着当前章节变色：{row[1]}"
        assert row[4] is None, f"第 {i} 行不该有底色：{row[4]}"


def test_outline_colors_follow_the_theme():
    """两套主题下大纲取到不同的色组：证明没有写死颜色。"""
    light = [r[1] for r in _outline_rows(ft.ThemeMode.LIGHT)]
    dark = [r[1] for r in _outline_rows(ft.ThemeMode.DARK)]
    assert light != dark
    assert all(a != b for a, b in zip(light, dark, strict=True)), (
        f"逐级都应与暗色版不同：light={light} dark={dark}"
    )


@pytest.mark.parametrize("mode", MODES)
def test_outline_indent_encodes_the_level(mode):
    """级别改用缩进表达：每深一级多 14px（同一缩进通道，逐级递增）。"""
    rows = _outline_rows(mode)
    lefts = [r[3] for r in rows]
    assert lefts == sorted(lefts) and len(set(lefts)) == len(LEVELS), f"缩进不合规：{lefts}"
    steps = {b - a for a, b in itertools.pairwise(lefts)}
    assert steps == {14}, f"每级缩进应恒为 14px：{steps}"


# ---------------------------------------------------------------------------
# 2. 层级：大纲字重 = 编辑区整体降一档（与颜色方案无关，一直有效）
# ---------------------------------------------------------------------------


def _weight_num(w: ft.FontWeight) -> int:
    """FontWeight → 数值（'w600' → 600）。"""
    raw = str(getattr(w, "value", w))
    assert raw.startswith("w") and raw[1:].isdigit(), f"非数值字重：{w}"
    return int(raw[1:])


def test_outline_weight_is_editor_weight_shifted_down_one_step():
    """大纲字重 = 编辑区字重 -100（整体降一档）。

    降档是为了 12px 紧凑列表不糊（编辑区那套按 30→15px 设计）；「同序」正是
    由「逐级 -100」保证的——不会出现 H3 比 H2 粗这类层级错乱。
    """
    for lv in LEVELS:
        editor = _weight_num(_HEADING_WEIGHTS[lv])
        outline = _weight_num(_OUTLINE_HEADING_WEIGHTS[lv])
        assert outline == editor - 100, f"H{lv} 字重未按档位换算：{editor} → {outline}"


def test_outline_weight_helper_falls_back_for_unknown_level():
    """级别越界回退常规字重，不抛错。"""
    assert outline_heading_weight(0) == ft.FontWeight.NORMAL
    assert outline_heading_weight(9) == ft.FontWeight.NORMAL


@pytest.mark.parametrize("mode", MODES)
def test_outline_weight_matches_the_helper(mode):
    """渲染出来的字重确实走 outline_heading_weight（而不是另写一套）。"""
    rows = _outline_rows(mode)
    for (_text, _color, weight, _left, _bg, _size), lv in zip(rows, LEVELS, strict=True):
        assert weight == outline_heading_weight(lv)


# ---------------------------------------------------------------------------
# 2b. 字号：与字重同向递减，六级各差 0.5px，下限 11px
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_outline_size_steps_down_half_a_point_per_level(mode):
    """六级各差 0.5px（等差）：H1 13.5 → H6 11，读起来是均匀的梯度而非跳变。"""
    sizes = [row[5] for row in _outline_rows(mode)]
    assert sizes == [13.5, 13.0, 12.5, 12.0, 11.5, 11.0], f"字号阶梯不符：{sizes}"
    steps = {round(a - b, 2) for a, b in itertools.pairwise(sizes)}
    assert steps == {0.5}, f"相邻级别应恒差 0.5px：{steps}"


@pytest.mark.parametrize("mode", MODES)
def test_outline_size_and_weight_never_disagree(mode):
    """字号与字重**同向**：不会出现「更高级却更小/更细」的矛盾层级。"""
    rows = _outline_rows(mode)
    sizes = [row[5] for row in rows]
    weights = [_weight_num(row[2]) for row in rows]
    assert sizes == sorted(sizes, reverse=True), f"字号未随级别递减：{sizes}"
    assert weights == sorted(weights, reverse=True), f"字重未随级别递减：{weights}"


@pytest.mark.parametrize("mode", MODES)
def test_outline_size_stays_legible(mode):
    """最小档不低于 11px：侧栏正文色中文在该下限以上才不糊（1.5 倍缩放 ≈16.5 物理像素）。"""
    assert min(row[5] for row in _outline_rows(mode)) >= 11.0


def test_outline_size_matches_the_helper():
    """渲染出来的字号确实走 outline_heading_size，越界回退最小档（不变成 0 号字）。"""
    for lv in LEVELS:
        assert outline_heading_size(lv) == _OUTLINE_HEADING_SIZES[lv]
    assert outline_heading_size(0) == 11.0
    assert outline_heading_size(9) == 11.0


# ---------------------------------------------------------------------------
# 3. 文档内 [toc] 卡片：保持级别着色，且与编辑区标题同源
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_toc_card_still_shares_editor_heading_colors(mode):
    """卡片条目逐级取到编辑区标题**真渲染出来**的色（同源不变式仍然有效）。"""
    harness = RenderHarness()
    try:
        harness.page.theme_mode = mode
        editor, card = harness.interact(
            lambda: (_editor_heading_styles(_heading_doc()), _toc_card_styles(mode))
        )
    finally:
        harness.dispose()

    assert len(card) == len(LEVELS), f"卡片条目数不符：{sorted(card)}"
    for lv in LEVELS:
        assert card[f"标题{lv}"][0] == editor[lv][0], (
            f"H{lv} 卡片文字色 {card[f'标题{lv}'][0]} != 编辑区标题色 {editor[lv][0]}"
        )


@pytest.mark.parametrize("mode", MODES)
def test_heading_text_color_reads_the_theme_token(mode):
    """取色口逐级等于该主题的 heading_colors；越界回退正文色。"""
    colors = get_colors(mode)
    for lv in LEVELS:
        assert heading_text_color(lv, colors) == colors.heading_colors[lv]
    assert heading_text_color(0, colors) == colors.text
    assert heading_text_color(9, colors) == colors.text
