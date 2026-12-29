"""恢复面板：列出可恢复草稿并提供恢复 / 删除交互。

启动时若存在可恢复草稿（services.recovery.find_recoverable_on_startup），
App 设置 recovery_open=True 弹出本面板。用户可：
- 打开：在新标签页载入备份内容（不强制保存，由用户决定）
- 删除：删除备份文件
- 跳过：关闭面板（不删除备份，下次手动入口仍可访问）

视觉风格与 views/file_dialogs.py / settings_dialog.py 一致：
半透明遮罩 + 卡片弹层 + 圆角阴影。

依赖项：
- os / flet
- services.backup.BackupInfo（备份元信息 dataclass）
- styles（FONT_MAIN / Elevation / Radius / Spacing / card_shadow / get_colors）
"""

import os
from collections.abc import Callable

import ui

from cs_text_editor.services.backup import BackupInfo
from cs_text_editor.styles import (
    FONT_MAIN,
    Elevation,
    Radius,
    Spacing,
    card_shadow,
    get_colors,
)

# 恢复面板默认尺寸（逻辑像素）与靠窗最小留白：窗口小于默认尺寸（半屏等窄窗口）
# 时盒子收窄到窗口内，避免 720 宽的固定盒被窗口裁掉两侧。
_DIALOG_W = 720
_DIALOG_H = 560
_DIALOG_MARGIN = 16
_DIALOG_MIN_W = 320
_DIALOG_MIN_H = 240


def _dialog_box_size(size) -> tuple[int, int]:
    """恢复面板盒子尺寸：常规 720×560；窗口装不下时收缩到窗口内并留边距。

    窗口尺寸未知（0 / None：首帧前、无头渲染）时返回默认尺寸。
    """
    try:
        win_w = float(getattr(size, "width", 0) or 0)
        win_h = float(getattr(size, "height", 0) or 0)
    except (TypeError, ValueError):
        win_w = win_h = 0.0
    box_w = (
        _DIALOG_W
        if win_w <= 0
        else int(min(_DIALOG_W, max(_DIALOG_MIN_W, win_w - 2 * _DIALOG_MARGIN)))
    )
    box_h = (
        _DIALOG_H
        if win_h <= 0
        else int(min(_DIALOG_H, max(_DIALOG_MIN_H, win_h - 2 * _DIALOG_MARGIN)))
    )
    return box_w, box_h


def _format_backup_time(t) -> str:
    """格式化备份时间：YYYY-MM-DD HH:MM:SS。"""
    try:
        return t.strftime("%Y-%m-%d %H:%M:%S")
    except (AttributeError, ValueError):
        return "未知时间"


def _format_size(size: int) -> str:
    """格式化文件大小：B / KB / MB。"""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


def _backup_kind_label(info: BackupInfo) -> str:
    """备份类型标签：未命名草稿 / 已命名文档。"""
    return "未命名草稿" if info.is_untitled else "已命名文档"


@ui.component
def RecoveryDialog(
    open_state: bool,
    backups: list[BackupInfo],
    theme_mode: ui.ThemeMode,
    on_open: Callable[[str], None],
    on_delete: Callable[[str], None],
    on_close: Callable[[], None],
    title: str = "恢复未保存的草稿",
    empty_hint: str = "没有可恢复的草稿",
):
    """恢复面板弹层。

    open_state: 是否显示；backups: BackupInfo 列表（按时间降序）。
    on_open(path): 用户点击「打开」时调用，path 为备份文件路径。
    on_delete(path): 用户点击「删除」时调用。
    on_close(): 用户点击「跳过」/「关闭」时调用。
    title: 面板标题（启动时为「恢复未保存的草稿」，手动入口为「历史备份」）。
    empty_hint: 无可恢复草稿时的提示文案。
    """
    c = get_colors(theme_mode)
    is_dark = theme_mode == ui.ThemeMode.DARK
    # 窄窗口自适应盒子尺寸（hook 必须在组件体顶部无条件调用）
    box_w, box_h = ui.use_page_size(_dialog_box_size)

    def _text_btn(label: str, on_click: Callable, color: str) -> ui.Control:
        return ui.TextButton(
            label,
            on_click=lambda e: on_click(),
            style=ui.ButtonStyle(color=color),
        )

    # 备份条目卡片
    items: list[ui.Control] = []
    if not backups:
        items.append(
            ui.Container(
                padding=Spacing.XXXL,
                alignment=ui.Alignment.CENTER,
                content=ui.Text(
                    empty_hint,
                    size=13,
                    color=c.muted,
                    font_family=FONT_MAIN,
                    text_align=ui.TextAlign.CENTER,
                ),
            )
        )
    else:
        for info in backups:
            items.append(_backup_card(info, c, on_open, on_delete))

    return ui.Container(
        visible=open_state,
        expand=True,
        bgcolor=ui.Colors.with_opacity(0.28, ui.Colors.BLACK),
        alignment=ui.Alignment.CENTER,
        content=ui.Container(
            width=box_w,
            height=box_h,
            bgcolor=c.toolbar_bg,
            border_radius=Radius.XXXL,
            shadow=card_shadow(Elevation.DIALOG, is_dark),
            clip_behavior=ui.ClipBehavior.ANTI_ALIAS,
            padding=Spacing.XXXL,
            content=ui.Column(
                controls=[
                    # 顶部标题 + 关闭按钮
                    ui.Row(
                        controls=[
                            ui.Icon(
                                ui.Icons.RESTORE_PAGE,
                                color=c.link,
                                size=24,
                            ),
                            ui.Text(
                                value=title,
                                size=18,
                                weight=ui.FontWeight.W_600,
                                color=c.text,
                                font_family=FONT_MAIN,
                            ),
                            ui.Container(expand=True),
                            ui.IconButton(
                                icon=ui.Icons.CLOSE,
                                on_click=lambda e: on_close(),
                                icon_size=18,
                            ),
                        ],
                        spacing=Spacing.XL,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                    ui.Container(height=Spacing.SM),
                    ui.Text(
                        value="下列草稿来自上次会话或历史备份，可选择打开或删除。",
                        size=12,
                        color=c.muted,
                        font_family=FONT_MAIN,
                    ),
                    ui.Container(height=Spacing.LG),
                    # 备份列表（可滚动）
                    ui.Container(
                        expand=True,
                        border_radius=Radius.XL,
                        bgcolor=ui.Colors.with_opacity(0.04, c.text),
                        padding=ui.Padding.all(Spacing.LG),
                        content=ui.Column(
                            controls=items,
                            spacing=Spacing.MD,
                            scroll=ui.ScrollMode.AUTO,
                        ),
                    ),
                    ui.Container(height=Spacing.LG),
                    # 底部按钮
                    ui.Row(
                        controls=[
                            ui.Container(expand=True),
                            _text_btn("跳过", on_close, c.muted_strong),
                        ],
                        spacing=Spacing.LG,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=0,
            ),
        ),
    )


def _backup_card(
    info: BackupInfo,
    c,
    on_open: Callable[[str], None],
    on_delete: Callable[[str], None],
) -> ui.Control:
    """单条备份卡片：预览 + 元信息 + 打开 / 删除按钮。"""
    kind_label = _backup_kind_label(info)
    kind_color = c.link if info.is_untitled else c.muted
    time_str = _format_backup_time(info.backup_time)
    size_str = _format_size(info.size_bytes)

    # 原文件路径显示（已命名文档）
    if info.original_path:
        path_text = os.path.basename(info.original_path)
        path_hint = f"原文件：{info.original_path}"
    else:
        path_text = ""
        path_hint = ""

    # 预览文本
    preview_text = info.preview or "(空文档)"

    return ui.Container(
        padding=ui.Padding.symmetric(horizontal=Spacing.XL, vertical=Spacing.LG),
        border_radius=Radius.LG,
        bgcolor=ui.Colors.with_opacity(0.06, c.border),
        content=ui.Row(
            controls=[
                # 左侧：预览 + 元信息
                ui.Column(
                    controls=[
                        ui.Row(
                            controls=[
                                ui.Container(
                                    padding=ui.Padding.symmetric(
                                        horizontal=Spacing.SM, vertical=Spacing.XS
                                    ),
                                    border_radius=Radius.SM,
                                    bgcolor=ui.Colors.with_opacity(0.10, kind_color),
                                    content=ui.Text(
                                        kind_label,
                                        size=10,
                                        color=kind_color,
                                        weight=ui.FontWeight.W_600,
                                    ),
                                ),
                                ui.Text(
                                    value=preview_text,
                                    size=13,
                                    color=c.text,
                                    font_family=FONT_MAIN,
                                    max_lines=1,
                                    overflow=ui.TextOverflow.ELLIPSIS,
                                    expand=True,
                                ),
                            ],
                            spacing=Spacing.MD,
                            vertical_alignment=ui.CrossAxisAlignment.CENTER,
                        ),
                        ui.Row(
                            controls=[
                                ui.Text(
                                    value=time_str,
                                    size=11,
                                    color=c.muted,
                                    font_family=FONT_MAIN,
                                ),
                                ui.Container(width=Spacing.LG),
                                ui.Text(
                                    value=size_str,
                                    size=11,
                                    color=c.muted,
                                    font_family=FONT_MAIN,
                                ),
                                *(
                                    [
                                        ui.Container(width=Spacing.LG),
                                        ui.Text(
                                            value=path_text,
                                            size=11,
                                            color=c.muted,
                                            font_family=FONT_MAIN,
                                            max_lines=1,
                                            overflow=ui.TextOverflow.ELLIPSIS,
                                            tooltip=path_hint,
                                        ),
                                    ]
                                    if path_text
                                    else []
                                ),
                            ],
                            spacing=0,
                            vertical_alignment=ui.CrossAxisAlignment.CENTER,
                        ),
                    ],
                    spacing=Spacing.XS,
                    expand=True,
                ),
                # 右侧：操作按钮
                ui.Row(
                    controls=[
                        ui.TextButton(
                            "打开",
                            on_click=lambda e, p=info.backup_path: on_open(p),
                            style=ui.ButtonStyle(color=c.link),
                        ),
                        ui.TextButton(
                            "删除",
                            on_click=lambda e, p=info.backup_path: on_delete(p),
                            style=ui.ButtonStyle(color=c.muted_strong),
                        ),
                    ],
                    spacing=Spacing.SM,
                ),
            ],
            alignment=ui.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ui.CrossAxisAlignment.CENTER, spacing=10,
        ),
    )
