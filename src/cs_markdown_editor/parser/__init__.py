"""Markdown 与文档状态之间的双向转换（parser 包）。

子模块按职责分层（依赖方向为包内单向 DAG）：
- _engine：块级正则 + 行内包裹器表（叶子，无包内依赖）
- _inline：纯 Python 行内语法树解析器（无第三方依赖）← 标准库
- inline：行内解析（parse_inline）← _engine + _inline
- html：纯 Python Markdown → HTML 渲染器 ← _inline + utils.table_helpers
- block：块级解析（parse_markdown）← _engine + inline + utils.table_helpers
- plain：纯文本 / 源码装载（parse_plain_text：整篇一个代码块）← models
- options：扩展语法开关（MarkdownExtensions / 设置映射 / 生效配置）← 标准库
- reparse：行重解析（reparse_line / reparse_line_atomic / reparse_document / staging_reparse）← _engine + block
- serialize：序列化（serialize / to_html）← block + html
- selection：选区操作（compute/delete/apply/match/extract_outward_text）← reparse + utils.segment_helpers

对外接口（保持 `import cs_markdown_editor.parser; parser.xxx` 与 `from cs_markdown_editor.parser import xxx` 兼容）：
- parse_markdown(text, *, extensions=None) -> Document
- parse_plain_text(text, lang="") -> Document：纯文本 / 源码 → 整篇一个代码块
- reparse_line(line, new_raw=None, *, extensions=None)
- reparse_line_atomic(line, new_raw, *, notify=True, extensions=None)
- reparse_document(document, *, extensions=None) -> int
- staging_reparse(line, new_raw, *, extensions=None) / segment_raw(segments)
- serialize(doc) / to_html(text, *, extensions=None)
- MarkdownExtensions / DEFAULT_EXTENSIONS / EXTENSION_SETTING_KEYS /
  extensions_from_settings(settings) / active_extensions() /
  set_active_extensions(extensions) / extensions_signature(extensions=None)
- compute_markdown_from_selections / match_text_to_selections / compute_markdown_from_text
- apply_inline_format_to_selections / delete_selections
- extract_outward_text(lines, a_li, a_off, b_li, b_off)
- parse_inline(content)

设计要点：
- 解析与 HTML 渲染全部由标准库实现（parser._inline / parser.html），
  零第三方依赖；编辑器行内解析与导出渲染共用同一套行内语法树。
- __init__.py 是唯一导入全部子模块的入口，避免调用方直接导入子模块
  产生循环依赖风险。
"""

from cs_markdown_editor.parser.block import parse_markdown
from cs_markdown_editor.parser.inline import parse_inline
from cs_markdown_editor.parser.options import (
    DEFAULT_EXTENSIONS,
    EXTENSION_SETTING_KEYS,
    MarkdownExtensions,
    active_extensions,
    extensions_from_settings,
    extensions_signature,
    set_active_extensions,
)
from cs_markdown_editor.parser.plain import parse_plain_text
from cs_markdown_editor.parser.reparse import (
    reparse_document,
    reparse_line,
    reparse_line_atomic,
    segment_raw,
    staging_reparse,
)
from cs_markdown_editor.parser.selection import (
    apply_inline_format_to_selections,
    compute_markdown_from_selections,
    compute_markdown_from_text,
    delete_selections,
    extract_outward_text,
    match_text_to_selections,
)
from cs_markdown_editor.parser.serialize import serialize, strip_markdown, to_html

__all__ = [
    "DEFAULT_EXTENSIONS",
    "EXTENSION_SETTING_KEYS",
    "MarkdownExtensions",
    "active_extensions",
    "apply_inline_format_to_selections",
    "compute_markdown_from_selections",
    "compute_markdown_from_text",
    "delete_selections",
    "extensions_from_settings",
    "extensions_signature",
    "extract_outward_text",
    "match_text_to_selections",
    "parse_inline",
    "parse_markdown",
    "parse_plain_text",
    "reparse_document",
    "reparse_line",
    "reparse_line_atomic",
    "segment_raw",
    "serialize",
    "set_active_extensions",
    "staging_reparse",
    "strip_markdown",
    "to_html",
]
