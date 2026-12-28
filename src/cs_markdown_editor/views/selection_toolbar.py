"""选区悬浮工具条：选中文本时浮在选区上方的一排快捷操作。

交互口径（Typora / Notion / 飞书一脉的划词工具条）：
- 出现时机：存在**向外选区**（鼠标拖选、双击选词、Shift+方向键 / Shift+点击、
  Ctrl+A）且不是零长度选区时；选区消失即自动隐藏。围栏岛屿（代码块 / 表格 /
  公式）的编辑选区由原生控件自己的交互承担，不走本工具条。
- 位置：贴在选区首行上方（水平以选中区间中心对齐，并钳在视口内）；上方放不下
  时改放选区首行下方。位置只由纯函数 `place_selection_toolbar` 决定，可单测复算。
- 按钮：剪贴板三件套（剪切 / 复制 / 粘贴）+ 常用行内语法（加粗 / 斜体 / 删除线 /
  高亮 / 行内代码 / 行内公式 / 链接 / 左对齐 / 右对齐 / 两端对齐 / 居中对齐）。
  每一项是一条纯数据 `SelectionToolItem`
  （`SELECTION_TOOLBAR_ITEMS` 是唯一真源：UI 构造、总宽计算、测试共用）。
  - 行内语法按钮带**激活态**：选区已带该格式时点亮（再点一次即取消，toggle）；
    跨行选区同样可用，对选区内每行逐行包裹 / 取消（详见 _inline_format）。
  - tooltip = 动作名 + 当前键位（`views.toolbar.shortcut_tip` 统一口径，随改键同步）。
- 视觉：与文档内搜索浮层同一套浮层语言 —— 主题 surface 底 + 1px 描边 +
  `Radius.XL` 圆角 + `Elevation.OVERLAY` 阴影；图标按钮复用 `_compact_btn`
  （固定尺寸，不用会撑高行高的 `ft.IconButton`）。

分工：本模块只负责「长什么样 + 摆在哪儿」（纯展示，props 驱动、`@ui.memo` 记忆化）；
动作怎么办（剪贴板读写 / 包裹格式 / 刷新状态）在 `views.editor._selection_toolbar`。
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import ui

from cs_markdown_editor.services.shortcuts import ShortcutManager
from cs_markdown_editor.styles import (
    Elevation,
    Radius,
    card_shadow,
    get_colors,
)
from cs_markdown_editor.views._widgets import _compact_btn
from cs_markdown_editor.views.toolbar import shortcut_tip

# ---- 几何常量（px）：宽度口径与 SelectionToolbar 实际构造顺序同源 ----

TOOLBAR_H: int = 36        # 浮条高度（按钮 28 + 上下各 4）
TOOLBAR_BTN: int = 28      # 方形图标按钮边长
TOOLBAR_PAD_X: int = 4     # 浮条左右内边距
TOOLBAR_GAP: int = 2       # 相邻控件间距（按钮↔按钮、按钮↔分隔线）
TOOLBAR_DIVIDER_W: int = 1  # 组间分隔线宽
TOOLBAR_DIVIDER_H: int = 16  # 组间分隔线高
EDGE_GAP: int = 8          # 浮条与选区 / 视口边缘的最小呼吸距离

# 工具条项的类别：剪贴板动作（走异步剪贴板流程）与行内格式（同步 toggle）
ItemKind = Literal["clipboard", "format"]


@dataclass(frozen=True, slots=True)
class SelectionToolItem:
    """悬浮工具条的一项（纯数据：按钮外观 + 对应动作）。

    key：动作键（点击时回调 `on_action(key)`）
    icon / label：图标与中文名（label 同时用作 tooltip 主体）
    action_id：快捷键表里的动作 id（tooltip 动态读取当前键位）
    kind："clipboard"（剪切/复制/粘贴）| "format"（行内语法 toggle）
    divider_before：本项前是否画一条组间分隔线
    """

    key: str
    icon: str
    label: str
    action_id: str
    kind: ItemKind
    divider_before: bool = False


# 工具条内容（唯一真源）：剪贴板三件套 ‖ 常用行内语法（顺序与顶部工具栏行内组一致）
SELECTION_TOOLBAR_ITEMS: tuple[SelectionToolItem, ...] = (
    SelectionToolItem("cut", ui.Icons.CONTENT_CUT, "剪切", "cut", "clipboard"),
    SelectionToolItem("copy", ui.Icons.CONTENT_COPY, "复制", "copy", "clipboard"),
    SelectionToolItem("paste", ui.Icons.CONTENT_PASTE, "粘贴", "paste", "clipboard"),
    SelectionToolItem(
        "bold", ui.Icons.FORMAT_BOLD, "加粗", "format_bold", "format", divider_before=True
    ),
    SelectionToolItem("italic", ui.Icons.FORMAT_ITALIC, "斜体", "format_italic", "format"),
    SelectionToolItem(
        "strike", ui.Icons.FORMAT_STRIKETHROUGH, "删除线", "format_strike", "format"
    ),
    SelectionToolItem("highlight", ui.Icons.HIGHLIGHT, "高亮", "format_highlight", "format"),
    SelectionToolItem("code", ui.Icons.CODE, "行内代码", "format_code", "format"),
    SelectionToolItem("inline_math", ui.Icons.FUNCTIONS, "行内公式", "format_inline_math", "format"),
    SelectionToolItem("link", ui.Icons.LINK, "链接", "format_link", "format"),
    # 块级文本对齐容器（HTML <div align="…">）：左 / 右 / 两端 / 居中
    SelectionToolItem(
        "align_left", ui.Icons.FORMAT_ALIGN_LEFT, "左对齐", "format_align_left", "format"
    ),
    SelectionToolItem(
        "align_right", ui.Icons.FORMAT_ALIGN_RIGHT, "右对齐", "format_align_right", "format"
    ),
    SelectionToolItem(
        "align_justify",
        ui.Icons.FORMAT_ALIGN_JUSTIFY,
        "两端对齐",
        "format_align_justify",
        "format",
    ),
    SelectionToolItem(
        "align_center",
        ui.Icons.FORMAT_ALIGN_CENTER,
        "居中对齐",
        "format_align_center",
        "format",
    ),
)

# 行内语法键（fmt 名，与 apply_inline_format 入参一致）：激活态计算只认这些
FORMAT_KEYS: tuple[str, ...] = tuple(
    item.key for item in SELECTION_TOOLBAR_ITEMS if item.kind == "format"
)


def toolbox_controls(items: tuple[SelectionToolItem, ...]) -> list[int]:
    """把项序列展开为「控件宽度序列」（分隔线也占一格，与 Row 构造顺序一一对应）。"""
    widths: list[int] = []
    for item in items:
        if item.divider_before:
            widths.append(TOOLBAR_DIVIDER_W)
        widths.append(TOOLBAR_BTN)
    return widths


def toolbar_width(items: tuple[SelectionToolItem, ...] = SELECTION_TOOLBAR_ITEMS) -> int:
    """浮条总宽（px）：左右内边距 + 控件宽度之和 + 相邻控件间距。

    `SelectionToolbar` 用同一个 `items` 序列按同样顺序构造 Row，并把本函数的结果
    写成常驻宽度 —— 宽度与内容不会再各算各的。
    """
    widths = toolbox_controls(items)
    return 2 * TOOLBAR_PAD_X + sum(widths) + TOOLBAR_GAP * max(0, len(widths) - 1)


def place_selection_toolbar(
    *,
    anchor_x: float,
    anchor_x_end: float,
    anchor_top: float,
    anchor_bottom: float,
    viewport_w: float,
    viewport_h: float,
    toolbar_w: float,
    toolbar_h: float = TOOLBAR_H,
    edge: int = EDGE_GAP,
) -> tuple[float, float]:
    """计算浮条左上角 (left, top)（坐标系与编辑区 Stack 相同，纯函数可复算）。

    垂直：优先贴在选区首行**上方**（`anchor_top - toolbar_h - edge`）；上方放不下
    （会越过视口顶）时改放到选区首行**下方**（`anchor_bottom + edge`）；最后把 top
    钳进 `[edge, viewport_h - toolbar_h - edge]`。`viewport_h <= 0`（视口尚未量到）
    时不做垂直钳制 —— 浮条自然落在选区上方，等尺寸回报后下一次渲染再校正。

    水平：以选区首行选中区间 `[anchor_x, anchor_x_end]` 的中线为准居中，并把
    左边缘钳进 `[edge, viewport_w - toolbar_w - edge]`（保证整条浮条留在视口内）。
    """
    center = (anchor_x + max(anchor_x, anchor_x_end)) / 2.0
    left = center - toolbar_w / 2.0
    max_left = max(float(edge), viewport_w - toolbar_w - edge)
    left = min(max(left, float(edge)), max_left)

    above = anchor_top - toolbar_h - edge
    top = above if above >= edge else anchor_bottom + edge
    if viewport_h > 0:
        max_top = viewport_h - toolbar_h - edge
        # 视口比浮条还矮（max_top < edge）时贴顶显示，不丢按钮
        top = float(edge) if max_top < edge else min(max(top, float(edge)), max_top)
    return (left, top)


@ui.memo
@ui.component
def SelectionToolbar(
    *,
    visible: bool,
    left: float,
    top: float,
    width: int,
    active: tuple[str, ...],
    on_action: Callable[[str], None],
    shortcut_mgr: ShortcutManager | None = None,
    theme_mode: ui.ThemeMode | None = None,
) -> ui.Control:
    """选区悬浮工具条（纯受控组件：位置 / 可见性 / 激活态由父层算好传入）。

    visible=False 时整条浮层不可见（零命中）——不挡编辑区点击与滚动。
    """
    c = get_colors(theme_mode)
    is_dark = theme_mode == ui.ThemeMode.DARK
    controls: list[ui.Control] = []
    for item in SELECTION_TOOLBAR_ITEMS:
        if item.divider_before:
            controls.append(
                ui.Container(width=TOOLBAR_DIVIDER_W, height=TOOLBAR_DIVIDER_H, bgcolor=c.border)
            )
        tip = shortcut_tip(shortcut_mgr, item.label, item.action_id)
        controls.append(
            _compact_btn(
                item.icon,
                tip,
                lambda e, key=item.key: on_action(key),
                c,
                box=TOOLBAR_BTN,
                active=item.key in active,
            )
        )
    return ui.Container(
        visible=visible,
        left=left,
        top=top,
        width=width,
        height=TOOLBAR_H,
        bgcolor=c.surface,
        border=ui.Border.all(1, c.border),
        border_radius=Radius.XL,
        padding=ui.Padding.symmetric(horizontal=TOOLBAR_PAD_X),
        alignment=ui.Alignment.CENTER,
        shadow=card_shadow(Elevation.OVERLAY, is_dark=is_dark),
        content=ui.Row(
            controls=controls,
            spacing=TOOLBAR_GAP,
            tight=True,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )
