"""行内代码（CODESPAN）宽度测量与光标命中的回归测试。

覆盖用户反馈：
「当编辑行内代码时，点击行内代码右侧文本时光标落点异常（分析是未正常计量编辑态
的行内代码文本宽度）」。

根因有两条，均已修复：
1. 行内代码的 Segment.raw 此前把多反引号围栏 / CommonMark 首尾填充空白规范化掉
   （`` ``co`de`` `` → `` `co`de` ``、`` ` x ` `` → `` `x` ``），导致
   `"".join(seg.raw) != line.raw`；`_line_raw_offsets_x` 的长度兜底把整行按正文
   字体/字号（而非行内代码的等宽小字号）重测，编辑态展开标记后宽度与渲染/命中
   彻底错位。现 Segment.raw 保留原始源码片段，拆分显示时围栏与填充空白都作为
   「标记」参与长度守恒（折叠零宽、编辑态灰色可见），内容用规范化文本。
2. 行内代码渲染样式未带 `font_family_fallback`（测量按随包普惠体回退、渲染落到
   系统默认回退），且字号下限与测量不一致（渲染 `base-1` vs 测量 `max(base-1, 12)`）。
   现统一走 `styles.inline_mono_font_size` 并成对下发等宽回退链。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ui
from cs_markdown_editor.models.document import Line
from cs_markdown_editor.parser import parse_inline, parse_markdown, serialize
from cs_markdown_editor.parser.html import markdown_to_html
from cs_markdown_editor.parser.options import DEFAULT_EXTENSIONS
from cs_markdown_editor.styles import (
    FONT_MAIN,
    FONT_MONO,
    inline_mono_font_size,
    segment_style,
)
from cs_markdown_editor.utils.segment_helpers import (
    outer_whitespace_padding,
    split_seg_for_display,
)
from cs_markdown_editor.utils.text_layout import measure_text_width
from cs_markdown_editor.views._spans import build_raw_to_flat_map
from cs_markdown_editor.views.pixel_layout import (
    _line_raw_offsets_x,
    _seg_font_metrics,
    hit_test_line_x_raw,
)
from cs_markdown_editor.views.segment_view import raw_to_visible_spans


def _span_total_width(line: Line, base: int, cursor_off: int | None) -> float:
    """渲染 spans 的总像素宽度（按各自 TextStyle 的族/字号测量）。"""
    spans = raw_to_visible_spans(line, base, cursor_off)
    return sum(
        measure_text_width(
            span.text or "",
            span.style.font_family or FONT_MAIN,
            span.style.size or base,
        )
        for span in spans
    )


# ---------------------------------------------------------------------------
# 1. raw 保真：多反引号围栏 / 首尾填充空白
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("source", "markup", "display"),
    [
        ("`code`", "`code`", "code"),
        ("``co`de``", "``co`de``", "co`de"),
        ("`` `x` ``", "`` `x` ``", "`x`"),
        ("` x `", "` x `", "x"),
        ("``code``", "``code``", "code"),
    ],
)
def test_codespan_keeps_exact_source_raw(source: str, markup: str, display: str) -> None:
    seg = parse_inline(source)[0]
    assert seg.raw == markup
    assert seg.text == display


def test_codespan_raw_join_matches_line_raw_and_roundtrip() -> None:
    md = "前文`` `x` ``后文"
    doc = parse_markdown(md)
    line = doc.lines[0]
    assert "".join(seg.raw for seg in line.segments) == line.raw == md
    assert serialize(doc) == md


def test_codespan_html_export_keeps_display_content() -> None:
    html = markdown_to_html("`` `x` ``", extensions=DEFAULT_EXTENSIONS)
    assert "<code>`x`</code>" in html


# ---------------------------------------------------------------------------
# 2. 拆分显示：围栏/填充空白做标记，总长度恒等于 raw
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "source",
    ["`code`", "``co`de``", "`` `x` ``", "` x `", "``code``"],
)
def test_codespan_split_pieces_conserve_raw_length(source: str) -> None:
    seg = parse_inline(source)[0]
    pieces = split_seg_for_display(seg)
    assert sum(len(text) for text, _ in pieces) == len(seg.raw)
    assert "".join(text for text, _ in pieces) == seg.raw
    content = "".join(text for text, is_marker in pieces if not is_marker)
    assert content == seg.text


def test_codespan_split_marks_fence_and_padding() -> None:
    seg = parse_inline("`` `x` ``")[0]
    assert split_seg_for_display(seg) == [
        ("`` ", True),
        ("`x`", False),
        (" ``", True),
    ]


# ---------------------------------------------------------------------------
# 3. 编辑态测量与渲染宽度一致 / 点击右侧文本命中正确
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "md",
    [
        "前文`code`后文",
        "前文`` `x` ``后文",
        "前文``co`de``后文",
        "前文` x `后文",
        "前文``code``后文",
        "`teaewrq`wqerqwe ",
        "  `code`后文  ",
    ],
)
@pytest.mark.parametrize("cursor_off", [None, 2, 5, 99])
def test_offsets_match_rendered_width(md: str, cursor_off: int | None) -> None:
    line = parse_markdown(md).lines[0]
    cursor = None if cursor_off is None else min(cursor_off, len(md))
    offsets = _line_raw_offsets_x(line, 16, cursor)
    assert len(offsets) - 1 == len(line.raw)
    expected = _span_total_width(line, 16, cursor)
    padding = outer_whitespace_padding(line.raw, line.segments)
    trailing = padding[1] if padding is not None else 0
    # 行尾被剥离的空白保留零宽/base 宽度落点，可见内容终点取倒数第 trailing 个偏移
    visible_end = offsets[len(offsets) - 1 - trailing]
    assert visible_end == pytest.approx(expected, abs=0.15)


@pytest.mark.parametrize(
    "md",
    [
        "前文`` `x` ``后文",
        "前文``co`de``后文",
        "前文` x `后文",
        "前文``code``后文",
    ],
)
def test_editing_codespan_click_right_text_lands_on_right_text(md: str) -> None:
    """编辑态（光标在代码段内）点击代码右侧文本，命中必须落在右侧文本偏移。"""
    line = parse_markdown(md).lines[0]
    segs = line.segments
    assert len(segs) == 3 and segs[0].seg_type.value == "text"
    assert segs[1].seg_type.value == "codespan"
    right_start = len(segs[0].raw) + len(segs[1].raw)
    right_len = len(segs[2].raw)
    assert right_len >= 1

    # 光标位于行内代码中间 -> 编辑态展开围栏与填充空白
    cursor_off = len(segs[0].raw) + 1
    offsets = _line_raw_offsets_x(line, 16, cursor_off)
    # 右侧文本每个字符左半区/右半区点击映射到正确 raw 偏移
    for i in range(right_len):
        a, b = offsets[right_start + i], offsets[right_start + i + 1]
        assert hit_test_line_x_raw(offsets, a + (b - a) * 0.25) == right_start + i
        assert hit_test_line_x_raw(offsets, a + (b - a) * 0.75) == right_start + i + 1


def test_editing_codespan_offsets_align_with_actual_spans() -> None:
    """渲染 spans 的右侧文本起点像素 == 测量 offsets 的同一 raw 偏移。"""
    md = "前文``co`de``后文"
    line = parse_markdown(md).lines[0]
    right_start = len(line.segments[0].raw) + len(line.segments[1].raw)
    cursor_off = right_start - 1  # 行内代码末尾（仍处于编辑态）

    offsets = _line_raw_offsets_x(line, 16, cursor_off)
    spans = raw_to_visible_spans(line, 16, cursor_off)
    flat = "".join(span.text or "" for span in spans)
    assert flat == line.raw  # 编辑态所有源码字符可见
    consumed = 0
    expected_x = 0.0
    for span in spans:
        text = span.text or ""
        take = max(0, min(len(text), right_start - consumed))
        if take:
            expected_x += measure_text_width(
                text[:take], span.style.font_family or FONT_MAIN, span.style.size or 16
            )
        consumed += len(text)
        if consumed >= right_start:
            break
    assert offsets[right_start] == pytest.approx(expected_x, abs=0.15)


def test_trailing_space_line_codespan_click_right_text() -> None:
    """真实复现行：行内代码 + 右侧文本 + 行尾空格（parse_inline 会剥掉行尾空白）。

    此前 segments 拼接比 line.raw 短 1 字符，`_line_raw_offsets_x` 的整行兜底
    把行内代码按正文字体/字号重测 → 编辑态点击右侧文本落点漂移、光标在代码内偏移。
    现在缺失的行尾空白按零宽补位，逐段字体/字号测量完整保留。
    """
    md = "`teaewrq`wqerqwe "
    line = parse_markdown(md).lines[0]
    assert "".join(seg.raw for seg in line.segments) == "`teaewrq`wqerqwe"
    right_start = len(line.segments[0].raw)  # 9

    # 光标在行内代码内（编辑态，反引号可见）时，宽度与渲染一致
    cursor_off = 2
    offsets = _line_raw_offsets_x(line, 16, cursor_off)
    assert offsets[-2] == pytest.approx(_span_total_width(line, 16, cursor_off), abs=0.15)
    assert offsets[-2] < offsets[-1]
    assert len(offsets) - 1 == len(line.raw) == 17
    # 点击右侧文本每个字符的左右半区都落在正确的 raw 偏移
    for i in range(len(line.segments[1].raw)):
        a, b = offsets[right_start + i], offsets[right_start + i + 1]
        assert hit_test_line_x_raw(offsets, a + (b - a) * 0.25) == right_start + i
        assert hit_test_line_x_raw(offsets, a + (b - a) * 0.75) == right_start + i + 1


def test_leading_and_trailing_stripped_space_offsets_and_flat_map() -> None:
    """行首/行尾被剥离的空白按零宽贴边：内容宽度与 raw_to_flat 均保持正确。"""
    md = "  `code`后文  "
    line = parse_markdown(md).lines[0]
    offsets = _line_raw_offsets_x(line, 16, None)
    assert len(offsets) - 1 == len(line.raw) == 12
    # 行首 2 个空格零宽：下标 0/1/2 都贴在内容起点 0
    assert offsets[0] == offsets[1] == offsets[2] == 0.0
    # 可见内容（`code` 折叠后为 code，后文）宽度与渲染一致
    assert offsets[-3] == pytest.approx(_span_total_width(line, 16, None), abs=0.15)
    # 行尾 2 个空格：保留可落点宽度，内容终点之后继续递增
    assert offsets[-3] < offsets[-2] < offsets[-1]

    r2f = build_raw_to_flat_map(line, cursor_off=None)
    assert len(r2f) - 1 == len(line.raw) == 12
    spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
    flat_text = "".join(span.text or "" for span in spans)
    right_raw = 2 + len(line.segments[0].raw)  # 2 + 6 = 8（“后”字 raw 偏移）
    assert flat_text[r2f[right_raw]:] == "后文"


# ---------------------------------------------------------------------------
# 4. 字体族/字号口径：渲染 == 测量，且带等宽回退链
# ---------------------------------------------------------------------------

def test_inline_code_style_matches_measurement_and_has_fallback() -> None:
    line = parse_markdown("前文`代码code`后文").lines[0]
    seg = line.segments[1]
    style = segment_style(seg, 16)
    font, size = _seg_font_metrics(seg, 16)
    assert style.font_family == font == FONT_MONO
    assert style.size == size == inline_mono_font_size(16) == 15
    assert style.font_family_fallback == ui.monospace_font_fallback()


def test_inline_code_size_floor_shared_by_render_and_measurement() -> None:
    assert inline_mono_font_size(12) == 12  # 下限 12：渲染/测量不得各自 clamp
    line = parse_markdown("`x`").lines[0]
    seg = line.segments[0]
    assert segment_style(seg, 12).size == _seg_font_metrics(seg, 12)[1] == 12


def test_editing_codespan_spans_carry_mono_fallback() -> None:
    line = parse_markdown("前文`中文code`后文").lines[0]
    spans = raw_to_visible_spans(line, 16, cursor_raw_offset=4)
    code_spans = [sp for sp in spans if sp.style.font_family == FONT_MONO]
    assert code_spans
    for span in code_spans:
        assert span.style.font_family_fallback == ui.monospace_font_fallback()


def test_raw_to_flat_map_maps_padded_codespan_right_text() -> None:
    md = "前文`` `x` ``后文"
    line = parse_markdown(md).lines[0]
    right_start = len(line.segments[0].raw) + len(line.segments[1].raw)
    # 浏览态（光标不在本行）：代码围栏与填充空白折叠，flat 位置由 7 开始
    r2f = build_raw_to_flat_map(line, cursor_off=None)
    assert len(r2f) - 1 == len(line.raw)
    flat_right_start = r2f[right_start]
    spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
    flat_text = "".join(span.text or "" for span in spans)
    assert flat_text[flat_right_start:] == "后文"