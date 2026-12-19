"""纯 Python 原生 Markdown 解析与 HTML 渲染测试（无第三方解析依赖）。

覆盖：
- 行内语法树 → Segment：强调嵌套 / 3 取模约束 / 扩展语法 / 行内代码 / 链接图片 /
  转义 / 换行 / 行内公式 / 空输入
- 纯 Python HTML 导出：标题（ATX / Setext）/ 段落 / 列表（紧凑 / 松散 / 嵌套 / 任务）/
  引用 / 代码块 / 表格对齐 / 脚注 / 引用式链接 / 原始 HTML 转义 / 危险 URL 拦截
- 依赖护栏：源码中不再出现 mistune 导入，pyproject 运行时依赖不再声明 mistune
"""

import ast
import os
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cs_markdown_editor.models.document import SegType
from cs_markdown_editor.parser import parse_inline, to_html

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ================ 依赖护栏 ================


def test_source_has_no_mistune_import():
    """src 下所有 Python 文件不得导入 mistune（完全原生实现）。"""
    offenders: list[str] = []
    for path in (PROJECT_ROOT / "src").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name.split(".")[0] == "mistune" for alias in node.names):
                    offenders.append(str(path))
            elif (
                isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "mistune"
            ):
                offenders.append(str(path))
    assert not offenders, f"仍存在 mistune 导入: {offenders}"


def test_pyproject_dependencies_exclude_mistune():
    """pyproject.toml 运行时依赖不再声明 mistune。"""
    data = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = data["project"]["dependencies"]
    assert not any(dep.split(">=")[0].split("==")[0].strip() == "mistune" for dep in deps)
    assert any(dep.startswith("cs-ui") for dep in deps)
    assert any(dep.startswith("watchdog") for dep in deps)


# ================ 行内解析 ================


def test_inline_empty_returns_single_text_segment():
    """空行返回单个空文本段，保证行可点击编辑。"""
    segs = parse_inline("")
    assert len(segs) == 1
    assert segs[0].seg_type == SegType.TEXT
    assert segs[0].raw == "" and segs[0].text == ""


def test_inline_emphasis_marks_order():
    """***x*** 的 marks 顺序为 (EMPHASIS, STRONG)，与 Typora 组合语义一致。"""
    segs = parse_inline("***x***")
    assert len(segs) == 1
    assert segs[0].seg_type == SegType.EMPHASIS
    assert segs[0].raw == "***x***"
    assert segs[0].text == "x"
    assert segs[0].marks == (SegType.EMPHASIS, SegType.STRONG)


def test_inline_triple_nested_marks():
    """==**~~三重~~**== 依次收集 HIGHLIGHT / STRONG / STRIKE 且 raw 完整。"""
    seg = parse_inline("==**~~三重~~**==")[0]
    assert seg.seg_type == SegType.HIGHLIGHT
    assert seg.raw == "==**~~三重~~**=="
    assert seg.text == "三重"
    assert seg.marks == (SegType.HIGHLIGHT, SegType.STRONG, SegType.STRIKE)


def test_inline_partial_inner_format_not_in_marks():
    """外层包裹只记录整段生效的 marks（*斜==体==* 仅含 EMPHASIS）。"""
    seg = parse_inline("*斜==体==*")[0]
    assert seg.seg_type == SegType.EMPHASIS
    assert seg.text == "斜体"
    assert seg.marks == (SegType.EMPHASIS,)
    assert "==" in seg.raw


def test_inline_extended_syntax():
    """删除线 / 高亮 / 上下标 / 行内代码分别映射到对应 SegType。"""
    segs = parse_inline("~~删~~==亮==H~2~O x^2^ `码`")
    types = [seg.seg_type for seg in segs]
    assert SegType.STRIKE in types
    assert SegType.HIGHLIGHT in types
    assert SegType.SUBSCRIPT in types
    assert SegType.SUPERSCRIPT in types
    assert SegType.CODESPAN in types


def test_inline_underscore_intraword_not_emphasis():
    """a_b_c 与 __a__b 不被误判为强调（CommonMark 邻接规则）。"""
    for raw in ("a_b_c", "__a__b", "a__b__", "一_二_三"):
        segs = parse_inline(raw)
        assert all(seg.seg_type == SegType.TEXT for seg in segs)
        assert "".join(seg.raw for seg in segs) == raw


def test_inline_chinese_around_emphasis():
    """中文紧邻强调标记仍能正确解析。"""
    segs = parse_inline("中文**加粗**中文")
    assert [s.seg_type for s in segs] == [SegType.TEXT, SegType.STRONG, SegType.TEXT]
    assert segs[1].text == "加粗"


def test_inline_emphasis_multiple_of_three_rule():
    """**加粗*内部*斜体** 外层保持加粗，内部星号不破坏外层。"""
    seg = parse_inline("**加粗*内部*斜体**")[0]
    assert seg.seg_type == SegType.STRONG
    assert seg.text == "加粗内部斜体"


def test_inline_codespan_exact_backtick_runs():
    """行内代码按反引号串长度精确配对。"""
    seg = parse_inline("``co`de``")[0]
    assert seg.seg_type == SegType.CODESPAN
    assert seg.text == "co`de"


def test_inline_code_whitespace_trim():
    """行内代码首尾各去一个空格（CommonMark 规则）。"""
    assert parse_inline("` a `")[0].text == "a"
    assert parse_inline("`  a  `")[0].text == " a "


def test_inline_links_and_images():
    """链接 / 图片保留 url 与展示文本，标题不进入 Segment.url。"""
    segs = parse_inline('[链接](https://flet.dev "T") ![图](a.png)')
    link = next(seg for seg in segs if seg.seg_type == SegType.LINK)
    image = next(seg for seg in segs if seg.seg_type == SegType.IMAGE)
    assert link.url == "https://flet.dev" and link.text == "链接"
    assert link.raw == "[链接](https://flet.dev)"
    assert image.url == "a.png" and image.text == "图"


def test_inline_autolinks():
    """<url> / <mail> 自动链接规范化为 LINK 段。"""
    segs = parse_inline("a <https://x.com> b <b@c.com>")
    links = [seg for seg in segs if seg.seg_type == SegType.LINK]
    assert len(links) == 2
    assert links[0].url == "https://x.com" and links[0].text == "https://x.com"
    assert links[1].url == "mailto:b@c.com" and links[1].text == "b@c.com"


def test_inline_escape_disables_syntax():
    """反斜杠转义后的标记按字面文本处理。"""
    segs = parse_inline(r"\*not em\*")
    assert all(seg.seg_type == SegType.TEXT for seg in segs)
    assert "".join(seg.raw for seg in segs) == "*not em*"


def test_inline_linebreaks():
    """普通换行与行尾双空格换行都产出换行文本段。"""
    for raw in ("line1\nline2", "a  \nb", "a\\\nb"):
        segs = parse_inline(raw)
        assert any(seg.seg_type == SegType.TEXT and seg.raw == "\n" for seg in segs)


def test_inline_math_split_from_text():
    """$...$ 从文本段中拆分为 INLINE_MATH 段。"""
    segs = parse_inline("a $E=mc^2$ b")
    assert [s.seg_type for s in segs] == [SegType.TEXT, SegType.INLINE_MATH, SegType.TEXT]
    assert segs[1].text == "E=mc^2"


def test_inline_edge_whitespace_and_unmatched_backticks():
    """首尾空白按既有语义剥离；未闭合的反引号串整体按字面文本保留。"""
    assert parse_inline("  a  ")[0].raw == "a"
    assert parse_inline("   ")[0].raw == "   "
    segs = parse_inline("``c`")
    assert len(segs) == 1 and segs[0].seg_type == SegType.TEXT
    assert segs[0].raw == "``c`"


def test_inline_raw_concatenation_roundtrip():
    """常规组合语法的 Segment.raw 拼接结果等于原文。"""
    for raw in (
        "**加粗**",
        "*斜体*",
        "~~删除线~~",
        "==高亮==",
        "`行内代码`",
        "[链接](https://flet.dev)",
        "![图片](assets/x.png)",
        "***加粗斜体***",
        "*斜==体==*",
        "**a** and *b*",
    ):
        segs = parse_inline(raw)
        assert "".join(seg.raw for seg in segs) == raw


# ================ HTML 渲染 ================


def test_html_basic_blocks():
    """标题与段落基础标签正确。"""
    html = to_html("# 标题\n\n**加粗** 和 *斜体*")
    assert html == "<h1>标题</h1>\n<p><strong>加粗</strong> 和 <em>斜体</em></p>\n"


def test_html_setext_heading_and_hr():
    """Setext 标题与分隔线优先级正确。"""
    assert to_html("text\n===") == "<h1>text</h1>\n"
    assert to_html("text\n---") == "<h2>text</h2>\n"
    assert to_html("---") == "<hr />\n"


def test_html_tight_and_nested_lists():
    """紧凑列表不包 <p>，嵌套列表结构正确。"""
    html = to_html("- a\n  - nested\n    - deep")
    assert html == (
        "<ul>\n<li>a<ul>\n<li>nested<ul>\n<li>deep</li>\n</ul>\n</li>\n</ul>\n</li>\n</ul>\n"
    )


def test_html_loose_list_paragraphs():
    """松散列表项内段落保留 <p>。"""
    html = to_html("- a\n\n- b")
    assert html == "<ul>\n<li><p>a</p>\n</li>\n<li><p>b</p>\n</li>\n</ul>\n"


def test_html_ordered_list_start():
    """非 1 起始的有序列表带 start 属性。"""
    html = to_html("5. five\n6. six")
    assert html.startswith('<ol start="5">\n<li>five</li>\n')


def test_html_task_list():
    """任务列表带复选框与任务类名。"""
    html = to_html("- [ ] todo\n- [x] done")
    assert 'class="task-list-item-checkbox" type="checkbox" disabled/>todo' in html
    assert 'class="task-list-item-checkbox" type="checkbox" disabled checked/>done' in html
    assert '<li class="task-list-item">' in html


def test_html_blockquote_nested():
    """嵌套引用递归渲染。"""
    html = to_html("> quote\n> > nested")
    assert html == (
        "<blockquote>\n<p>quote</p>\n<blockquote>\n<p>nested</p>\n</blockquote>\n</blockquote>\n"
    )


def test_html_fenced_code_language_and_escape():
    """围栏代码保留语言类名并转义 HTML 特殊字符。"""
    html = to_html("```python\nprint('<x>')\n```")
    assert html == ("<pre><code class=\"language-python\">print('&lt;x&gt;')\n</code></pre>\n")


def test_html_indented_code():
    """4 空格缩进代码块。"""
    assert to_html("    indented") == "<pre><code>indented</code></pre>\n"


def test_html_table_alignment():
    """表格输出对齐样式与表头 / 表体结构。"""
    html = to_html("| A | B | C |\n| :--- | :---: | ---: |\n| 1 | 2 | 3 |")
    assert '<th style="text-align:left">A</th>' in html
    assert '<th style="text-align:center">B</th>' in html
    assert '<td style="text-align:right">3</td>' in html
    assert html.startswith("<table>\n<thead>\n<tr>\n")


def test_html_inline_extensions():
    """行内扩展语法输出对应语义标签。"""
    html = to_html("==高亮== ~~删除~~ H~2~O x^2^")
    assert "<mark>高亮</mark> <del>删除</del> H<sub>2</sub>O x<sup>2</sup>" in html


def test_html_footnotes():
    """脚注引用与脚注区按首次引用顺序编号。"""
    html = to_html("a[^1]\n\n[^1]: note")
    assert '<sup class="footnote-ref" id="fnref-1"><a href="#fn-1">1</a></sup>' in html
    assert '<section class="footnotes">\n<ol>\n' in html
    assert '<li id="fn-1"><p>note<a href="#fnref-1" class="footnote">&#8617;</a></p></li>' in html


def test_html_reference_links():
    """引用式链接从定义行解析并保留标题。"""
    html = to_html('[x][ref]\n\n[ref]: http://e.com "T"')
    assert html == '<p><a href="http://e.com" title="T">x</a></p>\n'


def test_html_raw_html_is_escaped():
    """原始 HTML 按文本转义输出（与旧导出 escape=True 行为一致）。"""
    assert to_html("<div>raw</div>") == "<p>&lt;div&gt;raw&lt;/div&gt;</p>\n"


def test_html_unsafe_url_sanitized():
    """危险协议 URL 被替换为 #harmful-link。"""
    html = to_html("[x](javascript:alert(1))")
    assert 'href="#harmful-link"' in html


def test_html_autolinks_and_entities():
    """自动链接与实体 / 尖括号转义。"""
    html = to_html("a <https://x.com> b & <world>")
    assert '<a href="https://x.com">https://x.com</a>' in html
    assert "b &amp; &lt;world&gt;" in html


def test_html_image_alt_and_title():
    """图片输出 src / alt / title 属性。"""
    html = to_html('![alt](img.png "title")')
    assert html == '<p><img src="img.png" alt="alt" title="title" /></p>\n'


def test_html_empty_input():
    """空输入返回空串。"""
    assert to_html("") == ""


def test_html_sample_document_smoke():
    """内置示例文档能够完整导出并包含关键结构。"""
    from cs_markdown_editor.config.sample import SAMPLE_MD

    html = to_html(SAMPLE_MD)
    assert "<h1" in html and "<table>" in html
    assert '<code class="language-python">' in html
    assert "<mark>" in html and "footnotes" in html
    # 行内公式未被误当 HTML 标签破坏
    assert "$E=mc^2$" in html
