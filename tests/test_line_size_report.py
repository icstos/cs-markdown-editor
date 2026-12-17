"""行高上报契约：每个渲染分支都必须把「高度」换成「当前行号 + 高度」再交出去。

`_block_frame.wrap_block(on_size_change=…)` 只回传 `height`（行号在事件时刻由
`line_index` 现查）。**任何一个分支**漏掉这层翻译，真机上每次布局都会抛
`TypeError: on_line_size_change() missing 1 required positional argument: 'height'`，
而进程内夹具里 `on_size_change` 从不触发（没有真实排版），测试全绿——缺陷只在
真机出现。这正是 2026-12-16 那次「代码块分支仍传旧的 (行号, 高度) 回调」事故：
单元测试、全库回归、类型注解都没拦住，只有用户的日志拦住了。

所以本文件不靠夹具自己的调度，而是**手动触发**每个分支的 `on_size_change`，
把这类"只在真机炸"的错接住；顺带钉住两件事：

1. **一次上报只报一次**（每个行控件恰有一个容器挂 on_size_change，不重复计数）；
2. **上报的行号是当时的行号**：上方插入一行后立刻 +1（行号不在控件里，
   所以它不会跟着控件一起"冻结"在渲染那一刻）。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ui import ft

from cs_markdown_editor.models.document import new_line
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views.line_view import LineView
from tests.harness import RenderHarness, walk

# 每个块类型一条（表格由装配层合并成 TableView，不走 LineView，故不在本表）
CASES = [
    ("段落", "一段普通的中文正文。"),
    ("标题", "## 二级标题"),
    ("无序列表", "- 列表项"),
    ("有序列表", "1. 第一项"),
    ("任务列表", "- [ ] 待办事项"),
    ("引用", "> 引用文本"),
    ("代码块", "```python\nprint(1)\n```"),
    ("块级公式", "$$\nx = 1\n$$"),
    ("分隔线", "---"),
    ("目录", "[toc]"),
    ("前置元数据", "---\ntitle: hi\n---"),
]


def _size_handlers(tree) -> list:
    """渲染树里挂了 on_size_change 的控件（正常应恰好一个：块级容器最外层）。"""
    return [n for n in walk(tree) if getattr(n, "on_size_change", None) is not None]


@pytest.mark.parametrize(("label", "md"), CASES, ids=[c[0] for c in CASES])
@pytest.mark.parametrize("active", [False, True], ids=["浏览态", "激活态"])
def test_every_branch_reports_height_with_current_line_number(label, md, active):
    """每个分支上报的都是 `(当前行号, 高度)`，且上方插入一行后行号立刻 +1。"""
    doc = parse_markdown(md)
    assert doc.lines, f"{label}：解析结果为空"
    line = doc.lines[0]
    index = LineIndex(doc.lines)
    seen: list[tuple[int, float]] = []

    h = RenderHarness()
    try:
        tree = h.render(
            lambda: LineView(
                line,
                index,
                cursor_off=0 if active else None,
                content_width=800.0,
                is_current_line=active,
                on_line_size_change=lambda li, height: seen.append((li, height)),
                theme_mode=ft.ThemeMode.LIGHT,
            )
        )
        handlers = _size_handlers(tree)
        assert len(handlers) == 1, (
            f"{label}：行高上报挂了 {len(handlers)} 处（应恰好 1 处，否则高度被重复计入）"
        )

        # 真机布局只给高度；行号由 LineView 现查 —— 这里模拟同一条调用
        event = types.SimpleNamespace(height=42.0)
        handlers[0].on_size_change(event)
        assert seen == [(0, 42.0)], f"{label}：上报应为 (第 0 行, 42.0)，实际 {seen}"

        # 上方插入一行：同一个控件，下一次上报必须是新的行号
        doc.lines.insert(0, new_line(raw="新插入的一行"))
        handlers[0].on_size_change(event)
        assert seen[-1] == (1, 42.0), (
            f"{label}：上方插入一行后行号应变成 1，实际 {seen[-1]}"
            "（说明行号被冻结在渲染那一刻）"
        )
    finally:
        h.dispose()


def test_size_handler_accepts_a_single_height_argument():
    """静态口径：`wrap_block` 的回调约定是 `(height)`，调用点必须已经翻译好行号。

    上一条是行为验收；这一条是**签名**验收——断言每个渲染分支传给
    `wrap_block(on_size_change=…)` 的东西确实只吃一个参数，把"传了 2 参数旧回调"
    这类错在解析层就点出来（不必等真机布局）。
    """
    import ast
    from pathlib import Path as _Path

    problems = []
    views = _Path(__file__).resolve().parent.parent / "src" / "cs_markdown_editor" / "views"
    for path in sorted(views.rglob("*.py")):
        src = path.read_text(encoding="utf-8")
        if "wrap_block(" not in src:
            continue
        for node in ast.walk(ast.parse(src)):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = (
                fn.attr
                if isinstance(fn, ast.Attribute)
                else fn.id
                if isinstance(fn, ast.Name)
                else None
            )
            if name != "wrap_block":
                continue
            arg = next((k.value for k in node.keywords if k.arg == "on_size_change"), None)
            if arg is None:
                continue
            # 传输链上唯一允许的 2 参数形态是 LineView 内部的翻译器 `_size_cb`
            ok = (isinstance(arg, ast.Name) and arg.id == "_size_cb") or (
                isinstance(arg, ast.Name) and arg.id == "on_line_size_change"
            )
            if not ok:
                problems.append(f"{path.name}:{node.lineno} ({ast.unparse(arg)})")
    assert not problems, f"wrap_block(on_size_change=…) 收到非约定形态：{problems}"
