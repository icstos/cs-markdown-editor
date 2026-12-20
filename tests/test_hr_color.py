"""分隔线（HR）颜色测试：保持浅色、克制，并与整体线条层次协调。

覆盖：
- 亮/暗主题下，浏览态分隔线横线颜色 == `hr_color(c)`（muted 中性灰低透明度派生）；
- 横线为浅色：与背景对比度小于 2，且比块边界 `Colors.border` 略清晰一档；
- 不再复用 H1 标题色（避免横线与标题争夺视觉重心）；
- 激活态仍走源码编辑分支（原行为不变），横线分支只在非激活态渲染。
"""

import sys
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.styles import (
    HR_ALPHA,
    Colors,
    get_colors,
    heading_text_color,
    hr_color,
)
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


def _rgb(color: str) -> tuple[int, int, int]:
    hex_color = color.lstrip("#")
    return tuple(int(hex_color[i : i + 2], 16) for i in (0, 2, 4))


def _luminance(rgb: tuple[int, int, int]) -> float:
    channels = []
    for value in rgb:
        c = value / 255
        channels.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = channels
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = _luminance(a), _luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _composite(foreground: str, alpha: float, background: str) -> tuple[int, int, int]:
    fg, bg = _rgb(foreground), _rgb(background)
    return tuple(round(alpha * f + (1 - alpha) * b) for f, b in zip(fg, bg))


def _is_light_hr(c: Colors) -> bool:
    """横线为浅色：与背景对比度 < 2，且比块边界 border 略清晰一档。"""
    hr = _composite(c.muted, HR_ALPHA, c.bg)
    bg = _rgb(c.bg)
    return _contrast(_rgb(c.border), bg) < _contrast(hr, bg) < 2.0


def test_hr_line_color_is_light_neutral_in_both_themes() -> None:
    """亮/暗主题下分隔线横线颜色 == hr_color(c)，浅色且比块边界略清晰。"""
    for mode in THEME_MODES:
        colors = get_colors(mode)
        expected = hr_color(colors)
        lines = _render_hr_line(mode)
        assert lines, f"{mode}: 未找到 HR 横线容器"
        assert all(node.bgcolor == expected for node in lines), (
            f"{mode}: 分隔线颜色应为 hr_color {expected!r}，"
            f"实际 {[node.bgcolor for node in lines]}"
        )
        assert _is_light_hr(colors), f"{mode}: 分隔线应保持浅色且比块边界略清晰"


def test_hr_line_is_not_h1_color() -> None:
    """分隔线不再复用 H1 标题色：保持浅色中性灰，不抢标题视觉重心。"""
    for mode in THEME_MODES:
        colors = get_colors(mode)
        assert hr_color(colors) != heading_text_color(1, colors)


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