"""段级渲染：把 Segment 转为可点击的 TextSpan（渲染态）。

设计原则：
- 渲染态用 TextSpan 参与 Text 的整体排版（自动换行，符合阅读习惯）。
- 段显示拆分（标记 vs 内容）与段类型常量已抽到 utils/segment_helpers，
  本模块仅保留与样式/主题强相关的渲染逻辑（segment_to_span /
  segment_to_spans_partial / raw_to_visible_spans），避免与 utils 层重复。

依赖项：
- models：BlockType / Line / SegType / Segment
- styles：_current_colors / block_weight / heading_text_color / list_color_level /
  prefix_style / segment_style
- utils.segment_helpers：PREFIX_SEGTYPES / display_text / split_seg_for_display
  （段类型常量与显示拆分）

对外接口：
- segment_to_span(...)：单段 → TextSpan（含点击激活）
- segment_to_spans_partial(...)：段内字符级高亮拆分（向外选区）
- raw_to_visible_spans(...)：整行 → Typora 式可见 TextSpan 列表
- decorate_date_spans(...)：给日期 / 日期时间文本叠加浅蓝底色（纯装饰）
- selection_highlight_bg()：向外选区高亮背景色
"""

from collections.abc import Callable
from dataclasses import replace

import ui

from cs_text_editor.models.document import BlockType, Line, Segment, SegType
from cs_text_editor.services import url_ops
from cs_text_editor.styles import (
    Colors,
    _current_colors,
    block_weight,
    heading_text_color,
    list_color_level,
    prefix_style,
    segment_style,
)
from cs_text_editor.utils.date_syntax import (
    DateHighlightConfig,
    active_date_highlight,
    iter_date_runs,
)
from cs_text_editor.utils.segment_helpers import (
    PREFIX_SEGTYPES,
    display_text,
    leading_prefix_segments,
    split_seg_for_display,
)
from cs_text_editor.utils.wiki_syntax import WikiPiece, iter_wiki_pieces

#: 上下标内容 span 的语义标记（写入 TextSpan.data，供渲染层做垂直偏移叠层）。
SCRIPT_SPAN_SUPERSCRIPT: str = "cs-script-superscript"
SCRIPT_SPAN_SUBSCRIPT: str = "cs-script-subscript"
SCRIPT_SPAN_KINDS: tuple[str, ...] = (SCRIPT_SPAN_SUPERSCRIPT, SCRIPT_SPAN_SUBSCRIPT)


def _script_span_data(seg: Segment) -> str | None:
    """段是否为上标 / 下标（含组合格式 marks），返回对应 span 语义标记。"""
    marks = seg.marks or ()
    if seg.seg_type == SegType.SUPERSCRIPT or SegType.SUPERSCRIPT in marks:
        return SCRIPT_SPAN_SUPERSCRIPT
    if seg.seg_type == SegType.SUBSCRIPT or SegType.SUBSCRIPT in marks:
        return SCRIPT_SPAN_SUBSCRIPT
    return None


def _open_link_url(url: str) -> None:
    """在系统浏览器中打开链接，不进入段级编辑（委托 services.url_ops 统一入口）。"""
    url_ops.open_url(url)


def _click_activate(
    on_activate: Callable[[int], None], seg_idx: int
) -> Callable[[ui.ft.ControlEvent], None]:
    """返回「点击激活该段」的回调（段下标显式绑定）。"""

    def handler(e: ui.ft.ControlEvent) -> None:
        on_activate(seg_idx)

    return handler


def segment_to_span(
    seg: Segment,
    seg_idx: int,
    on_activate: Callable[[int], None] | None,
    base_size: int,
    heading_level: int = 0,
    highlight_bg: str | None = None,
) -> ui.TextSpan:
    """渲染态：段 -> TextSpan（可点击激活）。on_activate=None 时不绑定 on_click。

    heading_level > 0 时覆盖文字颜色为标题级别色（红橙绿青蓝紫）。
    无序列表前缀圆点按缩进级别复用同一套色阶。
    highlight_bg 非 None 时注入 bgcolor（用于向外选区高亮），覆盖段自身 bgcolor。

    **超链接不在 span 上绑「单击打开浏览器」**：普通左键在任何状态下都应定位
    编辑光标（Typora 式），Ctrl+左键才打开链接——判定与打开统一由点击入口做
    （编辑器行走 views._line_helpers._open_link_if_ctrl；表格单元格走
    table_view 传入的 Ctrl 感知点击回调）。这里只保留 URL tooltip 预览。
    """
    c = _current_colors()  # 当前主题颜色（亮/暗）
    style = (
        prefix_style(seg, base_size)
        if seg.seg_type in PREFIX_SEGTYPES
        else segment_style(seg, base_size)
    )
    if seg.seg_type == SegType.LIST_PREFIX:
        raw = seg.raw.lstrip()
        if raw and raw[0] in "-*+":
            lvl = list_color_level(seg.level)
            style = ui.TextStyle(
                size=style.size,
                weight=style.weight,
                color=c.heading_colors.get(lvl, c.muted),
                italic=style.italic,
                font_family=style.font_family,
                font_family_fallback=style.font_family_fallback,
                decoration=style.decoration,
                bgcolor=highlight_bg if highlight_bg is not None else style.bgcolor,
            )
    elif highlight_bg is not None:
        # 非 LIST_PREFIX 分支：若需高亮，覆盖 bgcolor
        style = ui.TextStyle(
            size=style.size,
            weight=style.weight,
            color=style.color,
            italic=style.italic,
            font_family=style.font_family,
            font_family_fallback=style.font_family_fallback,
            decoration=style.decoration,
            bgcolor=highlight_bg,
        )
    if heading_level > 0:
        is_strong = seg.seg_type == SegType.STRONG or SegType.STRONG in (seg.marks or ())
        weight = ui.FontWeight.BOLD if is_strong else block_weight(BlockType.HEADING, heading_level)
        style = ui.TextStyle(
            size=style.size,
            weight=weight,
            color=heading_text_color(heading_level, c),
            italic=style.italic,
            font_family=style.font_family,
            font_family_fallback=style.font_family_fallback,
            decoration=style.decoration,
            bgcolor=highlight_bg if highlight_bg is not None else style.bgcolor,
        )
    kwargs: dict = {"text": display_text(seg), "style": style}
    script_kind = _script_span_data(seg)
    if script_kind is not None:
        kwargs["data"] = script_kind
    if seg.seg_type == SegType.LINK and seg.url:
        # 悬停显示完整 URL（Typora 式链接预览）。Flet TextSpan.tooltip 底层
        # 依赖 Flutter TextSpan.tooltip，若该版本不支持则静默无效，不影响功能。
        kwargs["tooltip"] = seg.url
    elif on_activate is not None:
        kwargs["on_click"] = _click_activate(on_activate, seg_idx)
    return ui.TextSpan(**kwargs)


def selection_highlight_bg() -> str:
    """向外选区高亮背景色（主题相关）。"""
    c = _current_colors()
    return ui.Colors.with_opacity(0.22, c.link)


def segment_to_spans_partial(
    seg: Segment,
    seg_idx: int,
    on_activate: Callable[[int], None] | None,
    base_size: int,
    heading_level: int,
    hl_start_local: int,
    hl_end_local: int,
    keep_markers: bool = False,
) -> list[ui.TextSpan]:
    """渲染段为多个 TextSpan，在 hl_start_local/hl_end_local 处做字符级高亮拆分。

    用于向外选区部分覆盖某内容段时，只高亮选中部分而非整段。
    hl_start_local/hl_end_local 为段内 raw 偏移（0 <= start < end <= len(raw)）。
    前缀段（HEADING_PREFIX/LIST_PREFIX/QUOTE_PREFIX）不做拆分，整段高亮。

    keep_markers=True：保留段语法标记（链接的 `[` `](url)`、包裹段的 `**` 等）
    并按 raw 字符参与高亮。编辑光标在段内时选区渲染必须开启——与
    `_line_raw_offsets_x` 的测量口径一致，否则拖选瞬间标记折叠会切换成渲染态、
    文本宽度跳变导致选区错位/无法选中（尤其超链接含 URL，跳动最大）。
    超链接不绑定点击（同 `segment_to_span`：单击定位光标，Ctrl+左键由入口打开）。
    """
    c = _current_colors()
    hl_bg = selection_highlight_bg()

    # 前缀段：浏览态折叠 → 整段高亮（display 文本）。
    # keep_markers=True（编辑态该前缀可见：光标在段内 / 标题行光标在本行）→
    # 与 raw_to_visible_spans 一致按 raw 原样渲染，被选区覆盖的字符加高亮底色
    # （否则拖选标题行时 `## ` 消失 → 整行看起来切回渲染态）。
    if seg.seg_type in PREFIX_SEGTYPES:
        if keep_markers:
            ps = prefix_style(seg, base_size)
            style = ui.TextStyle(
                size=ps.size,
                weight=ps.weight,
                color=c.muted,
                italic=ps.italic,
                font_family=ps.font_family,
                font_family_fallback=ps.font_family_fallback,
            )
            raw = seg.raw or ""
            n = len(raw)
            s0 = max(0, min(hl_start_local, n))
            e0 = max(0, min(hl_end_local, n))
            out: list[ui.TextSpan] = []
            if s0 > 0:
                out.append(ui.TextSpan(text=raw[:s0], style=style))
            if e0 > s0:
                out.append(
                    ui.TextSpan(
                        text=raw[s0:e0],
                        style=ui.TextStyle(
                            size=style.size,
                            weight=style.weight,
                            color=style.color,
                            italic=style.italic,
                            font_family=style.font_family,
                            font_family_fallback=style.font_family_fallback,
                            bgcolor=hl_bg,
                        ),
                    )
                )
            if e0 < n:
                out.append(ui.TextSpan(text=raw[e0:], style=style))
            return out
        return [
            segment_to_span(
                seg,
                seg_idx,
                on_activate,
                base_size,
                heading_level,
                highlight_bg=hl_bg,
            )
        ]

    # 基础样式（不含 highlight_bg）
    base_style = segment_style(seg, base_size)

    # 标题级别覆盖
    if heading_level > 0:
        is_strong = seg.seg_type == SegType.STRONG or SegType.STRONG in (seg.marks or ())
        weight = ui.FontWeight.BOLD if is_strong else block_weight(BlockType.HEADING, heading_level)
        base_style = ui.TextStyle(
            size=base_style.size,
            weight=weight,
            color=heading_text_color(heading_level, c),
            italic=base_style.italic,
            font_family=base_style.font_family,
            font_family_fallback=base_style.font_family_fallback,
            decoration=base_style.decoration,
            bgcolor=base_style.bgcolor,
        )

    # 高亮样式 = 基础样式 + highlight bgcolor
    hl_style = ui.TextStyle(
        size=base_style.size,
        weight=base_style.weight,
        color=base_style.color,
        italic=base_style.italic,
        font_family=base_style.font_family,
        font_family_fallback=base_style.font_family_fallback,
        decoration=base_style.decoration,
        bgcolor=hl_bg,
    )

    # 标记样式（编辑态标记灰色，与 raw_to_visible_spans 一致）
    marker_style = ui.TextStyle(
        size=base_style.size,
        weight=base_style.weight,
        color=c.muted,
        italic=base_style.italic,
        font_family=base_style.font_family,
        font_family_fallback=base_style.font_family_fallback,
    )
    marker_hl_style = ui.TextStyle(
        size=base_style.size,
        weight=base_style.weight,
        color=c.muted,
        italic=base_style.italic,
        font_family=base_style.font_family,
        font_family_fallback=base_style.font_family_fallback,
        bgcolor=hl_bg,
    )

    # on_click 处理：超链接不绑点击（打开判定在点击入口做，见 segment_to_span）
    on_click = None
    if seg.seg_type != SegType.LINK and on_activate is not None:
        on_click = _click_activate(on_activate, seg_idx)
    script_kind = _script_span_data(seg)

    def _mk_span(
        text: str, style: ui.TextStyle, attach_click: bool, is_marker: bool = False
    ) -> ui.TextSpan:
        kwargs: dict = {"text": text, "style": style}
        if attach_click and on_click is not None:
            kwargs["on_click"] = on_click
        if seg.seg_type == SegType.LINK and seg.url and not is_marker:
            kwargs["tooltip"] = seg.url
        if script_kind is not None and not is_marker:
            kwargs["data"] = script_kind
        return ui.TextSpan(**kwargs)

    pieces = split_seg_for_display(seg)
    spans: list[ui.TextSpan] = []
    raw_offset = 0  # 段内 raw 偏移

    for text, is_marker in pieces:
        piece_start = raw_offset
        piece_end = raw_offset + len(text)

        if is_marker and not keep_markers:
            # 标记在浏览态不显示，跳过（raw_offset 仍需推进以保持偏移对齐）
            raw_offset = piece_end
            continue

        normal_style = marker_style if is_marker else base_style
        selected_style = marker_hl_style if is_marker else hl_style
        # 标记不绑定点击激活，内容段才绑定（超链接此处不绑，见上）
        attach_click = not is_marker

        # 按高亮范围拆分
        inter_start = max(piece_start, hl_start_local)
        inter_end = min(piece_end, hl_end_local)

        if inter_start >= inter_end:
            # 不在高亮范围内
            spans.append(
                _mk_span(
                    text,
                    normal_style,
                    attach_click=attach_click,
                    is_marker=is_marker,
                )
            )
        else:
            # 部分或全部在高亮范围内：拆分为 before / highlight / after
            before_len = inter_start - piece_start
            in_len = inter_end - inter_start
            after_len = piece_end - inter_end

            if before_len > 0:
                spans.append(
                    _mk_span(
                        text[:before_len],
                        normal_style,
                        attach_click=attach_click,
                        is_marker=is_marker,
                    )
                )
            if in_len > 0:
                spans.append(
                    _mk_span(
                        text[before_len : before_len + in_len],
                        selected_style,
                        attach_click=attach_click,
                        is_marker=is_marker,
                    )
                )
            if after_len > 0:
                spans.append(
                    _mk_span(
                        text[before_len + in_len :],
                        normal_style,
                        attach_click=attach_click,
                        is_marker=is_marker,
                    )
                )

        raw_offset = piece_end

    # 兜底：无内容片（如 IMAGE 段被 split_seg_for_display 全标为 marker 时），
    # 回退为整段高亮 span
    if not spans:
        return [
            segment_to_span(
                seg,
                seg_idx,
                on_activate,
                base_size,
                heading_level,
                highlight_bg=hl_bg,
            )
        ]

    return spans


def _wiki_piece_style(
    piece: WikiPiece,
    base_style: ui.TextStyle,
    colors: Colors,
    *,
    active: bool,
) -> ui.TextStyle:
    """Wiki 语法片段 → 渲染样式：链接蓝、嵌入轻底色、标签胶囊感、分隔符弱化。"""
    kind = piece.kind
    if kind == "marker":
        return ui.TextStyle(
            size=base_style.size,
            weight=base_style.weight,
            color=colors.muted,
            italic=base_style.italic,
            font_family=base_style.font_family,
            font_family_fallback=base_style.font_family_fallback,
        )
    if kind in ("link", "alias"):
        return replace(base_style, color=colors.link)
    if kind in ("embed", "embed_alias"):
        return replace(
            base_style,
            color=colors.link,
            bgcolor=ui.Colors.with_opacity(0.10, colors.link),
            weight=ui.FontWeight.W_500,
        )
    if kind == "heading":
        return replace(base_style, color=colors.link)
    if kind in ("sep", "tag_hash"):
        return replace(base_style, color=colors.muted)
    if kind == "tag_name":
        return replace(
            base_style,
            color=colors.link,
            bgcolor=ui.Colors.with_opacity(0.08, colors.link),
            weight=ui.FontWeight.W_500,
        )
    return base_style


def _copy_span(span: ui.TextSpan, text: str, style: ui.TextStyle) -> ui.TextSpan:
    """复制 span 的附加属性（data / on_click / tooltip）并替换文本与样式。"""
    kwargs: dict[str, object] = {"text": text, "style": style}
    for attr in ("data", "on_click", "tooltip"):
        value = getattr(span, attr, None)
        if value is not None:
            kwargs[attr] = value
    return ui.TextSpan(**kwargs)


def decorate_date_spans(
    spans: list[ui.TextSpan],
    colors: Colors | None = None,
    config: DateHighlightConfig | None = None,
) -> list[ui.TextSpan]:
    """给日期 / 日期时间文本叠加浅蓝底色（纯装饰层：不改文本内容与长度）。

    - config：日期底色开关（默认取当前生效配置，由编辑器按 settings 同步）；
      两类都关闭时原样返回；
    - 仅处理尚无背景色的 span：行内代码 / 公式 / ==高亮== / 选区 / 搜索命中
      自带底色，优先级更高，不被日期底色覆盖；
    - 拆分保留 data / on_click / tooltip；样式除 bgcolor 外不变，因此像素测量、
      换行与光标偏移口径完全不受影响；
    - 幂等：日期 span 已带 bgcolor，再次调用不会重复拆分。
    """
    c = _current_colors() if colors is None else colors
    cfg = active_date_highlight() if config is None else config
    if not (cfg.date or cfg.datetime):
        return spans
    result: list[ui.TextSpan] = []
    for span in spans:
        text = span.text or ""
        style = span.style
        if style is None or style.bgcolor is not None or "-" not in text:
            result.append(span)
            continue
        runs = iter_date_runs(text, cfg)
        if not any(is_date for _part, is_date in runs):
            result.append(span)
            continue
        date_style = replace(style, bgcolor=c.date_bg)
        result.extend(
            _copy_span(span, part, date_style if is_date else style)
            for part, is_date in runs
        )
    return result


def raw_to_visible_spans(
    line: Line,
    base_size: int,
    cursor_raw_offset: int | None = None,
    heading_level: int = 0,
    skip_seg0: bool = False,
) -> list[ui.TextSpan]:
    """把一行的 segments 渲染为可见 TextSpan 列表（Typora 式 WYSIWYG）。

    - 光标不在段内：标记完全折叠（零宽度），仅显示 display_text 内容
      （标题 # 前缀消失、无序列表 - 渲染为 •、行内 ** ` 等标记不占位）
    - 光标在段内：逐 piece 渲染，标记变灰可见（Typora 式最小语法）
    - 内容部分按 segment_style 渲染（含标题级别覆盖、列表圆点色阶）
    - skip_seg0=True：跳过行首全部块级前缀段（任务行用 Checkbox 替代前缀；
      提示卡嵌套任务行有「引用前缀 + 列表前缀」两个前缀段）

    cursor_raw_offset=None 表示无光标（浏览态），所有段标记折叠。
    """
    c = _current_colors()
    spans: list[ui.TextSpan] = []
    raw_offset = 0
    seg_count = len(line.segments)
    skip_count = len(leading_prefix_segments(line)) if skip_seg0 else 0

    for seg_idx, seg in enumerate(line.segments):
        seg_start = raw_offset
        seg_end = raw_offset + len(seg.raw)

        # 任务行跳过前缀段（Checkbox 替代）
        if seg_idx < skip_count:
            raw_offset = seg_end
            continue
        is_last = seg_idx == seg_count - 1
        is_prefix = seg.seg_type in PREFIX_SEGTYPES

        # 光标是否在本段范围内（末段含右端点；块级前缀段段末尾即内容起点，
        # 光标落在边界上视为已离开前缀，避免引用/标题零宽前缀展开导致
        # caret 偏右；行内段含右端点，与 pixel_layout 一致）
        if cursor_raw_offset is None:
            cursor_in_seg = False
        elif is_last:
            cursor_in_seg = seg_start <= cursor_raw_offset <= seg_end
        elif is_prefix:
            cursor_in_seg = seg_start <= cursor_raw_offset < seg_end
        else:
            cursor_in_seg = seg_start <= cursor_raw_offset <= seg_end

        # 段基础样式
        if is_prefix:
            base_style = prefix_style(seg, base_size)
            # 无序列表圆点色阶
            if seg.seg_type == SegType.LIST_PREFIX:
                raw_ls = seg.raw.lstrip()
                if raw_ls and raw_ls[0] in "-*+":
                    lvl = list_color_level(seg.level)
                    base_style = ui.TextStyle(
                        size=base_style.size,
                        weight=base_style.weight,
                        color=c.heading_colors.get(lvl, c.muted),
                        italic=base_style.italic,
                        font_family=base_style.font_family,
                        font_family_fallback=base_style.font_family_fallback,
                        decoration=base_style.decoration,
                        bgcolor=base_style.bgcolor,
                    )
        else:
            base_style = segment_style(seg, base_size)
            # HR 激活态：---/***/___ 整体为语法标记，显示为 muted 灰色
            # （Typora 式语法字符淡化，与 # - > 前缀灰色设计语言一致；
            # 仅此渲染路径生效，浏览态走 line_view 横线分支不调用本函数）
            if line.block_type == BlockType.HR:
                base_style = ui.TextStyle(
                    size=base_style.size,
                    weight=base_style.weight,
                    color=c.muted,
                    italic=base_style.italic,
                    font_family=base_style.font_family,
                    font_family_fallback=base_style.font_family_fallback,
                    decoration=base_style.decoration,
                    bgcolor=base_style.bgcolor,
                )
            # 标题级别覆盖（颜色/字重）
            if heading_level > 0:
                is_strong = seg.seg_type == SegType.STRONG or SegType.STRONG in (seg.marks or ())
                weight = (
                    ui.FontWeight.BOLD
                    if is_strong
                    else block_weight(BlockType.HEADING, heading_level)
                )
                base_style = ui.TextStyle(
                    size=base_style.size,
                    weight=weight,
                    color=heading_text_color(heading_level, c),
                    italic=base_style.italic,
                    font_family=base_style.font_family,
                    font_family_fallback=base_style.font_family_fallback,
                    decoration=base_style.decoration,
                    bgcolor=base_style.bgcolor,
                )

        script_kind = _script_span_data(seg)
        if cursor_in_seg:
            # 光标在段内：逐 piece 渲染，标记变灰可见（Typora 式最小语法）
            # 传入段内光标偏移，使 LINK/IMAGE 的 URL 仅在光标落于 URL 子段时可见
            if seg.seg_type == SegType.TEXT and not (seg.marks or ()):
                for piece in iter_wiki_pieces(seg.raw):
                    if not piece.text:
                        continue
                    style = _wiki_piece_style(piece, base_style, c, active=True)
                    span_kwargs = {"text": piece.text, "style": style}
                    if piece.tooltip:
                        span_kwargs["tooltip"] = piece.tooltip
                    spans.append(ui.TextSpan(**span_kwargs))
            else:
                cursor_local = cursor_raw_offset - seg_start
                pieces = split_seg_for_display(seg, cursor_local=cursor_local)
                for text, is_marker in pieces:
                    if not text:
                        continue
                    if is_marker:
                        style = ui.TextStyle(
                            size=base_style.size,
                            weight=base_style.weight,
                            color=c.muted,
                            italic=base_style.italic,
                            font_family=base_style.font_family,
                            font_family_fallback=base_style.font_family_fallback,
                        )
                        spans.append(ui.TextSpan(text=text, style=style))
                    else:
                        span_kwargs: dict = {"text": text, "style": base_style}
                        if script_kind is not None:
                            span_kwargs["data"] = script_kind
                        if seg.seg_type == SegType.LINK and seg.url:
                            span_kwargs["tooltip"] = seg.url
                        spans.append(ui.TextSpan(**span_kwargs))
        else:
            # 光标不在段内：标记折叠，仅显示 display_text（零宽度标记）
            # HEADING_PREFIX 例外：光标在本行任意位置时显示 # 前缀（Typora 式：
            # 编辑标题行时可见 # 号，用户可编辑标题级别）
            if seg.seg_type == SegType.HEADING_PREFIX and cursor_raw_offset is not None:
                pieces = split_seg_for_display(seg, cursor_local=None)
                for text, _is_marker in pieces:
                    if not text:
                        continue
                    style = ui.TextStyle(
                        size=base_style.size,
                        weight=base_style.weight,
                        color=c.muted,
                        italic=base_style.italic,
                        font_family=base_style.font_family,
                        font_family_fallback=base_style.font_family_fallback,
                    )
                    spans.append(ui.TextSpan(text=text, style=style))
            elif seg.seg_type == SegType.TEXT and not (seg.marks or ()):
                # 浏览态 Wiki 语法：折叠 [[ ]] 等标记，链接名 / 别名 / 标签着色呈现
                for piece in iter_wiki_pieces(seg.raw):
                    if piece.hidden or not piece.text:
                        continue
                    style = _wiki_piece_style(piece, base_style, c, active=False)
                    span_kwargs = {"text": piece.text, "style": style}
                    if piece.tooltip:
                        span_kwargs["tooltip"] = piece.tooltip
                    spans.append(ui.TextSpan(**span_kwargs))
            else:
                display = display_text(seg)
                if display:
                    span_kwargs: dict = {"text": display, "style": base_style}
                    if script_kind is not None:
                        span_kwargs["data"] = script_kind
                    if seg.seg_type == SegType.LINK and seg.url:
                        span_kwargs["tooltip"] = seg.url
                    spans.append(ui.TextSpan(**span_kwargs))
                # display 为空时不添加 span（引用 > 前缀完全消失）

        raw_offset = seg_end

    return decorate_date_spans(spans, c)
