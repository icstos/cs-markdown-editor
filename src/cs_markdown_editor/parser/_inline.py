"""纯 Python 行内 Markdown 解析器（仅标准库，无第三方依赖）。

依赖项：
- 标准库 re / string / html / urllib.parse / dataclasses

对外接口：
- InlineToken：行内语法树节点（统一供 Segment 转换与 HTML 渲染复用）
- InlineEnv：引用式链接 / 脚注解析环境
- parse_inline_tokens(src, env=None, *, extensions=None) -> list[InlineToken]
- escape_url / unescape_md / unikey：URL 与标签规范化工具

设计要点：
- **声明式规则表**：`_RULES` 用一张有序 `(规则名, 正则)` 表描述全部行内语法；
  扫描循环只按表匹配，新增语法只需加一行规则 + 一个处理器。
- **复用单条主正则**：所有规则合并为一个带命名组的正则一次扫描，避免逐规则
  `finditer` 的重复扫描，普通文本行只做一次 C 层搜索。
- **CommonMark 风格强调匹配**：`*` / `_` 先作为文本扫描，扫描完再按
  「分隔符栈 + 左右邻接判断 + 3 取模规则」统一配对，天然支持
  `***加粗斜体***`、`**a*b**`、中文相邻等组合语义。
- **纯函数**：除 `InlineEnv` 记录脚注引用顺序外无全局可变状态；显式传入
  `extensions` 时同一输入 + 同一配置恒产出同一棵语法树，可缓存、可复算、可单测。
  省略时读取 `parser.options.active_extensions()`（应用层从 settings 同步）。
"""

from __future__ import annotations

import html
import re
import string
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Final
from urllib.parse import quote

from cs_markdown_editor.parser.options import (
    MarkdownExtensions,
    active_extensions,
)
from cs_markdown_editor.text_align import alignment_for_markers

if TYPE_CHECKING:
    from re import Match

# ---- 基础常量 ----

_PUNCTUATION: Final = string.punctuation
_PREVENT_BACKSLASH: Final = r"(?<!\\)(?:\\\\)*"
_MAX_NESTED_LEVEL: Final = 20
_MAX_LABEL_LENGTH: Final = 999
_WHITESPACE: Final = " \t\n\r\f\v"

#: 通用文本 / 实体边界（用于判断 `&` 与字符引用的分界，避免误合并）
_CHARREF_PREFIX: Final = re.compile(r"(#[0-9]{1,7};|#[xX][0-9a-fA-F]+;|[^\t\n\f <&#;]{1,32};)")
_CHARREF_FULL: Final = re.compile(r"&(#[0-9]{1,7};|#[xX][0-9a-fA-F]+;|[^\t\n\f <&#;]{1,32};)")
_ESCAPE_CHAR_RE: Final = re.compile(r"\\([" + re.escape(_PUNCTUATION) + r"])")
_BACKTICK_RUN_RE: Final = re.compile(r"`+")


# ---- 行内语法树节点 ----


@dataclass(slots=True)
class InlineToken:
    """行内语法树节点。

    kind 取值：
    - 文本：`text`（raw 为原文片段，emphasis 标记是否参与 `*`/`_` 配对）
    - 换行：`softbreak` / `linebreak`
    - 包裹：`strong`/`emphasis`/`strikethrough`/`mark`/`superscript`/`subscript`
    - 叶子：`codespan`（raw=展示代码内容；markup=原始源码片段，含反引号围栏与
      首尾填充空白）、`inline_html`（raw=原始标签）
    - 链接：`link` / `image`（children=文字节点，url/title 为地址与标题）
    - 脚注引用：`footnote_ref`（raw=脚注键，index=从 1 开始的编号）
    """

    kind: str
    raw: str = ""
    children: list[InlineToken] = field(default_factory=list)
    url: str = ""
    title: str = ""
    index: int = 0
    emphasis: bool = True
    depth: int = 0
    autolink: bool = False
    #: 原始源码片段（codespan）：行内代码的围栏与填充空白必须原样保留到 Segment.raw，
    #: 才能保证 `"".join(seg.raw) == line.raw`（光标偏移 / 哈希映射的单一坐标系）。
    markup: str = ""
    #: 文本对齐节点：对齐方式（left / right / center / justify）与原始开闭标记。
    align: str = ""
    open_marker: str = ""
    close_marker: str = ""


@dataclass(slots=True)
class InlineEnv:
    """HTML 导出时的文档级解析环境（引用式链接 + 脚注定义与引用顺序）。"""

    #: 规范化标签 → (已转义的 URL, 标题或 None)
    ref_links: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    #: 规范化脚注键 → 脚注正文 Markdown
    ref_footnotes: dict[str, str] = field(default_factory=dict)
    #: 按首次引用顺序记录的脚注键
    footnotes: list[str] = field(default_factory=list)
    #: 规范化脚注键 → 1 起始编号
    footnote_indexes: dict[str, int] = field(default_factory=dict)


# ---- 文本 / URL 工具 ----


def unescape_md(text: str) -> str:
    """展开 Markdown 反斜杠转义（`\\*` → `*`）。"""
    if "\\" not in text:
        return text
    return _ESCAPE_CHAR_RE.sub(r"\1", text)


def _unescape_entities(text: str) -> str:
    """展开 CommonMark 风格的字符引用（要求带分号）。"""
    if "&" not in text:
        return text
    return _CHARREF_FULL.sub(lambda m: html.unescape(m.group(0)), text)


def escape_url(url: str) -> str:
    """规范化链接地址：展开字符引用后按 URL 规则百分号编码。"""
    safe = ":/?#@!$&()*+,;=%"
    return quote(_unescape_entities(url), safe=safe)


def unikey(label: str) -> str:
    """规范化引用标签 / 脚注键：折叠空白并转大写。"""
    return " ".join(label.split()).strip().upper()


def _is_entity_boundary(left: str, right: str) -> bool:
    """判断相邻两段文本是否应断在字符引用中间（`&` + `amp;`）。"""
    return left.endswith("&") and _CHARREF_PREFIX.match(right) is not None


# ---- 行内规则表（声明式） ----

_AUTO_EMAIL = (
    r"<[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9]"
    r"(?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*>"
)
_HTML_TAGNAME = r"[A-Za-z][A-Za-z0-9-]*"
_HTML_ATTRIBUTES = (
    r"(?:\s+[A-Za-z_:][A-Za-z0-9_.:-]*"
    r"(?:\s*=\s*(?:[^ !\"'=<>`]+|'[^']*?'|\"[^\"]*?\"))?)*"
)
_INLINE_HTML_TAG_RE = re.compile(r"<" + _HTML_TAGNAME + _HTML_ATTRIBUTES + r"\s*/?>")
_INLINE_HTML_CLOSE_RE = re.compile(r"</" + _HTML_TAGNAME + r"\s*>")
_HTML_DECL_START_RE = re.compile(r"<![A-Z]+[ \t\n\r\f]")

_SUPERSCRIPT_PATTERN = r"\^(?:" + _PREVENT_BACKSLASH + r"\\\^|\S|\\ )+?\^"
_SUBSCRIPT_PATTERN = r"~(?:" + _PREVENT_BACKSLASH + r"\\~|\S|\\ )+?~"
_FOOTNOTE_PATTERN = r"\[\^(?:[^\\\[\]\s]|\\.){1,500}\]"

#: 有序规则表：(规则名, 正则片段)。顺序即优先级，全部使用非捕获组。
_RULES: Final[tuple[tuple[str, str], ...]] = (
    ("escape", r"(?:\\[" + re.escape(_PUNCTUATION) + r"])+"),
    # 文本对齐标记：开头 :< / :>，结尾 <: / >:（成对出现且内容非空才成语法）
    ("align_open", r":[<>]"),
    ("align_close", r"[<>]:"),
    ("codespan", r"`+"),
    ("emphasis", r"[*_]+"),
    ("strikethrough", r"~~(?=[^\s~])"),
    ("mark", r"==(?=[^\s=])"),
    ("footnote", _FOOTNOTE_PATTERN),
    ("link", r"!?\["),
    ("link_close", r"\]+"),
    ("auto_link", r"<[A-Za-z][A-Za-z0-9.+-]{1,31}:[^<>\x00-\x20]*>"),
    ("auto_email", _AUTO_EMAIL),
    ("inline_html", r"<(?:/?[A-Za-z]|!|\?)"),
    ("superscript", _SUPERSCRIPT_PATTERN),
    ("subscript", _SUBSCRIPT_PATTERN),
    ("linebreak", r"(?:\\| {2,})\n\s*"),
    ("softbreak", r" *\n\s*"),
)
#: 扩展语法字段 → 受其开关控制的规则名（关闭时该规则不编译进主正则）。
_EXTENSION_RULES: Final[dict[str, tuple[str, ...]]] = {
    "superscript": ("superscript",),
    "subscript": ("subscript",),
    "text_align": ("align_open", "align_close"),
}


@lru_cache(maxsize=8)
def _compiled_master_re(
    superscript: bool, subscript: bool, text_align: bool = True
) -> re.Pattern[str]:
    """按扩展语法配置编译主扫描正则（8 种组合各编译一次并缓存）。

    关闭的规则直接从 alternation 中剔除：对应字符落回普通文本路径，
    行为与“语法不存在”完全一致，且不增加每次解析的分支判断。
    """
    disabled: set[str] = set()
    if not superscript:
        disabled.update(_EXTENSION_RULES["superscript"])
    if not subscript:
        disabled.update(_EXTENSION_RULES["subscript"])
    if not text_align:
        disabled.update(_EXTENSION_RULES["text_align"])
    return re.compile(
        "|".join(
            f"(?P<{name}>{pattern})" for name, pattern in _RULES if name not in disabled
        ),
        re.MULTILINE,
    )


#: 默认配置（全部开启）下的主正则——保持模块级常量供外部/测试直接引用。
_MASTER_RE: Final = _compiled_master_re(True, True, True)


# ---- 强调匹配的辅助结构 ----


@dataclass(slots=True)
class _Slot:
    """链表槽位：支持在 O(1) 内把强调标记之间的节点折叠成一个包裹节点。"""

    token: InlineToken
    prev: _Slot | None = None
    next: _Slot | None = None


@dataclass(slots=True)
class _Delimiter:
    """一个 `*` / `_` 分隔符串（可同时具备开 / 闭条件）。"""

    slot: _Slot
    marker: str
    length: int
    orig_length: int
    can_open: bool
    can_close: bool
    active: bool = True


@dataclass(slots=True)
class _Bracket:
    """`[` / `![` 打开括号的栈帧，用于闭合时回退为普通文本。"""

    start: int
    token_index: int
    image: bool
    previous_link: _Bracket | None
    active: bool = True
    nested: bool = False
    child_depth: int = 0


# ---- 强调后处理（CommonMark 分隔符配对） ----


def _is_punctuation(char: str) -> bool:
    """行内强调语义下的标点判定：非空白且非字母数字。"""
    return not char.isspace() and not char.isalnum()


def _can_open_emphasis(text: str, start: int, size: int, marker: str) -> bool:
    """判定标记串能否作为强调起始（左右邻接规则）。"""
    previous = text[start - 1] if start > 0 else "\n"
    next_char = text[start + size] if start + size < len(text) else "\n"
    if marker == "_" and previous.isalnum() and next_char.isalnum():
        return False
    if next_char.isspace():
        return False
    return not (
        _is_punctuation(next_char) and not previous.isspace() and not _is_punctuation(previous)
    )


def _can_close_emphasis(text: str, start: int, size: int, marker: str) -> bool:
    """判定标记串能否作为强调结束（左右邻接规则）。"""
    previous = text[start - 1] if start > 0 else "\n"
    next_char = text[start + size] if start + size < len(text) else "\n"
    if marker == "_" and previous.isalnum() and next_char.isalnum():
        return False
    if previous.isspace():
        return False
    return not (
        _is_punctuation(previous) and not next_char.isspace() and not _is_punctuation(next_char)
    )


def _can_match_emphasis(opener: _Delimiter, closer: _Delimiter) -> bool:
    """CommonMark 的「3 取模」匹配约束：避免 `*a*b*` 被错误配对。"""
    if opener.can_close or closer.can_open:
        open_len = opener.orig_length
        close_len = closer.orig_length
        return (open_len + close_len) % 3 != 0 or (open_len % 3 == 0 and close_len % 3 == 0)
    return True


def _has_emphasis_content(children: list[InlineToken]) -> bool:
    """包裹内容不能为空（至少有一个非空节点）。"""
    return any(child.kind != "text" or child.raw for child in children)


def _coalesce_text(tokens: list[InlineToken]) -> list[InlineToken]:
    """合并相邻且强调开关一致、非字符引用边界的文本节点。"""
    result: list[InlineToken] = []
    chunks: list[str] = []
    enabled = True

    def flush() -> None:
        if chunks:
            raw = "".join(chunks)
            result.append(InlineToken("text", raw=raw, emphasis=enabled))
            chunks.clear()

    for token in tokens:
        if token.kind != "text":
            flush()
            result.append(token)
            continue
        if token.emphasis != enabled or (chunks and _is_entity_boundary(chunks[-1], token.raw)):
            flush()
        enabled = token.emphasis
        chunks.append(token.raw)
    flush()
    return result


def _contains_emphasis_marker(tokens: list[InlineToken]) -> bool:
    """是否存在需要做 `*` / `_` 配对的文本标记。"""
    return any(
        token.kind == "text" and token.emphasis and ("*" in token.raw or "_" in token.raw)
        for token in tokens
    )


def _split_emphasis_parts(
    tokens: list[InlineToken],
) -> tuple[_Slot | None, list[_Delimiter]]:
    """把文本节点拆成普通文本 / 标记串，构建链表与分隔符表。"""
    source = "".join(token.raw if token.kind == "text" else "\ufffc" for token in tokens)
    head: _Slot | None = None
    tail: _Slot | None = None
    delimiters: list[_Delimiter] = []
    source_pos = 0

    def append_slot(node_token: InlineToken) -> _Slot:
        nonlocal head, tail
        slot = _Slot(node_token)
        if tail is None:
            head = slot
        else:
            tail.next = slot
            slot.prev = tail
        tail = slot
        return slot

    for token in tokens:
        raw = token.raw if token.kind == "text" else ""
        if token.kind != "text" or not token.emphasis or ("*" not in raw and "_" not in raw):
            append_slot(token)
            source_pos += len(raw) if token.kind == "text" else 1
            continue

        pos = 0
        while pos < len(raw):
            char = raw[pos]
            if char not in "*_":
                end = pos
                while end < len(raw) and raw[end] not in "*_":
                    end += 1
                append_slot(InlineToken("text", raw=raw[pos:end]))
                pos = end
                continue
            end = pos
            while end < len(raw) and raw[end] == char:
                end += 1
            run = raw[pos:end]
            absolute = source_pos + pos
            slot = append_slot(InlineToken("text", raw=run))
            can_open = _can_open_emphasis(source, absolute, len(run), char)
            can_close = _can_close_emphasis(source, absolute, len(run), char)
            if can_open or can_close:
                delimiters.append(_Delimiter(slot, char, len(run), len(run), can_open, can_close))
            pos = end
        source_pos += len(raw)
    return head, delimiters


def _find_emphasis_opener(delimiters: list[_Delimiter], closer_pos: int) -> int | None:
    """从 closer 往左找最近的可用 opener。"""
    closer = delimiters[closer_pos]
    for opener_pos in range(closer_pos - 1, -1, -1):
        opener = delimiters[opener_pos]
        if (
            opener.active
            and opener.marker == closer.marker
            and opener.can_open
            and opener.length > 0
            and _can_match_emphasis(opener, closer)
        ):
            return opener_pos
    return None


def _collect_children(opener: _Delimiter, closer: _Delimiter) -> list[InlineToken]:
    """取出 opener 与 closer 之间的节点（不修改链表）。"""
    children: list[InlineToken] = []
    slot = opener.slot.next
    while slot is not None and slot is not closer.slot:
        children.append(slot.token)
        slot = slot.next
    return children


def _splice_wrapped(
    opener: _Delimiter,
    closer: _Delimiter,
    wrapper: InlineToken,
    head: _Slot | None,
) -> _Slot | None:
    """把 opener 与 closer 之间的链表片段替换为 wrapper 节点，返回新的链表头。

    opener / closer 若还有剩余标记字符则保留为文本节点，否则从链表移除。
    """
    before = opener.slot.prev
    after = closer.slot.next
    sequence: list[_Slot] = []
    if opener.slot.token.raw:
        sequence.append(opener.slot)
    sequence.append(_Slot(wrapper))
    if closer.slot.token.raw:
        sequence.append(closer.slot)

    previous = before
    for slot in sequence:
        slot.prev = previous
        if previous is None:
            head = slot
        else:
            previous.next = slot
        previous = slot
    previous.next = after
    if after is not None:
        after.prev = previous
    return head


def _apply_delimiters(
    head: _Slot | None,
    delimiters: list[_Delimiter],
    max_depth: int,
) -> _Slot | None:
    """按 CommonMark 规则配对 `*` / `_` 并折叠为 strong / emphasis 节点。"""
    closer_pos = 0
    while closer_pos < len(delimiters):
        closer = delimiters[closer_pos]
        if not closer.active or not closer.can_close or closer.length == 0:
            closer_pos += 1
            continue
        opener_pos = _find_emphasis_opener(delimiters, closer_pos)
        if opener_pos is None:
            closer_pos += 1
            continue
        opener = delimiters[opener_pos]
        use_length = 2 if opener.length >= 2 and closer.length >= 2 else 1
        children = _collect_children(opener, closer)
        if not _has_emphasis_content(children):
            closer_pos += 1
            continue
        depth = 1 + max((child.depth for child in children), default=0)
        if depth > max_depth:
            closer_pos += 1
            continue

        # 剪掉已消费的标记字符并构造包裹节点
        opener.slot.token.raw = opener.slot.token.raw[:-use_length]
        closer.slot.token.raw = closer.slot.token.raw[use_length:]
        opener.length -= use_length
        closer.length -= use_length
        kind = "strong" if use_length == 2 else "emphasis"
        wrapper = InlineToken(kind, children=children, depth=depth)
        head = _splice_wrapped(opener, closer, wrapper, head)
        for index in range(opener_pos + 1, closer_pos):
            delimiters[index].active = False

        if opener.length == 0:
            opener.active = False
            opener.can_open = False
        if closer.length == 0:
            closer.active = False
            closer.can_close = False
            closer_pos += 1
        # closer 仍有余量时留在原位继续与更早的 opener 配对
    return head


def _merge_text_tokens(tokens: list[InlineToken]) -> list[InlineToken]:
    """合并相邻文本节点（字符引用边界处断开）。"""
    result: list[InlineToken] = []
    chunks: list[str] = []
    for token in tokens:
        if token.kind == "text":
            if not token.raw:
                continue
            if chunks and _is_entity_boundary(chunks[-1], token.raw):
                result.append(InlineToken("text", raw="".join(chunks)))
                chunks = []
            chunks.append(token.raw)
            continue
        if chunks:
            result.append(InlineToken("text", raw="".join(chunks)))
            chunks = []
        result.append(token)
    if chunks:
        result.append(InlineToken("text", raw="".join(chunks)))
    return result


def _finalize_emphasis(tokens: list[InlineToken], depth: int = 0) -> list[InlineToken]:
    """对一次扫描产出的行内节点做文本合并与强调配对。"""
    if len(tokens) > 1:
        tokens = _coalesce_text(tokens)
    if not _contains_emphasis_marker(tokens):
        return tokens
    head, delimiters = _split_emphasis_parts(tokens)
    head = _apply_delimiters(head, delimiters, _MAX_NESTED_LEVEL)
    merged: list[InlineToken] = []
    slot = head
    while slot is not None:
        merged.append(slot.token)
        slot = slot.next
    return _merge_text_tokens(merged)


# ---- 链接解析辅助 ----


def _skip_ascii_whitespace(src: str, pos: int, max_pos: int | None = None) -> int:
    """跳过 ASCII 空白字符。"""
    limit = len(src) if max_pos is None else max_pos
    while pos < limit and src[pos] in _WHITESPACE:
        pos += 1
    return pos


def _skip_link_start_whitespace(src: str, pos: int) -> int:
    """跳过链接地址前允许的空格与前导换行。"""
    while pos < len(src) and src[pos] in " \t":
        pos += 1
    if pos < len(src) and src[pos] in "\n\r":
        if src[pos] == "\r" and pos + 1 < len(src) and src[pos + 1] == "\n":
            pos += 2
        else:
            pos += 1
        while pos < len(src) and src[pos] in " \t":
            pos += 1
    return pos


def _parse_angle_href(src: str, pos: int) -> tuple[str, int] | None:
    """解析 `<...>` 形式的链接地址，返回 (原文地址, 结束位置)。"""
    start = pos + 1
    cursor = start
    while cursor < len(src):
        char = src[cursor]
        if char == ">":
            return src[start:cursor], cursor + 1
        if char == "\\" and cursor + 1 < len(src) and src[cursor + 1] in _PUNCTUATION:
            cursor += 2
            continue
        if char in "<\n\r\x00":
            return None
        cursor += 1
    return None


def _parse_link_title(src: str, start_pos: int, max_pos: int) -> tuple[str, int] | None:
    """解析链接标题（`"..."` / `'...'` / `(...)`），要求前面有空白。"""
    pos = start_pos
    if pos >= max_pos or src[pos] not in _WHITESPACE:
        return None
    pos = _skip_ascii_whitespace(src, pos, max_pos)
    if pos >= max_pos:
        return None
    opener = src[pos]
    closer = {"'": "'", '"': '"', "(": ")"}.get(opener)
    if closer is None:
        return None
    pos += 1
    title_chars: list[str] = []
    while pos < max_pos:
        char = src[pos]
        if char == "\x00" or (opener == "(" and char == "("):
            return None
        if char == "\\" and pos + 1 < max_pos and src[pos + 1] in _PUNCTUATION:
            title_chars.append(src[pos : pos + 2])
            pos += 2
            continue
        if char == closer:
            return unescape_md("".join(title_chars)), pos + 1
        title_chars.append(char)
        pos += 1
    return None


def parse_inline_destination(src: str, pos: int) -> tuple[str, str | None, int] | None:
    """解析 `(href "title")` 括号内部，返回 (规范化 URL, 标题或 None, 结束位置)。

    `pos` 指向 `(` 之后的首字符；失败返回 None。
    """
    cursor = _skip_link_start_whitespace(src, pos)
    if cursor >= len(src):
        return None
    if src[cursor] == "<":
        angle = _parse_angle_href(src, cursor)
        if angle is None:
            return None
        href, href_pos = angle
    else:
        start = cursor
        level = 0
        while cursor < len(src):
            char = src[cursor]
            if char in _WHITESPACE:
                break
            if ord(char) < 32 or char == "\x7f":
                return None
            if char == "\\" and cursor + 1 < len(src) and src[cursor + 1] in _PUNCTUATION:
                cursor = min(cursor + 2, len(src))
                continue
            if char == "(":
                level += 1
                if level > _MAX_NESTED_LEVEL:
                    return None
            elif char == ")":
                if level == 0:
                    break
                level -= 1
            cursor += 1
        if level != 0:
            return None
        href = src[start:cursor]
        href_pos = cursor

    title: str | None = None
    title_pos: int | None = None
    parsed_title = _parse_link_title(src, href_pos, len(src))
    if parsed_title is not None:
        title, title_pos = parsed_title
    next_pos = _skip_ascii_whitespace(src, title_pos if title_pos is not None else href_pos)
    if next_pos >= len(src) or src[next_pos] != ")":
        return None
    return escape_url(unescape_md(href)), title, next_pos + 1


def _parse_link_label(src: str, start_pos: int) -> tuple[str, int] | None:
    """解析 `[label]` 标签部分（最多 999 字符，允许转义）。"""
    limit = start_pos + _MAX_LABEL_LENGTH + 1
    limit = min(limit, len(src))
    pos = start_pos
    chars: list[str] = []
    while pos < limit:
        char = src[pos]
        if char == "]":
            return "".join(chars), pos + 1
        if char == "[":
            return None
        if char == "\\" and pos + 1 < limit:
            chars.append(src[pos : pos + 2])
            pos += 2
            continue
        chars.append(char)
        pos += 1
    return None


# ---- 解析器主体 ----


@dataclass(slots=True)
class _AlignFrame:
    """一个尚未闭合的文本对齐开头标记。"""

    token_index: int
    open_marker: str
    content_start: int


class _InlineParser:
    """单次行内扫描的状态机（每个实例只处理一段 `src`，可递归嵌套）。"""

    __slots__ = (
        "align_stack",
        "brackets",
        "depth",
        "env",
        "extensions",
        "in_link",
        "last_link",
        "master_re",
        "src",
        "tokens",
    )

    def __init__(
        self,
        src: str,
        env: InlineEnv | None,
        depth: int,
        extensions: MarkdownExtensions | None = None,
    ) -> None:
        self.src = src
        self.env = env
        self.depth = depth
        self.extensions = active_extensions() if extensions is None else extensions
        self.master_re = _compiled_master_re(
            self.extensions.superscript,
            self.extensions.subscript,
            self.extensions.text_align,
        )
        self.tokens: list[InlineToken] = []
        self.align_stack: list[_AlignFrame] = []
        self.brackets: list[_Bracket] = []
        self.last_link: _Bracket | None = None
        self.in_link = False

    # ---- 通用追加 ----

    def _append_text(self, raw: str, emphasis: bool = True) -> None:
        """追加文本节点（相邻合并推迟到强调后处理，保证括号索引稳定）。"""
        if raw:
            self.tokens.append(InlineToken("text", raw=raw, emphasis=emphasis))

    def _sub_parse(self, content: str) -> list[InlineToken]:
        """递归解析包裹语法内部内容（沿用同一扩展语法配置）。"""
        return _InlineParser(content, self.env, self.depth + 1, self.extensions).parse()

    # ---- 扫描入口 ----

    def parse(self) -> list[InlineToken]:
        """扫描整段源码并完成强调后处理。"""
        src = self.src
        pos = 0
        length = len(src)
        while pos < length:
            match = self.master_re.search(src, pos)
            if match is None:
                self._append_text(src[pos:])
                break
            start = match.start()
            if start > pos:
                self._append_text(src[pos:start])
            rule = match.lastgroup or ""
            handler = _RULE_HANDLERS.get(rule)
            new_pos = handler(self, match) if handler is not None else None
            if not new_pos:
                self._append_text(src[start])
                pos = start + 1
            else:
                pos = new_pos
        return _finalize_emphasis(self.tokens, self.depth)

    # ---- 各语法规则处理器 ----

    def _parse_escape(self, match: Match[str]) -> int:
        """反斜杠转义：展开标点，并禁止其参与后续强调配对。"""
        self._append_text(unescape_md(match.group(0)), emphasis=False)
        return match.end()

    # ---- 文本对齐标记 ----

    def _parse_align_open(self, match: Match[str]) -> int | None:
        """对齐开头标记 :< / :>：先占位入队，遇到匹配结尾标记时成对折叠。"""
        if not self.extensions.text_align:
            return None
        marker = match.group(0)
        self.align_stack.append(
            _AlignFrame(
                token_index=len(self.tokens),
                open_marker=marker,
                content_start=match.end(),
            )
        )
        self._append_text(marker)
        return match.end()

    def _parse_align_close(self, match: Match[str]) -> int:
        """对齐结尾标记 <: / >:：与最近的对齐开头配对；空内容不成语法。"""
        marker = match.group(0)
        if not self.align_stack:
            self._append_text(marker)
            return match.end()
        frame = self.align_stack.pop()
        content_raw = self.src[frame.content_start : match.start()]
        if not content_raw.strip():
            # 空内容（或仅空白）：不触发解析，开闭标记都按字面文本保留
            self._append_text(marker)
            return match.end()
        align = alignment_for_markers(frame.open_marker, marker)
        if align is None:
            self._append_text(marker)
            return match.end()
        children = _finalize_emphasis(
            self.tokens[frame.token_index + 1 :], self.depth + 1
        )
        del self.tokens[frame.token_index :]
        self.tokens.append(
            InlineToken(
                "align",
                children=children,
                align=align,
                open_marker=frame.open_marker,
                close_marker=marker,
            )
        )
        return match.end()

    def _parse_emphasis(self, match: Match[str]) -> int:
        """`*` / `_` 标记串先按原文入队，统一交给强调后处理配对。"""
        self._append_text(match.group(0))
        return match.end()

    def _parse_codespan(self, match: Match[str]) -> int | None:
        """行内代码：查找与起始反引号串等长的闭合串。"""
        marker = match.group(0)
        start = match.start()
        pos = match.end()
        size = len(marker)
        cursor = pos
        while True:
            run = _BACKTICK_RUN_RE.search(self.src, cursor)
            if run is None:
                # 未找到等长闭合串：整段反引号按字面量保留
                self._append_text(marker)
                return match.end()
            if run.end() - run.start() == size:
                source = self.src[pos : run.start()]
                code = source.replace("\n", " ")
                if code.strip(" ") and code.startswith(" ") and code.endswith(" "):
                    code = code[1:-1]
                # markup 保留原始围栏与空白（如 `` `x` `` / ` a `）；raw 是 CommonMark
                # 规范化后的展示内容（HTML 导出用）。
                markup = self.src[start : run.end()]
                self.tokens.append(InlineToken("codespan", raw=code, markup=markup))
                return run.end()
            cursor = run.end()

    def _find_formatting_close(self, marker: str, pos: int) -> int | None:
        """查找 `~~` / `==` 的闭合位置（需满足闭合邻接语义）。"""
        char = marker[0]
        start = self.src.find(marker, pos)
        while start != -1:
            end = start + len(marker)
            valid = True
            if (
                end < len(self.src)
                and self.src[end] == char
                and not self.src.startswith(marker, end)
            ) or start == 0:
                valid = False
            else:
                previous = self.src[start - 1]
                if previous != char:
                    valid = not previous.isspace()
                elif start >= 2 and self.src[start - 2] == "\\":
                    backslashes = 0
                    cursor = start - 2
                    while cursor >= 0 and self.src[cursor] == "\\":
                        backslashes += 1
                        cursor -= 1
                    valid = backslashes % 2 == 1
                else:
                    valid = False
            if valid:
                return start
            start = self.src.find(marker, start + 1)
        return None

    def _parse_formatting_wrapper(self, match: Match[str], marker: str, kind: str) -> int | None:
        """`~~删除线~~` / `==高亮==` 包裹语法。"""
        if self.depth >= _MAX_NESTED_LEVEL:
            return None
        pos = match.end()
        close = self._find_formatting_close(marker, pos)
        if close is None:
            return None
        children = self._sub_parse(self.src[pos:close])
        self.tokens.append(InlineToken(kind, children=children))
        return close + len(marker)

    def _parse_strikethrough(self, match: Match[str]) -> int | None:
        """`~~删除线~~`。"""
        return self._parse_formatting_wrapper(match, "~~", "strikethrough")

    def _parse_mark(self, match: Match[str]) -> int | None:
        """`==高亮==`。"""
        return self._parse_formatting_wrapper(match, "==", "mark")

    def _parse_script(self, match: Match[str], kind: str) -> int | None:
        """`^上标^` / `~下标~`（Pandoc 风格，内容可含转义空格）。"""
        if self.depth >= _MAX_NESTED_LEVEL:
            return None
        content = match.group(0)[1:-1].replace("\\ ", " ")
        children = self._sub_parse(content)
        self.tokens.append(InlineToken(kind, children=children))
        return match.end()

    def _parse_superscript(self, match: Match[str]) -> int | None:
        """上标语法 `^2^`（扩展语法关闭时按字面文本保留）。"""
        if not self.extensions.superscript:
            return None
        return self._parse_script(match, "superscript")

    def _parse_subscript(self, match: Match[str]) -> int | None:
        """下标语法 `~2~`（扩展语法关闭时按字面文本保留）。"""
        if not self.extensions.subscript:
            return None
        return self._parse_script(match, "subscript")

    def _parse_linebreak(self, match: Match[str]) -> int:
        """反斜杠换行或行尾两空格以上 → 硬换行。"""
        self.tokens.append(InlineToken("linebreak"))
        return match.end()

    def _parse_softbreak(self, match: Match[str]) -> int:
        """普通换行 → 软换行（渲染为换行符）。"""
        self.tokens.append(InlineToken("softbreak"))
        return match.end()

    def _parse_auto_link(self, match: Match[str]) -> int:
        """`<https://...>` 自动链接。"""
        raw = match.group(0)
        if self.in_link or self.depth >= _MAX_NESTED_LEVEL:
            self._append_text(raw)
            return match.end()
        text = raw[1:-1]
        children = [InlineToken("text", raw=text)]
        self.tokens.append(
            InlineToken("link", raw=raw, children=children, url=escape_url(text), autolink=True)
        )
        return match.end()

    def _parse_auto_email(self, match: Match[str]) -> int:
        """`<name@example.com>` 邮件自动链接。"""
        raw = match.group(0)
        if self.in_link or self.depth >= _MAX_NESTED_LEVEL:
            self._append_text(raw)
            return match.end()
        text = raw[1:-1]
        children = [InlineToken("text", raw=text)]
        url = escape_url("mailto:" + text)
        self.tokens.append(InlineToken("link", raw=raw, children=children, url=url, autolink=True))
        return match.end()

    def _parse_inline_html(self, match: Match[str]) -> int | None:
        """原始行内 HTML 标签 / 注释（按纯文本保留，渲染端负责转义）。"""
        start = match.start()
        src = self.src
        if src.startswith("<!-->", start):
            end = start + 5
        elif src.startswith("<!--->", start):
            end = start + 6
        elif src.startswith("<!--", start):
            close = src.find("-->", start + 4)
            if close == -1:
                return None
            end = close + 3
        elif src.startswith("<?", start):
            close = src.find("?>", start + 2)
            if close == -1:
                return None
            end = close + 2
        elif src.startswith("<![CDATA[", start):
            close = src.find("]]>", start + 9)
            if close == -1:
                return None
            end = close + 3
        elif src.startswith("<!", start):
            declaration = _HTML_DECL_START_RE.match(src, start)
            if declaration is None:
                return None
            close = src.find(">", declaration.end())
            if close == -1:
                return None
            end = close + 1
        else:
            tag = _INLINE_HTML_TAG_RE.match(src, start) or _INLINE_HTML_CLOSE_RE.match(src, start)
            if tag is None:
                return None
            end = tag.end()
        html_raw = src[start:end]
        self.tokens.append(InlineToken("inline_html", raw=html_raw))
        lower = html_raw.lower()
        if lower.startswith(("<a ", "<a>")):
            self.in_link = True
        elif lower.startswith(("</a ", "</a>")):
            self.in_link = False
        return end

    def _parse_footnote(self, match: Match[str]) -> int | None:
        """`[^key]` 脚注引用：仅导出环境携带定义时生效，否则回退为普通文本/链接。"""
        if self.env is None:
            return None
        raw = match.group(0)
        key = unikey(raw[2:-1])
        if key not in self.env.ref_footnotes:
            self._append_text(raw)
            return match.end()
        if key not in self.env.footnote_indexes:
            self.env.footnotes.append(key)
            self.env.footnote_indexes[key] = len(self.env.footnotes)
        self.tokens.append(
            InlineToken("footnote_ref", raw=key, index=self.env.footnote_indexes[key])
        )
        return match.end()

    def _parse_link(self, match: Match[str]) -> int:
        """打开 `[` / `![`：压入括号栈并占位，闭合时才能决定是否成链。"""
        if self.brackets:
            self.brackets[-1].nested = True
        raw = match.group(0)
        image = raw.startswith("!")
        bracket = _Bracket(
            start=match.end(),
            token_index=len(self.tokens),
            image=image,
            previous_link=None if image else self.last_link,
        )
        if not image:
            self.last_link = bracket
        self._append_text(raw)
        self.brackets.append(bracket)
        return match.end()

    def _parse_link_close(self, match: Match[str]) -> int:
        """处理连续的 `]`：逐个尝试闭合成链接 / 图片。"""
        src = self.src
        if not self.brackets:
            self._append_text(match.group(0))
            return match.end()
        pos = match.start()
        end_limit = match.end()
        while pos < end_limit:
            if not self.brackets:
                self._append_text(src[pos:end_limit])
                return end_limit
            pos = self._close_bracket(pos)
        return pos

    def _close_bracket(self, close_pos: int) -> int:
        """闭合一个 `]`，成功返回链接结束位置，失败回退为文本 `]`。"""
        opener = self.brackets.pop()
        if not opener.image:
            self.last_link = opener.previous_link
        if not opener.active or (self.in_link and not opener.image):
            self._append_text("]")
            return close_pos + 1
        if self.depth + opener.child_depth >= _MAX_NESTED_LEVEL:
            self._append_text("]")
            return close_pos + 1

        attrs: tuple[str, str | None] | None = None
        end_pos = close_pos + 1
        if self.src.startswith("(", end_pos):
            attrs = parse_inline_destination(self.src, end_pos + 1)
            if attrs is not None:
                end_pos = attrs[2]
        if attrs is None:
            reference = self._parse_reference(opener, close_pos, end_pos)
            if reference is not None:
                attrs, end_pos = reference
            else:
                self._append_text("]")
                return close_pos + 1

        children = self.tokens[opener.token_index + 1 :]
        if not opener.image:
            # 链接文字里的自动链接保留字面量（CommonMark 语义）
            children = [
                InlineToken("text", raw=child.raw, emphasis=False) if child.autolink else child
                for child in children
            ]
        children = _finalize_emphasis(children, self.depth + 1)
        token = InlineToken(
            "image" if opener.image else "link",
            children=children,
            url=attrs[0],
            title=attrs[1] or "",
        )
        del self.tokens[opener.token_index :]
        self.tokens.append(token)
        if not opener.image:
            bracket = self.last_link
            while bracket is not None and bracket.active:
                bracket.active = False
                bracket = bracket.previous_link
        return end_pos

    def _parse_reference(
        self,
        opener: _Bracket,
        close_pos: int,
        end_pos: int,
    ) -> tuple[tuple[str, str | None], int] | None:
        """尝试解析引用式链接 `[text][ref]` / `[text][]` / `[ref]`。"""
        if self.env is None or not self.env.ref_links:
            return None
        label: str | None = None
        next_pos: int | None = None
        if self.src.startswith("[", end_pos):
            parsed = _parse_link_label(self.src, end_pos + 1)
            if parsed is not None:
                label, next_pos = parsed
        if not label:
            if opener.nested or close_pos - opener.start > _MAX_LABEL_LENGTH:
                return None
            label = self.src[opener.start : close_pos]
        ref = self.env.ref_links.get(unikey(label))
        if ref is None:
            return None
        return ref, next_pos if next_pos is not None else end_pos


_RULE_HANDLERS: Final[dict[str, Callable[[_InlineParser, Match[str]], int | None]]] = {
    "escape": _InlineParser._parse_escape,
    "align_open": _InlineParser._parse_align_open,
    "align_close": _InlineParser._parse_align_close,
    "codespan": _InlineParser._parse_codespan,
    "emphasis": _InlineParser._parse_emphasis,
    "strikethrough": _InlineParser._parse_strikethrough,
    "mark": _InlineParser._parse_mark,
    "footnote": _InlineParser._parse_footnote,
    "link": _InlineParser._parse_link,
    "link_close": _InlineParser._parse_link_close,
    "auto_link": _InlineParser._parse_auto_link,
    "auto_email": _InlineParser._parse_auto_email,
    "inline_html": _InlineParser._parse_inline_html,
    "superscript": _InlineParser._parse_superscript,
    "subscript": _InlineParser._parse_subscript,
    "linebreak": _InlineParser._parse_linebreak,
    "softbreak": _InlineParser._parse_softbreak,
}


def parse_inline_tokens(
    src: str,
    env: InlineEnv | None = None,
    *,
    extensions: MarkdownExtensions | None = None,
) -> list[InlineToken]:
    """把行内 Markdown 源码解析为 `InlineToken` 列表。

    `env` 为 None 时（编辑器内解析）不启用引用式链接与脚注解析。
    `extensions` 为 None 时读取当前生效的扩展语法配置（显式传入则纯函数）。
    """
    if not src:
        return []
    return _InlineParser(src, env, 0, extensions).parse()
