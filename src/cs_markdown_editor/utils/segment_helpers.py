"""段（Segment）共享常量与显示逻辑。

依赖项：models（SegType / Segment / BlockType）。
对外接口：
- FENCE_BLOCK_TYPES：tuple[BlockType]，围栏岛屿块类型（CODE/MATH/TOC/TABLE；HR 走普通文本路径可编辑）
- PREFIX_SEGTYPES：tuple[SegType]，块级前缀段类型集合
- MONO_SEGTYPES：tuple[SegType]，等宽字体段类型集合
- WRAP_SYNTAX：dict[SegType, tuple[str, str]]，包裹型段的开闭标记
- display_text(seg: Segment) -> str：渲染态展示文本
- split_seg_for_display(seg: Segment) -> list[tuple[str, bool]]：拆段为 [(text, is_marker), ...]
- is_fence(line: Line) -> bool：围栏块判断
- line_raw(line: Line) -> str：整行 Markdown 源码
- outer_whitespace_padding(line_raw, segments)：段拼接相对行源码仅缺首/尾空白时的剥离量
- line_alignment(line) -> str：行级文本对齐方式（left / right / justify / center，无则 ""）
- line_alignment_span(line)：行级对齐标记在行源码中的位置（toggle / 替换用）
- line_content_bounds(line) -> tuple[int, int]：行内容（去块级前缀与首尾空白）的 raw 区间

消除重复：原先 _PREFIX_SEGTYPES / _WRAP_CHAR / _WRAP_MAP / _WRAP_SYNTAX /
_display_text / _seg_display_text / _split_seg_for_display 在 parser.py、
segment_view.py、rendered_line.py、editor.py 多处重复定义，此处统一。
FENCE_BLOCK_TYPES 统一 editor.py _FENCE_BLOCKS 与 pixel_layout.py
_FENCE_BLOCK_TYPES 两处重复定义。所有视图与解析层都从此处导入，保证一致。
line_raw / is_fence 从 editor.py 模块级函数迁入，供 parser/selection、
views/_editor_helpers 等无循环依赖复用（editor.py 反向导入）。
"""

from collections.abc import Sequence

from cs_markdown_editor.models.document import BlockType, Line, Segment, SegType
from cs_markdown_editor.text_align import alignment_for_markers

# 围栏岛屿块类型：自管理独立岛屿，不参与光标导航/合并/软换行
# （CODE/MATH 走原生控件，TOC/TABLE 为占位单 vline；HR 走普通文本路径，可承载
# 光标编辑——Typora 式 WYSIWYG：浏览态横线、激活态显示 --- 源码）
FENCE_BLOCK_TYPES: tuple[BlockType, ...] = (
    BlockType.CODE,
    BlockType.MATH,
    BlockType.TOC,
    BlockType.TABLE,
)


def is_fence(line: Line) -> bool:
    """围栏块判断：CODE / MATH / TOC / TABLE（HR 走普通文本路径，可承载光标）。"""
    return line.block_type in FENCE_BLOCK_TYPES



def outer_whitespace_padding(
    line_raw: str, segments: Sequence[Segment]
) -> tuple[int, int] | None:
    """段 raw 拼接相对 line.raw 仅缺首/尾空白时，返回 (首部剥离字符数, 尾部剥离字符数)。

    `parse_inline` 按既有语义剥离行首/行尾 ASCII 空白（不进入段树、渲染也不显示），
    因此行 segments 的拼接会比 line.raw 短。此时光标偏移/raw→flat 映射应把这些
    不可见空白按零宽处理（贴到内容首/尾同一像素），而不是把整行按正文字体重测——
    后者会让行内代码等异字体段的宽度与渲染分家，点击右侧文本/光标定位随之漂移。

    Returns:
        (leading, trailing) 剥离字符数；不满足「仅首尾空白差异」时返回 None
        （调用方回退旧兜底）。
    """
    joined = "".join(seg.raw for seg in segments)
    if not joined or len(joined) >= len(line_raw):
        return None
    start = 0
    while True:
        idx = line_raw.find(joined, start)
        if idx < 0:
            return None
        lead = line_raw[:idx]
        trail = line_raw[idx + len(joined):]
        if not lead.strip() and not trail.strip():
            return (len(lead), len(trail))
        start = idx + 1


def line_raw(line: Line) -> str:
    """整行 Markdown 源码（line.raw 优先，回退段 raw 拼接）。"""
    return line.raw or "".join(s.raw for s in line.segments)

# 块级前缀段（# / - / >）：渲染态透明、编辑态灰色
PREFIX_SEGTYPES: tuple[SegType, ...] = (
    SegType.HEADING_PREFIX,
    SegType.LIST_PREFIX,
    SegType.QUOTE_PREFIX,
)

# 等宽字体段：codespan / code / inline_math / math
MONO_SEGTYPES: tuple[SegType, ...] = (
    SegType.CODESPAN,
    SegType.CODE,
    SegType.INLINE_MATH,
    SegType.MATH,
)

# 包裹型段（包裹器）的开闭标记，用于 raw 重建与显示拆分
WRAP_SYNTAX: dict[SegType, tuple[str, str]] = {
    SegType.STRONG: ("**", "**"),
    SegType.EMPHASIS: ("*", "*"),
    SegType.CODESPAN: ("`", "`"),
    SegType.STRIKE: ("~~", "~~"),
    SegType.HIGHLIGHT: ("==", "=="),
    SegType.SUPERSCRIPT: ("^", "^"),
    SegType.SUBSCRIPT: ("~", "~"),
    SegType.INLINE_MATH: ("$", "$"),  # 行内公式 $...$
}

# split_seg_for_display 用的单字符包裹映射（key 为单一包裹器 SegType）
_WRAP_CHAR: dict[SegType, str] = {
    SegType.STRONG: "**",
    SegType.EMPHASIS: "*",
    SegType.STRIKE: "~~",
    SegType.HIGHLIGHT: "==",
    SegType.SUPERSCRIPT: "^",
    SegType.SUBSCRIPT: "~",
}


def display_text(seg: Segment) -> str:
    """渲染态展示文本。

    规则：
    - HEADING_PREFIX / QUOTE_PREFIX：渲染态透明（返回 ""），由颜色/边框区分
    - LIST_PREFIX：无序标记渲染为圆点 "•  "；有序保留 "N. "；任务项返回 ""
    - IMAGE：返回 alt 文本或占位符
    - LINK：返回链接文本或 url 或占位符
    - 其余：返回 seg.text

    与 segment_view._display_text、parser._seg_display_text 行为完全一致。
    """
    t = seg.seg_type
    if t == SegType.HEADING_PREFIX:
        return ""
    if t == SegType.QUOTE_PREFIX:
        return ""
    if t == SegType.LIST_PREFIX:
        raw = seg.raw.lstrip()
        if raw and raw[0] in "-*+":
            rest = raw[1:].lstrip()
            if rest[:3] in ("[ ]", "[x]", "[X]"):
                return ""
            return "•  "
        return raw
    if t in PREFIX_SEGTYPES:
        return seg.raw
    if t == SegType.IMAGE:
        return seg.text or "🖼"
    if t == SegType.LINK:
        return seg.text or seg.url or "链接"
    return seg.text


def _split_codespan_for_display(
    raw: str, display: str
) -> list[tuple[str, bool]]:
    """拆分行内代码段：返回 [(text, is_marker), ...]，各 piece 长度之和恒等于 raw。

    - 支持任意长度的反引号围栏（`` ``co`de`` ``）与 CommonMark 首尾填充空白
      （`` ` x ` ``）：围栏与填充空白都是标记（折叠态零宽，编辑态灰色可见），
      只有 `display`（规范化后的展示内容）是内容片段。
    - **长度守恒**是本函数的核心契约：raw 的每个字符必须恰好落入一个 piece，
      否则 `_line_raw_offsets_x` / `raw_to_flat` 的逐字符映射会错位。
    - 无法识别围栏结构时退回整段内容（仍然守恒）。
    """
    if not raw.startswith("`"):
        return [(raw, False)]
    opening = len(raw) - len(raw.lstrip("`"))
    closing = len(raw) - len(raw.rstrip("`"))
    if opening <= 0 or closing != opening or len(raw) < 2 * opening:
        return [(raw, False)]
    fence = raw[:opening]
    inner = raw[opening : len(raw) - opening]
    if not inner:
        return [(raw, True)]
    pos = inner.find(display) if display else 0
    if pos < 0:
        return [(fence, True), (inner, False), (fence, True)]
    lead = inner[:pos]
    trail = inner[pos + len(display) :]
    if lead.strip() or trail.strip():
        return [(fence, True), (inner, False), (fence, True)]
    pieces: list[tuple[str, bool]] = []
    prefix = fence + lead
    if prefix:
        pieces.append((prefix, True))
    if display:
        pieces.append((display, False))
    suffix = trail + fence
    if suffix:
        pieces.append((suffix, True))
    return pieces or [(raw, False)]


def split_seg_for_display(
    seg: Segment, cursor_local: int | None = None
) -> list[tuple[str, bool]]:
    """把段拆成 [(text, is_marker), ...]，用于 Typora 式渲染态展示。

    is_marker=True 的部分在 Typora 模式下可透明/灰色切换；
    is_marker=False 的部分为内容，按段样式渲染。

    cursor_local：光标在段内 raw 的偏移（0..len(raw)）；None=浏览态/偏移测量态。
    LINK/IMAGE 的 URL 子段：始终返回非空（url_part），由调用方决定渲染方式。
    - 光标在段内（cursor_local=int）：URL 灰色可见（编辑链接需看到完整语法）。
    - cursor_local=None：URL 作为 marker，渲染层对 marker 零宽度处理（浏览态折叠）。
    """
    raw = seg.raw
    if not raw:
        return []

    t = seg.seg_type

    if t in PREFIX_SEGTYPES:
        return [(raw, True)]

    if t == SegType.ALIGN_MARKER:
        # 对齐标记与其它行内语法标记同口径：浏览态折叠零宽，光标进入标记段时
        # 灰色可见（可编辑 / 可删除）。行级对齐效果由 line_alignment 决定。
        return [(raw, True)]

    if t == SegType.INLINE_MATH:
        if len(raw) >= 2 and raw[0] == "$" and raw[-1] == "$":
            return [("$", True), (raw[1:-1], False), ("$", True)]
        return [(raw, False)]

    if t == SegType.CODESPAN:
        return _split_codespan_for_display(raw, seg.text)

    if t == SegType.LINK:
        if raw.startswith("[") and raw.endswith(")") and "](" in raw:
            idx = raw.index("](")
            text_part = raw[1:idx]
            url_part = raw[idx + 2:-1]
            # 光标在段内时 URL 始终可见（编辑链接需看到完整语法，避免 URL 被折叠）
            # 与 pixel_layout 偏移测量一致（光标在段内时 measure_text_offsets 测完整 raw 含 URL）
            # cursor_local=None（偏移测量/选区高亮）：URL 作为 marker，由调用方决定是否渲染
            return [("[", True), (text_part, False), ("](", True), (url_part, True), (")", True)]
        return [(raw, False)]

    if t == SegType.IMAGE:
        if raw.startswith("![") and raw.endswith(")") and "](" in raw:
            idx = raw.index("](")
            alt_part = raw[2:idx]
            url_part = raw[idx + 2:-1]
            return [("![", True), (alt_part, False), ("](", True), (url_part, True), (")", True)]
        return [(raw, False)]

    marks = seg.marks or ()
    if not marks and t in _WRAP_CHAR:
        marks = (t,)
    if marks:
        prefix = "".join(_WRAP_CHAR[m] for m in marks)
        suffix = "".join(_WRAP_CHAR[m] for m in reversed(marks))
        if prefix and raw.startswith(prefix) and raw.endswith(suffix) and len(raw) >= len(prefix) + len(suffix):
            content = raw[len(prefix):len(raw) - len(suffix)] if suffix else raw[len(prefix):]
            return [(prefix, True), (content, False), (suffix, True)]
        return [(raw, False)]

    return [(raw, False)]


# ---------------------------------------------------------------------------
# 自定义文本对齐（行级）：标记识别与位置计算
# ---------------------------------------------------------------------------

def _content_segments(segments: Sequence[Segment]) -> list[Segment]:
    """去掉行首块级前缀段（标题 / 列表 / 引用）后的内容段列表。"""
    idx = 0
    while idx < len(segments) and segments[idx].seg_type in PREFIX_SEGTYPES:
        idx += 1
    return list(segments[idx:])


def _align_marker_role(seg: Segment) -> str:
    """对齐标记段角色：'open'（:< / :>）、'close'（<: / >:）、''（非标记 / 非法）。"""
    if seg.seg_type != SegType.ALIGN_MARKER:
        return ""
    raw = seg.raw or ""
    if len(raw) != 2:
        return ""
    if raw[0] == ":" and raw[1] in "<>":
        return "open"
    if raw[1] == ":" and raw[0] in "<>":
        return "close"
    return ""


def alignment_from_segments(segments: Sequence[Segment]) -> str:
    """从行段列表识别「整行被一对对齐标记包裹」的对齐方式；否则返回 ""。

    只有当最外层的一对标记完整包裹该行全部内容（忽略块级前缀）时才认定为
    行级对齐；标记只包住行内一部分文本时不改变整行对齐（标记仍按语法折叠）。
    """
    content = _content_segments(segments)
    if len(content) < 3:
        return ""
    stack: list[int] = []
    top_pairs: list[tuple[int, int]] = []
    for idx, seg in enumerate(content):
        role = _align_marker_role(seg)
        if role == "open":
            stack.append(idx)
        elif role == "close":
            if not stack:
                return ""
            opener = stack.pop()
            top_pairs.append((opener, idx))
        elif seg.seg_type == SegType.ALIGN_MARKER:
            return ""
    if stack:
        return ""
    outer = (0, len(content) - 1)
    if not any(pair == outer for pair in top_pairs):
        return ""
    open_seg, close_seg = content[0], content[-1]
    return alignment_for_markers(open_seg.raw, close_seg.raw) or ""


def line_alignment(line: Line) -> str:
    """行级文本对齐方式（left / right / justify / center）；未对齐返回 ""。"""
    return alignment_from_segments(line.segments)


def line_alignment_span(
    line: Line,
) -> tuple[str, int, int, int, int] | None:
    """行级对齐标记在行源码中的位置。

    Returns:
        ``(align, open_start, content_start, content_end, close_end)``；
        整行未被对齐标记完整包裹（或标记位置无法在源码中定位）时返回 None。
        偏移均为``line.raw``（= ``line_raw(line)``）中的字符偏移。
    """
    align = line_alignment(line)
    if not align:
        return None
    segments = list(line.segments)
    prefix_len = 0
    idx = 0
    while idx < len(segments) and segments[idx].seg_type in PREFIX_SEGTYPES:
        prefix_len += len(segments[idx].raw or "")
        idx += 1
    content = segments[idx:]
    if len(content) < 3:
        return None
    open_marker = content[0].raw or ""
    close_marker = content[-1].raw or ""
    raw = line_raw(line)
    open_start = raw.find(open_marker, prefix_len)
    if open_start < 0:
        return None
    content_start = open_start + len(open_marker)
    close_start = raw.rfind(close_marker, content_start)
    if close_start < content_start:
        return None
    return (align, open_start, content_start, close_start, close_start + len(close_marker))


def line_content_bounds(line: Line) -> tuple[int, int]:
    """行内容的 raw 区间：跳过块级前缀段与首尾 ASCII 空白。"""
    segments = list(line.segments)
    prefix_len = 0
    idx = 0
    while idx < len(segments) and segments[idx].seg_type in PREFIX_SEGTYPES:
        prefix_len += len(segments[idx].raw or "")
        idx += 1
    raw = line_raw(line)
    start = min(prefix_len, len(raw))
    end = len(raw)
    while start < end and raw[start] in " 	":
        start += 1
    while end > start and raw[end - 1] in " 	":
        end -= 1
    return (start, end)
