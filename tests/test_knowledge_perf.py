"""千级笔记性能冒烟测试：FTS5 检索、增量同步在 1000 篇笔记下保持毫秒级响应。"""

from __future__ import annotations

import random
import time

import pytest
from sqlmodel import Session

from cs_text_editor.knowledge import IndexManager, search_notes, stats

_NOTE_COUNT = 1000
_WORDS = [
    "知识管理",
    "双向链接",
    "全文检索",
    "sqlite",
    "索引",
    "Obsidian",
    "标签系统",
    "嵌入内容",
    "性能优化",
    "增量更新",
]


@pytest.fixture(scope="module")
def indexed_vault(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    tmp = tmp_path_factory.mktemp("knowledge_perf")
    vault = tmp / "vault"
    vault.mkdir()
    rng = random.Random(20261228)
    for i in range(_NOTE_COUNT):
        folder = vault / f"dir{i % 20:02d}"
        folder.mkdir(exist_ok=True)
        body = " ".join(rng.choice(_WORDS) for _ in range(40))
        links = " ".join(f"[[note{(i + k) % _NOTE_COUNT}]]" for k in range(2))
        tags = " ".join(f"#tag{j}/sub{j}" for j in range(i % 3))
        (folder / f"note{i}.md").write_text(
            f"# 笔记 {i}\n\n{body}\n\n{links}\n\n{tags}\n\n```\n# 代码块中的内容\n```\n",
            encoding="utf-8",
        )

    manager = IndexManager(vault, tmp / "data" / "index.db")
    started = time.perf_counter()
    rebuild_stats = manager.rebuild()
    build_seconds = time.perf_counter() - started
    try:
        yield manager, vault, rebuild_stats, build_seconds
    finally:
        manager.close()


def test_thousand_notes_rebuilt(indexed_vault) -> None:  # type: ignore[no-untyped-def]
    _manager, _vault, rebuild_stats, build_seconds = indexed_vault
    assert rebuild_stats.indexed == _NOTE_COUNT
    assert rebuild_stats.failed == 0
    assert build_seconds < 60  # 兜底上限，防止退化成 O(n²)
    print(f"\n[perf] rebuild {_NOTE_COUNT} notes: {build_seconds:.3f}s")


def test_fulltext_queries_are_millisecond_level(indexed_vault) -> None:  # type: ignore[no-untyped-def]
    manager, vault, _rebuild_stats, _build_seconds = indexed_vault
    queries = ["知识管理", "全文 检索", "sqlite", "性能优化", "Obsidian", "不存在的词组合"]
    timings: list[float] = []
    with Session(manager.engine) as session:
        search_notes(session, "预热", vault_root=vault)  # 预热缓存
        for query in queries:
            started = time.perf_counter()
            hits = search_notes(session, query, vault_root=vault, limit=20)
            elapsed = time.perf_counter() - started
            timings.append(elapsed)
            if query == "不存在的词组合":
                assert hits == []
            else:
                assert len(hits) == 20
        started = time.perf_counter()
        assert stats(session).notes == _NOTE_COUNT
        stats_elapsed = time.perf_counter() - started

    print(
        "\n[perf] queries: "
        + ", ".join(
            f"{query}={elapsed * 1000:.2f}ms"
            for query, elapsed in zip(queries, timings, strict=True)
        )
        + f", stats={stats_elapsed * 1000:.2f}ms"
    )
    assert max(timings) < 0.2  # 毫秒级（宽松上限 200ms，实测约 5ms）
    assert stats_elapsed < 0.2


def test_incremental_sync_is_fast_when_unchanged(indexed_vault) -> None:  # type: ignore[no-untyped-def]
    manager, vault, _rebuild_stats, _build_seconds = indexed_vault
    started = time.perf_counter()
    sync_stats = manager.sync()
    elapsed = time.perf_counter() - started
    assert sync_stats.indexed == 0
    assert sync_stats.skipped == _NOTE_COUNT
    assert sync_stats.failed == 0
    print(f"\n[perf] sync unchanged {_NOTE_COUNT} notes: {elapsed * 1000:.1f}ms")
    assert elapsed < 2.0

    # 单文件增量：只解析一个文件
    changed = vault / "dir00" / "note0.md"
    changed.write_text("# 变更\n\n量子计算 与 知识管理\n", encoding="utf-8")
    started = time.perf_counter()
    single_stats = manager.sync()
    single_elapsed = time.perf_counter() - started
    assert single_stats.indexed == 1
    assert single_stats.skipped == _NOTE_COUNT - 1
    assert single_elapsed < 2.0
    with Session(manager.engine) as session:
        hits = search_notes(session, "量子计算", vault_root=vault)
        assert [hit.relative_path for hit in hits] == ["dir00/note0.md"]
    print(f"[perf] sync single change: {single_elapsed * 1000:.1f}ms")
