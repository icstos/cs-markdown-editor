"""知识库 UI 面板测试：大纲列的反向链接 / 出链页签 + 补全弹层渲染。"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from ui import ft

from cs_text_editor.knowledge.completion import CompletionItem
from cs_text_editor.parser import parse_markdown
from cs_text_editor.services import knowledge_service
from cs_text_editor.views.completion_popup import CompletionPopup
from cs_text_editor.views.outline_panel import OutlineFocus, OutlinePanel
from tests.harness import RenderHarness, walk


def _wait_until(harness: RenderHarness, predicate, timeout: float = 4.0) -> bool:  # type: ignore[no-untyped-def]
    """等待后台线程任务把状态写回并泵完调度队列。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        harness.pump()
        if predicate():
            return True
        time.sleep(0.05)
    return False


def _texts(harness: RenderHarness) -> list[str]:
    return [str(t.value) for t in walk(harness.tree) if isinstance(t, ft.Text)]


def _tab(harness: RenderHarness, key: str):  # type: ignore[no-untyped-def]
    for node in walk(harness.tree):
        if str(getattr(node, "key", "")) == f"outline-tab-{key}":
            return node
    raise AssertionError(f"未找到页签 {key}")


@pytest.fixture()
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    (root / "index.md").write_text("# 首页\n\n[[连接]] #知识库\n", encoding="utf-8")
    (root / "连接.md").write_text("# 连接\n\n[[index|回到第一页]]\n", encoding="utf-8")
    monkeypatch.setenv(knowledge_service.ENV_DB_PATH, str(tmp_path / "index.db"))
    knowledge_service.reset_knowledge_services()
    yield root
    knowledge_service.reset_knowledge_services()


class TestOutlineLinkTabs:
    def test_tabs_switch_between_outline_backlinks_and_outgoing(self, vault: Path) -> None:
        opened: list[tuple[str, int, int | None]] = []
        document = parse_markdown((vault / "index.md").read_text(encoding="utf-8"))

        @ft.component
        def _Root():
            return OutlinePanel(
                document=document,
                theme_mode=ft.ThemeMode.LIGHT,
                open=True,
                on_jump_to_line=lambda _li: None,
                focus=OutlineFocus(),
                file_path=str(vault / "index.md"),
                vault_root=str(vault),
                on_open_file_and_jump=lambda p, li, off: opened.append((p, li, off)),
                fs_version=0,
            )

        harness = RenderHarness()
        try:
            harness.render(_Root)
            initial_texts = _texts(harness)
            assert "首页" in initial_texts  # 默认大纲页签（标题树）

            harness.interact(_tab(harness, "backlinks").on_click, None)
            assert _wait_until(harness, lambda: "1 条反向链接 · 点击跳转" in _texts(harness))
            texts = _texts(harness)
            assert "谁引用了我" in texts
            assert "连接" in texts  # 来源笔记名（去 .md）
            assert "行 3" in texts

            rows = [
                n
                for n in walk(harness.tree)
                if str(getattr(n, "key", "")).startswith("link-backlinks")
            ]
            assert rows and rows[0].on_click is not None
            harness.interact(rows[0].on_click, None)
            assert opened == [(str(vault / "连接.md"), 2, None)]

            harness.interact(_tab(harness, "outgoing").on_click, None)
            assert _wait_until(harness, lambda: "1 条出链 · 点击跳转" in _texts(harness))
            texts = _texts(harness)
            assert "我引用了谁" in texts
            assert "连接" in texts
            rows = [
                n
                for n in walk(harness.tree)
                if str(getattr(n, "key", "")).startswith("link-outgoing")
            ]
            assert rows and rows[0].on_click is not None
            harness.interact(rows[0].on_click, None)
            assert opened[-1] == (str(vault / "连接.md"), 0, None)

            # 切回大纲：仍可正常使用
            harness.interact(_tab(harness, "outline").on_click, None)
            assert _wait_until(harness, lambda: "首页" in _texts(harness))
        finally:
            harness.dispose()

    def test_hint_when_no_vault_root(self, vault: Path) -> None:
        document = parse_markdown("# 首页\n")
        harness = RenderHarness()

        @ft.component
        def _Root():
            return OutlinePanel(
                document=document,
                theme_mode=ft.ThemeMode.LIGHT,
                open=True,
                on_jump_to_line=lambda _li: None,
                focus=OutlineFocus(),
                file_path=None,
                vault_root=None,
            )

        try:
            harness.render(_Root)
            harness.interact(_tab(harness, "backlinks").on_click, None)
            assert "打开文件夹后可查看反向链接" in _texts(harness)
            harness.interact(_tab(harness, "outgoing").on_click, None)
            assert "打开文件夹后可查看出链" in _texts(harness)
        finally:
            harness.dispose()

    def test_unresolved_outgoing_uses_live_document_text(self, vault: Path) -> None:
        # 磁盘上的 index.md 写的是 [[连接]]；编辑器正文（未保存）改成 [[尚未建立的笔记]]
        # 出链页签应实时解析当前正文，而不是等保存后的索引数据。
        document = parse_markdown("# 首页\n\n[[尚未建立的笔记]]\n")
        harness = RenderHarness()

        @ft.component
        def _Root():
            return OutlinePanel(
                document=document,
                theme_mode=ft.ThemeMode.LIGHT,
                open=True,
                on_jump_to_line=lambda _li: None,
                focus=OutlineFocus(),
                file_path=str(vault / "index.md"),
                vault_root=str(vault),
                on_open_file_and_jump=lambda p, li, off: None,
                fs_version=0,
            )

        try:
            harness.render(_Root)
            harness.interact(_tab(harness, "outgoing").on_click, None)
            assert _wait_until(harness, lambda: "尚未建立的笔记" in _texts(harness))
            texts = _texts(harness)
            assert "待建" in texts
            assert "目标笔记尚未创建" in texts
            rows = [
                n
                for n in walk(harness.tree)
                if str(getattr(n, "key", "")).startswith("link-outgoing")
            ]
            assert rows and rows[0].on_click is None  # 未解析不可点击
        finally:
            harness.dispose()


class TestCompletionPopupComponent:
    def test_renders_items_and_click_picks(self) -> None:
        picked: list[int] = []
        items = (
            CompletionItem(label="首页", insert="index", detail="index.md", kind="note"),
            CompletionItem(label="连接", insert="连接", detail="连接.md", kind="note"),
        )

        @ft.component
        def _Root():
            return CompletionPopup(
                visible=True,
                left=10.0,
                top=20.0,
                width=300,
                height=140,
                items=items,
                active=1,
                kind="note",
                on_pick=lambda i: picked.append(i),
                theme_mode=ft.ThemeMode.LIGHT,
            )

        harness = RenderHarness()
        try:
            harness.render(_Root)
            texts = _texts(harness)
            assert "链接到笔记" in texts
            assert "首页" in texts and "连接" in texts and "index.md" in texts
            assert "Tab 选择" in texts and "Tab" in texts
            rows = [
                n
                for n in walk(harness.tree)
                if str(getattr(n, "key", "")).startswith("completion-item-")
            ]
            assert len(rows) == 2
            # 候选项用 on_tap_down（按下即确认）：按下时编辑器光标框会先失焦、
            # 弹层随即收起，等松手的 on_click 控件已不在树上
            assert rows[1].on_click is None
            harness.interact(rows[1].on_tap_down, None)
            assert picked == [1]
        finally:
            harness.dispose()
