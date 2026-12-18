"""右键 / 弹出菜单的菜单项工厂：全应用统一的菜单视觉语言。

背景：右键菜单（侧边栏文件树 / 空白区 / 表格单元格 / 图片 / 元数据行 / Git 更多）
此前直接构造 ``ui.PopupMenuItem``，落到 Flet 默认样式——48px 行高、粗大的图标、
没有统一的字号与间距，菜单又高又散；而标签右键菜单（cs-ui AdvancedTabs）是另一套
「32px 行高 + 16px 图标 + 8px 间距」的紧凑桌面菜单。两套比例并存，整体观感割裂。
本模块把后者那套比例钉在一处，所有右键 / 弹出菜单共用同一种菜单项：

    ┌──────────────────────────────┐
    │  打开                        │  ← 行高 32 · 左内边距 10
    │  新建文件                    │     图标 16 + 间距 8 + 14 号字
    │  ──────────────────────────  │  ← 分隔线 9px（1px 发丝居中）
    │  删除                        │  ← danger：红字红图标
    └──────────────────────────────┘

设计要点（改样式前先读）：

1. **行内布局自己拼（``content=Row``），不用 Flet 的 ``icon=`` 字段**：图标尺寸 / 颜色、
   字号 / 字族 / 回退链、图标与文字的间距都要可控，而 ``icon=`` 的排版由客户端决定，
   随 Flet 版本漂移。
2. **文字走 cs-ui 字体配置**（``FONT_MAIN`` + ``FONT_MAIN_FALLBACK`` 成对携带）：只写
   族名不带回退链，中文会落到 Flutter 自己的兜底字体。字号取 body 档（14），与标签
   右键菜单（cs-ui AdvancedTabs 的 ``_menu_row``）同档。
3. **颜色一律走 Flet 角色色**（``ON_SURFACE`` / ``ON_SURFACE_VARIANT`` / ``ERROR`` /
   ``disabled_layer()``）：明暗主题由 Flutter 按 ColorScheme 运行时解析，不写死灰阶——
   写死的灰在深色底上会糊成一团。
4. **分隔线用 ``content=None`` 的矮项**（Flet 约定的菜单分隔写法，客户端渲染为
   ``PopupMenuDivider``）：只给 9px 高度，避免默认 48px 的空白把菜单撑散。
5. **危险动作**（删除 / 丢弃）走错误色，字与图标同色：一眼可辨，误点代价最大的项
   不该和普通项长得一样。
6. **选项类（勾选态）用前置对勾槽位**（``checked=``：选中显主色对勾、未选中留等宽空位），
   不用 Material 的 ``checked`` 字段：它只给选中行加宽前导，同菜单内文字左缘会参差不齐
   （cs-ui 语言菜单也为此自画了勾选槽位）。

对外接口：
- menu_item(label, *, icon=None, on_click=None, danger=False, disabled=False, checked=None)
- menu_separator()
- item_label(item) -> str：取菜单项文字（分隔线返回 ""）
- ITEM_HEIGHT / ITEM_FONT_SIZE / ICON_SIZE / SEPARATOR_HEIGHT：与测试共用的比例常量
"""

from collections.abc import Callable
from typing import Any

import ui

from cs_markdown_editor.styles import FONT_MAIN, FONT_MAIN_FALLBACK

# ---- 比例（与 cs-ui AdvancedTabs 标签右键菜单同档：32 行高 / 14 字 / 16 图标 / 8 间距）----
ITEM_HEIGHT = 32
ITEM_FONT_SIZE = ui.FONT_SIZE["body"]  # 14
ICON_SIZE = ui.ICON_SIZE["md"]  # 16
ICON_GAP = ui.SPACE["2"]  # 8
ITEM_PAD_H = 10  # 左右内边距：面板圆角 8 下文字不贴边
# 分隔线：1px 发丝居中绘制，上下各留 4px → 9px 的紧凑占位（Flutter Divider 默认 16）
SEPARATOR_HEIGHT = 9


def menu_item(
    label: str,
    *,
    icon: Any = None,
    on_click: Callable[[Any], None] | None = None,
    danger: bool = False,
    disabled: bool = False,
    checked: bool | None = None,
) -> ui.PopupMenuItem:
    """构造一个菜单项（紧凑桌面菜单样式）。

    Args:
        label: 菜单文字。
        icon: 左侧图标（``ui.Icons.*``）。同一菜单内要么都给、要么都不给——
            混用时无图标的行文字左对齐（与标签右键菜单同一约定）。
        on_click: 点击回调（收到 Flet 事件对象）。``disabled=True`` 时不绑定。
        danger: 危险动作（删除等）：文字与图标都取错误色。
        disabled: 置灰不可点：文字 / 图标退到禁用层，且不绑点击。
        checked: ``None`` = 普通项（不占勾选槽）；``True`` / ``False`` = 选项类
            菜单（对齐方式等）：选中行前置主色对勾，未选中行留等宽空位——
            不能用 Material 的 ``checked`` 字段，否则选中与未选中的缩进不一致。

    返回的 ``ui.PopupMenuItem`` 其 ``content`` 是自绘的 ``Row``——需要取回文字请用
    :func:`item_label`，不要假设 ``content`` 是字符串。
    """
    if disabled:
        fg = ui.disabled_layer()
        icon_fg = ui.disabled_layer()
    elif danger:
        fg = ui.Colors.ERROR
        icon_fg = ui.Colors.ERROR
    else:
        fg = ui.Colors.ON_SURFACE
        icon_fg = ui.Colors.ON_SURFACE_VARIANT

    row_controls: list[ui.Control] = []
    if checked is not None:
        # 勾选槽位：选中显勾（主色）、未选中留等宽空位 → 同菜单文字左缘对齐
        row_controls.append(
            ui.Icon(ui.Icons.CHECK_ROUNDED, size=ICON_SIZE, color=ui.Colors.PRIMARY)
            if checked
            else ui.Container(width=ICON_SIZE, height=ICON_SIZE)
        )
    if icon is not None:
        row_controls.append(ui.Icon(icon, size=ICON_SIZE, color=icon_fg))
    row_controls.append(
        ui.Text(
            value=label,
            size=ITEM_FONT_SIZE,
            color=fg,
            font_family=FONT_MAIN,
            font_family_fallback=FONT_MAIN_FALLBACK,
            max_lines=1,
            overflow=ui.TextOverflow.ELLIPSIS,
        )
    )
    return ui.PopupMenuItem(
        height=ITEM_HEIGHT,
        # 只留左右内边距：行高由 height 定，垂直 padding 会把它撑出多余的空白
        padding=ui.Padding.symmetric(horizontal=ITEM_PAD_H, vertical=0),
        disabled=disabled,
        mouse_cursor=None if disabled else ui.MouseCursor.CLICK,
        on_click=None if disabled else on_click,
        content=ui.Row(
            controls=row_controls,
            spacing=ICON_GAP,
            tight=True,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


def menu_separator() -> ui.PopupMenuItem:
    """分隔线：``content=None`` 的矮项（客户端按 Flet 约定画 PopupMenuDivider）。"""
    return ui.PopupMenuItem(height=SEPARATOR_HEIGHT)


def item_label(item: ui.PopupMenuItem) -> str:
    """取菜单项文字：自绘 Row 里那颗 ``Text`` 的 value；分隔线返回 ""。"""
    content = getattr(item, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, ui.Row):
        for control in content.controls:
            if isinstance(control, ui.Text):
                return str(control.value or "")
    return ""
