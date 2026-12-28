"""知识库服务门面：为 UI 层（侧边栏全局搜索 / 大纲面板 / 语法补全）提供按工作区缓存的索引访问。

设计要点：
- **懒加载**：``knowledge`` 包（sqlmodel / sqlalchemy）只在真正用到时导入，不拖慢软件启动。
- **单活动工作区**：索引库固定为 ``<软件根>/data/index.db``，同一时刻只服务一个工作区根；
  切换根目录时旧服务关闭，新服务首次同步会清掉旧工作区遗留的索引行。
- **线程安全**：搜索 / 大纲 / 补全可能来自后台线程或 UI 线程；所有入口用可重入锁串行化，
  SQLModel 会话短生命周期，引擎连接 ``check_same_thread=False`` + WAL。
- **可测**：``KnowledgeService`` 可直接用临时目录 + 指定 ``db_path`` 构造；
  ``get_knowledge_service`` 是全局按根缓存的便捷入口，测试可 ``reset_knowledge_services()``。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

log = logging.getLogger(__name__)

__all__ = [
    "CompletionChoice",
    "KnowledgeHit",
    "KnowledgeService",
    "LinkItem",
    "get_knowledge_service",
    "reset_knowledge_services",
    "resolve_vault_root",
]

#: 环境变量：覆盖默认索引库路径（测试用，避免污染真实的 data/index.db）
ENV_DB_PATH = "CS_TEXT_EDITOR_KNOWLEDGE_DB"

#: 同步节流窗口（秒）：搜索逐字触发时不必每次全量 stat 扫描
_SYNC_MAX_AGE = 0.3
#: 侧栏摘要 / 大纲摘录的最大字符数
_EXCERPT_LIMIT = 120


# --------------------------------------------------------------------------- #
# 纯数据模型（UI 直接消费，不依赖 knowledge 包）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class KnowledgeHit:
    """一条全局搜索命中（笔记级，附可直接打开的绝对路径）。"""

    note_id: int
    relative_path: str
    file_name: str
    title: str
    score: float
    line: int | None
    snippet: str
    open_path: str
    is_shortcut: bool = False
    kind: str = "markdown"


@dataclass(frozen=True, slots=True)
class LinkItem:
    """大纲面板「反向链接 / 出链」列表项（纯展示数据 + 跳转目标）。"""

    kind: str  # "backlink" | "outgoing"
    title: str
    detail: str
    line: int  # 1 起始行号（反向链接=来源行；出链=当前文档中的行）
    open_path: str | None  # 可打开的绝对路径；None 表示目标笔记尚未创建
    target_name: str = ""
    heading: str | None = None
    block: str | None = None
    alias: str | None = None
    is_embed: bool = False


@dataclass(frozen=True, slots=True)
class CompletionChoice:
    """语法补全候选项：``label`` 展示、``insert`` 实际插入文本、``detail`` 辅助说明。"""

    label: str
    insert: str
    detail: str = ""


# --------------------------------------------------------------------------- #
# 工作区根解析
# --------------------------------------------------------------------------- #
def resolve_vault_root(workspace_folder: str | None, file_path: str | None) -> str | None:
    """解析知识库根目录：显式工作区优先，否则退回当前文件所在目录；都没有返回 None。"""
    if workspace_folder and os.path.isdir(workspace_folder):
        return os.path.abspath(workspace_folder)
    if file_path:
        return os.path.dirname(os.path.abspath(file_path))
    return None


def _open_path(root_dir: str, relative_path: str, source_path: str) -> str:
    """索引行 → 可打开的绝对路径（快捷方式用目标路径，普通文件用库内路径）。"""
    if source_path:
        return source_path
    return os.path.join(root_dir, *PurePosixPath(relative_path).parts)


# --------------------------------------------------------------------------- #
# 服务
# --------------------------------------------------------------------------- #
class KnowledgeService:
    """单个工作区根的知识库访问服务（懒建 IndexManager + 缓存补全候选）。"""

    def __init__(self, root_dir: str | Path, db_path: str | Path | None = None) -> None:
        self.root_dir = os.path.abspath(str(root_dir))
        override = os.environ.get(ENV_DB_PATH)
        if db_path is not None:
            self.db_path: Path | None = Path(db_path)
        elif override:
            self.db_path = Path(override)
        else:
            self.db_path = None
        self._lock = threading.RLock()
        self._manager: Any = None
        self._last_sync = 0.0
        self._caches_ready = False
        self._note_choices: tuple[CompletionChoice, ...] = ()
        self._tag_choices: tuple[CompletionChoice, ...] = ()
        self._targets: dict[str, str] = {}
        self._target_rels: dict[str, str] = {}
        self._headings_cache: dict[str, tuple[CompletionChoice, ...]] = {}

    # ------------------------------------------------------------------ #
    # 生命周期 / 同步
    # ------------------------------------------------------------------ #
    def close(self) -> None:
        """释放底层数据库连接。"""
        with self._lock:
            if self._manager is not None:
                self._manager.close()
                self._manager = None
            self._caches_ready = False

    def _get_manager(self) -> Any:
        if self._manager is None:
            from cs_text_editor.knowledge.index_manager import IndexManager

            self._manager = IndexManager(self.root_dir, self.db_path)
        return self._manager

    def sync(self) -> None:
        """强制增量同步索引（文件系统 → FTS/链接/标签表）并刷新内存缓存。"""
        with self._lock:
            self._sync_locked(max_age=None)

    def _sync_locked(self, *, max_age: float | None) -> None:
        manager = self._get_manager()
        now = time.monotonic()
        if max_age is not None and self._caches_ready and now - self._last_sync <= max_age:
            return
        manager.sync()
        self._last_sync = now
        self._refresh_caches_locked(manager)

    def _refresh_caches_locked(self, manager: Any) -> None:
        """同步后重建补全候选与目标解析缓存（一次全表读取，千级笔记 < 5ms）。"""
        from sqlmodel import Session, select

        from cs_text_editor.knowledge.db import Note
        from cs_text_editor.knowledge.index_manager import normalize_target_key

        with Session(manager.engine) as session:
            notes = session.exec(select(Note).order_by(Note.relative_path)).all()

        markdown_notes = [n for n in notes if (n.kind or "markdown") == "markdown"]
        # 重名目标（同名文件）插入相对路径更稳妥：先统计插入名出现次数
        insert_names: dict[str, str] = {}
        counts: dict[str, int] = {}
        for note in markdown_notes:
            rel = note.relative_path
            insert = Path(note.source_path).stem if note.source_path else PurePosixPath(rel).stem
            insert_names[rel] = insert
            key = insert.casefold()
            counts[key] = counts.get(key, 0) + 1

        choices: list[CompletionChoice] = []
        targets: dict[str, str] = {}
        target_rels: dict[str, str] = {}
        targets_rank: dict[str, tuple[int, str]] = {}
        for note in markdown_notes:
            rel = note.relative_path
            open_path = _open_path(self.root_dir, rel, note.source_path or "")
            insert = insert_names[rel]
            if counts.get(insert.casefold(), 0) > 1:
                insert = PurePosixPath(rel).with_suffix("").as_posix()
            # 展示名 = 插入名（用户输入的笔记名）：候选列表里的文字必须与输入 /
            # 插入结果一致。曾用 H1 标题当 label，输入 `[[人` 命中 人生指南.md 却显示
            # 标题「1、搞钱」——看起来与输入毫无关系（Tab 插入又是对的：insert 正确）。
            choices.append(CompletionChoice(label=insert, insert=insert, detail=rel))

            rank = (len(rel), open_path)
            keys = {normalize_target_key(rel)}
            keys.add(normalize_target_key(PurePosixPath(rel).name))
            if note.source_path:
                keys.add(normalize_target_key(Path(note.source_path).stem))
            for key in keys:
                if not key:
                    continue
                if key not in targets or rank < targets_rank.get(key, (1 << 30, "")):
                    targets[key] = open_path
                    target_rels[key] = rel
                    targets_rank[key] = rank

        self._note_choices = tuple(choices)
        self._targets = targets
        self._target_rels = target_rels
        self._headings_cache = {}

        # 标签候选（全库标签云，按笔记数降序）
        tags: list[CompletionChoice] = []
        try:
            from cs_text_editor.knowledge.query import tags as q_tags

            with Session(manager.engine) as session:
                for item in q_tags(session):
                    tags.append(
                        CompletionChoice(
                            label=f"#{item.name}",
                            insert=item.name,
                            detail=f"{item.note_count} 篇",
                        )
                    )
        except Exception:  # pragma: no cover - 标签缓存失败不影响搜索 / 补全主链路
            log.warning("刷新标签补全缓存失败", exc_info=True)
        self._tag_choices = tuple(tags)
        self._caches_ready = True

    def _ensure_caches_locked(self) -> None:
        """确保缓存可用且不过期（补全连续输入时最多每 3 秒扫一次文件系统）。"""
        self._sync_locked(max_age=3.0)

    # ------------------------------------------------------------------ #
    # 全局搜索
    # ------------------------------------------------------------------ #
    def search(self, query: str, *, limit: int = 200) -> list[KnowledgeHit]:
        """基于 FTS5 全文索引搜索（命中笔记级，附可打开路径；节流同步索引）。"""
        text_query = (query or "").strip()
        if not text_query:
            return []
        with self._lock:
            self._sync_locked(max_age=_SYNC_MAX_AGE)
            manager = self._get_manager()
            from sqlmodel import Session

            from cs_text_editor.knowledge.query import search_notes

            with Session(manager.engine) as session:
                hits = search_notes(session, text_query, vault_root=manager.vault_root, limit=limit)
            results: list[KnowledgeHit] = []
            seen_paths: set[str] = set()
            for hit in hits:
                open_path = _open_path(self.root_dir, hit.relative_path, hit.source_path)
                # 快捷方式指向库内文件时可能与原文件同时命中：按实际打开路径去重（保留高相关度者）
                path_key = os.path.normcase(os.path.abspath(open_path))
                if path_key in seen_paths:
                    continue
                seen_paths.add(path_key)
                results.append(
                    KnowledgeHit(
                        note_id=hit.note_id,
                        relative_path=hit.relative_path,
                        file_name=hit.file_name,
                        title=hit.title,
                        score=hit.score,
                        line=hit.line,
                        snippet=hit.snippet,
                        open_path=open_path,
                        is_shortcut=bool(hit.source_path),
                        kind=hit.kind,
                    )
                )
            return results

    # ------------------------------------------------------------------ #
    # 大纲面板：反向链接 / 出链
    # ------------------------------------------------------------------ #
    def _note_for_file_locked(self, session: Any, file_path: str) -> Any:
        from sqlmodel import select

        from cs_text_editor.knowledge.db import Note

        abs_path = os.path.abspath(str(file_path))
        try:
            relative = (
                Path(abs_path).resolve().relative_to(Path(self.root_dir).resolve()).as_posix()
            )
        except ValueError:
            relative = None
        if relative:
            note = session.exec(select(Note).where(Note.relative_path == relative)).first()
            if note is not None:
                return note
        # 快捷方式打开的是目标文件：按 source_path 反查对应的快捷方式索引行
        target_key = os.path.normcase(abs_path)
        for note in session.exec(select(Note).where(Note.source_path != "")).all():
            if os.path.normcase(os.path.abspath(note.source_path)) == target_key:
                return note
        return None

    def link_panel(self, view: str, file_path: str | None) -> list[LinkItem]:
        """读取当前文档的「反向链接」或「出链」列表；``view`` ∈ ``backlinks`` / ``outgoing``。"""
        if not file_path or view not in ("backlinks", "outgoing"):
            return []
        with self._lock:
            self._sync_locked(max_age=None)
            manager = self._get_manager()
            from sqlmodel import Session, select

            from cs_text_editor.knowledge.db import Note
            from cs_text_editor.knowledge.query import backlinks as q_backlinks
            from cs_text_editor.knowledge.query import outgoing_links as q_outgoing

            with Session(manager.engine) as session:
                note = self._note_for_file_locked(session, file_path)
                if note is None or note.id is None:
                    return []
                if view == "backlinks":
                    return self._backlink_items_locked(session, note, q_backlinks, select, Note)
                return self._outgoing_items_locked(session, note, q_outgoing, select, Note)

    def outgoing_from_text(self, _file_path: str | None, text: str) -> list[LinkItem]:
        """按编辑器当前正文实时解析出链（未保存的编辑也能即时呈现）。

        语法排除规则与索引层共用 ``knowledge.parser.parse_note``（代码块 / 行内代码 / 注释
        里的 ``[[...]]`` 不算链接）；目标解析走同步时缓存的目标表（不查库、不扫盘）。
        """
        from cs_text_editor.knowledge.index_manager import normalize_target_key
        from cs_text_editor.knowledge.parser import parse_note

        with self._lock:
            self._ensure_caches_locked()
            targets = self._targets
            target_rels = self._target_rels

        parsed = parse_note(text or "")
        items: list[LinkItem] = []
        for link in parsed.links:
            key = normalize_target_key(link.target)
            items.append(
                LinkItem(
                    kind="outgoing",
                    title=link.alias or link.target,
                    detail=target_rels.get(key, ""),
                    line=link.line,
                    open_path=targets.get(key),
                    target_name=link.target,
                    heading=link.heading,
                    block=link.block,
                    alias=link.alias,
                    is_embed=False,
                )
            )
        for embed in parsed.embeds:
            key = normalize_target_key(embed.target)
            items.append(
                LinkItem(
                    kind="outgoing",
                    title=embed.alias or embed.target,
                    detail=target_rels.get(key, ""),
                    line=embed.line,
                    open_path=targets.get(key),
                    target_name=embed.target,
                    heading=embed.heading,
                    block=embed.block,
                    alias=embed.alias,
                    is_embed=True,
                )
            )
        items.sort(key=lambda item: (item.line, item.is_embed))
        return items

    def _backlink_items_locked(
        self,
        session: Any,
        note: Any,
        q_backlinks: Any,
        select: Any,
        note_model: Any,
    ) -> list[LinkItem]:
        refs = q_backlinks(session, note.id, include_embeds=True)
        source_rels = {ref.source_path for ref in refs}
        sources: dict[str, Any] = {}
        if source_rels:
            rows = session.exec(
                select(note_model).where(note_model.relative_path.in_(source_rels))
            ).all()
            sources = {row.relative_path: row for row in rows}

        items: list[LinkItem] = []
        for ref in refs:
            source = sources.get(ref.source_path)
            source_open = _open_path(
                self.root_dir,
                ref.source_path,
                (source.source_path or "") if source is not None else "",
            )
            excerpt = self._line_excerpt(source_open, ref.line)
            items.append(
                LinkItem(
                    kind="backlink",
                    title=source.file_name if source is not None else Path(ref.source_path).name,
                    detail=excerpt,
                    line=ref.line,
                    open_path=source_open,
                    heading=ref.heading,
                    block=ref.block,
                    alias=ref.alias,
                    is_embed=ref.is_embed,
                )
            )
        return items

    def _outgoing_items_locked(
        self,
        session: Any,
        note: Any,
        q_outgoing: Any,
        select: Any,
        note_model: Any,
    ) -> list[LinkItem]:
        outgoing = q_outgoing(session, note.id)
        target_rels = {link.target_path for link in outgoing if link.target_path}
        targets: dict[str, Any] = {}
        if target_rels:
            rows = session.exec(
                select(note_model).where(note_model.relative_path.in_(target_rels))
            ).all()
            targets = {row.relative_path: row for row in rows}

        items: list[LinkItem] = []
        for link in outgoing:
            target_row = targets.get(link.target_path) if link.target_path else None
            open_path: str | None = None
            if link.target_path:
                open_path = _open_path(
                    self.root_dir,
                    link.target_path,
                    (target_row.source_path or "") if target_row is not None else "",
                )
            display = link.alias or link.target_name
            items.append(
                LinkItem(
                    kind="outgoing",
                    title=display,
                    detail=link.target_path or "",
                    line=link.line,
                    open_path=open_path,
                    target_name=link.target_name,
                    heading=link.heading,
                    block=link.block,
                    alias=link.alias,
                    is_embed=link.is_embed,
                )
            )
        return items

    # ------------------------------------------------------------------ #
    # 语法补全候选（内存缓存，UI 线程可直接读）
    # ------------------------------------------------------------------ #
    def note_choices(self) -> tuple[CompletionChoice, ...]:
        """全部 Markdown 笔记候选（标题 / 插入名 / 相对路径）。"""
        with self._lock:
            self._ensure_caches_locked()
            return self._note_choices

    def tag_choices(self) -> tuple[CompletionChoice, ...]:
        """全库标签候选（按使用笔记数降序）。"""
        with self._lock:
            self._ensure_caches_locked()
            return self._tag_choices

    def heading_choices(self, note_name: str) -> tuple[CompletionChoice, ...]:
        """目标笔记的标题候选（供 ``[[笔记#`` 补全）；目标不存在返回空元组。"""
        key = (note_name or "").strip().casefold()
        if not key:
            return ()
        with self._lock:
            self._ensure_caches_locked()
            from cs_text_editor.knowledge.index_manager import normalize_target_key

            open_path = self._targets.get(normalize_target_key(note_name))
            if not open_path:
                return ()
            cached = self._headings_cache.get(open_path)
            if cached is not None:
                return cached
            try:
                raw = Path(open_path).read_bytes()
            except OSError:
                return ()
            from cs_text_editor.knowledge.parser import decode_text, extract_headings

            choices = tuple(
                CompletionChoice(
                    label=heading.text, insert=heading.text, detail=f"H{heading.level}"
                )
                for heading in extract_headings(decode_text(raw))
            )
            self._headings_cache[open_path] = choices
            return choices

    # ------------------------------------------------------------------ #
    # 小工具
    # ------------------------------------------------------------------ #
    @staticmethod
    def _line_excerpt(open_path: str, line_no: int) -> str:
        """读取文件第 line_no 行（1 起始）作为摘要文本；失败返回空串。"""
        if not open_path or line_no < 1:
            return ""
        try:
            raw = Path(open_path).read_bytes()
        except OSError:
            return ""
        from cs_text_editor.knowledge.parser import decode_text

        lines = decode_text(raw).replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if line_no > len(lines):
            return ""
        text = lines[line_no - 1].strip()
        if len(text) > _EXCERPT_LIMIT:
            text = text[: _EXCERPT_LIMIT - 1] + "…"
        return text


# --------------------------------------------------------------------------- #
# 全局服务注册表（按工作区根缓存；单活动工作区）
# --------------------------------------------------------------------------- #
_HUB_LOCK = threading.RLock()
_SERVICES: dict[str, KnowledgeService] = {}


def get_knowledge_service(root_dir: str | Path | None) -> KnowledgeService | None:
    """返回 root_dir 对应的 KnowledgeService（懒创建；切换根时关闭旧根服务）。"""
    if not root_dir:
        return None
    root = os.path.abspath(str(root_dir))
    if not os.path.isdir(root):
        return None
    key = os.path.normcase(root)
    with _HUB_LOCK:
        existing = _SERVICES.get(key)
        if existing is not None:
            return existing
        for other_key, other in list(_SERVICES.items()):
            if other_key != key:
                other.close()
                del _SERVICES[other_key]
        service = KnowledgeService(root)
        _SERVICES[key] = service
        return service


def reset_knowledge_services() -> None:
    """关闭并清空全部缓存服务（测试隔离用）。"""
    with _HUB_LOCK:
        for service in _SERVICES.values():
            service.close()
        _SERVICES.clear()
