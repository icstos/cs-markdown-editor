"""粘贴 Markdown 空行语义测试（保留原生空行 + 不凭空制造空行）。

背景：
1. 外部编辑器复制的 Markdown 原生空行（标题 / 段落 / 代码块之间或内部）必须
   原样保留，不能被粘贴流程抹掉；
2. 「异常多空行」的真正来源是 HTML→Markdown 转换器此前在每个块边界无条件插
   双换行（无论来源有没有空行）。转换器现改为块边界只保证单换行，源里的空块
   （VS Code 的 ``<div><br></div>``、富文本的 ``<p><br></p>``）才产生空行；
3. 空块不一定是 ``<br>``：Word 的 ``<p><o:p>&nbsp;</o:p></p>``、空 ``<p></p>`` /
   空 ``<div></div>`` / 只包 ``&nbsp;`` 或零宽字符的块、段尾 ``<br>``（``<p>a<br></p>``）
   同样代表一空行，转换器按块帧逐个还原（见文件末尾「HTML→Markdown：外部内容的空行」）。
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


# ---------------- 纯规范化：只统一换行符，保留原生空行 ----------------


def test_normalize_preserves_native_blank_lines():
    text = "# 标题\n\n段落一\n\n段落二\n\n## 小标题\n\n- 项一\n- 项二"
    assert normalize_pasted_markdown(text) == text


def test_normalize_preserves_multiple_consecutive_blank_lines():
    assert normalize_pasted_markdown("a\n\n\nb") == "a\n\n\nb"


def test_normalize_crlf_to_lf_and_keeps_blank_lines():
    assert normalize_pasted_markdown("# H\r\n\r\npara\r\n") == "# H\n\npara\n"


def test_normalize_preserves_code_fence_internal_blank_lines():
    text = "```py\nprint(1)\n\nprint(2)\n```\n\n段落\n"
    assert normalize_pasted_markdown(text) == text


def test_only_blank_text_normalizes_to_empty():
    assert normalize_pasted_markdown("\n\n \n\t\n") == ""
    assert normalize_pasted_markdown("") == ""


# ---------------- HTML→Markdown：块边界不凭空造空行，源空行保留 ----------------


def test_html_blocks_do_not_inject_blank_lines():
    html = "<h1>标题</h1><p>段落一</p><p>段落二</p>"
    assert html_to_markdown(html) == "# 标题\n段落一\n段落二\n"


def test_html_vscode_line_divs_without_blank_keep_no_blank():
    html = "<div># 标题</div><div>段落一</div><div>段落二</div>"
    assert html_to_markdown(html) == "# 标题\n段落一\n段落二\n"


def test_html_blank_div_preserves_one_blank_line():
    html = (
        "<div># 标题</div><div><br></div>"
        "<div>段落一</div><div><br></div><div>段落二</div>"
    )
    assert html_to_markdown(html) == "# 标题\n\n段落一\n\n段落二\n"


def test_html_consecutive_blank_divs_preserve_all_blank_lines():
    html = "<div>a</div><div><br></div><div><br></div><div>b</div>"
    assert html_to_markdown(html) == "a\n\n\nb\n"


def test_html_p_blank_preserves_blank_line():
    html = "<p>a</p><p><br></p><p>b</p>"
    assert html_to_markdown(html) == "a\n\nb\n"


def test_html_nested_vscode_div_wrapper_preserves_structure():
    html = (
        "<div><div><span># 标题</span></div><div><br></div>"
        "<div><span>段落一</span></div></div>"
    )
    assert html_to_markdown(html) == "# 标题\n\n段落一\n"


def test_html_pre_keeps_internal_blank_lines_and_no_extra_blocks():
    html = "<p>a</p><pre><code class=\"language-py\">x\n\n  y</code></pre><p>z</p>"
    assert html_to_markdown(html) == "a\n```py\nx\n\n  y\n```\nz\n"


def test_html_list_and_quote_single_newline_boundaries():
    html = "<p>a</p><ul><li>x</li><li>y</li></ul><blockquote>q</blockquote><p>b</p>"
    assert html_to_markdown(html) == "a\n- x\n- y\n> q\nb\n"


def test_html_table_single_newline_boundary():
    html = (
        "<p>a</p><table><tr><th>h1</th><th>h2</th></tr>"
        "<tr><td>1</td><td>2</td></tr></table><p>b</p>"
    )
    assert html_to_markdown(html) == "a\n| h1 | h2 |\n| --- | --- |\n| 1 | 2 |\nb\n"


# ---------------- 接入 handle_paste ----------------


def test_paste_external_markdown_preserves_native_blank_lines():
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("# 标题\n\n段落一\n\n段落二")

    assert [line.raw for line in doc.lines] == [
        "# 标题", "", "段落一", "", "段落二",
    ]
    assert doc.lines[0].block_type == BlockType.HEADING
    assert doc.lines[1].block_type == BlockType.BLANK
    assert doc.lines[3].block_type == BlockType.BLANK


def test_paste_external_markdown_keeps_multiple_consecutive_blank_lines():
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("a\n\n\nb")

    assert [line.raw for line in doc.lines] == ["a", "", "", "b"]


def test_paste_html_from_rich_editor_has_no_extra_blank_lines():
    html = "<h1>标题</h1><p>段落一</p><p>段落二</p>"
    md = html_to_markdown(html).rstrip("\n")
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste(md)

    assert [line.raw for line in doc.lines] == ["# 标题", "段落一", "段落二"]


def test_paste_vscode_line_div_html_preserves_blank_lines_from_source():
    html = (
        "<div># 标题</div><div><br></div>"
        "<div>段落一</div><div><br></div><div>段落二</div>"
    )
    md = html_to_markdown(html).rstrip("\n")
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste(md)

    assert [line.raw for line in doc.lines] == [
        "# 标题", "", "段落一", "", "段落二",
    ]


def test_paste_crlf_markdown_preserves_blank_lines():
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("# H\r\n\r\npara")

    assert [line.raw for line in doc.lines] == ["# H", "", "para"]
    assert all("\r" not in line.raw for line in doc.lines)


def test_paste_trailing_newline_line_clipboard_keeps_blank_lines():
    doc = Document(lines=[_para_line("A"), _para_line("B")])
    ctx, _calls = _make_ctx(doc, cursor_li=1, base=1)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("# H\n\npara\n")

    assert [line.raw for line in doc.lines] == ["A", "# H", "", "para", "B"]


def test_paste_no_blank_source_has_no_blank_lines():
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("# 标题\n段落一\n段落二")

    assert [line.raw for line in doc.lines] == ["# 标题", "段落一", "段落二"]
    assert all(line.block_type != BlockType.BLANK for line in doc.lines)

def test_paste_plain_preserves_native_blank_lines():
    """Ctrl+Shift+V 剥离语法标记，但不丢原生空行。"""
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste_plain = build_cursor(ctx)["handle_paste_plain"]

    handle_paste_plain("# 标题\n\n**粗体** 段落")

    assert [line.raw for line in doc.lines] == ["标题", "", "粗体 段落"]


def test_paste_plain_line_clipboard_keeps_blank_lines_and_marker():
    """整行剪贴板（末尾换行）纯文本粘贴：保留正文空行，标记不丢失也不多补。"""
    doc = Document(lines=[_para_line("A"), _para_line("B")])
    ctx, _calls = _make_ctx(doc, cursor_li=1, base=0)
    handle_paste_plain = build_cursor(ctx)["handle_paste_plain"]

    handle_paste_plain("# 标题\n\n段落\n")

    assert [line.raw for line in doc.lines] == ["A", "标题", "", "段落", "B"]


# ---------------- HTML→Markdown：引用 / 列表内嵌块不把前缀与正文拆开 ----------------
# 外部编辑器（Typora / Obsidian / 浏览器）复制渲染后的 Markdown 时，引用与列表项
# 常包着 <p> / <div>：转换结果必须是「> 正文」「- 项」，不能变成「>\n正文」「-\n项」。


def test_html_blockquote_paragraph_stays_on_quote_line():
    html = "<blockquote><p>引用内容</p></blockquote>"
    assert html_to_markdown(html) == "> 引用内容\n"


def test_html_blockquote_multiple_paragraphs_all_keep_quote_prefix():
    html = "<blockquote><p>引用一</p><p>引用二</p></blockquote>"
    assert html_to_markdown(html) == "> 引用一\n> 引用二\n"


def test_html_blockquote_blank_paragraph_keeps_quote_line():
    html = "<blockquote><p>a</p><p><br></p><p>b</p></blockquote>"
    assert html_to_markdown(html) == "> a\n>\n> b\n"


def test_html_blockquote_br_continuation_keeps_quote_prefix():
    assert html_to_markdown("<blockquote>a<br>b</blockquote>") == "> a\n> b\n"


def test_html_unordered_list_paragraph_stays_on_item_line():
    html = "<ul><li><p>项目一</p></li><li><p>项目二</p></li></ul>"
    assert html_to_markdown(html) == "- 项目一\n- 项目二\n"


def test_html_ordered_list_paragraph_stays_on_item_line():
    html = "<ol><li><p>第一</p></li><li><p>第二</p></li></ol>"
    assert html_to_markdown(html) == "1. 第一\n2. 第二\n"


def test_html_nested_list_paragraph_keeps_proper_indent():
    html = (
        "<ul><li><p>项目一</p>"
        "<ul><li><p>子项目</p></li></ul></li></ul>"
    )
    assert html_to_markdown(html) == "- 项目一\n  - 子项目\n"


def test_html_list_inside_blockquote_keeps_both_prefixes():
    html = (
        "<blockquote><ul><li><p>项一</p></li>"
        "<li><p>项二</p></li></ul></blockquote>"
    )
    assert html_to_markdown(html) == "> - 项一\n> - 项二\n"


def test_html_loose_list_second_paragraph_indents_under_item():
    html = "<ul><li><p>a</p><p>b</p></li></ul>"
    assert html_to_markdown(html) == "- a\n  b\n"


def test_vscode_div_markdown_source_quote_and_list_preserved_exactly():
    """VS Code 复制的 Markdown 源码（div 行）按原样保留字面 > / - 行结构。"""
    html = (
        "<div><span>&gt;</span><span> 引用内容</span></div>"
        "<div><span>&gt;</span></div>"
        "<div><span>&gt;</span><span> 第二行</span></div>"
        "<div><br></div>"
        "<div><span>-</span><span> 项目一</span></div>"
        "<div><span>-</span><span> 项目二</span></div>"
    )
    assert html_to_markdown(html) == (
        "> 引用内容\n>\n> 第二行\n\n- 项目一\n- 项目二\n"
    )


# ---------------- HTML→Markdown：外部内容的空行（空段落 / &nbsp; / 段尾 br）必须保留 ----------------
# 外部内容里的空行常常不是 <br>，而是空段落：Word 的 <p><o:p>&nbsp;</o:p></p>、
# 网页 / 富文本的空 <p></p> / <div></div> / 只包 nbsp 的块。


def test_html_word_nbsp_paragraph_preserves_blank_line():
    html = (
        "<p class=MsoNormal>第一行<o:p></o:p></p>"
        "<p class=MsoNormal><o:p>&nbsp;</o:p></p>"
        "<p class=MsoNormal>第二行<o:p></o:p></p>"
    )
    assert html_to_markdown(html) == "第一行\n\n第二行\n"


def test_html_empty_p_preserves_blank_line():
    assert html_to_markdown("<p>a</p><p></p><p>b</p>") == "a\n\nb\n"


def test_html_nbsp_only_p_preserves_blank_line():
    assert html_to_markdown("<p>a</p><p>&nbsp;</p><p>b</p>") == "a\n\nb\n"


def test_html_empty_div_preserves_blank_line():
    assert html_to_markdown("<div>a</div><div></div><div>b</div>") == "a\n\nb\n"


def test_html_nbsp_span_inside_div_preserves_blank_line():
    html = "<div>a</div><div><span>&nbsp;</span></div><div>b</div>"
    assert html_to_markdown(html) == "a\n\nb\n"


def test_html_zero_width_only_paragraph_preserves_blank_line():
    assert html_to_markdown("<p>a</p><p>\u200b</p><p>b</p>") == "a\n\nb\n"


def test_html_consecutive_empty_paragraphs_preserve_each_blank_line():
    assert html_to_markdown("<p>a</p><p></p><p></p><p>b</p>") == "a\n\n\nb\n"


def test_html_trailing_br_inside_paragraph_preserves_blank_line():
    """段尾 <br>（如 Shift+Enter 留下的空行）也要留下一空行。"""
    assert html_to_markdown("<p>a<br></p><p>b</p>") == "a\n\nb\n"


def test_html_double_trailing_br_keeps_two_blank_lines():
    assert html_to_markdown("<p>a<br><br></p><p>b</p>") == "a\n\n\nb\n"


def test_html_empty_p_inside_blockquote_keeps_quote_prefix():
    html = "<blockquote><p>a</p><p>&nbsp;</p><p>b</p></blockquote>"
    assert html_to_markdown(html) == "> a\n>\n> b\n"


def test_html_trailing_br_inside_blockquote_keeps_quote_prefix():
    html = "<blockquote><p>a<br></p><p>b</p></blockquote>"
    assert html_to_markdown(html) == "> a\n>\n> b\n"


def test_html_empty_list_item_does_not_swallow_next_item():
    assert html_to_markdown("<ul><li></li><li>b</li></ul>") == "- \n- b\n"


def test_html_unclosed_li_auto_closes_before_next_item():
    assert html_to_markdown("<ul><li>a<li>b</ul>") == "- a\n- b\n"


def test_html_adjacent_paragraphs_without_blank_still_no_extra_blank():
    """回归：块间只保证单换行，不凭空加空行。"""
    assert html_to_markdown("<p>a</p><p>b</p><p>c</p>") == "a\nb\nc\n"


def test_html_word_blank_paragraph_pasted_into_doc_keeps_blank_line():
    html = (
        "<p class=MsoNormal>第一段<o:p></o:p></p>"
        "<p class=MsoNormal><o:p>&nbsp;</o:p></p>"
        "<p class=MsoNormal>第二段<o:p></o:p></p>"
    )
    md = html_to_markdown(html).rstrip("\n")
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste(md)

    assert [line.raw for line in doc.lines] == ["第一段", "", "第二段"]
    assert doc.lines[1].block_type == BlockType.BLANK


def test_paste_rich_blockquote_and_list_html_creates_valid_blocks():
    html = (
        "<blockquote><p>引用一</p><p>引用二</p></blockquote>"
        "<ul><li><p>项目一</p></li><li><p>项目二</p></li></ul>"
    )
    md = html_to_markdown(html).rstrip("\n")
    doc = Document(lines=[_para_line("")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=0)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste(md)

    assert [line.raw for line in doc.lines] == [
        "> 引用一", "> 引用二", "- 项目一", "- 项目二",
    ]
    assert doc.lines[0].block_type == BlockType.QUOTE
    assert doc.lines[2].block_type == BlockType.LIST_UO
    assert all(line.raw not in (">", "-") for line in doc.lines)
