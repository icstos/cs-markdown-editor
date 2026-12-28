"""语法补全下拉弹层（纯受控组件：可见性 / 位置 / 候选项 / 高亮下标均由父层算好传入）。

视觉与文档内搜索浮层 / 选区悬浮工具条同一套浮层语言：surface 底 + 1px 描边 +
Radius.XL 圆角 + OVERLAY 阴影。头部说明当前补全类型，行内展示「主标题 + 辅助路径」，
底部一行轻量键盘提示（↑↓ 选择 · Tab 确认 · Esc 关闭）——文案密度克制、操作可发现。

分工：``views.editor._completion`` 负责何时显示 / 显示什么 / 点击后做什么；
本模块只负责长什么样（props 驱动，``@ui.memo`` 记忆化）。
"""

from __future__ import annotations

from collections.abc import Callable

import ui

from cs_text_editor.knowledge.completion import CompletionItem
from cs_text_editor.styles import (
    FONT_MAIN,
    FONT_MONO,
    Elevation,
    Radius,
    Spacing,
    card_shadow,
    get_colors,
)

__all__ = [
    "POPUP_FOOTER_H",
    "POPUP_HEADER_H",
    "POPUP_PAD_V",
    "POPUP_ROW_H",
    "POPUP_WIDTH",
    "CompletionPopup",
]

#: 弹层几何（px）：渲染尺寸与定位计算（views.editor._completion）共用同一份常量
POPUP_WIDTH = 300
POPUP_HEADER_H = 26
POPUP_ROW_H = 32
POPUP_FOOTER_H = 22
POPUP_PAD_V = 4

_KIND_META: dict[str, tuple[str, str]] = {
    "note": ("链接到笔记", ui.Icons.DESCRIPTION_OUTLINED),
    "heading": ("插入标题", ui.Icons.TITLE),
    "tag": ("插入标签", ui.Icons.TAG),
}


@ui.memo
@ui.component
def CompletionPopup(
    *,
    visible: bool,
    left: float,
    top: float,
    width: int,
    height: int,
    items: tuple[CompletionItem, ...],
    active: int,
    kind: str,
    on_pick: Callable[[int], None],
    theme_mode: ui.ThemeMode | None = None,
) -> ui.Control:
    """补全弹层：header（类型 + Tab 提示）+ 候选项列表 + footer（键盘提示）。"""
    c = get_colors(theme_mode)
    is_dark = theme_mode == ui.ThemeMode.DARK
    title, header_icon = _KIND_META.get(kind, _KIND_META["note"])

    header = ui.Container(
        height=POPUP_HEADER_H,
        padding=ui.Padding.symmetric(horizontal=Spacing.MD),
        content=ui.Row(
            controls=[
                ui.Icon(header_icon, size=12, color=c.muted),
                ui.Text(
                    title,
                    size=10,
                    color=c.muted,
                    font_family=FONT_MAIN,
                    weight=ui.FontWeight.W_600,
                ),
                ui.Container(expand=True),
                ui.Text(
                    "Tab 选择",
                    size=10,
                    color=c.muted,
                    font_family=FONT_MONO,
                ),
            ],
            spacing=Spacing.XS,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )

    rows: list[ui.Control] = []
    for index, item in enumerate(items):
        is_active = index == active
        rows.append(
            ui.Container(
                key=f"completion-item-{index}",
                height=POPUP_ROW_H,
                # 按下即确认（on_tap_down）而非松手（on_click）：按下的一瞬光标
                # TextField 会失焦、编辑器随即把弹层收起，等松手时控件已不在树上，
                # on_click 不会再来。按下事件在失焦之前就已发出，不会落空。
                on_tap_down=lambda e, i=index: on_pick(i),
                ink=True,
                bgcolor=ui.Colors.with_opacity(0.10, c.link) if is_active else None,
                border_radius=Radius.MD,
                padding=ui.Padding.symmetric(horizontal=Spacing.MD),
                alignment=ui.Alignment.CENTER_LEFT,
                content=ui.Row(
                    controls=[
                        ui.Icon(
                            ui.Icons.DESCRIPTION_OUTLINED if kind != "tag" else ui.Icons.TAG,
                            size=13,
                            color=c.link if is_active else c.muted,
                        ),
                        ui.Text(
                            item.label,
                            size=12,
                            color=c.text,
                            font_family=FONT_MAIN,
                            weight=ui.FontWeight.W_600 if is_active else ui.FontWeight.W_500,
                            max_lines=1,
                            overflow=ui.TextOverflow.ELLIPSIS,
                            expand=True,
                        ),
                        ui.Text(
                            item.detail,
                            size=10,
                            color=c.muted,
                            font_family=FONT_MONO,
                            width=126,
                            text_align=ui.TextAlign.RIGHT,
                            max_lines=1,
                            overflow=ui.TextOverflow.ELLIPSIS,
                        )
                        if item.detail
                        else ui.Container(),
                    ],
                    spacing=Spacing.SM,
                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                ),
            )
        )

    footer = ui.Container(
        height=POPUP_FOOTER_H,
        padding=ui.Padding.symmetric(horizontal=Spacing.MD),
        content=ui.Row(
            controls=[
                ui.Text("↑↓", size=10, color=c.muted, font_family=FONT_MONO),
                ui.Text("选择", size=10, color=c.muted, font_family=FONT_MAIN),
                ui.Container(width=Spacing.SM),
                ui.Text("Tab", size=10, color=c.muted, font_family=FONT_MONO),
                ui.Text("确认", size=10, color=c.muted, font_family=FONT_MAIN),
                ui.Container(expand=True),
                ui.Text("Esc", size=10, color=c.muted, font_family=FONT_MONO),
                ui.Text("关闭", size=10, color=c.muted, font_family=FONT_MAIN),
            ],
            spacing=Spacing.XS,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )

    return ui.Container(
        visible=visible,
        left=left,
        top=top,
        width=width,
        height=height,
        bgcolor=c.surface,
        border=ui.Border.all(1, c.border),
        border_radius=Radius.XL,
        clip_behavior=ui.ClipBehavior.HARD_EDGE,
        shadow=card_shadow(Elevation.OVERLAY, is_dark=is_dark),
        padding=ui.Padding.symmetric(vertical=POPUP_PAD_V),
        content=ui.Column(
            controls=[header, *rows, footer],
            spacing=0,
            tight=True,
        ),
    )
