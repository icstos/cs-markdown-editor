"""粘贴 Markdown 空行规范化测试。

外部编辑器（VS Code / 浏览器 / Typora）复制的 Markdown 常带标准块分隔空行
（标题之后、段落之后）。本编辑器是行模型，空行会渲染成真实空段落，表现为
「多出来的空行」。粘贴规范化只删除围栏块之外的空行，围栏内（代码 / 公式 /
frontmatter）原样保留。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cs_markdown_editor.models.document import BlockType, Document
from cs_markdown_editor.services.html_to_markdown import html_to_markdown
from cs_markdown_editor.services.paste_normalize import normalize_pasted_markdown
from cs_markdown_editor.views.editor._cursor import build_cursor
from tests.test_paste import _make_ctx, _para_line


# ---------------- 纯规范化 ----------------


def test_strips_block_separator_blank_lines_after_heading_and_paragraphs():
    text = "# 标题\n\n段落一\n\n段落二\n\n## 小标题\n\n- 项一\n- 项二"
    assert normalize_pasted_markdown(text) == (
        "# 标题\n段落一\n段落二\n## 小标题\n- 项一\n- 项二"
    )


def test_normalizes_crlf_and_whitespace_only_lines():
    assert normalize_pasted_markdown("# H\r\n\r\n  \r\npara\r\n") == "# H\npara"


def test_preserves_blank_lines_inside_code_fence():
    text = "```py\nprint(1)\n\nprint(2)\n```\n\n段落\n"
    assert normalize_pasted_markdown(text) == (
        "```py\nprint(1)\n\nprint(2)\n```\n段落"
    )


def test_preserves_blank_lines_inside_tilde_fence_and_math_fence():
    tilde = "~~~\nline1\n\nline2\n~~~\n\npara"
    assert normalize_pasted_markdown(tilde) == "~~~\nline1\n\nline2\n~~~\npara"
    math = "$$\na(x)\n\n+b(x)\n$$\n\npara"
    assert normalize_pasted_markdown(math) == "$$\na(x)\n\n+b(x)\n$$\npara"


def test_preserves_blank_lines_inside_frontmatter():
    text = "---\ntitle: x\n\ntags: []\n---\n\n# 标题\n\n段落"
    assert normalize_pasted_markdown(text) == (
        "---\ntitle: x\n\ntags: []\n---\n# 标题\n段落"
    )


def test_only_blank_text_normalizes_to_empty():
    assert normalize_pasted_markdown("\n\n \n\t\n") == ""
    assert normalize_pasted_markdown("") == ""


# ---------------- 接入 handle_paste ----------------


def test_paste_external_markdown_has_no_extra_blank_lines():
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("# 标题\n\n段落一\n\n段落二")

    assert [line.raw for line in doc.lines] == ["# 标题", "段落一", "段落二"]
    assert doc.lines[0].block_type == BlockType.HEADING
    assert all(line.block_type != BlockType.BLANK for line in doc.lines)


def test_paste_html_from_rich_editor_has_no_extra_blank_lines():
    html = "<h1>标题</h1><p>段落一</p><p>段落二</p>"
    md = html_to_markdown(html).rstrip("\n")
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste(md)

    assert [line.raw for line in doc.lines] == ["# 标题", "段落一", "段落二"]


def test_paste_vscode_line_div_html_has_no_extra_blank_lines():
    html = "<div># 标题</div><div>段落一</div><div>段落二</div>"
    md = html_to_markdown(html).rstrip("\n")
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste(md)

    assert [line.raw for line in doc.lines] == ["# 标题", "段落一", "段落二"]


def test_paste_crlf_markdown_no_carriage_return_or_blank_lines():
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("# H\r\n\r\npara")

    assert [line.raw for line in doc.lines] == ["# H", "para"]
    assert all("\r" not in line.raw for line in doc.lines)


def test_paste_trailing_newline_line_clipboard_collapses_blank_separators():
    doc = Document(lines=[_para_line("A"), _para_line("B")])
    ctx, _calls = _make_ctx(doc, cursor_li=1, base=1)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("# H\n\npara\n")

    assert [line.raw for line in doc.lines] == ["A", "# H", "para", "B"]