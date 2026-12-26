"""选区悬浮工具条工厂：位置计算（渲染期 props）+ 按钮动作分发。

分工（与 `views.selection_toolbar` 一对）：
- `views/selection_toolbar.py`：长什么样、摆在哪儿（纯展示 + 纯几何函数）；
- 本模块：**在哪里显示 / 显示什么激活态**（`selection_toolbar_props`，渲染期读
  `ctx` 算坐标）与**点下去做什么**（`build_selection_toolbar` 返回的槽位）。

按钮动作口径（全部复用既有动作，不另写一套）：
- 剪切 / 复制 → `handle_outward_cut` / `handle_outward_copy`（Ctrl+X / Ctrl+C 同一入口）；
- 粘贴 → `_paste_into_selection`：先删选区再贴，图片优先、文本走
  `services.clipboard.read_smart_paste_text`（Ctrl+V 同一口径）；
- 行内语法 → `apply_inline_format(fmt)`（Ctrl+B 等同一入口，选区带格式时为 toggle）。

显示时机（「选区完成才弹出」）：
- 鼠标拖选过程中（`outward_drag_ref` = pan_start..pan_end）不弹，松手（pan_end /
  cancel）才弹；
- 按住 Shift 扩展选区（Shift+方向键 / Shift+点击）期间不弹，松开 Shift 才弹；
- 双击选词 / Ctrl+A 等一次性到位 → 立即弹。
  拖选松手、Shift 松开走 `refresh_selection_toolbar(immediate=True)` 立即重渲染；
  滚动走同一入口但节流 50ms（滚动只写 `scroll_offset_ref`，ref 不触发渲染），
  无选区 / 源码模式时零开销直接返回。

依赖项：
- ui（page.run_task 调度异步剪贴板动作）
- models（Line / SegType：激活态计算）
- services.clipboard（read_smart_paste_text）
- styles（block_text_size：行内字号）
- views.selection_toolbar（布局纯函数 / 项声明）
- views.pixel_layout（_block_padding / _compute_wrap_width / _line_visual_layout /
  _find_vline_for_raw：锚点行视觉行定位，与渲染层同一套参数）
- views.editor._inline_format（_find_seg_for_range：单段判定，与 toggle 同口径）
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import ui

from cs_markdown_editor.models.document import Line, SegType
from cs_markdown_editor.text_align import ALIGN_BY_FORMAT, ALIGN_FORMAT_NAMES, ALIGN_ORDER
from cs_markdown_editor.services.clipboard import read_smart_paste_text
from cs_markdown_editor.styles import block_text_size
from cs_markdown_editor.utils.segment_helpers import (
    is_fence as _is_fence,
    line_alignment,
)
from cs_markdown_editor.views.editor._contracts import SelectionToolbarEnv
from cs_markdown_editor.views.editor._inline_format import (
    is_format_wrapped,
    selection_line_ranges,
)
from cs_markdown_editor.views.pixel_layout import (
    VisualLine,
    _block_padding,
    _compute_wrap_width,
    _find_vline_for_raw,
    _line_visual_layout,
)
from cs_markdown_editor.views.selection_toolbar import (
    FORMAT_KEYS,
    place_selection_toolbar,
    toolbar_width,
)

type OutwardSel = tuple[int, int, int, int]
# 滚动中浮条重定位的节流间隔（秒）：≤20fps 的重渲染，选区存在时才会走到
_SCROLL_SYNC_INTERVAL: float = 0.05
# 粘贴前删除选区 → 等「光标落到删除点」的重渲染落地：轮询上限 / 间隔（秒）。
# 与 KeyDispatcher Ctrl+V 的 0.05s 等待同义，这里按状态精确判定而非固定睡眠。
_PASTE_SETTLE_TIMEOUT: float = 0.3
_PASTE_POLL_INTERVAL: float = 0.01

# 行内格式（fmt 名）↔ 段标记：与 apply_inline_format / _compute_wrap_toggle 同一份映射
_SEG_FORMAT: dict[SegType, str] = {
    SegType.STRONG: "bold",
    SegType.EMPHASIS: "italic",
    SegType.STRIKE: "strike",
    SegType.HIGHLIGHT: "highlight",
    SegType.CODESPAN: "code",
    SegType.INLINE_MATH: "inline_math",
}


@dataclass(frozen=True, slots=True)
class SelectionToolbarProps:
    """渲染期算好的悬浮工具条 props（位置 / 宽度 / 激活态）。

    left / top：浮条左上角（与编辑区 Stack 同坐标系：相对编辑区内容顶，已扣滚动）
    width：浮条常驻宽（`toolbar_width()`，钳位时用同一把尺子）
    active：选区当前已包裹的行内格式（fmt 名），按钮据此点亮
    """

    left: float
    top: float
    width: int
    active: tuple[str, ...]


def _normalize_sel(sel: OutwardSel) -> OutwardSel:
    """选区端点归一化：保证 (a_li, a_off) <= (b_li, b_off)。"""
    a_li, a_off, b_li, b_off = sel
    if (a_li, a_off) > (b_li, b_off):
        return (b_li, b_off, a_li, a_off)
    return sel


def active_formats(lines: list[Line], sel: OutwardSel | None) -> tuple[str, ...]:
    """选区当前已包裹的行内格式（fmt 名），供工具条按钮点亮激活态。

    单行：选区整段落在**同一文本段**内 → 取该段的 marks（组合格式逐层给出，
    如 ``***粗斜***`` → italic + bold）；跨段 → ``()``。
    跨行：选区覆盖的每个有效行区间都已带某格式时，该格式才算激活（全有才亮，
    部分有视为未激活，点击会给未带格式的行补上）；围栏 / 空行跳过。
    判定口径与 `_compute_wrap_toggle` 相同（点已激活的按钮 = 取消该格式）。
    """
    if sel is None:
        return ()
    ranges = selection_line_ranges(lines, sel)
    if not ranges:
        return ()
    active: set[str] | None = None
    for li, a_off, b_off in ranges:
        line = lines[li]
        line_formats = {
            fmt
            for seg_type, fmt in _SEG_FORMAT.items()
            if is_format_wrapped(line, a_off, b_off, seg_type)
        }
        # 文本对齐是行级属性：该行带对齐标记时对应按钮点亮（与选区是否恰好
        # 落在段内无关；点击再次触发即取消对齐）。
        align = line_alignment(line)
        if align in ALIGN_FORMAT_NAMES:
            line_formats.add(ALIGN_FORMAT_NAMES[align])
        active = line_formats if active is None else active & line_formats
        if not active:
            return ()
    if not active:
        return ()
    # 按工具条按钮顺序输出（元组值可直接做 props 相等比较，memo 命中稳定）
    return tuple(fmt for fmt in FORMAT_KEYS if fmt in active)


def _anchor_visual_lines(ctx, line: Line) -> list[VisualLine]:
    """锚点行的浏览态（marks 折叠）视觉行：只算这一行，不整册构建。

    不走 `ctx.get_line_visual_lines`：它在 LineLayoutCache 已创建（拖选首个 pan
    事件就会惰性建出空缓存）时会 `get(li)` → `_ensure_to(li + 1)` 把 0..li 整册
    构建，大文档首帧就是几百毫秒的卡顿。这里与渲染层同一套参数现算当前行。
    """
    base = block_text_size(line.block_type, line.level, ctx.body_font_size)
    _pad_top, _pad_bottom, left_pad = _block_padding(line)
    cw = ctx.content_width if ctx.content_width is not None else float("inf")
    wrap_width = _compute_wrap_width(cw, left_pad)
    return _line_visual_layout(
        line, base, wrap_width, cursor_raw_offset=None, line_height=ctx.line_height
    )


def selection_toolbar_props(ctx) -> SelectionToolbarProps | None:
    """渲染期计算悬浮工具条 props；不该显示时返回 None。

    显示条件：向外选区非空且不是零长度、不在源码模式、**选区手势已结束**
    （不在鼠标拖选中、Shift 未按着）、锚点不是围栏岛屿、锚点行仍在视口内
    （滚出视口时不悬空压在无关内容上）。
    坐标：选区首行（锚点所在视觉行）在编辑区 Stack 坐标系里的位置 ——
    ``content_padding_top + (行顶 + pad_top + vline_idx × 字高) - scroll_offset``；
    水平起点 = ``content_padding + left_pad + 视觉行内 X``。
    """
    sel = ctx.outward_sel
    if sel is None or ctx.raw_mode:
        return None
    # 选区手势进行中（鼠标拖选未松手 / Shift 仍按着）：等选区完成再弹（避免过程扰乱观感）
    if ctx.outward_drag_ref.current or ctx.shift_pressed_ref.current:
        return None
    a_li, a_off, b_li, b_off = _normalize_sel(sel)
    if a_li == b_li and a_off == b_off:
        return None  # 零长度选区（拖拽刚按下）：不算选中文本
    lines = ctx.document.lines
    if not (0 <= a_li < len(lines)) or not (0 <= b_li < len(lines)):
        return None
    line = lines[a_li]
    if _is_fence(line):
        return None  # 锚点落在围栏岛屿（代码块/表格…）：没有可对齐的文字行
    raw_len = len(line.raw or "")
    a_off = max(0, min(a_off, raw_len))

    vlines = _anchor_visual_lines(ctx, line)
    if not vlines:
        return None
    vline = _find_vline_for_raw(vlines, a_off)
    if vline is None:
        return None
    x_start = (
        vline.offsets_x[max(0, min(a_off - vline.start_raw, len(vline.offsets_x) - 1))]
        + vline.offset_x
    )
    # 选区首行上的选中终点 X（单行选区取真实终点；跨行取锚点视觉行行尾）
    x_end = vline.width + vline.offset_x
    if b_li == a_li:
        b_off = max(a_off, min(b_off, raw_len))
        b_vline = _find_vline_for_raw(vlines, b_off)
        if b_vline is not None and b_vline.vline_idx == vline.vline_idx:
            b_local = max(0, min(b_off - b_vline.start_raw, len(b_vline.offsets_x) - 1))
            x_end = b_vline.offsets_x[b_local] + b_vline.offset_x

    pad_top, _pad_bottom, left_pad = _block_padding(line)
    text_h = block_text_size(line.block_type, line.level, ctx.body_font_size) * ctx.line_height
    doc_top = ctx.estimate_line_offset(a_li) + pad_top + vline.vline_idx * text_h
    scroll = ctx.scroll_offset_ref.current or 0.0
    top = ctx.content_padding_top + doc_top - scroll
    vw = ctx.viewport_w if ctx.viewport_w > 0 else (ctx.viewport_w_ref.current or 0.0)
    vh = ctx.viewport_h_ref.current or 0.0
    if vh > 0 and (top + text_h <= 0 or top >= vh):
        return None  # 选区锚点行已滚出视口：浮条不悬空压在无关内容上
    x0 = ctx.content_padding + left_pad + x_start
    x1 = ctx.content_padding + left_pad + x_end

    width = toolbar_width()
    left, top = place_selection_toolbar(
        anchor_x=x0,
        anchor_x_end=x1,
        anchor_top=top,
        anchor_bottom=top + text_h,
        viewport_w=vw,
        viewport_h=vh,
        toolbar_w=width,
    )
    return SelectionToolbarProps(
        left=float(left),
        top=float(top),
        width=width,
        active=active_formats(lines, sel),
    )


def build_selection_toolbar(ctx: SelectionToolbarEnv):
    """构造选区悬浮工具条的动作闭包组。

    返回 dict[str, Callable]：
    - run_selection_toolbar_action(key)：工具条按钮点击（同步分发；异步动作调度到 page）
    - refresh_selection_toolbar(immediate=False)：触发浮条重算（滚动节流；手势结束立即）
    """

    def _run(coro_fn: Callable[[], Awaitable[None]]) -> None:
        """把异步动作调度到 page 事件循环（组件未挂载时静默跳过）。"""
        page = ui.context.page
        if page is not None:
            page.run_task(coro_fn)

    async def _await_cursor_actions(li: int, off: int):
        """等「删除选区」的重渲染落地，返回光标已落到删除点的最新 EditorActions。

        handle_paste / paste_image_from_clipboard 读的是各自闭包 ctx 快照里的
        cursor_li —— 选区态的旧快照里它是 None，直接调用粘贴会被当成「无光标」
        静默丢弃。与 KeyDispatcher Ctrl+V 的 0.05s 等待同义，这里按「光标落到
        删除点」精确判定（真机一帧即命中，夹具里也不靠运气）。

        nav_ref 缺省（无全局快捷键需求的编辑器）→ 返回 None，调用方回退 ctx 闭包；
        超时仍返回最新快照（未落位时其中 cursor_li 为 None → handle_paste 安全空转）。
        """
        deadline = time.monotonic() + _PASTE_SETTLE_TIMEOUT
        while True:
            if ctx.nav_ref is None:
                return None
            live = ctx.nav_ref.current
            if live is None or (live.cursor_li == li and live.cursor_off == off):
                return live
            if time.monotonic() >= deadline:
                return live
            await asyncio.sleep(_PASTE_POLL_INTERVAL)

    async def _paste_into_selection() -> None:
        """工具条「粘贴」：用剪贴板内容替换选区（与 Ctrl+V 同一口径）。

        1. 有选区先删除（Ctrl+V 在向外选区下同样是「先删后贴」，光标落到删除点）；
           删除后等重渲染落地，再从 `nav_ref.current` 取**最新快照**的
           EditorActions（原因见 `_await_cursor_actions`）。
        2. 图片优先（截图 / 图片文件 → 落盘 assets 插入 Markdown）；
        3. 文本走 `read_smart_paste_text`（HTML→Markdown 优先、回退纯文本），
           置 paste_in_progress 后交给 handle_paste（多行拆分 / 重建 TextField）。
        """
        sel = ctx.outward_sel_ref.current
        if sel is not None:
            a_li, a_off, _b_li, _b_off = _normalize_sel(sel)
            ctx.handle_outward_delete()
            live = await _await_cursor_actions(a_li, a_off)
        else:
            live = ctx.nav_ref.current if ctx.nav_ref is not None else None
        paste_image = (
            live.paste_image_from_clipboard if live is not None else ctx.paste_image_from_clipboard
        )
        handle_paste = live.handle_paste if live is not None else ctx.handle_paste
        try:
            handled = await paste_image() if paste_image is not None else False
        except Exception:
            handled = False
        if handled:
            return
        clipboard = ctx.clipboard_ref.current if ctx.clipboard_ref is not None else None
        text = await read_smart_paste_text(clipboard)
        if not text:
            return
        paste_flag = ctx.paste_in_progress_ref
        if paste_flag is not None:
            paste_flag.current = True
        try:
            handle_paste(text, "")
        finally:
            if paste_flag is not None:
                paste_flag.current = False

    def run_selection_toolbar_action(key: str) -> None:
        """工具条按钮分发：剪贴板三件套 + 行内语法 toggle（未知 key 静默忽略）。"""
        if key in FORMAT_KEYS:
            if ctx.outward_sel_ref.current is not None:
                ctx.apply_inline_format(key)
            return
        if key == "copy":
            _run(ctx.handle_outward_copy)
        elif key == "cut":
            _run(ctx.handle_outward_cut)
        elif key == "paste":
            _run(_paste_into_selection)

    def refresh_selection_toolbar(immediate: bool = False) -> None:
        """触发一次浮条重算（重渲染）：滚动时 50ms 节流，选区手势结束立即生效。

        调用点：滚动事件（跟随选区）、拖选松手 / Shift 松开（选区完成 → 弹出）。
        无选区 / 源码模式直接返回（滚动热路径零开销）；节流时间戳存 ref（跟渲染无关）。
        """
        if ctx.outward_sel_ref.current is None or ctx.raw_mode:
            return
        now = time.monotonic()
        last = ctx.selection_toolbar_sync_ref.current or 0.0
        if not immediate and now - last < _SCROLL_SYNC_INTERVAL:
            return
        ctx.selection_toolbar_sync_ref.current = now
        ctx.set_selection_toolbar_tick(ctx.selection_toolbar_tick + 1)

    return {
        "run_selection_toolbar_action": run_selection_toolbar_action,
        "refresh_selection_toolbar": refresh_selection_toolbar,
    }
