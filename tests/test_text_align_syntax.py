"""块级自定义文本对齐容器（::: center ... :::）测试。

覆盖：
1. 容器语法解析：四种对齐类型 / 冒号数量 / 空白 / 嵌套层级 / 转义 / 未闭合 /
   围栏保护（代码块 / 公式 / 元数据）/ 内部行内 Markdown。
2. 行级上下文落地：围栏行 `BlockType.ALIGN_FENCE`、内容行 `line.text_align`、
   序列化 raw 守恒、strip_markdown 去标记、开关关闭后恢复字面文本、整篇重解析。
3. 渲染布局：居中 / 右对齐视觉行偏移、两端对齐字距、围栏行不偏移；LineView
   真实渲染居中行带水平偏移且文本内容正确。
4. 选区工具条 / 快捷键：四个对齐按钮与动作注册、激活态；包裹顶层行 / 多行选区、
   同对齐再点取消、换对齐改写开头行、跨容器边界安全跳过、光标模式包裹。
5. HTML 导出：`<div style="text-align:...">` 嵌套 div、转义 / 关闭开关字面输出、
   代码块内不解析。
6. pandoc 导出：开头行改写为 `::: {style="text-align:...}"`、关闭开关传入
   `-fenced_divs`、代码块 / 未配对行不动。
"""

from __future__ import annotations

import types

import pytest
import ui
from ui import ft

import cs_markdown_editor.parser as parser
from cs_markdown_editor.config.settings import DEFAULT_SETTINGS
from cs_markdown_editor.models.document import BlockType, SegType
from cs_markdown_editor.parser import MarkdownExtensions
from cs_markdown_editor.services.export import (
    _pandoc_aligned_markdown,
    _pandoc_extension_args,
)
from cs_markdown_editor.services.shortcuts import ACTION_REGISTRY, DEFAULT_SHORTCUTS
from cs_markdown_editor.text_align import (
    ALIGN_BY_FORMAT,
    ALIGN_FORMAT_NAMES,
    ALIGN_ORDER,
    align_close_line,
    align_open_line,
    parse_close_fence,
    parse_open_fence,
    resolve_align_states,
)
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.utils.segment_helpers import align_gutter, line_alignment
from cs_markdown_editor.views._align_fence import (
    compact_fence_indices,
    gutter_mark_icon,
    gutter_mark_kind,
    gutter_tooltip,
    is_compact_fence,
)
from cs_markdown_editor.views.editor._inline_format import build_inline_format
from cs_markdown_editor.views.editor._selection_toolbar import active_formats
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.pixel_layout import (
    LineLayoutCache,
    _block_padding,
    _compute_wrap_width,
    _line_visual_layout,
)
from cs_markdown_editor.views.selection_toolbar import SELECTION_TOOLBAR_ITEMS
from cs_markdown_editor.styles import block_text_size
from tests.harness import RenderHarness, walk

ALIGN_CASES = [
    ("left", "left"),
    ("center", "center"),
    ("right", "right"),
    ("justify", "justify"),
]


# ---------------------------------------------------------------------------
# 1. 容器语法解析
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("align,_name", ALIGN_CASES)
def test_four_alignment_types_open_close(align, _name):
    md = f"::: {align}\n内容一\n:::\n"
    states = resolve_align_states(md.split("\n"))
    assert states[0].role == "open"
    assert states[0].align == align
    assert states[0].colons == 3
    assert states[1].role == ""
    assert states[1].align == align
    assert states[2].role == "close"
    assert states[2].colons == 3
    assert states[2].align == align


def test_open_fence_whitespace_and_colon_count():
    assert parse_open_fence("::: center") == (3, "center")
    assert parse_open_fence("  ::: center  ") == (3, "center")
    assert parse_open_fence(":::center") == (3, "center")
    assert parse_open_fence("::::\tright \t") == (4, "right")
    assert parse_open_fence("::: center extra") is None
    assert parse_open_fence("::: middle") is None
    assert parse_open_fence(":: center") is None  # 只有 2 个冒号
    assert parse_open_fence(":::") is None  # 缺少对齐类型


def test_close_fence_requires_only_colons_and_same_count():
    assert parse_close_fence(":::") == 3
    assert parse_close_fence("  :::  ") == 3
    assert parse_close_fence(":::::") == 5
    assert parse_close_fence("::: x") is None
    assert parse_close_fence("::") is None
    # 闭合冒号数量必须与开头一致（多 / 少都不闭合）
    md = "::: center\na\n::::\n:::\n"
    states = resolve_align_states(md.split("\n"))
    assert states[2].role == ""  # :::: 不是 3 个冒号容器的闭合
    assert states[3].role == "close"
    assert states[1].align == "center" and states[2].align == "center"


def test_nesting_distinguishes_levels_by_colon_count():
    md = (
        ":::: center\n"
        "外层\n"
        "::: right\n"
        "内层\n"
        ":::\n"
        "回到外层\n"
        "::::\n"
    )
    states = resolve_align_states(md.split("\n"))
    assert states[0].role == "open" and states[0].colons == 4 and states[0].align == "center"
    assert states[1].align == "center" and states[1].depth == 1
    assert states[2].role == "open" and states[2].align == "right" and states[2].colons == 3
    assert states[3].align == "right" and states[3].depth == 2
    assert states[4].role == "close" and states[4].colons == 3
    assert states[5].align == "center" and states[5].depth == 1
    assert states[6].role == "close" and states[6].colons == 4


def test_inner_colon_count_must_be_smaller_than_outer():
    # 内层 5 个冒号 >= 外层 4：不构成容器，按内容文本处理
    md = ":::: center\n::::: right\n文字\n:::::\n::::\n"
    states = resolve_align_states(md.split("\n"))
    assert states[0].role == "open" and states[0].colons == 4
    assert states[1].role == "" and states[1].align == "center"
    assert states[2].align == "center"
    assert states[3].role == "" and states[3].align == "center"
    assert states[4].role == "close" and states[4].colons == 4


def test_same_colon_count_cannot_nest():
    md = "::: center\n::: right\nx\n:::\n:::\n"
    states = resolve_align_states(md.split("\n"))
    assert states[0].role == "open"
    assert states[1].role == ""  # 同数量不能嵌套，按内容文本
    assert states[2].align == "center"
    assert states[3].role == "close"  # 关闭外层
    assert states[4].role == ""  # 多余闭合不生效


def test_unclosed_opener_is_literal_but_inner_valid_container_still_works():
    # 外层 4 冒号未闭合 → 普通文本；内部 3 冒号容器合法开闭仍有效
    md = ":::: center\n未闭合的外层\n::: right\n内层\n:::\n"
    states = resolve_align_states(md.split("\n"))
    assert states[0].role == "" and states[0].align == ""  # 未闭合 → 普通文本
    assert states[1].align == ""
    assert states[2].role == "open" and states[2].align == "right"
    assert states[3].align == "right"
    assert states[4].role == "close"


def test_escaped_line_start_is_literal_not_container():
    md = "\\::: center\n正文\n\\:::\n"
    doc = parser.parse_markdown(md)
    assert all(
        ln.block_type != BlockType.ALIGN_FENCE for ln in doc.lines
    )
    assert all(line_alignment(ln) == "" for ln in doc.lines)
    # 转义后的可见文本是去掉反斜杠的字面标记（普通段落行）
    assert "".join(seg.text for seg in doc.lines[0].segments) == "::: center"


def test_code_math_and_frontmatter_contents_are_protected():
    md = (
        "```md\n"
        "::: center\n"
        "代码里的\n"
        ":::\n"
        "```\n"
        "\n"
        "$$\n"
        "::: center\n"
        "$$\n"
    )
    doc = parser.parse_markdown(md)
    assert all(ln.block_type != BlockType.ALIGN_FENCE for ln in doc.lines)
    assert all(line_alignment(ln) == "" for ln in doc.lines)

    md2 = "---\ntitle: x\n::: center\n---\n正文\n"
    doc2 = parser.parse_markdown(md2)
    assert all(ln.block_type != BlockType.ALIGN_FENCE for ln in doc2.lines)


def test_inline_markdown_inside_container_parses_into_segments():
    md = "::: center\n支持 **粗体** 与 *斜体* 和 `code`\n:::\n"
    doc = parser.parse_markdown(md)
    content = doc.lines[1]
    kinds = [s.seg_type for s in content.segments]
    assert SegType.STRONG in kinds
    assert SegType.EMPHASIS in kinds
    assert SegType.CODESPAN in kinds
    assert "".join(s.raw for s in content.segments) == "支持 **粗体** 与 *斜体* 和 `code`"


# ---------------------------------------------------------------------------
# 2. 行级上下文 / 序列化 / 开关
# ---------------------------------------------------------------------------

def test_parse_markdown_sets_fence_and_content_context():
    md = "::: center\n居中\n:::\n普通"
    doc = parser.parse_markdown(md)
    fence_open, content, fence_close, plain = doc.lines
    assert fence_open.block_type == BlockType.ALIGN_FENCE
    assert fence_open.align_role == "open"
    assert fence_open.align_kind == "center"
    assert fence_open.align_colons == 3
    assert fence_open.segments[0].seg_type == SegType.ALIGN_FENCE
    assert fence_open.text_align == ""
    assert content.text_align == "center"
    assert line_alignment(content) == "center"
    assert fence_close.block_type == BlockType.ALIGN_FENCE
    assert fence_close.align_role == "close"
    assert plain.text_align == ""


def test_serialize_roundtrip_and_strip_markdown():
    md = "::: center\n居中 **粗体**\n:::"
    doc = parser.parse_markdown(md)
    assert parser.serialize(doc) == md
    assert parser.strip_markdown(md) == "居中 粗体"


def test_text_align_switch_disabled_restores_literal_text():
    md = "::: center\n居中\n:::\n"
    disabled = MarkdownExtensions(text_align=False)
    doc = parser.parse_markdown(md, extensions=disabled)
    assert all(ln.block_type == BlockType.PARAGRAPH for ln in doc.lines[:3])
    assert all(line_alignment(ln) == "" for ln in doc.lines)
    assert parser.to_html(md, extensions=disabled) == (
        "<p>::: center\n居中\n:::</p>\n"
    )
    # 默认开启且映射到 settings 键
    assert parser.DEFAULT_EXTENSIONS.text_align is True
    assert parser.EXTENSION_SETTING_KEYS["text_align"] == "markdown_text_align"
    assert DEFAULT_SETTINGS["markdown_text_align"] is True


def test_reparse_document_refreshes_context_on_switch():
    md = "::: center\n居中\n:::\n"
    doc = parser.parse_markdown(md)
    assert doc.lines[1].text_align == "center"
    disabled = MarkdownExtensions(text_align=False)
    parser.reparse_document(doc, extensions=disabled)
    assert doc.lines[0].block_type == BlockType.PARAGRAPH
    assert doc.lines[1].text_align == ""
    assert all(ln.raw == raw for ln, raw in zip(doc.lines, md.split("\n")))
    parser.reparse_document(doc, extensions=MarkdownExtensions(text_align=True))
    assert doc.lines[0].block_type == BlockType.ALIGN_FENCE
    assert doc.lines[1].text_align == "center"


def test_context_refreshes_when_fence_line_is_edited():
    from cs_markdown_editor.parser.block import apply_text_align_context

    md = "::: center\n居中\n:::\n"
    doc = parser.parse_markdown(md)
    # 模拟把闭合行改坏（不再是 3 个冒号）：整块失效，内容行恢复未对齐
    doc.lines[2].raw = "::::"
    apply_text_align_context(doc.lines)
    assert doc.lines[0].block_type == BlockType.PARAGRAPH
    assert doc.lines[1].text_align == ""
    # 改回合法闭合：重新识别
    doc.lines[2].raw = ":::"
    apply_text_align_context(doc.lines)
    assert doc.lines[0].block_type == BlockType.ALIGN_FENCE
    assert doc.lines[1].text_align == "center"


# ---------------------------------------------------------------------------
# 3. 渲染布局
# ---------------------------------------------------------------------------

def _vlines(md_line: str, content_width: float = 800.0, cursor=None):
    doc = parser.parse_markdown(md_line)
    line = doc.lines[0]
    base = block_text_size(line.block_type, line.level, 16)
    ww = _compute_wrap_width(content_width, 0.0)
    return line, _line_visual_layout(line, base, ww, cursor_raw_offset=cursor, line_height=1.6)


def test_center_and_right_offsets_and_fence_line_not_aligned():
    # 首行是围栏行不参与对齐；用「取内容行」辅助解析整块
    doc = parser.parse_markdown("::: center\n居中文字\n:::\n")
    content = doc.lines[1]
    fence = doc.lines[0]
    base = block_text_size(content.block_type, content.level, 16)
    ww = _compute_wrap_width(800.0, 0.0)
    cv = _line_visual_layout(content, base, ww, line_height=1.6)
    assert cv[0].offset_x == pytest.approx((800.0 - cv[0].width) / 2.0)
    fv = _line_visual_layout(fence, base, ww, line_height=1.6)
    assert fv[0].offset_x == 0.0

    doc = parser.parse_markdown("::: right\n右对齐文字\n:::\n")
    content = doc.lines[1]
    rv = _line_visual_layout(content, base, ww, line_height=1.6)
    assert rv[0].offset_x == pytest.approx(800.0 - rv[0].width)


def test_justify_distributes_non_last_lines_and_keeps_last_left():
    md = "::: justify\n" + "hello world " * 40 + "\n:::\n"
    doc = parser.parse_markdown(md)
    content = doc.lines[1]
    base = block_text_size(content.block_type, content.level, 16)
    ww = _compute_wrap_width(320.0, 0.0)
    vlines = _line_visual_layout(content, base, ww, line_height=1.6)
    assert len(vlines) >= 2
    justified = [v for v in vlines[:-1] if v.letter_spacing_extra > 0]
    assert len(justified) >= 10
    for vline in justified:
        assert vline.width == pytest.approx(320.0, abs=0.5)
        assert vline.offset_x == 0.0
    assert vlines[-1].letter_spacing_extra == 0.0
    assert vlines[-1].offset_x == 0.0


def test_compact_fence_predicates_and_indices():
    doc = parser.parse_markdown("前\n::: center\n内容\n:::\n后")
    lines = doc.lines
    open_line, content, close_line = lines[1], lines[2], lines[3]
    assert is_compact_fence(open_line, is_active=False) is True
    assert is_compact_fence(close_line, is_active=False) is True
    assert is_compact_fence(open_line, is_active=True) is False
    assert is_compact_fence(open_line, is_active=False, diff_mark="modified") is False
    assert is_compact_fence(open_line, is_active=False, search_hits=[(0, 3, True)]) is False
    assert is_compact_fence(open_line, is_active=False, has_secondary_cursor=True) is False
    assert is_compact_fence(open_line, is_active=False, in_diff_view=True) is False
    # 配对的另一条分隔行被激活 → 本行也展开（容器语法成对完整显示）
    assert is_compact_fence(open_line, is_active=False, partner_active=True) is False
    assert is_compact_fence(content, is_active=False) is False
    # 配对下标：开头 ↔ 闭合互相指向
    assert open_line.align_partner == 3
    assert close_line.align_partner == 1
    assert content.align_partner == -1
    # 整篇收起行号：普通态 / 光标在内容行 → 两个分隔行都收起
    assert compact_fence_indices(lines) == (1, 3)
    assert compact_fence_indices(lines, cursor_li=2) == (1, 3)
    # 光标进入任一分隔行 → 成对展开：两条语法行同时显示源码（不收起）
    assert compact_fence_indices(lines, cursor_li=1) == ()
    assert compact_fence_indices(lines, cursor_li=3) == ()
    # 搜索命中的分隔行显示源码（不收起）；diff 视图全部展开
    assert compact_fence_indices(lines, search_hits={1: [(0, 3, True)]}) == (3,)
    assert compact_fence_indices(lines, in_diff_view=True) == ()
    # 副光标落在的分隔行不收起
    assert compact_fence_indices(lines, secondary_cursor_lines=[3]) == (1,)


def test_empty_container_fences_are_not_compacted():
    """空容器（::: center 紧跟 :::）不收起：否则整块在渲染态凭空消失、无从发现。"""
    doc = parser.parse_markdown("前\n::: center\n:::\n后")
    lines = doc.lines
    assert lines[1].block_type == BlockType.ALIGN_FENCE
    assert lines[1].align_empty is True
    assert lines[2].align_empty is True
    assert is_compact_fence(lines[1], is_active=False) is False
    assert is_compact_fence(lines[2], is_active=False) is False
    assert compact_fence_indices(lines) == ()
    assert gutter_mark_kind(lines, 3) == ""
    idx = LineIndex()
    idx.reset(lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                lines[1],
                idx,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                theme_mode=ft.ThemeMode.LIGHT,
            )
        )
        assert "::: center" in _visible_text(tree)
    finally:
        harness.dispose()
    # 只有空行也算有内容行：分隔行照常收起，首条空行承接对齐槽图标
    blank_doc = parser.parse_markdown("::: center\n\n:::\n")
    blines = blank_doc.lines
    assert blines[0].align_empty is False
    assert compact_fence_indices(blines) == (0, 2)
    assert gutter_mark_kind(blines, 1) == "center"


def test_gutter_mark_kind_only_on_first_content_line():
    doc = parser.parse_markdown("前\n::: center\n内容一\n内容二\n:::\n后")
    lines = doc.lines
    assert gutter_mark_kind(lines, 2) == "center"  # 对齐块首条内容行
    assert gutter_mark_kind(lines, 3) == ""  # 块内后续行不重复显示图标
    assert gutter_mark_kind(lines, 0) == ""  # 容器之外
    assert gutter_mark_kind(lines, 1) == ""  # 分隔行自身不设对齐槽
    assert gutter_mark_kind(lines, 5) == ""  # 闭合行之后（不属容器）
    # 开头分隔行被编辑（激活）/ 搜索命中 / diff 视图 → 不显示图标（该行已显示源码）
    assert gutter_mark_kind(lines, 2, cursor_li=1) == ""
    assert gutter_mark_kind(lines, 2, search_hits={1: [(0, 3, True)]}) == ""
    assert gutter_mark_kind(lines, 2, in_diff_view=True) == ""
    # 光标进入闭合分隔行 → 开头分隔行随配对一起展开（源码显示）→ 槽内图标收起
    assert gutter_mark_kind(lines, 2, cursor_li=4) == ""


def test_nested_container_gutter_mark_is_innermost():
    md = ":::: center\n外层\n::: right\n内层\n:::\n::::\n"
    lines = parser.parse_markdown(md).lines
    assert gutter_mark_kind(lines, 1) == "center"  # 外层首行
    assert gutter_mark_kind(lines, 3) == "right"  # 内层首行（紧邻内层开头行）
    assert gutter_mark_kind(lines, 2) == ""  # 内层开头行本身不设槽


@pytest.mark.parametrize(
    ("align", "icon", "tooltip"),
    [
        ("left", ui.Icons.FORMAT_ALIGN_LEFT, "左对齐 · 点击编辑"),
        ("center", ui.Icons.FORMAT_ALIGN_CENTER, "居中对齐 · 点击编辑"),
        ("right", ui.Icons.FORMAT_ALIGN_RIGHT, "右对齐 · 点击编辑"),
        ("justify", ui.Icons.FORMAT_ALIGN_JUSTIFY, "两端对齐 · 点击编辑"),
    ],
)
def test_gutter_mark_icon_and_tooltip(align, icon, tooltip):
    assert gutter_mark_icon(align) == icon
    assert gutter_tooltip(align) == tooltip
    assert gutter_mark_icon("unknown") == ""


def test_align_gutter_width_and_block_padding():
    doc = parser.parse_markdown("前\n::: center\n内容\n:::")
    lines = doc.lines
    assert align_gutter(lines[2]) == pytest.approx(16.0)
    assert align_gutter(lines[0]) == 0.0  # 容器之外
    assert align_gutter(lines[1]) == 0.0  # 分隔行不设槽
    # 实测文本左内缩：容器外 0；容器内 = 对齐槽宽（渲染侧 wrap_block 的 gutter 列同源）
    assert _block_padding(lines[0])[2] == 0.0
    assert _block_padding(lines[2])[2] == pytest.approx(16.0)
    # 与其它块级缩进叠加（列表 level 0 = 0）
    doc2 = parser.parse_markdown("::: center\n- 列表项\n:::")
    assert _block_padding(doc2.lines[1])[2] == pytest.approx(16.0)


def test_layout_cache_zero_height_for_compact_fence():
    doc = parser.parse_markdown("前\n::: center\n内容\n:::\n后")
    lines = doc.lines
    compact = set(compact_fence_indices(lines))
    cache = LineLayoutCache(
        lines, 800.0, line_height=1.6, body_font_size=16,
        zero_height=lambda li: li in compact,
    )
    fence_layout = cache.get(1)
    content_layout = cache.get(2)
    assert fence_layout.height == 0.0
    assert content_layout.top == pytest.approx(fence_layout.top)  # 分隔行不占行
    assert content_layout.height > 0
    close_layout = cache.get(3)
    assert close_layout.height == 0.0
    after_layout = cache.get(4)
    assert after_layout.top == pytest.approx(close_layout.top)
    # 命中落到内容行（零高行不会被命中，Y 坐标与「该行不存在」等价）
    li, _off = cache.hit_test(0.0, content_layout.top + 4.0)
    assert li == 2


def _visible_text(tree) -> str:
    out = []
    for n in walk(tree):
        if isinstance(n, ft.Text):
            out.append(n.value or "")
            out.extend(getattr(sp, "text", "") or "" for sp in (n.spans or []))
    return "".join(out)


def _align_icon_nodes(tree) -> list:
    return [
        n for n in walk(tree)
        if isinstance(n, ft.Icon)
        and getattr(n, "icon", None) in (
            ui.Icons.FORMAT_ALIGN_LEFT,
            ui.Icons.FORMAT_ALIGN_CENTER,
            ui.Icons.FORMAT_ALIGN_RIGHT,
            ui.Icons.FORMAT_ALIGN_JUSTIFY,
        )
        and getattr(n, "size", 99) != 15  # 排除选区工具条的 15px 按钮图标
    ]


def test_render_content_line_shows_light_gutter_icon_only():
    doc = parser.parse_markdown("::: center\n居中 **粗体** 文字\n:::")
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                doc.lines[1],
                idx,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                theme_mode=ft.ThemeMode.LIGHT,
                align_mark="center",
            )
        )
        visible = _visible_text(tree)
        assert ":::" not in visible  # 不直接显示语法
        assert visible == "居中 粗体 文字"
        icons = _align_icon_nodes(tree)
        assert len(icons) == 1
        assert icons[0].icon == ui.Icons.FORMAT_ALIGN_CENTER
        # 图标极轻量：小字号、无文案（提示走 tooltip）
        assert icons[0].size <= 13
        assert any("居中对齐" in str(getattr(n, "tooltip", "")) for n in walk(tree))
        # 对齐槽占 16px：块级容器存在左侧内缩
        pads = [
            n for n in walk(tree)
            if isinstance(n, ft.Container) and n.padding is not None
        ]
        assert pads, "应存在块级容器（含对齐槽列）"
    finally:
        harness.dispose()


def test_render_line_without_mark_keeps_gutter_width_without_icon():
    doc = parser.parse_markdown("::: center\n第一行\n第二行\n:::")
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                doc.lines[2],  # 块内第二行
                idx,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                theme_mode=ft.ThemeMode.LIGHT,
                align_mark="",
            )
        )
        assert _visible_text(tree) == "第二行"
        assert _align_icon_nodes(tree) == []
        assert not any("点击编辑" in str(getattr(n, "tooltip", "")) for n in walk(tree))
    finally:
        harness.dispose()


def test_gutter_icon_click_activates_open_fence_line():
    doc = parser.parse_markdown("::: center\n居中文字\n:::")
    idx = LineIndex()
    idx.reset(doc.lines)
    taps: list = []
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                doc.lines[1],
                idx,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                theme_mode=ft.ThemeMode.LIGHT,
                align_mark="center",
                on_tap=lambda li, off: taps.append((li, off)),
            )
        )
        clickable = [
            n for n in walk(tree)
            if isinstance(n, ft.GestureDetector)
            and getattr(n, "on_tap", None) is not None
            and getattr(n, "mouse_cursor", None) == ft.MouseCursor.CLICK
        ]
        assert len(clickable) == 1
        clickable[0].on_tap(None)
        assert taps == [(0, 0)]  # 激活紧邻的开头分隔行（当前行号 - 1），光标落行首
    finally:
        harness.dispose()


def test_render_compact_fence_line_returns_zero_height_spacer():
    doc = parser.parse_markdown("::: center\n文字\n:::")
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    try:
        for li in (0, 2):
            tree = harness.render(
                lambda li=li: LineView(
                    doc.lines[li],
                    idx,
                    cursor_off=None,
                    content_width=800.0,
                    is_current_line=False,
                    theme_mode=ft.ThemeMode.LIGHT,
                )
            )
            assert _visible_text(tree) == ""
            containers = [
                n for n in walk(tree)
                if isinstance(n, ft.Container) and getattr(n, "height", None) == 0
            ]
            assert containers, "收起的对齐分隔行应为零高占位（不占行）"
    finally:
        harness.dispose()


def test_render_active_fence_reveals_source_for_editing():
    doc = parser.parse_markdown("::: center\n居中文字\n:::")
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                doc.lines[0],
                idx,
                cursor_off=0,
                content_width=800.0,
                is_current_line=True,
                theme_mode=ft.ThemeMode.LIGHT,
                on_cursor_change=lambda v: None,
            )
        )
        assert "::: center" in _visible_text(tree)
        # 光标透明输入层存在（进入该行即可编辑）
        assert any(isinstance(n, ft.TextField) for n in walk(tree))
    finally:
        harness.dispose()


def test_render_diff_and_search_keep_fence_source_visible():
    doc = parser.parse_markdown("::: center\n文字\n:::")
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    try:
        line = doc.lines[0]
        tree = harness.render(
            lambda: LineView(
                line,
                idx,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                theme_mode=ft.ThemeMode.LIGHT,
                diff_mark="modified",
            )
        )
        assert "::: center" in _visible_text(tree)
        tree2 = harness.render(
            lambda: LineView(
                line,
                idx,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                theme_mode=ft.ThemeMode.LIGHT,
                search_hits=[(0, 3, True)],
            )
        )
        assert "::: center" in _visible_text(tree2)
    finally:
        harness.dispose()


def _editor_tree(harness: RenderHarness, document, nav: types.SimpleNamespace):
    from cs_markdown_editor.views.editor import MarkdownEditor

    return harness.render(
        MarkdownEditor,
        document=document,
        settings={"word_wrap": True},
        nav_ref=nav,
    )


def _subtree_has(node, pred) -> bool:
    return any(pred(n) for n in walk(node))


def test_editor_hides_fence_rows_and_gutter_click_reveals_source_and_leave_recloses():
    """装配层端到端：收起的对齐分隔行不产生行控件（不占行），首内容行左侧显示
    轻量图标；点击图标 → 该分隔行显示 `::: center` 源码；光标离开 → 重新收起。"""
    doc = parser.parse_markdown("前文\n\n::: center\n居中 **粗体** 文字\n:::\n\n后文")
    nav = types.SimpleNamespace(current=None)
    harness = RenderHarness()
    try:
        tree = _editor_tree(harness, doc, nav)
        visible = _visible_text(tree)
        assert "::: center" not in visible
        assert "居中 粗体 文字" in visible
        icons = _align_icon_nodes(tree)
        assert len(icons) == 1
        assert icons[0].icon == ui.Icons.FORMAT_ALIGN_CENTER

        # 点击对齐槽图标（moused CLICK 的 GestureDetector）→ 激活开头分隔行（第 2 行）
        clickable = [
            n for n in walk(tree)
            if isinstance(n, ft.GestureDetector)
            and getattr(n, "on_tap", None) is not None
            and getattr(n, "mouse_cursor", None) == ft.MouseCursor.CLICK
            and _subtree_has(n, lambda x: isinstance(x, ft.Icon) and x in icons)
        ]
        assert len(clickable) == 1
        harness.interact(clickable[0].on_tap, types.SimpleNamespace())
        tree2 = harness.tree
        assert nav.current.cursor_li == 2
        assert "::: center" in _visible_text(tree2)  # 光标进入 → 显示语法行
        assert _align_icon_nodes(tree2) == []  # 语法行已展开，槽内图标收起

        # 光标向下离开分隔行（到内容行）→ 分隔行重新收起
        harness.interact(nav.current.move_down)
        tree3 = harness.tree
        assert nav.current.cursor_li == 3
        assert "::: center" not in _visible_text(tree3)
        assert len(_align_icon_nodes(tree3)) == 1
    finally:
        harness.dispose()


def test_editor_cursor_down_into_close_fence_shows_its_source():
    """方向键从内容行走入闭合分隔行：`:::` 源码行显示，再往下走即重新收起。"""
    doc = parser.parse_markdown("::: center\n居中文字\n:::\n后文")
    nav = types.SimpleNamespace(current=None)
    harness = RenderHarness()
    try:
        tree = _editor_tree(harness, doc, nav)
        assert ":::" not in _visible_text(tree)
        # 先把光标放到内容行（第 1 行）
        harness.interact(nav.current.jump_to_line, 1, 0)
        assert nav.current.cursor_li == 1
        harness.interact(nav.current.move_down)
        tree2 = harness.tree
        assert nav.current.cursor_li == 2  # 闭合分隔行
        assert ":::" in _visible_text(tree2)
        harness.interact(nav.current.move_down)
        tree3 = harness.tree
        assert nav.current.cursor_li == 3
        assert ":::" not in _visible_text(tree3)
    finally:
        harness.dispose()


def _has_span_text(tree, text: str) -> bool:
    for n in walk(tree):
        if isinstance(n, ft.Text):
            spans = [sp.text for sp in (n.spans or []) if getattr(sp, "text", None)]
            if spans == [text] or n.value == text:
                return True
    return False


def test_editor_cursor_on_either_fence_shows_both_fence_lines_complete():
    """光标进入任一分隔行 → 容器语法成对完整显示：`::: center` 与 `:::` 同时可见。"""
    doc = parser.parse_markdown("::: center\n居中文字\n:::\n后文")
    nav = types.SimpleNamespace(current=None)
    harness = RenderHarness()
    try:
        tree = _editor_tree(harness, doc, nav)
        assert ":::" not in _visible_text(tree)
        # 光标进入闭合行 → 开头 ::: center 随配对一起展开
        harness.interact(nav.current.jump_to_line, 2, 0)
        t2 = harness.tree
        assert _has_span_text(t2, "::: center")
        assert _has_span_text(t2, ":::")
        # 非光标那条语法行不点亮、没有光标输入层，只显示源码
        assert all(
            not str(getattr(n, "key", "")).startswith(
                f"cursor-field-line-{doc.lines[0].uid}-"
            )
            for n in walk(t2)
            if isinstance(n, ft.TextField)
        )
        # 两条语法行展开后，对齐槽图标收起
        assert _align_icon_nodes(t2) == []
        # 光标移到容器外 → 两条语法行一起收回，槽内图标回来
        harness.interact(nav.current.jump_to_line, 3, 0)
        t3 = harness.tree
        assert not _has_span_text(t3, "::: center")
        assert not _has_span_text(t3, ":::")
        assert len(_align_icon_nodes(t3)) == 1
    finally:
        harness.dispose()


def test_render_partner_fence_line_shows_source_not_spacer():
    """LineView 防御分支：配对行被激活（本行非光标行）时照样展开显示完整源码。"""
    doc = parser.parse_markdown("::: center\n居中文字\n:::")
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                doc.lines[0],
                idx,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                theme_mode=ft.ThemeMode.LIGHT,
                align_partner_current=True,
            )
        )
        assert "::: center" in _visible_text(tree)
        tree2 = harness.render(
            lambda: LineView(
                doc.lines[0],
                idx,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                theme_mode=ft.ThemeMode.LIGHT,
                align_partner_current=False,
            )
        )
        assert _visible_text(tree2) == ""
    finally:
        harness.dispose()

def _scroll_ctx(document, *, cursor_li=None, **overrides):
    """构造 build_scroll 需要的最小 ctx（MagicMock 兜底未用字段）。"""
    from unittest.mock import MagicMock

    from cs_markdown_editor.views.editor._scroll import build_scroll

    ctx = MagicMock()
    ctx.document = document
    ctx.cursor_li = cursor_li
    ctx.cursor_line = cursor_li if cursor_li is not None else 0
    ctx.cursor_off = 0
    ctx.body_font_size = 16
    ctx.line_height = 1.6
    ctx.content_width = 800.0
    ctx.viewport_h_ref.current = 600.0
    ctx.layout_cache_ref.current = None
    ctx.line_heights_ref.current = {}
    ctx.offset_prefix_ref.current = None
    ctx.diff_marks = None
    ctx.diff_gaps = None
    ctx.diff_side = 0
    ctx.diff_marks = None
    ctx.search_hits = {}
    ctx.secondary_cursors = []
    ctx.hit_test_line_x = None
    for key, value in overrides.items():
        setattr(ctx, key, value)
    for slot, fn in build_scroll(ctx).items():
        setattr(ctx, slot, fn)
    return ctx


def test_estimate_line_height_zero_for_compact_fence_and_normal_when_active():
    """行高估算（滚动 / 命中 / 选区 Y 坐标的尺子）：收起的分隔行 0 高，
    光标进入（展开）时恢复正常行高；收起行不占行 → 相邻内容行顶坐标重合。"""
    doc = parser.parse_markdown("前\n::: center\n内容\n:::\n后")
    ctx = _scroll_ctx(doc)
    est = ctx.estimate_line_height
    assert est(1) == 0.0
    assert est(3) == 0.0
    assert est(2) > 0.0
    assert ctx.estimate_line_offset(2) == pytest.approx(ctx.estimate_line_offset(1))
    assert ctx.estimate_line_offset(4) == pytest.approx(ctx.estimate_line_offset(3))
    assert ctx.estimate_line_offset(3) == pytest.approx(
        ctx.estimate_line_offset(2) + est(2)
    )
    # 光标进入开头分隔行 → 成对展开：开头与闭合两条语法行都恢复为正常行高
    active = _scroll_ctx(doc, cursor_li=1)
    assert active.estimate_line_height(1) > 0.0
    assert active.estimate_line_height(3) > 0.0
    # 光标进入闭合分隔行 → 同样成对展开
    active2 = _scroll_ctx(doc, cursor_li=3)
    assert active2.estimate_line_height(1) > 0.0
    assert active2.estimate_line_height(3) > 0.0
    # 光标在内容行 → 两条都收起
    active3 = _scroll_ctx(doc, cursor_li=2)
    assert active3.estimate_line_height(1) == 0.0
    assert active3.estimate_line_height(3) == 0.0
    # diff 视图全部展开
    diff = _scroll_ctx(doc, diff_marks={0: "modified"})
    assert diff.estimate_line_height(1) > 0.0
    assert diff.estimate_line_height(3) > 0.0


# ---------------------------------------------------------------------------
# 4. 选区工具条 / 格式化动作
# ---------------------------------------------------------------------------

class _FakeCtx:
    def __init__(self, md: str, sel=None, cursor=None):
        self.document = parser.parse_markdown(md)
        self.outward_sel_ref = types.SimpleNamespace(current=sel)
        self.cursor_li = cursor[0] if cursor else None
        self.cursor_line = cursor[0] if cursor else None
        self._off = cursor[1] if cursor else 0
        self.undo_push_pending = types.SimpleNamespace(current=False)
        self.nav_seq = 0
        self.history_pushes = 0
        self.cur = (self.cursor_li, self._off) if cursor else (None, 0)

    def cursor_base(self, raw_len: int = 0) -> int:
        return self._off

    def push_history(self) -> None:
        self.history_pushes += 1

    def mark_dirty(self) -> None:
        pass

    def set_cursor(self, li: int, off: int = 0) -> None:
        self.cursor_li = li
        self.cursor_line = li
        self._off = off
        self.cur = (li, off)

    def set_outward_sel(self, value) -> None:
        self.outward_sel_ref.current = value

    def set_nav_seq(self, seq: int) -> None:
        self.nav_seq = seq


def _raws(ctx) -> list[str]:
    return [line.raw for line in ctx.document.lines]


def _aligns(ctx) -> list[str]:
    return [line_alignment(line) for line in ctx.document.lines]


def _act(ctx, fmt: str):
    cbs = build_inline_format(ctx)
    cbs["apply_outward_wrap"](fmt)


def test_toolbar_contains_four_alignment_items_and_actions():
    items = {item.key: item for item in SELECTION_TOOLBAR_ITEMS}
    for align in ALIGN_ORDER:
        fmt = ALIGN_FORMAT_NAMES[align]
        assert fmt in items
        assert items[fmt].action_id == f"format_{fmt}"
        assert items[fmt].kind == "format"
    registry = {action.id: action for action in ACTION_REGISTRY}
    for align in ALIGN_ORDER:
        action_id = f"format_{ALIGN_FORMAT_NAMES[align]}"
        assert action_id in registry
        assert DEFAULT_SHORTCUTS["edit"][action_id] == registry[action_id].default["edit"]


def test_wrap_selection_top_level_and_toggle_unwrap():
    ctx = _FakeCtx("居中文字", sel=(0, 0, 0, 4))
    _act(ctx, "align_center")
    assert _raws(ctx) == ["::: center", "居中文字", ":::"]
    assert _aligns(ctx) == ["", "center", ""]
    assert ctx.outward_sel_ref.current == (1, 0, 1, 4)
    assert ctx.history_pushes == 1
    # 再次点击同一对齐 → 取消整块
    _act(ctx, "align_center")
    assert _raws(ctx) == ["居中文字"]
    assert ctx.outward_sel_ref.current == (0, 0, 0, 4)


def test_wrap_multiline_selection_and_preserve_prefix_lines():
    ctx = _FakeCtx("aaa\nbbb", sel=(0, 0, 1, 3))
    _act(ctx, "align_right")
    assert _raws(ctx) == ["::: right", "aaa", "bbb", ":::"]
    assert _aligns(ctx) == ["", "right", "right", ""]
    assert ctx.outward_sel_ref.current == (1, 0, 2, 3)


def test_replace_alignment_type_on_existing_container():
    ctx = _FakeCtx("::: center\na\n:::", cursor=(1, 0))
    _act(ctx, "align_right")
    assert _raws(ctx) == ["::: right", "a", ":::"]
    assert _aligns(ctx) == ["", "right", ""]
    # 之后再次点击居中对齐 → 改回 center（不嵌套）
    _act(ctx, "align_center")
    assert _raws(ctx) == ["::: center", "a", ":::"]


def test_cursor_mode_wraps_current_line_and_keeps_cursor_shifted():
    ctx = _FakeCtx("hello", cursor=(0, 2))
    _act(ctx, "align_justify")
    assert _raws(ctx) == ["::: justify", "hello", ":::"]
    assert ctx.cur == (1, 2)
    assert _aligns(ctx) == ["", "justify", ""]


def test_selection_crossing_container_boundary_is_noop():
    md = "::: center\na\n:::\nb\n"
    ctx = _FakeCtx(md, sel=(0, 0, 3, 1))
    _act(ctx, "align_right")
    assert _raws(ctx) == md.split("\n")
    assert ctx.history_pushes == 0


def test_active_formats_lights_alignment_button():
    doc = parser.parse_markdown("::: center\n居中\n:::\n")
    line = doc.lines[1]
    assert active_formats([line], (0, 0, 0, 2)) == ("align_center",)
    plain = parser.parse_markdown("普通").lines[0]
    assert active_formats([plain], (0, 0, 0, 2)) == ()


# ---------------------------------------------------------------------------
# 5. HTML 导出
# ---------------------------------------------------------------------------

def test_html_export_wraps_divs_with_alignment_style():
    md = (
        "::: center\n"
        "这段文字居中对齐\n"
        "支持 **Markdown** 内联格式\n"
        ":::\n"
    )
    html = parser.to_html(md)
    assert html == (
        '<div style="text-align:center">\n'
        "<p>这段文字居中对齐\n支持 <strong>Markdown</strong> 内联格式</p>\n"
        "</div>\n"
    )


def test_html_export_nested_divs():
    md = ":::: right\n外\n::: center\n内\n:::\n外二\n::::\n"
    html = parser.to_html(md)
    assert html == (
        '<div style="text-align:right">\n'
        "<p>外</p>\n"
        '<div style="text-align:center">\n'
        "<p>内</p>\n"
        "</div>\n"
        "<p>外二</p>\n"
        "</div>\n"
    )


def test_html_export_escaped_and_disabled_are_literal():
    md = "\\::: center\n文字\n\\:::\n"
    html = parser.to_html(md)
    assert "<div" not in html
    assert "::: center" in html
    disabled = MarkdownExtensions(text_align=False)
    assert "<div" not in parser.to_html("::: center\n文字\n:::\n", extensions=disabled)


def test_html_export_heading_list_blockquote_inside_container():
    md = "::: center\n# 标题\n- 项目一\n- 项目二\n> 引用\n:::"
    html = parser.to_html(md)
    assert html.startswith('<div style="text-align:center">\n')
    assert html.endswith("</div>\n")
    assert "<h1>标题</h1>" in html
    assert "<li>项目一</li>" in html
    assert "<blockquote>\n<p>引用</p>\n</blockquote>" in html
    assert "\n:::\n" not in html


def test_html_export_code_fence_not_parsed_as_container():
    md = "```\n::: center\nx\n:::\n```\n"
    html = parser.to_html(md)
    assert "<div" not in html
    assert "<pre><code>::: center\nx\n:::\n</code></pre>" in html


# ---------------------------------------------------------------------------
# 6. pandoc 导出预处理
# ---------------------------------------------------------------------------

def test_pandoc_preprocess_rewrites_open_fence_to_style_div():
    md = "::: center\n居中\n:::\n"
    out = _pandoc_aligned_markdown(md)
    assert out == '::: {style="text-align:center"}\n居中\n:::\n'
    # 嵌套层级保留冒号数量
    out2 = _pandoc_aligned_markdown(":::: center\n::: right\nx\n:::\n::::\n")
    assert ':::: {style="text-align:center"}' in out2
    assert '::: {style="text-align:right"}' in out2


def test_pandoc_preprocess_leaves_escaped_unpaired_and_code_untouched():
    md = "\\::: center\n:::\n"
    assert _pandoc_aligned_markdown(md) == md
    md2 = "```\n::: center\n:::\n```\n"
    assert _pandoc_aligned_markdown(md2) == md2
    # 关闭开关 → 原样返回，且在 pandoc 参数中关闭 fenced_divs
    disabled = MarkdownExtensions(text_align=False)
    assert _pandoc_aligned_markdown("::: center\nx\n:::\n", disabled) == (
        "::: center\nx\n:::\n"
    )
    args = _pandoc_extension_args(disabled)
    assert args == ["-f", "markdown-fenced_divs"]