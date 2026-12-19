"""分隔线（HR）颜色测试：与一级标题（H1）颜色一致。

覆盖：
- 亮/暗主题下，浏览态分隔线横线颜色 == `heading_text_color(1, c)`；
- 激活态仍走源码编辑分支（原行为不变），横线分支只在非激活态渲染。
"""

import sys
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.styles import get_colors, heading_text_color
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views.line_view import LineView
from tests.harness import RenderHarness, walk

THEME_MODES: tuple[ft.ThemeMode, ...] = (ft.ThemeMode.LIGHT, ft.ThemeMode.DARK)


def _render_hr_line(mode: ft.ThemeMode) -> list[ft.Container]:
    """渲染非激活 HR 行，返回高度为 1 的横线容器列表。"""
    doc = parse_markdown("---")
    line = doc.lines[0]
    index = LineIndex()
    index.reset(doc.lines)

    @ft.component
    def _Root() -> ft.Control:
        return LineView(line, index, is_current_line=False, theme_mode=mode)

    harness = RenderHarness()
    try:
        harness.page.theme_mode = mode
        harness.render(_Root)
        return [
            node
            for node in walk(harness.tree)
            if isinstance(node, ft.Container)
            and node.height == 1
            and node.bgcolor is not None
        ]
    finally:
        harness.dispose()


def test_hr_line_color_matches_h1_in_both_themes() -> None:
    """亮/暗主题下分隔线横线颜色与 H1 标题文字色完全一致。"""
    for mode in THEME_MODES:
        expected = heading_text_color(1, get_colors(mode))
        lines = _render_hr_line(mode)
        assert lines, f"{mode}: 未找到 HR 横线容器"
        assert all(node.bgcolor == expected for node in lines), (
            f"{mode}: 分隔线颜色应为 H1 色 {expected!r}，"
            f"实际 {[node.bgcolor for node in lines]}"
        )


def test_hr_active_line_still_uses_source_branch() -> None:
    """激活态 HR 行仍走源码编辑分支（不渲染横线容器，既有交互不变）。"""
    doc = parse_markdown("---")
    line = doc.lines[0]
    index = LineIndex()
    index.reset(doc.lines)

    @ft.component
    def _Root() -> ft.Control:
        return LineView(line, index, is_current_line=True, cursor_off=0)

    harness = RenderHarness()
    try:
        harness.page.theme_mode = ft.ThemeMode.LIGHT
        harness.render(_Root)
        marker_lines = [
            node
            for node in walk(harness.tree)
            if isinstance(node, ft.Container)
            and node.height == 1
            and node.bgcolor is not None
        ]
        assert marker_lines == []
    finally:
        harness.dispose()
