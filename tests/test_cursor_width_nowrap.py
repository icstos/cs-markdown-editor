"""关闭软换行（word_wrap=False）时光标 TextField 宽度必须有限（Infinity 崩溃修复）。

背景（用户报 Flet 回调异常：``Converting object to an encodable object failed: Infinity``，
崩溃前一步是「开始拖选」）：

关软换行时 editor 的 ``content_width`` 是 ``float("inf")``（见 editor/__init__.py）。
光标透明 TextField 的宽度按 ``max(content_width - cursor_px_x, 200)`` 计算 ——
``inf - x`` 仍是 inf，于是控件带 ``width=Infinity`` 下发；它在 Stack 里是
Positioned(width: Infinity)，Flutter 得到 tight 无限宽约束抛布局异常，而异常上报
自身的 JSON 序列化又卡在 Infinity 上，最终以这条 Flet 回调错误抛出来。

修复：content_width 非有限（或缺失）时回退 200px 保底，与 content_width=None 同口径。
"""

from __future__ import annotations

import math

from ui import ft

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.utils.segment_helpers import line_raw
from cs_markdown_editor.views.line_view import LineView
from tests.harness import RenderHarness, walk


def _render_cursor_field(content_width: float, md: str = "普通段落的一行文本"):
    line = parse_markdown(md).lines[0]
    idx = LineIndex()
    idx.reset([line])
    off = len(line_raw(line))
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                line,
                idx,
                cursor_off=off,
                content_width=content_width,
                is_current_line=True,
                body_font_size=16,
                line_height=1.6,
                word_wrap=content_width != float("inf"),
                cursor_value="",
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
        return fields[0]
    finally:
        harness.dispose()


def test_infinite_content_width_falls_back_to_finite_width():
    """关软换行（content_width=inf）：光标 TextField 宽度不得是 Infinity。"""
    field = _render_cursor_field(float("inf"))
    assert math.isfinite(field.width), f"光标宽度为 {field.width!r}：Infinity 会被下发到客户端"
    assert field.width == 200.0


def test_finite_content_width_keeps_clamped_width():
    """开软换行：仍按「行尾剩余宽度，保底 200px」计算，不受修复影响。"""
    field = _render_cursor_field(900.0)
    assert math.isfinite(field.width)
    assert field.width > 200.0
    assert field.width <= 900.0
