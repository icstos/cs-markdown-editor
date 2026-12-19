"""软换行行尾字符遮挡回归测试。

Bug：编辑换行的行时，视觉行末尾的字符会被遮挡。两层根因：
1. `_wrap_offsets_into_visual_lines` 强制断行（长英文 / URL 等无可断点）时
   `break_at = i` 把**导致溢出的那个字符**也塞进当前视觉行——该行实际宽度
   超过 `wrap_width`；
2. 渲染层每个视觉行 `Text(width=wrap_width, no_wrap=True)` 未指定 overflow，
   Flutter 默认 clip 会把超出宽度的行末尾字符裁掉/遮挡。

修复：强制断行停在溢出字符之前（每行宽度 <= wrap_width，单字符超宽除外）；
渲染层视觉行 Text 显式 `overflow=TextOverflow.VISIBLE`（换行已由算法切好，
只需禁止裁切）。
"""

import sys
from pathlib import Path
from typing import Any

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.pixel_layout import (
    _compute_wrap_width,
    _wrap_offsets_into_visual_lines,
)
from tests.harness import RenderHarness, walk


def _offsets(widths: list[float]) -> list[float]:
    """从逐字符宽度列表构造累加 X 偏移。"""
    result: list[float] = [0.0]
    acc: float = 0.0
    for width in widths:
        acc += width
        result.append(acc)
    return result


def test_force_break_keeps_each_visible_line_within_width() -> None:
    """长不可断词强制断行：断在溢出字符之前，每行宽度 <= wrap_width。"""
    text = "ABCDEFG"
    offsets = _offsets([10.0] * len(text))
    vlines = _wrap_offsets_into_visual_lines(offsets, text, 25.0)

    slices = [text[v.start_raw:v.end_raw] for v in vlines]
    assert slices == ["AB", "CD", "EF", "G"], f"强制断行不应包含溢出字符：{slices}"
    assert all(v.width <= 25.0 for v in vlines), [v.width for v in vlines]


def test_mixed_long_word_keeps_trailing_space_and_fits() -> None:
    """空格留在当前行（既有规则）且可见字符仍装在 wrap_width 内。"""
    text = "AB CDE"
    offsets = _offsets([10.0] * len(text))
    vlines = _wrap_offsets_into_visual_lines(offsets, text, 25.0)

    assert vlines[0].end_raw == 3, "空格应留在当前行"
    assert text[vlines[0].start_raw:vlines[0].end_raw].rstrip() == "AB"
    # 其他不含行尾空白的视觉行不超宽（无溢出字符）
    for v in vlines[1:]:
        assert v.width <= 25.0, (v.start_raw, v.end_raw, v.width)
    assert "".join(text[v.start_raw:v.end_raw] for v in vlines) == text


def test_single_char_wider_than_wrap_width_advances() -> None:
    """单字符本身宽于 wrap_width：仍独占一行推进，不丢字、不死循环。"""
    text = "AB"
    offsets = _offsets([30.0, 30.0])
    vlines = _wrap_offsets_into_visual_lines(offsets, text, 25.0)

    assert [text[v.start_raw:v.end_raw] for v in vlines] == ["A", "B"]


def _render_wrapped_text_nodes(raw: str, content_width: float = 200.0) -> tuple[list[Any], float]:
    """渲染非激活长行，返回其视觉行 Text 控件列表与实际 wrap_width。"""
    doc = parse_markdown(raw)
    line = doc.lines[0]
    index = LineIndex()
    index.reset(doc.lines)

    @ft.component
    def _Root() -> ft.Control:
        return LineView(
            line,
            index,
            content_width=content_width,
            is_current_line=False,
            theme_mode=ft.ThemeMode.LIGHT,
        )

    harness = RenderHarness()
    try:
        harness.render(_Root)
        text_nodes = [
            node
            for node in walk(harness.tree)
            if isinstance(node, ft.Text) and getattr(node, "no_wrap", False)
        ]
        wrap_width = _compute_wrap_width(content_width, 0.0)
        return text_nodes, wrap_width
    finally:
        harness.dispose()


def test_wrapped_line_text_controls_do_not_clip_overflow() -> None:
    """换行后的视觉行 Text 显式 overflow=VISIBLE，且切片保留最后一个字符。"""
    raw = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghij"
    text_nodes, wrap_width = _render_wrapped_text_nodes(raw)

    assert len(text_nodes) >= 2, "长不可断词应换为多视觉行"
    assert all(node.overflow == ft.TextOverflow.VISIBLE for node in text_nodes), (
        f"视觉行 Text 不应默认 clip，实际 {[node.overflow for node in text_nodes]}"
    )
    visible = "".join(
        "".join(getattr(span, "text", "") for span in (node.spans or []))
        for node in text_nodes
    )
    assert visible == raw
    assert all(node.width == wrap_width for node in text_nodes)
    last_line = text_nodes[-1]
    last_text = "".join(getattr(span, "text", "") for span in (last_line.spans or []))
    assert raw.endswith(last_text) and last_text, "最后一个字符不得丢失"


def test_wrapped_line_text_controls_visible_with_active_cursor() -> None:
    """编辑态（激活行）换行渲染同样设置 overflow=VISIBLE，行尾字符不被遮挡。"""
    raw = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    doc = parse_markdown(raw)
    line = doc.lines[0]
    index = LineIndex()
    index.reset(doc.lines)

    @ft.component
    def _Root() -> ft.Control:
        return LineView(
            line,
            index,
            cursor_off=0,
            content_width=200.0,
            is_current_line=True,
            theme_mode=ft.ThemeMode.LIGHT,
        )

    harness = RenderHarness()
    try:
        harness.render(_Root)
        wrapped = [
            node
            for node in walk(harness.tree)
            if isinstance(node, ft.Text) and getattr(node, "no_wrap", False)
        ]
        assert len(wrapped) >= 2
        assert all(node.overflow == ft.TextOverflow.VISIBLE for node in wrapped)
    finally:
        harness.dispose()
