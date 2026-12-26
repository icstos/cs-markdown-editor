"""上下标渲染回归：上标必须真正抬高、下标降低（不能都按同一种小字样式平铺）。

背景：
`ft.TextSpan` 不支持逐 span 的基线偏移，Flet 1.2 也未暴露 WidgetSpan/Transform
叠层。此前 SUPERSCRIPT / SUBSCRIPT 共用同一套「小字号 + 同色」样式，视觉上完全
相同（上标被误看成下标样式）。

实现：
1. 内容 span 用 `data` 标记语义（`cs-script-superscript` / `cs-script-subscript`），
   由 segment_view 统一产出，选区/搜索/切片/勾选样式处理均保留该标记。
2. `_spans.maybe_stack_multi` 对含上下标的视觉行：底线 Text 里放**透明占位**
   （保留字宽与基线盒），把上下标内容拆成独立 `ui.Text` 叠在占位上方，按语义
   设置垂直偏移（上标上移、下标下移）；叠层统一排在全部底线 Text 之后。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import ui
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views import _spans
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.segment_view import (
    SCRIPT_SPAN_SUBSCRIPT,
    SCRIPT_SPAN_SUPERSCRIPT,
    raw_to_visible_spans,
)
from tests.harness import RenderHarness, walk


def _render_line(md: str, cursor_off: int | None = None) -> object:
    line = parse_markdown(md).lines[0]
    idx = LineIndex()
    idx.reset([line])
    harness = RenderHarness()
    try:
        return harness.render(
            lambda: LineView(
                line,
                idx,
                cursor_off=cursor_off,
                content_width=900.0,
                is_current_line=cursor_off is not None,
                body_font_size=16,
                line_height=1.6,
                theme_mode=ft.ThemeMode.LIGHT,
            )
        )
    finally:
        harness.dispose()


def _script_overlays(tree) -> dict[str, list]:
    """从渲染树提取上下标叠层 Text（按语义标记分组）。"""
    found: dict[str, list] = {}
    for node in walk(tree):
        if not isinstance(node, ft.Text) or not node.spans:
            continue
        for span in node.spans:
            data = getattr(span, "data", None)
            if data in (SCRIPT_SPAN_SUPERSCRIPT, SCRIPT_SPAN_SUBSCRIPT):
                found.setdefault(data, []).append(node)
                break
    return found


def _baseline_text(tree):
    """取含透明占位 span 的底线 Text。"""
    for node in walk(tree):
        if not isinstance(node, ft.Text) or not node.spans:
            continue
        for span in node.spans:
            if (
                span.text == "2"
                and span.style is not None
                and span.style.color == ft.Colors.TRANSPARENT
                and getattr(span, "data", None) is None
            ):
                return node
    return None


def test_raw_to_visible_spans_marks_script_semantics() -> None:
    line = parse_markdown("X^2^ H~2~O").lines[0]
    spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
    by_text_data = [(s.text, getattr(s, "data", None)) for s in spans]
    assert ("2", SCRIPT_SPAN_SUPERSCRIPT) in by_text_data
    assert ("2", SCRIPT_SPAN_SUBSCRIPT) in by_text_data
    kind_set = {
        getattr(s, "data", None) for s in spans
        if getattr(s, "data", None) in (SCRIPT_SPAN_SUPERSCRIPT, SCRIPT_SPAN_SUBSCRIPT)
    }
    assert kind_set == {SCRIPT_SPAN_SUPERSCRIPT, SCRIPT_SPAN_SUBSCRIPT}


def test_superscript_is_raised_and_subscript_lowered() -> None:
    """同一行：上标叠层 top < 底线 top(0)，下标叠层 top > 底线 top。"""
    tree = _render_line("X^2^ H~2~O")
    overlays = _script_overlays(tree)
    assert len(overlays[SCRIPT_SPAN_SUPERSCRIPT]) == 1
    assert len(overlays[SCRIPT_SPAN_SUBSCRIPT]) == 1
    sup = overlays[SCRIPT_SPAN_SUPERSCRIPT][0]
    sub = overlays[SCRIPT_SPAN_SUBSCRIPT][0]
    baseline = _baseline_text(tree)
    assert baseline is not None
    base_top = float(baseline.top or 0.0)
    assert float(sup.top) < base_top, "上标必须抬高到基线之上"
    assert float(sub.top) > base_top, "下标必须降低到基线之下"
    assert float(sup.top) < float(sub.top)
    # 偏移量随字号成比例（base=16：上标约 -5.4px，下标约 +3.2px）
    assert float(sup.top) == -0.34 * 16
    assert float(sub.top) == 0.20 * 16


def test_baseline_keeps_transparent_placeholder_for_script() -> None:
    """上下标字形由叠层绘制；底线 Text 保留透明占位以维持宽度与光标测量。"""
    tree = _render_line("X^2^")
    baseline = _baseline_text(tree)
    assert baseline is not None
    placeholder = [
        sp for sp in baseline.spans
        if sp.text == "2"
    ]
    assert placeholder, "底线 Text 缺少上标占位 span"
    assert placeholder[0].style.color == ft.Colors.TRANSPARENT
    overlays = _script_overlays(tree)
    assert overlays[SCRIPT_SPAN_SUPERSCRIPT][0].spans[0].style.color != ft.Colors.TRANSPARENT


def test_overlay_x_position_matches_prefix_width() -> None:
    """叠层横向位置 = 前缀文本实测宽度（与光标/命中测量同源）。"""
    tree = _render_line("X^2^")
    sup = _script_overlays(tree)[SCRIPT_SPAN_SUPERSCRIPT][0]
    from cs_markdown_editor.styles import FONT_MAIN
    from cs_markdown_editor.utils.text_layout import measure_text_width

    assert float(sup.left) == pytest.approx(measure_text_width("X", FONT_MAIN, 16), abs=0.01)


def test_editing_superscript_still_renders_raised_with_markers_visible() -> None:
    """激活态（光标在段内）标记可见，内容仍按上标抬高渲染。"""
    tree = _render_line("X^2^ 后文", cursor_off=2)
    overlays = _script_overlays(tree)
    assert overlays[SCRIPT_SPAN_SUPERSCRIPT]
    sup = overlays[SCRIPT_SPAN_SUPERSCRIPT][0]
    assert float(sup.top) < 0.0
    baseline = _baseline_text(tree)
    assert baseline is not None
    assert "^2^" in "".join(sp.text or "" for sp in baseline.spans)


def test_slice_and_style_transforms_preserve_script_data() -> None:
    """切片/勾选删除线/搜索高亮不得丢掉上下标语义标记。"""
    line = parse_markdown("X^2^ 后文").lines[0]
    spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
    sup = next(s for s in spans if getattr(s, "data", None) == SCRIPT_SPAN_SUPERSCRIPT)
    checked = _spans.apply_checked_style([sup])
    assert getattr(checked[0], "data", None) == SCRIPT_SPAN_SUPERSCRIPT
    r2f = _spans.build_raw_to_flat_map(line, cursor_off=None)
    from cs_markdown_editor.views.pixel_layout import _line_visual_layout

    vlines = _line_visual_layout(line, 16, 900.0, cursor_raw_offset=None)
    sliced = _spans.slice_spans_for_visual_line(spans, r2f, vlines[0], ui_style())
    sliced_sup = [s for s in sliced if getattr(s, "data", None) == SCRIPT_SPAN_SUPERSCRIPT]
    assert sliced_sup, "视觉行切片后上标语义标记丢失"


def ui_style() -> ui.TextStyle:
    from cs_markdown_editor.styles import _current_colors

    return ui.TextStyle(size=16, color=_current_colors().text)