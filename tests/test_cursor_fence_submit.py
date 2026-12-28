"""on_submit 的 ```+Enter 代码块创建测试（Typora 式）。

直接构造最小 mock ctx 调用 build_cursor(ctx)["on_submit"]，验证：
- ```+Enter（光标在行尾）→ 当前行转为空代码块，默认语法 Python，退出光标编辑态
- ```lang+Enter → 代码块 lang 取显式写法
- 段落含后续内容（after 非空）→ 不触发，走默认分割
- 非段落行（标题）→ 不触发围栏创建
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from cs_text_editor.models.document import BlockType, Document, Line, Segment, SegType
from cs_text_editor.views.editor._cursor import build_cursor


class FakeRef:
    def __init__(self, current=None):
        self.current = current


def _para_line(raw: str) -> Line:
    """构造段落行：单 TEXT 段，raw 即文本。"""
    line = Line(block_type=BlockType.PARAGRAPH, raw=raw)
    line.segments = [Segment(SegType.TEXT, raw, raw)]
    return line


def _make_ctx(document: Document, cursor_li: int, base: int) -> tuple[types.SimpleNamespace, list]:
    """构造最小 mock EditorContext，仅含 on_submit 围栏触发路径依赖的槽。"""
    calls: list = []

    class _Cursor:
        """最小光标状态桩：reset 原地更新 base/extent。"""
        def __init__(self, b):
            self.base = b
            self.extent = b

        def reset(self, off, raw_len):
            self.base = off
            self.extent = off

    ctx = types.SimpleNamespace(
        document=document,
        cursor_li=cursor_li,
        cursor_off=base,
        cursor_ref=FakeRef(_Cursor(base)),
        push_history=lambda: calls.append("push_history"),
        undo_push_pending=FakeRef(True),
        mark_dirty=lambda: calls.append("mark_dirty"),
        suppress_blur=FakeRef(False),
        cursor_focused_ref=FakeRef(True),
        set_cursor_line=lambda li: calls.append(("set_cursor_line", li)),
        set_cursor_li=lambda li: calls.append(("set_cursor_li", li)),
        set_cursor=lambda li, off: calls.append(("set_cursor", li, off)),
        # 其余 on_submit 默认分支可能触及（不被围栏路径调用，仅占位防 AttributeError）
        nav_seq=0,
        set_nav_seq=lambda n: None,
        cursor_pulse_ref=FakeRef(0.0),
        input_session_ref=FakeRef({"li": -1, "start_off": -1, "last_value": ""}),
        set_cursor_off=lambda off: None,
        preferred_col_ref=FakeRef(None),
        # 多光标槽占位（on_submit 围栏路径调用 clear_secondary_cursors）
        secondary_cursors_ref=FakeRef([]),
        clear_secondary_cursors=lambda: None,
        broadcast_submit=lambda v: None,
    )
    return ctx, calls


def test_triple_backtick_enter_creates_code_block():
    """``` + 回车（光标在行尾）→ 当前行转为空代码块，未写语言时默认语法 Python。"""
    doc = Document(lines=[_para_line("```")])
    ctx, calls = _make_ctx(doc, cursor_li=0, base=3)  # 光标在行尾（after 为空）
    on_submit = build_cursor(ctx)["on_submit"]

    on_submit("")

    # 行转为代码块
    assert doc.lines[0].block_type == BlockType.CODE
    assert doc.lines[0].lang == "python"
    # 代码体为空
    assert doc.lines[0].segments[0].text == ""
    # 退出光标编辑态（cursor_li=None）
    assert ("set_cursor_li", None) in calls
    # suppress_blur 置 True
    assert ctx.suppress_blur.current is True
    # 历史入栈
    assert "push_history" in calls


def test_triple_backtick_with_lang_creates_code_block():
    """```python + 回车 → 代码块 lang=python。"""
    doc = Document(lines=[_para_line("```python")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=10)  # 光标在行尾
    on_submit = build_cursor(ctx)["on_submit"]

    on_submit("")

    assert doc.lines[0].block_type == BlockType.CODE
    assert doc.lines[0].lang == "python"
    assert doc.lines[0].segments[0].text == ""


def test_four_backticks_creates_code_block():
    """4 个反引号 + 回车也触发（正则 ^`{3,}）。"""
    doc = Document(lines=[_para_line("````")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=4)
    on_submit = build_cursor(ctx)["on_submit"]

    on_submit("")

    assert doc.lines[0].block_type == BlockType.CODE


def test_backtick_with_trailing_content_not_triggered():
    """光标不在行尾（after 非空）→ 不触发围栏创建，走默认分割。"""
    doc = Document(lines=[_para_line("``` extra")])
    # 光标在 ``` 之后（base=3），after=" extra" 非空
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=3)
    on_submit = build_cursor(ctx)["on_submit"]

    on_submit("")

    # 不触发围栏：行未转为 CODE（默认分割会新增一行）
    assert doc.lines[0].block_type != BlockType.CODE or len(doc.lines) > 1


def test_heading_line_not_triggered():
    """标题行（block_type=HEADING）→ 不触发围栏创建（正则不匹配前缀）。"""
    line = Line(block_type=BlockType.HEADING, raw="# ```")
    line.segments = [Segment(SegType.HEADING_PREFIX, "# ", "# "), Segment(SegType.TEXT, "```", "```")]
    doc = Document(lines=[line])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=len("# ```"))
    on_submit = build_cursor(ctx)["on_submit"]

    on_submit("")

    # 标题行不触发围栏（before 含 "# " 前缀，正则不匹配）
    assert doc.lines[0].block_type != BlockType.CODE or all(
        ln.block_type != BlockType.CODE for ln in doc.lines
    )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


def test_triple_backtick_on_last_line_appends_trailing_paragraph():
    """末行 ```+回车 生成代码块：下方补一个空段落承接光标。"""
    doc = Document(lines=[_para_line("before"), _para_line("```python")])
    ctx, _calls = _make_ctx(doc, cursor_li=1, base=len("```python"))
    on_submit = build_cursor(ctx)["on_submit"]
    on_submit("")

    assert len(doc.lines) == 3
    assert doc.lines[1].block_type == BlockType.CODE
    assert doc.lines[2].raw == ""
    assert doc.lines[2].block_type != BlockType.CODE


def test_triple_backtick_with_following_line_does_not_append_paragraph():
    """代码块后面已有行：不再补空段落。"""
    doc = Document(lines=[_para_line("```python"), _para_line("after")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=len("```python"))
    on_submit = build_cursor(ctx)["on_submit"]
    on_submit("")

    assert len(doc.lines) == 2
    assert doc.lines[0].block_type == BlockType.CODE
    assert doc.lines[1].raw == "after"
