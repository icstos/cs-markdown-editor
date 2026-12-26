"""自定义文本对齐扩展语法（:>文字<: 等四种标记组合）测试。

覆盖：
1. 解析：四种标记组合 → 四种对齐方式；标记内部嵌套解析标准行内语法；
   反斜杠转义不触发解析；空内容不触发解析；嵌套对齐；raw 拼接守恒。
2. 配置：`markdown_text_align` 默认开启；关闭后按原始文本解析 / 导出；
   `extensions_signature` 第 3 位（4）编码文本对齐开关。
3. 渲染：行级对齐布局（左 / 右 / 居中偏移、两端对齐字距、末行左对齐）；
   LineView 渲染居中文本时文本左缘偏移与光标层一致。
4. 选区工具条与格式操作：四个对齐按钮（项 / 动作注册 / 激活态）；
   单行 / 多行选区包裹与再次点击取消（toggle），已对齐其它方式时替换，
   块级前缀保留、围栏跳过、选区间映射；光标模式空行插入骨架。
5. HTML 导出：整段对齐 → `<p style="text-align: ...">`，内部行内语法照常渲染。
"""

from __future__ import annotations

import types
from pathlib import Path

import pytest
from ui import ft

import cs_markdown_editor.parser as parser
from cs_markdown_editor.config.settings import DEFAULT_SETTINGS
from cs_markdown_editor.models.document import SegType
from cs_markdown_editor.parser import MarkdownExtensions
from cs_markdown_editor.services.shortcuts import ACTION_REGISTRY, DEFAULT_SHORTCUTS
from cs_markdown_editor.text_align import (
    ALIGN_FORMAT_NAMES,
    ALIGN_ORDER,
    ALIGN_SYNTAX,
)
from cs_markdown_editor.utils.segment_helpers import (
    line_alignment,
    line_alignment_span,
    line_content_bounds,
)
from cs_markdown_editor.views.editor._inline_format import (
    build_inline_format,
    plan_line_alignment,
)
from cs_markdown_editor.views.editor._selection_toolbar import active_formats
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.pixel_layout import (
    _compute_wrap_width,
    _line_visual_layout,
)
from cs_markdown_editor.views.selection_toolbar import (
    SELECTION_TOOLBAR_ITEMS,
    SelectionToolbar,
)
from cs_markdown_editor.styles import block_text_size
from cs_markdown_editor.utils.line_index import LineIndex
from tests.harness import RenderHarness, invoke, walk

ALIGN_CASES = [
    ("left", ":<", "<:", ":<居左显示的文字<:", "居左显示的文字"),
    ("right", ":>", ">:", ":>居右显示的文字>:", "居右显示的文字"),
    ("justify", ":<", ">:", ":<两端对齐显示的文字>:", "两端对齐显示的文字"),
    ("center", ":>", "<:", ":>居中显示的文字<:", "居中显示的文字"),
]


# ---------------------------------------------------------------------------
# 1. 解析
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(("align", "open_m", "close_m", "src", "content"), ALIGN_CASES)
def test_parse_four_alignment_marker_combinations(align, open_m, close_m, src, content):
    segs = parser.parse_inline(src)
    assert [s.seg_type for s in segs] == [
        SegType.ALIGN_MARKER,
        SegType.TEXT,
        SegType.ALIGN_MARKER,
    ]
    assert segs[0].raw == open_m and segs[1].raw == content and segs[2].raw == close_m
    assert "".join(s.raw for s in segs) == src
    line = parser.parse_markdown(src).lines[0]
    assert line_alignment(line) == align
    span = line_alignment_span(line)
    assert span is not None and span[0] == align
    assert span[1] == 0 and span[2] == 2
    assert span[3] == 2 + len(content) and span[4] == len(src)
    assert line_content_bounds(line) == (0, len(src))


def test_line_content_bounds_skips_block_prefix_and_outer_spaces():
    line = parser.parse_markdown("#  标题内容  ").lines[0]
    raw = line.raw
    start, end = line_content_bounds(line)
    assert raw[:start] == "#  " and raw[start:end] == "标题内容"


def test_parse_nested_inline_syntax_inside_alignment():
    src = ":>**粗体** 和 *斜体* 与 `code` 和 ~~删~~ 和 [链接](https://x.com)<:"
    segs = parser.parse_inline(src)
    kinds = [s.seg_type for s in segs]
    assert kinds[0] == SegType.ALIGN_MARKER and kinds[-1] == SegType.ALIGN_MARKER
    assert SegType.STRONG in kinds
    assert SegType.EMPHASIS in kinds
    assert SegType.CODESPAN in kinds
    assert SegType.STRIKE in kinds
    assert SegType.LINK in kinds
    assert "".join(s.raw for s in segs) == src
    assert segs[kinds.index(SegType.LINK)].text == "链接"
    # 嵌套语法文本不再是扁平化的一整段粗体，而是各自独立的段
    strong = segs[kinds.index(SegType.STRONG)]
    assert strong.text == "粗体"


def test_parse_inline_code_with_markers_inside_alignment():
    src = ":>文字 `:>不是标记<:` 结束<:"
    segs = parser.parse_inline(src)
    assert [s.seg_type for s in segs] == [
        SegType.ALIGN_MARKER,
        SegType.TEXT,
        SegType.CODESPAN,
        SegType.TEXT,
        SegType.ALIGN_MARKER,
    ]
    assert segs[2].text == ":>不是标记<:"
    assert "".join(s.raw for s in segs) == src


def test_escaped_opening_marker_does_not_parse():
    src = r"\:<不解析的文字<:"
    segs = parser.parse_inline(src)
    assert all(s.seg_type != SegType.ALIGN_MARKER for s in segs)
    assert "".join(s.text for s in segs) == ":<不解析的文字<:"
    line = parser.parse_markdown(src).lines[0]
    assert line_alignment(line) == ""


def test_escaped_closing_marker_does_not_close():
    src = r":<文字\<:继续<:"
    segs = parser.parse_inline(src)
    # 被转义的 <: 不参与闭合，后面的真实 <: 才闭合
    assert segs[0].seg_type == SegType.ALIGN_MARKER
    assert segs[0].raw == ":<"
    assert segs[-1].seg_type == SegType.ALIGN_MARKER
    assert segs[-1].raw == "<:"
    assert "".join(s.text for s in segs[1:-1]) == "文字<:继续"


@pytest.mark.parametrize("src", [":><:", ":<   >:", ":< \t >:", ":> >:"])
def test_empty_or_whitespace_content_markers_do_not_parse(src):
    segs = parser.parse_inline(src)
    assert all(s.seg_type == SegType.TEXT for s in segs)
    assert "".join(s.raw for s in segs) == src
    line = parser.parse_markdown(src).lines[0]
    assert line_alignment(line) == ""


def test_unmatched_single_marker_stays_literal():
    segs = parser.parse_inline("前 :< 后")
    assert all(s.seg_type == SegType.TEXT for s in segs)
    assert "".join(s.raw for s in segs) == "前 :< 后"


def test_nested_alignment_outer_wins_and_preserves_text():
    src = ":>外层 :>内层<: 继续<:"
    segs = parser.parse_inline(src)
    assert "".join(s.raw for s in segs) == src
    assert "".join(s.text for s in segs) == "外层 内层 继续"
    line = parser.parse_markdown(src).lines[0]
    assert line_alignment(line) == "center"


def test_alignment_works_in_block_prefix_lines():
    for raw, align in (
        ("# :>专注<:", "center"),
        ("- :<列表<:", "left"),
        ("> :>引用>:", "right"),
    ):
        line = parser.parse_markdown(raw).lines[0]
        assert line_alignment(line) == align
        assert line.raw == raw


# ---------------------------------------------------------------------------
# 2. 配置开关
# ---------------------------------------------------------------------------

def test_text_align_is_default_on_and_mapped():
    assert parser.EXTENSION_SETTING_KEYS["text_align"] == "markdown_text_align"
    assert DEFAULT_SETTINGS["markdown_text_align"] is True
    assert parser.DEFAULT_EXTENSIONS.text_align is True
    ext = parser.extensions_from_settings({"markdown_text_align": False})
    assert ext.text_align is False
    assert parser.extensions_from_settings({"markdown_text_align": "no"}).text_align is True


def test_disabled_text_align_keeps_literal_markers_and_other_syntax():
    ext = MarkdownExtensions(superscript=True, subscript=True, text_align=False)
    src = ":>**粗体** 文字<:"
    segs = parser.parse_inline(src, extensions=ext)
    assert all(s.seg_type != SegType.ALIGN_MARKER for s in segs)
    assert "".join(s.raw for s in segs) == src
    line = parser.parse_markdown(src, extensions=ext).lines[0]
    assert line.raw == src
    assert line_alignment(line) == ""
    assert parser.serialize(parser.parse_markdown(src, extensions=ext)) == src
    assert parser.to_html(src, extensions=ext).rstrip("\n") == (
        "<p>:&gt;<strong>粗体</strong> 文字&lt;:</p>"
    )
    # 关闭文本对齐不影响上标 / 下标
    assert SegType.SUPERSCRIPT in [
        s.seg_type for s in parser.parse_inline("X^2^", extensions=ext)
    ]


def test_reparse_document_refreshes_alignment_when_toggled():
    src = ":>居中<:"
    doc = parser.parse_markdown(src)
    line = doc.lines[0]
    assert line_alignment(line) == "center"
    enabled = MarkdownExtensions(text_align=True)
    disabled = MarkdownExtensions(text_align=False)
    parser.reparse_document(doc, extensions=disabled)
    assert line.raw == src
    assert line_alignment(line) == ""
    assert [s.seg_type for s in line.segments] == [SegType.TEXT]
    parser.reparse_document(doc, extensions=enabled)
    assert line_alignment(line) == "center"
    assert line.uid and line.raw == src


def test_extensions_signature_includes_text_align_bit():
    assert parser.extensions_signature(MarkdownExtensions(True, True, False)) == 3
    assert parser.extensions_signature(MarkdownExtensions(True, True, True)) == 7


# ---------------------------------------------------------------------------
# 3. 渲染布局
# ---------------------------------------------------------------------------

def _vlines(src: str, content_width: float = 800.0):
    line = parser.parse_markdown(src).lines[0]
    base = block_text_size(line.block_type, line.level, 16)
    ww = _compute_wrap_width(content_width, 0.0)
    return line, _line_visual_layout(line, base, ww, line_height=1.6)


def test_center_and_right_offsets_in_visual_layout():
    _, left_v = _vlines(":<居左显示的文字<:")
    _, center_v = _vlines(":>居中显示的文字<:")
    _, right_v = _vlines(":>居右显示的文字>:")
    assert left_v[0].offset_x == 0.0
    width = center_v[0].width
    assert center_v[0].offset_x == pytest.approx((800.0 - width) / 2.0)
    assert right_v[0].offset_x == pytest.approx(800.0 - right_v[0].width)


def test_justify_distributes_non_last_lines_and_keeps_last_left():
    src = ":<" + "hello world " * 40 + ">:"
    _, vlines = _vlines(src, content_width=320.0)
    assert len(vlines) >= 2
    justified = [v for v in vlines[:-1] if v.letter_spacing_extra > 0]
    assert len(justified) >= 10
    for vline in justified:
        assert vline.width == pytest.approx(320.0, abs=0.5)
        assert vline.offset_x == 0.0
    # 行尾空白把行撑到略超行宽时无法再加字距（不加不裁）
    for vline in vlines[:-1]:
        assert vline.letter_spacing_extra > 0 or vline.width > 319.9
    assert vlines[-1].letter_spacing_extra == 0.0
    assert vlines[-1].offset_x == 0.0


def test_render_center_line_text_offset_matches_cursor_layer():
    src = ":>居中显示的文字<:"
    doc = parser.parse_markdown(src)
    line = doc.lines[0]
    index = LineIndex()
    index.reset(doc.lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                line,
                index,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                theme_mode=ft.ThemeMode.LIGHT,
            )
        )
        texts = [n for n in walk(tree) if isinstance(n, ft.Text)]
        assert any(
            getattr(t, "left", 0) and getattr(t, "left", 0) > 0
            for t in texts
        ), "居中行文本应带水平偏移"
        visible = [
            sp.text
            for t in texts
            for sp in (t.spans or [])
            if getattr(sp, "text", "")
        ]
        assert "".join(visible) == "居中显示的文字"
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 4. 选区工具条与格式操作
# ---------------------------------------------------------------------------

class _FakeCtx:
    def __init__(self, md: str, sel=None):
        self.document = parser.parse_markdown(md)
        self.outward_sel_ref = types.SimpleNamespace(current=sel)
        self.undo_push_pending = types.SimpleNamespace(current=False)
        self.cursor_li = None
        self.cursor = None
        self.nav_seq = 0
        self.history_pushes = 0
        self.dirty_marks = 0
        self.selections = []

    def cursor_base(self, raw_len: int | None = None) -> int:
        return 0

    def push_history(self) -> None:
        self.history_pushes += 1

    def push_line_edit(self, li: int, raw: str) -> None:
        self.history_pushes += 1

    def mark_dirty(self) -> None:
        self.dirty_marks += 1

    def set_cursor(self, li: int, off: int) -> None:
        self.cursor_li = li
        self.cursor = (li, off)

    def set_nav_seq(self, seq: int) -> None:
        self.nav_seq = seq

    def set_outward_sel(self, value) -> None:
        self.selections.append(value)
        self.outward_sel_ref.current = value


def _apply(md: str, sel, fmt: str):
    ctx = _FakeCtx(md, sel)
    cbs = build_inline_format(ctx)
    cbs["apply_outward_wrap"](fmt)
    return ctx


def _raws(ctx) -> list[str]:
    return [line.raw for line in ctx.document.lines]


def test_toolbar_contains_four_alignment_items_and_actions():
    items = {item.key: item for item in SELECTION_TOOLBAR_ITEMS}
    for align in ALIGN_ORDER:
        fmt = ALIGN_FORMAT_NAMES[align]
        assert fmt in items
        item = items[fmt]
        assert item.kind == "format"
        assert item.action_id == f"format_{fmt}"
        assert item.label in ("左对齐", "右对齐", "两端对齐", "居中对齐")
    registry = {action.id: action for action in ACTION_REGISTRY}
    for align in ALIGN_ORDER:
        action_id = f"format_{ALIGN_FORMAT_NAMES[align]}"
        action = registry[action_id]
        assert "edit" in action.default
        assert DEFAULT_SHORTCUTS["edit"][action_id] == action.default["edit"]


def test_single_line_alignment_toggle_and_replace():
    ctx = _apply("居中文字", (0, 0, 0, 4), "align_center")
    assert _raws(ctx) == [":>居中文字<:"]
    assert line_alignment(ctx.document.lines[0]) == "center"
    assert ctx.outward_sel_ref.current == (0, 2, 0, 6)
    assert ctx.history_pushes == 1

    # 再次点击同一按钮 → 取消对齐
    cbs = build_inline_format(ctx)
    cbs["apply_outward_wrap"]("align_center")
    assert _raws(ctx) == ["居中文字"]
    assert line_alignment(ctx.document.lines[0]) == ""
    assert ctx.outward_sel_ref.current == (0, 0, 0, 4)

    # 换成右对齐 → 替换标记，不嵌套
    ctx = _apply(":>居中文字<:", (0, 2, 0, 6), "align_right")
    assert _raws(ctx) == [":>居中文字>:"]
    assert line_alignment(ctx.document.lines[0]) == "right"


def test_alignment_toggle_is_whole_line_even_with_partial_selection():
    ctx = _apply("这是居中的文字", (0, 2, 0, 4), "align_center")
    assert _raws(ctx) == [":>这是居中的文字<:"]
    assert ctx.outward_sel_ref.current == (0, 4, 0, 6)


def test_multiline_alignment_wraps_each_line_and_preserves_prefix():
    md = "# 标题\n- 项目\n> 引用\n正文"
    ctx = _apply(md, (0, 0, 3, 2), "align_center")
    assert _raws(ctx) == [
        "# :>标题<:",
        "- :>项目<:",
        "> :>引用<:",
        ":>正文<:",
    ]
    assert ctx.history_pushes == 1
    cbs = build_inline_format(ctx)
    cbs["apply_outward_wrap"]("align_center")
    assert _raws(ctx) == ["# 标题", "- 项目", "> 引用", "正文"]


def test_multiline_partial_alignment_only_fills_missing_and_skips_fences():
    ctx = _apply("aaa\n:>bbb<:\n```py\nx=1\n```\nccc", (0, 0, 3, 3), "align_center")
    assert _raws(ctx) == [
        ":>aaa<:",
        ":>bbb<:",
        "```py\nx=1\n```",
        ":>ccc<:",
    ]
    # 已对齐的 bbb 保持不变，选区端点按其偏移不移动；未对齐行 +2
    assert ctx.outward_sel_ref.current == (0, 2, 3, 5)


def test_align_wrap_escapes_literal_markers_so_outer_pair_wins():
    """行内含字面标记（如 "比 :< 小"）时，包裹前先转义，外层对齐才能正常生效。"""
    ctx = _apply("比 :< 小", (0, 0, 0, 2), "align_center")
    assert _raws(ctx) == [r":>比 \:\< 小<:"]
    line = ctx.document.lines[0]
    assert line_alignment(line) == "center"
    assert "".join(seg.text for seg in line.segments) == "比 :< 小"
    # 选区端点按转义后的偏移映射平移：(0,0) → 2，(0,2) → 4
    assert ctx.outward_sel_ref.current == (0, 2, 0, 4)
    # 再次点击取消 → 外层对齐移除；转义保留，显示文本仍是原字面内容
    cbs = build_inline_format(ctx)
    cbs["apply_outward_wrap"]("align_center")
    line = ctx.document.lines[0]
    assert line_alignment(line) == ""
    assert "".join(seg.text for seg in line.segments) == "比 :< 小"


def test_active_formats_lights_alignment_buttons():
    line = parser.parse_markdown(":>居中文字<:").lines[0]
    assert active_formats([line], (0, 2, 0, 6)) == ("align_center",)
    line2 = parser.parse_markdown(":>**粗体** 文字<:").lines[0]
    assert "align_center" in active_formats([line2], (0, 3, 0, 6))
    plain = parser.parse_markdown("普通").lines[0]
    assert active_formats([plain], (0, 0, 0, 2)) == ()


def test_cursor_mode_alignment_wraps_current_line_or_inserts_skeleton():
    ctx = _FakeCtx("一段文字", None)
    cbs = build_inline_format(ctx)
    cbs["insert_inline_at"]("align_center", 0, 0)
    assert _raws(ctx) == [":>一段文字<:"]
    assert ctx.cursor == (0, 2)

    ctx = _FakeCtx("", None)
    cbs = build_inline_format(ctx)
    cbs["insert_inline_at"]("align_right", 0, 0)
    assert _raws(ctx) == [":>>:"]
    assert ctx.cursor == (0, 2)


def test_plan_line_alignment_mapping_roundtrip():
    line = parser.parse_markdown("文字").lines[0]
    plan = plan_line_alignment(line, "center")
    assert plan is not None
    new_raw, mapping = plan
    assert new_raw == ":>文字<:"
    assert mapping[0] == 2 and mapping[1] == 3 and mapping[2] == 4
    wrapped = parser.parse_markdown(new_raw).lines[0]
    plan2 = plan_line_alignment(wrapped, "center")
    assert plan2 is not None
    unwrapped, mapping2 = plan2
    assert unwrapped == "文字"
    assert mapping2[0] == 0 and mapping2[2] == 0 and mapping2[4] == 2


# ---------------------------------------------------------------------------
# 5. HTML 导出
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(("align", "_o", "_c", "src", "content"), ALIGN_CASES)
def test_html_export_paragraph_alignment(align, _o, _c, src, content):
    html = parser.to_html(src).rstrip("\n")
    assert html == f'<p style="text-align:{align}">{content}</p>'


def test_html_export_alignment_with_nested_inline_syntax():
    html = parser.to_html(":>**加粗** 与 `代码`<:").rstrip("\n")
    assert html == (
        '<p style="text-align:center"><strong>加粗</strong> 与 <code>代码</code></p>'
    )


def test_html_export_heading_alignment():
    html = parser.to_html("# :>居中标题<:").rstrip("\n")
    assert html == '<h1 style="text-align:center">居中标题</h1>'

def test_strip_markdown_removes_alignment_markers():
    assert parser.strip_markdown("前\n:>居中<:") == "前\n居中"


def test_pandoc_preprocess_converts_line_alignment_to_fenced_div():
    from cs_markdown_editor.services.export import _pandoc_aligned_markdown

    md = (
        "段落\n:>居中文字<:\n\n"
        "```\n:>代码里的<:\n```\n"
        "# :>标题<:\n- :>列表<:\n"
    )
    out = _pandoc_aligned_markdown(md)
    assert '::: {style="text-align:center"}\n居中文字\n:::' in out
    # 标题保留在围栏 div 内，代码块与列表项原样保留
    assert '::: {style="text-align:center"}\n# 标题\n:::' in out
    assert "```\n:>代码里的<:\n```" in out
    assert "- :>列表<:" in out
    # 关闭文本对齐开关 → 原文原样返回
    ext = MarkdownExtensions(text_align=False)
    assert _pandoc_aligned_markdown(md, ext) == md
