"""块级文本对齐容器标签行（`BlockType.ALIGN_DIV`）的渲染态呈现。

渲染态（未激活）**不占行**，也不直接显示 `<div align="center">` / `</div>` 标签：
- 收起的标签行不产生行控件（`views.editor._render` 整行跳过）且布局高度为 0
  （`pixel_layout.LineLayoutCache` / `editor._scroll._estimate_line_height` 共用
  同一判定 `is_compact_div`），正文流视觉上连续，仿佛没有这两行；
- 对齐块**首条内容行**的左侧「对齐槽」（`ALIGN_GUTTER_W` px，所有容器内正文行
  统一留槽以保证同块文字起点一致）顶部显示一枚轻量对齐图标——只此一枚图标，
  不占行、不配文案（文案走 hover tooltip），也就是「仅在行左侧轻量显示」；
- 点击图标 → 激活该块的**开头标签行**（光标落到该行行首），该行照常显示
  `<div align="center">` 源码可编辑；光标离开（行不再激活）即自动收回；
- 光标进入任一标签行（方向键 / 点击图标 / 选区扩展）时同样显示源码；
  diff 对比 / 搜索命中 / 该行有副光标时不收起，保留源码可见。

职责边界（可读 / 可测 / 可复算）
--------------------------------
- 纯函数（不依赖组件，单测直接断言）：
  - `is_compact_div(line, ...)`：单行是否收起（渲染态隐藏）
  - `compact_div_indices(lines, ...)`：整篇收起的行号元组（高度缓存失效签名 /
    布局缓存 / 行高估算共用）
  - `gutter_mark_kind(lines, li, ...)`：某行左侧对齐槽应显示哪种对齐图标（空串=不显示）
  - `gutter_mark_icon(kind)` / `gutter_tooltip(kind)`：图标与悬浮提示文案
- 组件拼装（声明式，只读样式 token）：
  - `render_align_gutter(...)`：对齐槽内容（有图标则图标，无则空占位）
  - `render_collapsed_div(line)`：收起标签行的零高占位（装配层跳过后的防御路径）
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

import ui

from cs_markdown_editor.models.document import BlockType, Line
from cs_markdown_editor.styles import (
    _current_colors,
)
from cs_markdown_editor.text_align import (
    ALIGN_GUTTER_W,
    ALIGN_LABELS,
)
from cs_markdown_editor.views import _block_frame

#: 对齐类型 → 图标（Material Icons，与选区工具条同一套）。
ALIGN_DIV_ICONS: dict[str, str] = {
    "left": ui.Icons.FORMAT_ALIGN_LEFT,
    "center": ui.Icons.FORMAT_ALIGN_CENTER,
    "right": ui.Icons.FORMAT_ALIGN_RIGHT,
    "justify": ui.Icons.FORMAT_ALIGN_JUSTIFY,
}


def is_compact_div(
    line: Line,
    *,
    is_active: bool,
    partner_active: bool = False,
    diff_mark: str | None = None,
    search_hits: list | None = None,
    has_secondary_cursor: bool = False,
    in_diff_view: bool = False,
) -> bool:
    """该行是否在渲染态收起（不占行、不显示 `<div align="…">` / `</div>` 源码）。

    - 仅 `BlockType.ALIGN_DIV`；
    - 空容器（`align_empty`：开头 / 闭合标签行紧邻、中间没有内容行）→ 不收起
      （显示源码行，否则整个容器在渲染态凭空消失、无从发现）；
    - 激活行（光标在标签行上）→ 不收起（显示源码可编辑）；
    - `partner_active`：配对的另一条标签行被激活（光标在容器的另一条语法行上）
      → 也不收起：容器语法**成对完整显示**（`<div align="center">` 与 `</div>` 同时可见），
      避免只露出半边语法；
    - 该行有副光标 → 不收起；
    - diff 对比视图 / diff 标记行 → 不收起（保持两侧逐行对齐、差异可见）；
    - 搜索命中行 → 不收起（保留命中高亮）。
    """
    if getattr(line, "block_type", None) != BlockType.ALIGN_DIV:
        return False
    if getattr(line, "align_empty", False):
        return False  # 空容器（开头 / 闭合紧邻）：显示源码行，否则整块凭空消失
    if is_active or partner_active or has_secondary_cursor:
        return False
    if diff_mark or search_hits or in_diff_view:
        return False
    return True


def compact_div_indices(
    lines: Sequence[Line],
    *,
    cursor_li: int | None = None,
    diff_marks: Mapping[int, str] | None = None,
    search_hits: Mapping[int, list] | None = None,
    secondary_cursor_lines: Sequence[int] = (),
    in_diff_view: bool = False,
) -> tuple[int, ...]:
    """整篇当前处于收起态的对齐标签行行号（升序元组）。

    单一判据出口：装配层（跳过行控件）、滚动层（行高估算 / 布局缓存）与高度缓存
    失效签名都用这一份结果，避免多处各写一份「何时收起」而漂移。
    """
    marks = diff_marks or {}
    hits = search_hits or {}
    secondary = set(secondary_cursor_lines or ())
    out: list[int] = []
    for i, line in enumerate(lines):
        if getattr(line, "block_type", None) != BlockType.ALIGN_DIV:
            continue
        if is_compact_div(
            line,
            is_active=(cursor_li == i),
            partner_active=(getattr(line, "align_partner", -1) == cursor_li),
            diff_mark=marks.get(i),
            search_hits=hits.get(i),
            has_secondary_cursor=(i in secondary),
            in_diff_view=in_diff_view,
        ):
            out.append(i)
    return tuple(out)


def gutter_mark_kind(
    lines: Sequence[Line],
    li: int,
    *,
    cursor_li: int | None = None,
    diff_marks: Mapping[int, str] | None = None,
    search_hits: Mapping[int, list] | None = None,
    secondary_cursor_lines: Sequence[int] = (),
    in_diff_view: bool = False,
) -> str:
    """本行左侧对齐槽应显示的对齐图标类型（`left/center/right/justify`）；不显示返回 ""。

    规则：本行是正文流的内容行（`text_align` 非空、可设对齐槽），且紧邻的上一行
    是**收起态的容器开头标签行**（`align_role == "open"`）→ 显示该标签行声明的
    对齐方式。其它情况（块内后续行 / 开头标签行正被编辑 / 闭合行之后）一律不显示。
    """
    if not (0 <= li < len(lines)):
        return ""
    line = lines[li]
    if not getattr(line, "text_align", ""):
        return ""
    from cs_markdown_editor.utils.segment_helpers import align_gutter

    if align_gutter(line) <= 0:
        return ""
    if li == 0:
        return ""
    prev = lines[li - 1]
    if getattr(prev, "block_type", None) != BlockType.ALIGN_DIV:
        return ""
    if getattr(prev, "align_role", "") != "open":
        return ""
    if not is_compact_div(
        prev,
        is_active=(cursor_li == li - 1),
        partner_active=(getattr(prev, "align_partner", -1) == cursor_li),
        diff_mark=(diff_marks or {}).get(li - 1),
        search_hits=(search_hits or {}).get(li - 1),
        has_secondary_cursor=((li - 1) in set(secondary_cursor_lines or ())),
        in_diff_view=in_diff_view,
    ):
        return ""
    kind = getattr(prev, "align_kind", "")
    return kind if kind in ALIGN_DIV_ICONS else ""


def gutter_mark_icon(kind: str) -> str:
    """对齐图标类型 → 图标名（未知类型返回空串）。"""
    return ALIGN_DIV_ICONS.get(kind, "")


def gutter_tooltip(kind: str) -> str:
    """对齐槽图标的悬浮提示：对齐方式 + 点击语义（文案从简，不占版面）。"""
    return f"{ALIGN_LABELS.get(kind, kind)} · 点击编辑"


def render_align_gutter(
    mark: str,
    base: int = 16,
    line_height: float = 1.6,
    *,
    on_mark_click: Callable | None = None,
) -> ui.Control:
    """左侧对齐槽内容（由 `wrap_block` 放进固定的 gutter 列，槽宽 `ALIGN_GUTTER_W`）。

    - `mark == ""`：空占位（只占槽宽、不占高度）——块内后续行的槽；
    - `mark` 非空：一枚对齐图标（垂直居中于首视觉行），点击回调激活开头标签行。
    """
    if not mark or mark not in ALIGN_DIV_ICONS:
        return ui.Container(width=ALIGN_GUTTER_W, height=0)
    c = _current_colors()
    icon_size = max(12, min(16, base - 3))
    text_h = base * line_height
    top_pad = max(0.0, (text_h - icon_size) / 2.0)
    icon_box = ui.Container(
        content=ui.Icon(
            ALIGN_DIV_ICONS[mark],
            size=icon_size,
            color=c.muted_strong,
        ),
        width=ALIGN_GUTTER_W,
        padding=ui.Padding.only(top=top_pad),
        alignment=ui.Alignment.TOP_CENTER,
        tooltip=gutter_tooltip(mark),
    )
    if on_mark_click is None:
        return icon_box
    return ui.GestureDetector(
        content=icon_box,
        on_tap=on_mark_click,
        mouse_cursor=ui.MouseCursor.CLICK,
    )


def render_collapsed_div(line: Line) -> ui.Control:
    """收起的标签行占位：零高度、零内容。

    正常渲染路径由装配层（`views.editor._render.build_line_controls`）整行跳过，
    不会构造它；这里是 LineView 被单独构造（测试 / 其它调用方）时的防御路径，
    语义与「该行不占行」一致。
    """
    return ui.Container(
        key=_block_frame.line_key(line),
        height=0,
        width=float("inf"),
        ink=False,
    )