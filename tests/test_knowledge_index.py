"""知识库索引管理测试：全量重建、增量索引、删除同步、链接解析、事务隔离与数据分离原则。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from cs_text_editor._paths import project_root
from cs_text_editor.knowledge import index_manager as index_manager_module
from cs_text_editor.knowledge.db import Embed, Link, Note, Tag, default_db_path
from cs_text_editor.knowledge.index_manager import IndexManager, normalize_target_key
from cs_text_editor.knowledge.parser import ParsedNote, parse_note
from cs_text_editor.knowledge.query import (
    get_note_by_path,
    outgoing_links,
    search_notes,
    unresolved_links,
)


def _write(root: Path, relative: str, content: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture()
def vault(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    _write(root, "index.md", "# 首页\n\n[[连接两篇笔记]] [[不存在]] #知识库\n")
    _write(root, "连接两篇笔记.md", "# 连接两篇笔记\n\n[[首页|回到第一页]] ![[嵌入目标]]\n")
    _write(root, "子目录/嵌入目标.md", "# 嵌入目标\n\n正文 #标签\n")
    return root


@pytest.fixture()
def manager(vault: Path, tmp_path: Path):  # type: ignore[no-untyped-def]
    instance = IndexManager(vault, tmp_path / "data" / "index.db")
    yield instance
    instance.close()


def _count(manager: IndexManager, model: type) -> int:  # type: ignore[type-arg]
    with Session(manager.engine) as session:
        return len(session.exec(select(model)).all())


def _fts_count(manager: IndexManager) -> int:
    with Session(manager.engine) as session:
        return int(session.exec(text("SELECT count(*) FROM notefts")).one()[0])


class TestDatabaseSetup:
    def test_default_db_path_is_under_software_data_dir(self) -> None:
        path = default_db_path()
        assert path == project_root() / "data" / "index.db"
        assert path.parent.name == "data"

    def test_engine_enables_wal_and_foreign_keys(self, manager: IndexManager) -> None:
        with manager.engine.connect() as connection:
            assert connection.execute(text("PRAGMA journal_mode")).scalar() == "wal"
            assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1

    def test_database_file_created_outside_vault(self, manager: IndexManager, vault: Path) -> None:
        assert manager.db_path.is_file()
        assert vault not in manager.db_path.parents

    def test_foreign_key_constraint_enforced(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            session.add(Link(source_id=99999, target_name="x"))
            with pytest.raises(IntegrityError):
                session.commit()


class TestRebuild:
    def test_rebuild_creates_all_index_rows(self, manager: IndexManager) -> None:
        stats = manager.rebuild()
        assert (stats.indexed, stats.skipped, stats.removed, stats.failed) == (3, 0, 0, 0)

        with Session(manager.engine) as session:
            notes = {note.relative_path: note for note in session.exec(select(Note)).all()}
        assert set(notes) == {"index.md", "连接两篇笔记.md", "子目录/嵌入目标.md"}
        assert notes["子目录/嵌入目标.md"].file_name == "嵌入目标.md"
        assert notes["子目录/嵌入目标.md"].title == "嵌入目标"

        assert _count(manager, Link) == 3
        assert _count(manager, Embed) == 1
        assert _count(manager, Tag) == 2
        assert _fts_count(manager) == 3

    def test_metadata_fields(self, manager: IndexManager, vault: Path) -> None:
        manager.rebuild()
        source = vault / "index.md"
        raw = source.read_bytes()
        stat = source.stat()
        with Session(manager.engine) as session:
            note = get_note_by_path(session, "index.md")
        assert note is not None
        assert note.file_name == "index.md"
        assert note.title == "首页"
        assert note.file_hash == hashlib.sha256(raw).hexdigest()
        assert note.modified_at == pytest.approx(stat.st_mtime)
        assert note.size == stat.st_size
        assert note.indexed_at > 0

    def test_rebuild_never_modifies_source_files(self, manager: IndexManager, vault: Path) -> None:
        snapshot = {
            path: (path.read_bytes(), path.stat().st_mtime_ns) for path in vault.rglob("*.md")
        }
        manager.rebuild()
        for path, (raw, mtime_ns) in snapshot.items():
            assert path.read_bytes() == raw
            assert path.stat().st_mtime_ns == mtime_ns
        assert sorted(p.name for p in vault.rglob("*") if p.is_file()) == [
            "index.md",
            "嵌入目标.md",
            "连接两篇笔记.md",
        ]

    def test_rebuild_removes_stale_rows_and_is_repeatable(
        self, manager: IndexManager, vault: Path
    ) -> None:
        manager.rebuild()
        (vault / "子目录" / "嵌入目标.md").unlink()
        stats = manager.rebuild()
        assert stats.indexed == 2
        assert _count(manager, Note) == 2
        assert _fts_count(manager) == 2
        with Session(manager.engine) as session:
            assert all(
                hit.relative_path != "子目录/嵌入目标.md"
                for hit in search_notes(session, "嵌入目标")
            )
            assert search_notes(session, "知识库")

        again = manager.rebuild()
        assert again.indexed == 2
        assert _count(manager, Note) == 2

    def test_hidden_and_unsupported_files_ignored(self, manager: IndexManager, vault: Path) -> None:
        _write(vault, ".hidden/hidden.md", "[[隐藏]] #隐藏标签")
        _write(vault, ".secret.md", "[[点文件]]")
        _write(vault, "notes.txt", "[[文本]] #文本标签")
        _write(vault, "image.png", "not an image")
        manager.rebuild()
        with Session(manager.engine) as session:
            notes = {note.relative_path: note for note in session.exec(select(Note)).all()}
        # 隐藏文件 / 二进制（图片）不索引；其他可编辑文本进全文索引（不解析笔记语法）
        assert set(notes) == {"index.md", "连接两篇笔记.md", "子目录/嵌入目标.md", "notes.txt"}
        assert notes["notes.txt"].kind == "text"
        with Session(manager.engine) as session:
            source = notes["notes.txt"]
            assert session.exec(select(Link).where(Link.source_id == source.id)).all() == []
            assert session.exec(select(Tag).where(Tag.note_id == source.id)).all() == []
        assert all(not p.name.startswith(".") for p in manager.note_files())

    def test_database_can_be_deleted_and_rebuilt(
        self, manager: IndexManager, vault: Path, tmp_path: Path
    ) -> None:
        manager.rebuild()
        manager.close()
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(manager.db_path) + suffix)
            if candidate.exists():
                candidate.unlink()

        fresh = IndexManager(vault, tmp_path / "data" / "index.db")
        try:
            stats = fresh.rebuild()
            assert stats.indexed == 3
            with Session(fresh.engine) as session:
                assert search_notes(session, "知识库")
        finally:
            fresh.close()


class TestIncremental:
    def test_unchanged_file_skipped_then_changed_reindexed(
        self, manager: IndexManager, vault: Path
    ) -> None:
        target = vault / "index.md"
        assert manager.index_file(target) is True
        assert manager.index_file(target) is False

        _write(vault, "index.md", "# 首页\n\n[[新目标]] #新标签\n")
        assert manager.index_file(target) is True

        with Session(manager.engine) as session:
            note = get_note_by_path(session, "index.md")
            assert note is not None and note.id is not None
            links = session.exec(select(Link).where(Link.source_id == note.id)).all()
            tags = session.exec(select(Tag).where(Tag.note_id == note.id)).all()
            assert [link.target_name for link in links] == ["新目标"]
            assert [tag.name for tag in tags] == ["新标签"]
            assert search_notes(session, "新标签")

        # 再次索引时旧链接/标签不会重复累积
        manager.index_file(target, force=True)
        with Session(manager.engine) as session:
            note = get_note_by_path(session, "index.md")
            assert note is not None
            assert len(session.exec(select(Link).where(Link.source_id == note.id)).all()) == 1
            assert len(session.exec(select(Tag).where(Tag.note_id == note.id)).all()) == 1

    def test_invalid_targets_return_false(
        self, manager: IndexManager, vault: Path, tmp_path: Path
    ) -> None:
        image = _write(vault, "cover.png", "not an image")
        outside = _write(tmp_path, "outside.md", "[[库外]] #库外标签")
        assert manager.index_file(image) is False
        assert manager.index_file(outside) is False
        with Session(manager.engine) as session:
            assert session.exec(select(Note)).all() == []

    def test_relative_path_accepted(self, manager: IndexManager) -> None:
        assert manager.index_file("子目录/嵌入目标.md") is True
        with Session(manager.engine) as session:
            assert get_note_by_path(session, "子目录/嵌入目标.md") is not None

    def test_remove_file_cleans_rows_and_resets_targets(
        self, manager: IndexManager, vault: Path
    ) -> None:
        manager.rebuild()
        target = vault / "子目录" / "嵌入目标.md"
        assert manager.remove_file(target) is True
        assert manager.remove_file(target) is False

        with Session(manager.engine) as session:
            assert get_note_by_path(session, "子目录/嵌入目标.md") is None
            embeds = session.exec(select(Embed)).all()
            assert len(embeds) == 1
            assert embeds[0].target_id is None
            unresolved_names = {item.target_name for item in unresolved_links(session)}
            assert "嵌入目标" in unresolved_names
        assert _fts_count(manager) == 2

        # 目标重新出现后，未解析的嵌入自动重新解析
        _write(vault, "子目录/嵌入目标.md", "# 嵌入目标\n\n回来了")
        assert manager.index_file(target) is True
        with Session(manager.engine) as session:
            embeds = session.exec(select(Embed)).all()
            assert embeds[0].target_id is not None
            assert "嵌入目标" not in {item.target_name for item in unresolved_links(session)}


class TestLinkResolution:
    def test_pending_link_resolves_when_target_created(
        self, manager: IndexManager, vault: Path
    ) -> None:
        source = _write(vault, "source.md", "[[后来出现的笔记]]")
        manager.rebuild()
        with Session(manager.engine) as session:
            source_note = get_note_by_path(session, "source.md")
            assert source_note is not None and source_note.id is not None
            source_id = source_note.id
            link = session.exec(select(Link).where(Link.source_id == source_id)).one()
            assert link.target_id is None
            assert {item.target_name for item in unresolved_links(session)} >= {"后来出现的笔记"}

        target = _write(vault, "后来出现的笔记.md", "# 后续\n\n内容")
        assert manager.index_file(target) is True
        with Session(manager.engine) as session:
            link = session.exec(select(Link).where(Link.source_id == source_id)).one()
            target_note = get_note_by_path(session, "后来出现的笔记.md")
            assert target_note is not None and link.target_id == target_note.id
        assert source.exists()

    def test_resolution_prefers_exact_path_then_shortest_basename(
        self, vault: Path, tmp_path: Path
    ) -> None:
        _write(vault, "a/dup.md", "# dup a")
        _write(vault, "b/dup.md", "# dup b")
        _write(vault, "deep/x/uniq.md", "# uniq")
        _write(vault, "Root.md", "# Root")
        _write(
            vault,
            "source.md",
            "[[dup]] [[b/dup]] [[uniq]] [[ROOT]] [[root.md]] [[deep/x/uniq]] [[missing]]",
        )
        instance = IndexManager(vault, tmp_path / "index.db")
        try:
            instance.rebuild()
            with Session(instance.engine) as session:
                source = get_note_by_path(session, "source.md")
                assert source is not None and source.id is not None
                resolved = [
                    (item.target_name, item.target_path)
                    for item in outgoing_links(session, source.id)
                ]
            assert resolved == [
                ("dup", "a/dup.md"),
                ("b/dup", "b/dup.md"),
                ("uniq", "deep/x/uniq.md"),
                ("ROOT", "Root.md"),
                ("root.md", "Root.md"),
                ("deep/x/uniq", "deep/x/uniq.md"),
                ("missing", None),
            ]
        finally:
            instance.close()

    def test_normalize_target_key(self) -> None:
        assert normalize_target_key("  ./Folder\\Note.MD ") == "folder/note"
        assert normalize_target_key("笔记") == "笔记"


class TestSync:
    def test_sync_indexes_new_updates_modified_removes_deleted(
        self, manager: IndexManager, vault: Path
    ) -> None:
        manager.rebuild()

        _write(vault, "new.md", "# 新笔记\n\n[[index]]")
        _write(vault, "连接两篇笔记.md", "# 连接两篇笔记\n\n内容已更新，长度变化。 [[index]]")
        (vault / "子目录" / "嵌入目标.md").unlink()

        stats = manager.sync()
        assert stats.indexed == 2
        assert stats.removed == 1
        assert stats.skipped == 1
        assert stats.failed == 0

        with Session(manager.engine) as session:
            notes = {note.relative_path for note in session.exec(select(Note)).all()}
            assert notes == {"index.md", "new.md", "连接两篇笔记.md"}
            new_note = get_note_by_path(session, "new.md")
            assert new_note is not None and new_note.id is not None
            outgoing = outgoing_links(session, new_note.id)
            assert [(item.target_name, item.target_path) for item in outgoing] == [
                ("index", "index.md")
            ]
            assert "嵌入目标" not in {item.target_name for item in unresolved_links(session)}
        assert _fts_count(manager) == 3

    def test_sync_skips_hash_unchanged_when_only_mtime_changes(
        self, manager: IndexManager, vault: Path
    ) -> None:
        manager.rebuild()
        target = vault / "连接两篇笔记.md"
        with Session(manager.engine) as session:
            before = get_note_by_path(session, "连接两篇笔记.md")
            assert before is not None
            indexed_at_before = before.indexed_at
        new_mtime = target.stat().st_mtime + 100
        os.utime(target, (new_mtime, new_mtime))

        stats = manager.sync()
        assert (stats.indexed, stats.skipped, stats.removed) == (0, 3, 0)
        with Session(manager.engine) as session:
            after = get_note_by_path(session, "连接两篇笔记.md")
            assert after is not None
            assert after.modified_at == pytest.approx(new_mtime)
            assert after.indexed_at == indexed_at_before

    def test_sync_empty_vault_handles_missing_directory(
        self, manager: IndexManager, vault: Path
    ) -> None:
        manager.rebuild()
        manager.vault_root = vault / "not-exist"
        stats = manager.sync()
        assert stats.indexed == stats.removed == stats.failed == 0
        assert manager.note_files() == []


class TestWatchdogHook:
    def test_handle_change_indexes_and_removes(self, manager: IndexManager, vault: Path) -> None:
        path = _write(vault, "watched.md", "# 被监听\n\n[[首页]] #监听")
        assert manager.handle_change(path) is True
        with Session(manager.engine) as session:
            note = get_note_by_path(session, "watched.md")
            assert note is not None and note.id is not None
            assert outgoing_links(session, note.id)[0].target_path is None

        path.unlink()
        assert manager.handle_change(path) is True
        with Session(manager.engine) as session:
            assert get_note_by_path(session, "watched.md") is None


class TestTransactionIsolation:
    def test_failed_file_does_not_break_rebuild_and_is_rolled_back(
        self, manager: IndexManager, vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(vault, "bad.md", "BOOM [[坏链接]] #坏标签")
        _write(vault, "good.md", "# 好笔记\n\n[[首页]]")
        original = index_manager_module.parse_note

        def flaky(text_value: str) -> ParsedNote:
            if "BOOM" in text_value:
                raise RuntimeError("模拟解析失败")
            return original(text_value)

        monkeypatch.setattr(index_manager_module, "parse_note", flaky)
        stats = manager.rebuild()
        assert stats.indexed == 4
        assert stats.failed == 1
        with Session(manager.engine) as session:
            assert get_note_by_path(session, "bad.md") is None
            assert get_note_by_path(session, "good.md") is not None
            assert session.exec(select(Link).where(Link.target_name == "坏链接")).all() == []
            assert session.exec(select(Tag).where(Tag.name == "坏标签")).all() == []
        assert _fts_count(manager) == 4

    def test_failed_index_file_rolls_back_whole_file(
        self, manager: IndexManager, vault: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manager.rebuild()
        bad_path = _write(vault, "bad.md", "BOOM [[坏链接]] #坏标签")
        original = index_manager_module.parse_note

        def flaky(text_value: str) -> ParsedNote:
            if "BOOM" in text_value:
                raise RuntimeError("模拟解析失败")
            return original(text_value)

        monkeypatch.setattr(index_manager_module, "parse_note", flaky)
        assert manager.index_file(bad_path) is False
        with Session(manager.engine) as session:
            assert get_note_by_path(session, "bad.md") is None
            assert session.exec(select(Link).where(Link.target_name == "坏链接")).all() == []
        assert _fts_count(manager) == 3
        assert parse_note("[[正常]]").links
