"""格式工具栏。

按钮分两组：
- 块级（标题 / 列表 / 引用 / 代码块 / 分隔线）：改变当前行块类型。
- 行内（加粗 / 斜体 / 行内代码 / 链接 / 删除线）：在激活段上包裹或解包语法。

以紧凑、低干扰的方式承载常用格式操作，符合 Typora 式写作节奏。

行内按钮 tooltip 动态读取 ShortcutManager 自定义键位：用户改键位后 tooltip
立即反映新组合，与设置页保持一致。
"""

from collections.abc import Callable

import ui

from cs_markdown_editor.services.shortcuts import ShortcutManager
from cs_markdown_editor.styles import Radius, Spacing, _current_colors

# 修饰键集合：capitalize 显示（Ctrl/Shift/Alt），与 settings_dialog._format_combo_display 一致
_MOD_KEYS = {"ctrl", "shift", "alt"}


def format_combo(combo: str) -> str:
    """把规范化组合键字符串转为展示形式：ctrl+shift+s → Ctrl+Shift+S。

    与 settings_dialog._format_combo_display 逻辑一致（空串返回 "" 而非"未绑定"，
    供 tooltip 拼接判断）。
    """
    if not combo:
        return ""
    parts = []
    for part in combo.split("+"):
        if part in _MOD_KEYS:
            parts.append(part.capitalize())
        elif part == ",":
            parts.append(",")
        else:
            parts.append(part.upper())
    return "+".join(parts)


def shortcut_tip(
    shortcut_mgr: ShortcutManager | None,
    label: str,
    action_id: str,
    layer: str = "edit",
) -> str:
    """组合 tooltip：动作名 + 当前键位（如 ``加粗  Ctrl+B``）。

    键位从 ShortcutManager 动态读取（用户改键位后 tooltip 立即同步）；
    无管理器或无绑定（空串）时只显示动作名。
    工具栏与选区悬浮工具条共用此口径：tooltip 文案只有一处真源。
    """
    if shortcut_mgr is None:
        return label
    combo = format_combo(shortcut_mgr.shortcut(layer, action_id))
    return f"{label}  {combo}" if combo else label


def _btn(
    icon: str, tooltip: str, on_click: Callable[[], None], toggle_on: bool = False
) -> ui.Control:
    c = _current_colors()  # 当前主题颜色（亮/暗）
    return ui.IconButton(
        icon=icon,
        tooltip=tooltip,
        on_click=lambda e: on_click(),
        icon_size=18,
        style=ui.ButtonStyle(
            color=c.link if toggle_on else c.muted,
            bgcolor=ui.Colors.with_opacity(0.10 if toggle_on else 0.0, c.link),
            padding=Spacing.SM,
            shape=ui.RoundedRectangleBorder(radius=Radius.LG),
            animation_duration=160,
        ),
    )


def _divider() -> ui.Control:
    c = _current_colors()  # 当前主题颜色（亮/暗）
    return ui.Container(
        width=1, height=20, bgcolor=c.border, margin=ui.Margin.symmetric(horizontal=Spacing.SM)
    )


@ui.component
def Toolbar(
    shortcut_mgr,
    on_h1: Callable[[], None],
    on_h2: Callable[[], None],
    on_h3: Callable[[], None],
    on_paragraph: Callable[[], None],
    on_list: Callable[[], None],
    on_task: Callable[[], None],
    on_quote: Callable[[], None],
    on_code_block: Callable[[], None],
    on_hr: Callable[[], None],
    on_math_block: Callable[[], None],
    on_table: Callable[[], None],
    on_bold: Callable[[], None],
    on_italic: Callable[[], None],
    on_highlight: Callable[[], None],
    on_code: Callable[[], None],
    on_link: Callable[[], None],
    on_inline_math: Callable[[], None],
    on_strike: Callable[[], None],
):
    """格式工具栏：仅返回按钮 Row，外层 _tool_area 提供容器与边框。

    shortcut_mgr：ShortcutManager 实例，用于读取行内格式按钮的自定义键位。
    """

    def _tip(label: str, action_id: str) -> str:
        """组合 tooltip：动作名 + 键位（无绑定时仅显示动作名）。"""
        return shortcut_tip(shortcut_mgr, label, action_id)

    return ui.Row(
        controls=[
            _btn(ui.Icons.TITLE, "一级标题  Ctrl+1", on_h1),
            _btn(ui.Icons.FORMAT_SIZE, "二级标题  Ctrl+2", on_h2),
            _btn(ui.Icons.TEXT_FIELDS, "三级标题  Ctrl+3", on_h3),
            _btn(ui.Icons.FORMAT_ALIGN_LEFT, "正文段落", on_paragraph),
            _divider(),
            _btn(ui.Icons.FORMAT_LIST_BULLETED, "无序列表", on_list),
            _btn(ui.Icons.CHECK_BOX_OUTLINED, _tip("任务列表", "format_task"), on_task),
            _btn(ui.Icons.FORMAT_QUOTE, _tip("引用", "format_quote"), on_quote),
            _btn(ui.Icons.CODE, _tip("代码块", "format_code_block"), on_code_block),
            _btn(ui.Icons.FUNCTIONS, "公式块  Ctrl+Shift+M", on_math_block),
            _btn(ui.Icons.TABLE_CHART, _tip("表格", "format_table"), on_table),
            _btn(ui.Icons.HORIZONTAL_RULE, "分隔线", on_hr),
            _divider(),
            _btn(ui.Icons.FORMAT_BOLD, _tip("加粗", "format_bold"), on_bold),
            _btn(ui.Icons.FORMAT_ITALIC, _tip("斜体", "format_italic"), on_italic),
            _btn(ui.Icons.HIGHLIGHT, _tip("高亮", "format_highlight"), on_highlight),
            _btn(ui.Icons.CODE, _tip("行内代码", "format_code"), on_code),
            _btn(ui.Icons.LINK, _tip("链接", "format_link"), on_link),
            _btn(ui.Icons.FUNCTIONS, _tip("行内公式", "format_inline_math"), on_inline_math),
            _btn(ui.Icons.FORMAT_STRIKETHROUGH, _tip("删除线", "format_strike"), on_strike),
        ],
        spacing=2,
        wrap=True,
        run_spacing=4,
    )
