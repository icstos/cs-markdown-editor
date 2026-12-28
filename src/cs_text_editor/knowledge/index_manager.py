"""知识库索引管理：增量索引、全量重建、删除同步、链接解析与 FTS 同步。

职责边界：
- 只写 SQLite 索引，**绝不修改原始 Markdown 文件**（内容与索引彻底分离）；
- 单文件增量（:meth:`IndexManager.index_file` / :meth:`IndexManager.remove_file`）默认走
  同一套事务路径：一篇笔记的主表行、链接、嵌入、标签与 FTS 行在同一事务内整体替换，
  失败自动回滚；
- 全量同步（:meth:`IndexManager.sync`）对比文件系统与索引（大小/修改时间免读盘跳过，
  必要时比对内容哈希），只重解析变更文件；:meth:`IndexManager.rebuild` 清空后全量重建，
  作为索引损坏 / 规则升级时的兜底；
- :meth:`IndexManager.handle_change` 是 watchdog 监听回调的预留接入点：文件存在则增量
  索引，不存在则移除索引。

链接解析（对齐 Obsidian 规则）：
1. 目标名先归一化（去空白、正斜杠、去 ``.md`` 后缀、casefold）；
2. 先按「相对路径（不含扩展名）」精确匹配；
3. 再按文件名（basename，不含扩展名）匹配；同名多篇时取相对路径最短者；
4. 暂未找到目标的链接保留 ``target_id = NULL``；之后新增目标笔记时自动回填。
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from sqlalchemy import delete, text, update
from sqlmodel import Session, select

from cs_text_editor.knowledge.db import (
    Embed,
    Link,
    Note,
    Tag,
    create_db_engine,
    default_db_path,
    segment_text,
)
from cs_text_editor.knowledge.parser import ParsedNote, decode_text, parse_note
from cs_text_editor.services import shortcut
from cs_text_editor.utils import text_formats

log = logging.getLogger(__name__)

__all__ = ["IndexManager", "IndexStats", "normalize_target_key"]

#: Markdown 笔记的扩展名（小写比较）
NOTE_SUFFIX = ".md"
#: 扫描时跳过的目录名（与文件树同口径：隐藏目录 + 常见大目录）
IGNORED_DIR_NAMES = frozenset({"__pycache__", "node_modules"})
#: 内容类型
KIND_MARKDOWN = "markdown"
KIND_TEXT = "text"


@dataclass(frozen=True, slots=True)
class _SourceSpec:
    """一个索引条目实际读取内容的来源描述（普通文件 / .lnk 快捷方式统一口径）。"""

    content_path: Path
    kind: str
    is_shortcut: bool
    mtime: float
    size: int


@dataclass(slots=True)
class IndexStats:
    """一次索引批处理的统计结果。"""

    indexed: int = 0
    skipped: int = 0
    removed: int = 0
    failed: int = 0


def normalize_target_key(name: str) -> str:
    """把链接目标名归一化为可比较的键：正斜杠、去 ``./`` 前缀、去 ``.md``、casefold。"""
    key = name.strip().replace("\\", "/")
    while key.startswith("./"):
        key = key[2:]
    if key.lower().endswith(NOTE_SUFFIX):
        key = key[: -len(NOTE_SUFFIX)]
    return key.casefold()


class IndexManager:
    """知识库索引管理器：负责 Markdown 仓库 → SQLite 索引的全部写入路径。

    典型用法::

        manager = IndexManager(vault_root)   # 默认写入 <软件根>/data/index.db
        manager.rebuild()                    # 首次 / 兜底：全量重建
        manager.sync()                       # 增量同步：只重解析新增 / 修改 / 删除的文件
        manager.index_file(path)             # 单文件增量（编辑器保存后调用）
        manager.remove_file(path)            # 单文件删除
        manager.handle_change(path)          # watchdog 回调接入点
    """

    def __init__(self, vault_root: str | Path, db_path: str | Path | None = None) -> None:
        self.vault_root = Path(vault_root).resolve()
        self.db_path = Path(db_path) if db_path is not None else default_db_path()
        self.engine = create_db_engine(self.db_path)
        log.info("索引管理器已启动：库=%s 数据库=%s", self.vault_root, self.db_path)

    def close(self) -> None:
        """释放数据库引擎连接。"""
        self.engine.dispose()

    # ------------------------------------------------------------------ #
    # 扫描
    # ------------------------------------------------------------------ #
    def note_files(self) -> list[Path]:
        """列出知识库内所有可索引文件（Markdown / 可编辑文本 / 指向文本的 .lnk）。

        跳过 ``.`` 开头的隐藏目录与文件，以及与文件树同口径的忽略目录
        （``__pycache__`` / ``node_modules``）。失效的 .lnk 不收录。
        """
        if not self.vault_root.is_dir():
            return []
        files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(self.vault_root):
            dirnames[:] = sorted(
                name
                for name in dirnames
                if not name.startswith(".") and name not in IGNORED_DIR_NAMES
            )
            for name in sorted(filenames):
                if name.startswith("."):
                    continue
                candidate = Path(dirpath) / name
                if shortcut.is_shortcut(name):
                    if shortcut.resolve_text_target(str(candidate)) is not None:
                        files.append(candidate)
                elif text_formats.is_supported_text_path(str(candidate)):
                    files.append(candidate)
        files.sort(key=lambda p: p.relative_to(self.vault_root).as_posix())
        return files

    def _resolve_source(self, path: Path) -> _SourceSpec | None:
        """解析索引条目的内容来源：普通可编辑文本取自身，.lnk 取解析后的文本目标。"""
        if shortcut.is_shortcut(str(path)):
            target = shortcut.resolve_text_target(str(path))
            if not target:
                return None
            content_path = Path(target)
            is_shortcut = True
        elif text_formats.is_supported_text_path(str(path)):
            content_path = path
            is_shortcut = False
        else:
            return None

        try:
            content_stat = content_path.stat()
        except OSError:
            return None
        mtime = content_stat.st_mtime
        if is_shortcut:
            # .lnk 自身被改写（换目标）也算变更：修改时间取两者较新者
            with contextlib.suppress(OSError):
                mtime = max(mtime, path.stat().st_mtime)
        kind = KIND_MARKDOWN if text_formats.is_markdown_path(str(content_path)) else KIND_TEXT
        return _SourceSpec(
            content_path=content_path,
            kind=kind,
            is_shortcut=is_shortcut,
            mtime=mtime,
            size=content_stat.st_size,
        )

    def _abs_path(self, path: str | Path) -> Path:
        p = Path(path)
        if not p.is_absolute():
            p = self.vault_root / p
        return p

    def _relative_path(self, path: Path) -> str | None:
        """绝对路径 → 相对知识库根的 POSIX 路径；不在库内返回 None。"""
        try:
            return path.resolve().relative_to(self.vault_root).as_posix()
        except ValueError:
            log.warning("文件不在知识库目录内，忽略：%s", path)
            return None

    # ------------------------------------------------------------------ #
    # 公共写入口
    # ------------------------------------------------------------------ #
    def handle_change(self, path: str | Path) -> bool:
        """watchdog 监听接入点：文件存在则增量索引，不存在则移除索引。"""
        p = self._abs_path(path)
        if p.exists():
            return self.index_file(p)
        return self.remove_file(p)

    def index_file(self, path: str | Path, *, force: bool = False) -> bool:
        """增量索引单个 Markdown 文件。

        :param path: 文件路径（绝对路径或相对知识库根目录）
        :param force: True 时忽略哈希 / 时间戳，强制重新解析
        :return: 索引已更新返回 True；文件未变更（跳过）、非 Markdown、读取失败返回 False
        """
        p = self._abs_path(path)
        try:
            with Session(self.engine) as session:
                changed = self._index_path(session, p, force=force)
                resolved = self._resolve_links(session)
                session.commit()
        except Exception:
            log.error("索引文件失败，已回滚：%s", p, exc_info=True)
            return False
        if changed:
            log.info("增量索引完成：%s（新解析链接 %d 条）", p, resolved)
        return changed

    def remove_file(self, path: str | Path) -> bool:
        """移除单个文件在索引中的全部记录（笔记、链接、嵌入、标签、FTS）。"""
        p = self._abs_path(path)
        relative = self._relative_path(p)
        if relative is None:
            return False
        try:
            with Session(self.engine) as session:
                note = session.exec(select(Note).where(Note.relative_path == relative)).first()
                if note is None:
                    return False
                note_id = note.id
                if note_id is None:  # pragma: no cover - 主键必非空
                    return False
                self._reset_target_references(session, note_id)
                self._delete_note(session, note)
                self._resolve_links(session)
                session.commit()
        except Exception:
            log.error("移除索引失败，已回滚：%s", relative, exc_info=True)
            return False
        log.info("已移除索引：%s", relative)
        return True

    def sync(self) -> IndexStats:
        """增量同步：扫描整个知识库，只重解析新增 / 修改的文件，移除已删除文件的索引。"""
        stats = IndexStats()
        if not self.vault_root.is_dir():
            log.warning("知识库目录不存在，跳过同步：%s", self.vault_root)
            return stats

        files = self.note_files()
        try:
            with Session(self.engine) as session:
                stored = {note.relative_path: note for note in session.exec(select(Note)).all()}
                seen: set[str] = set()
                for path in files:
                    relative = path.relative_to(self.vault_root).as_posix()
                    seen.add(relative)
                    note = stored.get(relative)
                    spec = self._resolve_source(path)
                    if spec is None:
                        stats.skipped += 1
                        continue
                    if (
                        note is not None
                        and note.size == spec.size
                        and abs(note.modified_at - spec.mtime) < 1e-6
                        and note.kind == spec.kind
                    ):
                        stats.skipped += 1
                        continue
                    try:
                        with session.begin_nested():
                            changed = self._index_path(session, path, force=False)
                    except Exception:
                        log.error("同步索引文件失败：%s", relative, exc_info=True)
                        stats.failed += 1
                        continue
                    if changed:
                        stats.indexed += 1
                    else:
                        stats.skipped += 1

                for relative, note in stored.items():
                    if relative in seen:
                        continue
                    try:
                        with session.begin_nested():
                            note_id = note.id
                            if note_id is not None:
                                self._reset_target_references(session, note_id)
                            self._delete_note(session, note)
                    except Exception:
                        log.error("移除已删除文件的索引失败：%s", relative, exc_info=True)
                        stats.failed += 1
                        continue
                    stats.removed += 1

                self._resolve_links(session)
                session.commit()
        except Exception:
            log.error("增量同步失败，已回滚", exc_info=True)
            raise

        log.info(
            "增量同步完成：新增/更新 %d，未变更 %d，移除 %d，失败 %d",
            stats.indexed,
            stats.skipped,
            stats.removed,
            stats.failed,
        )
        return stats

    def rebuild(self) -> IndexStats:
        """全量重建索引：清空全部索引表后重新扫描知识库（兜底能力，可随时执行）。"""
        stats = IndexStats()
        if not self.vault_root.is_dir():
            log.warning("知识库目录不存在，跳过重建：%s", self.vault_root)
            return stats

        files = self.note_files()
        try:
            with Session(self.engine) as session:
                session.exec(delete(Embed))
                session.exec(delete(Link))
                session.exec(delete(Tag))
                session.exec(delete(Note))
                session.exec(text("DELETE FROM notefts"))
                session.flush()

                for path in files:
                    relative = path.relative_to(self.vault_root).as_posix()
                    try:
                        with session.begin_nested():
                            changed = self._index_path(session, path, force=True)
                    except Exception:
                        log.error("重建索引文件失败：%s", relative, exc_info=True)
                        stats.failed += 1
                        continue
                    if changed:
                        stats.indexed += 1
                    else:
                        stats.skipped += 1

                self._resolve_links(session)
                session.commit()
        except Exception:
            log.error("全量重建失败，已回滚", exc_info=True)
            raise

        log.info(
            "全量重建完成：索引 %d，跳过 %d，失败 %d", stats.indexed, stats.skipped, stats.failed
        )
        return stats

    # ------------------------------------------------------------------ #
    # 内部：单文件索引
    # ------------------------------------------------------------------ #
    def _index_path(self, session: Session, path: Path, *, force: bool) -> bool:
        """把单个可索引文件解析并写入索引（调用方负责事务提交与链接解析）。

        支持 Markdown、其他可编辑文本与指向可编辑文本的 .lnk 快捷方式；Markdown 才解析
        双链 / 嵌入 / 标签，其余仅进入全文索引。返回 True 表示索引已更新；False 表示
        跳过（不支持的类型 / 库外 / 未变更 / 读取失败）。
        """
        relative = self._relative_path(path)
        if relative is None:
            return False
        spec = self._resolve_source(path)
        if spec is None:
            return False

        try:
            data = spec.content_path.read_bytes()
        except OSError as exc:
            log.warning("读取文件失败，跳过：%s（%s）", relative, exc)
            return False

        content = decode_text(data)
        digest = hashlib.sha256(data).hexdigest()
        source_path = os.path.abspath(str(spec.content_path)) if spec.is_shortcut else ""
        is_markdown = spec.kind == KIND_MARKDOWN

        existing = session.exec(select(Note).where(Note.relative_path == relative)).first()
        if (
            existing is not None
            and not force
            and existing.file_hash == digest
            and existing.kind == spec.kind
            and (existing.source_path or "") == source_path
        ):
            # 内容未变（仅 mtime 变化）：只刷新元数据，不重解析
            existing.modified_at = spec.mtime
            existing.size = spec.size
            session.add(existing)
            log.debug("内容哈希未变，跳过重解析：%s", relative)
            return False

        parsed = parse_note(content) if is_markdown else ParsedNote()
        title = parsed.title or spec.content_path.stem or path.stem
        now = time.time()

        if existing is None:
            note = Note(
                relative_path=relative,
                file_name=path.name,
                title=title,
                file_hash=digest,
                modified_at=spec.mtime,
                indexed_at=now,
                size=spec.size,
                source_path=source_path,
                kind=spec.kind,
            )
        else:
            note = existing
            note.file_name = path.name
            note.title = title
            note.file_hash = digest
            note.modified_at = spec.mtime
            note.indexed_at = now
            note.size = spec.size
            note.source_path = source_path
            note.kind = spec.kind

        session.add(note)
        session.flush()
        if note.id is None:  # pragma: no cover - 自增主键必非空
            raise RuntimeError(f"笔记主键生成失败：{relative}")

        self._replace_children(session, note.id, parsed)
        self._replace_fts(
            session,
            note.id,
            title=f"{path.stem} {spec.content_path.stem}",
            body=content,
            display_title=title,
        )
        log.debug(
            "已索引 %s（%s）：链接 %d，嵌入 %d，标签 %d",
            relative,
            spec.kind,
            len(parsed.links),
            len(parsed.embeds),
            len(parsed.tags),
        )
        return True

    @staticmethod
    def _replace_children(session: Session, note_id: int, parsed: ParsedNote) -> None:
        """整体替换一篇笔记的链接 / 嵌入 / 标签行（同事务内先删后插）。"""
        session.exec(delete(Link).where(Link.source_id == note_id))
        session.exec(delete(Embed).where(Embed.source_id == note_id))
        session.exec(delete(Tag).where(Tag.note_id == note_id))

        for link in parsed.links:
            session.add(
                Link(
                    source_id=note_id,
                    target_name=link.target,
                    target_key=normalize_target_key(link.target),
                    heading=link.heading,
                    block=link.block,
                    alias=link.alias,
                    line=link.line,
                )
            )
        for embed in parsed.embeds:
            session.add(
                Embed(
                    source_id=note_id,
                    target_name=embed.target,
                    target_key=normalize_target_key(embed.target),
                    heading=embed.heading,
                    block=embed.block,
                    alias=embed.alias,
                    line=embed.line,
                )
            )

        seen: set[str] = set()
        for tag in parsed.tags:
            if tag.name in seen:
                continue
            seen.add(tag.name)
            session.add(Tag(note_id=note_id, name=tag.name, line=tag.line))

    @staticmethod
    def _replace_fts(
        session: Session,
        note_id: int,
        *,
        title: str,
        body: str,
        display_title: str,
    ) -> None:
        """整体替换一篇笔记的 FTS 行（rowid = note.id）。

        标题列同时写入文件名与展示标题（都参与检索且权重更高）；正文列为完整原文
        分词结果——包含代码块、行内代码与注释，满足「全文搜索能搜到」的要求。
        """
        session.exec(text("DELETE FROM notefts WHERE rowid = :id"), params={"id": note_id})
        session.exec(
            text("INSERT INTO notefts(rowid, title, body) VALUES (:id, :title, :body)"),
            params={
                "id": note_id,
                "title": segment_text(f"{title} {display_title}"),
                "body": segment_text(body),
            },
        )

    @staticmethod
    def _delete_note(session: Session, note: Note) -> None:
        """删除一篇笔记及其子表行与 FTS 行。"""
        note_id = note.id
        if note_id is None:  # pragma: no cover
            return
        session.exec(delete(Link).where(Link.source_id == note_id))
        session.exec(delete(Embed).where(Embed.source_id == note_id))
        session.exec(delete(Tag).where(Tag.note_id == note_id))
        session.exec(text("DELETE FROM notefts WHERE rowid = :id"), params={"id": note_id})
        session.delete(note)

    @staticmethod
    def _reset_target_references(session: Session, note_id: int) -> None:
        """笔记被删除后，把所有指向它的链接 / 嵌入目标重置为未解析。"""
        session.exec(update(Link).where(Link.target_id == note_id).values(target_id=None))
        session.exec(update(Embed).where(Embed.target_id == note_id).values(target_id=None))

    # ------------------------------------------------------------------ #
    # 内部：链接解析
    # ------------------------------------------------------------------ #
    @staticmethod
    def _resolve_links(session: Session) -> int:
        """为尚未解析的链接 / 嵌入回填 ``target_id``，返回本次新解析的条数。

        解析顺序（对齐 Obsidian）：完整相对路径（去扩展名、忽略大小写）优先；
        否则按文件名匹配，同名多篇取相对路径最短者。已解析的记录不重复处理。
        """
        notes = session.exec(select(Note)).all()
        if not notes:
            return 0

        exact: dict[str, int] = {}
        best_base: dict[str, tuple[int, str, int]] = {}
        shortcut_aliases: list[tuple[set[str], tuple[int, str, int]]] = []
        for note in notes:
            if note.id is None:  # pragma: no cover
                continue
            if (note.kind or KIND_MARKDOWN) != KIND_MARKDOWN:
                continue  # 文本文件 / 指向文本的快捷方式不参与双链目标解析
            rel_key = normalize_target_key(note.relative_path)
            exact[rel_key] = note.id
            base_key = normalize_target_key(PurePosixPath(note.relative_path).name)
            candidate = (len(note.relative_path), note.relative_path, note.id)
            current = best_base.get(base_key)
            if current is None or candidate[:2] < current[:2]:
                best_base[base_key] = candidate
            if note.source_path:
                # 快捷方式：快捷方式名（去 .lnk）与目标文件名都可作为链接目标
                shortcut_aliases.append(
                    (
                        {
                            normalize_target_key(
                                PurePosixPath(note.relative_path).with_suffix("").as_posix()
                            ),
                            normalize_target_key(PurePosixPath(note.source_path).stem),
                        },
                        candidate,
                    )
                )
        for alias_keys, alias_candidate in shortcut_aliases:
            for key in alias_keys:
                if not key:
                    continue
                exact.setdefault(key, alias_candidate[2])
                current = best_base.get(key)
                if current is None or alias_candidate[:2] < current[:2]:
                    best_base[key] = alias_candidate

        resolved = 0
        for model in (Link, Embed):
            pending = session.exec(select(model).where(model.target_id.is_(None))).all()
            for row in pending:
                target_id = exact.get(row.target_key)
                if target_id is None:
                    best = best_base.get(row.target_key)
                    target_id = best[2] if best is not None else None
                if target_id is not None:
                    row.target_id = target_id
                    session.add(row)
                    resolved += 1
        if resolved:
            session.flush()
        return resolved
