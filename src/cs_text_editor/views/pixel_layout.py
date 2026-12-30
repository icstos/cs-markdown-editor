"""光标像素布局：行级 Y 累加 + 行内 X 累加 + 命中测试（2D 软换行）。

为 Stack 双层架构提供像素坐标计算：
- LineLayoutCache 缓存整文档每行的 Y 坐标和视觉行列表（支持软换行）
- cursor_px(li, off) 返回光标在 Stack 坐标系内的 (x, y, height)，
  y = vline_idx * text_height（非零，2D 定位）
- hit_test(x, y) 将点击坐标反算为 (li, raw_offset)：Y 二分定逻辑行 →
  vline_idx 定视觉行 → 行内 X 命中

行高模型（变量高度）：height = num_vlines * text_height + pad_top + pad_bottom；
text_height = block_text_size * line_height（单视觉行高）。
pad_top / pad_bottom = `_block_padding` + 段间距额外留白（settings.paragraph_spacing，
段落块之间上下各半；默认 0.0 与原行为逐像素一致。口径唯一真相：
utils/paragraph_spacing.py）。
普通行 padding 2+2（与 _wrap_block 的 top=2/bottom=2 一致）。

软换行：_line_visual_layout 复用 _line_raw_offsets_x（1D，含标记折叠/kerning/
逐段字体），再调用 _wrap_offsets_into_visual_lines 按 wrap_width 切成 N 个
VisualLine。渲染层与光标测量共用同一换行函数，换行点天然一致。
围栏岛屿（CODE/MATH/HR/TOC/TABLE）不参与换行，占位单 vline。

行内 X：逐段用 measure_text_offsets（cluster 级整形，与渲染层读同一份字体数据）
累加。光标不在段内时标记折叠（零宽度），仅 display_text 内容占像素宽度；
光标在段内时标记变灰可见并占宽度。

依赖项：
- models：BlockType / Line / SegType / Segment
- styles：FONT_MAIN / FONT_MONO / FONT_BOLD / block_text_size / block_weight /
  sup_sub_font_size
- utils.segment_helpers：MONO_SEGTYPES / PREFIX_SEGTYPES / display_text /
  split_seg_for_display（段类型常量与显示拆分）
- utils.text_layout：measure_text_offsets（cluster 级光标偏移）/ measure_text_width（文本像素宽度）
"""

from collections.abc import Callable
from dataclasses import dataclass

import ui

from cs_text_editor.callout import (
    CALLOUT_INDENT,
    CALLOUT_PAD_RIGHT,
    callout_total_padding,
)
from cs_text_editor.models.document import BlockType, Line, Segment, SegType
from cs_text_editor.styles import (
    FONT_BOLD,
    FONT_MAIN,
    FONT_MONO,
    QUOTE_BAR_WIDTH,
    Spacing,
    block_text_size,
    block_weight,
    inline_mono_font_size,
    sup_sub_font_size,
)
from cs_text_editor.utils.paragraph_spacing import block_padding_extra
from cs_text_editor.utils.segment_helpers import (
    FENCE_BLOCK_TYPES,
    LIST_INDENT_PX,
    MONO_SEGTYPES,
    PREFIX_SEGTYPES,
    align_gutter,
    align_segments_to_raw,
    display_text,
    line_alignment,
    list_indent_px,
    outer_whitespace_padding,
    split_seg_for_display,
)
from cs_text_editor.utils.text_layout import _CJK_RE, measure_text_offsets, measure_text_width

# 普通行垂直 padding（_wrap_block 的 top=2, bottom=2）
_PAD_V = 2.0
# 列表每级缩进（唯一真相：utils.segment_helpers.LIST_INDENT_PX）
_LIST_INDENT = LIST_INDENT_PX
# 引用每层占位：左侧 padding(Spacing.XL=12) + 强调条边框(QUOTE_BAR_WIDTH=3)。
# 与 _quote_wrappers 每层实际消耗的水平宽度一致（边框画在 padding 之外，也占布局宽）。
_QUOTE_INDENT = Spacing.XL + QUOTE_BAR_WIDTH
# 任务列表复选框列宽（rendered_line 任务行 Checkbox 容器显式 width 同此值）
TASK_CHECKBOX_W = 32
# 任务列表文本区左内缩 = 复选框列 + 列后间距（Row spacing=Spacing.SM）
TASK_GUTTER = TASK_CHECKBOX_W + Spacing.SM


@dataclass(slots=True)
class VisualLine:
    """一行逻辑行被 wrap_width 切出的单个视觉行。"""

    vline_idx: int  # 0-based，逻辑行内序号
    start_raw: int  # 起始 raw 偏移（含）；vline[k].end_raw == vline[k+1].start_raw
    end_raw: int  # 结束 raw 偏移（含）
    offsets_x: list[float]  # 行内 X，len = end_raw-start_raw+1，[0]=0.0
    width: float  # 行内最大 X（= offsets_x[-1]）
    # 行级文本对齐（自定义对齐扩展语法）：本视觉行相对文本区左缘的水平偏移
    # （居中 / 右对齐时 > 0）。偏移未写入 offsets_x，命中 / 光标 / 选区工具条
    # 都要把 offset_x 与 offsets_x 相加；测量 / 换行仍用相对坐标。
    offset_x: float = 0.0
    # 两端对齐时给本视觉行所有字形追加的字距（px）；0 表示不加（默认 0.25 字距）。
    letter_spacing_extra: float = 0.0


@dataclass(slots=True)
class LineLayout:
    """单行像素布局结果（支持软换行：N 视觉行）。

    height 为变量高度：num_vlines * text_height + pad_top + pad_bottom。
    visual_lines 至少 1 个；围栏块占位单 vline（end_raw=0, offsets_x=[0.0]）。
    """

    li: int
    top: float  # 行顶 Y（含 padding，整文档坐标）
    height: float  # 行总高 = num_vlines * text_height + pad_top + pad_bottom
    text_top: float  # 文字区顶 Y（top + pad_top）
    text_height: float  # 单视觉行高 = base * line_height
    base_size: int
    left_pad: float  # 块级缩进（列表/引用），文字左起点偏移
    wrap_width: float  # 可用文本宽度（content_width - left_pad）
    visual_lines: list[VisualLine]  # 视觉行列表（>=1）
    num_vlines: int  # 视觉行数（= len(visual_lines)，冗余存便于 O(1) 访问）


class LineLayoutCache:
    """整文档像素布局缓存（**逐行按需构建**，支持软换行 2D 布局）。

    缓存每行 top/height/visual_lines，供 cursor_field 定位 (left, top) 与
    hit_test 反算 (x, y) → (li, raw_offset)。

    **惰性构建**：构造时不做任何文本测量，`get(li)` / `hit_test` 用到哪行才
    构建到哪行。原实现构造即遍历全文逐行 `_line_visual_layout`（内含逐字
    OpenType 整形）：3 千行实测 ~520ms，而它挂在「首次拖选 pan_update」上——
    鼠标动一下先卡半秒，表现为拖拽选不中文字。按需构建后首次拖选只付命中
    行（通常 1 行）的成本。滚动组的热路径另有前缀和命中（见 editor/_scroll）。

    非激活行所有标记折叠（cursor_raw_offset=None）；激活行由 _cursor_overlay
    单独计算（line_view.py）。content_width 现用于计算 wrap_width 实现软换行。
    """

    def __init__(
        self,
        lines: list[Line],
        content_width: float,
        line_height: float = 1.6,
        body_font_size: int = 16,
        fence_height: Callable[[int], float | None] | None = None,
        zero_height: Callable[[int], bool] | None = None,
        paragraph_spacing: float = 0.0,
    ):
        """fence_height：围栏岛屿（代码块 / 表格 / 公式…）的**真实高度**提供者。

        为什么必须由外部给：围栏块的高度由原生控件决定（代码块 = 头部 + 每个代码
        行 + 边框），一行文本的估算值差着几十到几百像素。估算错了，`hit_test` 的
        Y 二分会在围栏块处**整段错位**——鼠标明明在代码块里，反算出来的却是它下面
        好几行的段落（真机实测：指针在 216px 高的代码块中部，得到的是下一段的行号），
        于是"从段落后拖选跨过代码块"永远选不上代码块。
        未提供或返回 None 时退回旧的单行占位估算（保持纯文本视图等场景的行为）。
        """
        self._lines = lines
        self._layouts: list[LineLayout] = []
        self._next_li = 0
        self._y_acc = 0.0
        self._line_height = line_height
        self._content_width = content_width
        self._body_font_size = body_font_size
        self._fence_height = fence_height
        # zero_height：收起的对齐容器标签行判定（渲染态不占行 → 布局高度 0）。
        # 由持有一条同一判定的调用方（editor._scroll，与行高估算共用）传入。
        self._zero_height = zero_height
        # 段间距（settings.paragraph_spacing）：段落块之间额外留白的倍数（0 = 不加）。
        # 每行多出来的 (上, 下) 内边距由 block_padding_extra 算，与渲染 / 滚动估算同源。
        self._paragraph_spacing = paragraph_spacing

    def _ensure_to(self, count: int) -> None:
        """按顺序补齐到前 count 行（已有结果复用，不重复测量）。"""
        target = min(count, len(self._lines))
        while self._next_li < target:
            self._build_line(self._next_li)
            self._next_li += 1

    def _build_line(self, li: int) -> LineLayout:
        """构建单行布局并追加到缓存；Y 坐标为累加值。"""
        line = self._lines[li]
        cw = self._content_width
        y_acc = self._y_acc
        base = block_text_size(line.block_type, line.level, self._body_font_size)
        text_h = base * self._line_height
        pad_top, pad_bottom, left_pad = _block_padding(line)
        # 段间距：段落块之间额外留白（与渲染层 wrap_block(pad_extra=…) / 滚动估算同源）
        extra_top, extra_bottom = block_padding_extra(
            self._lines,
            li,
            self._paragraph_spacing,
            self._body_font_size,
            self._line_height,
            self._zero_height,
        )
        pad_top += extra_top
        pad_bottom += extra_bottom
        is_fence = line.block_type in FENCE_BLOCK_TYPES
        wrap_width = _line_wrap_width(line, cw)
        if self._zero_height is not None and self._zero_height(li):
            # 收起的对齐容器标签行：渲染态不占行（键位 0 高、无视觉行），
            # 命中 / 滚动 / 选区 Y 坐标与「该行不存在」等价（落在相邻内容行上）。
            layout = LineLayout(
                li=li,
                top=y_acc,
                height=0.0,
                text_top=y_acc,
                text_height=text_h,
                base_size=base,
                left_pad=left_pad,
                wrap_width=wrap_width,
                visual_lines=[VisualLine(0, 0, 0, [0.0], 0.0)],
                num_vlines=1,
            )
            self._layouts.append(layout)
            self._y_acc = y_acc
            return layout
        if is_fence:
            # 围栏岛屿：不参与换行，占位单 vline
            visual_lines = [VisualLine(0, 0, 0, [0.0], 0.0)]
            num_vlines = 1
            real_h = self._fence_height(li) if self._fence_height is not None else None
            total_h = real_h if (real_h is not None and real_h > 0) else (
                num_vlines * text_h + pad_top + pad_bottom
            )
        else:
            visual_lines = _line_visual_layout(
                line, base, wrap_width,
                cursor_raw_offset=None,  # 浏览态：所有标记折叠
                line_height=self._line_height,
            )
            num_vlines = len(visual_lines)
            total_h = num_vlines * text_h + pad_top + pad_bottom
        layout = LineLayout(
            li=li,
            top=y_acc,
            height=total_h,
            text_top=y_acc + pad_top,
            text_height=text_h,
            base_size=base,
            left_pad=left_pad,
            wrap_width=wrap_width,
            visual_lines=visual_lines,
            num_vlines=num_vlines,
        )
        self._layouts.append(layout)
        self._y_acc = y_acc + total_h
        return layout

    def get(self, li: int) -> LineLayout | None:
        if not (0 <= li < len(self._lines)):
            return None
        self._ensure_to(li + 1)
        return self._layouts[li]

    def cursor_px(self, li: int, raw_off: int) -> tuple[float, float, float]:
        """返回 (x, y_in_stack, height)：光标在 Stack 坐标系内的像素位置。

        2D 定位：y_in_stack = vline_idx * text_height（非零，支持软换行）。
        x = vline.offsets_x[local_off]（相对文字左起点，局部于视觉行）。
        """
        layout = self.get(li)
        if layout is None:
            return (0.0, 0.0, 0.0)
        vline = _find_vline_for_raw(layout.visual_lines, raw_off)
        if vline is None:
            return (0.0, 0.0, layout.text_height)
        local_off = raw_off - vline.start_raw
        local_off = max(0, min(local_off, len(vline.offsets_x) - 1))
        x = vline.offsets_x[local_off] + vline.offset_x
        y = vline.vline_idx * layout.text_height
        return (x, y, layout.text_height)

    def hit_test(self, x: float, y: float) -> tuple[int, int] | None:
        """整文档命中：返回 (li, raw_offset) | None。

        2D 命中：Y 二分定逻辑行 → vline_idx = int((y - text_top) // text_h)
        定视觉行 → hit_test_line_x_raw(vline.offsets_x, local_x) →
        raw_off = vline.start_raw + local_off。

        按需向下补齐：y 落在未构建区时逐行构建直到覆盖 y；实际拖选的
        热路径走 editor/_scroll 的前缀和命中，不经过这里。
        """
        n = len(self._lines)
        if n <= 0:
            return None
        if not self._layouts:
            self._ensure_to(1)
        first = self._layouts[0]
        if y < first.top:
            return (first.li, 0)
        while self._next_li < n:
            last = self._layouts[-1]
            if y < last.top + last.height:
                break
            self._ensure_to(self._next_li + 1)
        last = self._layouts[-1]
        if y >= last.top + last.height:
            return (last.li, _layout_last_raw_off(last))
        # 二分查找 y 落入哪一行
        lo, hi = 0, len(self._layouts) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            layout = self._layouts[mid]
            if y < layout.top:
                hi = mid - 1
            elif y >= layout.top + layout.height:
                lo = mid + 1
            else:
                lo = mid
                break
        layout = self._layouts[lo]
        # 围栏岛屿在块内是**原子命中目标**：一律折算到该行行首，与 X 无关。
        # 这不需要特判分支 —— `_build_line` 给围栏行的占位是单视觉行、offsets_x=[0.0]
        # （`hit_test_line_x_raw` 对任何 x 都会落到唯一起点），行为天然如此。
        # 为什么围栏块不该做行内命中：它的 raw 是围栏语法（```lang 起始行 +
        # code + ``` 结束行），与屏幕上的代码列不是同一套坐标（行号列、软折行、头部工具栏
        # 都不在 raw 里），反算出来的偏移没有意义；选区语义上围栏块本来就按整块
        # 参与（见 views/_editor_helpers._build_highlight_map 与 parser.selection）。
        # 该不变量由 tests/test_code_block_selection.py::test_fence_hit_ignores_x 守。
        local_x = x - layout.left_pad
        # 定视觉行：Y 相对文字区顶部，按单视觉行高整除
        local_y = y - layout.text_top
        text_h = layout.text_height
        if text_h <= 0 or layout.num_vlines <= 1:
            vline_idx = 0
        else:
            vline_idx = max(0, min(int(local_y // text_h), layout.num_vlines - 1))
        vline = layout.visual_lines[vline_idx]
        local_off = hit_test_line_x_raw(vline.offsets_x, local_x - vline.offset_x)
        raw_off = vline.start_raw + local_off
        return (layout.li, raw_off)


def _block_padding(line: Line) -> tuple[float, float, float]:
    """返回 (pad_top, pad_bottom, left_pad)，与 _wrap_block / 行渲染的实际占位一致。

    left_pad = 文本区左起点的总内缩（换行宽度用 content_width - left_pad）：
    - 对齐槽：``align_gutter(line)``（对齐容器内正文行的左侧窄槽，见 segment_helpers）；
    - 列表：level * 20（_wrap_block 的 padding-left）；
    - 任务列表：再 + TASK_GUTTER（复选框列 + 列后间距，文本在 Checkbox 之后开始）；
    - 引用：每层 12(padding) + 3(强调条边框)。
    漏算任务复选框、引用边框或对齐槽会让换行宽度大于真实文本区宽，行尾字符溢出被裁，
    点击 / 光标 X 也会相对渲染层偏移。
    """
    gutter = align_gutter(line)
    if getattr(line, "callout_role", ""):
        # 提示卡：左侧缩进 = 卡片内缩进（强调条 + 内边距）+ 嵌套列表缩进 +
        # 任务复选框列；上下总内边距 = 外侧透明间距 + 卡片内边距（与 wrap_block /
        # _callout 口径一致）。正文行可以是普通段落，也可以是嵌套的标题 / 列表。
        pad_top, pad_bottom = callout_total_padding(line)
        left = gutter + CALLOUT_INDENT + list_indent_px(line)
        if line.task:
            left += TASK_GUTTER
        return (pad_top, pad_bottom, left)
    if line.block_type in (BlockType.LIST_UO, BlockType.LIST_O):
        left = gutter + list_indent_px(line)
        if line.task:
            left += TASK_GUTTER
        return (_PAD_V, _PAD_V, left)
    if line.block_type == BlockType.QUOTE:
        return (_PAD_V, _PAD_V, gutter + (line.level or 1) * _QUOTE_INDENT)
    if line.block_type == BlockType.HR:
        return (8.0, 8.0, 0.0)
    # 围栏岛屿（CODE/TABLE/MATH/TOC）：pixel_layout 用估算占位高度，
    # 实际高度由原生编辑器决定。hit_test 主要服务普通行，围栏块点击由原生控件处理。
    return (_PAD_V, _PAD_V, gutter)


def _line_right_pad(line: Line) -> float:
    """行的右内边距（px）：提示卡卡片左右都有内边距；其余块只计左缩进。"""
    if getattr(line, "callout_role", ""):
        return float(CALLOUT_PAD_RIGHT)
    return 0.0


def _line_wrap_width(line: Line, content_width: float | None) -> float:
    """行可用文本宽度 = content_width - 左缩进 - 右内边距（保底 50，无限宽不换行）。"""
    _, _, left_pad = _block_padding(line)
    return _compute_wrap_width(
        0.0 if content_width is None else content_width,
        left_pad + _line_right_pad(line),
    )


def _compute_wrap_width(content_width: float, left_pad: float) -> float:
    """计算可用文本宽度：content_width - left_pad，保底 50px，无限宽时不换行。

    content_width 可能为 float("inf")（未受限布局）→ 返回 inf（不换行）。
    负值或过小值钳制到 50（避免换行算法退化）。
    """
    if content_width == float("inf") or content_width <= 0:
        return float("inf")
    w = content_width - left_pad
    if w < 50.0:
        return 50.0
    return w


def _layout_last_raw_off(layout: LineLayout) -> int:
    """返回 layout 末视觉行的 end_raw（行最大合法 raw 偏移）。"""
    if not layout.visual_lines:
        return 0
    return layout.visual_lines[-1].end_raw


def _line_family(line: Line) -> str:
    """整行基准字体族：与渲染层同一条规则——标题按 block_weight 落 Bold 字面。

    cs-ui 的字重钩子把 weight ≥ 600 的文字换成同族 Bold 字面（Flutter 不合成
    粗体）。测量若还按 Regular 算，粗体行会比实际渲染窄 ~2%，长标题会溢出一两个
    字的宽度，光标也会在行末偏左。
    """
    weight = block_weight(line.block_type, line.level or 0)
    return FONT_BOLD if ui.is_bold_weight(weight) else FONT_MAIN


def _seg_font_metrics(
    seg: Segment, base: int, line_family: str = FONT_MAIN
) -> tuple[str, int]:
    """段对应的 (font_family, size)，与 segment_view.segment_style 一致。

    - 等宽段（codespan / inline_math）：FONT_MONO + inline_mono_font_size(base)；
    - 粗体段（strong / 块级前缀）、以及粗体标题行：FONT_BOLD + base；
    - 上下标段（单独或作为组合格式的一层）：字号走 `sup_sub_font_size`；
    - 其余：跟整行基准族 + base。
    """
    if seg.seg_type in MONO_SEGTYPES:
        return (FONT_MONO, inline_mono_font_size(base))
    marks = seg.marks or ()
    size = base
    if seg.seg_type in (SegType.SUPERSCRIPT, SegType.SUBSCRIPT) or any(
        mark in (SegType.SUPERSCRIPT, SegType.SUBSCRIPT) for mark in marks
    ):
        size = sup_sub_font_size(base)
    if (
        seg.seg_type in PREFIX_SEGTYPES
        or seg.seg_type == SegType.STRONG
        or SegType.STRONG in marks
    ):
        return (FONT_BOLD, size)
    return (line_family, size)


def _line_raw_offsets_x(
    line: Line, base: int, cursor_raw_offset: int | None = None
) -> list[float]:
    """返回长度 = len(line.raw)+1 的 X 坐标数组。

    raw_offsets_x[i] = 光标在 raw 偏移 i 处的 X（相对文字左起点）。

    - cursor_raw_offset=None（浏览态）：所有段标记折叠，仅 display_text 占宽度。
      标题 # /引用 > 前缀零宽度；无序列表 - 渲染为 • 占宽度；行内 ** ` 等标记零宽度。
    - cursor_raw_offset=int（激活行）：光标所在段用 measure_text_offsets 做
      cluster 级整形测量 raw（含标记宽度，捕获 kerning），其余段标记折叠。
      保证光标 X 与渲染层 TextSpan 像素级对齐（测量与渲染读同一份字体文件的字形数据）。
    """
    offsets: list[float] = [0.0]
    acc = 0.0
    raw_offset = 0
    seg_count = len(line.segments)
    line_family = _line_family(line)

    for seg_idx, seg in enumerate(line.segments):
        seg_start = raw_offset
        seg_end = raw_offset + len(seg.raw)
        is_last = seg_idx == seg_count - 1

        is_prefix = seg.seg_type in PREFIX_SEGTYPES
        if cursor_raw_offset is None:
            cursor_in_seg = False
        elif is_last:
            cursor_in_seg = seg_start <= cursor_raw_offset <= seg_end
        elif is_prefix:
            # 块级前缀段（# / - / >）：段末尾即内容起点，光标落在边界上视为
            # 已离开前缀（标记折叠）。引用/标题前缀渲染零宽度，若按 <= 展开，
            # 点击内容起点时光标 caret 会偏右一个前缀宽度。
            cursor_in_seg = seg_start <= cursor_raw_offset < seg_end
        else:
            # 非末段：段末尾（seg_end）也属于本段（与末段一致用 <=）。
            # 修复 Bug：光标在包裹段末尾（如 ==高亮==|后文）时标记被折叠，
            # 导致光标 X 坐标与可见标记不对齐。改为 <= 后段末尾标记可见，
            # 相邻下一段 seg_start == 本段 seg_end，光标同时属于两段：
            # 本段标记展开（占宽），下一段若无标记则无影响（TEXT 段无标记）。
            cursor_in_seg = seg_start <= cursor_raw_offset <= seg_end

        font, size = _seg_font_metrics(seg, base, line_family)
        seg_raw_len = len(seg.raw)

        if cursor_in_seg:
            # 光标在段内：cluster 级整形 raw（含标记，标记变灰可见占宽度）。
            # 用 measure_text_offsets 而非逐字符累加：捕获字符间 kerning，
            # 与 Skia 渲染层 TextSpan 像素级对齐（修复 AV/ID: 等含 kerning 文本偏移）。
            seg_offsets = measure_text_offsets(seg.raw, font, size)
            seg_start_x = acc
            for i in range(1, len(seg_offsets)):
                offsets.append(seg_start_x + seg_offsets[i])
            acc = seg_start_x + seg_offsets[-1]
        elif is_prefix:
            # 前缀段（光标不在段内）
            # HEADING_PREFIX 例外：光标在本行时 # 前缀可见占宽度（与渲染层一致）
            if (
                seg.seg_type == SegType.HEADING_PREFIX
                and cursor_raw_offset is not None
            ):
                # 光标在本行：# 前缀占实际宽度（cluster 级整形测量）
                seg_offsets = measure_text_offsets(seg.raw, font, size)
                seg_start_x = acc
                for i in range(1, len(seg_offsets)):
                    offsets.append(seg_start_x + seg_offsets[i])
                acc = seg_start_x + seg_offsets[-1]
            else:
                # 浏览态或非标题前缀：display_text 宽度（•  / N. / 空）
                display = display_text(seg)
                display_w = measure_text_width(display, font, size) if display else 0.0
                seg_start_x = acc
                for i in range(seg_raw_len):
                    if i == seg_raw_len - 1:
                        acc = seg_start_x + display_w
                    offsets.append(acc)
        else:
            # 行内段（光标不在段内）：逐 piece 测量，标记零宽度、内容 cluster 级整形
            pieces = split_seg_for_display(seg)
            for text, is_marker in pieces:
                if not text:
                    continue
                if is_marker:
                    for _ in text:
                        offsets.append(acc)
                else:
                    piece_offsets = measure_text_offsets(text, font, size)
                    piece_start_x = acc
                    for i in range(1, len(piece_offsets)):
                        offsets.append(piece_start_x + piece_offsets[i])
                    acc = piece_start_x + piece_offsets[-1]

        raw_offset = seg_end

    # 兜底：segments 拼接 != line.raw
    # 首选空白容差对齐（保留逐段字体/字号测量，段间被剥离的空白按零宽处理，
    # 修复列表标记后多余空格 / 引用内容首部空白导致整行被按正文字体混算、
    # 光标与点击偏移漂移的问题）；只有非空白结构性差异（围栏块 CODE/MATH
    # 无围栏标记等）才退回整行基准字体重测。
    if len(offsets) - 1 != len(line.raw):
        spans = align_segments_to_raw(line.raw, line.segments)
        expanded = (
            _expand_offsets_to_raw(offsets, spans, line.raw, line_family, base)
            if spans is not None
            else None
        )
        if expanded is not None:
            offsets = expanded
        else:
            padding = outer_whitespace_padding(line.raw, line.segments)
            if padding is not None:
                leading, trailing = padding
                if leading:
                    offsets = [0.0] * leading + offsets
                if trailing:
                    tail_offsets = measure_text_offsets(
                        line.raw[len(line.raw) - trailing :], line_family, base
                    )
                    end_x = offsets[-1]
                    offsets.extend(end_x + dx for dx in tail_offsets[1:])
            else:
                offsets = measure_text_offsets(line.raw, line_family, base)
    return offsets


def _expand_offsets_to_raw(
    offsets: list[float],
    spans: tuple[tuple[int, int], ...],
    line_raw_text: str,
    line_family: str,
    base: int,
) -> list[float] | None:
    """把按段拼接坐标算出的 offsets 展开为按整行 raw 索引的 offsets。

    段与段之间允许存在被解析器剥离的空白间隙（如列表标记后的多余空格、
    引用内容首部空白）：内部间隙按零宽贴到前一段末尾；行首间隙贴 0；
    行尾间隙保留可落点宽度（用正文族测量，与历史行为一致）。
    没有段时返回 None（调用方走整行兜底）。
    """
    if not spans:
        return None
    raw_len = len(line_raw_text)
    full: list[float] = [0.0] * (raw_len + 1)
    join_start = 0
    first_start = spans[0][0]
    for j in range(first_start + 1):
        full[j] = 0.0
    for idx, (raw_start, raw_end) in enumerate(spans):
        seg_len = raw_end - raw_start
        full[raw_start : raw_end + 1] = offsets[join_start : join_start + seg_len + 1]
        join_start += seg_len
        if idx + 1 < len(spans):
            next_start = spans[idx + 1][0]
            end_x = full[raw_end]
            for j in range(raw_end + 1, next_start):
                full[j] = end_x
    last_end = spans[-1][1]
    if last_end < raw_len:
        tail_offsets = measure_text_offsets(
            line_raw_text[last_end:], line_family, base
        )
        end_x = full[last_end]
        for k, dx in enumerate(tail_offsets[1:], start=1):
            full[last_end + k] = end_x + dx
    return full


def hit_test_line_x_raw(raw_offsets_x: list[float], x: float) -> int:
    """X 命中：返回 raw_offset。中点吸附 + 折叠标记扫描。

    标记折叠时多个 raw_offset 映射到同一 X（零宽度），命中后向前扫描到
    最后一个同 X 偏移（即内容起点），使点击落在内容首字符而非折叠标记内。
    """
    if not raw_offsets_x:
        return 0
    if x <= 0:
        return _scan_forward(raw_offsets_x, 0)
    if x >= raw_offsets_x[-1]:
        return len(raw_offsets_x) - 1
    # 二分查找 x 落入的区间 [i-1, i)
    lo, hi = 0, len(raw_offsets_x) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if raw_offsets_x[mid] < x:
            lo = mid + 1
        else:
            hi = mid
    # 中点吸附：x 在 [offsets[lo-1], offsets[lo]) 内，按中点决定 lo-1 或 lo
    if lo > 0 and x < (raw_offsets_x[lo - 1] + raw_offsets_x[lo]) / 2:
        lo = lo - 1
    # 向前扫描跳过折叠标记（同一 X 的连续偏移取最后一个 = 内容起点）
    return _scan_forward(raw_offsets_x, lo)


def _scan_forward(raw_offsets_x: list[float], idx: int) -> int:
    """向前扫描：跳过折叠标记（同一 X 的连续偏移取最后一个）。"""
    while idx < len(raw_offsets_x) - 1 and raw_offsets_x[idx + 1] == raw_offsets_x[idx]:
        idx += 1
    return idx


def hit_test_line_x(line: Line, x: float, base: int, cursor_raw_offset: int | None = None) -> int:
    """单行 X 命中：返回 raw_offset。"""
    offsets = _line_raw_offsets_x(line, base, cursor_raw_offset)
    return hit_test_line_x_raw(offsets, x)


# ---------------------------------------------------------------------------
# 软换行（2D 视觉行布局）
# ---------------------------------------------------------------------------
def _make_visual_line(vline_idx: int, start: int, end: int, offsets_x: list[float]) -> VisualLine:
    """从 1D offsets_x 截取 [start, end] 并 rebase 到 0。"""
    sub = [offsets_x[j] - offsets_x[start] for j in range(start, end + 1)]
    return VisualLine(vline_idx, start, end, sub, sub[-1] if sub else 0.0)


def _apply_line_alignment(
    visual_lines: list[VisualLine], line: Line, wrap_width: float
) -> None:
    """把行级文本对齐（左 / 右 / 居中 / 两端）落到视觉行布局上（就地修改）。

    - 左对齐：与原行为完全一致（offset_x=0）。
    - 右对齐：每条视觉行右移 ``wrap_width - width``。
    - 居中：每条视觉行右移一半余量。
    - 两端对齐：非末视觉行把余量按字形均摊成额外字距（``letter_spacing_extra``，
      渲染层给 span style 加字距，offsets_x 同步按字形累加，保证光标 / 命中一致）；
      末行保持左对齐（CSS `text-align: justify` 语义）。
    无限宽（不换行）或宽度未知时不做偏移。
    """
    align = line_alignment(line)
    if not align or not visual_lines:
        return
    if wrap_width == float("inf") or wrap_width <= 0:
        return
    total = len(visual_lines)
    for vline in visual_lines:
        if align == "center":
            vline.offset_x = max(0.0, (wrap_width - vline.width) / 2.0)
        elif align == "right":
            vline.offset_x = max(0.0, wrap_width - vline.width)
        elif align == "justify":
            if vline.vline_idx >= total - 1:
                continue
            extra = wrap_width - vline.width
            if extra <= 0:
                continue
            glyph_count = sum(
                1
                for i in range(1, len(vline.offsets_x))
                if vline.offsets_x[i] > vline.offsets_x[i - 1]
            )
            if glyph_count <= 0:
                continue
            extra_per_glyph = extra / glyph_count
            adjusted: list[float] = [vline.offsets_x[0]]
            seen = 0
            for i in range(1, len(vline.offsets_x)):
                if vline.offsets_x[i] > vline.offsets_x[i - 1]:
                    seen += 1
                adjusted.append(
                    vline.offsets_x[i] + extra_per_glyph * seen
                )
            vline.offsets_x = adjusted
            vline.width = adjusted[-1]
            vline.letter_spacing_extra = extra_per_glyph


def _line_visual_layout(
    line: Line,
    base: int,
    wrap_width: float,
    cursor_raw_offset: int | None = None,
    line_height: float = 1.6,
    *,
    _precomputed_offsets: list[float] | None = None,
) -> list[VisualLine]:
    """2D 布局：按 wrap_width 把一行切成 N 个视觉行。

    复用 _line_raw_offsets_x（1D，已含标记折叠/kerning/逐段字体），再做换行切分。
    wrap_width = 可用文本宽度（已扣除块级 left_pad）。
    cursor_raw_offset=None 浏览态（标记全折叠）；int 激活行（光标段标记可见占宽）。
    返回 >=1 个 VisualLine（空行为单 vline）。

    性能优化：_precomputed_offsets 允许调用方传入已计算的 offsets_x（来自
    _line_raw_offsets_x），避免激活行在 RenderedLine / _cursor_overlay / hit_test
    三处重复调用 _line_raw_offsets_x（内含文本整形测量）。传入时跳过内部
    _line_raw_offsets_x 调用，直接用预计算结果做换行切分。
    """
    if _precomputed_offsets is not None:
        offsets_x = _precomputed_offsets
    else:
        offsets_x = _line_raw_offsets_x(line, base, cursor_raw_offset)
    raw_text = line.raw if line.raw else "".join(s.raw for s in line.segments)
    # 前缀段（#/•/>）不断行，整段留在 vline 0
    min_break_off = 0
    for seg in line.segments:
        if seg.seg_type in PREFIX_SEGTYPES:
            min_break_off += len(seg.raw)
        else:
            break
    n = len(offsets_x) - 1
    if wrap_width <= 0 or wrap_width == float("inf") or n <= 0:
        vlines = [VisualLine(0, 0, n, list(offsets_x), offsets_x[-1] if offsets_x else 0.0)]
        return vlines
    vlines = _wrap_offsets_into_visual_lines(offsets_x, raw_text, wrap_width, min_break_off)
    _apply_line_alignment(vlines, line, wrap_width)
    return vlines


def _wrap_offsets_into_visual_lines(
    offsets_x: list[float],
    raw_text: str,
    wrap_width: float,
    min_break_off: int = 0,
) -> list[VisualLine]:
    """纯换行算法：把 1D offsets 切成 N 视觉行（渲染与光标共用，保证对齐）。

    断行规则（确定性，渲染层与光标测量调用同一函数）：
    - ASCII 空格/tab 后可断（空格留在当前行，trailing space 不触发提前断行）
    - CJK 字符前可断（每字可断，模拟 Skia/Flutter CJK 换行行为）
    - 超长不可断词（长 URL/代码）强制在当前 offset 断（字符级 force-break）：
      **断在溢出字符之前**，保证每行可见字符宽度不超过 wrap_width（否则渲染
      层 Text 按 wrap_width 定宽会把行末尾字符裁掉/遮挡）。只有单字符本身宽于
      wrap_width 时才让它独占一行（至少前进 1 字符，防止死循环）；行尾空白
      可留在当前行（不可见，且仍保证可见字符已装下）。
    - min_break_off 之前不断（前缀段整段留在 vline 0）

    vline[k].end_raw == vline[k+1].start_raw（连续），边界 raw_off 归属靠前行
    （光标在行尾渲染于右边缘，由 _find_vline_for_raw 处理）。
    """
    n = len(offsets_x) - 1  # 字符数
    if n <= 0:
        return [VisualLine(0, 0, 0, [0.0], 0.0)]
    vlines: list[VisualLine] = []
    vline_start = 0
    last_break = 0
    i = 1
    while i <= n:
        # 先判溢出（用上一次的 last_break，不含当前导致溢出的 char）
        advance = offsets_x[i] - offsets_x[vline_start]
        if advance > wrap_width:
            overflowing = raw_text[i - 1] if i - 1 < len(raw_text) else ""
            if i - 1 > vline_start and overflowing in " \t":
                # 行尾空白不可见：留当前行，可见字符已全部装下
                break_at = i
            elif last_break > vline_start:
                # 已在合法断行点（空格后 / CJK 前）停下
                break_at = last_break
            elif i - 1 > vline_start:
                # 长词强制断行：断在溢出字符之前，不让它超出 wrap_width 被裁
                break_at = i - 1
            else:
                # 单字符宽于整行：独占一行（至少前进 1 字符，避免死循环）
                break_at = i
            vlines.append(_make_visual_line(len(vlines), vline_start, break_at, offsets_x))
            vline_start = break_at
            last_break = break_at
            if break_at == i:
                i += 1  # 强制断在 i：char i 起始新行，trivially fits
            continue  # break_at < i 时不推进 i，从新 vline_start 重新评估
        # 未溢出：更新断行点
        if i >= min_break_off:
            if i - 1 < n and raw_text[i - 1] in " \t":
                last_break = i  # 空格后断：空格留当前行
            elif i < n and _CJK_RE.match(raw_text[i]):
                last_break = i  # CJK 前断：CJK 字符去下一行
        i += 1
    # 末行
    if not vlines or vline_start < n:
        vlines.append(_make_visual_line(len(vlines), vline_start, n, offsets_x))
    return vlines


def _find_vline_for_raw(visual_lines: list[VisualLine], raw_off: int) -> VisualLine | None:
    """二分查找 raw_off 所在视觉行。

    边界归属：raw_off == vline[k+1].start_raw（== vline[k].end_raw）时归 vline k
    （光标在行尾右边缘渲染），仅 raw_off==0 归 vline 0。
    """
    if not visual_lines:
        return None
    lo, hi = 0, len(visual_lines) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2  # 上 mid，找最后一个 start_raw <= raw_off
        if visual_lines[mid].start_raw <= raw_off:
            lo = mid
        else:
            hi = mid - 1
    v = visual_lines[lo]
    if v.vline_idx > 0 and v.start_raw == raw_off:
        return visual_lines[v.vline_idx - 1]
    return v


def _value_linear_width(
    visual_lines: list[VisualLine],
    value_start_raw: int,
    cursor_vline: VisualLine,
    caret_x: float,
) -> float | None:
    """value（起点 value_start_raw → 光标）跨视觉行的线性文本宽度；同视觉行返回 None。

    供 _cursor_overlay 定位跨视觉行会话的 TextField：单行 TextField 的 value 从
    left 线性布局，caret 位于 left + textwidth(value)。要 caret 精确落在光标像素
    位置（cursor_px_x），left = caret_x - textwidth。textwidth 按视觉行累加：
    value 起点所在视觉行的尾部宽度 + 中间整行宽度 + 光标行 caret_x。

    起点与光标在同一视觉行时返回 None（调用方走局部 offsets 分支）；起点越界
    时钳制到行首（视觉行不足时返回 None 防御）。
    """
    if not visual_lines or cursor_vline is None:
        return None
    value_start_raw = max(0, value_start_raw)
    vs = None
    for _v in visual_lines:
        if _v.start_raw <= value_start_raw <= _v.end_raw:
            vs = _v
            break
    if vs is None or vs.vline_idx >= cursor_vline.vline_idx:
        return None
    vs_local = max(0, min(value_start_raw - vs.start_raw, len(vs.offsets_x) - 1))
    width = vs.width - vs.offsets_x[vs_local]
    for _v in visual_lines[vs.vline_idx + 1 : cursor_vline.vline_idx]:
        width += _v.width
    return width + caret_x
