"""编辑器内联渲染用的 Wiki 语法切分（纯函数，不依赖项目内其它模块）。

覆盖 Obsidian 兼容语法的三种行内标记：
- 双向链接：``[[笔记名]]``、``[[笔记名#标题]]``、``[[笔记名#^区块]]``、``[[笔记名|别名]]``；
- 内容嵌入：``![[笔记名]]`` / ``![[笔记名#标题]]`` 等（与链接同构，多一个 ``!`` 前缀）；
- 内联标签：``#标签``、``#父标签/子标签``（排除纯数字 / 无字母数字的伪标签）。

输出是一串 :class:`WikiPiece`，**逐字符覆盖输入原文**（长度守恒）：
- 每个字符恰好属于一个 piece（渲染 / 像素测量 / raw→flat 偏移映射共用同一口径）；
- ``hidden=True`` 表示浏览态折叠的语法标记（如 ``[[`` / ``]]`` / 别名链接的目标部分），
  编辑态（光标在段内）仍以灰色显示源码；
- ``kind`` 供渲染层着色（链接 / 别名 / 嵌入 / 标签 / 分隔符 / 普通文本）；
- ``tooltip`` 给可悬停提示（完整链接 / 标签文本）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "BLOCK_SUFFIX_RE",
    "TAG_RE",
    "WIKI_LINK_RE",
    "WikiPiece",
    "clean_tag_name",
    "iter_wiki_pieces",
    "parse_wiki_inner",
]


@dataclass(frozen=True, slots=True)
class WikiPiece:
    """一个语法片段的渲染描述（text 拼接 == 输入原文）。"""

    text: str
    kind: str  # plain / marker / link / alias / embed / embed_alias / heading / sep / tag_hash / tag_name
    hidden: bool = False  # 浏览态是否折叠（零宽）
    tooltip: str = ""


WIKI_LINK_RE = re.compile(r"(!?)\[\[([^\[\]\n]+)\]\]")
TAG_RE = re.compile(r"(?<![\w/#&])#([\w\-/]+)", re.UNICODE)
BLOCK_SUFFIX_RE = re.compile(r"^(?P<target>.+?)\^(?P<block>[A-Za-z0-9_-]+)$")


def clean_tag_name(raw: str) -> str | None:
    """校验并规范化标签名；不合法返回 None（索引与渲染共用同一口径）。"""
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


def parse_wiki_inner(inner: str) -> tuple[str, str | None, str | None, str | None] | None:
    """解析 ``[[...]]`` 内部文本为 (target, heading, block, alias)；无效返回 None。"""
    text = inner.strip()
    if not text:
        return None
    alias: str | None = None
    if "|" in text:
        text, alias_part = text.split("|", 1)
        text = text.strip()
        alias = alias_part.strip() or None
    if not text:
        return None
    heading: str | None = None
    block: str | None = None
    if "#" in text:
        target, rest = text.split("#", 1)
        target = target.strip()
        rest = rest.strip()
        if rest.startswith("^"):
            block = rest[1:].strip() or None
        elif rest:
            heading = rest
    else:
        suffix = BLOCK_SUFFIX_RE.match(text)
        if suffix is not None:
            target = suffix.group("target").strip()
            block = suffix.group("block").strip() or None
        else:
            target = text.strip()
    if not target:
        return None
    return target, heading, block, alias


def _append_plain(chunk: str, pieces: list[WikiPiece]) -> None:
    """把普通文本块按标签切分为 tag_hash / tag_name / plain 片段（保留原文）。"""
    if not chunk:
        return
    pos = 0
    for match in TAG_RE.finditer(chunk):
        raw_tag = match.group(1)
        clean = clean_tag_name(raw_tag)
        if clean is None:
            continue
        if match.start() > pos:
            pieces.append(WikiPiece(chunk[pos : match.start()], "plain"))
        hint = f"#{clean}"
        pieces.append(WikiPiece("#", "tag_hash", tooltip=hint))
        pieces.append(WikiPiece(raw_tag[: len(clean)], "tag_name", tooltip=hint))
        tail = raw_tag[len(clean) :]
        if tail:
            pieces.append(WikiPiece(tail, "plain"))
        pos = match.end()
    if pos < len(chunk):
        pieces.append(WikiPiece(chunk[pos:], "plain"))


def _append_wikilink(match: re.Match[str], pieces: list[WikiPiece]) -> None:
    """把一个 ``[[...]]`` / ``![[...]]`` 匹配切分为带样式的若干片段（保留原文）。"""
    prefix = match.group(1)
    inner = match.group(2)
    parsed = parse_wiki_inner(inner)
    if parsed is None:
        pieces.append(WikiPiece(match.group(0), "plain"))
        return
    target, heading, block, _alias = parsed
    is_embed = bool(prefix)
    link_text = f"{target}"
    if heading:
        link_text += f"#{heading}"
    if block:
        link_text += f"^{block}"
    hint = ("!" if is_embed else "") + f"[[{link_text}]]"
    main_kind = "embed" if is_embed else "link"

    pieces.append(WikiPiece(f"{prefix}[[", "marker", True))
    if "|" in inner:
        target_part, alias_part = inner.split("|", 1)
        pieces.append(WikiPiece(target_part, main_kind, True, tooltip=hint))
        pieces.append(WikiPiece("|", "marker", True))
        pieces.append(
            WikiPiece(alias_part, "embed_alias" if is_embed else "alias", False, tooltip=hint)
        )
    elif "#" in inner:
        target_part, rest = inner.split("#", 1)
        pieces.append(WikiPiece(target_part, main_kind, False, tooltip=hint))
        if rest.startswith("^"):
            pieces.append(WikiPiece("#^", "sep"))
            remainder = rest[1:]
        else:
            pieces.append(WikiPiece("#", "sep"))
            remainder = rest
        if remainder:
            pieces.append(WikiPiece(remainder, "heading", tooltip=hint))
    else:
        suffix = BLOCK_SUFFIX_RE.match(inner)
        if suffix is not None:
            split_at = inner.rfind("^")
            pieces.append(WikiPiece(inner[:split_at], main_kind, False, tooltip=hint))
            pieces.append(WikiPiece("^", "sep"))
            pieces.append(WikiPiece(inner[split_at + 1 :], "heading", tooltip=hint))
        else:
            pieces.append(WikiPiece(inner, main_kind, False, tooltip=hint))
    pieces.append(WikiPiece("]]", "marker", True))


def _coalesce(pieces: list[WikiPiece]) -> list[WikiPiece]:
    """合并相邻的同类普通片段，减少 TextSpan 数量。"""
    merged: list[WikiPiece] = []
    for piece in pieces:
        if not piece.text:
            continue
        if (
            merged
            and piece.kind == "plain"
            and merged[-1].kind == "plain"
            and not piece.hidden
            and not merged[-1].hidden
            and not piece.tooltip
            and not merged[-1].tooltip
        ):
            merged[-1] = WikiPiece(merged[-1].text + piece.text, "plain")
        else:
            merged.append(piece)
    return merged


def iter_wiki_pieces(raw: str) -> list[WikiPiece]:
    """把一段纯文本按 Wiki 语法切分为样式片段（长度守恒；无语法时返回单个普通片段）。"""
    if not raw:
        return []
    if "[[" not in raw and "#" not in raw:
        return [WikiPiece(raw, "plain")]
    pieces: list[WikiPiece] = []
    pos = 0
    for match in WIKI_LINK_RE.finditer(raw):
        if match.start() > pos:
            _append_plain(raw[pos : match.start()], pieces)
        _append_wikilink(match, pieces)
        pos = match.end()
    if pos < len(raw):
        _append_plain(raw[pos:], pieces)
    return _coalesce(pieces) or [WikiPiece(raw, "plain")]
