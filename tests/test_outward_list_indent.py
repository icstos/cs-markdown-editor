"""拖选多行列表项后 Tab / Shift+Tab 统一调整层级。

覆盖：
- 无序 / 有序 / 任务列表项全部随选区调整，非列表行保持不动；
- Shift+Tab 顶级列表项转段落、嵌套项降一级；
- 选区尾部落在下一行行首时该行不参与缩进；
- 选区端点随前缀长度变化平移且保留原始方向；
- 多次行修改合并为一次历史记录，无实际变化时不产生历史记录。
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.views.editor._indent import build_indent


class _FakeCtx:
    def __init__(self, md: str, sel: tuple[int, int, int, int] | None):
        self.document = parse_markdown(md)
        self.outward_sel_ref = SimpleNamespace(current=sel)
        self.cursor_li = None
        self.cursor_base = lambda *a: 0
        self.focus_seq = 0
        self.undo_push_pending = SimpleNamespace(current=False)
        self.history_pushes = 0
        self.dirty_marks = 0
        self.cursors: list[tuple[int, int]] = []
        self.focus_seqs: list[int] = []
        self.selections: list[tuple[int, int, int, int] | None] = []

    def push_history(self) -> None:
        self.history_pushes += 1

    def mark_dirty(self) -> None:
        self.dirty_marks += 1

    def set_cursor(self, li: int, off: int) -> None:
        self.cursors.append((li, off))

    def set_focus_seq(self, seq: int) -> None:
        self.focus_seqs.append(seq)

    def set_outward_sel(self, value) -> None:
        self.selections.append(value)
        self.outward_sel_ref.current = value


def _ctx_and_indent(md: str, sel: tuple[int, int, int, int] | None):
    ctx = _FakeCtx(md, sel)
    cbs = build_indent(ctx)
    return ctx, cbs["indent_outward_lists"]


def _raws(ctx: _FakeCtx) -> list[str]:
    return [line.raw for line in ctx.document.lines]


def test_tab_indents_all_selected_unordered_items():
    ctx, indent = _ctx_and_indent("- one\n- two\n  - child", (0, 2, 2, 7))
    changed = indent(1)
    assert changed is True
    assert _raws(ctx) == ["  - one", "  - two", "    - child"]
    assert ctx.history_pushes == 1
    assert ctx.dirty_marks == 1
    # 前缀变长 2：选区两端随内容同步右移
    assert ctx.selections[-1] == (0, 4, 2, 9)


def test_shift_tab_outdents_nested_and_turns_top_level_into_paragraph():
    ctx, indent = _ctx_and_indent("- a\n  - b\n- c", (0, 0, 2, 3))
    changed = indent(-1)
    assert changed is True
    assert _raws(ctx) == ["a", "- b", "c"]
    assert ctx.selections[-1] == (0, 0, 2, 1)


def test_ordered_and_task_items_share_the_same_batch_behaviour():
    md = "1. first\n2. second\n- [ ] todo\n- [x] done"
    ctx, indent = _ctx_and_indent(md, (0, 0, 3, 11))
    assert indent(1) is True
    assert _raws(ctx) == [
        "  1. first",
        "  1. second",
        "  - [ ] todo",
        "  - [x] done",
    ]


def test_non_list_lines_are_left_untouched():
    md = "# head\n- item\n> quote\nparagraph\n- [ ] task"
    ctx, indent = _ctx_and_indent(md, (0, 0, 4, 10))
    assert indent(1) is True
    assert _raws(ctx) == [
        "# head",
        "  - item",
        "> quote",
        "paragraph",
        "  - [ ] task",
    ]


def test_trailing_endpoint_at_next_line_start_is_excluded():
    """拖到第三行行首时只在第一、二行有选中字符，第三行不参与缩进。"""
    ctx, indent = _ctx_and_indent("- a\n- b\n- c", (0, 0, 2, 0))
    assert indent(1) is True
    assert _raws(ctx) == ["  - a", "  - b", "- c"]


def test_reversed_selection_preserves_direction():
    ctx, indent = _ctx_and_indent("- a\n- b", (1, 3, 0, 0))
    assert indent(1) is True
    # 锚点仍在第 1 行、活动端仍在第 0 行
    assert ctx.selections[-1][0] == 1
    assert ctx.selections[-1][2] == 0
    a_off, b_off = ctx.selections[-1][1], ctx.selections[-1][3]
    assert a_off == 5
    assert b_off == 4


def test_no_change_at_max_level_skips_history_and_notify():
    md = "          - at max"
    ctx, indent = _ctx_and_indent(md, (0, 0, 0, 14))
    assert indent(1) is False
    assert _raws(ctx) == [md]
    assert ctx.history_pushes == 0
    assert ctx.dirty_marks == 0
    assert ctx.selections == []


def test_no_selection_returns_false():
    ctx, indent = _ctx_and_indent("- a", None)
    assert indent(1) is False
    assert _raws(ctx) == ["- a"]
    assert ctx.history_pushes == 0


def test_single_cursor_list_indent_reuses_same_rules():
    """单光标列表缩进与批量缩进共用同一层级规则（回归）。"""
    ctx = _FakeCtx("- item", None)
    ctx.cursor_li = 0
    cbs = build_indent(ctx)
    cbs["indent_or_outdent"](1)
    assert _raws(ctx) == ["  - item"]
    cbs["indent_or_outdent"](-1)
    assert _raws(ctx) == ["- item"]
    cbs["indent_or_outdent"](-1)
    assert _raws(ctx) == ["item"]
    assert ctx.history_pushes == 3
