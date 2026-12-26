"""行内格式工厂（从 views/editor.py 闭包抽取）。

闭包组：apply_inline_format / apply_outward_wrap / handle_outward_type_char

跨组依赖（通过 ctx 装配槽，调用时读取）：
- push_history（history 组）
- cursor_base / set_cursor（cursor 组）
- set_outward_sel（共享）
- mark_dirty（共享）
- set_nav_seq（setter，仅 _apply_outward_wrap 递增以重建 TextField）

组内依赖（直接调用，不经 ctx）：
- apply_inline_format → _apply_outward_wrap（outward 选区优先）

依赖项：
- parser（reparse_line_atomic）
- models（Line / SegType）
- utils.segment_helpers（WRAP_SYNTAX / is_fence / line_raw）
"""

from collections.abc import Sequence

import cs_markdown_editor.parser as parser
from cs_markdown_editor.models.document import BlockType, Line, SegType
from cs_markdown_editor.text_align import (
    ALIGN_BY_FORMAT,
    ALIGN_SYNTAX,
    CLOSE_MARKERS,
    OPEN_MARKERS,
)
from cs_markdown_editor.utils import diagnostics
from cs_markdown_editor.utils.segment_helpers import WRAP_SYNTAX
from cs_markdown_editor.utils.segment_helpers import is_fence as _is_fence
from cs_markdown_editor.utils.segment_helpers import line_alignment
from cs_markdown_editor.utils.segment_helpers import line_alignment_span
from cs_markdown_editor.utils.segment_helpers import line_content_bounds
from cs_markdown_editor.utils.segment_helpers import line_raw as _line_raw
from cs_markdown_editor.utils.segment_helpers import split_seg_for_display
from cs_markdown_editor.views.editor._contracts import InlineFormatEnv
from cs_markdown_editor.views.editor._helpers import editable_line

# 高频编辑路径用原子化重解析（仅触发 1 次 observable 通知）
_reparse_atomic = parser.reparse_line_atomic

# 行内格式 fmt 名 → 段类型（唯一映射：插入 / 单行 toggle / 跨行 toggle 共用）
_FMT_SEG_TYPE: dict[str, SegType] = {
    "bold": SegType.STRONG,
    "italic": SegType.EMPHASIS,
    "highlight": SegType.HIGHLIGHT,
    "strike": SegType.STRIKE,
    "code": SegType.CODESPAN,
    "inline_math": SegType.INLINE_MATH,
}

# 多行行内格式跳过的结构行：围栏岛屿之外的整块结构（元数据 / 分隔线）
_INLINE_PROTECTED_BLOCKS: tuple[BlockType, ...] = (BlockType.FRONTMATTER, BlockType.HR)


def _block_prefix_len(line: Line) -> int:
    """行首块级前缀段（标题 / 列表 / 引用标记）的长度。"""
    if line.segments and line.segments[0].seg_type in (
        SegType.HEADING_PREFIX,
        SegType.LIST_PREFIX,
        SegType.QUOTE_PREFIX,
    ):
        return len(line.segments[0].raw)
    return 0


def _inline_skipped_line(line: Line) -> bool:
    """跨行行内格式跳过的结构行：围栏岛屿 / 元数据 / 分隔线。"""
    return _is_fence(line) or line.block_type in _INLINE_PROTECTED_BLOCKS


def _selected_content_span(line: Line, a_off: int, b_off: int) -> tuple[int, int] | None:
    """把行 raw 区间收紧为实际选中可见内容的首尾 raw 偏移。

    基于 ``split_seg_for_display`` 的 marker / 内容划分：跳过块级前缀、行内语法
    标记（``**`` / ``==`` / 链接括号与 URL 等），只保留落在区间内的可见内容。
    用于跨行选区逐行取内容边界——避免把上一轮包裹留下的折叠标记（如 `**aa**`
    行尾的 `**`）当作选中内容再次包裹，导致嵌套语法改坏。
    选区只覆盖标记或无可见内容时返回 None。
    """
    raw = _line_raw(line)
    joined = "".join(seg.raw for seg in line.segments)
    lead = raw.find(joined) if joined else 0
    if lead < 0:
        lead = 0
    acc = lead
    first: int | None = None
    last: int | None = None
    for seg in line.segments:
        for text, is_marker in split_seg_for_display(seg):
            p_start = acc
            p_end = acc + len(text)
            acc = p_end
            if is_marker or not text:
                continue
            lo = max(a_off, p_start)
            hi = min(b_off, p_end)
            if lo < hi:
                if first is None:
                    first = lo
                last = hi
    if first is None or last is None or last <= first:
        return None
    return first, last


def selection_line_ranges(
    lines: list[Line], sel: tuple[int, int, int, int] | None
) -> list[tuple[int, int, int]]:
    """把向外选区拆成可包裹的行内内容区间 ``[(li, start, end), ...]``（纯函数）。

    - 单行选区：原样返回选区偏移（保持既有单行包裹 / toggle 行为不变）；
    - 跨行选区：首行取 ``[a_off, 行尾]``、中间行取整行内容、末行取 ``[行首, b_off]``，
      再用 ``_selected_content_span`` 收紧到实际选中的可见内容（跳过块级前缀与
      折叠语法标记，避免把上一轮包裹的 ``**`` / ``==`` 再包进去）；
    - 跳过围栏岛屿 / 元数据 / 分隔线、空区间与只覆盖标记 / 前缀的区间。
    """
    if sel is None:
        return []
    a_li, a_off, b_li, b_off = sel
    if (a_li, a_off) > (b_li, b_off):
        a_li, a_off, b_li, b_off = b_li, b_off, a_li, a_off
    n = len(lines)
    if not (0 <= a_li < n) or not (0 <= b_li < n):
        return []
    if a_li == b_li:
        line = lines[a_li]
        if _inline_skipped_line(line):
            return []
        raw = _line_raw(line)
        a = max(0, min(a_off, len(raw)))
        b = max(a, min(b_off, len(raw)))
        return [(a_li, a, b)] if b > a else []
    ranges: list[tuple[int, int, int]] = []
    for li in range(a_li, b_li + 1):
        line = lines[li]
        if _inline_skipped_line(line):
            continue
        raw = _line_raw(line)
        raw_len = len(raw)
        content_start = min(_block_prefix_len(line), raw_len)
        if li == a_li:
            start = max(a_off, content_start)
            end = raw_len
        elif li == b_li:
            start = content_start
            end = min(max(b_off, 0), raw_len)
        else:
            start = content_start
            end = raw_len
        start = max(0, min(start, raw_len))
        end = max(start, min(end, raw_len))
        if start == content_start:
            while start < end and raw[start] in " \t":
                start += 1
        if end == raw_len:
            while end > start and raw[end - 1] in " \t":
                end -= 1
        span = _selected_content_span(line, start, end)
        if span is not None:
            ranges.append((li, span[0], span[1]))
    return ranges


def _find_seg_for_range(
    line: Line, a_off: int, b_off: int
) -> tuple[int, int, int] | tuple[None, None, None]:
    """找到完全包含 [a_off, b_off] 的段索引（选区落在单段内）。

    返回 (seg_idx, seg_start, seg_end)；选区跨段或越界返回 (None, None, None)。
    用于 _apply_outward_wrap 基于 Segment.marks 判断 toggle：选区在单段内时
    段 marks 可信，跨段时回退到 wrap（添加标记）。
    """
    acc = 0
    for i, s in enumerate(line.segments):
        seg_end = acc + len(s.raw)
        if acc <= a_off and b_off <= seg_end:
            return i, acc, seg_end
        acc = seg_end
    return None, None, None


def is_format_wrapped(
    line: Line, a_off: int, b_off: int, seg_type: SegType
) -> bool:
    """选区 [a_off, b_off] 是否落在同一已含目标格式的段内（toggle unwrap 判定）。

    基于 Segment.marks 判断（避免 ``*`` 与 ``**``、``~`` 与 ``~~`` 子串误匹配）：
    段 marks 含目标 seg_type（或段类型就是它：行内代码 / 行内公式这类单一包裹段
    marks 为空、类型即自身）且段 raw 的前后缀结构与之匹配。工具条激活态与
    跨行「全部已包裹才整体取消」共用这一口径。
    """
    seg_idx, _seg_start, _seg_end = _find_seg_for_range(line, a_off, b_off)
    if seg_idx is None:
        return False
    cur_seg = line.segments[seg_idx]
    cur_marks = (cur_seg.marks if cur_seg else None) or ()
    if seg_type not in cur_marks and cur_seg.seg_type != seg_type:
        return False
    marks_list = list(cur_marks) if cur_marks else [seg_type]
    prefix_str = "".join(WRAP_SYNTAX[m][0] for m in marks_list)
    suffix_str = "".join(WRAP_SYNTAX[m][1] for m in reversed(marks_list))
    seg_raw = cur_seg.raw
    return (
        seg_raw.startswith(prefix_str)
        and seg_raw.endswith(suffix_str)
        and len(seg_raw) >= len(prefix_str) + len(suffix_str)
    )


def _unwrap_plan(
    line: Line, a_off: int, b_off: int, seg_type: SegType
) -> tuple[str, int, int] | None:
    """计算取消该格式包裹后的 ``(new_raw, new_content_start, new_content_end)``。

    选区不在已包裹的同段内（或段 raw 结构与 marks 不符）返回 None。
    段 raw 结构 = prefix(所有 marks open 拼接) + content + suffix(close 逆序)。
    """
    if not is_format_wrapped(line, a_off, b_off, seg_type):
        return None
    seg_idx, seg_start, seg_end = _find_seg_for_range(line, a_off, b_off)
    assert seg_idx is not None
    cur_seg = line.segments[seg_idx]
    cur_marks = cur_seg.marks or ()
    marks_list = list(cur_marks) if cur_marks else [seg_type]
    mark_idx = marks_list.index(seg_type)
    seg_raw = cur_seg.raw
    prefix_lens = [len(WRAP_SYNTAX[m][0]) for m in marks_list]
    prefix_total = sum(prefix_lens)
    prefix_before = sum(prefix_lens[:mark_idx])
    prefix_mark_len = prefix_lens[mark_idx]
    rev_idx = len(marks_list) - 1 - mark_idx
    suffix_lens = [len(WRAP_SYNTAX[m][1]) for m in reversed(marks_list)]
    suffix_total = sum(suffix_lens)
    suffix_before = sum(suffix_lens[:rev_idx])
    suffix_mark_len = suffix_lens[rev_idx]

    content = seg_raw[prefix_total:len(seg_raw) - suffix_total]
    # 新 prefix：跳过第 mark_idx 层
    new_prefix = (seg_raw[:prefix_before]
                  + seg_raw[prefix_before + prefix_mark_len:prefix_total])
    # 新 suffix：跳过第 rev_idx 层（reversed 序列中位置）
    suffix_start = len(seg_raw) - suffix_total
    new_suffix = (seg_raw[suffix_start:suffix_start + suffix_before]
                  + seg_raw[suffix_start + suffix_before + suffix_mark_len:])
    new_raw = _line_raw(line)
    new_raw = new_raw[:seg_start] + new_prefix + content + new_suffix + new_raw[seg_end:]
    new_content_start = seg_start + len(new_prefix)
    return new_raw, new_content_start, new_content_start + len(content)


def _wrap_plan(
    line: Line, a_off: int, b_off: int, wrap_open: str, wrap_close: str
) -> tuple[str, int, int]:
    """计算添加包裹标记后的 ``(new_raw, new_content_start, new_content_end)``。"""
    raw = _line_raw(line)
    selected = raw[a_off:b_off]
    new_raw = raw[:a_off] + wrap_open + selected + wrap_close + raw[b_off:]
    ol = len(wrap_open)
    return new_raw, a_off + ol, a_off + ol + len(selected)


def _compute_wrap_toggle(
    line: Line, a_off: int, b_off: int, seg_type: SegType,
    wrap_open: str, wrap_close: str,
) -> tuple[str, tuple[int, int, int, int]]:
    """计算 toggle 包裹/取消后的新 raw 与选区（纯函数，无副作用）。

    基于 Segment.marks 判断（避免 `*` 与 `**`、`~` 与 `~~` 子串误匹配）：
    - 选区所在段 marks 含目标 seg_type（或段类型就是它：行内代码 / 行内公式这类
      单一包裹段的 marks 为空、类型即自身）→ unwrap（移除该层标记）；
    - 否则 → wrap（添加标记）；
    - 选区跨段或段 raw 结构与 marks 不匹配 → 回退 wrap

    返回 (new_raw, (a_li, a_off, b_li, b_off))，调用方负责 reparse 与 set_outward_sel。
    """
    a_li = 0  # 调用方在闭包内重写为真实 a_li；此处仅占位保持元组形状
    plan = _unwrap_plan(line, a_off, b_off, seg_type)
    if plan is None:
        plan = _wrap_plan(line, a_off, b_off, wrap_open, wrap_close)
    new_raw, new_a, new_b = plan
    return new_raw, (a_li, new_a, a_li, new_b)


# ---------------------------------------------------------------------------
# 自定义文本对齐（行级扩展语法）：行 raw 计划与偏移映射（纯函数）
# ---------------------------------------------------------------------------

def _unwrap_alignment_mapping(
    raw_len: int,
    open_start: int,
    content_start: int,
    content_end: int,
    close_end: int,
) -> list[int]:
    """去掉对齐标记后的 old→new raw 偏移映射（长度 raw_len+1）。"""
    open_len = content_start - open_start
    close_len = close_end - content_end
    mapping: list[int] = []
    for off in range(raw_len + 1):
        if off <= open_start:
            new_off = off
        elif off <= content_start:
            new_off = open_start
        elif off <= content_end:
            new_off = off - open_len
        elif off <= close_end:
            new_off = content_end - open_len
        else:
            new_off = off - open_len - close_len
        mapping.append(new_off)
    return mapping


def _escape_alignment_markers(text: str) -> tuple[str, list[int]]:
    """把文本里字面出现的对齐标记序列前加反斜杠转义。

    返回 ``(转义后的文本, 被插入反斜杠的位置列表)``。已经带反斜杠的标记不再
    重复转义（已转义的原文仍原样保留）。整行包裹时若不转义内容里的字面标记
    （如 “比 :< 小” 里的 ``:<``），包裹后的外层标记会被内层配对“抢走”闭合，
    导致整行对齐失效。
    """
    markers = set(OPEN_MARKERS) | set(CLOSE_MARKERS)
    n = len(text)
    # 找出参与任意标记序列（含重叠，如 “:<:” 里 “:<” 与 “<:”）的字符位置
    involved: set[int] = set()
    for i in range(n - 1):
        if i > 0 and text[i - 1] == "\\":
            continue  # 已转义的标记不动
        if text[i : i + 2] in markers:
            involved.add(i)
            involved.add(i + 1)
    out: list[str] = []
    escaped_at: list[int] = []
    for i, ch in enumerate(text):
        if i in involved:
            out.append("\\")
            escaped_at.append(i)
        out.append(ch)
    return "".join(out), escaped_at


def _wrap_alignment_mapping(
    raw_len: int,
    start: int,
    end: int,
    open_len: int,
    close_len: int,
    escaped_at: Sequence[int] = (),
) -> list[int]:
    """添加对齐标记后的 old→new raw 偏移映射（长度 raw_len+1）。

    escaped_at：内容区间内被插入反斜杠的位置（相对 old raw 的偏移，升序）。
    """
    mapping: list[int] = []
    total_escapes = len(escaped_at)
    for off in range(raw_len + 1):
        if off < start:
            new_off = off
        elif off <= end:
            inserted = sum(1 for pos in escaped_at if pos < off)
            new_off = off + open_len + inserted
        else:
            new_off = off + open_len + close_len + total_escapes
        mapping.append(new_off)
    return mapping


def plan_line_alignment(
    line: Line, target_align: str
) -> tuple[str, list[int]] | None:
    """计算对整行应用目标对齐后的 ``(new_raw, old→new raw 偏移映射)``。

    - 行已带目标对齐：去掉最外层对齐标记（toggle 取消）；
    - 行带其它对齐：替换最外层开闭标记（保留内部内容与嵌套语法）；
    - 行未对齐：用目标标记包裹整行内容（跳过块级前缀与首尾空白）；
    - 行内容为空（无可见内容）：返回 None（调用方按空行插入骨架处理）。
    """
    raw = _line_raw(line)
    raw_len = len(raw)
    open_marker, close_marker = ALIGN_SYNTAX[target_align]
    span = line_alignment_span(line)
    if span is not None:
        align, open_start, content_start, content_end, close_end = span
        if align == target_align:
            new_raw = raw[:open_start] + raw[content_start:content_end] + raw[close_end:]
            mapping = _unwrap_alignment_mapping(
                raw_len, open_start, content_start, content_end, close_end
            )
            return new_raw, mapping
        # 换成另一种对齐：开闭标记长度均为 2，内容与标记外偏移不变
        new_raw = (
            raw[:open_start]
            + open_marker
            + raw[content_start:content_end]
            + close_marker
            + raw[close_end:]
        )
        return new_raw, list(range(raw_len + 1))
    start, end = line_content_bounds(line)
    if start >= end:
        return None
    # 内容里的字面标记序列先转义，避免包裹后被内层配对抢走闭合
    escaped_content, escaped_at = _escape_alignment_markers(raw[start:end])
    new_raw = (
        raw[:start]
        + open_marker
        + escaped_content
        + close_marker
        + raw[end:]
    )
    mapping = _wrap_alignment_mapping(
        raw_len,
        start,
        end,
        len(open_marker),
        len(close_marker),
        [start + pos for pos in escaped_at],
    )
    return new_raw, mapping


def build_inline_format(ctx: InlineFormatEnv):
    """构造行内格式闭包组。

    返回 dict[str, Callable]：
    apply_inline_format / apply_outward_wrap / handle_outward_type_char
    """

    # ============ 行内格式（光标级包裹）============
    def insert_inline_at(fmt: str, li: int, off: int):
        """在指定 (li, off) 插入空语法骨架并进入编辑态。

        apply_inline_format（编辑态，光标处插入）与 apply_inline_format_to_selection
        （浏览态无选区，当前行激活插入）共用。link 插入 []() 光标落 text 位置；
        其余格式插入成对标记，光标落两标记之间。
        """
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if _is_fence(line):
            return
        raw = _line_raw(line)
        off = max(0, min(off, len(raw)))
        # 文本对齐（行级扩展语法）：非空内容做整行对齐 toggle；空行插入空标记骨架
        if fmt in ALIGN_BY_FORMAT:
            target_align = ALIGN_BY_FORMAT[fmt]
            ctx.undo_push_pending.current = True
            ctx.push_line_edit(li, raw)
            ctx.undo_push_pending.current = True
            plan = plan_line_alignment(line, target_align)
            if plan is None:
                open_marker, close_marker = ALIGN_SYNTAX[target_align]
                new_raw = raw[:off] + open_marker + close_marker + raw[off:]
                _reparse_atomic(line, new_raw)
                ctx.mark_dirty()
                ctx.set_cursor(li, off + len(open_marker))
                return
            new_raw, mapping = plan
            _reparse_atomic(line, new_raw)
            ctx.mark_dirty()
            ctx.set_cursor(li, mapping[min(off, len(raw))])
            return
        # 单行行内格式用行级快照：原 push_history() 每次 Ctrl+B 都要整篇
        # parser.serialize + 入栈全文（大文档同步阻塞事件循环，表现为快捷键
        # 「没反应」）；LineEditSnapshot 只存该行 raw，撤销语义等价。
        ctx.undo_push_pending.current = True
        ctx.push_line_edit(li, raw)
        ctx.undo_push_pending.current = True  # 保持既有语义：下一次编辑再入栈
        if fmt == "link":
            # 插入空链接骨架 []()，光标在 [] 内（text 位置）。
            # Tab 在 text/url/段尾间字段跳转（见 navigation.link_tab_jump），
            # 无需 URL 占位符——空 URL 利于 Tab 跳转后直接输入。
            new_raw = raw[:off] + "[]()" + raw[off:]
            _reparse_atomic(line, new_raw)
            ctx.mark_dirty()
            ctx.set_cursor(li, off + 1)  # 光标落在 [ 后（text 位置）
            return
        seg_type = _FMT_SEG_TYPE.get(fmt)
        if seg_type is None:
            return
        wrap = WRAP_SYNTAX.get(seg_type, ("", ""))[0]
        new_raw = raw[:off] + wrap + wrap + raw[off:]
        _reparse_atomic(line, new_raw)
        ctx.mark_dirty()
        ctx.set_cursor(li, off + len(wrap))  # 光标落在两标记之间

    def apply_inline_format(fmt: str):
        """行内格式快捷键：有 outward 选区包裹/取消同段选区；否则在光标处插入空语法。

        fmt: bold/italic/highlight/strike/code/link/inline_math/align_*
        """
        # 文本对齐（行级）：选区时作用于选区覆盖的每一行（整行对齐）；无选区时
        # 作用于光标所在行（空行插入空标记骨架，与其它行内格式一致）。
        if fmt in ALIGN_BY_FORMAT:
            if ctx.outward_sel_ref.current is not None:
                diagnostics.mark("行内格式", 格式=fmt, 模式="选区")
                _apply_alignment_format(fmt)
                return
            cur = editable_line(ctx)
            if cur is None:
                diagnostics.mark("行内格式跳过", 格式=fmt, 原因="无可用行")
                return
            off = ctx.cursor_base(len(cur.raw))
            diagnostics.mark("行内格式", 格式=fmt, 模式="光标", 行=cur.li, 偏移=off)
            insert_inline_at(fmt, cur.li, off)
            return
        # 优先处理 outward 选区（无论浏览态还是编辑态）：toggle 包裹/取消
        if ctx.outward_sel_ref.current is not None:
            diagnostics.mark("行内格式", 格式=fmt, 模式="选区")
            _apply_outward_wrap(fmt)
            return
        cur = editable_line(ctx)
        if cur is None:
            diagnostics.mark("行内格式跳过", 格式=fmt, 原因="无可用行")
            return
        off = ctx.cursor_base(len(cur.raw))  # IME 实时光标，避免输入后立即 Ctrl+B 位置错位
        diagnostics.mark("行内格式", 格式=fmt, 模式="光标", 行=cur.li, 偏移=off)
        insert_inline_at(fmt, cur.li, off)

    def _apply_multiline_wrap(fmt: str, sel: tuple[int, int, int, int]) -> None:
        """跨行 outward 选区：对覆盖的每一行选中区间应用行内格式。

        - 行内语法（bold / italic / highlight / strike / code / inline_math）
          统一 toggle：所有目标行区间都已带该格式 → 逐行取消；否则只给未带格式的
          行加上（已带格式的行保持不变，避免重复嵌套）；
        - 链接：逐行包裹 ``[文本]()``，选区保持在文本上；
        - 围栏块 / 元数据 / 分隔线 / 空区间跳过，块级前缀不参与包裹；
        - 多行修改合并为一次快照（单次撤销）与一次重渲染，选区端点按各行的
          包裹 / 取消结果平移（保持归一化方向）。
        """
        lines = ctx.document.lines
        ranges = selection_line_ranges(lines, sel)
        if not ranges:
            return
        a_li, a_off, b_li, b_off = sel
        plans: dict[int, tuple[str, int, int]] = {}
        if fmt == "link":
            for li, start, end in ranges:
                raw = _line_raw(lines[li])
                selected = raw[start:end]
                new_raw = raw[:start] + f"[{selected}]()" + raw[end:]
                plans[li] = (new_raw, start + 1, start + 1 + len(selected))
        else:
            seg_type = _FMT_SEG_TYPE.get(fmt)
            if seg_type is None:
                return
            wrap_open, wrap_close = WRAP_SYNTAX.get(seg_type, ("", ""))
            unwrap_plans: dict[int, tuple[str, int, int]] = {}
            for li, start, end in ranges:
                plan = _unwrap_plan(lines[li], start, end, seg_type)
                if plan is not None:
                    unwrap_plans[li] = plan
            all_wrapped = len(unwrap_plans) == len(ranges)
            for li, start, end in ranges:
                if all_wrapped:
                    plans[li] = unwrap_plans[li]
                elif li in unwrap_plans:
                    continue  # 已带该格式的行保持不变
                else:
                    plans[li] = _wrap_plan(lines[li], start, end, wrap_open, wrap_close)
        if not plans:
            return
        new_sel = (
            a_li,
            plans[a_li][1] if a_li in plans else a_off,
            b_li,
            plans[b_li][2] if b_li in plans else b_off,
        )
        ctx.push_history()
        ctx.undo_push_pending.current = True
        for li, (new_raw, _na, _nb) in plans.items():
            _reparse_atomic(lines[li], new_raw, notify=False)
        ctx.document.notify()
        ctx.mark_dirty()
        ctx.set_outward_sel(new_sel)
        ctx.set_nav_seq(ctx.nav_seq + 1)

    def _apply_alignment_format(fmt: str) -> None:
        """对 outward 选区应用文本对齐（行级 toggle，支持单行 / 多行）。

        - 选区覆盖的每一行都已是目标对齐 → 整体取消（去掉最外层对齐标记）；
        - 否则：已有目标对齐的行保持不变，其它行换 / 加上目标对齐标记
          （已带其它对齐则替换开闭标记，不嵌套）；
        - 行级操作作用于整行内容（跳过块级前缀与首尾空白），选区端点按
          偏移映射同步平移；空行 / 围栏 / 元数据 / 分隔线跳过。
        """
        sel = ctx.outward_sel_ref.current
        if sel is None:
            return
        a_li, a_off, b_li, b_off = sel
        if (a_li, a_off) > (b_li, b_off):
            a_li, a_off, b_li, b_off = b_li, b_off, a_li, a_off
        lines = ctx.document.lines
        if not (0 <= a_li < len(lines)) or not (0 <= b_li < len(lines)):
            return
        target_align = ALIGN_BY_FORMAT.get(fmt)
        if target_align is None:
            return
        ranges = selection_line_ranges(lines, sel)
        if not ranges:
            return
        line_indices = list(dict.fromkeys(li for li, _a, _b in ranges))
        if not line_indices:
            return
        all_target = all(
            line_alignment(lines[li]) == target_align for li in line_indices
        )
        mappings: dict[int, list[int]] = {}
        plans: dict[int, tuple[str, str]] = {}  # li -> (old_raw, new_raw)
        for li in line_indices:
            line = lines[li]
            if _inline_skipped_line(line):
                continue
            if not all_target and line_alignment(line) == target_align:
                continue  # 已有目标对齐的行保持不变
            plan = plan_line_alignment(line, target_align)
            if plan is None:
                continue
            new_raw, mapping = plan
            plans[li] = (_line_raw(line), new_raw)
            mappings[li] = mapping
        if not plans:
            return

        def map_off(li: int, off: int) -> int:
            mapping = mappings.get(li)
            if mapping is None:
                return off
            clamped = max(0, min(off, len(mapping) - 1))
            return mapping[clamped]

        new_sel = (
            a_li,
            map_off(a_li, a_off),
            b_li,
            map_off(b_li, b_off),
        )
        if len(plans) == 1 and a_li == b_li:
            li = next(iter(plans))
            old_raw, new_raw = plans[li]
            ctx.undo_push_pending.current = True
            ctx.push_line_edit(li, old_raw)
            ctx.undo_push_pending.current = True
            _reparse_atomic(lines[li], new_raw)
            ctx.mark_dirty()
            ctx.set_outward_sel(new_sel)
            ctx.set_nav_seq(ctx.nav_seq + 1)
            return
        ctx.push_history()
        ctx.undo_push_pending.current = True
        for li, (_old_raw, new_raw) in plans.items():
            _reparse_atomic(lines[li], new_raw, notify=False)
        ctx.document.notify()
        ctx.mark_dirty()
        ctx.set_outward_sel(new_sel)
        ctx.set_nav_seq(ctx.nav_seq + 1)

    def _apply_outward_wrap(fmt: str):
        """渲染态 outward 选区 toggle 行内格式（单行 / 跨行）。

        Typora 式 toggle：
        - 选区已包裹同类型标记 → 取消标记（unwrap），保持选区
        - 选区未包裹 → 添加标记（wrap），保持选区（选内容，不含标记）
        - 再次按下快捷键即可 toggle 回来
        """
        if fmt in ALIGN_BY_FORMAT:
            _apply_alignment_format(fmt)
            return
        sel = ctx.outward_sel_ref.current
        if sel is None:
            return
        a_li, a_off, b_li, b_off = sel
        if (a_li, a_off) > (b_li, b_off):
            a_li, a_off, b_li, b_off = b_li, b_off, a_li, a_off
        if not (0 <= a_li < len(ctx.document.lines)) or not (
            0 <= b_li < len(ctx.document.lines)
        ):
            return
        if a_li != b_li:
            _apply_multiline_wrap(fmt, (a_li, a_off, b_li, b_off))
            return
        line = ctx.document.lines[a_li]
        if _is_fence(line):
            return
        raw = _line_raw(line)
        a_off = max(0, min(a_off, len(raw)))
        b_off = max(a_off, min(b_off, len(raw)))
        selected = raw[a_off:b_off]
        if not selected:
            return  # 空选区不操作

        # 行级快照（只改本行 raw）：避免整篇序列化阻塞快捷键响应
        ctx.undo_push_pending.current = True
        ctx.push_line_edit(a_li, raw)
        ctx.undo_push_pending.current = True  # 保持既有语义：下一次编辑再入栈

        if fmt == "link":
            # 包裹为 [selected]()，光标定位到 URL 位置（]( 与 ) 之间）。
            # 链接编辑视为常规文本编辑：光标在链接段内时渲染层（raw_to_visible_spans /
            # split_seg_for_display）显示完整语法含 URL，光标离开段后自动折叠为
            # display_text。无 URL 占位符等特殊状态机，亦无 set_nav_seq 重建，避免异步
            # 重新聚焦间隙丢失快速输入。Tab 字段跳转（text↔url↔段尾）由 link_tab_jump
            # 处理，仅移动光标无状态机。
            new_raw = raw[:a_off] + f"[{selected}]()" + raw[b_off:]
            _reparse_atomic(line, new_raw)
            # 原地重解析后由 set_outward_sel / set_cursor 触发的编辑器重渲染
            # 刷新行（line_raw_version prop 变化）；不再复制整份 lines 列表
            # （O(N) 列表拷贝 + 完整 document 通知，大文档下是格式化快捷键卡顿源）。
            ctx.mark_dirty()
            ctx.set_outward_sel(None)
            # URL 起点 = a_off + 1([) + len(selected)(text) + 2(])
            ctx.set_cursor(a_li, a_off + 3 + len(selected))
            return

        seg_type = _FMT_SEG_TYPE.get(fmt)
        if seg_type is None:
            return
        wrap_open, wrap_close = WRAP_SYNTAX.get(seg_type, ("", ""))

        # toggle 检测基于段 marks 判断（避免 * 与 **、~ 与 ~~ 子串误匹配），
        # 详见 _compute_wrap_toggle 注释。
        new_raw, new_sel = _compute_wrap_toggle(
            line, a_off, b_off, seg_type, wrap_open, wrap_close,
        )
        # 纯函数返回占位 a_li=0，替换为真实行索引
        new_sel = (a_li, new_sel[1], a_li, new_sel[3])

        _reparse_atomic(line, new_raw)
        # 同 link 分支：原地更新 + set_outward_sel/set_nav_seq 驱动刷新，不重造 lines
        ctx.mark_dirty()
        ctx.set_outward_sel(new_sel)
        ctx.set_nav_seq(ctx.nav_seq + 1)

    # ============ 链接语法 Typora 式交互 ============
    def handle_outward_type_char(char: str):
        """打字替换 outward 选区（浏览态选中→输入即替换，通用基础编辑行为）。

        一次 reparse 完成删除+插入，避免 delete+insert 两次重绘闪烁。
        替换后清除 outward_sel 高亮并切换到编辑态（cursor_li=li），
        现有 use_effect(_focus_cursor_field, [cursor_li]) 自动聚焦 cursor_text_field，
        下一字符走正常 IME 输入流。
        """
        sel = ctx.outward_sel_ref.current
        if sel is None:
            return
        a_li, a_off, b_li, b_off = sel
        if (a_li, a_off) > (b_li, b_off):
            a_li, a_off, b_li, b_off = b_li, b_off, a_li, a_off
        if a_li != b_li:
            return  # 跨行 v1 不处理
        if not (0 <= a_li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[a_li]
        if _is_fence(line):
            return
        raw = _line_raw(line)
        a_off = max(0, min(a_off, len(raw)))
        b_off = max(a_off, min(b_off, len(raw)))
        if a_off == b_off:
            return  # 零宽选区不操作

        ctx.undo_push_pending.current = True
        ctx.push_line_edit(a_li, raw)
        ctx.undo_push_pending.current = True  # 保持既有语义：下一次编辑再入栈
        new_raw = raw[:a_off] + char + raw[b_off:]
        _reparse_atomic(line, new_raw)
        ctx.mark_dirty()
        # 清选区 + 切换到编辑态（光标在插入字符后）
        ctx.set_outward_sel(None)
        ctx.set_cursor(a_li, a_off + len(char))
        # 不递增 nav_seq：避免 TextField 重建→异步重新聚焦间隙丢失后续快速输入。
        # cursor_li 由 _set_cursor 设置，LineView 据其重渲染刷新 TextField 的 left/on_change；
        # 旧 value 由 _end_input_session 递增 nav_seq 重建 cursor TextField 清空
        # （key 含 nav_seq → 新控件 value="" 天然清空，无需命令式 ref.value=""）。

    return {
        "apply_inline_format": apply_inline_format,
        "insert_inline_at": insert_inline_at,
        "apply_outward_wrap": _apply_outward_wrap,
        "handle_outward_type_char": handle_outward_type_char,
    }
