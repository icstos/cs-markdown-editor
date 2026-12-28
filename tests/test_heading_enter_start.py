"""标题行首回车换行测试（Bug 修复）。

Bug：光标在标题行首（raw 偏移 0，前缀 "# " 之前）按回车无任何变化——
旧逻辑在 before 为空时走「清空前缀」分支，用 after.lstrip() 重解析，
但 after 仍以 "# " 开头，重解析后仍是标题 → 不换行。

修复：标题行一律在光标处分割。行首回车 → 上方空段落 + 标题（含前缀）
完整移到新行，光标移到新行行首，与普通段落行首回车一致。
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from cs_text_editor.models.document import BlockType, Document
from cs_text_editor.parser import parse_markdown
from cs_text_editor.views.editor._cursor import build_cursor


class FakeRef:
    def __init__(self, current=None):
        self.current = current


class _Cursor:
    def __init__(self, b):
        self.base = b
        self.extent = b

    def reset(self, off, raw_len):
        self.base = off
        self.extent = off


def _make_ctx(document: Document, cursor_li: int, base: int) -> tuple[types.SimpleNamespace, list]:
    calls: list = []
    ctx = types.SimpleNamespace(
        document=document,
        cursor_li=cursor_li,
        cursor_off=base,
        nav_seq=0,
        cursor_ref=FakeRef(_Cursor(base)),
        input_session_ref=FakeRef({"li": -1, "start_off": -1, "last_value": ""}),
        outward_sel_ref=FakeRef(None),
        paste_in_progress_ref=FakeRef(False),
        secondary_cursors_ref=FakeRef([]),
        preferred_col_ref=FakeRef(None),
        cursor_pulse_ref=FakeRef(0.0),
        push_history=lambda: calls.append("push_history"),
        undo_push_pending=FakeRef(True),
        mark_dirty=lambda: calls.append("mark_dirty"),
        suppress_blur=FakeRef(False),
        cursor_focused_ref=FakeRef(True),
        set_cursor_field_value=lambda v: calls.append(("set_cursor_field_value", v)),
        set_cursor_off=lambda off: calls.append(("set_cursor_off", off)),
        set_cursor_li=lambda li: calls.append(("set_cursor_li", li)),
        set_cursor_line=lambda li: calls.append(("set_cursor_line", li)),
        set_nav_seq=lambda n: calls.append(("set_nav_seq", n)),
        clear_secondary_cursors=lambda: calls.append("clear_secondary_cursors"),
        broadcast_submit=lambda v: None,
    )
    return ctx, calls


def test_heading_enter_at_line_start_creates_new_line():
    """标题行首（偏移 0）回车 → 上方空段落 + 标题保留并移到新行，光标随标题。"""
    doc = parse_markdown("# 标题")
    ctx, calls = _make_ctx(doc, cursor_li=0, base=0)
    on_submit = build_cursor(ctx)["on_submit"]

    on_submit("")

    assert len(doc.lines) == 2, "行首回车应分割出新行"
    assert doc.lines[0].raw == ""
    assert doc.lines[0].block_type == BlockType.BLANK
    assert doc.lines[1].block_type == BlockType.HEADING
    assert doc.lines[1].raw == "# 标题"
    assert doc.lines[1].level == 1
    assert ("set_cursor_li", 1) in calls
    assert ("set_cursor_off", 0) in calls
    assert "mark_dirty" in calls
    assert ctx.suppress_blur.current is True


def test_heading_enter_at_end_splits_heading_and_blank():
    """回归：标题行尾回车 → 标题保留 + 下方空段落。"""
    doc = parse_markdown("# 标题")
    ctx, calls = _make_ctx(doc, cursor_li=0, base=len("# 标题"))
    on_submit = build_cursor(ctx)["on_submit"]

    on_submit("# 标题")

    assert len(doc.lines) == 2
    assert doc.lines[0].block_type == BlockType.HEADING
    assert doc.lines[0].raw == "# 标题"
    assert doc.lines[1].raw == ""
    assert ("set_cursor_li", 1) in calls


def test_heading_enter_middle_splits_into_heading_and_paragraph():
    """回归：标题行内回车 → 前半保留标题，后半成为普通段落。"""
    doc = parse_markdown("# 标题")
    ctx, calls = _make_ctx(doc, cursor_li=0, base=3)  # "# 标|题"
    on_submit = build_cursor(ctx)["on_submit"]

    on_submit("# 标")

    assert len(doc.lines) == 2
    assert doc.lines[0].block_type == BlockType.HEADING
    assert doc.lines[0].raw == "# 标"
    assert doc.lines[1].block_type == BlockType.PARAGRAPH
    assert doc.lines[1].raw == "题"
    assert ("set_cursor_li", 1) in calls


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
