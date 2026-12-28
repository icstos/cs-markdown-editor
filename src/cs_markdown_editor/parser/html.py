"""纯 Python Markdown → HTML 渲染器（仅标准库，无第三方依赖）。

依赖项：
- 标准库 re / html / urllib.parse
- parser._inline（行内语法树解析、URL / 标签规范化）
- utils.table_helpers（表格分隔行判定）

对外接口：
- markdown_to_html(text: str) -> str：Markdown 文本转 HTML 片段（导出使用）

设计要点：
- 块级解析按「围栏代码 → 标题 → 分隔线 → 引用 → 表格 → 列表 → 段落」的
  声明式规则顺序逐行扫描；行内解析统一复用 `parser._inline` 的语法树，
  与编辑器内的行内解析语义完全一致（不再有两套语法实现）。
- 支持与编辑器一致的扩展语法：删除线、高亮、上下标、任务列表、表格、
  脚注、引用式链接、自动链接；HTML `<img src alt width height>` 标签按标准图片输出。
- 与旧导出行为保持兼容：转义原始 HTML（`escape=True`）、危险协议 URL
  替换为 `#harmful-link`、完整保留代码块语言类名与表格对齐样式。
"""

from __future__ import annotations

import html
import re
from urllib.parse import unquote

from cs_markdown_editor.callout import callout_label, parse_callout_header
from cs_markdown_editor.html_image import HtmlImageSpec, parse_html_image
from cs_markdown_editor.parser._inline import (
    InlineEnv,
    InlineToken,
    parse_inline_destination,
    parse_inline_tokens,
    unescape_md,
    unikey,
)
from cs_markdown_editor.parser.options import MarkdownExtensions, active_extensions
from cs_markdown_editor.text_align import resolve_align_states
from cs_markdown_editor.utils.table_helpers import is_table_separator

# ---- 块级正则 ----

_BLANK_RE = re.compile(r"^[ \t]*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*(.*?)$")
_ATX_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?)|[ \t]*)$")
_ATX_TRAILING_RE = re.compile(r"(?:^|[ \t]+)#+[ \t]*$")
_SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_THEMATIC_RE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_BLOCKQUOTE_RE = re.compile(r"^ {0,3}> ?(.*)$")
_LIST_ITEM_RE = re.compile(r"^([ \t]*)([-+*]|\d{1,9}[.)])(?:([ \t]+)(.*)|[ \t]*)$")
_TASK_RE = re.compile(r"^\[([ xX])\]\s+(.*)$")
_FOOTNOTE_DEF_RE = re.compile(r"^ {0,4}\[\^((?:\\.|[^\\\[\]\s]){1,500})\]:[ \t]*(.*)$")
_REF_LINK_DEF_RE = re.compile(r"^ {0,3}\[((?:\\.|[^\\\[\]]){1,999})\]:[ \t]*(.+)$")
_CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")
_ALIGN_CELL_RE = re.compile(r"^ *:?-+:? *$")
_STRIP_TAGS_RE = re.compile(r"(<!--.*?-->|<[^>]*>)")
_IMAGE_ALT_RE = re.compile(r"<img\b[^>]*\balt=(?:\"([^\"]*)\"|'([^']*)')[^>]*>")
_ATTR_NAME_RE = re.compile(r"^[A-Za-z_:][A-Za-z0-9_.:-]*$")

_SAFE_PROTOCOLS = (
    "http:",
    "https:",
    "mailto:",
    "tel:",
    "ftp:",
    "ftps:",
    "irc:",
    "ircs:",
)
_GOOD_DATA_PROTOCOLS = (
    "data:image/gif;",
    "data:image/png;",
    "data:image/jpeg;",
    "data:image/webp;",
)
_TRIM_CHARS = " \r\n\t\f"

# 行内节点类型 → HTML 标签（包裹类）
_WRAP_TAGS: dict[str, str] = {
    "strong": "strong",
    "emphasis": "em",
    "strikethrough": "del",
    "mark": "mark",
    "superscript": "sup",
    "subscript": "sub",
}


# ---- 转义 / URL 安全 ----


def _escape_text(text: str) -> str:
    """HTML 文本转义（`& < > "`）。"""
    if "&" in text:
        text = text.replace("&", "&amp;")
    if "<" in text:
        text = text.replace("<", "&lt;")
    if ">" in text:
        text = text.replace(">", "&gt;")
    if '"' in text:
        text = text.replace('"', "&quot;")
    return text


def _escape_attr(value: str) -> str:
    """HTML 属性值转义（先展开字符引用再统一转义，避免双重转义）。"""
    return _escape_text(_unescape_entities(value))


def _unescape_entities(text: str) -> str:
    """展开常见 HTML 字符引用（用于属性值归一化）。"""
    if "&" not in text:
        return text
    return html.unescape(text)


def _sanitize_url(url: str) -> str:
    """过滤危险协议（javascript:/data: 等），返回可输出的 URL。"""
    normalized = url
    for _ in range(3):
        decoded = unquote(normalized)
        if decoded == normalized:
            break
        normalized = decoded
    lowered = normalized.lower().lstrip()
    if lowered.startswith(_SAFE_PROTOCOLS) or lowered.startswith(_GOOD_DATA_PROTOCOLS):
        return url
    if lowered.startswith(("/", "#", "?")):
        return url
    if ":" not in lowered.split("/", 1)[0]:
        return url
    return "#harmful-link"


def _striptags(text: str) -> str:
    """去除 HTML 标签（图片保留 alt 文本），用于 img alt 与脚注。"""
    text = _IMAGE_ALT_RE.sub(lambda m: m.group(1) or m.group(2) or "", text)
    return _STRIP_TAGS_RE.sub("", text)


def _render_attrs(attrs: dict[str, str | None]) -> str:
    """渲染 HTML 属性串（None 值跳过，非法属性名忽略）。"""
    parts: list[str] = []
    for name, value in attrs.items():
        if value is None or not _ATTR_NAME_RE.fullmatch(name):
            continue
        parts.append(f' {name}="{_escape_attr(value)}"')
    return "".join(parts)


def _render_html_image(spec: HtmlImageSpec) -> str:
    """把解析后的 HTML 图片标签规范化为安全的 ``<img … />`` 输出。"""
    attrs = _render_attrs(
        {
            "src": _sanitize_url(spec.src),
            "alt": spec.alt,
            "width": str(spec.width) if spec.width is not None else None,
            "height": str(spec.height) if spec.height is not None else None,
        }
    )
    return f"<img{attrs} />"


# ---- 行内语法树 → HTML ----


def _render_token(token: InlineToken, extensions: MarkdownExtensions | None = None) -> str:
    """递归渲染单个行内语法树节点为 HTML。"""
    kind = token.kind
    if kind == "text":
        return _escape_text(token.raw)
    if kind == "softbreak":
        return "\n"
    if kind == "linebreak":
        return "<br />\n"
    if kind in _WRAP_TAGS:
        inner = "".join(_render_token(child, extensions) for child in token.children)
        tag = _WRAP_TAGS[kind]
        return f"<{tag}>{inner}</{tag}>"
    if kind == "codespan":
        return f"<code>{_escape_text(token.raw)}</code>"
    if kind == "inline_html":
        spec = parse_html_image(token.raw)
        if spec is not None:
            return _render_html_image(spec)
        return _escape_text(token.raw)
    if kind == "link":
        attrs = _render_attrs({"href": _sanitize_url(token.url), "title": token.title or None})
        inner = "".join(_render_token(child, extensions) for child in token.children)
        return f"<a{attrs}>{inner}</a>"
    if kind == "image":
        rendered = "".join(_render_token(child, extensions) for child in token.children)
        alt = _striptags(rendered)
        attrs = _render_attrs(
            {
                "src": _sanitize_url(token.url),
                "alt": alt,
                "title": token.title or None,
            }
        )
        return f"<img{attrs} />"
    if kind == "footnote_ref":
        index = str(token.index)
        return (
            f'<sup class="footnote-ref" id="fnref-{index}"><a href="#fn-{index}">{index}</a></sup>'
        )
    inner = "".join(
        _render_token(child, extensions) for child in token.children
    ) or _escape_text(token.raw)
    return inner


def _render_inline(
    text: str, env: InlineEnv, extensions: MarkdownExtensions | None = None
) -> str:
    """渲染一段行内 Markdown 文本（扩展语法开关透传给解析器）。"""
    tokens = parse_inline_tokens(text, env, extensions=extensions)
    return "".join(_render_token(token, extensions) for token in tokens)


# ---- 行辅助 ----


def _is_blank(line: str) -> bool:
    """是否为空行（仅含空白字符）。"""
    return _BLANK_RE.match(line) is not None


def _leading_columns(line: str) -> int:
    """行首缩进的列宽（tab 按 4 列对齐展开）。"""
    column = 0
    for char in line:
        if char == " ":
            column += 1
        elif char == "\t":
            column += 4 - column % 4
        else:
            break
    return column


def _indent_width(prefix: str) -> int:
    """缩进前缀的列宽。"""
    column = 0
    for char in prefix:
        if char == " ":
            column += 1
        elif char == "	":
            column += 4 - column % 4
        else:
            break
    return column


def _strip_columns(line: str, columns: int) -> str:
    """从行首剥离指定列宽的缩进（tab 按 4 列展开）。"""
    column = 0
    index = 0
    while index < len(line) and column < columns:
        char = line[index]
        if char == " ":
            column += 1
        elif char == "\t":
            column += 4 - column % 4
        else:
            break
        index += 1
    if column < columns:
        return ""
    extra = " " * (column - columns)
    return extra + line[index:]


def _split_table_cells(line: str) -> list[str]:
    """拆分表格行单元格（考虑转义竖线，去掉首尾竖线）。"""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [cell.strip() for cell in _CELL_SPLIT_RE.split(text)]


def _parse_align(cell: str) -> str | None:
    """分隔行单元格 → 对齐方式（left / center / right / None）。"""
    text = cell.strip()
    if not _ALIGN_CELL_RE.match(text):
        return None
    left = text.startswith(":")
    right = text.endswith(":")
    if left and right:
        return "center"
    if left:
        return "left"
    if right:
        return "right"
    return None


def _is_list_item_start(line: str) -> bool:
    """是否列表项起始行（缩进不超过 3 列）。"""
    match = _LIST_ITEM_RE.match(line)
    return match is not None and _indent_width(match.group(1)) <= 3


def _is_block_start(line: str) -> bool:
    """能中断段落的块级起始行判定。"""
    if _ATX_HEADING_RE.match(line):
        return True
    if _FENCE_RE.match(line):
        return True
    if _THEMATIC_RE.match(line):
        return True
    if _BLOCKQUOTE_RE.match(line):
        return True
    return _is_list_item_start(line)


# ---- 定义行抽取（引用式链接 / 脚注） ----


def _parse_ref_definition(rest: str) -> tuple[str, str | None] | None:
    """解析引用式链接定义体 `[label]: rest` 中的 (URL, 标题)。"""
    pseudo = "(" + rest.strip() + ")"
    parsed = parse_inline_destination(pseudo, 1)
    if parsed is None or parsed[2] != len(pseudo):
        return None
    return parsed[0], parsed[1]


def _extract_definitions(lines: list[str]) -> tuple[list[str], InlineEnv]:
    """预扫描顶层定义行：抽取并移除引用式链接与脚注定义（跳过围栏代码）。"""
    env = InlineEnv()
    kept: list[str] = []
    index = 0
    total = len(lines)
    while index < total:
        line = lines[index]
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            fence = fence_match.group(1)
            char = fence[0]
            close_re = re.compile(
                r"^ {0,3}" + re.escape(char) + "{" + str(len(fence)) + r",}[ \t]*$"
            )
            kept.append(line)
            index += 1
            while index < total:
                kept.append(lines[index])
                if close_re.match(lines[index]):
                    index += 1
                    break
                index += 1
            continue

        footnote_match = _FOOTNOTE_DEF_RE.match(line)
        if footnote_match:
            key = unikey(footnote_match.group(1))
            body_lines = [footnote_match.group(2)]
            index += 1
            while index < total and _leading_columns(lines[index]) >= 4:
                body_lines.append(_strip_columns(lines[index], 4))
                index += 1
            if key not in env.ref_footnotes:
                env.ref_footnotes[key] = "\n".join(body_lines).strip()
            kept.append("")
            continue

        ref_match = _REF_LINK_DEF_RE.match(line)
        if ref_match and not ref_match.group(1).startswith("^"):
            parsed = _parse_ref_definition(ref_match.group(2))
            if parsed is not None:
                key = unikey(ref_match.group(1))
                if key not in env.ref_links:
                    env.ref_links[key] = parsed
                kept.append("")
                index += 1
                continue

        kept.append(line)
        index += 1
    return kept, env


# ---- 块级渲染器 ----


class _HtmlRenderer:
    """按块扫描 Markdown 行并产出 HTML 片段。"""

    __slots__ = ("env", "extensions")

    def __init__(
        self, env: InlineEnv, extensions: MarkdownExtensions | None = None
    ) -> None:
        self.env = env
        self.extensions = extensions

    def inline(self, text: str) -> str:
        """渲染行内 Markdown。"""
        return _render_inline(text, self.env, self.extensions)

    def render_blocks(self, lines: list[str], tight: bool = False) -> str:
        """渲染一组块级行（tight=True 时段落不包裹 `<p>`，用于紧凑列表项）。

        块级文本对齐容器（``<div align="…">`` / ``</div>``）在这里输出标准
        HTML ``<div align="…">`` 包裹内部块；嵌套按标准 div 标签层级，
        内层 align 覆盖外层继承。
        """
        out: list[str] = []
        index = 0
        total = len(lines)
        ext = active_extensions() if self.extensions is None else self.extensions
        align_states = resolve_align_states(lines, enabled=bool(ext.text_align))
        while index < total:
            line = lines[index]
            state = align_states[index]
            if state.role == "open":
                out.append(f'<div align="{state.align}">\n')
                index += 1
                continue
            if state.role == "close":
                out.append("</div>\n")
                index += 1
                continue
            if _is_blank(line):
                index += 1
                continue

            fence = _render_fence_block(lines, index)
            if fence is not None:
                html_block, index = fence
                out.append(html_block)
                continue

            if _leading_columns(line) >= 4:
                html_block, index = self._render_indented_code(lines, index)
                out.append(html_block)
                continue

            heading = _ATX_HEADING_RE.match(line)
            if heading is not None:
                level = len(heading.group(1))
                text = (heading.group(2) or "").strip()
                text = _ATX_TRAILING_RE.sub("", text).strip()
                out.append(f"<h{level}>{self.inline(text)}</h{level}>\n")
                index += 1
                continue

            if _THEMATIC_RE.match(line):
                out.append("<hr />\n")
                index += 1
                continue

            if _BLOCKQUOTE_RE.match(line):
                html_block, index = self._render_blockquote(lines, index, align_states)
                out.append(html_block)
                continue

            if self._is_table_start(lines, index):
                html_block, index = self._render_table(lines, index)
                out.append(html_block)
                continue

            if _is_list_item_start(line):
                html_block, index = self._render_list(lines, index, align_states)
                out.append(html_block)
                continue

            paragraph_lines = [line]
            index += 1
            while index < total:
                nxt = lines[index]
                if (
                    _is_blank(nxt)
                    or align_states[index].role
                    or _SETEXT_RE.match(nxt)
                    or _is_block_start(nxt)
                ):
                    break
                paragraph_lines.append(nxt)
                index += 1

            if index < total:
                setext = _SETEXT_RE.match(lines[index])
                if setext is not None:
                    level = 1 if setext.group(1)[0] == "=" else 2
                    text = "\n".join(paragraph_lines).strip(_TRIM_CHARS)
                    out.append(f"<h{level}>{self.inline(text)}</h{level}>\n")
                    index += 1
                    continue

            text = "\n".join(paragraph_lines).strip(_TRIM_CHARS)
            inline_html = self.inline(text)
            out.append(inline_html if tight else f"<p>{inline_html}</p>\n")
        return "".join(out)

    def render(self, lines: list[str]) -> str:
        """渲染整篇文档，并追加脚注区（按首次引用顺序）。"""
        body = self.render_blocks(lines)
        if not self.env.footnotes:
            return body
        items: list[str] = []
        for order, key in enumerate(self.env.footnotes, start=1):
            note = self.env.ref_footnotes.get(key, "")
            note_html = self.render_blocks(note.split("\n")).rstrip()
            backlink = f'<a href="#fnref-{order}" class="footnote">&#8617;</a>'
            if note_html.endswith("</p>"):
                note_html = note_html[:-4] + backlink + "</p>"
            else:
                note_html = note_html + "\n" + backlink
            items.append(f'<li id="fn-{order}">{note_html}</li>\n')
        return body + '<section class="footnotes">\n<ol>\n' + "".join(items) + "</ol>\n</section>\n"

    # ---- 各类块 ----

    def _render_indented_code(self, lines: list[str], start: int) -> tuple[str, int]:
        """4 空格缩进代码块。"""
        code_lines: list[str] = []
        index = start
        total = len(lines)
        while index < total and (_leading_columns(lines[index]) >= 4 or _is_blank(lines[index])):
            if _is_blank(lines[index]):
                code_lines.append("")
            else:
                code_lines.append(_strip_columns(lines[index], 4))
            index += 1
        while code_lines and code_lines[-1] == "":
            code_lines.pop()
        code = "\n".join(code_lines)
        return f"<pre><code>{_escape_text(code)}</code></pre>\n", index

    def _render_blockquote(
        self, lines: list[str], start: int, align_states=None
    ) -> tuple[str, int]:
        """引用块：剥离 `>` 前缀后递归渲染，支持惰性续行。

        ``align_states`` 中标记为对齐容器标签行的行不能被当作引用惰性续行吞掉。
        """
        quote_lines: list[str] = []
        index = start
        total = len(lines)
        while index < total:
            if (
                align_states is not None
                and index < len(align_states)
                and align_states[index].role
            ):
                break
            match = _BLOCKQUOTE_RE.match(lines[index])
            if match is not None:
                quote_lines.append(match.group(1))
                index += 1
                continue
            if _is_blank(lines[index]):
                break
            if quote_lines and quote_lines[-1].strip() and not _is_block_start(lines[index]):
                quote_lines.append(lines[index])
                index += 1
                continue
            break
        ext = active_extensions() if self.extensions is None else self.extensions
        header = (
            parse_callout_header(quote_lines[0])
            if (getattr(ext, "callout", True) and quote_lines)
            else None
        )
        if header is not None:
            # GitHub 风格提示卡：标准 markdown-alert DOM 结构（类名与 GitHub 一致），
            # 标题为自定义标题（支持行内 Markdown）或类型默认标题。
            title = header.title or callout_label(header.kind)
            body_lines = quote_lines[1:]
            body_html = self.render_blocks(body_lines, tight=False) if body_lines else ""
            classes = f"markdown-alert markdown-alert-{header.kind}"
            if header.folded:
                classes += " markdown-alert-folded"
            attrs = f' data-callout="{header.kind}"'
            if header.folded:
                attrs += ' data-collapsed="true"'
            return (
                f'<div class="{classes}"{attrs}>\n'
                f'<p class="markdown-alert-title">{self.inline(title)}</p>\n'
                f"{body_html}</div>\n",
                index,
            )
        inner = self.render_blocks(quote_lines, tight=False)
        return f"<blockquote>\n{inner}</blockquote>\n", index

    def _is_table_start(self, lines: list[str], index: int) -> bool:
        """当前行是否为表格表头（下一行为合法分隔行且列数一致）。"""
        if index + 1 >= len(lines):
            return False
        header_line = lines[index]
        if _is_blank(header_line) or "|" not in header_line:
            return False
        separator = lines[index + 1]
        if _is_blank(separator) or "|" not in separator:
            return False
        if not is_table_separator(separator):
            sep_cells = _split_table_cells(separator)
            if not sep_cells or not all(_ALIGN_CELL_RE.match(cell) for cell in sep_cells):
                return False
        return len(_split_table_cells(header_line)) == len(_split_table_cells(separator))

    def _render_table(self, lines: list[str], start: int) -> tuple[str, int]:
        """渲染带对齐样式的 GFM 表格。"""
        header_cells = _split_table_cells(lines[start])
        aligns = [_parse_align(cell) for cell in _split_table_cells(lines[start + 1])]
        index = start + 2
        total = len(lines)
        rows: list[list[str]] = []
        while index < total:
            row_line = lines[index]
            if _is_blank(row_line) or ("|" not in row_line):
                break
            cells = _split_table_cells(row_line)
            if len(cells) != len(aligns):
                break
            rows.append(cells)
            index += 1

        def cell_html(tag: str, text: str, align: str | None) -> str:
            style = f' style="text-align:{align}"' if align else ""
            return f"  <{tag}{style}>{self.inline(text.strip())}</{tag}>\n"

        header_html = "".join(
            cell_html("th", text, aligns[col]) for col, text in enumerate(header_cells)
        )
        body_html = ""
        if rows:
            body_html = (
                "<tbody>\n"
                + "".join(
                    "<tr>\n"
                    + "".join(cell_html("td", text, aligns[col]) for col, text in enumerate(row))
                    + "</tr>\n"
                    for row in rows
                )
                + "</tbody>\n"
            )
        else:
            body_html = "<tbody>\n</tbody>\n"
        table_html = (
            "<table>\n<thead>\n<tr>\n"
            + header_html
            + "</tr>\n</thead>\n"
            + body_html
            + "</table>\n"
        )
        return table_html, index

    def _render_list(
        self, lines: list[str], start: int, align_states=None
    ) -> tuple[str, int]:
        """渲染有序 / 无序列表（含嵌套、松散段落、任务列表）。

        ``align_states`` 中对齐容器标签行必须终止列表（不能作为列表项续行吞掉）。
        """
        first = _LIST_ITEM_RE.match(lines[start])
        assert first is not None
        ordered = first.group(2)[0].isdigit()
        marker_char = first.group(2)[-1] if ordered else first.group(2)
        start_number = int(first.group(2)[:-1]) if ordered else 1

        items: list[list[str]] = []
        loose = False
        index = start
        total = len(lines)
        while index < total:
            if (
                align_states is not None
                and index < len(align_states)
                and align_states[index].role
            ):
                break
            match = _LIST_ITEM_RE.match(lines[index])
            if match is None:
                break
            indent = _indent_width(match.group(1))
            marker = match.group(2)
            if indent > 3:
                break
            if ordered != marker[0].isdigit():
                break
            if (marker[-1] if ordered else marker) != marker_char:
                break

            spaces = match.group(3) or ""
            content = match.group(4) or ""
            if spaces:
                content_indent = indent + len(marker) + max(1, min(len(spaces), 4))
                if len(spaces) > 4:
                    content = spaces[4:] + content
            else:
                content_indent = indent + len(marker) + 1

            item_lines = [content]
            index += 1
            had_blank = False
            pending_blank = False
            while index < total:
                if (
                    align_states is not None
                    and index < len(align_states)
                    and align_states[index].role
                ):
                    break
                raw_line = lines[index]
                if _is_blank(raw_line):
                    item_lines.append("")
                    pending_blank = True
                    index += 1
                    continue
                if _leading_columns(raw_line) >= content_indent:
                    if pending_blank:
                        had_blank = True
                        pending_blank = False
                    item_lines.append(_strip_columns(raw_line, content_indent))
                    index += 1
                    continue
                nested = _LIST_ITEM_RE.match(raw_line)
                if nested is not None:
                    nested_indent = _indent_width(nested.group(1))
                    if nested_indent <= indent:
                        nested_marker = nested.group(2)
                        same_style = nested_marker[0].isdigit() == ordered and (
                            (nested_marker[-1] if ordered else nested_marker) == marker_char
                        )
                        if pending_blank and same_style:
                            had_blank = True
                        break
                    if pending_blank:
                        had_blank = True
                        pending_blank = False
                    item_lines.append(raw_line)
                    index += 1
                    continue
                if pending_blank or _is_block_start(raw_line):
                    break
                item_lines.append(raw_line)
                index += 1

            if had_blank:
                loose = True
            while item_lines and _is_blank(item_lines[-1]):
                item_lines.pop()
            items.append(item_lines)

        rendered_items: list[str] = []
        for item_lines in items:
            checked: bool | None = None
            if item_lines:
                task = _TASK_RE.match(item_lines[0])
                if task is not None:
                    checked = task.group(1).lower() == "x"
                    item_lines = [task.group(2), *item_lines[1:]]
            inner = self.render_blocks(item_lines, tight=not loose)
            if checked is not None:
                checkbox = '<input class="task-list-item-checkbox" type="checkbox" disabled'
                checkbox += " checked/>" if checked else "/>"
                if inner.startswith("<p>"):
                    inner = "<p>" + checkbox + inner[3:]
                else:
                    inner = checkbox + inner
                rendered_items.append(f'<li class="task-list-item">{inner}</li>\n')
            else:
                rendered_items.append(f"<li>{inner}</li>\n")

        if ordered:
            start_attr = f' start="{start_number}"' if start_number != 1 else ""
            return (
                f"<ol{start_attr}>\n" + "".join(rendered_items) + "</ol>\n",
                index,
            )
        return "<ul>\n" + "".join(rendered_items) + "</ul>\n", index


def _render_fence_block(lines: list[str], index: int) -> tuple[str, int] | None:
    """若当前行是围栏代码起始行，返回 (HTML 片段, 下一行索引)。"""
    match = _FENCE_RE.match(lines[index])
    if match is None:
        return None
    fence = match.group(1)
    info = match.group(2).strip()
    if fence[0] == "`" and "`" in info:
        return None
    char = fence[0]
    close_re = re.compile(r"^ {0,3}" + re.escape(char) + "{" + str(len(fence)) + r",}[ \t]*$")
    code_lines: list[str] = []
    cursor = index + 1
    total = len(lines)
    while cursor < total and not close_re.match(lines[cursor]):
        code_lines.append(lines[cursor])
        cursor += 1
    if cursor < total:
        cursor += 1
    code = "\n".join(code_lines)
    if code_lines:
        code += "\n"
    lang = info.split(None, 1)[0] if info else ""
    if lang:
        lang = _escape_attr(unescape_md(lang))
        attrs = _render_attrs({"class": f"language-{lang}"})
    else:
        attrs = ""
    html_block = f"<pre><code{attrs}>{_escape_text(code)}</code></pre>\n"
    return html_block, cursor


def markdown_to_html(
    text: str, *, extensions: MarkdownExtensions | None = None
) -> str:
    """把 Markdown 文本渲染为 HTML 片段（用于导出回退路径）。

    `extensions` 为 None 时读取当前生效的扩展语法配置（与编辑器解析一致）。
    """
    if not text:
        return ""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines, env = _extract_definitions(lines)
    return _HtmlRenderer(env, extensions).render(lines)
