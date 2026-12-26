"""多光标 / 多行选区下的块级语法快捷键批量生效。

覆盖：
- 多行 outward 选区：任务列表 / 标题 / 列表 / 引用 / 段落对所有选中行生效；
- 选区尾部落在下一行行首时该行不参与；反向选区方向保留；
- 围栏岛屿（代码块 / 元数据 / 分隔线）在批量转换中保持原样；
- 多光标：主光标与每个副光标所在行都生效，非光标行不动；偏移随前缀平移；
- Alt+C 切换任务状态在多行选区 / 多光标下批量切换，仅作用于任务行；
- 无实际变化不记历史；单光标既有行为与光标相对偏移保持不变。
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cs_markdown_editor.models.document import BlockType
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.views.editor._blocks import build_blocks
from cs_markdown_editor.views.editor._multi_cursor import build_multi_cursor


class _FakeCtx:
    def __init__(
        self,
        md: str,
        *,
        cursor_li: int | None = None,
        cursor_line: int = 0,
        cursor_base: int = 0,
        outward_sel: tuple[int, int, int, int] | None = None,
        secondary: list[tuple[int, int, int]] | None = None,
    ):
        self.document = parse_markdown(md)
        self.outward_sel_ref = SimpleNamespace(current=outward_sel)
        self.secondary_cursors_ref = SimpleNamespace(current=list(secondary or []))
        self.cursor_li = cursor_li
        self.cursor_line = cursor_line
        self.cursor_off = cursor_base
        self._cursor_base = cursor_base
        self.focus_seq = 0
        self.undo_push_pending = SimpleNamespace(current=False)
        self.history_pushes = 0
        self.dirty_marks = 0
        self.cursors: list[tuple[int, int]] = []
        self.focus_seqs: list[int] = []
        self.selections: list[tuple[int, int, int, int] | None] = []
        # 以下字段仅结构块分支用到（本文件不触发，但保持 ctx 形状完整）
        self.make_snapshot = lambda: None
        self.maybe_push_history = lambda: None
        self.math_edit_snapshot = SimpleNamespace(current=None)
        self.math_edit_changed = SimpleNamespace(current=False)
        self.math_focus_ref = SimpleNamespace(current=None)
        self.set_table_focus_li = lambda li: None
        self.set_math_focus_li = lambda li: None

    def cursor_base(self, raw_len: int | None = None) -> int:
        off = self._cursor_base
        if raw_len is not None:
            off = max(0, min(off, raw_len))
        return off

    def push_history(self) -> None:
        self.history_pushes += 1

    def mark_dirty(self) -> None:
        self.dirty_marks += 1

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
        self.focus_seqs.append(seq)
        self.focus_seq = seq

    def set_outward_sel(self, value) -> None:
        self.selections.append(value)
        self.outward_sel_ref.current = value

    def remap_secondary_cursors(self, mapper) -> None:
        cursors = self.secondary_cursors_ref.current
        self.secondary_cursors_ref.current = [
            (li, mapper(li, base), mapper(li, extent))
            for (li, base, extent) in cursors
        ]


def _ctx_and_blocks(md: str, **kwargs):
    ctx = _FakeCtx(md, **kwargs)
    return ctx, build_blocks(ctx)


def _raws(ctx: _FakeCtx) -> list[str]:
    return [line.raw for line in ctx.document.lines]


# ---------------- 多行 outward 选区 ----------------
def test_outward_selection_format_task_applies_to_every_line():
    ctx, blocks = _ctx_and_blocks("# 标题\n第一行\n第二行", outward_sel=(0, 0, 2, 3))
    blocks["format_task"]()
    assert _raws(ctx) == ["- [ ] 标题", "- [ ] 第一行", "- [ ] 第二行"]
    assert ctx.history_pushes == 1
    assert ctx.dirty_marks == 1
    # 选区端点随前缀长度变化（# 长度2→- [ ] 长度6）同步平移
    assert ctx.selections[-1] == (0, 6, 2, 9)


def test_outward_selection_heading_applies_to_every_line():
    ctx, blocks = _ctx_and_blocks("a\nb\nc", outward_sel=(0, 0, 2, 1))
    blocks["set_block"](BlockType.HEADING, 2)
    assert _raws(ctx) == ["## a", "## b", "## c"]
    assert ctx.history_pushes == 1
    assert ctx.selections[-1] == (0, 3, 2, 4)


def test_outward_selection_list_quote_paragraph_batch():
    ctx, blocks = _ctx_and_blocks("a\n2. b", outward_sel=(0, 0, 1, 4))
    blocks["set_block"](BlockType.LIST_O)
    assert _raws(ctx) == ["1. a", "1. b"]

    ctx, blocks = _ctx_and_blocks("# h\n- item\n> quote\nplain", outward_sel=(0, 0, 3, 5))
    blocks["set_block"](BlockType.QUOTE)
    assert _raws(ctx) == ["> h", "> item", "> quote", "> plain"]

    ctx, blocks = _ctx_and_blocks("# h\n- item\n> quote\nplain", outward_sel=(0, 0, 3, 5))
    blocks["set_block"](BlockType.PARAGRAPH)
    assert _raws(ctx) == ["h", "item", "quote", "plain"]


def test_outward_selection_task_keeps_list_indent():
    ctx, blocks = _ctx_and_blocks("a\n  - nested", outward_sel=(0, 0, 1, 10))
    blocks["format_task"]()
    assert _raws(ctx) == ["- [ ] a", "  - [ ] nested"]


def test_trailing_endpoint_at_next_line_start_is_excluded():
    ctx, blocks = _ctx_and_blocks("a\nb\nc", outward_sel=(0, 0, 2, 0))
    blocks["format_task"]()
    assert _raws(ctx) == ["- [ ] a", "- [ ] b", "c"]
    assert ctx.selections[-1] == (0, 6, 2, 0)


def test_reversed_selection_direction_is_preserved():
    ctx, blocks = _ctx_and_blocks("a\nb", outward_sel=(1, 1, 0, 0))
    blocks["format_task"]()
    assert _raws(ctx) == ["- [ ] a", "- [ ] b"]
    assert ctx.selections[-1] == (1, 7, 0, 6)


def test_bulk_format_skips_fence_frontmatter_and_hr():
    md = "# h\n```python\nx = 1\n```\n---\nend"
    ctx, blocks = _ctx_and_blocks(md)
    last_li = len(ctx.document.lines) - 1
    sel = (0, 0, last_li, len(ctx.document.lines[last_li].raw))
    ctx.outward_sel_ref.current = sel
    blocks["format_task"]()
    raws = _raws(ctx)
    assert raws[0] == "- [ ] h"
    assert raws[last_li] == "- [ ] end"
    assert any(line.block_type == BlockType.CODE for line in ctx.document.lines)
    assert any(line.raw == "---" and line.block_type == BlockType.HR for line in ctx.document.lines)


def test_outward_selection_no_change_skips_history():
    ctx, blocks = _ctx_and_blocks("- [ ] a\n- [ ] b", outward_sel=(0, 0, 1, 7))
    blocks["format_task"]()
    assert _raws(ctx) == ["- [ ] a", "- [ ] b"]
    assert ctx.history_pushes == 0
    assert ctx.dirty_marks == 0
    assert ctx.selections == []


# ---------------- 多光标 ----------------
def test_multi_cursor_format_task_applies_to_every_cursor_line():
    ctx, blocks = _ctx_and_blocks(
        "one\ntwo\nthree",
        cursor_li=0,
        cursor_base=2,
        secondary=[(1, 1, 1), (2, 0, 0)],
    )
    blocks["format_task"]()
    assert _raws(ctx) == ["- [ ] one", "- [ ] two", "- [ ] three"]
    assert ctx.history_pushes == 1
    assert ctx.cursors[-1] == (0, 8)
    assert ctx.secondary_cursors_ref.current == [(1, 7, 7), (2, 6, 6)]


def test_multi_cursor_preserves_secondary_selection_relative_range():
    ctx, blocks = _ctx_and_blocks(
        "one\nsecond", cursor_li=0, cursor_base=0, secondary=[(1, 1, 4)]
    )
    blocks["format_task"]()
    assert _raws(ctx) == ["- [ ] one", "- [ ] second"]
    assert ctx.secondary_cursors_ref.current == [(1, 7, 10)]
    assert ctx.cursors[-1] == (0, 6)


def test_multi_cursor_heading_only_touches_cursor_lines():
    ctx, blocks = _ctx_and_blocks(
        "a\nb\nc", cursor_li=0, cursor_base=0, secondary=[(2, 0, 0)]
    )
    blocks["set_block"](BlockType.HEADING, 1)
    assert _raws(ctx) == ["# a", "b", "# c"]
    assert ctx.secondary_cursors_ref.current == [(2, 2, 2)]


def test_multi_cursor_no_change_skips_history_and_keeps_offsets():
    ctx, blocks = _ctx_and_blocks(
        "# a\n# b", cursor_li=0, cursor_base=2, secondary=[(1, 2, 2)]
    )
    blocks["set_block"](BlockType.HEADING, 1)
    assert _raws(ctx) == ["# a", "# b"]
    assert ctx.history_pushes == 0
    assert ctx.dirty_marks == 0
    assert ctx.secondary_cursors_ref.current == [(1, 2, 2)]


# ---------------- Alt+C 切换任务状态 ----------------
def test_toggle_task_outward_selection_toggles_only_task_lines():
    md = "- [ ] a\n- [x] b\nplain\n- [ ] c"
    ctx, blocks = _ctx_and_blocks(md, outward_sel=(0, 0, 3, 7))
    blocks["toggle_task_at_cursor"]()
    assert _raws(ctx) == ["- [x] a", "- [ ] b", "plain", "- [x] c"]
    assert ctx.history_pushes == 1
    assert ctx.dirty_marks == 1


def test_toggle_task_multi_cursor_toggles_each_cursor_line():
    ctx, blocks = _ctx_and_blocks(
        "- [ ] a\n- [ ] b\n- [ ] c",
        cursor_li=0,
        cursor_base=6,
        secondary=[(2, 6, 6)],
    )
    blocks["toggle_task_at_cursor"]()
    assert _raws(ctx) == ["- [x] a", "- [ ] b", "- [x] c"]
    assert ctx.history_pushes == 1


def test_toggle_task_single_cursor_behavior_unchanged():
    ctx, blocks = _ctx_and_blocks("- [ ] a\n- [ ] b", cursor_li=0, cursor_base=6)
    blocks["toggle_task_at_cursor"]()
    assert _raws(ctx) == ["- [x] a", "- [ ] b"]
    assert ctx.history_pushes == 1


# ---------------- 单光标既有行为 ----------------
def test_single_cursor_format_task_keeps_content_relative_offset():
    ctx, blocks = _ctx_and_blocks("foo", cursor_li=0, cursor_base=1)
    blocks["format_task"]()
    assert _raws(ctx) == ["- [ ] foo"]
    assert ctx.cursors[-1] == (0, 7)
    assert ctx.history_pushes == 1
    assert ctx.focus_seqs == [1]


def test_single_cursor_after_paragraph_conversion_keeps_relative_offset():
    ctx, blocks = _ctx_and_blocks("  - item", cursor_li=0, cursor_base=6)
    blocks["set_block"](BlockType.PARAGRAPH)
    assert _raws(ctx) == ["item"]
    # 旧前缀 4（"  - "），光标 6 → 内容偏移 2 → 新偏移 2
    assert ctx.cursors[-1] == (0, 2)


# ---------------- 多光标偏移重映射（真实 build_multi_cursor） ----------------
def test_remap_secondary_cursors_shifts_and_syncs_once():
    state = {"cursors": [(1, 2, 2), (2, 1, 3)], "version": 0}
    ctx = SimpleNamespace(
        secondary_cursors_ref=SimpleNamespace(current=list(state["cursors"])),
        secondary_cursors_version=0,
        set_secondary_cursors=lambda v: state.__setitem__("cursors", list(v)),
        set_secondary_cursors_version=lambda n: state.__setitem__("version", n),
    )
    remap = build_multi_cursor(ctx)["remap_secondary_cursors"]
    remap(lambda li, off: off + 6 if li == 1 else off)
    assert state["cursors"] == [(1, 8, 8), (2, 1, 3)]
    assert state["version"] == 1
    # 无变化不触发同步（版本号保持）
    remap(lambda li, off: off)
    assert state["version"] == 1
