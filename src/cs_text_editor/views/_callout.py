"""提示卡（GitHub callout）的渲染层：卡片容器、标题行与图标。

分工：
- ``callout.py``：纯语法与折叠状态换算（无 UI 依赖，唯一真相）；
- 本模块：只读样式 token → 声明式组件（卡片底色 / 左侧强调条 / 圆角 /
  内边距 / 图标 / 标题行）。

卡片视觉（参考 GitHub Alert 与提示卡画廊）：
- 浅色主题柔和底色 + 左侧 4px 类型强调条 + 6px 圆角；
- 标题行：类型图标 + 标题文字（类型色、半粗）+ 可折叠类型的展开/收起箭头；
- 正文行：正常正文排版，逐行共享同一张卡片底色（行间无透明缝隙）。

几何口径：``callout.callout_total_padding`` = 外侧透明间距 + 本模块内边距，
渲染（``wrap_block`` 外侧 + 本模块内侧）与测量（``pixel_layout._block_padding``）
两边逐项相等，换行宽度 / 命中 / 光标像素不漂移。
"""

from __future__ import annotations

from collections.abc import Callable

import ui

from cs_text_editor.callout import (
    CALLOUT_BAR_WIDTH,
    CALLOUT_BODY_PAD_V,
    CALLOUT_CARD_PAD_BOTTOM,
    CALLOUT_HEADER_PAD_BOTTOM,
    CALLOUT_HEADER_PAD_TOP,
    CALLOUT_PAD_LEFT,
    CALLOUT_PAD_RIGHT,
    callout_label,
)
from cs_text_editor.models.document import Line
from cs_text_editor.styles import (
    FONT_MAIN,
    Radius,
    Spacing,
    _current_colors,
    callout_accent_color,
    callout_bg_color,
    only_border,
)
from cs_text_editor.utils.segment_helpers import list_indent_px

#: 类型 → 图标（Material Icons；颜色统一走类型强调色）。
CALLOUT_ICONS: dict[str, str] = {
    "note": ui.Icons.INFO_OUTLINED,
    "tip": ui.Icons.LIGHTBULB_OUTLINED,
    "important": ui.Icons.FEEDBACK_OUTLINED,
    "warning": ui.Icons.WARNING_OUTLINED,
    "caution": ui.Icons.REPORT_PROBLEM_OUTLINED,
}

#: 类型 → 用途说明（tooltip / 无障碍文案，唯一真源）。
CALLOUT_USAGE: dict[str, str] = {
    "note": "提示读者需要关注的信息",
    "tip": "给出有帮助的建议",
    "important": "标注关键必读内容",
    "warning": "警告需要注意的风险",
    "caution": "提示可能产生的负面后果",
}


def callout_icon(kind: str) -> str:
    """提示卡类型 → 图标名（未知类型回退信息图标）。"""
    return CALLOUT_ICONS.get(kind, ui.Icons.INFO_OUTLINED)


def callout_title_text(line: Line) -> str:
    """提示卡标题：自定义标题优先，否则用类型默认标题（Note / Tip / …）。"""
    title = (getattr(line, "callout_title", "") or "").strip()
    return title or callout_label(getattr(line, "callout_kind", ""))


def _card_radius(*, top: bool, bottom: bool) -> ui.BorderRadius:
    """卡片圆角：首行圆上两角、末行圆下两角（相邻行为方角以保持底色连续）。"""
    r = Radius.MD
    return ui.BorderRadius.only(
        top_left=r if top else 0,
        top_right=r if top else 0,
        bottom_left=r if bottom else 0,
        bottom_right=r if bottom else 0,
    )


def wrap_callout_content(
    content: ui.Control, line: Line, *, collapsed: bool = False
) -> ui.Control:
    """把一行内容包进提示卡卡片层（底色 + 左强调条 + 圆角 + 内边距）。

    ``collapsed=True``（仅标题行）：正文被隐藏，标题行即卡片末行 → 圆下两角、
    底部用卡片底部内边距，视觉上仍是一张完整收起的卡片。
    """
    c = _current_colors()
    kind = getattr(line, "callout_kind", "")
    accent = callout_accent_color(kind, c)
    bg = callout_bg_color(kind, c)
    role = getattr(line, "callout_role", "")
    is_header = role == "header"
    is_last = bool(getattr(line, "callout_last", False)) or (
        is_header and collapsed
    )
    if is_header:
        pad_top = CALLOUT_HEADER_PAD_TOP
        pad_bottom = (
            CALLOUT_CARD_PAD_BOTTOM if is_last else CALLOUT_HEADER_PAD_BOTTOM
        )
    else:
        pad_top = CALLOUT_BODY_PAD_V
        pad_bottom = (
            CALLOUT_CARD_PAD_BOTTOM if is_last else CALLOUT_BODY_PAD_V
        )
    # 嵌套列表 / 任务的缩进放在卡片内边距里（与 pixel_layout._block_padding 同源），
    # 卡片底色与左侧强调条仍贴满整行，视觉上「列表在卡片里」。
    inner_left = int(list_indent_px(line))
    return ui.Container(
        content=content,
        bgcolor=bg,
        border=only_border(left=ui.BorderSide(CALLOUT_BAR_WIDTH, accent)),
        border_radius=_card_radius(top=is_header, bottom=is_last),
        padding=ui.Padding.only(
            left=CALLOUT_PAD_LEFT + inner_left,
            right=CALLOUT_PAD_RIGHT,
            top=pad_top,
            bottom=pad_bottom,
        ),
    )


def render_callout_header(
    line: Line,
    base_size: int = 16,
    line_height: float = 1.6,
    *,
    collapsed: bool = False,
    on_toggle: Callable[[], None] | None = None,
    on_edit: Callable[[], None] | None = None,
) -> ui.Control:
    """提示卡标题行（非激活态）：图标 + 标题 + 折叠箭头。

    - 可折叠卡片（类型后带 `-`）：整行点击切换展开 / 收起，鼠标为手型；
    - 不可折叠卡片：点击进入该行源码编辑（Typora 式：点击标题编辑源码），
      鼠标为文本选择光标；
    - 行高固定为 ``base_size * line_height``：与源码态的普通文本行等高，
      进出编辑态不跳动，行高估算与实际一致。
    """
    c = _current_colors()
    kind = getattr(line, "callout_kind", "")
    accent = callout_accent_color(kind, c)
    title = callout_title_text(line)
    text_h = base_size * line_height
    icon_size = max(14, min(18, base_size))
    row_controls: list[ui.Control] = [
        ui.Icon(callout_icon(kind), size=icon_size, color=accent),
        ui.Text(
            title,
            size=base_size,
            weight=ui.FontWeight.W_600,
            color=accent,
            font_family=FONT_MAIN,
            max_lines=1,
            overflow=ui.TextOverflow.ELLIPSIS,
            expand=True,
        ),
    ]
    foldable = bool(getattr(line, "callout_fold", False))
    if foldable:
        row_controls.append(
            ui.Icon(
                ui.Icons.CHEVRON_RIGHT if collapsed else ui.Icons.EXPAND_MORE,
                size=icon_size,
                color=accent,
            )
        )
    row = ui.Row(
        controls=row_controls,
        spacing=Spacing.LG,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
        width=float("inf"),
    )
    box = ui.Container(
        content=row,
        height=text_h,
        alignment=ui.Alignment.CENTER_LEFT,
    )
    if foldable:
        tip = "点击展开（仅阅读状态，不改文件）" if collapsed else "点击收起（仅阅读状态，不改文件）"
        body: ui.Control = ui.GestureDetector(
            content=box,
            on_tap=(lambda _e: on_toggle()) if on_toggle is not None else None,
            mouse_cursor=ui.MouseCursor.CLICK,
        )
    else:
        tip = f"{callout_label(kind)} · {CALLOUT_USAGE.get(kind, '提示卡')}"
        body = ui.GestureDetector(
            content=box,
            on_tap=(lambda _e: on_edit()) if on_edit is not None else None,
            mouse_cursor=ui.MouseCursor.TEXT,
        )
    return ui.Container(content=body, tooltip=tip, width=float("inf"))
