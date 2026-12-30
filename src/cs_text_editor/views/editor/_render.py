"""行视图列表渲染工厂（从 views/editor.py 抽取）。

构造 line_controls 列表：
- diff 间隙（首行前对齐 + 每行后对齐）
- 表格合并（连续 TABLE 行合并为单个 TableView）
- 普通行 LineView（含光标层 / 行内格式 / 围栏岛屿 / diff 标记）
- 窗口外行的**单个**高度占位容器（大文件首屏优化，见 `window` 参数）

参数：
- ctx：EditorContext（读取 document / cursor_* / theme_mode / diff_* 等）
- stable_cbs：LineView 共享回调稳定包装器（s_on_tap / s_on_pan_* 等）
- table_stable：TableView 回调稳定包装器
- toc_entries：大纲条目（use_memo 稳定化）
- highlight_map：向外选区高亮映射（use_memo 稳定化）
- window：(lo, hi) 行窗口上界；None / 覆盖全文档时不窗口化

依赖项：
- models（BlockType）
- views.line_view（LineView）
- views.table_view（TableView）
- views.editor._helpers（_build_diff_gap）

窗口化设计（大文件打开速度 + 编辑响应速度）：
`ft.ListView.build_controls_on_demand` 只让 **Flutter 客户端**懒建 widget，
Python 侧 `controls` 列表里的控件对象仍是全量构造的——实测 3 千行文档构造
控件树约 2.4s，其中 95% 花在 flet 的 `_configure_dataclass`（每个新增控件
都要遍历其 dataclass 字段子树）。真正省时间只能**不构造**视口外的行。

窗口化只构造 `[lo, hi)` 内的行；未构建区域的高度由 `line_padding()` 交给
**ListView 的 padding** 表示（一个常量，零个额外列表项）。

为什么是 padding 而不是「占位控件」——两条真机实测证据（160 行窗口 + 区外
44640px，文档总高 49440px）：

| 未构建区的表示方式             | Flutter 上报的 maxScrollExtent | 评价 |
|--------------------------------|-------------------------------|------|
| 1 个高 44640px 的占位容器      | 4385（真值 48994）            | 外推够不到它，文档后段滚不到 |
| 每行 1 个占位（1395 个项）     | 46205 → 滚动后收敛 48995      | 正确，但项数 = 行数 |
| **ListView 底部 padding**      | **48995**                     | **精确，且项数 = 窗口行数** |

原因：`build_controls_on_demand` 下 `maxScrollExtent` 由 Flutter
`SliverChildBuilderDelegate._extrapolateMaxScrollOffset` 外推得到，
公式为 `leading + (已布局项总高 / 已布局项数) × 剩余项数`——**Flutter 只认
"真正布局过"的那些项的高度**。占位容器是列表项，落在布局窗口之外就永远
不被计入；而 padding 是常量，Flutter 无需布局即知高度、直接计入总高。

代价与收益：窗口行的总高仍走同一条外推（平均高 × 项数），但样本是真实行、
误差只作用在"窗口那几屏"上（实测 <1% 文档总高，且随窗口增长自行收敛）；
换来的是**列表项数 = 窗口行数**，即 flet 控件树 diff 的成本与文档总行数解耦
（实测 1555 行文档：项数从 1555 降到 160，单次重渲染 19.7ms → 3.4ms）。

窗口上界单调外扩（见 `__init__.py` 的 `request_line_window`），
已构建区域只增不减 → 视口上方永远是真实行，不出现估算误差导致的跳动。

依赖项：
- models（BlockType）
- views.line_view（LineView）
- views.table_view（TableView）
- views.editor._helpers（_build_diff_gap）
"""

from collections.abc import Callable
from typing import Any

from cs_text_editor.callout import collapse_view
from cs_text_editor.models.document import BlockType
from cs_text_editor.parser.block import apply_callout_context, apply_text_align_context
from cs_text_editor.parser.options import (
    extensions_from_settings,
    extensions_signature,
)
from cs_text_editor.services.frontmatter import presets_from_settings
from cs_text_editor.utils.date_syntax import (
    date_highlight_from_settings,
    date_highlight_signature,
)
from cs_text_editor.utils.paragraph_spacing import block_padding_extra
from cs_text_editor.views import _align_div
from cs_text_editor.views._block_frame import line_key
from cs_text_editor.views._editor_helpers import _outward_eol_selected
from cs_text_editor.views.editor._helpers import _build_diff_gap
from cs_text_editor.views.line_view import LineView
from cs_text_editor.views.table_view import TableView


def code_enter_props(
    state: tuple[int, int, int] | None, li: int
) -> tuple[int, int | None]:
    """本行该拿到的「进入代码块编辑态」请求：(序号, 初始偏移)。

    规则两条，都直接对应一个真机上会复现的缺陷：

    1. **只有目标行拿到非 0 序号**，其余行恒为 `(0, None)`。`LineView` 是
       `ft.memo` 的，序号是它的 prop：给无关行也塞非 0 值会逐行击穿 memo，
       一次方向键就重渲染整个代码块（高亮 span 全部重建）。
    2. **请求已作废（`state is None`）时必须恒为 `(0, None)`**。这是"重建的行不得
       幽灵进入编辑态"的最后一道闸：编辑器只物化视口附近的行，滚出视口的行其控件
       会被卸载；只要请求还挂在 state 上，滚回来重建的行就会拿同一个序号**再消费
       一次** —— 用户视角是"我什么都没点，它自己开始编辑了"。父层在兑现后立即把
       请求置 `None`（`views/editor/__init__.py::_code_enter_after_consumed`），
       本节把 `None` 翻译成"没有请求"，两道一起才成立。

    抽成模块级纯函数是为了可测：这两条都只在渲染期成立，纯函数 + 单测比
    "渲染整棵编辑器再断言控件属性"直接得多。
    """
    if state is not None and state[0] == li:
        return state[1], state[2]
    return 0, None


def _snap_window(
    lines: list, lo: int, hi: int
) -> tuple[int, int]:
    """把窗口边界对齐到表格块边界：连续 TABLE 行必须整体落在窗口内。

    表格是「连续 TABLE 行合并为单个 TableView」渲染的，窗口若切在表格中间，
    会渲染出只有后半截的表格。上界向后扩、下界向前扩，各自吃掉整个 TABLE 连续段。
    """
    n = len(lines)
    while lo > 0 and lines[lo].block_type == BlockType.TABLE and (
        lines[lo - 1].block_type == BlockType.TABLE
    ):
        lo -= 1
    while hi < n and lines[hi].block_type == BlockType.TABLE:
        hi += 1
    return lo, hi


def resolve_window(document, window: tuple[int, int] | None) -> tuple[int, int]:
    """把请求的窗口 (lo, hi) 归一化为最终生效的行区间（含表格边界对齐）。

    `build_line_controls` 与 `line_padding` 必须用**同一个**归一化结果，
    否则留白高度会与实际构建的行区间错位（表格行被重复或漏算高度）。
    """
    n = len(document.lines)
    if window is None:
        return 0, n
    lo = max(0, min(window[0], n))
    hi = max(lo, min(window[1], n))
    return _snap_window(document.lines, lo, hi)


def line_padding(ctx, window: tuple[int, int] | None) -> tuple[float, float]:
    """窗口化时未构建区的 (上, 下) 高度留白，供 ListView 的 padding 使用。

    高度取行偏移前缀和（与 `_scroll.py` 的滚动定位同一把尺子），故
    「窗口行真实总高 + 留白 == 文档总高」恒成立：滚动条长度、跳转落点、
    列表项位置三者一致，不会因估算误差漂移。

    padding 是**常量**：Flutter 无需布局即知这部分高度，直接计入
    `maxScrollExtent`（而占位控件是列表项，落在布局窗口外就永远不被计入 →
    实测 1555 行文档 max 只有 4793，后 90% 滚不到。见模块 docstring）。
    """
    lo, hi = resolve_window(ctx.document, window)
    top = ctx.estimate_line_offset(lo) if lo > 0 else 0.0
    bottom = 0.0
    if hi < len(ctx.document.lines):
        bottom = ctx.estimate_line_offset(len(ctx.document.lines)) - ctx.estimate_line_offset(hi)
    return max(0.0, top), max(0.0, bottom)


def window_extent(ctx, window: tuple[int, int] | None) -> float:
    """**已构建窗口**的总高（与 `line_padding` 同一把尺子）。

    用来给 ListView 设 `cache_extent`：让 Flutter 把窗口里每一项都布局出来。
    见 `editor/__init__.py` 的 `cache_extent` 说明——不这么做的话滚动条长度
    由外推决定，会随窗口外扩与视口移动而变。
    """
    lo, hi = resolve_window(ctx.document, window)
    return max(0.0, ctx.estimate_line_offset(hi) - ctx.estimate_line_offset(lo))


def build_line_controls(
    ctx,
    stable_cbs: dict[str, Callable],
    table_stable: dict[str, Callable],
    toc_entries: list[Any],
    highlight_map: dict[int, tuple[int, int]],
    window: tuple[int, int] | None = None,
) -> list:
    """构造行视图控件列表。

    遍历 document.lines，表格连续行合并为 TableView，其余行构造 LineView。
    diff_gaps 在首行前与每行后插入等高间隙容器，保持左右视觉行对齐。

    window=(lo, hi) 时只构造 [lo, hi) 内的行（表格边界对齐后）；未构建区域的
    高度由调用方用 `line_padding()` 写进 ListView 的 padding——**不产生任何列表项**，
    列表项数恒等于窗口行数（见模块 docstring：项数决定 flet 控件树 diff 成本）。
    window=None 或覆盖全文档时退化为全量构造，与窗口化前的行为逐字一致。
    """
    c = ctx.c
    document = ctx.document
    cursor_li = ctx.cursor_li
    cursor_off = ctx.cursor_off
    cursor_ref = ctx.cursor_ref
    nav_seq = ctx.nav_seq
    cursor_field_ref = ctx.cursor_field_ref
    cursor_field_value = ctx.cursor_field_value
    input_session_ref = ctx.input_session_ref
    content_width = ctx.content_width
    line_height = ctx.line_height
    paragraph_spacing = ctx.paragraph_spacing
    flash_li = ctx.flash_li
    math_focus_li = ctx.math_focus_li
    math_field_ref = ctx.math_field_ref
    clipboard_ref = ctx.clipboard_ref
    shift_pressed_ref = ctx.shift_pressed_ref
    ctrl_pressed_ref = ctx.ctrl_pressed_ref
    alt_pressed_ref = ctx.alt_pressed_ref
    secondary_cursors = ctx.secondary_cursors
    selected_image = ctx.selected_image
    theme_mode = ctx.theme_mode
    cursor_line = ctx.cursor_line
    table_focus_li = ctx.table_focus_li
    table_nav_ref = ctx.table_nav_ref
    diff_marks = ctx.diff_marks
    diff_gaps = ctx.diff_gaps
    # 代码块行级 diff（纯文本文档）：整篇一个逻辑行，差异落在代码行而不是块上
    code_diff_marks = ctx.code_diff_marks
    code_diff_gaps = ctx.code_diff_gaps
    code_diff_ranges = ctx.code_diff_ranges
    diff_side = ctx.diff_side
    outward_sel = ctx.outward_sel
    # 行控件复用（props 全等的行直接复用上一版对象，见 views/_row_cache.py）
    row_cache = ctx.line_rows
    # 文档头预置值：frontmatter 属性卡的类型/标签/系列多选选项（一份供所有行）
    frontmatter_presets = presets_from_settings(ctx.settings)
    # 前置元数据属性卡默认收起（settings.frontmatter_collapsed，缺省开启）
    frontmatter_collapsed = bool(ctx.settings.get("frontmatter_collapsed", True))
    # 扩展语法失效签名（上标/下标/文本对齐开关）：作为 LineView/TableView 的 memo 触发 prop
    _ext_obj = extensions_from_settings(ctx.settings)
    extensions_sig = extensions_signature(_ext_obj)
    # 日期底色失效签名（日期 / 日期时间开关）：同样作为行视图 / 表格的 memo 触发 prop
    date_highlight_sig = date_highlight_signature(
        date_highlight_from_settings(ctx.settings)
    )
    # 块级文本对齐容器上下文：编辑任何行（尤其标签行）后整篇重算，内容行的
    # 生效对齐写入 line.text_align / 标签行写入 block_type / align_* 字段。
    apply_text_align_context(document.lines, extensions=_ext_obj)
    apply_callout_context(document.lines, extensions=_ext_obj)
    # 块级文本对齐容器标签行（渲染态收起判定）：收起的行不产生行控件（不占行），
    # 对齐提示由块首内容行左侧对齐槽的轻量图标承担（见 views/_align_div）。
    # diff 对比视图判定：对比编辑器总是传入 diff_marks / diff_gaps 字典（可能为空）
    # 或 diff_side；普通编辑器两者为 None。对比视图里对齐标签行不收起（保持左右
    # 两侧逐行对齐与差异底色可见）。
    _in_diff_view = diff_marks is not None or diff_gaps is not None or bool(diff_side)
    _secondary_lines = [sc[0] for sc in (secondary_cursors or [])]

    def _compact_align_div_at(li: int) -> bool:
        if not (0 <= li < len(document.lines)):
            return False
        ln = document.lines[li]
        if ln.block_type != BlockType.ALIGN_DIV:
            return False
        return _align_div.is_compact_div(
            ln,
            is_active=(cursor_li == li),
            partner_active=(getattr(ln, "align_partner", -1) == cursor_li),
            diff_mark=(diff_marks or {}).get(li),
            search_hits=(ctx.search_hits or {}).get(li),
            has_secondary_cursor=(li in _secondary_lines),
            in_diff_view=_in_diff_view,
        )

    def _zero_height_at(li: int) -> bool:
        """该行渲染态是否不占行（收起的对齐标签行 / 收起的提示卡正文行）。

        段间距的「同一块 / 相邻块」判定按**可见**行做：不占行的行不参与，
        否则同一张卡片会被不可见的正文行误判成跨块（卡片底部少半截留白）。
        """
        return li in _hidden_callout_bodies or _compact_align_div_at(li)

    # 提示卡（GitHub callout）收起视图：收起的标题行下标集合 + 被隐藏的正文行集合。
    # 单一判据出口（callout.collapse_view）：滚动估算 / 布局缓存 / 高度失效签名共用。
    callout_collapsed_headers, callout_hidden_bodies = collapse_view(
        document.lines,
        cursor_li=cursor_li,
        flips=getattr(ctx, "callout_flips", None),
        search_hits=ctx.search_hits,
        in_diff_view=_in_diff_view,
    )
    _hidden_callout_bodies = set(callout_hidden_bodies)
    _collapsed_callout_headers = set(callout_collapsed_headers)

    win_lo, win_hi = resolve_window(document, window)

    line_controls: list = []

    # 窗口上方的未构建区：高度由调用方以 ListView padding.top 表示（不留列表项）

    # diff 间隙：首行之前的对齐间隙（对侧在开头有额外行时）
    if diff_gaps and win_lo == 0:
        _pre_gaps = diff_gaps.get(-1)
        if _pre_gaps:
            for _gh in _pre_gaps:
                line_controls.append(_build_diff_gap(_gh, c))

    i = win_lo
    while i < win_hi:
        line = document.lines[i]
        is_act = cursor_li == i and cursor_li is not None
        # diff 行级标记：从 diff_marks 字典取当前行标记（None=普通行）
        _diff_mark = diff_marks.get(i) if diff_marks else None
        if _compact_align_div_at(i):
            # 收起的对齐容器标签行（渲染态不占行）：不产生列表项；对齐提示由对齐块
            # 首条内容行左侧对齐槽里的轻量图标承担（下方 LineView 的 align_mark）。
            i += 1
            continue
        if i in _hidden_callout_bodies:
            # 收起的提示卡正文行：渲染态不显示（卡片刻意为阅读状态，文件内容保持原样）。
            # 高度估算 / 布局缓存同口径记 0；光标进入正文行时自动展开（见 collapse_view）。
            i += 1
            continue
        if line.block_type == BlockType.TABLE:
            table_start = i
            while (
                i + 1 < len(document.lines)
                and document.lines[i + 1].block_type == BlockType.TABLE
            ):
                i += 1
            table_end = i
            line_controls.append(
                TableView(
                    # key 同样按**行身份**（首行 uid）：上方插入一行时表格不该被
                    # 当成"新控件"重挂载——那会丢掉正在编辑的单元格与滚动位置。
                    key=f"table-{document.lines[table_start].uid}",
                    lines=document.lines,
                    line_idx=table_start,
                    content_width=content_width,
                    clipboard_ref=clipboard_ref,
                    on_change_cell=table_stable["on_change_cell"],
                    on_table_op=table_stable["on_table_op"],
                    on_table_focus=table_stable["on_table_focus"],
                    on_table_blur=table_stable["on_table_blur"],
                    table_nav_ref=table_nav_ref,
                    is_current_line=table_start <= cursor_line <= table_end,
                    # 表格创建后自动聚焦首格（set_block(TABLE) 设置 table_focus_li）
                    auto_focus_li=table_focus_li,
                    # 版本号触发 prop：lines 列表与首行 raw 长度变化时触发 memo 刷新
                    lines_version=len(document.lines),
                    first_line_raw_version=(
                        len(document.lines[table_start].raw)
                        if 0 <= table_start < len(document.lines) else 0
                    ),
                    # 主题失效 prop：切换主题时让 ft.memo 失效，重新取色
                    theme_mode=theme_mode,
                    extensions_sig=extensions_sig,
                    date_highlight_sig=date_highlight_sig,
                    # 单元格内超链接 Ctrl+左键打开 / 普通左键进编辑：与行内链接
                    # 同一套 Ctrl 判定（views._line_helpers.ctrl_held）
                    ctrl_pressed_ref=ctrl_pressed_ref,
                )
            )
        else:
            _row_kwargs = {
                # key 用**行身份**而不是行号（见 _block_frame.line_key）：插入点
                # 下方的行与自己的上一版一一配对，prop 全等 → 控件直接复用。
                "key": line_key(line),
                "line": line,
                "line_index": ctx.line_index,
                "cursor_off": cursor_off if is_act else None,
                "cursor_ref": cursor_ref if is_act else None,
                "nav_seq": nav_seq if is_act else 0,
                "wrap_sel_seq": ctx.wrap_sel_seq if is_act else 0,
                "field_ref": cursor_field_ref if is_act else None,
                "input_session_ref": input_session_ref if is_act else None,
                "cursor_value": cursor_field_value if is_act else "",
                "content_width": content_width,
                # 软换行总开关：代码块浏览态据此折行 / 横向滚动（段落走 content_width）
                "word_wrap": ctx.word_wrap,
                "line_height": line_height,
                # 段间距：本行额外增加的 (上, 下) 内边距（px），加在段落块之间
                # （块内 / 空行 / 表格不加）。默认 (0.0, 0.0) → 与改前逐像素一致。
                # 口径唯一真相：utils/paragraph_spacing.py（命中 / 滚动估算同源）。
                "pad_extra": block_padding_extra(
                    document.lines,
                    i,
                    paragraph_spacing,
                    ctx.body_font_size,
                    line_height,
                    _zero_height_at,
                ),
                "body_font_size": ctx.body_font_size,
                "is_current_line": is_act,
                "is_flash": flash_li == i,
                # 代码块"外部请求进入编辑态"：只有目标行拿到非 0 序号 / 非 None 偏移，
                # 其余行恒为 0/None（理由与两条闸门见 `code_enter_props`）。
                "code_enter_seq": code_enter_props(ctx.code_enter_state, i)[0],
                "code_enter_off": code_enter_props(ctx.code_enter_state, i)[1],
                # 版本号触发 prop：reparse_line 就地修改 line 对象不替换引用，
                # ft.memo 浅比较 line 引用未变会误判未刷新。用 raw 内容哈希 + 段数
                # 两个值变化触发 memo 检测（等长改写也能刷新）。
                "line_raw_version": hash(line.raw) if line.raw else 0,
                "line_seg_count": len(line.segments),
                # 块形态签名：等长等段数转换（如 `> # a` ↔ `> - a`）只改块类型 /
                # 级别 / 任务 / 提示卡语义，靠这个 prop 让 LineView memo 失效。
                "line_block_sig": (
                    f"{line.block_type}|{line.level}|{int(line.task)}|"
                    f"{int(line.checked)}|{line.callout_role}|{line.callout_kind}|"
                    f"{line.callout_title}|{int(line.callout_fold)}|"
                    f"{int(line.callout_last)}"
                ),
                # 主题失效 prop：切换主题时让 ft.memo 失效，重新取色
                "theme_mode": theme_mode,
                # 扩展语法失效 prop：切换上标/下标开关时重渲染（内部不读取）
                "extensions_sig": extensions_sig,
                # 日期底色失效 prop：切换日期 / 日期时间底色开关时重渲染（内部不读取）
                "date_highlight_sig": date_highlight_sig,
                # 块级文本对齐上下文签名（内容行生效对齐 / 标签行角色）：上下文变化时让 memo 失效
                "align_sig": (
                    f"{line.text_align}|{line.align_role}|{line.align_kind}|"
                    f"{line.align_empty}|{line.align_partner}"
                ),
                # 配对标签行被激活（光标在容器另一条标签行上）→ 本行也展开显示源码，
                # 容器语法成对完整可见（line_view 防御分支 / 渲染判定用）。
                "align_partner_current": (
                    getattr(line, "align_partner", -1) == cursor_li
                ),
                # 左侧对齐槽内的对齐图标类型（对齐块首行 = 紧邻的开头标签行声明的
                # 对齐方式；其余为 ""）：图标只在槽顶显示，点击激活该开头标签行。
                "align_mark": _align_div.gutter_mark_kind(
                    document.lines,
                    i,
                    cursor_li=cursor_li,
                    diff_marks=diff_marks,
                    search_hits=ctx.search_hits,
                    secondary_cursor_lines=_secondary_lines,
                    in_diff_view=_in_diff_view,
                ),
                # 提示卡：仅收起态的标题行拿到 True（其余行恒 False，不击穿 memo）
                "callout_collapsed": (
                    i in _collapsed_callout_headers
                    if getattr(line, "callout_role", "") == "header"
                    else False
                ),
                "on_callout_toggle": stable_cbs["on_callout_toggle"],
                "on_cursor_change": ctx.handle_char_input if is_act else None,
                "on_cursor_submit": ctx.on_submit if is_act else None,
                "on_cursor_focus": ctx.on_cursor_focus if is_act else None,
                "on_cursor_blur": ctx.on_blur if is_act else None,
                "on_tap": stable_cbs["on_tap"],
                "on_pan_start": stable_cbs["on_pan_start"],
                "on_pan_update": stable_cbs["on_pan_update"],
                # 拖选结束（松手 / 取消）：选区完成信号（选区悬浮工具条据此弹出）
                "on_pan_end": stable_cbs["on_pan_end"],
                "on_toggle_task": stable_cbs["on_toggle_task"],
                "on_change_code": stable_cbs["on_change_code"],
                "on_code_focus": stable_cbs["on_code_focus"],
                "on_code_blur": stable_cbs["on_code_blur"],
                "on_code_selection": stable_cbs["on_code_selection"],
                # 代码块兑现"进入编辑"请求后的回报：父层据此作废那条一次性待办
                "code_enter_consumed": stable_cbs["code_enter_consumed"],
                "on_change_lang": stable_cbs["on_change_lang"],
                # 块级公式：浏览态 ft.Markdown 渲染 LaTeX，点击进入编辑态 TextField
                "is_math_editing": (math_focus_li == i),
                "on_change_math": stable_cbs["on_change_math"],
                "on_math_focus": stable_cbs["on_math_focus"],
                "on_math_blur": stable_cbs["on_math_blur"],
                "math_field_ref": math_field_ref,
                "clipboard_ref": clipboard_ref,
                # [toc] 卡片条目只给目录行：它是 `(行号, 级别, 标题)` 的列表，
                # 上方插入一行就会整体挪位（列表内容变），塞给每一行等于让
                # 整屏行每次都失效。其余行拿 None，memo 才有得命中。
                "toc_entries": (
                    toc_entries if line.block_type == BlockType.TOC else None
                ),
                "on_jump_to": stable_cbs["on_jump_to"],
                "on_line_size_change": stable_cbs["on_line_size_change"],
                "outward_range": highlight_map.get(i),
                "outward_eol_selected": _outward_eol_selected(i, outward_sel),
                "on_extend_outward": stable_cbs["on_extend_outward"],
                "on_clear_outward": stable_cbs["on_clear_outward"],
                "shift_pressed_ref": shift_pressed_ref,
                "ctrl_pressed_ref": ctrl_pressed_ref,
                "alt_pressed_ref": alt_pressed_ref,
                "on_hit_test_x": stable_cbs["on_hit_test_x"],
                "on_hit_test_xy": stable_cbs["on_hit_test_xy"],
                "on_double_tap": stable_cbs["on_double_tap"],
                # 多光标：本行的副光标列表（li==i 的子集），用于渲染副光标标记
                "secondary_cursors": [
                    sc for sc in secondary_cursors if sc[0] == i
                ] if secondary_cursors else [],
                # 版本号：强制 ft.memo 在副光标内容变化时刷新所有行
                "secondary_cursors_version": ctx.secondary_cursors_version,
                "on_image_action": stable_cbs["on_image_action"],
                # 图片交互：仅被选中的那一行拿到段下标（其余行恒 -1，不击穿 memo）
                "image_selected_seg": (
                    selected_image[1]
                    if selected_image is not None and selected_image[0] == line.uid
                    else -1
                ),
                "on_image_select": stable_cbs["on_image_select"],
                "on_image_edit": stable_cbs["on_image_edit"],
                "on_image_zoom": stable_cbs["on_image_zoom"],
                "on_image_resize": stable_cbs["on_image_resize"],
                "file_path": ctx.file_path,
                "frontmatter_presets": frontmatter_presets,
                "frontmatter_collapsed": frontmatter_collapsed,
                "diff_mark": _diff_mark,
                # 文档内搜索（浮层）：本行命中 [(s, e, is_current)]（无则 None）
                "search_hits": ctx.search_hits.get(i),
                "search_hits_version": ctx.search_hits_version,
                # 纯文本文档：整篇一个代码块（代码块据此调整交互与编辑路径）
                "plain_document": bool(getattr(document, "plain", False)),
                # 代码块行级 diff：纯文本文档的差异高亮在这里（块级 diff_mark 为空）
                "code_diff_marks": code_diff_marks,
                "code_diff_gaps": code_diff_gaps,
                "code_diff_ranges": code_diff_ranges,
                "diff_side": diff_side,
            }
            line_controls.append(
                row_cache.get(
                    line.uid,
                    _row_kwargs,
                    lambda kw=_row_kwargs: LineView(**kw),
                )
            )
        i += 1
        # diff 间隙：在当前行后插入对齐间隙容器（另一侧有但本侧没有的行）
        if diff_gaps:
            _gaps = diff_gaps.get(i - 1)
            if _gaps:
                for _gh in _gaps:
                    line_controls.append(_build_diff_gap(_gh, c))

    # 窗口下方的未构建区：高度由调用方以 ListView padding.bottom 表示。
    # 不用占位控件：占位是列表项，落在 Flutter 布局窗口之外就不被计入
    # maxScrollExtent（见模块 docstring 的实测表），且会让 diff 成本 = O(总行数)。
    #
    # 收尾：淘汰本轮没用到的行（滚出窗口 / 已删除），缓存规模恒等于窗口行数。
    row_cache.keep()
    return line_controls
