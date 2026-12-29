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
- align_segments_to_raw(line_raw, segments)：段 ↔ 整行源码的空白容差对齐（光标/映射唯一坐标口）
- line_alignment(line) -> str：本行生效的块级文本对齐（left/center/right/justify，无则 ""）
- align_gutter(line) -> float：本行左侧对齐槽宽度（px，0=不设槽；容器内正文流行才有）
- leading_prefix_segments(line) / leading_prefix_len(line)：行首全部块级前缀段 / 总长度
  （提示卡正文的嵌套行级语法有「引用前缀 + 内层标题 / 列表前缀」两个前缀段）
- quote_prefix_segment(line) / quote_prefix_raw(line)：行首引用前缀段 / 源码
- inner_prefix_segment(line) / inner_prefix_raw(line)：引用前缀之后的内层块前缀
- list_indent_px(line)：列表缩进宽度（px，提示卡内嵌套列表与普通列表同源）

消除重复：原先 _PREFIX_SEGTYPES / _WRAP_CHAR / _WRAP_MAP / _WRAP_SYNTAX /
_display_text / _seg_display_text / _split_seg_for_display 在 parser.py、
segment_view.py、rendered_line.py、editor.py 多处重复定义，此处统一。
FENCE_BLOCK_TYPES 统一 editor.py _FENCE_BLOCKS 与 pixel_layout.py
_FENCE_BLOCK_TYPES 两处重复定义。所有视图与解析层都从此处导入，保证一致。
line_raw / is_fence 从 editor.py 模块级函数迁入，供 parser/selection、
views/_editor_helpers 等无循环依赖复用（editor.py 反向导入）。
"""

from collections.abc import Sequence

from cs_text_editor.html_image import split_html_image_display
from cs_text_editor.models.document import BlockType, Line, Segment, SegType
from cs_text_editor.text_align import ALIGN_GUTTER_W
from cs_text_editor.utils.wiki_syntax import iter_wiki_pieces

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


def outer_whitespace_padding(line_raw: str, segments: Sequence[Segment]) -> tuple[int, int] | None:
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
        trail = line_raw[idx + len(joined) :]
        if not lead.strip() and not trail.strip():
            return (len(lead), len(trail))
        start = idx + 1


def line_raw(line: Line) -> str:
    """整行 Markdown 源码（line.raw 优先，回退段 raw 拼接）。"""
    return line.raw or "".join(s.raw for s in line.segments)


def align_segments_to_raw(
    line_raw_text: str, segments: Sequence[Segment]
) -> tuple[tuple[int, int], ...] | None:
    """把各段源码对齐回整行源码中的字符区间（只允许跳过空白字符）。

    解析器会剥离内容首尾空白（``parse_inline``）或规范化前缀空白，导致
    ``"".join(seg.raw)`` 可能比 ``line.raw`` 短。光标测量 / raw→flat 映射
    不能因此退化成按整行 raw 重测（那会把隐藏前缀、行内代码等按正文字体
    混算，光标位置随即漂移）；本函数给出每段在 ``line_raw_text`` 中的
    实际 ``(start, end)`` 区间，间隙只接受空白字符，非空白差异返回 None
    （如代码块围栏等结构性差异，由调用方保留旧兜底）。

    Returns:
        与 ``segments`` 等长的区间元组；无法仅用空白解释差异时返回 None。
    """
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(line_raw_text)
    for seg in segments:
        sraw = seg.raw
        if not sraw:
            spans.append((pos, pos))
            continue
        idx = pos
        while True:
            if line_raw_text.startswith(sraw, idx):
                break
            if idx < n and line_raw_text[idx].isspace():
                idx += 1
                continue
            return None
        end = idx + len(sraw)
        spans.append((idx, end))
        pos = end
    tail = line_raw_text[pos:]
    if tail and not tail.isspace():
        return None
    return tuple(spans)


# ---------------------------------------------------------------------------
# 行首块级前缀（引用前缀 + 内层标题 / 列表前缀）
# ---------------------------------------------------------------------------
#
# 提示卡正文行支持行级语法嵌套：`> - [ ] 任务` 的 segments 是
# `[QUOTE_PREFIX("> "), LIST_PREFIX("- [ ] "), ...行内段]`。行级块类型
# （标题 / 列表 / 任务）落在 line.block_type / level / task 上，引用前缀只
# 作为"外层容器"保留在段列表最前面。下列纯函数是「行首前缀」的唯一读取口：
# 渲染、测量、光标、编辑动作共用，避免各处再写死 segments[0]。

#: 列表每级缩进（px，渲染 / 测量 / 提示卡内嵌套共用）。
LIST_INDENT_PX: float = 20.0


def leading_prefix_segments(line: Line) -> tuple[Segment, ...]:
    """行首连续的块级前缀段（引用前缀 + 内层标题 / 列表前缀）。

    普通行至多一个前缀段；提示卡正文里的嵌套行级语法有两个（引用前缀在外、
    标题 / 列表前缀在内）。返回顺序与 segments 一致。
    """
    prefixes: list[Segment] = []
    for seg in line.segments or ():
        if seg.seg_type in PREFIX_SEGTYPES:
            prefixes.append(seg)
        else:
            break
    return tuple(prefixes)


def leading_prefix_len(line: Line) -> int:
    """行首全部块级前缀段的源码长度之和（内容起点 raw 偏移）。"""
    return sum(len(seg.raw) for seg in leading_prefix_segments(line))


def quote_prefix_segment(line: Line) -> Segment | None:
    """行首引用前缀段（``QUOTE_PREFIX``），没有则返回 None。"""
    segs = line.segments or ()
    if segs and segs[0].seg_type == SegType.QUOTE_PREFIX:
        return segs[0]
    return None


def quote_prefix_raw(line: Line) -> str:
    """行首引用前缀源码（无则空串）；提示卡嵌套行用它保留外层 ``> ``。"""
    seg = quote_prefix_segment(line)
    return seg.raw if seg is not None else ""


def inner_prefix_segment(line: Line) -> Segment | None:
    """引用前缀之后的内层块前缀段（标题 / 列表），没有则返回 None。"""
    segs = line.segments or ()
    idx = 1 if segs and segs[0].seg_type == SegType.QUOTE_PREFIX else 0
    if idx < len(segs) and segs[idx].seg_type in (
        SegType.HEADING_PREFIX,
        SegType.LIST_PREFIX,
    ):
        return segs[idx]
    return None


def inner_prefix_raw(line: Line) -> str:
    """内层块前缀源码（标题 ``# `` / 列表 ``- [ ] ``），没有则空串。"""
    seg = inner_prefix_segment(line)
    return seg.raw if seg is not None else ""


def list_indent_px(line: Line) -> float:
    """列表缩进宽度（px）：仅无序 / 有序 / 任务列表行有值，其余 0。"""
    if line.block_type in (BlockType.LIST_UO, BlockType.LIST_O):
        return float(line.level or 0) * LIST_INDENT_PX
    return 0.0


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
    - IMAGE：返回 alt 文本或占位符（Markdown / HTML 图片一致）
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


def _split_codespan_for_display(raw: str, display: str) -> list[tuple[str, bool]]:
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


def split_seg_for_display(seg: Segment, cursor_local: int | None = None) -> list[tuple[str, bool]]:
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

    if t == SegType.TEXT and not (seg.marks or ()):
        # 纯文本段：按 Wiki 语法（[[链接]] / ![[嵌入]] / #标签）切分，
        # 浏览态折叠括号等标记、保留可读文本；与像素测量共用同一份片段口径。
        return [(piece.text, piece.hidden) for piece in iter_wiki_pieces(raw)]

    if t in PREFIX_SEGTYPES:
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
            url_part = raw[idx + 2 : -1]
            # 光标在段内时 URL 始终可见（编辑链接需看到完整语法，避免 URL 被折叠）
            # 与 pixel_layout 偏移测量一致（光标在段内时 measure_text_offsets 测完整 raw 含 URL）
            # cursor_local=None（偏移测量/选区高亮）：URL 作为 marker，由调用方决定是否渲染
            return [("[", True), (text_part, False), ("](", True), (url_part, True), (")", True)]
        return [(raw, False)]

    if t == SegType.IMAGE:
        if raw.startswith("<"):
            pieces = split_html_image_display(raw)
            if pieces is not None:
                return pieces
            return [(raw, True)]
        if raw.startswith("![") and raw.endswith(")") and "](" in raw:
            idx = raw.index("](")
            alt_part = raw[2:idx]
            url_part = raw[idx + 2 : -1]
            return [("![", True), (alt_part, False), ("](", True), (url_part, True), (")", True)]
        return [(raw, False)]

    marks = seg.marks or ()
    if not marks and t in _WRAP_CHAR:
        marks = (t,)
    if marks:
        prefix = "".join(_WRAP_CHAR[m] for m in marks)
        suffix = "".join(_WRAP_CHAR[m] for m in reversed(marks))
        if (
            prefix
            and raw.startswith(prefix)
            and raw.endswith(suffix)
            and len(raw) >= len(prefix) + len(suffix)
        ):
            content = raw[len(prefix) : len(raw) - len(suffix)] if suffix else raw[len(prefix) :]
            return [(prefix, True), (content, False), (suffix, True)]
        return [(raw, False)]

    return [(raw, False)]


def line_alignment(line: Line) -> str:
    """本行生效的块级文本对齐方式（left / center / right / justify）；未对齐返回 ""。

    值由块级 HTML 容器语法（``<div align="…">`` / ``</div>``）经
    ``parser.block.apply_text_align_context`` 整篇解析后写入 ``line.text_align``；
    对齐标签行恒为 ""。
    """
    return getattr(line, "text_align", "") or ""


#: 左侧对齐槽适用的行类型：正文流里参与文本对齐的行（代码块 / 公式 / 表格等
#: 自管理岛屿不设槽，它们按整块排版、不随容器对齐）。
ALIGN_GUTTER_BLOCK_TYPES: tuple[BlockType, ...] = (
    BlockType.PARAGRAPH,
    BlockType.HEADING,
    BlockType.LIST_UO,
    BlockType.LIST_O,
    BlockType.QUOTE,
    BlockType.BLANK,
)


def align_gutter(line: Line) -> float:
    """本行左侧对齐槽宽度（px）：0 表示不设槽。

    对齐容器内（``line.text_align`` 非空）的正文流行为整块统一留一条窄槽
    （``ALIGN_GUTTER_W``），保证同一容器内各行文字起点一致；槽内只在对齐块
    首行显示轻量对齐图标（渲染层另由 ``align_mark`` prop 提供），其余行为空占位。
    测量侧（``pixel_layout._block_padding`` 的 left_pad）与渲染侧（``wrap_block``
    的 gutter 列）共用本函数，保证换行 / 命中 / 光标口径一致。
    """
    if not getattr(line, "text_align", ""):
        return 0.0
    if line.block_type not in ALIGN_GUTTER_BLOCK_TYPES:
        return 0.0
    return float(ALIGN_GUTTER_W)
