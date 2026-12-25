"""文件操作对话框（输入对话框 + 确认对话框）。

为右键菜单的文件操作提供统一的对话框 UI：
- FileActionDialog(mode="input")：新建文件/文件夹、重命名等需要用户输入名称的场景
- FileActionDialog(mode="confirm")：删除等需要用户确认的场景

视觉风格与 views/tab_bar.py 的 ConfirmCloseDialog 保持一致：
半透明遮罩 + 卡片弹层 + 圆角阴影。
"""

from collections.abc import Callable

import ui

from cs_markdown_editor.styles import (
    FONT_MAIN,
    Elevation,
    Radius,
    Spacing,
    card_shadow,
    get_colors,
)
from cs_markdown_editor.views.native_scope import native_focus_hooks

# 危险操作（删除）的警示色：图标 / 描边用鲜红；按钮底色再深一档，
# 配纯白文字才能达到 WCAG AA（白字 vs #D1343A ≈ 4.9:1），
# 不能用同一个红色既当文字又当背景——那样文字会“消失”在按钮里
_DANGER_COLOR = "#E5484D"
_DANGER_BG = "#D1343A"
# 普通确认按钮底色：比主题 link 蓝深一档，白字对比度 ≥ 5:1（亮暗各取一个）
_PRIMARY_BG_LIGHT = "#0958D9"
_PRIMARY_BG_DARK = "#2563EB"


def _confirm_button_colors(
    danger: bool, theme_mode: ui.ThemeMode | str
) -> tuple[str, str]:
    """确认按钮的（文字色, 背景色）：两种形态都是白字 + 深底，保证清晰可读。"""
    if danger:
        return ui.Colors.WHITE, _DANGER_BG
    is_dark = theme_mode == ui.ThemeMode.DARK or str(theme_mode).endswith("DARK")
    return ui.Colors.WHITE, (_PRIMARY_BG_DARK if is_dark else _PRIMARY_BG_LIGHT)


@ui.component
def FileActionDialog(
    visible: bool,
    mode: str,
    title: str,
    theme_mode: ui.ThemeMode,
    confirm_label: str,
    on_confirm: Callable,
    on_cancel: Callable[[], None],
    cancel_label: str = "取消",
    # input 模式专用
    input_label: str = "",
    input_value: str = "",
    input_hint: str = "",
    location_hint: str | None = None,
    # confirm 模式专用
    message: str = "",
    danger: bool = False,
    icon: str = ui.Icons.HELP_OUTLINE,
    # 外部输入焦点域 ref：输入框聚焦时置 token，KeyDispatcher 据此不再把
    # 文档编辑快捷键（Ctrl+A 等）误作用到编辑器
    native_input_ref: ui.Ref | None = None,
):
    """文件操作统一对话框。

    mode="input"：显示 TextField 供用户输入名称，确认时调用 on_confirm(value: str)。
    mode="confirm"：显示确认消息，确认时调用 on_confirm()。

    on_confirm 的签名因 mode 而异：
    - input 模式：on_confirm(value: str) — 传入用户输入的文本
    - confirm 模式：on_confirm() — 无参数

    danger=True 时确认按钮使用红色（如删除操作）。
    location_hint 用于 input 模式，显示目标路径（如"在 /path/to/dir 创建"）。
    """
    c = get_colors(theme_mode)
    is_dark = theme_mode == ui.ThemeMode.DARK
    # input 模式内部 state 跟踪输入值（不受外部 input_value 限制，支持自由编辑）
    text_value, set_text_value = ui.use_state(input_value)

    def _text_btn(label: str, on_click: Callable, color: str) -> ui.Control:
        return ui.TextButton(
            label,
            on_click=lambda e: on_click(),
            style=ui.ButtonStyle(color=color),
        )

    def _on_submit(e):
        """TextField 回车提交。"""
        if mode == "input":
            val = text_value.strip()
            if val:
                on_confirm(val)
        else:
            on_confirm()

    # 图标颜色：危险操作用红色，普通操作用主题色
    icon_color = _DANGER_COLOR if danger else c.link

    # ---- 确认按钮 ----
    confirm_color, confirm_bgcolor = _confirm_button_colors(danger, theme_mode)
    confirm_btn = ui.ft.Button(
        confirm_label,
        on_click=lambda e: _on_submit(e),
        color=confirm_color,
        bgcolor=confirm_bgcolor,
    )

    # ---- 内容区 ----
    focus_h, blur_h = native_focus_hooks(native_input_ref)
    if mode == "input":
        content_body = ui.Column(
            controls=[
                ui.Text(
                    value=location_hint,
                    size=11,
                    color=c.muted,
                    font_family=FONT_MAIN,
                    max_lines=2,
                    overflow=ui.TextOverflow.ELLIPSIS,
                )
                if location_hint
                else ui.Container(height=0),
                ui.Container(height=Spacing.SM),
                ui.TextField(
                    value=text_value,
                    hint_text=input_hint,
                    label=input_label,
                    dense=True,
                    border=ui.OutlineInputBorder(),
                    text_size=13,
                    text_style=ui.TextStyle(font_family=FONT_MAIN),
                    autofocus=True,
                    on_change=lambda e: set_text_value(e.control.value or ""),
                    on_focus=focus_h,
                    on_blur=blur_h,
                    on_submit=_on_submit,
                ),
            ],
            spacing=0,
            tight=True,
        )
    else:
        content_body = ui.Column(
            controls=[
                ui.Text(
                    value=message,
                    size=13,
                    color=c.text,
                    font_family=FONT_MAIN,
                ),
            ],
            spacing=0,
            tight=True,
        )

    return ui.Container(
        visible=visible,
        expand=True,
        bgcolor=ui.Colors.with_opacity(0.28, ui.Colors.BLACK),
        alignment=ui.Alignment.CENTER,
        content=ui.Container(
            width=440,
            bgcolor=c.toolbar_bg,
            border_radius=Radius.XL,
            padding=Spacing.XXXL,
            shadow=card_shadow(Elevation.DIALOG, is_dark),
            content=ui.Column(
                controls=[
                    ui.Row(
                        controls=[
                            ui.Icon(icon, color=icon_color, size=24),
                            ui.Text(
                                value=title,
                                size=16,
                                weight=ui.FontWeight.W_600,
                                color=c.text,
                                font_family=FONT_MAIN,
                            ),
                        ],
                        spacing=Spacing.XL,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                    ui.Container(height=Spacing.SM),
                    content_body,
                    ui.Container(height=Spacing.XXL),
                    ui.Row(
                        controls=[
                            ui.Container(expand=True),
                            _text_btn(cancel_label, on_cancel, c.muted_strong),
                            confirm_btn,
                        ],
                        spacing=Spacing.LG,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=0,
                tight=True,
            ),
        ),
    )
