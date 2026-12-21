"""点击文档内容下方空白 → 光标置于文档末尾（编辑器层装配测试）。

需求：点击文档已有内容的下方（没有内容的区域，例如空文档第一行往下）时，
光标应落到文档末尾。

实现分两层：
1. 位置判定与落点分流在 `views/editor/_cursor.py::_on_tap_doc_end`（单测见
   `tests/test_cursor_tap_routing.py`）；
2. 装配：正文外层 Container 包一层 `GestureDetector(on_tap=...)`——行内点击由
   各行的 GestureDetector 赢得手势，只有空白区点击才会落到这里。

本文件覆盖第 2 层（真实 `MarkdownEditor` 渲染树）：外层 GestureDetector 确实存在
并挂在 `on_tap_doc_end` 上；下方空白点击后光标真的落到了末行行尾；内容区内 /
上方留白的点击不改变光标。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.views.editor import MarkdownEditor
from tests.harness import RenderHarness, walk


def _render(md: str, moves: list | None = None):
    """渲染真实 MarkdownEditor，返回 (harness, doc, 光标位置上报记录)。"""
    doc = parse_markdown(md)
    moves = [] if moves is None else moves
    harness = RenderHarness()
    harness.render(
        MarkdownEditor,
        document=doc,
        settings={"word_wrap": True},
        on_cursor_move=lambda row, col: moves.append((row, col)),
    )
    return harness, doc, moves


def _subtree_has(node: ft.BaseControl, pred) -> bool:
    stack: list = [node]
    seen: set[int] = set()
    while stack:
        cur = stack.pop()
        if not isinstance(cur, ft.BaseControl) or id(cur) in seen:
            continue
        seen.add(id(cur))
        if pred(cur):
            return True
        for attr in ("controls", "content"):
            value = getattr(cur, attr, None)
            if isinstance(value, (list, tuple)):
                stack.extend(value)
            elif isinstance(value, ft.BaseControl):
                stack.append(value)
    return False


def _body_tap(tree):
    """正文外层 GestureDetector：唯一一个子树里含 ListView 的 GestureDetector。"""
    found = [
        n for n in walk(tree)
        if isinstance(n, ft.GestureDetector)
        and n.on_tap is not None
        and _subtree_has(n, lambda x: isinstance(x, ft.ListView))
    ]
    assert len(found) == 1, f"正文外层 GestureDetector 应恰有 1 个，实际 {len(found)}"
    return found[0]


def _tap_at(h: RenderHarness, tree, y: float) -> None:
    """模拟在该 y（相对正文外层容器顶）点一下。"""
    wrapper = _body_tap(tree)
    event = types.SimpleNamespace(local_position=ft.Offset(10.0, y))
    h.interact(wrapper.on_tap, event)


def _cursor_field_for(tree, uid: str) -> list[ft.TextField]:
    prefix = f"cursor-field-line-{uid}-seq-"
    return [
        n for n in walk(tree)
        if isinstance(n, ft.TextField) and str(getattr(n, "key", "")).startswith(prefix)
    ]


def test_click_below_document_content_puts_cursor_at_doc_end():
    """内容下方空白点击：光标落到末行行尾（末行 3 字 → 列号 4）。"""
    h, doc, moves = _render("第一行\n第二行")
    try:
        tree = h.tree
        assert _cursor_field_for(tree, doc.lines[1].uid) == []
        _tap_at(h, tree, 10000.0)
        tree = h.tree
        assert len(_cursor_field_for(tree, doc.lines[1].uid)) == 1, "光标应落在末行"
        assert moves[-1] == (2, 4), f"光标应在末行行尾（行 2 列 4），实际 {moves[-1]}"
    finally:
        h.dispose()


def test_click_below_empty_document_sets_cursor_on_first_line():
    """空文档（单空行）第一行往下点：光标落在首行行首（即文档末尾）。"""
    h, doc, moves = _render("")
    try:
        tree = h.tree
        _tap_at(h, tree, 10000.0)
        tree = h.tree
        assert len(_cursor_field_for(tree, doc.lines[0].uid)) == 1
        assert moves[-1] == (1, 1), f"空文档光标应在首行行首，实际 {moves[-1]}"
    finally:
        h.dispose()


def test_click_inside_content_or_top_padding_does_not_move_cursor():
    """内容区 / 顶部留白（y < content_padding_top）点击：外层回调静默忽略。"""
    h, _doc, moves = _render("第一行\n第二行")
    try:
        before = list(moves)
        _tap_at(h, h.tree, 5.0)  # 顶部留白内（content_padding_top 默认 24）
        _tap_at(h, h.tree, 60.0)  # 内容区纵向范围内
        assert moves == before, f"空白判定不通过的点击不应改光标：{moves}"
    finally:
        h.dispose()


def test_click_below_generated_last_line_code_block_lands_on_trailing_paragraph():
    """末行生成的代码块会带一个尾随空段落：点击下方空白落进该段落，可继续编辑。

    生成形态（set_block(CODE) / ```+Enter）序列化即 ``...```\n``（带尾随换行）,
    parse_markdown 还原为 [CODE, BLANK] 两行。
    """
    h, doc, moves = _render("```python\nx\n```\n")
    try:
        assert len(doc.lines) == 2
        assert doc.lines[0].block_type.value == "code_block"
        blank_uid = doc.lines[1].uid
        assert _cursor_field_for(h.tree, blank_uid) == []
        _tap_at(h, h.tree, 10000.0)
        tree = h.tree
        assert len(_cursor_field_for(tree, blank_uid)) == 1, "光标应落到代码块下方空段落"
        assert moves[-1] == (2, 1), f"光标应在第 2 行行首，实际 {moves[-1]}"
    finally:
        h.dispose()
