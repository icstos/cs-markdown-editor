"""块级自定义文本对齐（HTML ``<div align="…">``）测试。

覆盖：
1. HTML 标签解析：center / left / right / justify 四种对齐、大小写不敏感、属性引号变体、
   嵌套 / 未配对 / 代码块与公式 / 元数据保护。
2. 行级上下文：标签行 ``BlockType.ALIGN_DIV``、内容行生效对齐、
   序列化 / strip_markdown、开关关闭与整篇重解析、标签编辑后的上下文刷新。
3. 渲染布局：居中 / 右对齐视觉行偏移、两端对齐字距、收起标签行、对齐槽图标与点击激活、
   LineView 渲染与零高占位、真实 MarkdownEditor 端到端。
4. 选区工具条 / 快捷键：四个对齐按钮与动作、包裹 / 换对齐 / 取消、
   跨容器边界安全跳过、光标模式包裹。
5. HTML 导出：标准 ``<div align="…">`` 包裹块、嵌套 / 关闭开关字面输出 / 代码块保护。
6. pandoc 导出预处理：HTML 标签改写为配合 pandoc 的围栏 div。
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
from cs_markdown_editor.styles import block_text_size
from cs_markdown_editor.text_align import (
    ALIGN_BY_FORMAT,
    ALIGN_CENTER,
    ALIGN_CLOSE_TAG,
    ALIGN_FORMAT_NAMES,
    ALIGN_JUSTIFY,
    ALIGN_LEFT,
    ALIGN_ORDER,
    ALIGN_RIGHT,
    format_align_open_tag,
    parse_align_close_tag,
    parse_align_open_tag,
    resolve_align_states,
)
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.utils.segment_helpers import align_gutter, line_alignment
from cs_markdown_editor.views._align_div import (
    compact_div_indices,
    gutter_mark_icon,
    gutter_mark_kind,
    gutter_tooltip,
    is_compact_div,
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
from tests.harness import RenderHarness, walk


def _wrap(align: str, body: str) -> str:
    return f'<div align="{align}">\n{body}\n</div>'


# ---------------------------------------------------------------------------
# 1. 标签语法解析
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("align", ["left", "center", "right", "justify"])
def test_four_alignment_types_open_close(align):
    md = _wrap(align, "内容一") + "\n"
    states = resolve_align_states(md.split("\n"))
    assert states[0].role == "open"
    assert states[0].align == align
    assert states[1].role == ""
    assert states[1].align == align
    assert states[2].role == "close"
    assert states[2].align == align


def test_open_tag_parsing_variants_and_case_insensitive():
    assert parse_align_open_tag('<div align="center">') == "center"
    assert parse_align_open_tag('  <div align="right">  ') == "right"
    assert parse_align_open_tag("<DIV ALIGN=\"CENTER\">") == "center"
    assert parse_align_open_tag("<div align='Left'>") == "left"
    assert parse_align_open_tag("<div align=right>") == "right"
    assert parse_align_open_tag('<div class="x" align = "center">') == "center"
    # 支持 center / left / right / justify
    assert parse_align_open_tag('<div align="justify">') == "justify"
    assert parse_align_open_tag('<DIV ALIGN="JUSTIFY">') == "justify"
    assert parse_align_open_tag('<div align="middle">') is None
    assert parse_align_open_tag("<div>") is None
    assert parse_align_open_tag('<div align="center"') is None
    assert parse_align_open_tag('<div align="center"/>') is None
    assert parse_align_open_tag('<div align="center">text</div>') is None


def test_close_tag_parsing_case_insensitive():
    assert parse_align_close_tag("</div>") is True
    assert parse_align_close_tag("  </DIV>  ") is True
    assert parse_align_close_tag("</div >") is True
    assert parse_align_close_tag("</div x>") is False
    assert parse_align_close_tag("</p>") is False


def test_format_open_tag_is_canonical():
    assert format_align_open_tag("center") == '<div align="center">'
    assert format_align_open_tag(" RIGHT ") == '<div align="right">'
    assert format_align_open_tag("justify") == '<div align="justify">'
    assert ALIGN_CLOSE_TAG == "</div>"
    with pytest.raises(ValueError):
        format_align_open_tag("middle")


def test_nesting_uses_html_stack():
    md = (
        '<div align="center">\n'
        "外层\n"
        '<div align="right">\n'
        "内层\n"
        "</div>\n"
        "回到外层\n"
        "</div>\n"
    )
    states = resolve_align_states(md.split("\n"))
    assert states[0].role == "open" and states[0].align == "center"
    assert states[1].align == "center" and states[1].depth == 1
    assert states[2].role == "open" and states[2].align == "right"
    assert states[2].depth == 2
    assert states[3].align == "right" and states[3].depth == 2
    assert states[4].role == "close" and states[4].align == "right"
    assert states[5].align == "center" and states[5].depth == 1
    assert states[6].role == "close" and states[6].align == "center"


def test_unmatched_tags_are_literal_and_inner_valid_container_still_works():
    md = (
        '<div align="center">\n'
        "未闭合的外层\n"
        '<div align="right">\n'
        "内层\n"
        "</div>\n"
    )
    states = resolve_align_states(md.split("\n"))
    assert states[0].role == "" and states[0].align == ""
    assert states[1].align == ""
    assert states[2].role == "open" and states[2].align == "right"
    assert states[3].align == "right"
    assert states[4].role == "close"

    # 多余的闭合标签按普通文本保留
    states2 = resolve_align_states(["x", "</div>", "y"])
    assert all(st.role == "" for st in states2)


def test_empty_container_detected_when_tags_adjacent():
    md = '前\n<div align="center">\n</div>\n后'
    doc = parser.parse_markdown(md)
    lines = doc.lines
    assert lines[1].block_type == BlockType.ALIGN_DIV
    assert lines[1].align_empty is True
    assert lines[2].align_empty is True
    assert lines[1].align_partner == 2
    assert lines[2].align_partner == 1


def test_code_math_frontmatter_contents_are_protected():
    md = (
        "```md\n"
        '<div align="center">\n'
        "代码里的\n"
        "</div>\n"
        "```\n"
        "\n"
        "$$\n"
        '<div align="center">\n'
        "$$\n"
    )
    doc = parser.parse_markdown(md)
    assert all(ln.block_type != BlockType.ALIGN_DIV for ln in doc.lines)
    assert all(line_alignment(ln) == "" for ln in doc.lines)

    md2 = '---\ntitle: x\n<div align="center">\n---\n正文\n'
    doc2 = parser.parse_markdown(md2)
    assert all(ln.block_type != BlockType.ALIGN_DIV for ln in doc2.lines)


def test_inline_markdown_inside_container_parses_into_segments():
    md = '<div align="center">\n支持 **粗体** 与 *斜体* 和 `code`\n</div>\n'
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

def test_parse_markdown_sets_tag_and_content_context():
    md = '<div align="center">\n居中\n</div>\n普通'
    doc = parser.parse_markdown(md)
    tag_open, content, tag_close, plain = doc.lines
    assert tag_open.block_type == BlockType.ALIGN_DIV
    assert tag_open.align_role == "open"
    assert tag_open.align_kind == "center"
    assert tag_open.segments[0].seg_type == SegType.ALIGN_DIV
    assert tag_open.text_align == ""
    assert content.text_align == "center"
    assert line_alignment(content) == "center"
    assert tag_close.block_type == BlockType.ALIGN_DIV
    assert tag_close.align_role == "close"
    assert plain.text_align == ""


def test_serialize_roundtrip_and_strip_markdown():
    md = '<div align="center">\n居中 **粗体**\n</div>'
    doc = parser.parse_markdown(md)
    assert parser.serialize(doc) == md
    strip = parser.strip_markdown(md)
    assert "div align" not in strip
    assert "居中 粗体" in strip


def test_text_align_switch_disabled_restores_literal_text():
    md = '<div align="center">\n居中\n</div>\n'
    disabled = MarkdownExtensions(text_align=False)
    doc = parser.parse_markdown(md, extensions=disabled)
    assert all(ln.block_type == BlockType.PARAGRAPH for ln in doc.lines[:3])
    assert all(line_alignment(ln) == "" for ln in doc.lines)
    html = parser.to_html(md, extensions=disabled)
    assert "<div" not in html
    assert "&lt;div align=&quot;center&quot;&gt;" in html
    assert parser.DEFAULT_EXTENSIONS.text_align is True
    assert parser.EXTENSION_SETTING_KEYS["text_align"] == "markdown_text_align"
    assert DEFAULT_SETTINGS["markdown_text_align"] is True


def test_reparse_document_refreshes_context_on_switch():
    md = '<div align="center">\n居中\n</div>\n'
    doc = parser.parse_markdown(md)
    assert doc.lines[1].text_align == "center"
    disabled = MarkdownExtensions(text_align=False)
    parser.reparse_document(doc, extensions=disabled)
    assert doc.lines[0].block_type == BlockType.PARAGRAPH
    assert doc.lines[1].text_align == ""
    assert all(ln.raw == raw for ln, raw in zip(doc.lines, md.split("\n")))
    parser.reparse_document(doc, extensions=MarkdownExtensions(text_align=True))
    assert doc.lines[0].block_type == BlockType.ALIGN_DIV
    assert doc.lines[1].text_align == "center"


def test_context_refreshes_when_tag_line_is_edited():
    from cs_markdown_editor.parser.block import apply_text_align_context

    md = '<div align="center">\n居中\n</div>\n'
    doc = parser.parse_markdown(md)
    doc.lines[2].raw = "<!-- broken -->"
    apply_text_align_context(doc.lines)
    assert doc.lines[0].block_type == BlockType.PARAGRAPH
    assert doc.lines[1].text_align == ""
    doc.lines[2].raw = "</div>"
    apply_text_align_context(doc.lines)
    assert doc.lines[0].block_type == BlockType.ALIGN_DIV
    assert doc.lines[1].text_align == "center"


# ---------------------------------------------------------------------------
# 3. 渲染布局
# ---------------------------------------------------------------------------

def test_center_and_right_offsets_and_tag_line_not_aligned():
    doc = parser.parse_markdown(_wrap("center", "居中文字"))
    content = doc.lines[1]
    tag = doc.lines[0]
    base = block_text_size(content.block_type, content.level, 16)
    ww = _compute_wrap_width(800.0, 0.0)
    cv = _line_visual_layout(content, base, ww, line_height=1.6)
    assert cv[0].offset_x == pytest.approx((800.0 - cv[0].width) / 2.0)
    tv = _line_visual_layout(tag, base, ww, line_height=1.6)
    assert tv[0].offset_x == 0.0

    doc = parser.parse_markdown(_wrap("right", "右对齐文字"))
    content = doc.lines[1]
    rv = _line_visual_layout(content, base, ww, line_height=1.6)
    assert rv[0].offset_x == pytest.approx(800.0 - rv[0].width)


def test_justify_distributes_non_last_lines_and_keeps_last_left():
    doc = parser.parse_markdown(_wrap("justify", "hello world " * 40))
    line = doc.lines[1]
    base = block_text_size(line.block_type, line.level, 16)
    ww = _compute_wrap_width(320.0, 0.0)
    vlines = _line_visual_layout(line, base, ww, line_height=1.6)
    assert len(vlines) >= 2
    justified = [v for v in vlines[:-1] if v.letter_spacing_extra > 0]
    assert len(justified) >= 10
    for vline in justified:
        assert vline.width == pytest.approx(320.0, abs=0.5)
        assert vline.offset_x == 0.0
    assert vlines[-1].letter_spacing_extra == 0.0
    assert vlines[-1].offset_x == 0.0


def test_compact_predicates_and_indices():
    doc = parser.parse_markdown("前\n" + _wrap("center", "内容") + "\n后")
    lines = doc.lines
    open_line, content, close_line = lines[1], lines[2], lines[3]
    assert is_compact_div(open_line, is_active=False) is True
    assert is_compact_div(close_line, is_active=False) is True
    assert is_compact_div(open_line, is_active=True) is False
    assert is_compact_div(open_line, is_active=False, diff_mark="modified") is False
    assert is_compact_div(open_line, is_active=False, search_hits=[(0, 3, True)]) is False
    assert is_compact_div(open_line, is_active=False, has_secondary_cursor=True) is False
    assert is_compact_div(open_line, is_active=False, in_diff_view=True) is False
    # 配对的另一条标签行被激活 → 本行也展开（容器语法成对完整显示）
    assert is_compact_div(open_line, is_active=False, partner_active=True) is False
    assert is_compact_div(content, is_active=False) is False
    assert open_line.align_partner == 3
    assert close_line.align_partner == 1
    assert content.align_partner == -1
    assert compact_div_indices(lines) == (1, 3)
    assert compact_div_indices(lines, cursor_li=2) == (1, 3)
    assert compact_div_indices(lines, cursor_li=1) == ()
    assert compact_div_indices(lines, cursor_li=3) == ()
    assert compact_div_indices(lines, search_hits={1: [(0, 3, True)]}) == (3,)
    assert compact_div_indices(lines, in_diff_view=True) == ()
    assert compact_div_indices(lines, secondary_cursor_lines=[3]) == (1,)


def test_empty_container_tags_not_compacted():
    doc = parser.parse_markdown('前\n<div align="center">\n</div>\n后')
    lines = doc.lines
    assert lines[1].block_type == BlockType.ALIGN_DIV
    assert lines[1].align_empty is True
    assert compact_div_indices(lines) == ()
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
        assert '<div align="center">' in _visible_text(tree)
    finally:
        harness.dispose()
    blank_doc = parser.parse_markdown('<div align="center">\n\n</div>\n')
    blines = blank_doc.lines
    assert compact_div_indices(blines) == (0, 2)
    assert gutter_mark_kind(blines, 1) == "center"


def test_gutter_mark_kind_only_on_first_content_line():
    doc = parser.parse_markdown("前\n" + _wrap("center", "内容一\n内容二") + "\n后")
    lines = doc.lines
    assert gutter_mark_kind(lines, 2) == "center"
    assert gutter_mark_kind(lines, 3) == ""
    assert gutter_mark_kind(lines, 0) == ""
    assert gutter_mark_kind(lines, 1) == ""
    assert gutter_mark_kind(lines, 5) == ""
    assert gutter_mark_kind(lines, 2, cursor_li=1) == ""
    assert gutter_mark_kind(lines, 2, search_hits={1: [(0, 3, True)]}) == ""
    assert gutter_mark_kind(lines, 2, in_diff_view=True) == ""
    assert gutter_mark_kind(lines, 2, cursor_li=4) == ""


def test_nested_container_gutter_mark_is_innermost():
    md = (
        '<div align="center">\n'
        "外层\n"
        '<div align="right">\n'
        "内层\n"
        "</div>\n"
        "</div>\n"
    )
    lines = parser.parse_markdown(md).lines
    assert gutter_mark_kind(lines, 1) == "center"
    assert gutter_mark_kind(lines, 3) == "right"
    assert gutter_mark_kind(lines, 2) == ""


@pytest.mark.parametrize(
    ("align", "icon", "tooltip"),
    [
        ("left", ui.Icons.FORMAT_ALIGN_LEFT, "左对齐 · 点击编辑"),
        ("center", ui.Icons.FORMAT_ALIGN_CENTER, "居中对齐 · 点击编辑"),
        ("right", ui.Icons.FORMAT_ALIGN_RIGHT, "右对齐 · 点击编辑"),
    ],
)
def test_gutter_mark_icon_and_tooltip(align, icon, tooltip):
    assert gutter_mark_icon(align) == icon
    assert gutter_tooltip(align) == tooltip
    assert gutter_mark_icon("unknown") == ""


def test_align_gutter_width_and_block_padding():
    doc = parser.parse_markdown("前\n" + _wrap("center", "内容"))
    lines = doc.lines
    assert align_gutter(lines[2]) == pytest.approx(16.0)
    assert align_gutter(lines[0]) == 0.0
    assert align_gutter(lines[1]) == 0.0
    assert _block_padding(lines[0])[2] == 0.0
    assert _block_padding(lines[2])[2] == pytest.approx(16.0)
    doc2 = parser.parse_markdown('<div align="center">\n- 列表项\n</div>')
    assert _block_padding(doc2.lines[1])[2] == pytest.approx(16.0)


def test_layout_cache_zero_height_for_compact_div():
    doc = parser.parse_markdown("前\n" + _wrap("center", "内容") + "\n后")
    lines = doc.lines
    compact = set(compact_div_indices(lines))
    cache = LineLayoutCache(
        lines, 800.0, line_height=1.6, body_font_size=16,
        zero_height=lambda li: li in compact,
    )
    assert cache.get(1).height == 0.0
    content_layout = cache.get(2)
    assert content_layout.top == pytest.approx(cache.get(1).top)
    assert content_layout.height > 0
    assert cache.get(3).height == 0.0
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
        )
        and getattr(n, "size", 99) != 15
    ]


def test_render_content_line_shows_light_gutter_icon_only():
    doc = parser.parse_markdown('<div align="center">\n居中 **粗体** 文字\n</div>')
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
        assert ":::" not in visible
        assert 'align="center"' not in visible
        assert visible == "居中 粗体 文字"
        icons = _align_icon_nodes(tree)
        assert len(icons) == 1
        assert icons[0].icon == ui.Icons.FORMAT_ALIGN_CENTER
        assert icons[0].size <= 13
        assert any("居中对齐" in str(getattr(n, "tooltip", "")) for n in walk(tree))
        pads = [
            n for n in walk(tree)
            if isinstance(n, ft.Container) and n.padding is not None
        ]
        assert pads
    finally:
        harness.dispose()


def test_render_line_without_mark_keeps_gutter_width_without_icon():
    doc = parser.parse_markdown('<div align="center">\n第一行\n第二行\n</div>')
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                doc.lines[2],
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


def test_gutter_icon_click_activates_open_tag_line():
    doc = parser.parse_markdown('<div align="center">\n居中文字\n</div>')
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
        assert taps == [(0, 0)]
    finally:
        harness.dispose()


def test_render_compact_tag_line_returns_zero_height_spacer():
    doc = parser.parse_markdown('<div align="center">\n文字\n</div>')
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
            assert containers
    finally:
        harness.dispose()


def test_render_active_tag_reveals_source_for_editing():
    doc = parser.parse_markdown('<div align="center">\n居中文字\n</div>')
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
        assert '<div align="center">' in _visible_text(tree)
        assert any(isinstance(n, ft.TextField) for n in walk(tree))
    finally:
        harness.dispose()


def test_render_diff_and_search_keep_tag_source_visible():
    doc = parser.parse_markdown('<div align="center">\n文字\n</div>')
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    try:
        line = doc.lines[0]
        tree = harness.render(
            lambda: LineView(
                line, idx, cursor_off=None, content_width=800.0,
                is_current_line=False, theme_mode=ft.ThemeMode.LIGHT,
                diff_mark="modified",
            )
        )
        assert '<div align="center">' in _visible_text(tree)
        tree2 = harness.render(
            lambda: LineView(
                line, idx, cursor_off=None, content_width=800.0,
                is_current_line=False, theme_mode=ft.ThemeMode.LIGHT,
                search_hits=[(0, 3, True)],
            )
        )
        assert '<div align="center">' in _visible_text(tree2)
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


def test_editor_hides_tag_rows_and_gutter_click_reveals_source_and_leave_recloses():
    doc = parser.parse_markdown(
        '前文\n\n<div align="center">\n居中 **粗体** 文字\n</div>\n\n后文'
    )
    nav = types.SimpleNamespace(current=None)
    harness = RenderHarness()
    try:
        tree = _editor_tree(harness, doc, nav)
        visible = _visible_text(tree)
        assert '<div align="center">' not in visible
        assert "居中 粗体 文字" in visible
        icons = _align_icon_nodes(tree)
        assert len(icons) == 1
        assert icons[0].icon == ui.Icons.FORMAT_ALIGN_CENTER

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
        assert '<div align="center">' in _visible_text(tree2)
        assert _align_icon_nodes(tree2) == []

        harness.interact(nav.current.move_down)
        tree3 = harness.tree
        assert nav.current.cursor_li == 3
        assert '<div align="center">' not in _visible_text(tree3)
        assert len(_align_icon_nodes(tree3)) == 1
    finally:
        harness.dispose()


def test_editor_cursor_down_into_close_tag_shows_its_source():
    doc = parser.parse_markdown('<div align="center">\n居中文字\n</div>\n后文')
    nav = types.SimpleNamespace(current=None)
    harness = RenderHarness()
    try:
        _editor_tree(harness, doc, nav)
        harness.interact(nav.current.jump_to_line, 1, 0)
        assert nav.current.cursor_li == 1
        harness.interact(nav.current.move_down)
        tree2 = harness.tree
        assert nav.current.cursor_li == 2
        assert "</div>" in _visible_text(tree2)
        harness.interact(nav.current.move_down)
        tree3 = harness.tree
        assert nav.current.cursor_li == 3
        assert "</div>" not in _visible_text(tree3)
    finally:
        harness.dispose()


def _has_span_text(tree, text: str) -> bool:
    for n in walk(tree):
        if isinstance(n, ft.Text):
            spans = [sp.text for sp in (n.spans or []) if getattr(sp, "text", None)]
            if spans == [text] or n.value == text:
                return True
    return False


def test_editor_cursor_on_either_tag_shows_both_tags_complete():
    doc = parser.parse_markdown('<div align="center">\n居中文字\n</div>\n后文')
    nav = types.SimpleNamespace(current=None)
    harness = RenderHarness()
    try:
        _editor_tree(harness, doc, nav)
        harness.interact(nav.current.jump_to_line, 2, 0)
        t2 = harness.tree
        assert _has_span_text(t2, '<div align="center">')
        assert _has_span_text(t2, "</div>")
        assert all(
            not str(getattr(n, "key", "")).startswith(
                f"cursor-field-line-{doc.lines[0].uid}-"
            )
            for n in walk(t2)
            if isinstance(n, ft.TextField)
        )
        assert _align_icon_nodes(t2) == []
        harness.interact(nav.current.jump_to_line, 3, 0)
        t3 = harness.tree
        assert not _has_span_text(t3, '<div align="center">')
        assert not _has_span_text(t3, "</div>")
        assert len(_align_icon_nodes(t3)) == 1
    finally:
        harness.dispose()


def test_render_partner_tag_line_shows_source_not_spacer():
    doc = parser.parse_markdown('<div align="center">\n居中文字\n</div>')
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                doc.lines[0], idx, cursor_off=None, content_width=800.0,
                is_current_line=False, theme_mode=ft.ThemeMode.LIGHT,
                align_partner_current=True,
            )
        )
        assert '<div align="center">' in _visible_text(tree)
        tree2 = harness.render(
            lambda: LineView(
                doc.lines[0], idx, cursor_off=None, content_width=800.0,
                is_current_line=False, theme_mode=ft.ThemeMode.LIGHT,
                align_partner_current=False,
            )
        )
        assert _visible_text(tree2) == ""
    finally:
        harness.dispose()


def _scroll_ctx(document, *, cursor_li=None, **overrides):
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
    ctx.search_hits = {}
    ctx.secondary_cursors = []
    ctx.hit_test_line_x = None
    for key, value in overrides.items():
        setattr(ctx, key, value)
    for slot, fn in build_scroll(ctx).items():
        setattr(ctx, slot, fn)
    return ctx


def test_estimate_line_height_zero_for_compact_tag_and_normal_when_active():
    doc = parser.parse_markdown("前\n" + _wrap("center", "内容") + "\n后")
    ctx = _scroll_ctx(doc)
    est = ctx.estimate_line_height
    assert est(1) == 0.0
    assert est(3) == 0.0
    assert est(2) > 0.0
    assert ctx.estimate_line_offset(2) == pytest.approx(ctx.estimate_line_offset(1))
    assert ctx.estimate_line_offset(4) == pytest.approx(ctx.estimate_line_offset(3))
    active = _scroll_ctx(doc, cursor_li=1)
    assert active.estimate_line_height(1) > 0.0
    assert active.estimate_line_height(3) > 0.0
    active2 = _scroll_ctx(doc, cursor_li=3)
    assert active2.estimate_line_height(1) > 0.0
    assert active2.estimate_line_height(3) > 0.0
    active3 = _scroll_ctx(doc, cursor_li=2)
    assert active3.estimate_line_height(1) == 0.0
    assert active3.estimate_line_height(3) == 0.0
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
    assert set(ALIGN_ORDER) == {ALIGN_LEFT, ALIGN_CENTER, ALIGN_RIGHT, ALIGN_JUSTIFY}
    for align in ALIGN_ORDER:
        fmt = ALIGN_FORMAT_NAMES[align]
        assert fmt in items
        assert items[fmt].action_id == f"format_{fmt}"
        assert items[fmt].kind == "format"
    registry = {action.id: action for action in ACTION_REGISTRY}
    assert "format_align_justify" in registry
    for align in ALIGN_ORDER:
        action_id = f"format_{ALIGN_FORMAT_NAMES[align]}"
        assert action_id in registry
        assert DEFAULT_SHORTCUTS["edit"][action_id] == registry[action_id].default["edit"]


def test_wrap_selection_top_level_and_toggle_unwrap():
    ctx = _FakeCtx("居中文字", sel=(0, 0, 0, 4))
    _act(ctx, "align_center")
    assert _raws(ctx) == ['<div align="center">', "居中文字", "</div>"]
    assert _aligns(ctx) == ["", "center", ""]
    assert ctx.outward_sel_ref.current == (1, 0, 1, 4)
    assert ctx.history_pushes == 1
    _act(ctx, "align_center")
    assert _raws(ctx) == ["居中文字"]
    assert ctx.outward_sel_ref.current == (0, 0, 0, 4)


def test_wrap_justify_alignment_and_toggle_unwrap():
    ctx = _FakeCtx("两端对齐文字", sel=(0, 0, 0, 4))
    _act(ctx, "align_justify")
    assert _raws(ctx) == ['<div align="justify">', "两端对齐文字", "</div>"]
    assert _aligns(ctx) == ["", "justify", ""]
    _act(ctx, "align_justify")
    assert _raws(ctx) == ["两端对齐文字"]


def test_wrap_multiline_selection_and_preserve_prefix_lines():
    ctx = _FakeCtx("aaa\nbbb", sel=(0, 0, 1, 3))
    _act(ctx, "align_right")
    assert _raws(ctx) == ['<div align="right">', "aaa", "bbb", "</div>"]
    assert _aligns(ctx) == ["", "right", "right", ""]
    assert ctx.outward_sel_ref.current == (1, 0, 2, 3)


def test_replace_alignment_type_on_existing_container():
    ctx = _FakeCtx('<div align="center">\na\n</div>', cursor=(1, 0))
    _act(ctx, "align_right")
    assert _raws(ctx) == ['<div align="right">', "a", "</div>"]
    assert _aligns(ctx) == ["", "right", ""]
    _act(ctx, "align_center")
    assert _raws(ctx) == ['<div align="center">', "a", "</div>"]


def test_replace_alignment_type_from_case_insensitive_source():
    ctx = _FakeCtx('<DIV ALIGN="LEFT">\na\n</DIV>', cursor=(1, 0))
    _act(ctx, "align_center")
    assert _raws(ctx) == ['<div align="center">', "a", "</div>"]


def test_cursor_mode_wraps_current_line_and_keeps_cursor_shifted():
    ctx = _FakeCtx("hello", cursor=(0, 2))
    _act(ctx, "align_left")
    assert _raws(ctx) == ['<div align="left">', "hello", "</div>"]
    assert ctx.cur == (1, 2)
    assert _aligns(ctx) == ["", "left", ""]


def test_selection_crossing_container_boundary_is_noop():
    md = '<div align="center">\na\n</div>\nb\n'
    ctx = _FakeCtx(md, sel=(0, 0, 3, 1))
    _act(ctx, "align_right")
    assert _raws(ctx) == md.split("\n")
    assert ctx.history_pushes == 0


def test_active_formats_lights_alignment_button():
    doc = parser.parse_markdown('<div align="center">\n居中\n</div>\n')
    line = doc.lines[1]
    assert active_formats([line], (0, 0, 0, 2)) == ("align_center",)
    plain = parser.parse_markdown("普通").lines[0]
    assert active_formats([plain], (0, 0, 0, 2)) == ()


# ---------------------------------------------------------------------------
# 5. HTML 导出
# ---------------------------------------------------------------------------

def test_html_export_wraps_div_with_align_attr():
    md = (
        '<div align="center">\n'
        "这段文字居中对齐\n"
        "支持 **Markdown** 内联格式\n"
        "</div>\n"
    )
    html = parser.to_html(md)
    assert html == (
        '<div align="center">\n'
        "<p>这段文字居中对齐\n支持 <strong>Markdown</strong> 内联格式</p>\n"
        "</div>\n"
    )


def test_html_export_nested_divs():
    md = (
        '<div align="right">\n'
        "外\n"
        '<div align="center">\n'
        "内\n"
        "</div>\n"
        "外二\n"
        "</div>\n"
    )
    html = parser.to_html(md)
    assert html == (
        '<div align="right">\n'
        "<p>外</p>\n"
        '<div align="center">\n'
        "<p>内</p>\n"
        "</div>\n"
        "<p>外二</p>\n"
        "</div>\n"
    )


def test_html_export_disabled_is_literal():
    md = '<div align="center">\n文字\n</div>\n'
    disabled = MarkdownExtensions(text_align=False)
    html = parser.to_html(md, extensions=disabled)
    assert "<div" not in html
    assert "&lt;div align=&quot;center&quot;&gt;" in html
    assert "&lt;/div&gt;" in html


def test_html_export_heading_list_blockquote_inside_container():
    md = (
        '<div align="center">\n'
        "# 标题\n"
        "- 项目一\n"
        "- 项目二\n"
        "> 引用\n"
        "</div>"
    )
    html = parser.to_html(md)
    assert html.startswith('<div align="center">\n')
    assert html.endswith("</div>\n")
    assert "<h1>标题</h1>" in html
    assert "<li>项目一</li>" in html
    assert "<blockquote>\n<p>引用</p>\n</blockquote>" in html


def test_html_export_code_fence_not_parsed_as_container():
    md = '```\n<div align="center">\nx\n</div>\n```\n'
    html = parser.to_html(md)
    assert "<div" not in html
    assert '<pre><code>&lt;div align=&quot;center&quot;&gt;\nx\n&lt;/div&gt;\n</code></pre>' in html


def test_html_export_tag_is_not_swallowed_by_blockquote_or_list():
    md = '<div align="center">\n> 引用\n</div>\n'
    html = parser.to_html(md)
    assert html == '<div align="center">\n<blockquote>\n<p>引用</p>\n</blockquote>\n</div>\n'


# ---------------------------------------------------------------------------
# 6. pandoc 导出预处理
# ---------------------------------------------------------------------------

def test_pandoc_preprocess_rewrites_html_tags_to_fenced_div():
    md = '<div align="center">\n居中\n</div>\n'
    out = _pandoc_aligned_markdown(md)
    assert out == '::: {style="text-align:center"}\n居中\n:::\n'
    out2 = _pandoc_aligned_markdown(
        '<div align="center">\n<div align="right">\nx\n</div>\n</div>\n'
    )
    assert '::: {style="text-align:center"}' in out2
    assert '::: {style="text-align:right"}' in out2
    assert out2.count(":::") == 4


def test_pandoc_preprocess_leaves_unpaired_and_code_untouched():
    md = '<div align="center">\n文字\n'
    assert _pandoc_aligned_markdown(md) == md
    md2 = '```\n<div align="center">\n</div>\n```\n'
    assert _pandoc_aligned_markdown(md2) == md2
    disabled = MarkdownExtensions(text_align=False)
    original = '<div align="center">\nx\n</div>\n'
    assert _pandoc_aligned_markdown(original, disabled) == original
    assert _pandoc_extension_args(disabled) == []