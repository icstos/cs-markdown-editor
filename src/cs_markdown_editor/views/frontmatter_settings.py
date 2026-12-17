"""设置 → 编辑 →「文档头文件」中的预置值编辑器。

用于维护 `settings.frontmatter_presets` 的三组预置选项（类型 / 标签 / 系列）：
每行可修改、删除；底部输入框可回车或点「添加」新增。改动通过
`on_change(new_values)` 上抛，由设置控制器统一写入设置并持久化。

声明式要点（遵循项目 UI 约定）：
- 全部交互状态（新增草稿 / 正在编辑的行 / 编辑文本）用组件内 `ui.use_state` 持有，
  不直接改控件属性；
- 图标按钮用固定尺寸 `Container(ink=True)`（`ft.IconButton` 固有高度 40，压缩无效）；
- 卡片、边线、圆角、间距沿用 `styles` token 与设置面板同一套视觉语言。
"""

from collections.abc import Callable

import ui

from cs_markdown_editor.styles import FONT_MAIN, FONT_MONO, Radius, Spacing, get_colors


def _icon_button(
    c,
    icon: str,
    tooltip: str,
    on_click: Callable[[], None],
    *,
    box: int = 24,
    color: str | None = None,
) -> ui.Control:
    """紧凑图标按钮（与设置面板 `_icon_button` 同一口径，固定尺寸不撑行高）。"""
    return ui.Container(
        width=box,
        height=box,
        border_radius=Radius.SM,
        alignment=ui.Alignment.CENTER,
        ink=True,
        tooltip=tooltip,
        on_click=lambda e: on_click(),
        content=ui.Icon(icon, size=14, color=color or c.muted),
    )


@ui.component
def PresetEditor(
    label: str,
    values: list[str],
    theme_mode: ui.ThemeMode,
    on_change: Callable[[list[str]], None],
    *,
    hint: str = "",
) -> ui.Control:
    """单组预置值编辑器（label 为一个头文件字段名，如「类型」）。

    values：当前选项列表；on_change(new_values)：增 / 删 / 改后回传新列表。
    hint：标题右侧的辅助说明（文案精炼，一行以内）。
    """
    c = get_colors(theme_mode)

    # 新增输入框草稿 / 正在编辑的行索引（-1 = 无）/ 编辑中的文本
    draft, set_draft = ui.use_state("")
    editing_idx, set_editing_idx = ui.use_state(-1)
    editing_text, set_editing_text = ui.use_state("")

    def _cancel_edit() -> None:
        set_editing_idx(-1)
        set_editing_text("")

    def _add() -> None:
        text = draft.strip()
        if text and text not in values:
            on_change([*values, text])
        set_draft("")

    def _start_edit(idx: int, value: str) -> None:
        set_editing_idx(idx)
        set_editing_text(value)

    def _commit_edit() -> None:
        text = editing_text.strip()
        if 0 <= editing_idx < len(values) and text:
            others = [v for i, v in enumerate(values) if i != editing_idx]
            if text not in others:
                updated = list(values)
                updated[editing_idx] = text
                on_change(updated)
        _cancel_edit()

    def _delete(idx: int) -> None:
        if not (0 <= idx < len(values)):
            return
        on_change([v for i, v in enumerate(values) if i != idx])
        if editing_idx == idx:
            _cancel_edit()
        elif editing_idx > idx:
            set_editing_idx(editing_idx - 1)

    field_style = ui.TextStyle(size=12, color=c.text, font_family=FONT_MAIN)

    # ---- 标题行 ----
    header = ui.Row(
        spacing=Spacing.MD,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
        controls=[
            ui.Text(label, size=12, weight=ui.FontWeight.W_600, color=c.text),
            ui.Container(
                padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=1),
                border_radius=Radius.SM,
                bgcolor=ui.Colors.with_opacity(0.08, c.text),
                content=ui.Text(
                    f"{len(values)} 项",
                    size=10,
                    color=c.muted,
                    font_family=FONT_MONO,
                ),
            ),
            ui.Container(expand=True),
            ui.Text(hint, size=11, color=c.muted) if hint else ui.Container(),
        ],
    )

    # ---- 选项行（编辑态：输入框 + 确认 / 取消；展示态：文本 + 修改 / 删除）----
    zebra = ui.Colors.with_opacity(0.035, c.text)
    rows: list[ui.Control] = []
    if not values:
        rows.append(
            ui.Container(
                padding=ui.Padding.symmetric(horizontal=Spacing.MD, vertical=Spacing.SM),
                content=ui.Text(f"暂无{label}预设，在下方输入添加。", size=11, color=c.muted),
            )
        )
    for idx, value in enumerate(values):
        if editing_idx == idx:
            edit_row: ui.Control = ui.Row(
                spacing=Spacing.XS,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
                controls=[
                    ui.Container(
                        expand=True,
                        content=ui.TextField(
                            value=editing_text,
                            text_style=field_style,
                            text_size=12,
                            dense=True,
                            autofocus=True,
                            border=ui.InputBorder.OUTLINE,
                            border_radius=Radius.MD,
                            content_padding=ui.Padding.symmetric(
                                horizontal=Spacing.MD, vertical=Spacing.SM,
                            ),
                            on_change=lambda e: set_editing_text(e.control.value or ""),
                            on_submit=lambda e: _commit_edit(),
                        ),
                    ),
                    _icon_button(c, ui.Icons.CHECK, "确认", _commit_edit, color=c.link),
                    _icon_button(c, ui.Icons.CLOSE, "取消", _cancel_edit),
                ],
            )
        else:
            edit_row = ui.Row(
                spacing=Spacing.XS,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
                controls=[
                    ui.Text(
                        value,
                        size=12,
                        color=c.text,
                        font_family=FONT_MAIN,
                        expand=True,
                        max_lines=1,
                        overflow=ui.TextOverflow.ELLIPSIS,
                    ),
                    _icon_button(
                        c,
                        ui.Icons.EDIT_OUTLINED,
                        "修改",
                        lambda i=idx, v=value: _start_edit(i, v),
                    ),
                    _icon_button(
                        c,
                        ui.Icons.DELETE_OUTLINE,
                        "删除",
                        lambda i=idx: _delete(i),
                    ),
                ],
            )
        rows.append(
            ui.Container(
                content=edit_row,
                padding=ui.Padding.only(
                    left=Spacing.MD, right=Spacing.XS, top=3, bottom=3,
                ),
                bgcolor=zebra if idx % 2 == 1 else None,
            )
        )

    list_box = ui.Container(
        content=ui.Column(controls=rows, spacing=0),
        border_radius=Radius.LG,
        border=ui.Border.all(1, c.border),
        clip_behavior=ui.ClipBehavior.HARD_EDGE,
    )

    # ---- 新增行 ----
    add_row = ui.Row(
        spacing=Spacing.SM,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
        controls=[
            ui.Container(
                expand=True,
                content=ui.TextField(
                    value=draft,
                    hint_text=f"输入新的{label}…",
                    text_style=field_style,
                    text_size=12,
                    dense=True,
                    border=ui.InputBorder.OUTLINE,
                    border_radius=Radius.MD,
                    content_padding=ui.Padding.symmetric(
                        horizontal=Spacing.MD, vertical=Spacing.SM,
                    ),
                    on_change=lambda e: set_draft(e.control.value or ""),
                    on_submit=lambda e: _add(),
                ),
            ),
            ui.TextButton(
                "添加",
                on_click=lambda e: _add(),
                disabled=not draft.strip(),
            ),
        ],
    )

    return ui.Column(
        spacing=Spacing.SM,
        controls=[header, ui.Container(content=list_box), ui.Container(content=add_row)],
    )
