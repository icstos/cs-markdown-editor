"""滚动 / 导航 / 布局命中工厂（从 views/editor.py 闭包抽取）。

闭包组：_on_scroll / _get_scroll_state / _get_top_line / _scroll_to_offset / _on_content_resize /
on_line_size_change / _estimate_line_height / _estimate_line_offset / _safe_scroll_to /
_ensure_visible / jump_to / _hit_test_line_x / _get_layout_cache / _hit_test_xy /
_page_vlines / page_up / page_down / _scroll_by_page / _reset_line_heights /
_get_cursor_row_col / _build_highlight_map

跨组依赖（通过 ctx 装配槽，调用时读取）：
- cursor_base（cursor 组）：_ensure_visible 读取
- cursor_vline_info（navigation 组）：_ensure_visible 读取
- set_cursor（cursor 组）：jump_to 调用
- move_vline（navigation 组）：page_up / page_down 调用
- set_cursor_li / set_cursor_line / set_flash_li（state setters）：jump_to 调用

依赖项：
- asyncio（scroll_to 协程 await / sleep）
- flet（ft.context.page.run_task 调度协程）
- models（BlockType：块类型判定）
- styles（block_text_size：字号与行高估算）
- utils.segment_helpers（is_fence：行级判定）
- views.pixel_layout（_block_padding / _compute_wrap_width / _line_visual_layout：
  块内边距、可用宽度与渲染层同一换行算法）
- views._editor_helpers（_build_offset_prefix / _build_highlight_map 纯函数实现）

设计要点：
- 行高估算（_estimate_line_height）：优先用 on_size_change 上报的实测高度，
  未命中时按块类型估算（CODE 工具栏 + 代码行 / 围栏块占位 / 普通行软换行）。
- 前缀和缓存（_estimate_line_offset）：O(n) 一次性构建，后续 O(1) 查表；
  行高变化（on_line_size_change）或行数变化（_reset_line_heights）时失效。
- 两步滚动（_safe_scroll_to to_top=True）：视口外未构建行无实测高度，
  先估算滚动触发构建，等一帧后用实测高度精确贴顶。
- vline 级精确滚动：用光标在行内 Y 偏移定位到具体视觉行（软换行长行只滚到光标所在行）。
- LineLayoutCache 惰性构建：首次 pan 事件触发，行数变化时清空重建。
"""

import asyncio
import bisect
import contextlib
import math

import ui
from ui.input.code import _HEADER_H as _CODE_HEADER_H
from ui.input.code import LINE_HEIGHT as _CODE_LINE_HEIGHT

from cs_text_editor.callout import is_hidden_callout_body
from cs_text_editor.models.document import BlockType
from cs_text_editor.styles import block_text_size
from cs_text_editor.utils.paragraph_spacing import block_padding_extra
from cs_text_editor.utils.segment_helpers import is_fence as _is_fence
from cs_text_editor.utils.toc import compute_toc
from cs_text_editor.views import _align_div
from cs_text_editor.views._editor_helpers import (
    _build_highlight_map as _build_highlight_map_impl,
)
from cs_text_editor.views._editor_helpers import _build_offset_prefix
from cs_text_editor.views.editor._contracts import ScrollEnv
from cs_text_editor.views.pixel_layout import (
    _block_padding,
    _line_visual_layout,
    _line_wrap_width,
    hit_test_line_x_raw,
)
from cs_text_editor.views.table_view import _DATA_ROW_H, _HEAD_ROW_H, _TB_H

# 代码块的高度常量直接取 cs-ui 渲染端的值：行高是 1.5（不是正文的 line_height 1.6）、
# 头部工具栏 22px。用错常量会让代码块被高估 ~10px/块，滚动条长度随代码块被实测
# 而逐块回落（1600 行文档里 18 个代码块累计 ≈180px 的跳动）。


def _run_task_safe(page, coro_fn, *args, **kwargs) -> None:
    """安全调度协程：page 为 None 或 session 销毁时静默跳过。

    组件卸载后异步回调（_focus_cursor_field 重试 / diff 同步滚动）可能命中
    page.session 已销毁。page.run_task 内部先创建协程对象再访问 self.session，
    session 销毁时抛 RuntimeError 但协程已创建未调度 → "coroutine never
    awaited" 警告 + Task exception。提前检查 session 存活避免协程泄漏。
    """
    if page is None:
        return
    try:
        _ = page.session  # 销毁后抛 RuntimeError("destroyed session")
    except RuntimeError:
        return
    with contextlib.suppress(RuntimeError):
        page.run_task(coro_fn, *args, **kwargs)


# 行高估算 memo（模块级，跨渲染/跨视口共享）：key = id(line)，value = (指纹, 高度)。
#
# 为什么需要它：插入/删除一行会让「行数」变 → 偏移前缀和整体失效重建；重建要对
# 每一行做一次估算（含文本宽度测量）。绝大多数行**内容没变**，只是行号挪了位 ——
# 按行对象身份记忆估算值，就把这次重建从「逐行测量」降成「逐行查表」
# （1600 行实测 3~10ms → <0.5ms）。指纹里带 raw / 块类型 / 级别 / 换行宽度 /
# 字号 / 行高，任一项变了都会重算，因此不会读到过期值；id 复用也无妨：新对象若
# 指纹相同，高度本来就该相同。
_HEIGHT_MEMO: dict[int, tuple[tuple, float]] = {}
_HEIGHT_MEMO_MAX = 20000

# 「围栏岛屿」实测高度记忆：(块类型, 内容签名) -> 实测高度（px）。
#
# 不能只靠 `line_heights_ref`：那个缓存（按行号索引）在换行宽度 / 行数 / 折叠集
# 变化时被 `reset_line_heights` 整个清空，而 Flutter 的 on_size_change 只在控件
# **尺寸变化**时才上报——目录卡片（TOC）这类尺寸只由内容决定、不会因换行宽度
# 变化的块，清空后再也收不到上报，只能回退到「单行占位高」的估算，于是它
# 下方所有坐标（候选弹层 / 选区浮条 / 滚动定位）都少算了整个目录高度。
# 按内容签名记住上一次实测值，清空后仍能给出正确高度（内容变了签名也就变了）。
_ISLAND_HEIGHT_MEMO: dict[tuple[str, tuple], float] = {}
_ISLAND_HEIGHT_MEMO_MAX = 2000


def _island_height_key(ctx, line, base: int) -> tuple[str, tuple] | None:
    """围栏岛屿（目录 / 公式）的实测高度记忆键；不是这类块返回 None。

    键 = 决定渲染高度的那部分输入（内容 + 字号 + 相关宽度 + 段间距），签名一变旧实测值就作废：
    - TOC 目录卡片：条目数 + 字号（条目单行省略，与宽度无关）；
    - MATH 公式块：源码 + 字号 + 换行宽度。
    段间距必须进键：实测高度是**整块**高度（wrap_block 的 Container，已含段间距额外留白），
    键里不带段间距的话，改完滑杆会读到旧值、估算再叠一次新留白 → 双算。
    """
    spacing = ctx.paragraph_spacing
    if line.block_type == BlockType.TOC:
        return ("toc", (base, len(compute_toc(ctx.document)), spacing))
    if line.block_type == BlockType.MATH:
        return ("math", (line.raw, base, ctx.content_width, spacing))
    return None


def viewport_window_rows(viewport_h: float, body_font_size: float, line_height: float) -> int:
    """覆盖 ``viewport_h`` 至少需要构建多少行（行窗口的保守下界）。

    用**最小行高** = 字号 × 行高（不含块内边距、不按折行放大）作除数：
    任何真实行都只会更高，所以算出的行数一定 ≥ 覆盖视口实际需要的行数——
    宁可多建几行，也不会在视口底部留下未构建的空白带。

    纯函数：视口补窗的口径只有这一处，`_on_content_resize` 与护栏测试共用。
    """
    if viewport_h <= 0:
        return 0
    min_row_h = max(1.0, float(body_font_size) * float(line_height))
    return math.ceil(viewport_h / min_row_h)


def build_scroll(ctx: ScrollEnv):
    """构造滚动 / 导航 / 布局命中闭包组。

    返回 dict[str, Callable]：
    on_scroll / get_scroll_state / scroll_to_offset / on_content_resize /
    on_line_size_change / estimate_line_height / estimate_line_offset /
    safe_scroll_to / ensure_visible / jump_to / hit_test_line_x /
    get_layout_cache / hit_test_xy / page_vlines / page_up / page_down /
    scroll_by_page / reset_line_heights / get_cursor_row_col / build_highlight_map
    """

    def _on_scroll(e):
        try:
            ctx.scroll_offset_ref.current = e.pixels
            if hasattr(e, "max_scroll_extent"):
                ctx.max_scroll_ref.current = e.max_scroll_extent
            if hasattr(e, "viewport_dimension"):
                ctx.viewport_h_ref.current = e.viewport_dimension
            # 选区悬浮工具条跟随：滚动只写 ref（不触发渲染），选区存在时由该钩子
            # 节流触发一次重渲染，让浮条重算位置（无选区零开销直接返回）。
            ctx.refresh_selection_toolbar()
            # 语法补全弹层跟随：同一套口径（弹层可见时按节流窗口重算 left/top）
            ctx.refresh_completion_position()
            # 窗口化（大文件首屏优化）：视口底部接近已构建边界时按块外扩窗口。
            # 热路径：窗口够用时 request_line_window 立即返回（仅两次二分查找）。
            if ctx.viewport_h_ref.current > 0:
                _, last = _visible_line_range(
                    ctx.scroll_offset_ref.current, ctx.viewport_h_ref.current
                )
                ctx.request_line_window(last)
            # diff 对比模式滚动同步：上报当前滚动位置，main.py 据此驱动另一侧
            if ctx.on_scroll_change is not None:
                ctx.on_scroll_change(
                    ctx.scroll_offset_ref.current,
                    ctx.max_scroll_ref.current,
                    ctx.viewport_h_ref.current,
                )
        except (AttributeError, RuntimeError):
            pass  # 滚动上报回调失败不应影响滚动本身；其余异常照常抛出以便定位

    def _get_scroll_state() -> tuple[float, float, float]:
        """返回当前滚动状态 (offset, max_scroll_extent, viewport_height)。"""
        return (
            ctx.scroll_offset_ref.current,
            ctx.max_scroll_ref.current,
            ctx.viewport_h_ref.current,
        )

    def _get_top_line() -> int:
        """当前视口**顶部可见行号**（浏览位置）。

        用途：拆分编辑器开启时，新视口要停在「用户此刻正在浏览的那一行」而不是
        文档首行（见 app/_split_editor.py 的 `_split_on`）。行号而非像素偏移才是
        正确锚点——拆分后窗格变窄，同一份文档的软换行口径随之改变，像素偏移会
        落到另一行上。

        快路径：未滚动（offset ≤ 0）直接返回 0，避免为「首屏取位置」白建一遍
        行偏移前缀和（大文档下那是一次 O(n) 估算，含文本整形测量）。
        """
        if ctx.scroll_offset_ref.current <= 0:
            return 0
        first, _ = _visible_line_range(ctx.scroll_offset_ref.current, ctx.viewport_h_ref.current)
        return first

    def _scroll_to_offset(offset: float) -> None:
        """同步调度异步 scroll_to(offset, duration=0)。

        duration=0 即时跳转，跟随滚轮无动画延迟（diff 同步滚动专用）。
        对外非阻塞：内部用 _run_task_safe 调度协程（session 销毁时静默跳过）。
        """
        page = ui.context.page

        async def _do():
            if ctx.list_view_ref.current is None:
                return
            with contextlib.suppress(Exception):
                await ctx.list_view_ref.current.scroll_to(offset, duration=0)

        if page is not None:
            _run_task_safe(page, _do)

    def _on_content_resize(e):
        """内容 Container 尺寸变化回调：跟踪视口尺寸（换行宽度 + 行窗口覆盖）。

        宽度：Container 宽度变化 → set_viewport_w 触发重渲染 → content_width
        重算为 min(视口宽度, content_max_width) → 文本按新宽度换行。
        去重：宽度变化 >1px 才更新 state，避免 sub-pixel 抖动引发频繁重渲染。
        侧边栏拖拽中跳过 set_viewport_w：开启换行时每帧全量软换行重算（文本整形
        测量）会导致卡顿。viewport_w_ref 已记录最新宽度，拖拽结束后由 editor
        use_effect([settings]) 一次性同步（page.sidebar_dragging 标志由 Sidebar
        _on_pan_start/_on_pan_end 设置）。

        高度：这是**唯一**能在首屏拿到视口高度的地方（on_scroll 要等用户滚动才来）。
        窗口化文档的首屏行数是固定的 `_WINDOW_INITIAL`（小：只够常见窗口），
        窗口拉得很高 / 字号很小导致「视口比已构建行还高」时，这里按视口高度把
        窗口补到覆盖视口 + 余量——首屏不会在视口底部留一条没内容的空白带。
        request_line_window 幂等且只增不减：常见窗口下这里是一次比较即返回。
        """
        try:
            new_w = float(e.width) if e.width else 0.0
            new_h = float(getattr(e, "height", 0.0) or 0.0)
            if new_h > ctx.viewport_h_ref.current:
                ctx.viewport_h_ref.current = new_h
            if new_h > 0:
                ctx.request_line_window(
                    viewport_window_rows(new_h, ctx.body_font_size, ctx.line_height)
                )
            if new_w > 0 and abs(new_w - ctx.viewport_w_ref.current) > 1:
                ctx.viewport_w_ref.current = new_w
                # 侧边栏拖拽中：只更新 ref，跳过 set_viewport_w 避免换行重算卡顿
                page = ui.context.page
                if getattr(page, "sidebar_dragging", False):
                    return
                ctx.set_viewport_w(new_w)
        except (AttributeError, RuntimeError):
            pass  # 视口尺寸更新在控件未挂载 / 会话销毁时可能失败；其余异常照常抛出

    def _is_compact_align_div(li: int) -> bool:
        """该行是否为收起的对齐容器标签行（渲染态不占行 → 估算高度 0）。

        与装配层 `views.editor._render` 跳过行控件的判定同一口径
        （`_align_div.is_compact_div`）：同一行在渲染、行高估算、布局缓存
        （LineLayoutCache.zero_height）三处必须一致，否则滚动 / 命中错位。
        """
        lines = ctx.document.lines
        if not (0 <= li < len(lines)):
            return False
        line = lines[li]
        if line.block_type != BlockType.ALIGN_DIV:
            return False
        return _align_div.is_compact_div(
            line,
            is_active=(ctx.cursor_li == li),
            partner_active=(getattr(line, "align_partner", -1) == ctx.cursor_li),
            diff_mark=(ctx.diff_marks or {}).get(li),
            search_hits=(ctx.search_hits or {}).get(li),
            has_secondary_cursor=any(sc[0] == li for sc in (ctx.secondary_cursors or ())),
            in_diff_view=(
                ctx.diff_marks is not None or ctx.diff_gaps is not None or bool(ctx.diff_side)
            ),
        )

    def _is_hidden_callout_body(li: int) -> bool:
        """该行是否为收起的提示卡正文行（渲染态不占行 → 估算高度 0）。

        与装配层 `views.editor._render` 跳过正文行控件的判定同一口径
        （`callout.is_hidden_callout_body`）：渲染 / 行高估算 / 布局缓存三处一致。
        """
        return is_hidden_callout_body(
            ctx.document.lines,
            li,
            cursor_li=ctx.cursor_li,
            flips=ctx.callout_flips,
            search_hits=ctx.search_hits,
            in_diff_view=(
                ctx.diff_marks is not None or ctx.diff_gaps is not None or bool(ctx.diff_side)
            ),
        )

    def on_line_size_change(li: int, height: float):
        """LineView on_size_change 回调：缓存行实际渲染高度。

        容差 0.5px 内不更新，避免 layout 抖动引发无效写入。缓存供
        _estimate_line_offset 精确累加滚动偏移，未命中的行回退到估算。
        行高变化时同步失效前缀和缓存（offset_prefix_ref）。

        围栏行的高度变化还要**额外作废 LineLayoutCache**：该缓存在构建时就把每行
        的 Y 固化下来了，代码块编辑后长高/变矮而不重建的话，跨行拖选的命中会整体
        错位（缓存只在行数变化时清空，而"改代码"不改行数）。作废只是置 None，
        下次拖选才真正重建，代价可忽略。
        """
        cache = ctx.line_heights_ref.current
        if height > 0 and abs(cache.get(li, 0.0) - height) > 0.5:
            cache[li] = height
            ctx.offset_prefix_ref.current = None  # 失效前缀和缓存
            lines = ctx.document.lines
            if 0 <= li < len(lines):
                line = lines[li]
                # 目录 / 公式：实测高度按内容签名另记一份，行高缓存被清空后仍能还原
                # （见 _ISLAND_HEIGHT_MEMO 注释）。
                base = block_text_size(line.block_type, line.level, ctx.body_font_size)
                key = _island_height_key(ctx, line, base)
                if key is not None:
                    if len(_ISLAND_HEIGHT_MEMO) > _ISLAND_HEIGHT_MEMO_MAX:
                        _ISLAND_HEIGHT_MEMO.clear()
                    _ISLAND_HEIGHT_MEMO[key] = height
                if _is_fence(line) or line.block_type == BlockType.ALIGN_DIV:
                    ctx.layout_cache_ref.current = None

    def _estimate_line_height(li: int) -> float:
        """估算单行渲染高度（px）。优先用 on_size_change 上报的实际高度。

        未命中缓存（行未构建或已被销毁）时按块类型估算：
        - CODE：头部工具栏 + 每代码行 + padding（多行内容必须计入）
        - 围栏块（MATH/HR/TOC/TABLE）：占位单行高
        - 普通行：num_vlines × text_h + padding（软换行变量高度）
          · 视觉行数用渲染层同一算法 `_line_visual_layout`（与渲染 / 光标共用，
            估算值 == 实测值；早期写法拿 raw 源码宽度估，会把不渲染的标记算进去）
        """
        if not (0 <= li < len(ctx.document.lines)):
            return ctx.body_font_size * ctx.line_height + 4
        line = ctx.document.lines[li]
        # 收起的对齐容器标签行：渲染态不占行（0 高），也不吃实测高度缓存里的旧值
        if line.block_type == BlockType.ALIGN_DIV and _is_compact_align_div(li):
            return 0.0
        # 收起的提示卡正文行：渲染态不显示（0 高），同样不吃实测高度缓存里的旧值
        if _is_hidden_callout_body(li):
            return 0.0
        cache = ctx.line_heights_ref.current
        cached = cache.get(li)
        if cached is not None and cached > 0:
            return cached
        base = block_text_size(line.block_type, line.level, ctx.body_font_size)
        island_key = _island_height_key(ctx, line, base)
        island_h = _ISLAND_HEIGHT_MEMO.get(island_key) if island_key is not None else None
        # 内容指纹：换行宽度 / 字号 / 行高 / 段间距 / 对齐槽变了，同一行的估算值也会变
        # （软换行行数；text_align 决定对齐槽宽度 → left_pad → wrap_width）；
        # 围栏岛屿带上「上次实测高度」：实测值一到位指纹就变，不会读到旧占位估算。
        _fp = (
            id(line),
            line.raw,
            line.block_type,
            line.level,
            ctx.content_width,
            ctx.body_font_size,
            ctx.line_height,
            ctx.paragraph_spacing,
            getattr(line, "text_align", ""),
            getattr(line, "callout_role", ""),
            bool(getattr(line, "callout_last", False)),
            island_h,
        )
        _hit = _HEIGHT_MEMO.get(id(line))
        if _hit is not None and _hit[0] == _fp:
            return _hit[1]
        _h = _estimate_line_height_uncached(li, line, base)
        if len(_HEIGHT_MEMO) > _HEIGHT_MEMO_MAX:  # 超大文档：整表重建（条目只是小元组）
            _HEIGHT_MEMO.clear()
        _HEIGHT_MEMO[id(line)] = (_fp, _h)
        return _h

    def _padding_extra(li: int) -> tuple[float, float]:
        """该行在段间距下额外增加的 (上, 下) 内边距（px）。

        与渲染层 `wrap_block(pad_extra=…)`、布局缓存 `LineLayoutCache` 同一函数：
        口径唯一真相 `utils.paragraph_spacing.block_padding_extra`。
        """
        return block_padding_extra(
            ctx.document.lines,
            li,
            ctx.paragraph_spacing,
            ctx.body_font_size,
            ctx.line_height,
            lambda j: _is_compact_align_div(j) or _is_hidden_callout_body(j),
        )

    def _estimate_line_height_uncached(li: int, line, base: float) -> float:
        extra_top, extra_bottom = _padding_extra(li)
        extra = extra_top + extra_bottom
        if line.block_type == BlockType.CODE:
            code = line.segments[0].text if line.segments else ""
            code_lines = max(1, code.count("\n") + 1)
            # 头部工具栏 + 代码行（cs-ui 的行高常量）+ 容器 padding
            return _CODE_HEADER_H + code_lines * base * _CODE_LINE_HEIGHT + 12 + extra
        # 围栏块（MATH/TOC/TABLE）：占位单行高（实际高度由原生控件决定）
        if line.block_type == BlockType.TABLE:
            # 表格是「连续 TABLE 行合并为**一个** TableView」渲染的，而 TableView
            # 不上报尺寸（没有 on_line_size_change），所以模型必须自己把整组高度算准，
            # 否则每张表偏小 ~24px，滚动条长度随表格被布局而变长（1600 行文档里
            # 10 张表累计 ≈260px 的跳动）。整组高度 = 工具栏 + 表头行 + 数据行 × 行高
            # + 容器纵向内边距，全部取渲染端同一组常量；**组内每一行都取同一值**
            # （组高 / 组行数），前缀和在组内与组外才都对得上——只从本行向后数会
            # 让组内最后一行拿到整组高度，组高被重复计入。
            lines = ctx.document.lines
            start = li
            while start > 0 and lines[start - 1].block_type == BlockType.TABLE:
                start -= 1
            k = 1
            while start + k < len(lines) and lines[start + k].block_type == BlockType.TABLE:
                k += 1
            data_rows = max(0, k - 2)  # 表头 + 分隔行 + 数据行
            group_h = _TB_H + _HEAD_ROW_H + data_rows * _DATA_ROW_H + 4
            return group_h / k
        if line.block_type in (BlockType.MATH, BlockType.TOC):
            # 目录 / 公式：优先用按内容签名记住的实测高度（行高缓存被清空后仍可用）；
            # 还没测过时回退到单行占位高。
            key = _island_height_key(ctx, line, base)
            measured = _ISLAND_HEIGHT_MEMO.get(key) if key is not None else None
            if measured is not None:
                # 实测值是整块高度（已含段间距额外留白，且键里带了段间距）→ 不再叠 extra
                return measured
            return base * ctx.line_height + 4 + extra
        # HR 行：padding 8+8（与 _block_padding 一致），单视觉行文本 + 上下间距
        if line.block_type == BlockType.HR:
            return base * ctx.line_height + 16 + extra
        # 普通行：视觉行数用**渲染层同一算法**（_line_visual_layout）算，而不是拿
        # line.raw 的宽度估。旧写法的坑：raw 含 `**` `~~` 反引号等**不渲染**的标记，
        # 宽度被系统性高估，行被算成多一个视觉行（实测 1600 行文档总高高估 73%），
        # 于是滚动条长度随行被实测而逐级回落、拇指跟着跳。布局算法与渲染共用一份，
        # 估算值与实测值一致，总高从一开始就对。
        wrap_width = _line_wrap_width(line, ctx.content_width)
        vlines = _line_visual_layout(line, base, wrap_width)
        pad_top, pad_bottom, _left = _block_padding(line)
        return len(vlines) * base * ctx.line_height + pad_top + pad_bottom + extra

    def _offset_prefix() -> list[float]:
        """行偏移前缀和（O(n) 一次性构建，后续 O(1)/O(log n) 复用）。

        前缀和缓存：offset_prefix_ref。行高变化（on_line_size_change）或行数
        变化（_reset_line_heights）时置 None 失效。滚动定位（_estimate_line_offset）
        与窗口可见范围反查（_visible_line_range）共用同一份，保证两者坐标一致——
        窗口化后「哪一行该被构建」与「滚动到第 N 行」必须用同一把尺子，
        否则视口边缘会出现空占位或抖动。
        """
        n = len(ctx.document.lines)
        prefix = ctx.offset_prefix_ref.current
        if prefix is None or len(prefix) != n + 1:
            # 前缀和构建已抽取到 _editor_helpers._build_offset_prefix（可单测）
            prefix = _build_offset_prefix([_estimate_line_height(j) for j in range(n)])
            ctx.offset_prefix_ref.current = prefix
        return prefix

    def _estimate_line_offset(li: int) -> float:
        """累加 0..li 行高，得到目标行顶部的 y 偏移（相对 ListView 内容起点）。

        比旧的 li × (目标行字号 × line_height + 4) 估算准确得多：
        - 各行按自身字号/块类型累加，而非统一用目标行字号
        - 已构建行用实测高度，消除代码块/长段落换行/表格的估算偏差
        """
        prefix = _offset_prefix()
        n = len(prefix) - 1
        if 0 <= li <= n:
            return prefix[li]
        return prefix[n] if n > 0 else 0.0

    def _visible_line_range(offset: float, viewport: float) -> tuple[int, int]:
        """由滚动偏移 + 视口高度反查可见行范围 [first, last]（含边界行）。

        用与滚动定位同一份前缀和，二分定位首/末可见行。
        供窗口化（request_line_window）判断「窗口是否还够用」——
        不够时按块外扩，够时立即返回（热路径，每次滚动都会调）。
        """
        prefix = _offset_prefix()
        n = len(prefix) - 1
        if n <= 0:
            return (0, 0)
        first = bisect.bisect_right(prefix, offset) - 1
        last = bisect.bisect_right(prefix, offset + max(0.0, viewport)) - 1
        first = max(0, min(first, n - 1))
        last = max(first, min(last, n - 1))
        return (first, last)

    async def _safe_scroll_to(
        li: int, to_top: bool = False, cursor_y_in_line: float = 0.0, top_offset: float = 0.0
    ):
        """异步滚动：Flet 的 scroll_to 是协程，需 await。

        Args:
            li: 目标行索引
            to_top: True=滚动到视口顶部（大纲跳转），False=仅在不可见时滚动（光标导航）
            cursor_y_in_line: 光标在行内的 Y 偏移（vline_idx * text_h），
                to_top=False 时用于 vline 级精确滚动（软换行：长行只滚到光标所在视觉行）
            top_offset: to_top=True 时目标行顶部离视口顶的像素距离（默认 0 = 贴顶）。
                用于「退出源码模式后把光标摆回屏幕上原来的相对位置」——偏移多少
                就少滚多少，行的屏幕位置与切换前一致。

        两步滚动（to_top=True 且目标行未构建时）：
        build_controls_on_demand 下视口外的行尚未构建，无实测高度缓存。
        第一步用估算 offset 滚动到目标附近，触发 ListView 构建目标行并经
        on_size_change 上报实测高度到 line_heights_ref；等待一帧后第二步
        用缓存中的实测高度重新累加 offset，精确滚到视口顶部。这样首次点击
        大纲项即可贴顶，无需第二次点击。缓存已命中时一步到位。
        """
        if ctx.list_view_ref.current is None:
            return
        # 窗口化（大文件）：目标行若在窗口外，先请求扩展——否则目标行根本不存在，
        # scroll_to 落点会偏、ensure_visible 也找不到行。请求幂等，窗口足够时零开销；
        # 外扩后 ListView 重挂载该段行，随后两步滚动（估算→实测精修）用更新后的
        # 实测高度重新累加，落点依旧精确。
        ctx.request_line_window(li)
        try:
            top_padding = ctx.content_padding_top
            if to_top:
                cache = ctx.line_heights_ref.current
                already_built = cache.get(li, 0.0) > 0
                est_y = _estimate_line_offset(li)
                target_scroll = max(0, est_y - top_padding - top_offset)
                if already_built:
                    # 缓存命中：目标行已构建，一步精确到位
                    await ctx.list_view_ref.current.scroll_to(target_scroll, duration=200)
                    return
                # 缓存未命中：第一步估算滚动，触发目标行动态构建
                await ctx.list_view_ref.current.scroll_to(target_scroll, duration=150)
                # 等待 Flutter layout 完成 + on_size_change 上报实测高度
                await asyncio.sleep(0.15)
                # 第二步：用缓存中的实测高度重新累加，精确贴顶
                precise_y = _estimate_line_offset(li)
                precise_scroll = max(0, precise_y - top_padding - top_offset)
                if abs(precise_scroll - target_scroll) > 4:
                    await ctx.list_view_ref.current.scroll_to(precise_scroll, duration=120)
            else:
                # vline 级精确滚动：用光标在行内的 Y 偏移定位到具体视觉行
                line_y = _estimate_line_offset(li)
                cursor_abs_y = line_y + cursor_y_in_line
                text_h = ctx.body_font_size * ctx.line_height  # 单视觉行高
                viewport = ctx.viewport_h_ref.current or 600
                cur = ctx.scroll_offset_ref.current
                if cursor_abs_y < cur + 40:
                    await ctx.list_view_ref.current.scroll_to(
                        max(0, cursor_abs_y - 40), duration=100
                    )
                elif cursor_abs_y + text_h > cur + viewport - 40:
                    await ctx.list_view_ref.current.scroll_to(
                        max(0, cursor_abs_y + text_h - viewport + 40), duration=100
                    )
        except (AttributeError, RuntimeError):
            pass  # 控件未挂载时 scroll_to 不可用；其余异常照常抛出

    def _ensure_visible(li: int, only_when_offscreen: bool = False):
        """确保光标所在视觉行可见（vline 级精确滚动）。

        计算光标在行内的 Y 偏移（vline_idx × text_h），传给 _safe_scroll_to
        实现软换行场景下的精确滚动：长行只滚到光标所在视觉行，而非整行顶部。

        only_when_offscreen=True：仅当目标行未构建时才滚动。用于常规点击编辑
        场景——用户点击的必然是可见行（已构建），跳过滚动避免文档上下滚动调整。
        用 line_heights 缓存判断行是否已构建（有实测高度），不依赖
        _estimate_line_offset 估算——文档含表格/公式/代码块时视口外行高度为
        估算值，累加产生累积误差，滚动条滚动后会误判已可见行为视口外触发滚动。
        键盘导航场景仍用默认 False，保留 40px 安全边距以保证光标有可视空间。
        """
        page = ui.context.page
        if page is None:
            return
        # 点击场景：用户点击的行必然已构建（可见才能点击），line_heights 缓存
        # 有实测高度 -> 跳过滚动。零误差判断，不受估算累积偏差影响。
        if only_when_offscreen and ctx.line_heights_ref.current.get(li, 0.0) > 0:
            return
        cursor_y_in_line = 0.0
        if 0 <= li < len(ctx.document.lines):
            off = ctx.cursor_base()
            info = ctx.cursor_vline_info(li, off)
            if info is not None:
                _, vline, _ = info
                base = block_text_size(
                    ctx.document.lines[li].block_type,
                    ctx.document.lines[li].level,
                    ctx.body_font_size,
                )
                cursor_y_in_line = vline.vline_idx * base * ctx.line_height
        _run_task_safe(page, _safe_scroll_to, li, cursor_y_in_line=cursor_y_in_line)

    def _hit_test_line_x(li: int, x: float) -> int:
        """跨行拖拽用：返回目标行 raw 偏移。"""
        if not (0 <= li < len(ctx.document.lines)):
            return 0
        from cs_text_editor.views.pixel_layout import hit_test_line_x

        line = ctx.document.lines[li]
        base = block_text_size(line.block_type, line.level, ctx.body_font_size)
        return hit_test_line_x(line, x, base)

    def _get_layout_cache():
        """惰性构建 LineLayoutCache：跨行拖拽精确命中。

        首次 pan 事件触发构建，行数变化时由 reset_line_heights 清空（置 None），
        下次 pan 事件重新构建。典型文档（数百行）单次构建约 10-30ms，可接受。

        `fence_height` 传 `_estimate_line_height`：围栏岛屿（代码块/表格/公式）的
        真实高度只有它知道（实测高度优先，未构建时按块类型估算）。少了这一项，
        缓存会把一个 200px 高的代码块当成一行文本 —— 鼠标落在代码块中部，反算出来
        却是块下面好几行的段落，于是"从段落后拖选跨过代码块"永远选不上代码块
        （真机实测：outward_sel 直接跳到下一个段落）。
        """
        if ctx.layout_cache_ref.current is None:
            from cs_text_editor.views.pixel_layout import LineLayoutCache

            ctx.layout_cache_ref.current = LineLayoutCache(
                ctx.document.lines,
                ctx.content_width,
                ctx.line_height,
                ctx.body_font_size,
                fence_height=_estimate_line_height,
                zero_height=lambda li: _is_compact_align_div(li) or _is_hidden_callout_body(li),
                paragraph_spacing=ctx.paragraph_spacing,
            )
        return ctx.layout_cache_ref.current

    def _hit_test_xy(anchor_li: int, x: float, y: float) -> tuple[int, int] | None:
        """跨行拖拽精确命中：从 anchor 行出发按行高逐行走位 + 仅目标行行内布局。

        anchor_li：拖拽起始行（pan 事件来源行的 line_idx）
        x/y：GestureDetector 局部坐标（相对 anchor_li 行内容左上角）

        为什么这样实现（性能根治，避免拖拽卡死）：
        - 旧实现首次 pan 就整册构建 LineLayoutCache（逐行 _line_visual_layout，
          3 千行 ~520ms），每次 pan_update 都慢；`_offset_prefix` 同样首次 O(N)
          逐行整形（3 千行 ~600ms）。
        - 拖拽手势的 y 是**相对 anchor 行**的：只需从 anchor 行向上/向下累加
          行高直到覆盖 y。可见行的高度多已由 on_size_change 实测缓存，typical
          只算几行；每次 pan_update 成本 O(跨过的行数 + 目标行长度)，与文档规模
          无关。
        - 缓存对象 `_get_layout_cache()` 仍惰性创建（测试/诊断契约），不触发
          全文构建。

        返回 (target_li, target_raw_off) | None（越界）
        """
        # 保留缓存对象（惰性缓存构造本身零成本，不做文本测量）
        _get_layout_cache()
        n_lines = len(ctx.document.lines)
        if not (0 <= anchor_li < n_lines):
            return None
        anchor_line = ctx.document.lines[anchor_li]
        anchor_pad_top, _anchor_pad_bottom, anchor_left_pad = _block_padding(anchor_line)
        anchor_pad_top += _padding_extra(anchor_li)[0]

        # 指针相对 anchor 行**块顶**的 Y 偏移（GestureDetector 局部 y 相对内容顶）
        rel_y = anchor_pad_top + y

        # ---- 逐行走位：相对 anchor 行块顶累加/回退 ----
        if rel_y < 0:
            li = anchor_li - 1
            while li >= 0:
                h = _estimate_line_height(li)
                rel_y += h
                if rel_y >= 0:
                    break
                li -= 1
            if li < 0:
                return (0, 0)
        else:
            li = anchor_li
            while True:
                h = _estimate_line_height(li)
                if rel_y < h:
                    break
                rel_y -= h
                if li >= n_lines - 1:
                    # 指针超出文档末尾：落到末行行尾 / 围栏行首
                    last_li = n_lines - 1
                    last_line = ctx.document.lines[last_li]
                    if _is_fence(last_line):
                        return (last_li, 0)
                    return (last_li, len(last_line.raw or ""))
                li += 1
        target_li = li
        line = ctx.document.lines[target_li]
        # 围栏岛屿：块内任意点都折算到该行行首（原子命中目标，理由见 pixel_layout）
        if _is_fence(line):
            return (target_li, 0)
        base = block_text_size(line.block_type, line.level, ctx.body_font_size)
        pad_top, _pad_bottom, left_pad = _block_padding(line)
        pad_top += _padding_extra(target_li)[0]
        text_h = base * ctx.line_height
        wrap_width = _line_wrap_width(line, ctx.content_width)
        visual_lines = _line_visual_layout(
            line,
            base,
            wrap_width,
            cursor_raw_offset=None,  # 浏览态：所有标记折叠
            line_height=ctx.line_height,
        )
        local_y = rel_y - pad_top
        if text_h <= 0 or len(visual_lines) <= 1:
            vline_idx = 0
        else:
            vline_idx = max(0, min(int(local_y // text_h), len(visual_lines) - 1))
        vline = visual_lines[vline_idx]
        local_x = x + anchor_left_pad - left_pad - vline.offset_x
        local_off = hit_test_line_x_raw(vline.offsets_x, local_x)
        return (target_li, vline.start_raw + local_off)

    def _page_vlines() -> int:
        """每页视觉行数：视口高度 / 单视觉行高（软换行按视觉行翻页）。"""
        viewport = ctx.viewport_h_ref.current or 600
        text_h = ctx.body_font_size * ctx.line_height
        return max(1, int(viewport / text_h))

    def page_up():
        if ctx.cursor_li is not None:
            ctx.move_vline(-1, _page_vlines())
        else:
            _run_task_safe(ui.context.page, _scroll_by_page, -1)

    def page_down():
        if ctx.cursor_li is not None:
            ctx.move_vline(1, _page_vlines())
        else:
            _run_task_safe(ui.context.page, _scroll_by_page, 1)

    async def _scroll_by_page(direction: int):
        if ctx.list_view_ref.current is None:
            return
        try:
            delta = direction * (ctx.viewport_h_ref.current or 600) * 0.9
            await ctx.list_view_ref.current.scroll_to(
                ctx.scroll_offset_ref.current + delta, duration=100
            )
        except (AttributeError, RuntimeError):
            pass  # 翻页滚动依赖已挂载的 ListView；其余异常照常抛出

    def jump_to(li: int, off: int | None = None):
        """跳转到指定行（可选精确 offset）。

        off=None 时退化为 off=0（大纲 / [toc] 等只要行号的调用方）；
        off=int 时跳到精确 raw 偏移（侧边栏搜索结果点击关键词位置）。
        围栏块（CODE/MATH/HR/TOC/TABLE）无法定位 offset，fallback 到浏览态。
        set_cursor 内部会钳制 off 到 [0, len(raw)]，越界安全。
        """
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if _is_fence(line):
            ctx.set_cursor_line(li)
            ctx.set_cursor_li(None)
        else:
            ctx.set_cursor(li, off if off is not None else 0)
        # 跳转目标行脉冲高亮：置 flash_li 触发重渲染，1.2s 后异步清回 -1 淡出
        ctx.set_flash_li(li)
        page = ui.context.page
        _run_task_safe(page, _safe_scroll_to, li, to_top=True)

        async def _clear_flash():
            await asyncio.sleep(1.2)
            ctx.set_flash_li(-1)

        _run_task_safe(page, _clear_flash)

    async def _scroll_line_centered(li: int):
        """把第 li 行平滑滚动到视口中部（搜索匹配跳转专用）。

        目标 scroll = est_y - (viewport - line_h) / 2。缓存未命中时先估算滚动
        触发构建，sleep 后用实测高度精修（参考 _safe_scroll_to 的两步骨架）。
        """
        lv = ctx.list_view_ref.current
        if lv is None:
            return
        # 窗口化（大文件）：搜索跳转目标行可能远在窗口外，先请求物化该行
        ctx.request_line_window(li)
        try:
            viewport = ctx.viewport_h_ref.current or 600
            cache = ctx.line_heights_ref.current
            built = cache.get(li, 0.0) > 0
            est_y = _estimate_line_offset(li)
            est_h = _estimate_line_height(li) or ctx.body_font_size * ctx.line_height
            target = max(0.0, est_y - (viewport - est_h) / 2.0)
            if built:
                await lv.scroll_to(target, duration=250)
                return
            await lv.scroll_to(target, duration=150)
            await asyncio.sleep(0.15)
            precise_y = _estimate_line_offset(li)
            precise_h = _estimate_line_height(li) or ctx.body_font_size * ctx.line_height
            precise = max(0.0, precise_y - (viewport - precise_h) / 2.0)
            if abs(precise - target) > 4:
                await lv.scroll_to(precise, duration=250)
        except (AttributeError, RuntimeError):
            pass  # 平滑滚动在控件未挂载时可能失败；其余异常照常抛出

    def reveal_match(li: int, off: int | None = None):
        """文档内搜索跳转：把匹配行滚动到视口中部（平滑），并置光标于 raw 偏移。

        区别于 jump_to（贴顶 + 淡蓝脉冲）：不抢当前匹配的橙黄高亮，只做
        光标定位 + 视口中部滚动。围栏块（无行内 offset 语义）退化为行级浏览态。
        """
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if _is_fence(line):
            ctx.set_cursor_line(li)
            ctx.set_cursor_li(None)
        else:
            ctx.set_cursor(li, off if off is not None else 0)
        page = ui.context.page
        _run_task_safe(page, _scroll_line_centered, li)

    def _get_cursor_row_col() -> tuple[int, int]:
        if ctx.cursor_li is not None and 0 <= ctx.cursor_li < len(ctx.document.lines):
            return (ctx.cursor_li + 1, ctx.cursor_off + 1)
        return (ctx.cursor_line + 1, 1)

    def _build_highlight_map() -> dict[int, tuple[int, int]]:
        # 纯计算已抽取到 _editor_helpers（接收 lines + outward_sel 参数）
        return _build_highlight_map_impl(ctx.document.lines, ctx.outward_sel)

    def _reset_line_heights():
        ctx.line_heights_ref.current = {}
        ctx.layout_cache_ref.current = None
        ctx.offset_prefix_ref.current = None  # 失效前缀和缓存

    return {
        "on_scroll": _on_scroll,
        "get_scroll_state": _get_scroll_state,
        "get_top_line": _get_top_line,
        "scroll_to_offset": _scroll_to_offset,
        "on_content_resize": _on_content_resize,
        "on_line_size_change": on_line_size_change,
        "estimate_line_height": _estimate_line_height,
        "estimate_line_offset": _estimate_line_offset,
        "safe_scroll_to": _safe_scroll_to,
        "ensure_visible": _ensure_visible,
        "jump_to": jump_to,
        "reveal_match": reveal_match,
        "hit_test_line_x": _hit_test_line_x,
        "get_layout_cache": _get_layout_cache,
        "hit_test_xy": _hit_test_xy,
        "page_vlines": _page_vlines,
        "page_up": page_up,
        "page_down": page_down,
        "scroll_by_page": _scroll_by_page,
        "reset_line_heights": _reset_line_heights,
        "get_cursor_row_col": _get_cursor_row_col,
        "build_highlight_map": _build_highlight_map,
    }
