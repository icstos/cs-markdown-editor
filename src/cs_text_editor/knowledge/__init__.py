"""知识库索引包：基于 SQLModel + SQLite（FTS5）的 Markdown 知识库索引与查询。

模块划分：
- :mod:`~cs_text_editor.knowledge.db`：SQLModel 表模型（Note / Link / Tag / Embed）、
  引擎与 PRAGMA、FTS5 虚拟表与中文分词；
- :mod:`~cs_text_editor.knowledge.parser`：Markdown 语法解析（双向链接 / 内联标签 /
  内容嵌入），严格排除代码块、行内代码与注释区域；
- :mod:`~cs_text_editor.knowledge.index_manager`：增量索引、全量重建、删除同步、
  链接解析与 FTS 同步（原始笔记文件永不修改）；
- :mod:`~cs_text_editor.knowledge.query`：全文检索与结构化查询（反链 / 出链 / 标签 /
  嵌入 / 统计）。

典型用法::

    manager = IndexManager(vault_root)      # 数据库默认 <软件根>/data/index.db
    manager.rebuild()                       # 或 manager.sync() 增量同步
    with Session(manager.engine) as session:
        hits = search_notes(session, "知识 管理", vault_root=manager.vault_root)
"""

from __future__ import annotations

from cs_text_editor.knowledge.db import (
    FTS_TABLE,
    Embed,
    Link,
    Note,
    Tag,
    create_db_engine,
    default_db_path,
    init_db,
    segment_text,
    tokenize_text,
)
from cs_text_editor.knowledge.index_manager import (
    IndexManager,
    IndexStats,
    normalize_target_key,
)
from cs_text_editor.knowledge.parser import (
    Heading,
    ParsedNote,
    TagRef,
    WikiEmbed,
    WikiLink,
    decode_text,
    extract_headings,
    parse_note,
)
from cs_text_editor.knowledge.query import (
    Backlink,
    KnowledgeStats,
    NoteSummary,
    OutgoingLink,
    SearchHit,
    TagCount,
    TagNode,
    UnresolvedLink,
    backlinks,
    build_match_expression,
    get_note,
    get_note_by_path,
    list_notes,
    note_tags,
    notes_by_tag,
    outgoing_links,
    search_notes,
    stats,
    tag_tree,
    tags,
    unresolved_links,
)

__all__ = [
    "FTS_TABLE",
    "Backlink",
    "Embed",
    "Heading",
    "IndexManager",
    "IndexStats",
    "KnowledgeStats",
    "Link",
    "Note",
    "NoteSummary",
    "OutgoingLink",
    "ParsedNote",
    "SearchHit",
    "Tag",
    "TagCount",
    "TagNode",
    "TagRef",
    "UnresolvedLink",
    "WikiEmbed",
    "WikiLink",
    "backlinks",
    "build_match_expression",
    "create_db_engine",
    "decode_text",
    "default_db_path",
    "extract_headings",
    "get_note",
    "get_note_by_path",
    "init_db",
    "list_notes",
    "normalize_target_key",
    "note_tags",
    "notes_by_tag",
    "outgoing_links",
    "parse_note",
    "search_notes",
    "segment_text",
    "stats",
    "tag_tree",
    "tags",
    "tokenize_text",
    "unresolved_links",
]
