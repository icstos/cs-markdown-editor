"""代码块默认语法测试：新建围栏（块转换 / ```+回车）默认语言 Python。

- `set_block(BlockType.CODE)`（工具栏按钮 / Ctrl+R / 段落菜单共用入口）默认 lang=python
- `_cursor` 的 ```+回车 在未显式写语言时同样回落为 DEFAULT_CODE_BLOCK_LANG
- 纯文本文档上的块级守卫不受影响（沿用既有 tests/test_plain_text_docs.py 护栏）
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cs_markdown_editor.config.settings import DEFAULT_CODE_BLOCK_LANG
from cs_markdown_editor.models.document import BlockType, Document, Line, Segment, SegType
from cs_markdown_editor.views.editor._blocks import build_blocks


class FakeRef:
    def __init__(self, current=None):
        self.current = current


def _para_line(raw: str) -> Line:
    line = Line(block_type=BlockType.PARAGRAPH, raw=raw)
    line.segments = [Segment(SegType.TEXT, raw, raw)]
    return line


def _make_ctx(document: Document, li: int = 0):
    calls: list = []
    ctx = types.SimpleNamespace(
        document=document,
        cursor_li=li,
        cursor_line=li,
        cursor_base=lambda raw_len: raw_len,
        push_history=lambda: calls.append("push_history"),
        undo_push_pending=FakeRef(False),
        mark_dirty=lambda: calls.append("mark_dirty"),
        set_cursor_line=lambda idx: calls.append(("set_cursor_line", idx)),
        set_cursor_li=lambda idx: calls.append(("set_cursor_li", idx)),
        set_cursor=lambda idx, off: calls.append(("set_cursor", idx, off)),
        set_focus_seq=lambda n: calls.append(("set_focus_seq", n)),
        focus_seq=0,
    )
    return ctx, calls


def test_default_code_block_lang_is_python():
    assert DEFAULT_CODE_BLOCK_LANG == "python"


def test_set_block_code_uses_default_python_language():
    """段落转代码块（工具栏 / Ctrl+R 同一入口）默认语法为 Python，且保留原内容。"""
    doc = Document(lines=[_para_line("x = 1")])
    ctx, calls = _make_ctx(doc)
    build_blocks(ctx)["set_block"](BlockType.CODE)

    line = doc.lines[0]
    assert line.block_type == BlockType.CODE
    assert line.lang == "python"
    assert line.segments[0].text == "x = 1"
    assert "mark_dirty" in calls
    assert ("set_cursor_li", None) in calls


def test_set_block_code_from_empty_paragraph_defaults_python():
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc)
    build_blocks(ctx)["set_block"](BlockType.CODE)

    line = doc.lines[0]
    assert line.block_type == BlockType.CODE
    assert line.lang == "python"
    assert line.segments[0].text == ""


def test_set_block_code_on_last_line_appends_trailing_paragraph():
    """末行生成代码块：下方补一个空段落（Typora 式），否则无法往代码块下方编辑。"""
    doc = Document(lines=[_para_line("before"), _para_line("x = 1")])
    ctx, _calls = _make_ctx(doc, li=1)
    build_blocks(ctx)["set_block"](BlockType.CODE)

    assert len(doc.lines) == 3
    assert doc.lines[1].block_type == BlockType.CODE
    assert doc.lines[2].raw == ""
    assert doc.lines[2].block_type != BlockType.CODE
    # 承接行自带可编辑文本段（光标能落上去）
    assert doc.lines[2].segments and doc.lines[2].segments[0].text == ""


def test_set_block_code_not_last_line_does_not_append_paragraph():
    """非末行生成代码块：下方已有行，不额外补空段落。"""
    doc = Document(lines=[_para_line("x = 1"), _para_line("after")])
    ctx, _calls = _make_ctx(doc, li=0)
    build_blocks(ctx)["set_block"](BlockType.CODE)

    assert len(doc.lines) == 2
    assert doc.lines[0].block_type == BlockType.CODE
    assert doc.lines[1].raw == "after"
