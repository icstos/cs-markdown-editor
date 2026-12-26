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
from cs_markdown_editor.utils.segment_helpers import line_alignment
from cs_markdown_editor.views.editor._inline_format import build_inline_format
from cs_markdown_editor.views.editor._selection_toolbar import active_formats
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.pixel_layout import (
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


def test_render_center_line_text_offset_matches_cursor_layer():
    doc = parser.parse_markdown("::: center\n居中显示的文字\n:::\n")
    line = doc.lines[1]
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
        assert any(getattr(t, "left", 0) and getattr(t, "left", 0) > 0 for t in texts)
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