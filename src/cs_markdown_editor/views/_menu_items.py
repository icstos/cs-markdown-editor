"""右键 / 弹出菜单的菜单项工厂：全应用统一的菜单视觉语言。

背景：右键菜单（侧边栏文件树 / 空白区 / 表格单元格 / 图片 / 元数据行 / Git 更多）
此前直接构造 ``ui.PopupMenuItem``，落到 Flet 默认样式——48px 行高、粗大的图标、
没有统一的字号与间距，菜单又高又散；而标签右键菜单（cs-ui AdvancedTabs）是另一套
「32px 行高 + 16px 图标 + 8px 间距」的紧凑桌面菜单。两套比例并存，整体观感割裂。
本模块把后者那套比例钉在一处，所有右键 / 弹出菜单共用同一种菜单项——**整块面板
（底色 / 描边 / 圆角 / 阴影 / 内边距）由 ``styles.popup_menu_theme`` 决定，同样对齐
标签菜单**；本模块只管面板里的行：

    ┌──────────────────────────────┐
    │  打开                        │  ← 行高 32 · 面板内边距 4 + 行内边距 8
    │  新建文件                    │     图标 16 + 间距 8 + 14 号字
    │  ──────────────────────────  │  ← 分隔线 8px（1px 发丝居中，左右缩进 8）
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
4. **分隔线自绘 1px 发丝（定高 8px）**，不用 ``content=None``：后者客户端画的是
   Flutter ``PopupMenuDivider``，固定 16px 高且不认 ``height``——比标签菜单的 8px 分隔
   松一倍。自绘线 + 左右 8px 缩进后与标签菜单的 ``Divider(height=8, indent=8)`` 一致。
   见 ``menu_separator``。
5. **危险动作**（删除 / 丢弃）走错误色，字与图标同色：一眼可辨，误点代价最大的项
   不该和普通项长得一样。
6. **选项类（勾选态）用前置对勾槽位**（``checked=``：选中显主色对勾、未选中留等宽空位），
   不用 Material 的 ``checked`` 字段：它只给选中行加宽前导，同菜单内文字左缘会参差不齐
   （cs-ui 语言菜单也为此自画了勾选槽位）。

对外接口：
- menu_item(label, *, icon=None, on_click=None, danger=False, disabled=False, checked=None)
- menu_separator()
- item_label(item) -> str：取菜单项文字（分隔线返回 ""）
- is_separator(item) -> bool：是不是分隔线
- ITEM_HEIGHT / ITEM_FONT_SIZE / ICON_SIZE / ICON_GAP / ITEM_PAD_H / MENU_WIDTH /
  ITEM_CONTENT_WIDTH / SEPARATOR_HEIGHT / SEPARATOR_INSET：与测试共用的比例常量
"""

from collections.abc import Callable
from typing import Any

import ui

from cs_markdown_editor.styles import FONT_MAIN, FONT_MAIN_FALLBACK, MENU_PANEL_PAD

# ---- 比例（与 cs-ui AdvancedTabs 标签右键菜单同档：212 宽 / 32 行高 / 14 字 / 16 图标 / 8 间距）----
ITEM_HEIGHT = 32
ITEM_FONT_SIZE = ui.FONT_SIZE["body"]  # 14
ICON_SIZE = ui.ICON_SIZE["md"]  # 16
ICON_GAP = ui.SPACE["2"]  # 8
# 行左右内边距 8（= 标签菜单 _menu_row 的 horizontal: 8）；再加面板内边距 4（主题
# menu_padding，见 styles.popup_menu_theme）→ 图标距面板左缘 12px，与标签菜单逐像素对齐。
ITEM_PAD_H = 8
# 面板定宽 212（对齐标签菜单 MENU_WIDTH）：同一份条目在文件树与标签上右键看到的是同档
# 宽的面板，不再随最长项忽宽忽窄。行内容宽 = 面板 − 2×面板内边距 − 2×行内边距 = 188。
MENU_WIDTH = 212  # 面板宽目标（= 标签菜单）；MENU_PANEL_PAD 是主题 menu_padding 的同一个值
ITEM_CONTENT_WIDTH = MENU_WIDTH - 2 * MENU_PANEL_PAD - 2 * ITEM_PAD_H
# 分隔线：1px 发丝居中 + 左右各 8 缩进，8px 高的紧凑占位（标签菜单 MENU_SEP_HEIGHT=8）
SEPARATOR_HEIGHT = 8
SEPARATOR_INSET = 8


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
            # 定宽内容：菜单面板因此与标签右键菜单同宽（212），不随最长项忽宽忽窄
            width=ITEM_CONTENT_WIDTH,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


def menu_separator() -> ui.PopupMenuItem:
    """分隔线：8px 高的紧凑占位（1px 发丝居中 + 左右各 8px 缩进）。

    不用 ``content=None``（Flet 约定的分隔写法）：那样客户端画的是 Flutter
    ``PopupMenuDivider``——固定 16px 高、不认 ``height``，比标签菜单的 8px 分隔松一倍，
    菜单一看就比标签右键菜单「散」。改自绘 1px 发丝 + 定高 8px，与 cs-ui 标签菜单的
    ``Divider(height=8, leading_indent=8, trailing_indent=8)`` 一致。
    不绑 on_click：不可点、不悬停高亮。
    """
    return ui.PopupMenuItem(
        height=SEPARATOR_HEIGHT,
        padding=ui.Padding.symmetric(horizontal=0, vertical=0),
        disabled=True,  # 不可点、不悬停高亮（否则点分隔线会收起菜单）
        content=ui.Container(
            height=SEPARATOR_HEIGHT,
            alignment=ui.Alignment.CENTER,
            padding=ui.Padding.symmetric(horizontal=SEPARATOR_INSET),
            # 定宽与菜单项同宽：无边容器会撑满父约束、把菜单面板撑得比行还宽
            content=ui.Container(
                width=ITEM_CONTENT_WIDTH,
                height=1,
                bgcolor=ui.Colors.OUTLINE_VARIANT,
            ),
        ),
    )


def is_separator(item: ui.PopupMenuItem) -> bool:
    """是不是分隔线（``menu_separator`` 的产物）。

    分隔线自绘 1px 发丝（内容不是菜单项的 Row），所以不能再用 ``content is None``
    认分隔线了；测试与调用方统一走这个判定。
    """
    return not isinstance(getattr(item, "content", None), ui.Row)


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
