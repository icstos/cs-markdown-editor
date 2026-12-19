"""引用层级配色与标题色阶对应测试。

设计口径（见 `styles.py` 引用层级配色注释）：
- 引用级别 1..6 与标题级别 H1..H6 一一对应，强调条颜色与标题文字色同源同值；
- 0/负数钳制到 1，7+ 钳制到 6（不循环、不报错）；
- 引用底色由同级别强调色按 `QUOTE_BG_ALPHA` 派生，同色相、逐级可辨；
- 缺少 heading_colors 时分别回退 `quote_bar` / `quote_bg`；
- 多级嵌套引用逐层包裹：外层 H1 → 内层 H(lvl)，底色只挂最外层。
"""

import sys
from dataclasses import replace
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.models.document import BlockType, Line
from cs_markdown_editor.styles import (
    _DARK,
    _LIGHT,
    QUOTE_BAR_WIDTH,
    QUOTE_BG_ALPHA,
    Colors,
    get_colors,
    heading_text_color,
    quote_bg_color,
    quote_level,
    quote_level_color,
)
from cs_markdown_editor.views._block_frame import wrap_block

THEME_MODES: tuple[ft.ThemeMode, ...] = (ft.ThemeMode.LIGHT, ft.ThemeMode.DARK)


def _quote_wrapper_containers(line: Line) -> list[ft.Container]:
    """从 `wrap_block` 结果中由外到内收集带边框的引用包裹容器。"""
    tree = wrap_block(ft.Container(), line, 16)
    containers: list[ft.Container] = []
    node: object = tree
    while isinstance(node, ft.Container):
        if node.border is not None:
            containers.append(node)
        node = node.content
    return containers


def test_quote_level_color_matches_heading_colors_in_both_themes() -> None:
    """1..6 级引用强调色与同级别标题文字色逐字相等（亮/暗两套主题）。"""
    for mode in THEME_MODES:
        c = get_colors(mode)
        for level in range(1, 7):
            assert quote_level_color(level, c) == heading_text_color(level, c), (
                f"{mode} level={level}: 引用色未与标题色对齐"
            )


def test_quote_level_color_clamps_out_of_range() -> None:
    """越界层级钳制：0 / 负数 → H1，7+ → H6。"""
    for c in (_LIGHT, _DARK):
        assert quote_level_color(0, c) == heading_text_color(1, c)
        assert quote_level_color(-3, c) == heading_text_color(1, c)
        assert quote_level_color(7, c) == heading_text_color(6, c)
        assert quote_level_color(99, c) == heading_text_color(6, c)
    assert quote_level(0) == 1
    assert quote_level(7) == 6


def test_quote_bg_color_derived_from_same_level_accent() -> None:
    """引用底色 = 同级别强调色按固定不透明度派生，且各级颜色互不相同。"""
    for mode in THEME_MODES:
        c = get_colors(mode)
        bgs: list[str] = []
        for level in range(1, 7):
            expected = ft.Colors.with_opacity(QUOTE_BG_ALPHA, quote_level_color(level, c))
            got = quote_bg_color(level, c)
            assert got == expected
            bgs.append(got)
        assert len(set(bgs)) == 6, f"{mode}: 六级引用底色应逐级可辨"


def test_quote_color_falls_back_without_heading_colors() -> None:
    """主题未提供 heading_colors 时：强调色回退 quote_bar，底色回退 quote_bg。"""
    bare: Colors = replace(_LIGHT, heading_colors={})
    assert quote_level_color(3, bare) == bare.quote_bar
    assert quote_bg_color(3, bare) == bare.quote_bg


def test_multi_level_quote_wrappers_color_mapping() -> None:
    """4 级引用逐层包裹：由外到内边框色 = H1..H4，仅最外层带同级别底色。"""
    line = Line(block_type=BlockType.QUOTE, raw="> > > > 深引用", level=4)
    containers = _quote_wrapper_containers(line)

    assert len(containers) == 4
    border_colors = [
        container.border.left.color for container in containers
    ]
    expected_colors = [heading_text_color(level, _LIGHT) for level in range(1, 5)]
    assert border_colors == expected_colors
    assert all(
        container.border.left.width == QUOTE_BAR_WIDTH for container in containers
    )
    assert containers[0].bgcolor == quote_bg_color(4, _LIGHT)
    assert all(container.bgcolor is None for container in containers[1:])


def test_single_level_quote_uses_level_one_color() -> None:
    """单级引用使用 H1 色强调条 + H1 色相底色。"""
    line = Line(block_type=BlockType.QUOTE, raw="> 引用", level=0)
    containers = _quote_wrapper_containers(line)

    assert len(containers) == 1
    assert containers[0].border.left.color == heading_text_color(1, _LIGHT)
    assert containers[0].bgcolor == quote_bg_color(1, _LIGHT)


def test_non_quote_line_has_no_quote_wrapper() -> None:
    """非引用行不产生引用包裹容器（回归：不破坏其他块类型）。"""
    for block_type, raw in (
        (BlockType.PARAGRAPH, "正文"),
        (BlockType.HEADING, "# 标题"),
        (BlockType.LIST_UO, "- 列表"),
    ):
        line = Line(block_type=block_type, raw=raw, level=1)
        assert _quote_wrapper_containers(line) == []
