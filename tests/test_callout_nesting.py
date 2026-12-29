"""提示卡（GitHub Callout）正文行级语法嵌套测试。

覆盖：
1. 解析：提示卡正文行识别嵌套标题 / 无序列表 / 有序列表 / 任务列表，
   保留 callout 语义字段与源码不变；普通正文 / 嵌套引用 / 非支持块不受影响；
2. 上下文：整篇刷新幂等、编辑后重算、卡片失效或扩展关闭时恢复普通引用；
3. 渲染：嵌套任务复选框、列表圆点、标题字号、卡片容器与内边距、换行宽度；
4. 编辑：快捷键嵌套转换（Ctrl+Shift+L 等）、任务勾选、缩进、回车续行、
   空任务退出、内容首退格都保留外层引用前缀；
5. HTML 导出：提示卡内嵌套列表输出标准列表结构；
6. 光标 / 命中坐标：嵌套无序列表编辑态光标与渲染 spans 一致、前缀多余空白
   不触发整行兜底重测、点击命中内容位置。
"""

from __future__ import annotations

import types

import pytest
from ui import ft

import cs_text_editor.parser as parser
from cs_text_editor.callout import collapse_view
from cs_text_editor.models.document import BlockType, SegType
from cs_text_editor.parser import MarkdownExtensions
from cs_text_editor.parser.block import apply_callout_context
from cs_text_editor.styles import callout_bg_color
from cs_text_editor.utils.line_index import LineIndex
from cs_text_editor.utils.segment_helpers import (
    align_segments_to_raw,
    leading_prefix_len,
)
from cs_text_editor.views._spans import _span_measure_width
from cs_text_editor.views.editor._blocks import _line_block_plan, build_blocks
from cs_text_editor.views.editor._cursor import build_cursor
from cs_text_editor.views.editor._helpers import _next_line_raw
from cs_text_editor.views.editor._indent import _list_indent_new_raw
from cs_text_editor.views.line_view import LineView
from cs_text_editor.views.pixel_layout import (
    TASK_GUTTER,
    _block_padding,
    _line_raw_offsets_x,
    _line_wrap_width,
)
from tests.harness import RenderHarness, walk

# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def _visible_text(tree: object) -> str:
    parts: list[str] = []
    for node in walk(tree):
        if isinstance(node, ft.Text):
            if node.value:
                parts.append(str(node.value))
            for span in node.spans or []:
                text = getattr(span, "text", None)
                if text:
                    parts.append(str(text))
    return "".join(parts)


def _render_line(doc, li: int, **kwargs) -> tuple[RenderHarness, object]:
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    kwargs.setdefault("content_width", 800.0)
    kwargs.setdefault("theme_mode", ft.ThemeMode.LIGHT)
    tree = harness.render(lambda: LineView(doc.lines[li], idx, **kwargs))
    return harness, tree


def _card(tree: object, kind: str = "tip") -> ft.Container | None:
    bg = callout_bg_color(kind)
    cards = [
        n
        for n in walk(tree)
        if isinstance(n, ft.Container) and getattr(n, "bgcolor", None) == bg
    ]
    return cards[0] if cards else None


class _Ref:
    def __init__(self, current=None) -> None:
        self.current = current


class _Cursor:
    def __init__(self, base: int) -> None:
        self.base = base
        self.extent = base

    def reset(self, off: int, raw_len: int) -> None:
        self.base = off
        self.extent = off


class _BlocksCtx:
    """块级格式闭包所需的最小上下文。"""

    def __init__(self, md: str, *, cursor_li: int | None = None, cursor_base: int = 0):
        self.document = parser.parse_markdown(md)
        self.outward_sel_ref = _Ref(None)
        self.secondary_cursors_ref = _Ref([])
        self.cursor_li = cursor_li
        self.cursor_line = cursor_li or 0
        self.cursor_off = cursor_base
        self._cursor_base = cursor_base
        self.focus_seq = 0
        self.undo_push_pending = _Ref(False)
        self.cursors: list[tuple[int, int]] = []

    def cursor_base(self, raw_len: int | None = None) -> int:
        off = self._cursor_base
        return min(off, raw_len) if raw_len is not None else off

    def push_history(self) -> None:
        pass

    def mark_dirty(self) -> None:
        pass

    def set_cursor(self, li: int, off: int) -> None:
        self.cursor_li = li
        self.cursor_off = off
        self.cursor_line = li
        self.cursors.append((li, off))

    def set_cursor_line(self, li: int) -> None:
        self.cursor_line = li

    def set_cursor_li(self, li: int | None) -> None:
        self.cursor_li = li

    def set_focus_seq(self, seq: int) -> None:
        self.focus_seq = seq

    def set_outward_sel(self, value) -> None:
        self.outward_sel_ref.current = value

    def remap_secondary_cursors(self, mapper: object) -> None:
        pass


class _CursorCtx:
    """光标闭包（Enter / Backspace）所需的最小上下文。"""

    def __init__(self, md: str, li: int, base: int):
        self.document = parser.parse_markdown(md)
        self.cursor_li = li
        self.cursor_off = base
        self.nav_seq = 0
        self.cursor_ref = _Ref(_Cursor(base))
        self.input_session_ref = _Ref({"li": -1, "start_off": -1, "last_value": ""})
        self.outward_sel_ref = _Ref(None)
        self.secondary_cursors_ref = _Ref([])
        self.preferred_col_ref = _Ref(None)
        self.cursor_pulse_ref = _Ref(0.0)
        self.suppress_blur = _Ref(False)
        self.cursor_focused_ref = _Ref(True)
        self.undo_push_pending = _Ref(False)
        self.calls: list[tuple] = []

    def push_history(self) -> None:
        self.calls.append(("push_history",))

    def mark_dirty(self) -> None:
        self.calls.append(("mark_dirty",))

    def push_line_edit(self, li: int, raw: str) -> None:
        self.calls.append(("push_line_edit", li, raw))

    def set_cursor_field_value(self, value: str) -> None:
        self.calls.append(("set_cursor_field_value", value))

    def set_cursor_off(self, off: int) -> None:
        self.cursor_off = off
        self.calls.append(("set_cursor_off", off))

    def set_cursor_li(self, li: int | None) -> None:
        self.cursor_li = li
        self.calls.append(("set_cursor_li", li))

    def set_cursor_line(self, li: int) -> None:
        self.calls.append(("set_cursor_line", li))

    def set_nav_seq(self, n: int) -> None:
        self.nav_seq = n
        self.calls.append(("set_nav_seq", n))

    def clear_secondary_cursors(self) -> None:
        self.calls.append(("clear_secondary_cursors",))

    def broadcast_submit(self, value: str) -> None:
        pass

    def broadcast_backspace(self) -> None:
        pass

    def broadcast_char_input(self, removed: int, inserted: str) -> None:
        pass


# ---------------------------------------------------------------------------
# 1. 解析
# ---------------------------------------------------------------------------


def test_callout_body_parses_nested_line_level_blocks():
    md = (
        "> [!note] 标题\n"
        "> 普通正文\n"
        "> # 一级标题\n"
        "> - 无序项\n"
        "> 1. 有序项\n"
        "> - [ ] 未完成任务\n"
        "> - [x] 已完成任务\n"
    )
    doc = parser.parse_markdown(md)
    lines = doc.lines[:7]
    header, plain, heading, ul, ol, task, done = lines
    assert header.block_type == BlockType.QUOTE and header.callout_role == "header"
    assert plain.block_type == BlockType.QUOTE and plain.callout_role == "body"
    assert heading.block_type == BlockType.HEADING and heading.level == 1
    assert ul.block_type == BlockType.LIST_UO and ul.task is False
    assert ol.block_type == BlockType.LIST_O and ol.level == 0
    assert task.block_type == BlockType.LIST_UO and task.task and not task.checked
    assert done.task and done.checked
    for line in (heading, ul, ol, task, done):
        assert line.callout_role == "body"
        assert line.callout_kind == "note"
        assert line.callout_owner == 0
        assert line.callout_last is (line is done)
        assert line.segments[0].seg_type == SegType.QUOTE_PREFIX
        assert "".join(s.raw for s in line.segments) == line.raw
    # 嵌套前缀段在内层：标题 / 列表前缀紧跟引用前缀
    assert heading.segments[1].seg_type == SegType.HEADING_PREFIX
    assert heading.segments[1].raw == "# "
    assert ul.segments[1].seg_type == SegType.LIST_PREFIX
    assert ul.segments[1].raw == "- "
    assert task.segments[1].raw == "- [ ] "
    assert done.segments[1].raw == "- [x] "
    # 提示卡仍是渲染层语义：序列化逐字不变
    assert parser.serialize(doc) == md


def test_callout_nesting_rejects_non_line_level_blocks_and_nested_quote():
    md = (
        "> [!note]\n"
        "> ---\n"
        "> [toc]\n"
        "> 普通文字\n"
    )
    doc = parser.parse_markdown(md)
    for line in doc.lines[1:4]:
        assert line.block_type == BlockType.QUOTE
        assert line.callout_role == "body"
    # 嵌套引用（层级 2）按既有规则不属于卡片正文，卡片在它之前结束
    doc2 = parser.parse_markdown("> [!note]\n> a\n> > 嵌套\n> b\n")
    assert doc2.lines[0].callout_end == 1
    assert doc2.lines[2].callout_role == ""
    assert doc2.lines[2].block_type == BlockType.QUOTE
    assert doc2.lines[2].level == 2
    # 围栏代码块内的提示卡语法不解析
    fenced = "```\n> [!note]\n> - [ ] x\n```\n"
    doc3 = parser.parse_markdown(fenced)
    assert doc3.lines[0].block_type == BlockType.CODE


def test_callout_nesting_edit_and_disable_restore_plain_quote():
    md = "> [!note]\n> - [ ] 任务\n> # 标题\n"
    doc = parser.parse_markdown(md)
    assert doc.lines[1].block_type == BlockType.LIST_UO
    # 编辑正文行：单行重解析后仍保持嵌套形态
    parser.reparse_line_atomic(doc.lines[1], "> - [x] 新任务", notify=False)
    assert doc.lines[1].block_type == BlockType.LIST_UO
    assert doc.lines[1].task and doc.lines[1].checked
    assert doc.lines[1].callout_role == "body"
    # 编辑另一行后整篇刷新仍正确
    parser.reparse_line_atomic(doc.lines[0], "> [!tip] 新标题", notify=False)
    apply_callout_context(doc.lines)
    assert doc.lines[1].callout_kind == "tip"
    assert doc.lines[1].block_type == BlockType.LIST_UO
    assert doc.lines[2].block_type == BlockType.HEADING
    # 首行改成普通引用：卡片失效，嵌套形态恢复普通引用文本
    parser.reparse_line_atomic(doc.lines[0], "> 普通引用", notify=False)
    apply_callout_context(doc.lines)
    assert all(line.callout_role == "" for line in doc.lines[:3])
    for li in (1, 2):
        line = doc.lines[li]
        assert line.block_type == BlockType.QUOTE
        assert line.level == 1
        assert line.segments[0].seg_type == SegType.QUOTE_PREFIX
        assert len(line.segments) == 2
    assert parser.serialize(doc) == "> 普通引用\n> - [x] 新任务\n> # 标题\n"


def test_callout_nesting_extension_switch_off_and_on():
    md = "> [!note]\n> - [ ] 任务\n"
    disabled = MarkdownExtensions(callout=False)
    doc = parser.parse_markdown(md, extensions=disabled)
    assert doc.lines[1].block_type == BlockType.QUOTE
    assert doc.lines[1].callout_role == ""
    parser.reparse_document(doc, extensions=MarkdownExtensions(callout=True))
    assert doc.lines[1].callout_role == "body"
    assert doc.lines[1].block_type == BlockType.LIST_UO
    parser.reparse_document(doc, extensions=disabled)
    assert doc.lines[1].callout_role == ""
    assert doc.lines[1].block_type == BlockType.QUOTE
    assert parser.serialize(doc) == md


def test_callout_context_application_is_idempotent_and_collapse_unchanged():
    md = "> [!warning]-\n> - [ ] 隐藏任务\n> ## 标题\n"
    doc = parser.parse_markdown(md)
    first = [(line.block_type, line.level, line.task) for line in doc.lines]
    apply_callout_context(doc.lines)
    apply_callout_context(doc.lines)
    assert [(line.block_type, line.level, line.task) for line in doc.lines] == first
    # 收起视图仍隐藏所有正文行（含嵌套行）
    assert collapse_view(doc.lines) == ((0,), (1, 2))


# ---------------------------------------------------------------------------
# 2. 几何与渲染
# ---------------------------------------------------------------------------


def test_callout_nested_padding_and_wrap_width_are_consistent():
    md = "> [!tip]\n> 正文\n> - 列表\n>   - 子项\n> - [ ] 任务\n> ## 标题\n"
    doc = parser.parse_markdown(md)
    plain, ul, sub, task, heading = doc.lines[1:6]
    assert _block_padding(plain)[2] == 15.0
    assert _block_padding(ul)[2] == 15.0
    assert _block_padding(sub)[2] == 15.0 + 2 * 20.0
    assert _block_padding(task)[2] == 15.0 + TASK_GUTTER
    assert _block_padding(heading)[2] == 15.0
    for line in (plain, ul, sub, task, heading):
        assert _line_wrap_width(line, 500.0) == 500.0 - _block_padding(line)[2] - 12.0


def test_lineview_renders_nested_task_list_and_heading_inside_card():
    md = "> [!tip] 标题\n> - [ ] 任务项\n> - 列表项\n> ## 小标题\n"
    doc = parser.parse_markdown(md)

    harness, tree = _render_line(doc, 1)
    try:
        assert "任务项" in _visible_text(tree)
        assert "[ ]" not in _visible_text(tree) and "- " not in _visible_text(tree)
        assert any(isinstance(n, ft.Checkbox) for n in walk(tree))
        card = _card(tree)
        assert card is not None and card.padding.left == 11
        assert card.border_radius.bottom_left == 0  # 中间正文行：上方方角
    finally:
        harness.dispose()

    harness, tree = _render_line(doc, 2)
    try:
        assert "•" in _visible_text(tree) and "列表项" in _visible_text(tree)
        card = _card(tree)
        assert card is not None and card.padding.left == 11
    finally:
        harness.dispose()

    harness, tree = _render_line(doc, 3)
    try:
        assert "小标题" in _visible_text(tree)
        card = _card(tree)
        assert card is not None
        assert card.border_radius.bottom_left == 6  # 末行：底部圆角
        # 标题字号大于正文（嵌套标题仍走标题排版）
        sizes: list[float] = []
        for n in walk(tree):
            if isinstance(n, ft.Text):
                if n.value and n.size:
                    sizes.append(float(n.size))
                for span in n.spans or []:
                    style = getattr(span, "style", None)
                    if style is not None and style.size:
                        sizes.append(float(style.size))
        assert max(sizes) > 16
    finally:
        harness.dispose()


def test_lineview_nested_list_indent_inside_card():
    md = "> [!tip]\n>   - 子项\n"
    doc = parser.parse_markdown(md)
    harness, tree = _render_line(doc, 1)
    try:
        card = _card(tree)
        assert card is not None
        assert card.padding.left == 11 + 2 * 20  # 列表缩进落在卡片内边距
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 3. 快捷键与编辑动作
# ---------------------------------------------------------------------------


def test_format_task_shortcut_nests_inside_callout_body():
    md = "> [!tip] 标题\n> 普通正文\n> ## 标题\n> - 列表项\n"
    doc = parser.parse_markdown(md)
    plan = _line_block_plan(doc.lines[1], BlockType.LIST_UO, 0, True)
    assert plan == ("> - [ ] 普通正文", 2, 8)
    # 嵌套标题 / 列表再次转换：保留外层引用前缀
    assert _line_block_plan(doc.lines[2], BlockType.LIST_UO, 0, True) == (
        "> - [ ] 标题",
        5,
        8,
    )
    assert _line_block_plan(doc.lines[3], BlockType.LIST_UO, 0, True) == (
        "> - [ ] 列表项",
        4,
        8,
    )
    # Ctrl+Q 退掉内层前缀、回到普通正文行
    assert _line_block_plan(doc.lines[3], BlockType.QUOTE, 0, False) == (
        "> 列表项",
        4,
        2,
    )

    ctx = _BlocksCtx(md, cursor_li=1, cursor_base=5)
    blocks = build_blocks(ctx)
    blocks["format_task"]()
    assert [line.raw for line in ctx.document.lines[:4]] == [
        "> [!tip] 标题",
        "> - [ ] 普通正文",
        "> ## 标题",
        "> - 列表项",
    ]
    assert ctx.document.lines[1].block_type == BlockType.LIST_UO
    assert ctx.document.lines[1].task is True
    assert ctx.cursor_li == 1 and ctx.cursor_off == 11  # 内容相对偏移保持


def test_set_block_heading_and_quote_nest_inside_callout():
    md = "> [!note]\n> 正文\n"
    ctx = _BlocksCtx(md, cursor_li=1, cursor_base=4)
    blocks = build_blocks(ctx)
    blocks["set_block"](BlockType.HEADING, 2)
    assert ctx.document.lines[1].raw == "> ## 正文"
    assert ctx.document.lines[1].block_type == BlockType.HEADING
    assert ctx.document.lines[1].level == 2
    blocks["set_block"](BlockType.QUOTE)
    assert ctx.document.lines[1].raw == "> 正文"
    assert ctx.document.lines[1].block_type == BlockType.QUOTE


def test_toggle_task_preserves_quote_prefix_for_nested_task():
    md = "> [!tip]\n> - [ ] 任务\n"
    ctx = _BlocksCtx(md)
    blocks = build_blocks(ctx)
    blocks["toggle_task"](1)
    assert ctx.document.lines[1].raw == "> - [x] 任务"
    assert ctx.document.lines[1].checked is True
    assert ctx.document.lines[1].block_type == BlockType.LIST_UO
    assert ctx.document.lines[1].callout_role == "body"
    blocks["toggle_task"](1)
    assert ctx.document.lines[1].raw == "> - [ ] 任务"


def test_list_indent_preserves_quote_prefix_inside_callout():
    md = "> [!tip]\n> - [ ] 任务\n"
    doc = parser.parse_markdown(md)
    task = doc.lines[1]
    assert _list_indent_new_raw(task, 1) == (">   - [ ] 任务", 8, 10)
    assert _list_indent_new_raw(task, -1) == ("> 任务", 8, 2)
    # 二级子项 Shift+Tab 降级后仍在卡片正文内
    doc2 = parser.parse_markdown("> [!tip]\n>   - 子项\n")
    assert _list_indent_new_raw(doc2.lines[1], -1) == ("> - 子项", 6, 4)


def test_enter_continuation_stays_inside_callout_for_nested_blocks():
    md = "> [!tip]\n> - [ ] 任务\n> - 列表\n> 1. 有序\n> ## 标题\n> 正文\n"
    doc = parser.parse_markdown(md)
    assert _next_line_raw(doc.lines[1]) == "> - [ ] "
    assert _next_line_raw(doc.lines[2]) == "> - "
    assert _next_line_raw(doc.lines[3]) == "> 2. "
    assert _next_line_raw(doc.lines[4]) == "> "
    assert _next_line_raw(doc.lines[5]) == "> "


def test_submit_nested_list_inserts_continuation_inside_callout():
    md = "> [!tip]\n> - [ ] 任务\n"
    ctx = _CursorCtx(md, li=1, base=10)
    build_cursor(ctx)["on_submit"]("")
    assert [line.raw for line in ctx.document.lines[:3]] == [
        "> [!tip]",
        "> - [ ] 任务",
        "> - [ ] ",
    ]
    assert ctx.cursor_li == 2 and ctx.cursor_off == 8


def test_submit_empty_nested_task_exits_to_plain_callout_body():
    md = "> [!tip]\n> - [ ] \n"
    ctx = _CursorCtx(md, li=1, base=8)
    build_cursor(ctx)["on_submit"]("")
    assert ctx.document.lines[1].raw == "> "
    assert ctx.cursor_li == 1 and ctx.cursor_off == 2


def test_backspace_task_content_start_keeps_quote_prefix():
    md = "> [!tip]\n> - [ ] 任务\n"
    ctx = _CursorCtx(md, li=1, base=8)
    build_cursor(ctx)["backspace_core"]()
    assert ctx.document.lines[1].raw == "> - 任务"
    assert ctx.document.lines[1].task is False
    assert ctx.document.lines[1].block_type == BlockType.LIST_UO
    assert ctx.cursor_off == 4


# ---------------------------------------------------------------------------
# 4. HTML 导出
# ---------------------------------------------------------------------------


def test_html_export_renders_nested_list_inside_callout_alert():
    md = "> [!tip] 标题\n> - [ ] 任务\n> - 列表\n"
    html = parser.to_html(md)
    assert '<div class="markdown-alert markdown-alert-tip"' in html
    assert "<ul>" in html and "</ul>" in html
    assert 'class="task-list-item-checkbox"' in html
    assert "<li>列表</li>" in html

# ---------------------------------------------------------------------------
# 5. 光标 / 命中坐标（前缀空白、嵌套列表编辑态）
# ---------------------------------------------------------------------------


def _rendered_span_total(tree: object) -> float:
    """渲染树中所有 TextSpan 的累计像素宽度（按测量层同源字体）。"""
    total = 0.0
    for node in walk(tree):
        if isinstance(node, ft.Text):
            for span in node.spans or []:
                if getattr(span, "text", None):
                    total += _span_measure_width(
                        span, ft.TextStyle(size=16), 16
                    )
    return total


def _cursor_field(tree: object) -> ft.TextField:
    fields = [
        n for n in walk(tree)
        if isinstance(n, ft.TextField)
        and str(getattr(n, "key", "")).startswith("cursor-field-line-")
    ]
    assert len(fields) == 1
    return fields[0]


def test_align_segments_to_raw_allows_whitespace_only():
    doc = parser.parse_markdown("  `code`后文  \n")
    line = doc.lines[0]
    spans = align_segments_to_raw(line.raw, line.segments)
    assert spans is not None
    assert [line.raw[s:e] for s, e in spans] == [seg.raw for seg in line.segments]
    # 非空白差异拒绝（如代码块围栏 body 不含围栏标记）
    code_doc = parser.parse_markdown("```py\nx\n```\n")
    code_line = code_doc.lines[0]
    assert align_segments_to_raw(code_line.raw, code_line.segments) is None


def test_extra_prefix_whitespace_preserves_raw_and_cursor_alignment():
    md = "> [!note]\n> -  项目\n"
    doc = parser.parse_markdown(md)
    line = doc.lines[1]
    assert line.raw == "> -  项目"
    # 前缀 raw 保留源码实际空白：段拼接 == 行源码（不再依赖整行兜底重测）
    assert "".join(seg.raw for seg in line.segments) == line.raw
    assert line.segments[1].raw == "-  "
    content_start = leading_prefix_len(line)
    offsets = _line_raw_offsets_x(line, 16, cursor_raw_offset=content_start)
    assert len(offsets) - 1 == len(line.raw)
    # 内容起点在圆点之后，且与渲染 spans 总宽一致（无整行正文兜底混算）
    harness, tree = _render_line(doc, 1, cursor_off=content_start, is_current_line=True,
                                 on_cursor_change=lambda _v: None)
    try:
        field = _cursor_field(tree)
        assert field.left == pytest.approx(offsets[content_start], abs=0.15)
        assert offsets[content_start] > 0
        assert _rendered_span_total(tree) == pytest.approx(offsets[-1], abs=0.15)
    finally:
        harness.dispose()


def test_quote_extra_leading_whitespace_cursor_alignment():
    md = "> [!note]\n>  正文\n"
    doc = parser.parse_markdown(md)
    line = doc.lines[1]
    assert line.raw == ">  正文"
    content_start = leading_prefix_len(line)
    offsets = _line_raw_offsets_x(line, 16, cursor_raw_offset=content_start)
    assert offsets[content_start] == 0.0
    harness, tree = _render_line(doc, 1, cursor_off=content_start, is_current_line=True,
                                 on_cursor_change=lambda _v: None)
    try:
        field = _cursor_field(tree)
        assert field.left == pytest.approx(0.0, abs=0.15)
        assert _rendered_span_total(tree) == pytest.approx(offsets[-1], abs=0.15)
    finally:
        harness.dispose()


def test_nested_unordered_list_cursor_matches_rendered_spans():
    for raw_line in (
        "> - 项目文字",
        ">   - 子项文字",
        "> -  项目",
        "> - **粗体**",
        "> - `code` 文本",
        "> 1. 有序项",
    ):
        doc = parser.parse_markdown(f"> [!note]\n{raw_line}\n")
        line = doc.lines[1]
        content_start = leading_prefix_len(line)
        offsets = _line_raw_offsets_x(line, 16, cursor_raw_offset=content_start)
        harness, tree = _render_line(
            doc,
            1,
            cursor_off=content_start,
            is_current_line=True,
            on_cursor_change=lambda _v: None,
        )
        try:
            field = _cursor_field(tree)
            assert field.left == pytest.approx(offsets[content_start], abs=0.15), raw_line
            assert _rendered_span_total(tree) == pytest.approx(offsets[-1], abs=0.15), raw_line
        finally:
            harness.dispose()


def test_nested_unordered_list_click_maps_to_content_position():
    md = "> [!note]\n> - 项目文字\n"
    doc = parser.parse_markdown(md)
    line = doc.lines[1]
    calls: list[tuple[int, int]] = []
    harness, tree = _render_line(doc, 1, on_tap=lambda li, off: calls.append((li, off)))
    try:
        gestures = [
            n
            for n in walk(tree)
            if isinstance(n, ft.GestureDetector)
            and getattr(n, "on_pan_start", None) is not None
            and getattr(n, "on_tap", None) is not None
        ]
        assert gestures
        gesture = gestures[-1]
        # 点击内容首字符中部：命中内容起点（raw 偏移 = 引用前缀 + 列表前缀）
        content_start = leading_prefix_len(line)
        offsets = _line_raw_offsets_x(line, 16, cursor_raw_offset=None)
        x = (offsets[content_start] + offsets[content_start + 1]) / 2 + 1.0
        gesture.on_tap(
            types.SimpleNamespace(
                local_position=types.SimpleNamespace(x=float(x), y=4.0)
            )
        )
        assert calls == [(1, content_start + 1)]
    finally:
        harness.dispose()

