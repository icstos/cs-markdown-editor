"""知识库查询层：FTS5 全文检索、双向链接、内联标签、内容嵌入与统计（全部走数据库索引）。

约定：
- 所有函数接收已打开的 SQLModel ``Session``，只读不写；调用方负责会话生命周期。
- 全文检索使用 SQLite FTS5（``notefts`` 虚拟表）的 ``MATCH`` 与 ``bm25`` 排序，
  不再逐文件遍历匹配；命中摘要按需读取原文件对应行生成（索引本身不保存原文）。
- 查询词按空白拆分，多个词之间是 AND 关系；用双引号包裹表示精确短语
  （如 ``"知识 管理"``）；不加引号的词支持前缀匹配（搜索即所得）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, or_, text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from cs_text_editor.knowledge.db import Embed, Link, Note, Tag, tokenize_text
from cs_text_editor.knowledge.parser import decode_text

log = logging.getLogger(__name__)

__all__ = [
    "Backlink",
    "KnowledgeStats",
    "NoteSummary",
    "OutgoingLink",
    "SearchHit",
    "TagCount",
    "TagNode",
    "UnresolvedLink",
    "backlinks",
    "build_match_expression",
    "get_note",
    "get_note_by_path",
    "list_notes",
    "note_tags",
    "notes_by_tag",
    "outgoing_links",
    "search_notes",
    "stats",
    "tag_tree",
    "tags",
    "unresolved_links",
]

#: 查询串拆分：带引号的短语作为整体，其余按空白切分
_QUERY_TERM_RE = re.compile(r'"([^"]*)"|(\S+)')
#: 摘要窗口：命中位置左右各取的字符数
_SNIPPET_RADIUS = 36


# --------------------------------------------------------------------------- #
# 查询结果数据模型
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class NoteSummary:
    """笔记摘要（列表 / 标签筛选 / 链接端点展示用）。"""

    id: int
    relative_path: str
    file_name: str
    title: str


@dataclass(frozen=True, slots=True)
class SearchHit:
    """一条全文检索命中（按笔记聚合，一条笔记一行）。"""

    note_id: int
    relative_path: str
    file_name: str
    title: str
    score: float
    #: 最佳命中行号（1 开始）；无法读取原文件时为 None
    line: int | None
    #: 命中行上下文摘要（已截断并带省略号）
    snippet: str
    #: 内容文件绝对路径（.lnk 快捷方式指向的目标；普通文件为空串，用 relative_path 定位）
    source_path: str = ""
    #: 内容类型：markdown / text
    kind: str = "markdown"


@dataclass(frozen=True, slots=True)
class Backlink:
    """反向链接：谁引用了我（含嵌入，见 ``is_embed``）。"""

    source_id: int
    source_path: str
    source_name: str
    line: int
    heading: str | None = None
    block: str | None = None
    alias: str | None = None
    is_embed: bool = False


@dataclass(frozen=True, slots=True)
class OutgoingLink:
    """出链：本篇笔记引用了谁；``target_path`` 为 None 表示目标笔记尚未创建。"""

    target_name: str
    line: int
    target_path: str | None = None
    heading: str | None = None
    block: str | None = None
    alias: str | None = None
    is_embed: bool = False


@dataclass(frozen=True, slots=True)
class UnresolvedLink:
    """未解析链接（目标笔记不存在，可渲染为「待建」红链接 / 图谱空心节点）。"""

    source_id: int
    source_path: str
    target_name: str
    line: int
    heading: str | None = None
    block: str | None = None
    is_embed: bool = False


@dataclass(frozen=True, slots=True)
class TagCount:
    """标签及其关联笔记数。"""

    name: str
    note_count: int


@dataclass(frozen=True, slots=True)
class TagNode:
    """层级标签树节点（``#父/子`` 按 ``/`` 分段成树）。"""

    name: str
    label: str
    #: 直接使用该完整标签的笔记数
    note_count: int
    #: 该标签及全部后代标签覆盖的笔记数（去重）
    total_count: int
    children: tuple[TagNode, ...] = ()


@dataclass(frozen=True, slots=True)
class KnowledgeStats:
    """知识库总览统计。"""

    notes: int
    links: int
    resolved_links: int
    embeds: int
    resolved_embeds: int
    tags: int


# --------------------------------------------------------------------------- #
# 全文检索
# --------------------------------------------------------------------------- #
def _split_query_terms(query: str) -> list[tuple[str, bool]]:
    """拆分查询串为 ``(词, 是否引号短语)`` 列表。"""
    terms: list[tuple[str, bool]] = []
    for match in _QUERY_TERM_RE.finditer(query or ""):
        if match.group(1) is not None:
            phrase = match.group(1).strip()
            if phrase:
                terms.append((phrase, True))
        else:
            terms.append((match.group(2), False))
    return terms


def build_match_expression(query: str) -> str:
    """把用户查询转换为 FTS5 ``MATCH`` 表达式；没有有效词元时返回空串。

    - 每个词先按 :func:`tokenize_text` 切分，再用双引号拼成短语（中文逐字切开后仍按
      原顺序相邻匹配）；
    - 非引号词追加 ``*`` 前缀通配，支持输入过程中即时搜索；引号短语保持精确匹配；
    - 多个词之间以空格分隔（FTS5 隐式 AND）。
    """
    clauses: list[str] = []
    for term, quoted in _split_query_terms(query):
        tokens = tokenize_text(term)
        if not tokens:
            continue
        phrase = '"' + " ".join(tokens) + '"'
        if not quoted:
            phrase += "*"
        clauses.append(phrase)
    return " ".join(clauses)


def _build_preview(note: Note, terms: list[str], vault_root: Path | None) -> tuple[int | None, str]:
    """读取原文件，返回命中最佳行的 (1 起始行号, 上下文摘要)；无法读取返回 (None, "")。"""
    if vault_root is None and not note.source_path:
        return None, ""
    content_path = (
        Path(note.source_path) if note.source_path else Path(vault_root or "") / note.relative_path
    )
    try:
        content = decode_text(content_path.read_bytes())
    except OSError:
        log.debug("读取命中文件失败，无法生成摘要：%s", note.relative_path)
        return None, ""

    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lowered = [term.casefold() for term in terms if term]
    best_index = -1
    best_hits = 0
    best_pos = 0

    if lowered:
        for index, line in enumerate(lines):
            low = line.casefold()
            hits = 0
            first_pos = -1
            for term in lowered:
                pos = low.find(term)
                if pos != -1:
                    hits += 1
                    if first_pos == -1 or pos < first_pos:
                        first_pos = pos
            if hits > best_hits:
                best_hits = hits
                best_index = index
                best_pos = max(first_pos, 0)

    if best_index == -1:
        for index, line in enumerate(lines):
            if line.strip():
                best_index = index
                best_pos = 0
                break
    if best_index == -1:
        return None, ""

    line = lines[best_index]
    match_width = max((len(term) for term in lowered), default=0)
    start = max(0, best_pos - _SNIPPET_RADIUS)
    end = min(len(line), best_pos + match_width + _SNIPPET_RADIUS)
    snippet = line[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(line):
        snippet = snippet + "…"
    return best_index + 1, snippet


def search_notes(
    session: Session,
    query: str,
    *,
    vault_root: str | Path | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[SearchHit]:
    """FTS5 全文检索，按 bm25 相关度降序返回笔记级命中。

    :param session: 数据库会话
    :param query: 用户查询串（支持多词 AND、双引号短语、前缀匹配）
    :param vault_root: 知识库根目录；提供时为命中生成行号与上下文摘要
    :param limit: 最大返回条数
    :param offset: 分页偏移
    """
    match_expr = build_match_expression(query)
    if not match_expr or limit <= 0:
        return []

    try:
        rows = session.exec(
            text(
                "SELECT rowid AS note_id, -bm25(notefts, 8.0, 1.0) AS score "
                "FROM notefts WHERE notefts MATCH :match "
                "ORDER BY score DESC, rowid ASC LIMIT :limit OFFSET :offset"
            ),
            params={"match": match_expr, "limit": limit, "offset": offset},
        ).all()
    except OperationalError as exc:
        log.warning("全文检索失败（query=%r, match=%r）：%s", query, match_expr, exc)
        return []

    ids = [int(row[0]) for row in rows]
    if not ids:
        return []
    notes = {note.id: note for note in session.exec(select(Note).where(Note.id.in_(ids))).all()}

    terms = [term for term, _quoted in _split_query_terms(query)]
    root = Path(vault_root) if vault_root is not None else None
    hits: list[SearchHit] = []
    for row in rows:
        note = notes.get(int(row[0]))
        if note is None or note.id is None:  # pragma: no cover - 索引不一致时跳过
            continue
        line, snippet = _build_preview(note, terms, root)
        hits.append(
            SearchHit(
                note_id=note.id,
                relative_path=note.relative_path,
                file_name=note.file_name,
                title=note.title,
                score=float(row[1]),
                line=line,
                snippet=snippet,
                source_path=note.source_path or "",
                kind=note.kind or "markdown",
            )
        )
    return hits


# --------------------------------------------------------------------------- #
# 笔记与链接
# --------------------------------------------------------------------------- #
def _summary(note: Note) -> NoteSummary:
    return NoteSummary(
        id=note.id or 0,
        relative_path=note.relative_path,
        file_name=note.file_name,
        title=note.title,
    )


def get_note(session: Session, note_id: int) -> Note | None:
    """按主键取笔记。"""
    return session.get(Note, note_id)


def get_note_by_path(session: Session, relative_path: str) -> Note | None:
    """按相对路径（POSIX 风格）取笔记。"""
    return session.exec(select(Note).where(Note.relative_path == relative_path)).first()


def list_notes(session: Session, *, limit: int | None = None, offset: int = 0) -> list[NoteSummary]:
    """列出全部笔记（按相对路径排序）。"""
    statement = select(Note).order_by(Note.relative_path).offset(offset)
    if limit is not None:
        statement = statement.limit(limit)
    return [_summary(note) for note in session.exec(statement).all()]


def backlinks(session: Session, note_id: int, *, include_embeds: bool = True) -> list[Backlink]:
    """反向链接：返回所有指向该笔记的 ``[[链接]]``（可选含 ``![[嵌入]]``）。"""
    result: list[Backlink] = []
    link_rows = session.exec(
        select(Link, Note)
        .join(Note, Link.source_id == Note.id)
        .where(Link.target_id == note_id)
        .order_by(Note.relative_path, Link.line)
    ).all()
    for link, source in link_rows:
        result.append(
            Backlink(
                source_id=source.id or 0,
                source_path=source.relative_path,
                source_name=source.file_name,
                line=link.line,
                heading=link.heading,
                block=link.block,
                alias=link.alias,
                is_embed=False,
            )
        )
    if include_embeds:
        embed_rows = session.exec(
            select(Embed, Note)
            .join(Note, Embed.source_id == Note.id)
            .where(Embed.target_id == note_id)
            .order_by(Note.relative_path, Embed.line)
        ).all()
        for embed, source in embed_rows:
            result.append(
                Backlink(
                    source_id=source.id or 0,
                    source_path=source.relative_path,
                    source_name=source.file_name,
                    line=embed.line,
                    heading=embed.heading,
                    block=embed.block,
                    alias=embed.alias,
                    is_embed=True,
                )
            )
    result.sort(key=lambda item: (item.source_path, item.line, item.is_embed))
    return result


def outgoing_links(session: Session, note_id: int) -> list[OutgoingLink]:
    """出链：返回该笔记的全部 ``[[链接]]`` 与 ``![[嵌入]]``，附带解析后的目标路径。"""
    links = session.exec(select(Link).where(Link.source_id == note_id)).all()
    embeds = session.exec(select(Embed).where(Embed.source_id == note_id)).all()
    target_ids = {row.target_id for row in (*links, *embeds) if row.target_id is not None}
    paths: dict[int, str] = {}
    if target_ids:
        rows = session.exec(
            select(Note.id, Note.relative_path).where(Note.id.in_(list(target_ids)))
        ).all()
        paths = {int(row[0]): row[1] for row in rows if row[0] is not None}

    result: list[OutgoingLink] = []
    for link in links:
        result.append(
            OutgoingLink(
                target_name=link.target_name,
                line=link.line,
                target_path=paths.get(link.target_id) if link.target_id is not None else None,
                heading=link.heading,
                block=link.block,
                alias=link.alias,
                is_embed=False,
            )
        )
    for embed in embeds:
        result.append(
            OutgoingLink(
                target_name=embed.target_name,
                line=embed.line,
                target_path=paths.get(embed.target_id) if embed.target_id is not None else None,
                heading=embed.heading,
                block=embed.block,
                alias=embed.alias,
                is_embed=True,
            )
        )
    result.sort(key=lambda item: (item.line, item.is_embed))
    return result


def unresolved_links(session: Session, *, include_embeds: bool = True) -> list[UnresolvedLink]:
    """全部未解析链接（目标笔记尚未创建），按来源路径与行号排序。"""
    result: list[UnresolvedLink] = []
    link_rows = session.exec(
        select(Link, Note)
        .join(Note, Link.source_id == Note.id)
        .where(Link.target_id.is_(None))
        .order_by(Note.relative_path, Link.line)
    ).all()
    for link, source in link_rows:
        result.append(
            UnresolvedLink(
                source_id=source.id or 0,
                source_path=source.relative_path,
                target_name=link.target_name,
                line=link.line,
                heading=link.heading,
                block=link.block,
                is_embed=False,
            )
        )
    if include_embeds:
        embed_rows = session.exec(
            select(Embed, Note)
            .join(Note, Embed.source_id == Note.id)
            .where(Embed.target_id.is_(None))
            .order_by(Note.relative_path, Embed.line)
        ).all()
        for embed, source in embed_rows:
            result.append(
                UnresolvedLink(
                    source_id=source.id or 0,
                    source_path=source.relative_path,
                    target_name=embed.target_name,
                    line=embed.line,
                    heading=embed.heading,
                    block=embed.block,
                    is_embed=True,
                )
            )
    result.sort(key=lambda item: (item.source_path, item.line, item.is_embed))
    return result


# --------------------------------------------------------------------------- #
# 标签
# --------------------------------------------------------------------------- #
def tags(session: Session, *, prefix: str | None = None) -> list[TagCount]:
    """全部标签及其关联笔记数（按笔记数降序、名称升序）；``prefix`` 按标签前缀过滤。"""
    note_count = func.count(func.distinct(Tag.note_id))
    statement = select(Tag.name, note_count).group_by(Tag.name)
    if prefix:
        clean = prefix.lstrip("#")
        statement = statement.where(Tag.name.startswith(clean, autoescape=True))
    statement = statement.order_by(note_count.desc(), Tag.name)
    rows = session.exec(statement).all()
    return [TagCount(name=str(row[0]), note_count=int(row[1])) for row in rows]


def note_tags(session: Session, note_id: int) -> list[str]:
    """返回一篇笔记的全部标签名（按首次出现行号排序）。"""
    rows = session.exec(select(Tag.name).where(Tag.note_id == note_id).order_by(Tag.line)).all()
    return [str(row) for row in rows]


def _like_pattern(prefix: str) -> str:
    """把前缀转义为 SQL LIKE 前缀模式（转义 ``\\``、``%``、``_``）。"""
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "/%"


def notes_by_tag(
    session: Session, tag: str, *, include_children: bool = False
) -> list[NoteSummary]:
    """按标签筛选笔记（忽略大小写，标签前可带 ``#``）。

    :param include_children: True 时包含层级子标签（如 ``父标签/子标签``）。
    """
    clean = tag.lstrip("#").strip().casefold()
    lower_name = func.lower(Tag.name)
    condition = lower_name == clean
    if include_children:
        condition = or_(condition, lower_name.like(_like_pattern(clean), escape="\\"))
    statement = (
        select(Note)
        .join(Tag, Tag.note_id == Note.id)
        .where(condition)
        .distinct()
        .order_by(Note.relative_path)
    )
    return [_summary(note) for note in session.exec(statement).all()]


def tag_tree(session: Session) -> list[TagNode]:
    """构建层级标签树（``#父/子/孙`` 按 ``/`` 分段），附直接计数与含后代的总计数。"""
    rows = session.exec(select(Tag.name, Tag.note_id).distinct()).all()
    if not rows:
        return []

    root: dict[str, dict] = {}
    direct: dict[str, set[int]] = {}
    for name, note_id in rows:
        if note_id is None:
            continue
        direct.setdefault(name, set()).add(int(note_id))
        bucket = root
        parts = name.split("/")
        for depth in range(len(parts)):
            label = parts[depth]
            full_name = "/".join(parts[: depth + 1])
            entry = bucket.setdefault(label, {"name": full_name, "notes": set(), "children": {}})
            entry["notes"].add(int(note_id))
            bucket = entry["children"]

    def build(bucket: dict[str, dict]) -> tuple[TagNode, ...]:
        nodes: list[TagNode] = []
        for label, entry in bucket.items():
            nodes.append(
                TagNode(
                    name=entry["name"],
                    label=label,
                    note_count=len(direct.get(entry["name"], ())),
                    total_count=len(entry["notes"]),
                    children=build(entry["children"]),
                )
            )
        nodes.sort(key=lambda node: (-node.total_count, node.label))
        return tuple(nodes)

    return list(build(root))


# --------------------------------------------------------------------------- #
# 统计
# --------------------------------------------------------------------------- #
def _count(session: Session, model: type) -> int:  # type: ignore[type-arg]
    return int(session.exec(select(func.count()).select_from(model)).one())


def stats(session: Session) -> KnowledgeStats:
    """知识库总览统计：笔记数、链接数 / 已解析数、嵌入数 / 已解析数、去重标签数。"""
    note_total = _count(session, Note)
    link_total = _count(session, Link)
    embed_total = _count(session, Embed)
    resolved_links = int(
        session.exec(
            select(func.count()).select_from(Link).where(Link.target_id.is_not(None))
        ).one()
    )
    resolved_embeds = int(
        session.exec(
            select(func.count()).select_from(Embed).where(Embed.target_id.is_not(None))
        ).one()
    )
    tag_total = int(session.exec(select(func.count(func.distinct(Tag.name)))).one())
    return KnowledgeStats(
        notes=note_total,
        links=link_total,
        resolved_links=resolved_links,
        embeds=embed_total,
        resolved_embeds=resolved_embeds,
        tags=tag_total,
    )
