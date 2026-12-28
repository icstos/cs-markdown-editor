"""右侧大纲列的「反向链接 / 出链」面板渲染（纯展示，数据由 OutlinePanel 异步加载）。

视觉语言与文件树 / 大纲一致：
- 列表项为可点击行（hover ink + 8px 圆角），左侧类型图标，主标题 + 次行上下文摘要，右侧行号；
- 反向链接：来源笔记名 + 引用所在行原文摘录；嵌入项带「嵌入」小胶囊；
- 出链：目标名（有别名显示别名）+ 目标路径/标题信息；未解析目标用「待建」警示色；
- 空状态给出可执行的下一步提示文案（如何产生链接 / 链接如何运作）。
"""

from __future__ import annotations

from collections.abc import Callable

import ui

from cs_text_editor.services.knowledge_service import LinkItem
from cs_text_editor.styles import FONT_MAIN, FONT_MONO, Radius, Spacing, get_colors

__all__ = ["render_link_panel"]

#: 行高估算 / 摘要文案截断
_META_SIZE = 10
_TITLE_SIZE = 12
_DETAIL_SIZE = 11
_DETAIL_MAX_LINES = 2


def _display_note_name(name: str) -> str:
    """展示用笔记名：去掉 Markdown 扩展名，保持 .lnk / 文件夹名原样可辨。"""
    lower = name.lower()
    if lower.endswith(".markdown"):
        return name[: -len(".markdown")]
    if lower.endswith(".md"):
        return name[: -len(".md")]
    return name


def _embed_chip(c: object) -> ui.Control:
    """「嵌入」小胶囊（![[...]] 条目）。"""
    link = c.link  # type: ignore[attr-defined]
    return ui.Container(
        content=ui.Text(
            "嵌入",
            size=9,
            color=link,
            font_family=FONT_MAIN,
            weight=ui.FontWeight.W_600,
        ),
        bgcolor=ui.Colors.with_opacity(0.10, link),
        border_radius=Radius.SM,
        padding=ui.Padding.symmetric(horizontal=4, vertical=1),
    )


def _unresolved_chip(c: object) -> ui.Control:
    """「待建」小胶囊（目标笔记不存在）。"""
    caution = c.callout_accent.get("caution", c.muted)  # type: ignore[attr-defined]
    return ui.Container(
        content=ui.Text(
            "待建",
            size=9,
            color=caution,
            font_family=FONT_MAIN,
            weight=ui.FontWeight.W_600,
        ),
        bgcolor=ui.Colors.with_opacity(0.10, caution),
        border_radius=Radius.SM,
        padding=ui.Padding.symmetric(horizontal=4, vertical=1),
    )


def _detail_text(item: LinkItem) -> str:
    """出链条目的次级说明：目标路径 + 标题/区块锚点；未解析给出明确提示。"""
    if item.kind == "backlink":
        return item.detail
    if item.open_path is None:
        return "目标笔记尚未创建"
    parts: list[str] = []
    if item.detail:
        parts.append(item.detail)
    if item.heading:
        parts.append(f"#{item.heading}")
    if item.block:
        parts.append(f"^{item.block}")
    return " · ".join(parts)


def _render_link_row(
    item: LinkItem,
    key: str,
    on_open: Callable[[LinkItem], None],
    c: object,
) -> ui.Control:
    """单条链接行：图标 + 标题/徽标 + 行号 + 摘要，整行可点击跳转。"""
    caution = c.callout_accent.get("caution", c.muted)
    is_backlink = item.kind == "backlink"
    unresolved = (not is_backlink) and item.open_path is None

    if is_backlink:
        icon = ui.Icons.DESCRIPTION_OUTLINED
        icon_color = c.muted
        title = _display_note_name(item.title)
        title_color = c.text
    else:
        icon = ui.Icons.LINK
        icon_color = caution if unresolved else c.link
        title = item.title or item.target_name
        title_color = caution if unresolved else c.link

    badges: list[ui.Control] = []
    if item.is_embed:
        badges.append(_embed_chip(c))
    if unresolved:
        badges.append(_unresolved_chip(c))

    meta_text = f"行 {item.line}" if item.line > 0 else ""
    detail = _detail_text(item)
    clickable = item.open_path is not None
    on_click = (lambda e, it=item: on_open(it)) if clickable else None
    return ui.Container(
        key=key,
        on_click=on_click,
        ink=clickable,
        bgcolor=None,
        border_radius=Radius.LG,
        padding=ui.Padding.only(
            left=Spacing.LG, right=Spacing.MD, top=Spacing.MD, bottom=Spacing.MD
        ),
        content=ui.Column(
            controls=[
                ui.Row(
                    controls=[
                        ui.Icon(icon, size=13, color=icon_color),
                        ui.Text(
                            title,
                            size=_TITLE_SIZE,
                            color=title_color,
                            weight=ui.FontWeight.W_500,
                            font_family=FONT_MAIN,
                            max_lines=1,
                            overflow=ui.TextOverflow.ELLIPSIS,
                            expand=True,
                        ),
                        *badges,
                        ui.Text(
                            meta_text,
                            size=_META_SIZE,
                            color=c.muted,
                            font_family=FONT_MONO,
                        )
                        if meta_text
                        else ui.Container(),
                    ],
                    spacing=Spacing.SM,
                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                ),
                ui.Container(
                    padding=ui.Padding.only(left=13 + Spacing.SM),
                    content=ui.Text(
                        detail,
                        size=_DETAIL_SIZE,
                        color=c.muted,
                        font_family=FONT_MAIN,
                        max_lines=_DETAIL_MAX_LINES,
                        overflow=ui.TextOverflow.ELLIPSIS,
                    ),
                )
                if detail
                else ui.Container(height=0),
            ],
            spacing=Spacing.XS,
        ),
    )


def _empty_panel(view: str, hint: str | None, c: object) -> ui.Control:
    """空状态：图标 + 主文案 + 下一步提示（让用户知道怎样才会出现内容）。"""
    if hint:
        title_line, sub_line = hint, ""
    elif view == "backlinks":
        title_line = "暂无反向链接"
        sub_line = "其他笔记用 [[本文标题]] 引用后会显示在这里"
    else:
        title_line = "暂无出链"
        sub_line = "在正文里输入 [[ 即可链接到其他笔记"
    return ui.Container(
        expand=True,
        alignment=ui.Alignment.CENTER,
        padding=ui.Padding.symmetric(horizontal=Spacing.XL, vertical=Spacing.XXL),
        content=ui.Column(
            controls=[
                ui.Icon(
                    ui.Icons.LINK if view == "backlinks" else ui.Icons.ARROW_FORWARD,
                    size=22,
                    color=c.border,
                ),
                ui.Text(
                    title_line,
                    size=12,
                    color=c.muted_strong,
                    font_family=FONT_MAIN,
                    weight=ui.FontWeight.W_500,
                    text_align=ui.TextAlign.CENTER,
                ),
                ui.Text(
                    sub_line,
                    size=11,
                    color=c.muted,
                    font_family=FONT_MAIN,
                    text_align=ui.TextAlign.CENTER,
                )
                if sub_line
                else ui.Container(height=0),
            ],
            spacing=Spacing.SM,
            horizontal_alignment=ui.CrossAxisAlignment.CENTER,
            tight=True,
        ),
    )


def render_link_panel(
    items: tuple[LinkItem, ...],
    view: str,
    loading: bool,
    on_open: Callable[[LinkItem], None],
    theme_mode: ui.ThemeMode | None = None,
    *,
    hint: str | None = None,
) -> ui.Control:
    """渲染反向链接 / 出链面板：概览行 + 虚拟化列表（空态 / 加载态有独立文案）。"""
    c = get_colors(theme_mode)
    if hint:
        return _empty_panel(view, hint, c)
    if loading and not items:
        return _empty_panel(view, "正在读取链接…", c)
    if not items:
        return _empty_panel(view, None, c)

    title = "反向链接" if view == "backlinks" else "出链"
    clickable_count = sum(1 for item in items if item.open_path is not None)
    summary = f"{len(items)} 条{title}"
    if clickable_count:
        summary += " · 点击跳转"
    header = ui.Container(
        padding=ui.Padding.only(
            left=Spacing.LG, right=Spacing.LG, top=Spacing.SM, bottom=Spacing.XS
        ),
        content=ui.Row(
            controls=[
                ui.Text(
                    summary,
                    size=10,
                    color=c.muted,
                    font_family=FONT_MAIN,
                    expand=True,
                ),
                ui.Text(
                    (view == "backlinks" and "谁引用了我") or "我引用了谁",
                    size=10,
                    color=c.muted,
                    font_family=FONT_MAIN,
                ),
            ],
            spacing=Spacing.SM,
        ),
    )
    rows = [
        _render_link_row(item, f"link-{view}-{index}-{item.line}", on_open, c)
        for index, item in enumerate(items)
    ]
    return ui.Column(
        controls=[
            header,
            ui.ListView(
                controls=rows,
                spacing=0,
                expand=True,
                padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=Spacing.XS),
                clip_behavior=ui.ClipBehavior.HARD_EDGE,
            ),
        ],
        spacing=0,
        expand=True,
    )
