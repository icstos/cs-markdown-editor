"""行内语法（加粗 / 斜体 / 高亮 / 删除线 / 行内代码 / 行内公式 / 链接）多行选区支持。

覆盖：
- `selection_line_ranges`：跨行选区逐行拆分内容区间、跳围栏 / 元数据 / 分隔线 /
  空行、块级前缀不参与包裹、整行起止修剪首尾空白、单行选区原样返回；
- 多行 toggle：所有选中行都变粗体、再次按下全部取消、部分已带格式的行保持不变
  （不重复嵌套）、已有格式的行在「全部已包裹」时随选区整体取消；
- 标题 / 列表 / 引用行的前缀保留；围栏块 / 元数据 / 分隔线 / 空行跳过；
- 选区端点按各行的包裹 / 取消结果平移；
- 多行修改合并为单次历史快照，无实际变化不入栈；
- 行内代码 / 行内公式这类叶段与链接的跨行包裹；
- 工具条激活态 `active_formats` 跨行「全部已包裹才点亮」。
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.views.editor._inline_format import (
    build_inline_format,
    selection_line_ranges,
)
from cs_markdown_editor.views.editor._selection_toolbar import active_formats


class _FakeCtx:
    def __init__(self, md: str, sel: tuple[int, int, int, int] | None = None):
        self.document = parse_markdown(md)
        self.outward_sel_ref = SimpleNamespace(current=sel)
        self.undo_push_pending = SimpleNamespace(current=False)
        self.cursor_li = None
        self.nav_seq = 0
        self.history_pushes = 0
        self.dirty_marks = 0
        self.selections: list[tuple[int, int, int, int] | None] = []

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

    def set_nav_seq(self, seq: int) -> None:
        self.nav_seq = seq

    def set_outward_sel(self, value) -> None:
        self.selections.append(value)
        self.outward_sel_ref.current = value


def _ctx_and_fmt(md: str, sel: tuple[int, int, int, int]):
    ctx = _FakeCtx(md, sel)
    return ctx, build_inline_format(ctx)


def _raws(ctx: _FakeCtx) -> list[str]:
    return [line.raw for line in ctx.document.lines]


def _apply(md: str, sel: tuple[int, int, int, int], fmt: str):
    ctx, cbs = _ctx_and_fmt(md, sel)
    cbs["apply_outward_wrap"](fmt)
    return ctx


# ================ selection_line_ranges（纯函数） ================


def test_selection_line_ranges_single_line_keeps_exact_offsets():
    lines = parse_markdown("xx aaa yy").lines
    assert selection_line_ranges(lines, (0, 3, 0, 6)) == [(0, 3, 6)]
    assert selection_line_ranges(lines, (0, 4, 0, 4)) == []
    assert selection_line_ranges(lines, None) == []


def test_selection_line_ranges_multiline_first_middle_last():
    lines = parse_markdown("first line\nsecond line\nthird line").lines
    assert selection_line_ranges(lines, (0, 6, 2, 5)) == [
        (0, 6, 10),
        (1, 0, 11),
        (2, 0, 5),
    ]


def test_selection_line_ranges_endpoint_at_next_line_start_excluded():
    lines = parse_markdown("aaa\nbbb").lines
    assert selection_line_ranges(lines, (0, 0, 1, 0)) == [(0, 0, 3)]


def test_selection_line_ranges_reversed_selection_is_normalized():
    lines = parse_markdown("aaa\nbbb").lines
    assert selection_line_ranges(lines, (1, 3, 0, 0)) == [(0, 0, 3), (1, 0, 3)]


def test_selection_line_ranges_strips_block_prefix_and_edge_whitespace():
    lines = parse_markdown("# 标题\n- 项目\n> 引用\n  缩进段落  ").lines
    ranges = selection_line_ranges(lines, (0, 0, 3, len(lines[3].raw)))
    starts = [start for _li, start, _end in ranges]
    assert lines[0].raw == "# 标题" and starts[0] == 2  # 跳过 "# "
    assert lines[1].raw == "- 项目" and starts[1] == 2  # 跳过 "- "
    assert lines[2].raw == "> 引用" and starts[2] == 2  # 跳过 "> "
    # 整行起止时修剪首尾空白：末行只包住「缩进段落」
    assert lines[3].raw.strip() == "缩进段落"
    last = ranges[3]
    assert lines[3].raw[last[1]:last[2]] == "缩进段落"


def test_selection_line_ranges_skips_fence_frontmatter_hr_blank():
    lines = parse_markdown("a\n\n---\n\nb").lines
    assert selection_line_ranges(lines, (0, 0, 4, 1)) == [(0, 0, 1), (4, 0, 1)]
    fence_lines = parse_markdown("a\n```py\nx=1\n```\nb").lines
    assert selection_line_ranges(fence_lines, (0, 0, 2, 1)) == [(0, 0, 1), (2, 0, 1)]
    fm_lines = parse_markdown("---\ntitle: x\n---\nbody").lines
    assert selection_line_ranges(fm_lines, (0, 0, 1, 4)) == [(1, 0, 4)]


# ================ 多行包裹 / 取消（核心） ================


@pytest.mark.parametrize(
    ("fmt", "open_mark", "close_mark"),
    [
        ("bold", "**", "**"),
        ("italic", "*", "*"),
        ("highlight", "==", "=="),
        ("strike", "~~", "~~"),
        ("code", "`", "`"),
        ("inline_math", "$", "$"),
    ],
)
def test_multiline_format_wraps_every_selected_line(fmt, open_mark, close_mark):
    ctx = _apply("aaa\nbbb\nccc", (0, 0, 1, 3), fmt)
    assert _raws(ctx) == [
        f"{open_mark}aaa{close_mark}",
        f"{open_mark}bbb{close_mark}",
        "ccc",
    ]
    assert ctx.selections[-1] == (0, len(open_mark), 1, len(open_mark) + 3)
    assert ctx.history_pushes == 1, "多行修改合并为一次历史快照"
    assert ctx.dirty_marks == 1


def test_multiline_bold_selection_spans_whole_lines():
    ctx = _apply("aaa\nbbb\nccc", (0, 0, 2, 3), "bold")
    assert _raws(ctx) == ["**aaa**", "**bbb**", "**ccc**"]
    assert ctx.selections[-1] == (0, 2, 2, 5)


def test_multiline_bold_second_press_unwraps_all():
    ctx, cbs = _ctx_and_fmt("aaa\nbbb\nccc", (0, 0, 1, 3))
    cbs["apply_outward_wrap"]("bold")
    cbs["apply_outward_wrap"]("bold")
    assert _raws(ctx) == ["aaa", "bbb", "ccc"]
    assert ctx.selections[-1] == (0, 0, 1, 3)
    assert ctx.history_pushes == 2


def test_multiline_bold_wraps_partial_first_and_last_lines():
    ctx = _apply("xx aaa\nbbb zz", (0, 3, 1, 3), "bold")
    assert _raws(ctx) == ["xx **aaa**", "**bbb** zz"]
    assert ctx.selections[-1] == (0, 5, 1, 5)


def test_multiline_partial_selection_middle_lines_fully_wrapped():
    ctx = _apply("p1\np2\np3", (0, 0, 2, 1), "bold")
    assert _raws(ctx) == ["**p1**", "**p2**", "**p**3"]


def test_multiline_partially_bolded_selection_only_wraps_missing_lines():
    ctx = _apply("**aaa**\nbbb\nccc", (0, 2, 2, 3), "bold")
    assert _raws(ctx) == ["**aaa**", "**bbb**", "**ccc**"]
    # 已带格式的行不动，选区端点保持其偏移；未带格式的行端点随标记平移
    assert ctx.selections[-1] == (0, 2, 2, 5)


def test_multiline_partially_bolded_second_press_unwraps_all():
    ctx, cbs = _ctx_and_fmt("**aaa**\nbbb\nccc", (0, 2, 2, 3))
    cbs["apply_outward_wrap"]("bold")
    cbs["apply_outward_wrap"]("bold")
    assert _raws(ctx) == ["aaa", "bbb", "ccc"]
    assert ctx.selections[-1] == (0, 0, 2, 3)


def test_multiline_preserves_heading_list_quote_prefixes():
    md = "# 标题\n- 项目\n> 引用\n正文"
    ctx = _apply(md, (0, 0, 3, 2), "bold")
    assert _raws(ctx) == ["# **标题**", "- **项目**", "> **引用**", "**正文**"]
    ctx, cbs = _ctx_and_fmt(md, (0, 0, 3, 2))
    cbs["apply_outward_wrap"]("bold")
    cbs["apply_outward_wrap"]("bold")
    assert _raws(ctx) == ["# 标题", "- 项目", "> 引用", "正文"]


def test_multiline_skips_fence_hr_blank_lines():
    ctx = _apply("a\n\n---\n\nb", (0, 0, 4, 1), "bold")
    assert _raws(ctx) == ["**a**", "", "---", "", "**b**"]
    ctx = _apply("a\n```py\nx=1\n```\nb", (0, 0, 2, 1), "bold")
    assert _raws(ctx) == ["**a**", "```py\nx=1\n```", "**b**"]


def test_multiline_link_wraps_each_line():
    ctx = _apply("aaa\nbbb", (0, 0, 1, 3), "link")
    assert _raws(ctx) == ["[aaa]()", "[bbb]()"]
    assert ctx.selections[-1] == (0, 1, 1, 4)


def test_multiline_no_effective_change_skips_history():
    ctx = _apply("a\n```py\nx=1\n```\nb", (1, 0, 1, 3), "bold")
    assert _raws(ctx) == ["a", "```py\nx=1\n```", "b"]
    assert ctx.history_pushes == 0
    assert ctx.selections == []


def test_multiline_combined_format_layers():
    """加粗后再给同一多行选区加高亮：逐层叠加，再各自取消。"""
    ctx, cbs = _ctx_and_fmt("aa\nbb", (0, 0, 1, 2))
    cbs["apply_outward_wrap"]("bold")
    assert _raws(ctx) == ["**aa**", "**bb**"]
    cbs["apply_outward_wrap"]("highlight")
    assert _raws(ctx) == ["**==aa==**", "**==bb==**"]
    cbs["apply_outward_wrap"]("bold")
    assert _raws(ctx) == ["==aa==", "==bb=="]
    cbs["apply_outward_wrap"]("highlight")
    assert _raws(ctx) == ["aa", "bb"]


# ================ 工具条激活态（跨行） ================


def test_active_formats_multiline_all_wrapped_only():
    lines = parse_markdown("**aa**\n**bb**").lines
    assert active_formats(lines, (0, 2, 1, 5)) == ("bold",)
    assert active_formats(lines, (0, 2, 1, 4)) == ("bold",)  # 末行只选部分内容
    mixed = parse_markdown("**aa**\nbb").lines
    assert active_formats(mixed, (0, 2, 1, 2)) == ()  # 部分行未加粗 → 未激活


def test_active_formats_multiline_with_skipped_fence_line():
    lines = parse_markdown("**aa**\n```py\nx=1\n```\n**bb**").lines
    # 选区覆盖首尾两段加粗文本与中间代码块（被跳过）→ 仍视为整选区已加粗
    assert active_formats(lines, (0, 2, 2, 7)) == ("bold",)