"""语法补全工厂：弹层定位、键盘导航与 Tab 确认插入（[[笔记 / [[笔记#标题 / #标签）。

分工：
- 候选检测 / 过滤 / 文本构造在 ``knowledge.completion``（纯函数，可单测）；
- 本模块只做「编辑器内状态 → 弹层 props」与「确认后的行内替换」：
  * ``completion_popup_props(ctx)``：按当前光标所在视觉行 / 列算出弹层左上角（与
    选区悬浮工具条同一套 Stack 坐标系与几何口径，纯渲染期计算，可复算）；
  * ``build_completion(ctx)``：返回 ``completion_move / completion_pick /
    completion_accept / completion_cancel`` 四个动作，由 KeyDispatcher 在补全
    激活时优先消费 ↑ / ↓ / Tab / Esc。

插入语义：
- 笔记：``[[插入名]]``（嵌入上下文为 ``![[插入名]]``）；
- 标题：``[[笔记名#标题]]``（保留原笔记名部分）；
- 标签：``#标签 ``（尾部补一个空格，方便继续书写并避免弹层立即再次触发）；
- 替换区间为 ``CompletionContext.start..end``（含已输入的 ``[[`` / ``#`` 前缀）。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from cs_text_editor.knowledge.completion import (
    CompletionContext,
    CompletionItem,
    build_inserted_text,
)
from cs_text_editor.styles import block_text_size
from cs_text_editor.utils.paragraph_spacing import block_padding_extra
from cs_text_editor.utils.segment_helpers import is_fence as _is_fence
from cs_text_editor.views.completion_popup import (
    POPUP_FOOTER_H,
    POPUP_HEADER_H,
    POPUP_PAD_V,
    POPUP_ROW_H,
    POPUP_WIDTH,
)
from cs_text_editor.views.editor._context import EditorContext
from cs_text_editor.views.editor._contracts import CompletionEnv
from cs_text_editor.views.pixel_layout import (
    _block_padding,
    _find_vline_for_raw,
    _line_visual_layout,
    _line_wrap_width,
)

__all__ = [
    "CompletionPopupProps",
    "CompletionState",
    "build_completion",
    "completion_popup_props",
    "completion_trigger",
    "live_cursor_offset",
    "popup_height",
]

log = logging.getLogger(__name__)

#: 弹层与光标 / 视口边缘的呼吸距离
_POPUP_GAP = 4
_EDGE_GAP = 8
#: 一次最多展示的候选项数
MAX_ITEMS = 8


@dataclass(frozen=True, slots=True)
class CompletionState:
    """组件持有的补全弹层状态（不可变；变更走 set_completion 触发重渲染）。"""

    context: CompletionContext
    items: tuple[CompletionItem, ...]
    index: int = 0
    line_uid: int = 0
    line: Any = field(default=None, compare=False, repr=False)

    @property
    def active_item(self) -> CompletionItem | None:
        if 0 <= self.index < len(self.items):
            return self.items[self.index]
        return None


@dataclass(frozen=True, slots=True)
class CompletionPopupProps:
    """弹层渲染位置与内容（left / top 相对编辑区 Stack，已扣滚动）。"""

    left: float
    top: float
    width: int
    height: int
    items: tuple[CompletionItem, ...]
    active: int
    kind: str


def live_cursor_offset(ctx: EditorContext) -> int:
    """当前渲染时刻的真实光标 raw 偏移（已钳制到激活行长度）。

    IME 输入 / 连续键入期间，``cursor_off`` state 滞后（为避免打断 IME 不逐字写 state），
    实时位置只存在于 ``cursor_ref.current.base``。补全的触发检测与弹层定位必须读这一份，
    否则会停在输入会话开始时的旧偏移：候选不随输入更新、弹层也不在光标附近。
    """
    offset = int(ctx.cursor_off or 0)
    cursor_ref = ctx.cursor_ref
    cursor = getattr(cursor_ref, "current", None) if cursor_ref is not None else None
    base = getattr(cursor, "base", None) if cursor is not None else None
    if isinstance(base, int) and base >= 0:
        offset = base
    lines = ctx.document.lines
    if ctx.cursor_li is not None and 0 <= ctx.cursor_li < len(lines):
        offset = max(0, min(offset, len(lines[ctx.cursor_li].raw or "")))
    return offset


def completion_trigger(ctx: EditorContext) -> CompletionState | None:
    """当前时刻**应该显示**的补全状态（不可显示返回 None）：集中全部可见性守卫。

    弹层是否显示与「键盘是否被补全接管」用同一份判定（``completion_popup_props`` /
    ``_actions.completion_active``），避免「弹层已隐藏但 ↑/↓ 仍被吃掉」的卡死。
    以下任一情况让位（弹层消失、按键交还编辑器）：

    - 无补全状态 / 源码模式；
    - 选中了文本（向外选区）——用户在做选区操作，不该被候选导航拦截；
    - 光标不在可编辑行（围栏岛屿 / 光标已退出编辑态）；
    - 光标跑到触发语法起点之前（移到别处了）；
    - 当前行不再是触发时那一行（行身份 uid 失配）。

    只看**下界**（``offset >= context.start``）：键入新字符时 state 里的 context 还是
    上一帧的（end = 旧光标），若同时卡上界，新字符落键的瞬间就会被判「已离开语法」
    → 弹层闪一下、``completion_active`` 变 False → 这期间按 Esc / Tab 全落到常规
    分支（Esc 关不掉弹层、Tab 变成缩进）。上界交给 ``_refresh_completion`` 的 effect
    用最新文本重新检测（不触发就清状态），判定与渲染保持一致。
    """
    state = ctx.completion
    if state is None or ctx.raw_mode:
        return None
    if ctx.outward_sel is not None:
        return None
    lines = ctx.document.lines
    if ctx.cursor_li is None or not (0 <= ctx.cursor_li < len(lines)):
        return None
    line = lines[ctx.cursor_li]
    if _is_fence(line) or (state.line_uid and state.line_uid != line.uid):
        return None
    offset = live_cursor_offset(ctx)
    if offset < state.context.start:
        return None  # 光标已退到 [[… / #… 触发语法之前
    return state


def popup_height(item_count: int) -> int:
    """按候选项数量计算弹层总高（头部 + 列表 + 底部提示）。"""
    return POPUP_PAD_V * 2 + POPUP_HEADER_H + POPUP_ROW_H * max(0, item_count) + POPUP_FOOTER_H


def completion_popup_props(ctx: EditorContext) -> CompletionPopupProps | None:
    """渲染期计算补全弹层位置；不该显示（见 :func:`completion_trigger`）时返回 None。

    与选区悬浮工具条共用同一套坐标：``content_padding_top + 行顶 + 视觉行偏移 - 滚动``。
    垂直优先放在光标行下方，下方放不下且上方有空间时翻到上方；水平跟随光标列并钳在视口内。
    """
    state = completion_trigger(ctx)
    if state is None or ctx.cursor_li is None:
        return None
    line = ctx.document.lines[ctx.cursor_li]

    cursor_off = live_cursor_offset(ctx)
    base = block_text_size(line.block_type, line.level, ctx.body_font_size)
    wrap_width = _line_wrap_width(line, ctx.content_width)
    vlines = _line_visual_layout(
        line,
        base,
        wrap_width,
        cursor_raw_offset=cursor_off,
        line_height=ctx.line_height,
    )
    if not vlines:
        return None
    vline = _find_vline_for_raw(vlines, cursor_off)
    if vline is None:
        return None
    local = max(0, min(cursor_off - vline.start_raw, len(vline.offsets_x) - 1))
    x = vline.offsets_x[local]

    pad_top, _pad_bottom, left_pad = _block_padding(line)
    # 段间距：光标行顶部多出的留白（与渲染 / 命中同一口径）
    pad_top += block_padding_extra(
        ctx.document.lines,
        ctx.cursor_li,
        ctx.paragraph_spacing,
        ctx.body_font_size,
        ctx.line_height,
    )[0]
    text_h = base * ctx.line_height
    doc_top = ctx.estimate_line_offset(ctx.cursor_li) + pad_top + vline.vline_idx * text_h
    scroll = ctx.scroll_offset_ref.current or 0.0
    anchor_top = ctx.content_padding_top + doc_top - scroll
    anchor_x = ctx.content_padding + left_pad + x

    vw = ctx.viewport_w if ctx.viewport_w > 0 else (ctx.viewport_w_ref.current or 0.0)
    vh = ctx.viewport_h_ref.current or 0.0
    if vh > 0 and (anchor_top + text_h <= 0 or anchor_top >= vh):
        return None  # 光标行已滚出视口：弹层不悬空压在无关内容上

    width = POPUP_WIDTH
    height = popup_height(len(state.items))
    left = anchor_x
    if vw > 0:
        left = min(max(left, float(_EDGE_GAP)), max(float(_EDGE_GAP), vw - width - _EDGE_GAP))
    below = anchor_top + text_h + _POPUP_GAP
    above = anchor_top - height - _POPUP_GAP
    place_above = vh > 0 and below + height > vh - _EDGE_GAP and above >= _EDGE_GAP
    top = above if place_above else below
    if vh > 0:
        max_top = max(float(_EDGE_GAP), vh - height - _EDGE_GAP)
        top = min(max(top, float(_EDGE_GAP)), max_top)
    return CompletionPopupProps(
        left=float(left),
        top=float(top),
        width=width,
        height=height,
        items=state.items,
        active=state.index,
        kind=state.context.kind,
    )


def build_completion(ctx: CompletionEnv) -> dict[str, Callable[..., Any]]:
    """构造补全动作：上下移动 / 点击选择 / Tab 确认 / Esc 取消。"""

    def completion_move(delta: int) -> None:
        """在当前候选中循环移动选中项（↑ / ↓）。"""
        state = ctx.completion
        if state is None or not state.items:
            return
        count = len(state.items)
        new_index = (state.index + delta) % count
        if new_index != state.index:
            ctx.set_completion(replace(state, index=new_index))

    def completion_cancel() -> None:
        """关闭补全弹层（Esc / 失焦），并记住「这个触发点被用户关掉了」。

        记下 ``(行身份, 触发上下文)``：同一触发点（同样的前缀 / 区间）在内容变化前
        不再自动弹出。否则 Esc 之后只要文档再动一下（如输入法取消组合态把刚输入的
        拼音撤掉 → on_change → 刷新 effect）弹层就又弹回来，看起来像「Esc 关不掉」。

        不动 ``completion_ref``：失焦可能正是「鼠标按在候选项上」引起的，按下事件
        随后的 ``completion_pick`` 还要靠这份快照拿到要插入的那一项。
        """
        state = ctx.completion
        if state is not None:
            ctx.completion_dismissed_ref.current = (state.line_uid, state.context)
            log.info(
                "补全弹层关闭：kind=%s prefix=%r（在触发内容变化前不再自动弹出）",
                state.context.kind,
                state.context.prefix,
            )
            ctx.set_completion(None)

    def refresh_completion_position() -> None:
        """滚动时让弹层重算位置（重渲染）：弹层没显示时零开销返回。

        弹层坐标含 ``- scroll_offset``（相对编辑区 Stack），而滚动只写 ref 不触发
        重渲染（见 _scroll._on_scroll）。不补这一次重算，弹层就停在旧坐标上（滚轮 /
        自动滚屏后与光标脱节）。不做时间节流：一次大幅滚动（拖滚动条 / PageDown）
        之后没有后续事件来补，节流会把最后一次位置丢掉。
        """
        if not ctx.completion_visible_ref.current:
            return
        ctx.set_completion_tick(ctx.completion_tick + 1)

    def _apply(state: CompletionState, index: int) -> None:
        """把候选项写入文档：替换当前补全区间、重解析该行、光标落在插入文本之后。"""
        if not (0 <= index < len(state.items)):
            return
        lines = ctx.document.lines
        line = state.line
        if line is None:
            line = next((ln for ln in lines if ln.uid == state.line_uid), None)
        if line is None or _is_fence(line):
            ctx.set_completion(None)
            return
        li = ctx.line_index.of(line)
        if li is None:
            ctx.set_completion(None)
            return
        raw = line.raw or ""
        start = max(0, min(state.context.start, len(raw)))
        end = max(start, min(state.context.end, len(raw)))
        inserted = build_inserted_text(state.context, state.items[index])
        if state.context.kind == "tag":
            inserted += " "  # 标签末尾补空格：继续书写更顺手，也避免弹层立刻再次触发
        new_raw = raw[:start] + inserted + raw[end:]

        ctx.undo_push_pending.current = True
        ctx.push_line_edit(li, raw)
        ctx.undo_push_pending.current = True
        import cs_text_editor.parser as parser

        parser.reparse_line_atomic(line, new_raw)
        ctx.mark_dirty()
        ctx.completion_ref.current = None  # 已消费：防止后续同一次点击的重复事件再插入一遍
        ctx.completion_dismissed_ref.current = None
        log.info("补全确认：kind=%s 插入=%r（第 %d 行）", state.context.kind, inserted, li + 1)
        ctx.set_completion(None)
        ctx.set_cursor(li, start + len(inserted))

    def completion_pick(index: int) -> None:
        """鼠标按下候选项：按该下标确认。

        候选项用 ``on_tap_down``（按下即触发）：按下的一瞬编辑器光标框会失焦，
        ``on_blur`` 随即取消补全；若等松手的 on_click，弹层已被隐藏、点击落空。
        状态可能已被失焦清掉，故回退到渲染期快照 ``completion_ref``（最后一次可见的状态）。
        """
        state = ctx.completion or ctx.completion_ref.current
        if state is None:
            return
        _apply(state, index)

    def completion_accept() -> None:
        """Tab 确认当前高亮候选。"""
        state = ctx.completion
        if state is None:
            return
        _apply(state, state.index)

    return {
        "completion_move": completion_move,
        "completion_pick": completion_pick,
        "completion_accept": completion_accept,
        "completion_cancel": completion_cancel,
        "refresh_completion_position": refresh_completion_position,
    }
