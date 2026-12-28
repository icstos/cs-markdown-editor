"""语法补全的纯逻辑：上下文检测（``[[`` / ``[[笔记#`` / ``#标签``）+ 候选过滤 + 插入文本构造。

不依赖 UI / 数据库，便于单测：
- :func:`detect_completion`：给定当前行原文与光标 raw 偏移，判断是否处于补全触发点；
- :func:`filter_choices`：对 ``(label, insert, detail)`` 候选按前缀/子串匹配排序截断；
- :func:`build_inserted_text`：把选中的候选拼成最终替换文本（``[[笔记]]`` / ``![[笔记#标题]]`` / ``#标签``）。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "CompletionContext",
    "CompletionItem",
    "build_inserted_text",
    "detect_completion",
    "filter_choices",
]

#: 未闭合的 ``[[`` / ``![[``（到行尾，不允许跨行 / 不允许含 ] 与 |）
_WIKI_OPEN_RE = re.compile(r"(!?)\[\[([^\[\]\n|]*)$")
#: 行尾未闭合的 ``#标签`` 前缀（排除标题 ``# `` 与单词中间的 #；至少 1 个字符）
_TAG_TAIL_RE = re.compile(r"(?<![\w/#&])#([\w\-/]+)$")


@dataclass(frozen=True, slots=True)
class CompletionContext:
    """补全上下文：触发类型、当前前缀、替换区间 [start, end) 与附加信息。"""

    kind: str  # "note" | "heading" | "tag"
    prefix: str
    start: int
    end: int
    embed: bool = False
    note_name: str = ""


@dataclass(frozen=True, slots=True)
class CompletionItem:
    """补全下拉框的一个候选项（直接供弹层渲染与确认插入）。"""

    label: str
    insert: str
    detail: str = ""
    kind: str = "note"


def detect_completion(line_raw: str, cursor: int) -> CompletionContext | None:
    """检测光标处是否触发 Wiki 语法补全；不是触发点返回 None。

    优先级：``[[`` / ``![[`` 链接上下文（含 ``#标题`` 子上下文）高于 ``#标签``；
    行内代码（光标前反引号数量为奇数）内不触发；已闭合的链接不触发。
    """
    cursor = max(0, min(cursor, len(line_raw)))
    before = line_raw[:cursor]
    if before.count("`") % 2 == 1:
        return None

    wikilink = _WIKI_OPEN_RE.search(before)
    if wikilink is not None:
        embed = wikilink.group(1) == "!"
        inner = wikilink.group(2)
        start = wikilink.start()
        end = cursor + 2 if line_raw[cursor:].startswith("]]") else cursor
        if "#" in inner:
            note_part, heading_part = inner.split("#", 1)
            if heading_part.startswith("^"):
                return None  # 区块引用不补全标题
            return CompletionContext(
                kind="heading",
                prefix=heading_part.strip(),
                start=start,
                end=end,
                embed=embed,
                note_name=note_part.strip(),
            )
        return CompletionContext(
            kind="note", prefix=inner.strip(), start=start, end=end, embed=embed
        )

    tag_match = _TAG_TAIL_RE.search(before)
    if tag_match is not None:
        return CompletionContext(
            kind="tag",
            prefix=tag_match.group(1),
            start=tag_match.start(),
            end=cursor,
        )
    return None


def filter_choices(
    choices: Sequence[tuple[str, str, str]],
    prefix: str,
    *,
    kind: str,
    limit: int = 8,
) -> list[CompletionItem]:
    """按前缀 / 子串过滤并排序候选，返回最多 ``limit`` 项。

    排序：插入名/标题前缀命中 > 子串命中 > 路径命中；同档按插入名长度、原序稳定排序。
    """
    needle = (prefix or "").strip().casefold()
    scored: list[tuple[int, int, int, CompletionItem]] = []
    for index, (label, insert, detail) in enumerate(choices):
        label_low = label.casefold()
        insert_low = insert.casefold()
        if needle:
            if insert_low.startswith(needle) or label_low.startswith(needle):
                score = 0
            elif needle in label_low or needle in insert_low:
                score = 1
            elif needle in (detail or "").casefold():
                score = 2
            else:
                continue
        else:
            score = 3
        item = CompletionItem(label=label, insert=insert, detail=detail, kind=kind)
        scored.append((score, len(insert), index, item))
    scored.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return [entry[3] for entry in scored[: max(0, limit)]]


def build_inserted_text(context: CompletionContext, item: CompletionItem) -> str:
    """根据上下文与候选项构造替换文本（完整闭合语法）。"""
    if context.kind == "tag":
        return f"#{item.insert}"
    inner = f"{context.note_name}#{item.insert}" if context.kind == "heading" else item.insert
    return ("![[" if context.embed else "[[") + inner + "]]"
