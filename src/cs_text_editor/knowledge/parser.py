"""知识库语法解析器：从 Markdown 文本提取 Wiki 链接、内容嵌入与内联标签（纯函数，无数据库依赖）。

支持语法（与 Obsidian 通用格式保持一致，不引入私有扩展）：

- Wiki 链接：``[[笔记名]]``、``[[笔记名#标题]]``、``[[笔记名#^区块]]``、
  ``[[笔记名|显示别名]]``（竖线左侧为链接目标、右侧为显示别名，即 Obsidian 约定）；
  同时兼容不写 ``#`` 的 ``[[笔记名^区块]]``。
- 内容嵌入：``![[笔记名]]``、``![[笔记名#标题]]``、``![[笔记名#^区块]]``。
- 内联标签：``#标签``、``#父标签/子标签``（纯数字如 ``#2026`` 不算标签）。

解析准确性优先：解析前先把「非正文区域」整段屏蔽（字符替换为空格、换行保留，
因此行号始终对应原文），以下区域内的语法标记一律不解析：

- YAML frontmatter（文首 ``---`` … ``---`` / ``...``）；
- 围栏代码块（``` ``` ``` / ``~~~``，含 4 空格缩进的代码块）；
- 行内代码（成对等长反引号，可跨行，遇空行终止）；
- 注释：HTML ``<!-- … -->`` 与 Obsidian ``%% … %%``（均可跨行）；
- 反斜杠转义（``\\[[``、``\\#`` 等不解析）。

注意：屏蔽只作用于「语法解析」；全文检索索引用的是完整原文，代码块 / 注释 / 行内代码里的
文字依然可以被搜索到（见 ``index_manager``）。
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

__all__ = [
    "Heading",
    "ParsedNote",
    "TagRef",
    "WikiEmbed",
    "WikiLink",
    "decode_text",
    "extract_headings",
    "parse_note",
]


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class WikiLink:
    """一条 ``[[...]]`` 双向链接。"""

    target: str
    line: int
    heading: str | None = None
    block: str | None = None
    alias: str | None = None


@dataclass(frozen=True, slots=True)
class WikiEmbed:
    """一条 ``![[...]]`` 内容嵌入。"""

    target: str
    line: int
    heading: str | None = None
    block: str | None = None
    alias: str | None = None


@dataclass(frozen=True, slots=True)
class TagRef:
    """一个 ``#标签`` 内联标签出现。"""

    name: str
    line: int


@dataclass(frozen=True, slots=True)
class Heading:
    """笔记标题（ATX 语法 ``# 标题``，已排除代码块 / frontmatter 内的伪标题）。"""

    level: int
    text: str
    line: int


@dataclass(frozen=True, slots=True)
class ParsedNote:
    """一篇笔记的解析结果（元组不可变，可直接落库/缓存）。"""

    links: tuple[WikiLink, ...] = ()
    embeds: tuple[WikiEmbed, ...] = ()
    tags: tuple[TagRef, ...] = ()
    #: 首个一级标题文本；没有一级标题则为 None
    title: str | None = None


# --------------------------------------------------------------------------- #
# 正则与常量
# --------------------------------------------------------------------------- #
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_LIST_ITEM_RE = re.compile(r"^([ \t]*)(?:[-*+]|\d{1,9}[.)])[ \t]+")
_ATX_H1_RE = re.compile(r"^ {0,3}#[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_ATX_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_WIKI_RE = re.compile(r"(!?)\[\[([^\[\]\n]+)\]\]")
_TAG_RE = re.compile(r"(?<![\w/#&])#([\w\-/]+)", re.UNICODE)
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][^<>\n]*>")
_MD_LINK_DEST_RE = re.compile(r"\]\([^()\n]*\)")
_BLOCK_SUFFIX_RE = re.compile(r"^(?P<target>.+?)\^(?P<block>[A-Za-z0-9_-]+)$")


# --------------------------------------------------------------------------- #
# 文本解码
# --------------------------------------------------------------------------- #
def decode_text(data: bytes) -> str:
    """按 UTF-8(BOM) → UTF-8 → GB18030 顺序解码笔记字节，全部失败时用替换字符兜底。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# 块级屏蔽：frontmatter / 代码块
# --------------------------------------------------------------------------- #
def _blank(line: str) -> str:
    """返回与 ``line`` 等长的全空格串（不含换行，保持行列偏移）。"""
    return " " * len(line)


def _indent_width(line: str) -> int:
    """行首缩进宽度（制表符按 4 个空格计）。"""
    expanded = line.replace("\t", "    ")
    return len(expanded) - len(expanded.lstrip(" "))


def _is_blank_line(line: str) -> bool:
    return not line.strip()


def _is_list_continuation(last_nonblank: str, indent: int) -> bool:
    """缩进行是否是上方列表项的延续（列表延续不算缩进代码块）。"""
    match = _LIST_ITEM_RE.match(last_nonblank)
    if match is None:
        return False
    base = _indent_width(match.group(1))
    return base < indent


def _mask_block_regions(lines: list[str]) -> tuple[list[str], str | None]:
    """屏蔽 frontmatter / 围栏代码块 / 缩进代码块；返回 (等长遮蔽行列表, 首个 H1 标题)。"""
    masked = list(lines)
    title: str | None = None
    total = len(lines)

    start = 0
    # YAML frontmatter：仅当首行是 --- 且存在闭合行时屏蔽
    if total and lines[0].lstrip("\ufeff").strip() == "---":
        for index in range(1, total):
            if lines[index].strip() in ("---", "..."):
                for k in range(index + 1):
                    masked[k] = _blank(lines[k])
                start = index + 1
                break

    fence_char = ""
    fence_len = 0
    prev_blank = True
    in_indent_code = False
    last_nonblank = ""

    for i in range(start, total):
        line = lines[i]

        # 围栏代码块内部：整行屏蔽，等待闭合围栏（同字符、长度不短于开启围栏）
        if fence_char:
            masked[i] = _blank(line)
            stripped = line.lstrip(" ")
            if len(line) - len(stripped) <= 3:
                run = len(stripped) - len(stripped.lstrip(fence_char))
                if run >= fence_len and stripped[run:].strip() == "":
                    fence_char = ""
                    fence_len = 0
            prev_blank = False
            continue

        opening = _FENCE_OPEN_RE.match(line)
        if opening is not None:
            marker, info = opening.group(1), opening.group(2)
            # CommonMark：反引号围栏的 info string 不能含反引号
            if not (marker[0] == "`" and "`" in info):
                fence_char = marker[0]
                fence_len = len(marker)
                masked[i] = _blank(line)
                prev_blank = False
                continue

        if _is_blank_line(line):
            prev_blank = True
            continue

        indent = _indent_width(line)
        if (
            indent >= 4
            and (prev_blank or in_indent_code)
            and not _is_list_continuation(last_nonblank, indent)
        ):
            masked[i] = _blank(line)
            in_indent_code = True
            prev_blank = False
            continue

        in_indent_code = False
        prev_blank = False
        last_nonblank = line

        if title is None:
            heading = _ATX_H1_RE.match(line)
            if heading is not None and heading.group(1).strip():
                title = heading.group(1).strip()

    return masked, title


# --------------------------------------------------------------------------- #
# 行内屏蔽：行内代码 / 注释 / 转义
# --------------------------------------------------------------------------- #
def _blank_line_ahead(text: str, pos: int) -> bool:
    """判断 ``pos`` 起到下一个换行（或文末）是否全为空白，即是否为空行。"""
    k = pos
    length = len(text)
    while k < length and text[k] in " \t":
        k += 1
    return k >= length or text[k] == "\n"


def _mask_inline(text: str) -> str:
    """屏蔽行内代码、HTML 注释、Obsidian ``%%`` 注释与反斜杠转义（长度/换行保持不变）。"""
    chars = list(text)
    length = len(chars)

    def blank(start: int, end: int) -> None:
        for k in range(start, end):
            if chars[k] != "\n":
                chars[k] = " "

    i = 0
    while i < length:
        ch = text[i]

        # 反斜杠转义：\X 两字符都不参与语法解析
        if ch == "\\" and i + 1 < length and text[i + 1] != "\n":
            blank(i, i + 2)
            i += 2
            continue

        # 行内代码：等长反引号配对；可跨行，但遇到空行（段落边界）即终止搜索
        if ch == "`":
            j = i
            while j < length and text[j] == "`":
                j += 1
            run = j - i
            k = j
            closing_end = -1
            while k < length:
                if text[k] == "\n" and _blank_line_ahead(text, k + 1):
                    break
                if text[k] == "`":
                    m = k
                    while m < length and text[m] == "`":
                        m += 1
                    if m - k == run:
                        closing_end = m
                        break
                    k = m
                    continue
                k += 1
            if closing_end != -1:
                blank(i, closing_end)
                i = closing_end
            else:
                i = j
            continue

        # HTML 注释：<!-- … -->（未闭合则屏蔽到文末）
        if text.startswith("<!--", i):
            end = text.find("-->", i + 4)
            stop = length if end == -1 else end + 3
            blank(i, stop)
            i = stop
            continue

        # Obsidian 注释：%% … %%（未闭合则屏蔽到文末）
        if text.startswith("%%", i):
            end = text.find("%%", i + 2)
            stop = length if end == -1 else end + 2
            blank(i, stop)
            i = stop
            continue

        i += 1

    return "".join(chars)


def _blank_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """把若干字符区间替换为空格（保留换行）。"""
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for k in range(start, end):
            if chars[k] != "\n":
                chars[k] = " "
    return "".join(chars)


# --------------------------------------------------------------------------- #
# 链接 / 嵌入 / 标签语法
# --------------------------------------------------------------------------- #
def _parse_link_inner(inner: str) -> tuple[str, str | None, str | None, str | None] | None:
    """解析 ``[[...]]`` 内部文本 → ``(target, heading, block, alias)``；无效返回 None。

    约定：``target|alias`` 中竖线左侧是目标、右侧是显示别名（Obsidian 格式）。
    目标后接 ``#标题`` 为标题链接；``#^区块``（或兼容写法 ``^区块``）为区块引用。
    仅指向本文标题的 ``[[#标题]]`` 没有目标笔记，不产生链接记录。
    """
    inner = inner.strip()
    if not inner:
        return None

    alias: str | None = None
    if "|" in inner:
        inner, alias_part = inner.split("|", 1)
        inner = inner.strip()
        alias = alias_part.strip() or None
    if not inner:
        return None

    heading: str | None = None
    block: str | None = None
    if "#" in inner:
        target, rest = inner.split("#", 1)
        target = target.strip()
        rest = rest.strip()
        if rest.startswith("^"):
            block = rest[1:].strip() or None
        elif rest:
            heading = rest
    else:
        suffix = _BLOCK_SUFFIX_RE.match(inner)
        if suffix is not None:
            target = suffix.group("target").strip()
            block = suffix.group("block").strip()
        else:
            target = inner.strip()

    if not target:
        return None
    return target, heading, block, alias


def _clean_tag(raw: str) -> str | None:
    """校验并规范化标签名；不合法的标签返回 None。

    规则对齐 Obsidian：允许字母/数字/下划线/连字符/斜杠（斜杠表达层级），
    去掉尾部斜杠；拒绝空段（``#a//b``）、纯数字（``#2026``）、无字母数字（``#-``）。
    """
    name = raw.strip("/")
    if not name:
        return None
    parts = name.split("/")
    if any(not part for part in parts):
        return None
    if not any(ch.isalnum() for ch in name):
        return None
    if all(ch.isdigit() or ch == "/" for ch in name):
        return None
    return name


def _line_starts(text: str) -> list[int]:
    """每行起始字符偏移（第 0 项恒为 0）。"""
    starts = [0]
    index = text.find("\n")
    while index != -1:
        starts.append(index + 1)
        index = text.find("\n", index + 1)
    return starts


def _line_of(starts: list[int], pos: int) -> int:
    """字符偏移 → 1 起始行号。"""
    return bisect_right(starts, pos)


# --------------------------------------------------------------------------- #
# 公共入口
# --------------------------------------------------------------------------- #
def parse_note(text: str) -> ParsedNote:
    """解析一篇 Markdown 笔记，返回链接、嵌入、内联标签与首个 H1 标题。

    行号均为 1 起始，且与原文行号一一对应（屏蔽区域保留换行）。
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized.startswith("\ufeff"):
        normalized = normalized[1:]
    lines = normalized.split("\n")
    masked_lines, title = _mask_block_regions(lines)
    cleaned = _mask_inline("\n".join(masked_lines))
    starts = _line_starts(cleaned)

    links: list[WikiLink] = []
    embeds: list[WikiEmbed] = []
    wiki_spans: list[tuple[int, int]] = []

    for match in _WIKI_RE.finditer(cleaned):
        parsed = _parse_link_inner(match.group(2))
        if parsed is None:
            continue
        target, heading, block, alias = parsed
        line = _line_of(starts, match.start())
        if match.group(1) == "!":
            embeds.append(
                WikiEmbed(target=target, line=line, heading=heading, block=block, alias=alias)
            )
        else:
            links.append(
                WikiLink(target=target, line=line, heading=heading, block=block, alias=alias)
            )
        wiki_spans.append((match.start(), match.end()))

    # 标签扫描前先抹掉 Wiki 链接（其 #标题 / ^区块 不是标签）、HTML 标签属性与 Markdown 链接地址
    tag_source = _blank_spans(cleaned, wiki_spans)
    tag_source = _HTML_TAG_RE.sub(lambda m: " " * len(m.group(0)), tag_source)
    tag_source = _MD_LINK_DEST_RE.sub(lambda m: " " * len(m.group(0)), tag_source)

    tags: list[TagRef] = []
    for match in _TAG_RE.finditer(tag_source):
        name = _clean_tag(match.group(1))
        if name is None:
            continue
        tags.append(TagRef(name=name, line=_line_of(starts, match.start())))

    return ParsedNote(
        links=tuple(links),
        embeds=tuple(embeds),
        tags=tuple(tags),
        title=title,
    )


def extract_headings(text: str) -> tuple[Heading, ...]:
    """提取正文中的全部 ATX 标题（按行序返回，已排除代码块 / frontmatter 里的伪标题）。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized.startswith("\ufeff"):
        normalized = normalized[1:]
    masked_lines, _title = _mask_block_regions(normalized.split("\n"))
    headings: list[Heading] = []
    for index, line in enumerate(masked_lines, start=1):
        match = _ATX_HEADING_RE.match(line)
        if match is None:
            continue
        heading_text = match.group(2).strip()
        if heading_text:
            headings.append(Heading(level=len(match.group(1)), text=heading_text, line=index))
    return tuple(headings)
