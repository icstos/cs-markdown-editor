"""透明光标 TextField 的字体族必须与测量层 / 渲染层一致。

背景（用户报「标题使用英文持续编辑内容较长时光标位置异常，中文没问题」）：

透明光标 TextField 的隐藏 `value` 由 Flutter 按自身 `text_style` 渲染，caret 落在
`left + flutter_text_width(value)`；`left` 由测量层（`_line_raw_offsets_x`）以
**渲染层同一字体族** 计算。标题（H1~H5）字重 ≥600 会落到随包 Bold 字面，测量层用
FONT_BOLD；而 TextField 此前固定 FONT_MAIN（Regular）。英文在 Regular / Bold 下
字宽不同（60 字符标题宽差约 19px），持续输入英文时 caret 按差值累积漂移；中文在
两族下同为 1em，宽度一致，所以中文看不出问题。
"""

from __future__ import annotations

from ui import ft

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.styles import (
    FONT_BOLD,
    FONT_MAIN,
    FONT_MONO,
    block_text_size,
)
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.utils.segment_helpers import line_raw
from cs_markdown_editor.utils.text_layout import measure_text_width
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.pixel_layout import (
    _block_padding,
    _compute_wrap_width,
    _line_visual_layout,
)
from tests.harness import RenderHarness, walk

LONG_EN = "This is a long English heading being typed continuously with many words"


def _render_cursor_field(md: str, *, cursor_off: int | None = None, value: str = ""):
    line = parse_markdown(md).lines[0]
    idx = LineIndex()
    idx.reset([line])
    off = len(line_raw(line)) if cursor_off is None else cursor_off
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                line,
                idx,
                cursor_off=off,
                content_width=900.0,
                is_current_line=True,
                body_font_size=16,
                line_height=1.6,
                cursor_value=value,
                on_cursor_change=lambda _v: None,
                on_cursor_submit=lambda _v: None,
                on_cursor_focus=lambda _e: None,
                on_cursor_blur=lambda _e: None,
                theme_mode=ft.ThemeMode.LIGHT,
            )
        )
        fields = [
            n for n in walk(tree)
            if isinstance(n, ft.TextField)
            and str(getattr(n, "key", "")).startswith("cursor-field-line-")
        ]
        assert len(fields) == 1
        return fields[0], line, off
    finally:
        harness.dispose()


def _expected_cursor_local_x(line, base: int, off: int) -> float:
    wrap_width = _compute_wrap_width(900.0, _block_padding(line)[2])
    vlines = _line_visual_layout(
        line, base, wrap_width, cursor_raw_offset=off, line_height=1.6
    )
    # 光标所在 vline 的局部 X（与 _cursor_overlay 同源）
    for vline in vlines:
        if vline.start_raw <= off <= vline.end_raw:
            local = min(off - vline.start_raw, len(vline.offsets_x) - 1)
            return vline.offsets_x[local]
    raise AssertionError("找不到光标所在视觉行")


def test_heading_long_english_caret_alignment():
    field, line, off = _render_cursor_field(
        "# " + LONG_EN, value=LONG_EN[-32:]
    )
    base = block_text_size(line.block_type, line.level, 16)
    # 标题测量层用 Bold 族 → TextField 也必须落到 Bold 族
    assert field.text_style.font_family == FONT_BOLD
    # 隐藏文本宽度与测量层同源：left + width(value) 必须回到光标像素位置
    value_w = measure_text_width(
        field.value, field.text_style.font_family, field.text_size
    )
    assert abs((field.left + value_w) - _expected_cursor_local_x(line, base, off)) < 0.6


def test_paragraph_cursor_keeps_regular_font():
    field, _line, _off = _render_cursor_field("plain English text", value="English")
    assert field.text_style.font_family == FONT_MAIN


def test_inline_bold_cursor_uses_bold_font():
    md = "前文 **" + LONG_EN + "**"
    off = len(md) - 2  # 位于 STRONG 段内部末尾
    field, _line, _off = _render_cursor_field(md, cursor_off=off, value=LONG_EN[-20:])
    assert field.text_style.font_family == FONT_BOLD


def test_inline_code_cursor_uses_mono_font():
    md = "前文 `" + LONG_EN + "`"
    off = len(md) - 1
    field, _line, _off = _render_cursor_field(md, cursor_off=off, value=LONG_EN[-20:])
    assert field.text_style.font_family == FONT_MONO
