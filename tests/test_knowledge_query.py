"""知识库查询层测试：FTS5 全文检索（中英文 / 短语 / 前缀 / 代码注释可搜）与结构化查询。"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlmodel import Session, select

from cs_text_editor.knowledge import IndexManager
from cs_text_editor.knowledge.db import Note
from cs_text_editor.knowledge.query import (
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

INDEX_MD = """# 首页

欢迎来到个人知识库，这里记录全文检索与索引设计。

- [[连接两篇笔记]]
- [[标签与嵌入#标签与嵌入]]
- [[尚不存在的笔记]]
- ![[连接两篇笔记#^link-forms]]

#知识库 #项目/进行中
"""

LINK_MD = """# 连接两篇笔记

链接是跳转，嵌入是拿过来。SQLite FTS5 全文索引检索。#SQLite

[[index|回到第一页]] 和 [[标签与嵌入]] #知识库

区块引用目标段落。
^link-forms
"""

EMBED_MD = """# 标签与嵌入

标签 #标签 #项目/规划，嵌入说明。

```python
# 代码注释里的标签 #代码标签
print("hidden_code_marker")  # [[代码里的链接]]
```

<!-- [[注释里的链接]] #注释里的标签 fulltext_comment_token -->

%% #注释二标签 fulltext_obsidian_token %%

`inline_code_token` 行内代码
"""


@pytest.fixture()
def vault(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "index.md").write_text(INDEX_MD, encoding="utf-8")
    (root / "连接两篇笔记.md").write_text(LINK_MD, encoding="utf-8")
    (root / "标签与嵌入.md").write_text(EMBED_MD, encoding="utf-8")
    return root


@pytest.fixture()
def manager(vault: Path, tmp_path: Path):  # type: ignore[no-untyped-def]
    instance = IndexManager(vault, tmp_path / "data" / "index.db")
    instance.rebuild()
    yield instance
    instance.close()


def _paths(hits) -> set[str]:  # type: ignore[no-untyped-def]
    return {hit.relative_path for hit in hits}


class TestSearch:
    def test_chinese_substring_search(self, manager: IndexManager, vault: Path) -> None:
        with Session(manager.engine) as session:
            assert _paths(search_notes(session, "知识库", vault_root=vault)) == {
                "index.md",
                "连接两篇笔记.md",
            }
            # 两字中文同样可搜
            assert "index.md" in _paths(search_notes(session, "检索", vault_root=vault))
            # 「全文检索」在 index.md，连接笔记里是「全文索引检索」（词序不连续）
            assert _paths(search_notes(session, "全文检索", vault_root=vault)) == {"index.md"}
            assert _paths(search_notes(session, "全文索引检索", vault_root=vault)) == {
                "连接两篇笔记.md"
            }

    def test_english_search_is_case_insensitive(self, manager: IndexManager, vault: Path) -> None:
        with Session(manager.engine) as session:
            assert _paths(search_notes(session, "sqlite", vault_root=vault)) == {"连接两篇笔记.md"}
            assert _paths(search_notes(session, "SQLITE", vault_root=vault)) == {"连接两篇笔记.md"}
            assert _paths(search_notes(session, "FTS5", vault_root=vault)) == {"连接两篇笔记.md"}

    def test_prefix_match_for_unquoted_terms(self, manager: IndexManager, vault: Path) -> None:
        with Session(manager.engine) as session:
            assert _paths(search_notes(session, "sql", vault_root=vault)) == {"连接两篇笔记.md"}
            assert _paths(search_notes(session, "hidden_code", vault_root=vault)) == {
                "标签与嵌入.md"
            }

    def test_multi_term_is_and(self, manager: IndexManager, vault: Path) -> None:
        with Session(manager.engine) as session:
            assert _paths(search_notes(session, "知识库 索引", vault_root=vault)) == {
                "index.md",
                "连接两篇笔记.md",
            }
            assert search_notes(session, "知识库 完全不存在的词", vault_root=vault) == []

    def test_quoted_phrase_requires_exact_order(self, manager: IndexManager, vault: Path) -> None:
        with Session(manager.engine) as session:
            assert _paths(search_notes(session, '"全文索引检索"', vault_root=vault)) == {
                "连接两篇笔记.md"
            }
            assert search_notes(session, '"检索全文"', vault_root=vault) == []

    def test_code_block_comment_inline_code_are_searchable(
        self, manager: IndexManager, vault: Path
    ) -> None:
        with Session(manager.engine) as session:
            assert _paths(search_notes(session, "hidden_code_marker", vault_root=vault)) == {
                "标签与嵌入.md"
            }
            assert _paths(search_notes(session, "fulltext_comment_token", vault_root=vault)) == {
                "标签与嵌入.md"
            }
            assert _paths(search_notes(session, "fulltext_obsidian_token", vault_root=vault)) == {
                "标签与嵌入.md"
            }
            assert _paths(search_notes(session, "inline_code_token", vault_root=vault)) == {
                "标签与嵌入.md"
            }
            # 代码块 / 注释里的标签与链接：全文可搜，但语法解析不收录
            assert _paths(search_notes(session, "代码标签", vault_root=vault)) == {"标签与嵌入.md"}
            tag_names = {item.name for item in tags(session)}
            assert "代码标签" not in tag_names
            assert "注释里的标签" not in tag_names
            assert "注释二标签" not in tag_names
            all_links = session.exec(select(Note)).all()
            source = next(n for n in all_links if n.relative_path == "标签与嵌入.md")
            assert source.id is not None
            assert outgoing_links(session, source.id) == []

    def test_title_and_filename_are_searchable(self, manager: IndexManager, vault: Path) -> None:
        with Session(manager.engine) as session:
            assert _paths(search_notes(session, "首页", vault_root=vault)) >= {"index.md"}
            assert _paths(search_notes(session, "标签与嵌入", vault_root=vault)) >= {
                "标签与嵌入.md"
            }

    def test_snippet_and_line_number(
        self, manager: IndexManager, vault: Path, tmp_path: Path
    ) -> None:
        with Session(manager.engine) as session:
            hits = search_notes(session, "全文索引检索", vault_root=vault)
        assert len(hits) == 1
        hit = hits[0]
        assert hit.relative_path == "连接两篇笔记.md"
        assert hit.title == "连接两篇笔记"
        assert hit.file_name == "连接两篇笔记.md"
        assert hit.line == 3
        assert "全文索引检索" in hit.snippet
        assert hit.score > 0

        # 不传 vault_root 时不读原文件：无摘要、无行号
        with Session(manager.engine) as session:
            bare = search_notes(session, "全文索引检索")
        assert bare[0].line is None
        assert bare[0].snippet == ""

    def test_limit_and_offset(self, manager: IndexManager, vault: Path) -> None:
        with Session(manager.engine) as session:
            all_hits = search_notes(session, "知识库", vault_root=vault)
            assert len(all_hits) == 2
            first = search_notes(session, "知识库", vault_root=vault, limit=1)
            second = search_notes(session, "知识库", vault_root=vault, limit=1, offset=1)
            assert len(first) == 1 and len(second) == 1
            assert first[0].note_id != second[0].note_id
            assert search_notes(session, "知识库", vault_root=vault, limit=1, offset=5) == []
            assert search_notes(session, "知识库", vault_root=vault, limit=0) == []

    def test_empty_and_punctuation_queries_return_empty(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            for query in ("", "   ", "!!!", "[[[", '""', "，。；"):
                assert search_notes(session, query) == []

    def test_build_match_expression(self) -> None:
        assert build_match_expression("知识库") == '"知 识 库"*'
        assert build_match_expression('"hello world"') == '"hello world"'
        assert build_match_expression("SQLite 索引") == '"sqlite"* "索 引"*'
        assert build_match_expression("!!!") == ""
        assert build_match_expression("  ") == ""


class TestLinks:
    def test_outgoing_links_with_resolution(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            index = get_note_by_path(session, "index.md")
            assert index is not None and index.id is not None
            outgoing = outgoing_links(session, index.id)
        assert [
            (item.target_name, item.target_path, item.heading, item.block, item.is_embed, item.line)
            for item in outgoing
        ] == [
            ("连接两篇笔记", "连接两篇笔记.md", None, None, False, 5),
            ("标签与嵌入", "标签与嵌入.md", "标签与嵌入", None, False, 6),
            ("尚不存在的笔记", None, None, None, False, 7),
            ("连接两篇笔记", "连接两篇笔记.md", None, "link-forms", True, 8),
        ]

    def test_outgoing_alias_preserved(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            link_note = get_note_by_path(session, "连接两篇笔记.md")
            assert link_note is not None and link_note.id is not None
            outgoing = outgoing_links(session, link_note.id)
        first = outgoing[0]
        assert (first.target_name, first.target_path, first.alias) == (
            "index",
            "index.md",
            "回到第一页",
        )

    def test_backlinks_include_embeds_and_can_exclude_them(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            target = get_note_by_path(session, "连接两篇笔记.md")
            assert target is not None and target.id is not None
            all_refs = backlinks(session, target.id)
            plain_only = backlinks(session, target.id, include_embeds=False)
        assert [(ref.source_path, ref.line, ref.is_embed, ref.block) for ref in all_refs] == [
            ("index.md", 5, False, None),
            ("index.md", 8, True, "link-forms"),
        ]
        assert [(ref.source_path, ref.line, ref.is_embed) for ref in plain_only] == [
            ("index.md", 5, False)
        ]

    def test_backlinks_fields(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            index = get_note_by_path(session, "index.md")
            assert index is not None and index.id is not None
            refs = backlinks(session, index.id)
            assert len(refs) == 1
            ref = refs[0]
            assert ref.source_path == "连接两篇笔记.md"
            assert ref.source_name == "连接两篇笔记.md"
            assert ref.alias == "回到第一页"
            assert ref.line == 5
            assert ref.is_embed is False

    def test_backlinks_heading_info(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            target = get_note_by_path(session, "标签与嵌入.md")
            assert target is not None and target.id is not None
            refs = backlinks(session, target.id)
        assert [(ref.source_path, ref.heading) for ref in refs] == [
            ("index.md", "标签与嵌入"),
            ("连接两篇笔记.md", None),
        ]

    def test_unresolved_links(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            pending = unresolved_links(session)
        assert [(item.source_path, item.target_name, item.line) for item in pending] == [
            ("index.md", "尚不存在的笔记", 7)
        ]

    def test_backlinks_for_missing_note_is_empty(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            assert backlinks(session, 999999) == []
            assert outgoing_links(session, 999999) == []


class TestTags:
    def test_tags_with_counts(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            result = tags(session)
        counts = {item.name: item.note_count for item in result}
        assert counts == {"知识库": 2, "SQLite": 1, "标签": 1, "项目/进行中": 1, "项目/规划": 1}
        # 按笔记数降序：知识库 2 排第一
        assert result[0].name == "知识库"

    def test_tags_prefix_filter(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            names = {item.name for item in tags(session, prefix="项目")}
        assert names == {"项目/进行中", "项目/规划"}

    def test_note_tags(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            index = get_note_by_path(session, "index.md")
            assert index is not None and index.id is not None
            assert set(note_tags(session, index.id)) == {"知识库", "项目/进行中"}

    def test_notes_by_tag_exact_and_children(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            assert {n.relative_path for n in notes_by_tag(session, "知识库")} == {
                "index.md",
                "连接两篇笔记.md",
            }
            assert {n.relative_path for n in notes_by_tag(session, "#知识库")} == {
                "index.md",
                "连接两篇笔记.md",
            }
            # ASCII 标签忽略大小写
            assert {n.relative_path for n in notes_by_tag(session, "sqlite")} == {"连接两篇笔记.md"}
            # 只写父标签本身：没有直接挂 #项目 的笔记
            assert notes_by_tag(session, "项目") == []
            assert {
                n.relative_path for n in notes_by_tag(session, "项目", include_children=True)
            } == {
                "index.md",
                "标签与嵌入.md",
            }
            assert {n.relative_path for n in notes_by_tag(session, "不存在")} == set()

    def test_tag_tree(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            tree = tag_tree(session)
        roots = {node.name: node for node in tree}
        assert set(roots) == {"项目", "知识库", "SQLite", "标签"}
        project = roots["项目"]
        assert project.note_count == 0
        assert project.total_count == 2
        assert {child.name for child in project.children} == {"项目/进行中", "项目/规划"}
        assert all(child.note_count == 1 for child in project.children)
        assert roots["知识库"].note_count == 2


class TestNotesAndStats:
    def test_list_notes_and_lookup(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            notes = list_notes(session)
            assert {note.relative_path for note in notes} == {
                "index.md",
                "连接两篇笔记.md",
                "标签与嵌入.md",
            }
            assert [note.relative_path for note in list_notes(session)] == sorted(
                note.relative_path for note in notes
            )
            assert len(list_notes(session, limit=2)) == 2
            assert len(list_notes(session, limit=2, offset=2)) == 1
            found = get_note_by_path(session, "index.md")
            assert found is not None and found.id is not None
            assert get_note(session, found.id) is not None
            assert get_note_by_path(session, "missing.md") is None

    def test_stats(self, manager: IndexManager) -> None:
        with Session(manager.engine) as session:
            result = stats(session)
        assert result.notes == 3
        assert result.links == 5
        assert result.resolved_links == 4
        assert result.embeds == 1
        assert result.resolved_embeds == 1
        assert result.tags == 5
