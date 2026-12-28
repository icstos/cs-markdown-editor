"""知识库服务层测试：全文搜索（含文本文件 / .lnk 快捷方式）、大纲面板链接数据、语法补全候选。"""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest
from sqlmodel import Session, select

from cs_text_editor.knowledge import Note
from cs_text_editor.services import knowledge_service
from cs_text_editor.services.knowledge_service import (
    KnowledgeService,
    get_knowledge_service,
    reset_knowledge_services,
    resolve_vault_root,
)

_LNK_CLSID = bytes.fromhex("0114020000000000C000000000000046")


def _lnk_header(flags: int) -> bytes:
    """最小 MS-SHLLINK 头（不含 LinkInfo / IDList）。"""
    header = struct.pack("<I", 0x4C) + _LNK_CLSID + struct.pack("<I", flags)
    header += struct.pack("<I", 0x80)
    header += struct.pack("<Q", 0) * 3
    header += struct.pack("<I", 0) + struct.pack("<i", 0)
    header += struct.pack("<I", 1) + struct.pack("<H", 0)
    header += struct.pack("<H", 0) + struct.pack("<I", 0) * 2
    return header


def _write_lnk(lnk_path: Path, target: Path) -> Path:
    """写一个使用 HasRelativePath（UTF-16）的 .lnk，全平台可解析。"""
    relative = os.path.relpath(str(target), str(lnk_path.parent))
    encoded = relative.encode("utf-16-le")
    data = _lnk_header(0x8) + struct.pack("<H", len(encoded) // 2) + encoded
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    lnk_path.write_bytes(data)
    return lnk_path


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture()
def workspace(tmp_path: Path):  # type: ignore[no-untyped-def]
    root = tmp_path / "vault"
    root.mkdir()
    _write(
        root / "index.md", "# 首页\n\n欢迎来到知识库，[[连接两篇笔记]] [[尚不存在的笔记]] #知识库\n"
    )
    _write(
        root / "连接两篇笔记.md",
        "# 连接两篇笔记\n\n[[index|回到第一页]] 和 ![[标签与嵌入#标签]] #知识库 #项目/进行中\n",
    )
    _write(
        root / "标签与嵌入.md",
        "# 标签与嵌入\n\n正文 #标签 #项目/规划, 全文检索 marker_unique_phrase 。\n",
    )
    _write(root / "code.py", "def hidden():\n    return 'python_code_unique_marker'\n")
    # 外部目标笔记：通过快捷方式纳入工作区
    external = _write(
        root.parent / "external" / "外部笔记.md",
        "# 外部笔记\n\n快捷方式索引关键字 unique_shortcut_marker #外部标签\n",
    )
    _write_lnk(root / "外部笔记.lnk", external)
    external_txt = _write(root.parent / "external" / "说明.txt", "快捷方式文本 unique_txt_marker")
    _write_lnk(root / "说明.lnk", external_txt)
    service = KnowledgeService(root, tmp_path / "index.db")
    try:
        yield root, external, service
    finally:
        service.close()


class TestSearchService:
    def test_markdown_text_and_shortcut_content_are_searchable(self, workspace) -> None:  # type: ignore[no-untyped-def]
        _root, external, service = workspace
        hits = service.search("unique_shortcut_marker")
        assert len(hits) == 1
        hit = hits[0]
        assert hit.relative_path == "外部笔记.lnk"
        assert hit.file_name == "外部笔记.lnk"
        assert hit.is_shortcut is True
        assert Path(hit.open_path) == external.resolve()
        assert "unique_shortcut_marker" in hit.snippet
        assert hit.line == 3

        text_hits = service.search("python_code_unique_marker")
        assert [h.relative_path for h in text_hits] == ["code.py"]
        assert text_hits[0].kind == "text"
        assert text_hits[0].open_path.endswith("code.py")

        txt_hits = service.search("unique_txt_marker")
        assert [h.relative_path for h in txt_hits] == ["说明.lnk"]
        assert txt_hits[0].kind == "text"
        assert txt_hits[0].is_shortcut is True

    def test_chinese_fulltext_and_empty_query(self, workspace) -> None:  # type: ignore[no-untyped-def]
        _root, _external, service = workspace
        assert {h.relative_path for h in service.search("知识库")} == {
            "index.md",
            "连接两篇笔记.md",
        }
        assert {h.relative_path for h in service.search("全文检索")} == {"标签与嵌入.md"}
        assert service.search("   ") == []

    def test_shortcut_markdown_participates_in_link_tables(self, workspace) -> None:  # type: ignore[no-untyped-def]
        root, _external, service = workspace
        assert service.search("unique_shortcut_marker")
        manager = service._get_manager()
        with Session(manager.engine) as session:
            shortcut_note = session.exec(
                select(Note).where(Note.relative_path == "外部笔记.lnk")
            ).first()
            assert shortcut_note is not None
            assert shortcut_note.kind == "markdown"
            assert "外部笔记" in shortcut_note.title
        tags = service.tag_choices()
        assert any(choice.insert == "外部标签" for choice in tags)
        assert [i.title for i in service.link_panel("backlinks", str(root / "index.md"))] == [
            "连接两篇笔记.md"
        ]
        assert service.heading_choices("外部笔记")
        assert root.exists()

    def test_invalid_shortcut_is_skipped(self, tmp_path: Path) -> None:
        root = tmp_path / "vault"
        _write(root / "a.md", "# A")
        (root / "broken.lnk").write_bytes(b"not a real shortcut")
        service = KnowledgeService(root, tmp_path / "index.db")
        try:
            assert service.search("A")
            manager = service._get_manager()
            with Session(manager.engine) as session:
                paths = {n.relative_path for n in session.exec(select(Note)).all()}
            assert "broken.lnk" not in paths
        finally:
            service.close()


class TestLinkPanel:
    def test_backlinks_with_excerpt_and_embed(self, workspace) -> None:  # type: ignore[no-untyped-def]
        root, _external, service = workspace
        items = service.link_panel("backlinks", str(root / "连接两篇笔记.md"))
        assert [item.kind for item in items] == ["backlink"]
        assert items[0].title == "index.md"
        assert "连接两篇笔记" in items[0].detail
        assert items[0].line == 3
        assert items[0].open_path is not None and items[0].open_path.endswith("index.md")

        embed_items = service.link_panel("backlinks", str(root / "标签与嵌入.md"))
        assert len(embed_items) == 1
        assert embed_items[0].is_embed is True
        assert embed_items[0].heading == "标签"
        assert embed_items[0].line == 3
        assert embed_items[0].title == "连接两篇笔记.md"

    def test_outgoing_resolved_alias_and_unresolved(self, workspace) -> None:  # type: ignore[no-untyped-def]
        root, _external, service = workspace
        items = service.link_panel("outgoing", str(root / "index.md"))
        assert [(item.title, item.target_name, item.open_path is None) for item in items] == [
            ("连接两篇笔记", "连接两篇笔记", False),
            ("尚不存在的笔记", "尚不存在的笔记", True),
        ]
        assert items[0].line == 3

        link_items = service.link_panel("outgoing", str(root / "连接两篇笔记.md"))
        assert [
            (item.title, item.alias, item.target_name, item.is_embed) for item in link_items
        ] == [
            ("回到第一页", "回到第一页", "index", False),
            ("标签与嵌入", None, "标签与嵌入", True),
        ]
        assert link_items[1].heading == "标签"

    def test_panel_for_unknown_or_shortcut_target_file(self, workspace) -> None:  # type: ignore[no-untyped-def]
        root, external, service = workspace
        assert service.link_panel("backlinks", str(root / "code.py")) == []
        assert service.link_panel("backlinks", None) == []
        assert service.link_panel("outgoing", str(root / "missing.md")) == []
        # 从快捷方式打开的是目标文件：能反查到快捷方式索引行
        _write(root / "引用外部.md", "# 引用\n\n[[外部笔记]]\n")
        service.sync()
        items = service.link_panel("backlinks", str(external))
        assert any(item.title == "引用外部.md" for item in items)


class TestCompletionChoices:
    def test_note_choices(self, workspace) -> None:  # type: ignore[no-untyped-def]
        _root, _external, service = workspace
        choices = {c.insert: c for c in service.note_choices()}
        assert {"index", "连接两篇笔记", "标签与嵌入", "外部笔记"} <= set(choices)
        # label 就是会被插入的笔记名（与用户输入的前缀对得上）；不能用 H1 标题（index.md
        # 的标题是「首页」）——否则候选里显示的文字与输入毫无关系，Tab 插入却又是对的
        assert choices["index"].label == "index"
        assert choices["index"].detail == "index.md"
        # 文本文件 / 指向文本的快捷方式不作为笔记补全
        assert "code" not in choices
        assert "说明" not in choices

    def test_duplicate_note_names_use_relative_path(self, tmp_path: Path) -> None:
        root = tmp_path / "vault"
        _write(root / "a/同名.md", "# A")
        _write(root / "b/同名.md", "# B")
        service = KnowledgeService(root, tmp_path / "index.db")
        try:
            inserts = {c.insert for c in service.note_choices()}
            assert inserts == {"a/同名", "b/同名"}
        finally:
            service.close()

    def test_tag_choices(self, workspace) -> None:  # type: ignore[no-untyped-def]
        _root, _external, service = workspace
        choices = {c.insert: c for c in service.tag_choices()}
        assert {"知识库", "项目/进行中", "项目/规划", "标签", "外部标签"} <= set(choices)
        assert choices["知识库"].label == "#知识库"
        assert choices["知识库"].detail == "2 篇"

    def test_heading_choices(self, workspace) -> None:  # type: ignore[no-untyped-def]
        _root, _external, service = workspace
        headings = service.heading_choices("标签与嵌入")
        assert [(h.label, h.insert) for h in headings] == [("标签与嵌入", "标签与嵌入")]
        assert service.heading_choices("不存在的笔记") == ()
        assert service.heading_choices("") == ()


class TestHubAndVault:
    def test_resolve_vault_root(self, tmp_path: Path) -> None:
        workspace_dir = tmp_path / "ws"
        workspace_dir.mkdir()
        file_path = workspace_dir / "note.md"
        assert resolve_vault_root(str(workspace_dir), str(file_path)) == str(workspace_dir)
        assert resolve_vault_root(None, str(file_path)) == str(workspace_dir)
        assert resolve_vault_root(str(tmp_path / "missing"), str(file_path)) == str(workspace_dir)
        assert resolve_vault_root(None, None) is None
        assert resolve_vault_root(None, str(tmp_path / "root-file.md")) == str(tmp_path)

    def test_hub_caches_and_switches_workspace(self, tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        db_path = tmp_path / "hub.db"
        monkeypatch.setenv(knowledge_service.ENV_DB_PATH, str(db_path))
        reset_knowledge_services()
        try:
            first = tmp_path / "first"
            _write(first / "one.md", "# One\n\nworkspace_one_marker")
            second = tmp_path / "second"
            _write(second / "two.md", "# Two\n\nworkspace_two_marker")

            s1 = get_knowledge_service(str(first))
            assert s1 is not None
            assert get_knowledge_service(str(first)) is s1
            assert [h.relative_path for h in s1.search("workspace_one_marker")] == ["one.md"]

            s2 = get_knowledge_service(str(second))
            assert s2 is not None and s2 is not s1
            assert [h.relative_path for h in s2.search("workspace_two_marker")] == ["two.md"]
            # 单活动工作区：旧工作区索引行已清理
            assert s2.search("workspace_one_marker") == []
        finally:
            reset_knowledge_services()

    def test_search_limits(self, workspace) -> None:  # type: ignore[no-untyped-def]
        _root, _external, service = workspace
        assert len(service.search("知识库", limit=1)) == 1

    def test_service_sync_throttle_sees_new_file(self, workspace) -> None:  # type: ignore[no-untyped-def]
        root, _external, service = workspace
        service.search("知识库")
        _write(root / "新增.md", "# 新增\n\nfresh_file_marker")
        # 强制同步后可见（文件系统变更由 UI 的 fs_version 触发刷新；搜索本身有节流窗口）
        service.sync()
        assert [h.relative_path for h in service.search("fresh_file_marker")] == ["新增.md"]


class TestSidebarIndexedSearch:
    def test_indexed_groups_cover_text_and_shortcut(self, workspace, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        root, external, service = workspace
        monkeypatch.setenv(knowledge_service.ENV_DB_PATH, str(service.db_path))
        knowledge_service.reset_knowledge_services()
        from cs_text_editor.views.sidebar import _search_indexed_groups

        try:
            groups = _search_indexed_groups(str(root), "知识库")
            assert {name for _path, name, _hits in groups} == {"index.md", "连接两篇笔记.md"}
            assert all(hits for _path, _name, hits in groups)

            shortcut_groups = _search_indexed_groups(str(root), "unique_shortcut_marker")
            assert len(shortcut_groups) == 1
            open_path, name, hits = shortcut_groups[0]
            assert name == "外部笔记.lnk"
            assert Path(open_path) == external.resolve()
            line_index, spans = hits[0]
            assert line_index == 2
            raw_line = external.read_text(encoding="utf-8").splitlines()[2]
            assert [raw_line[a:b] for a, b in spans] == ["unique_shortcut_marker"]

            text_groups = _search_indexed_groups(str(root), "python_code_unique_marker")
            assert [name for _p, name, _h in text_groups] == ["code.py"]

            # 大小写敏感：FTS 候选命中后行级筛选依然生效
            assert (
                _search_indexed_groups(str(root), "UNIQUE_SHORTCUT_MARKER", case_sensitive=True)
                == []
            )
            # 多词 AND + 同行高亮
            multi = _search_indexed_groups(str(root), "欢迎 知识库")
            assert len(multi) == 1 and multi[0][1] == "index.md"
            assert len(multi[0][2][0][1]) >= 2
        finally:
            knowledge_service.reset_knowledge_services()
