"""语法补全弹层的交互行为测试（真实 MarkdownEditor 渲染树 + 临时知识库）。

覆盖两个回归点：

1. **弹层跟随光标**：输入变化时候选随之前缀过滤、位置随之右移；滚动（含自动滚屏）
   后位置重算（滚动只写 ref 不重渲染，靠 ``refresh_completion_position`` 补一次）；
2. **弹层不阻塞其它编辑**：失焦 / 点击其它行 / 选中文本 / 光标离开语法区间 → 弹层消失；
   弹层消失时 ↑/↓/Tab/Esc 立刻交还编辑器（``completion_active`` 与可见性同一判定）。
   候选项用 ``on_tap_down`` 确认：按下时输入框会先失焦、弹层被收起，等松手就落空了。

不依赖真实窗口：用 tests/harness 的进程内渲染夹具驱动组件状态与 effect。
"""

from __future__ import annotations

import os
import types
from pathlib import Path

import pytest
from ui import ft

from cs_text_editor.parser import parse_markdown
from cs_text_editor.services import knowledge_service
from cs_text_editor.views.editor import MarkdownEditor
from tests.harness import RenderHarness, walk

NOTES = ("张三", "张四")


@pytest.fixture()
def vault(tmp_path: Path) -> Path:
    """临时知识库（两篇「张」姓笔记）+ 指向临时索引库的补全候选来源。"""
    root = tmp_path / "vault"
    root.mkdir()
    for name in NOTES:
        (root / f"{name}.md").write_text(f"# {name}\n\n内容\n", encoding="utf-8")
    (root / "note.md").write_text("前文 [[", encoding="utf-8")
    old_env = os.environ.get(knowledge_service.ENV_DB_PATH)
    os.environ[knowledge_service.ENV_DB_PATH] = str(tmp_path / "index.db")
    knowledge_service.reset_knowledge_services()
    yield root
    knowledge_service.reset_knowledge_services()
    if old_env is None:
        os.environ.pop(knowledge_service.ENV_DB_PATH, None)
    else:
        os.environ[knowledge_service.ENV_DB_PATH] = old_env


# --------------------------------------------------------------------------- #
# 渲染夹具操作（与用户动作一一对应）
# --------------------------------------------------------------------------- #


def _render(vault: Path, md: str) -> tuple[RenderHarness, object]:
    doc = parse_markdown(md)
    harness = RenderHarness()
    harness.render(
        MarkdownEditor,
        document=doc,
        settings={"word_wrap": True},
        file_path=str(vault / "note.md"),
    )
    return harness, doc


def _body_tap(tree) -> ft.GestureDetector:
    """正文外层 GestureDetector（子树含 ListView 的那个）。"""

    def _has_list(node) -> bool:
        stack, seen = [node], set()
        while stack:
            cur = stack.pop()
            if not isinstance(cur, ft.BaseControl) or id(cur) in seen:
                continue
            seen.add(id(cur))
            if isinstance(cur, ft.ListView):
                return True
            for attr in ("controls", "content"):
                value = getattr(cur, attr, None)
                if isinstance(value, (list, tuple)):
                    stack.extend(value)
                elif isinstance(value, ft.BaseControl):
                    stack.append(value)
        return False

    return next(
        n
        for n in walk(tree)
        if isinstance(n, ft.GestureDetector) and n.on_tap is not None and _has_list(n)
    )


def _cursor_field(harness: RenderHarness) -> ft.TextField:
    return next(
        n
        for n in walk(harness.tree)
        if isinstance(n, ft.TextField) and str(getattr(n, "key", "")).startswith("cursor-field-")
    )


def _popup(harness: RenderHarness) -> ft.Container:
    """补全弹层根容器（宽 300、带 left 绝对定位的那个）。"""
    return next(
        n
        for n in walk(harness.tree)
        if isinstance(n, ft.Container)
        and getattr(n, "width", None) == 300
        and getattr(n, "left", None) is not None
    )


def _popup_items(harness: RenderHarness) -> list[str]:
    popup = _popup(harness)
    out: list[str] = []
    for node in walk(popup):
        if isinstance(node, ft.Container) and str(getattr(node, "key", "")).startswith(
            "completion-item-"
        ):
            out.append(next(str(t.value) for t in walk(node) if isinstance(t, ft.Text)))
    return out


def _start_typing(harness: RenderHarness, value: str = "张") -> None:
    """点正文末尾进入编辑态，然后输入 value（模拟一次 on_change）。"""
    harness.interact(
        _body_tap(harness.tree).on_tap,
        types.SimpleNamespace(local_position=ft.Offset(10.0, 100000.0)),
    )
    harness.pump()
    harness.interact(
        _cursor_field(harness).on_change,
        types.SimpleNamespace(control=types.SimpleNamespace(value=value)),
    )
    harness.pump()


def _type_more(harness: RenderHarness, value: str) -> None:
    harness.interact(
        _cursor_field(harness).on_change,
        types.SimpleNamespace(control=types.SimpleNamespace(value=value)),
    )
    harness.pump()


# --------------------------------------------------------------------------- #
# 1. 弹层跟随光标
# --------------------------------------------------------------------------- #


def test_popup_follows_typing_and_filters_candidates(vault: Path) -> None:
    harness, _doc = _render(vault, "前文 [[")
    try:
        _start_typing(harness, "张")
        first = _popup(harness)
        assert first.visible is True
        assert _popup_items(harness) == ["张三", "张四"]

        _type_more(harness, "张三")
        second = _popup(harness)
        assert second.visible is True
        assert _popup_items(harness) == ["张三"]  # 候选随输入过滤
        assert second.left > first.left  # 位置随光标右移
    finally:
        harness.dispose()


def test_scrolling_recomputes_popup_position(vault: Path) -> None:
    harness, _doc = _render(vault, "前文 [[")
    try:
        _start_typing(harness, "张")
        before = _popup(harness).top
        list_view = next(n for n in walk(harness.tree) if isinstance(n, ft.ListView))
        harness.interact(
            list_view.on_scroll,
            types.SimpleNamespace(pixels=20.0, viewport_dimension=600.0, max_scroll_extent=2000.0),
        )
        harness.pump()
        after = _popup(harness)
        assert after.visible is True
        assert after.top == pytest.approx(before - 20.0)  # 滚动 20px → 弹层上移 20px

        # 光标行被滚出视口 → 弹层不悬空压在无关内容上
        list_view = next(n for n in walk(harness.tree) if isinstance(n, ft.ListView))
        harness.interact(
            list_view.on_scroll,
            types.SimpleNamespace(pixels=500.0, viewport_dimension=600.0, max_scroll_extent=2000.0),
        )
        harness.pump()
        assert _popup(harness).visible is False
    finally:
        harness.dispose()


# --------------------------------------------------------------------------- #
# 2. 弹层不阻塞其它编辑
# --------------------------------------------------------------------------- #


def test_blur_hides_popup_and_stays_closed_after_refresh(vault: Path) -> None:
    """失焦 → 弹层消失；随后因清空输入框值触发的刷新不会把弹层弹回来。"""
    harness, _doc = _render(vault, "前文 [[")
    try:
        _start_typing(harness, "张")
        assert _popup(harness).visible is True
        harness.interact(_cursor_field(harness).on_blur)
        harness.pump()
        assert _popup(harness).visible is False
        harness.pump()
        assert _popup(harness).visible is False
    finally:
        harness.dispose()


def test_pick_after_blur_still_inserts(vault: Path) -> None:
    """按下候选项（on_tap_down）：即使失焦已先把弹层收起，仍按快照插入该候选项。"""
    harness, doc = _render(vault, "前文 [[")
    try:
        _start_typing(harness, "张")
        row = next(
            n
            for n in walk(_popup(harness))
            if isinstance(n, ft.Container) and n.key == "completion-item-0"
        )
        harness.interact(_cursor_field(harness).on_blur)
        harness.pump()
        assert _popup(harness).visible is False  # 按下瞬间输入框先失焦
        harness.interact(row.on_tap_down, types.SimpleNamespace())
        harness.pump()
        assert doc.lines[-1].raw == "前文 [[张三]]"
    finally:
        harness.dispose()


def test_clicking_another_line_closes_popup(vault: Path) -> None:
    harness, doc = _render(vault, "第一行\n\n前文 [[")
    try:
        _start_typing(harness, "张")
        assert _popup(harness).visible is True

        # 找「第一行」那一行的 GestureDetector（子树文本最短的那个命中者）
        def _text(node) -> str:
            out: list[str] = []
            for n in walk(node):
                if isinstance(n, ft.Text):
                    if isinstance(n.value, str):
                        out.append(n.value)
                    if n.spans:
                        out.extend(str(getattr(sp, "text", "")) for sp in n.spans)
            return "".join(out)

        candidates = [
            (len(_text(n)), n)
            for n in walk(harness.tree)
            if isinstance(n, ft.GestureDetector) and n.on_tap is not None and "第一行" in _text(n)
        ]
        candidates.sort(key=lambda item: item[0])
        target = candidates[0][1]
        harness.interact(target.on_tap, types.SimpleNamespace(local_position=ft.Offset(10.0, 5.0)))
        harness.pump()
        assert _popup(harness).visible is False
        assert doc.lines[0].raw == "第一行"  # 点击落到了另一行（编辑功能正常）
    finally:
        harness.dispose()


def test_typing_again_after_blur_reopens_popup(vault: Path) -> None:
    harness, _doc = _render(vault, "前文 [[")
    try:
        _start_typing(harness, "张")
        harness.interact(_cursor_field(harness).on_blur)
        harness.pump()
        assert _popup(harness).visible is False

        # 重新点回行尾再输入一段新的触发语法：输入本身即「输入框已聚焦」的证据
        # → 弹层恢复（失焦只关弹层，不废掉补全功能）
        harness.interact(
            _body_tap(harness.tree).on_tap,
            types.SimpleNamespace(local_position=ft.Offset(10.0, 100000.0)),
        )
        harness.pump()
        _type_more(harness, "[[张")
        assert _popup(harness).visible is True
        assert _popup_items(harness) == ["张三", "张四"]
    finally:
        harness.dispose()


def test_escape_dismissal_is_sticky_until_trigger_changes(vault: Path) -> None:
    """Esc 关掉弹层后：同一触发点不再自动弹回；触发内容变化（继续输入）才恢复。

    回归：Esc 之后文档再动一下（如输入法取消组合态把刚敲的字撤回 → on_change →
    刷新 effect）会把弹层又弹回来，看起来像「Esc 关不掉候选下拉框」。
    """
    doc = parse_markdown("前文 [[")
    harness = RenderHarness()
    nav = types.SimpleNamespace(current=None)
    harness.render(
        MarkdownEditor,
        document=doc,
        settings={"word_wrap": True},
        file_path=str(vault / "note.md"),
        nav_ref=nav,
    )
    try:
        _start_typing(harness, "张")
        assert _popup(harness).visible is True

        # 模拟 KeyDispatcher 在弹层激活时按下 Esc（completion_cancel）
        harness.interact(nav.current.completion_cancel)
        harness.pump()
        assert _popup(harness).visible is False

        # 触发点没变（撤回刚敲的字）：刷新 effect 不得把弹层弹回
        _type_more(harness, "张a")
        _type_more(harness, "张")
        assert _popup(harness).visible is False

        # 触发内容变了（继续输入）→ 补全恢复
        _type_more(harness, "张三")
        assert _popup(harness).visible is True
        assert _popup_items(harness) == ["张三"]
    finally:
        harness.dispose()


def test_popup_label_matches_typed_prefix_not_heading(tmp_path: Path) -> None:
    """候选里显示的文字必须是「输入 / 插入的笔记名」，不能用笔记的 H1 标题。

    回归：``note_choices`` 曾把 H1 标题当 label —— 输入 ``[[人`` 命中 人生指南.md，
    弹层却显示标题「1、搞钱」（与输入毫无关系），Tab 插入又是对的（insert 正确）。
    """
    root = tmp_path / "vault"
    root.mkdir()
    (root / "人生指南.md").write_text("# 1、搞钱\n\n内容\n", encoding="utf-8")
    (root / "角色设计.md").write_text("# 角色设计\n\n内容\n", encoding="utf-8")
    (root / "note.md").write_text("前文 [[", encoding="utf-8")
    old_env = os.environ.get(knowledge_service.ENV_DB_PATH)
    os.environ[knowledge_service.ENV_DB_PATH] = str(tmp_path / "index.db")
    knowledge_service.reset_knowledge_services()
    harness, _doc = _render(root, "前文 [[")
    try:
        _start_typing(harness, "人")
        assert _popup(harness).visible is True
        assert _popup_items(harness) == ["人生指南"]  # 显示的与输入的前缀对得上
    finally:
        harness.dispose()
        knowledge_service.reset_knowledge_services()
        if old_env is None:
            os.environ.pop(knowledge_service.ENV_DB_PATH, None)
        else:
            os.environ[knowledge_service.ENV_DB_PATH] = old_env


def test_popup_position_counts_toc_height_after_layout_reset(vault: Path) -> None:
    """含 ``[toc]`` 目录卡片时，弹层坐标要算上目录卡片多出来的高度。

    回归：目录卡片高度走 on_size_change 实测 -> `line_heights_ref`；换行宽度 / 行数
    变化触发的 `reset_line_heights` 会把整张缓存清掉，而 Flutter 只在尺寸**变化**时
    才再上报 —— 尺寸没变的目录卡片就此丢失实测值，估算退回「单行占位高」，弹层
    定位少了整个目录高度。
    """
    md = "# 标题\n\n[toc]\n\n## 小节一\n\n前文 [["
    harness, doc = _render(vault, md)
    try:
        # 模拟 Flutter 布局给目录卡片上报的实测高度（远高于单行占位）
        toc_li = next(i for i, ln in enumerate(doc.lines) if str(ln.block_type) == "toc")
        toc_ctl = next(
            n
            for n in walk(harness.tree)
            if isinstance(n, ft.Container)
            and str(getattr(n, "key", "")) == f"line-{doc.lines[toc_li].uid}"
        )
        harness.interact(lambda: toc_ctl.on_size_change(types.SimpleNamespace(height=260.0)))
        harness.pump()

        _start_typing(harness, "张")
        top_before = _popup(harness).top

        # 行数变化 → reset_line_heights 清空行高缓存（Flutter 不再重报目录高度）
        from cs_text_editor.parser import parse_markdown as _pm

        harness.interact(lambda: doc.lines.extend(_pm("新增段落\n").lines))
        harness.pump()
        _type_more(harness, "张三")
        assert _popup(harness).visible is True
        assert _popup(harness).top == pytest.approx(top_before)  # 没有掉回单行占位高
    finally:
        harness.dispose()
