"""日期 / 日期时间浅蓝底色测试（纯装饰层：不改文本与测量口径）。"""

from __future__ import annotations

import pytest
from ui import ft

from cs_text_editor.models.document import Line
from cs_text_editor.parser import parse_markdown
from cs_text_editor.styles import _DARK, _LIGHT
from cs_text_editor.utils.date_syntax import iter_date_runs
from cs_text_editor.views._spans import spans_with_highlight
from cs_text_editor.views.segment_view import (
    decorate_date_spans,
    raw_to_visible_spans,
    selection_highlight_bg,
)

DATE_BG = _LIGHT.date_bg


def _line(text: str) -> Line:
    return parse_markdown(text + "\n").lines[0]


def _backgrounds(spans: list[ft.TextSpan]) -> list[tuple[str, str | None]]:
    return [
        (span.text or "", span.style.bgcolor if span.style is not None else None)
        for span in spans
    ]


class TestDateSyntax:
    def test_date_and_datetime_runs(self) -> None:
        raw = "更新于 2026-12-27 14:58:42，截止 2026-12-27。"
        assert iter_date_runs(raw) == [
            ("更新于 ", False),
            ("2026-12-27 14:58:42", True),
            ("，截止 ", False),
            ("2026-12-27", True),
            ("。", False),
        ]

    def test_iso_t_separator_and_empty_text(self) -> None:
        assert iter_date_runs("") == []
        assert iter_date_runs("2026-12-27T14:58:42") == [("2026-12-27T14:58:42", True)]
        assert iter_date_runs("普通文本") == [("普通文本", False)]

    @pytest.mark.parametrize(
        "raw",
        [
            "2026-13-27",  # 月份越界
            "2026-12-32",  # 日期越界
            "12026-12-27",  # 前接数字
            "2026-12-271",  # 后接数字
            "2026-12",  # 缺日
            "无日期文本",
        ],
    )
    def test_invalid_format_not_highlighted(self, raw: str) -> None:
        runs = iter_date_runs(raw)
        assert "".join(part for part, _is_date in runs) == raw
        assert not any(is_date for _part, is_date in runs)

    def test_runs_conserve_length(self) -> None:
        raw = "A 2026-01-01 B 2026-01-01 00:00:00 C 2026-12-31"
        assert "".join(part for part, _is_date in iter_date_runs(raw)) == raw


class TestDateBackground:
    def test_browse_mode_highlights_date_and_datetime_only(self) -> None:
        line = _line("日期 2026-12-27 时间 2026-12-27 14:58:42 结束")
        spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
        assert "".join(s.text or "" for s in spans) == line.raw
        date_spans = [s for s in spans if s.style is not None and s.style.bgcolor == DATE_BG]
        assert [s.text for s in date_spans] == ["2026-12-27", "2026-12-27 14:58:42"]
        plain_spans = [s for s in spans if s not in date_spans]
        assert all(s.style is not None and s.style.bgcolor is None for s in plain_spans)

    def test_active_mode_keeps_date_background(self) -> None:
        line = _line("看 [[笔记]] 2026-12-27")
        spans = raw_to_visible_spans(line, 16, cursor_raw_offset=0)
        assert "".join(s.text or "" for s in spans) == line.raw
        assert any(
            s.text == "2026-12-27" and s.style is not None and s.style.bgcolor == DATE_BG
            for s in spans
        )

    def test_bold_segment_keeps_weight_and_gets_date_background(self) -> None:
        line = _line("**2026-12-27**")
        spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
        assert "".join(s.text or "" for s in spans) == "2026-12-27"
        assert spans[0].style is not None and spans[0].style.bgcolor == DATE_BG
        assert spans[0].style.weight == ft.FontWeight.BOLD

    def test_highlight_and_code_keep_their_own_background(self) -> None:
        for raw, expected_bg in (
            ("==2026-12-27==", _LIGHT.highlight_bg),
            ("`2026-12-27`", _LIGHT.code_bg),
        ):
            line = _line(raw)
            spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
            assert "".join(s.text or "" for s in spans) == "2026-12-27"
            assert spans[0].style is not None and spans[0].style.bgcolor == expected_bg

    def test_selection_background_takes_precedence(self) -> None:
        line = _line("前 2026-12-27 后")
        spans = spans_with_highlight(
            line, 16, cursor_off=None, heading_level=0, outward_range=(0, len(line.raw))
        )
        assert "".join(s.text or "" for s in spans) == line.raw
        selection_bg = selection_highlight_bg()
        assert all(s.style is not None and s.style.bgcolor == selection_bg for s in spans)

    def test_partial_selection_keeps_date_background_outside_selection(self) -> None:
        line = _line("前 2026-12-27 后")
        spans = spans_with_highlight(
            line, 16, cursor_off=None, heading_level=0, outward_range=(0, 1)
        )
        backgrounds = _backgrounds(spans)
        assert any(text == "2026-12-27" and bg == DATE_BG for text, bg in backgrounds)
        assert any(text == "前" and bg == selection_highlight_bg() for text, bg in backgrounds)

    def test_decorate_date_spans_is_idempotent(self) -> None:
        line = _line("日期 2026-12-27 结束")
        spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
        assert _backgrounds(decorate_date_spans(spans)) == _backgrounds(spans)

    def test_light_and_dark_tokens_are_distinct_light_blue(self) -> None:
        assert _LIGHT.date_bg != _DARK.date_bg
        for color in (_LIGHT.date_bg, _DARK.date_bg):
            assert len(color) == 7 and color.startswith("#")
            red, green, blue = (int(color[i : i + 2], 16) for i in (1, 3, 5))
            assert blue > red and blue > green

    def test_table_cell_renders_date_background(self) -> None:
        from cs_text_editor.views.table_view import _render_cell_spans

        spans = _render_cell_spans("2026-12-27 14:58:42")
        assert "".join(s.text or "" for s in spans) == "2026-12-27 14:58:42"
        assert spans[0].style is not None and spans[0].style.bgcolor == DATE_BG
