"""日期 / 日期时间浅蓝底色测试（纯装饰层 + 设置开关）。"""

from __future__ import annotations

import contextlib
import copy
import json
import types
from collections.abc import Iterator
from pathlib import Path

import pytest
from ui import ft

import cs_text_editor.app as app_module
import cs_text_editor.config.settings as cs
from cs_text_editor.app import App
from cs_text_editor.config.settings import DEFAULT_SETTINGS
from cs_text_editor.models.document import Line
from cs_text_editor.parser import parse_markdown
from cs_text_editor.services.shortcuts import ShortcutManager
from cs_text_editor.styles import _DARK, _LIGHT
from cs_text_editor.utils.date_syntax import (
    DATE_HIGHLIGHT_SETTING_KEYS,
    DEFAULT_DATE_HIGHLIGHT,
    DateHighlightConfig,
    date_highlight_from_settings,
    date_highlight_signature,
    iter_date_runs,
    set_active_date_highlight,
)
from cs_text_editor.views import settings_dialog as sd
from cs_text_editor.views._spans import spans_with_highlight
from cs_text_editor.views.segment_view import (
    decorate_date_spans,
    raw_to_visible_spans,
    selection_highlight_bg,
)
from tests.harness import RenderHarness, invoke, walk

DATE_BG = _LIGHT.date_bg


def _line(text: str) -> Line:
    return parse_markdown(text + "\n").lines[0]


def _backgrounds(spans: list[ft.TextSpan]) -> list[tuple[str, str | None]]:
    return [
        (span.text or "", span.style.bgcolor if span.style is not None else None)
        for span in spans
    ]


@contextlib.contextmanager
def _active_date(config: DateHighlightConfig) -> Iterator[None]:
    """临时切换当前生效的日期底色配置，结束后恢复默认。"""
    set_active_date_highlight(config)
    try:
        yield
    finally:
        set_active_date_highlight(DEFAULT_DATE_HIGHLIGHT)


def _switch_in_row(tree: object, label: str) -> ft.Switch:
    rows = [
        n
        for n in walk(tree)
        if isinstance(n, ft.Row)
        and label in [t.value for t in walk(n) if isinstance(t, ft.Text)]
        and any(isinstance(x, ft.Switch) for x in walk(n))
    ]
    assert rows, f"未找到「{label}」开关行"
    row = min(rows, key=lambda n: len(list(walk(n))))
    return next(x for x in walk(row) if isinstance(x, ft.Switch))


def _rendered_background_texts(tree: object) -> list[str]:
    """渲染树中带日期浅蓝底色的 TextSpan 文本（按出现顺序）。"""
    result: list[str] = []
    for node in walk(tree):
        if not (isinstance(node, ft.Text) and node.spans):
            continue
        for span in node.spans:
            style = getattr(span, "style", None)
            text = getattr(span, "text", None)
            if style is not None and getattr(style, "bgcolor", None) == DATE_BG and text:
                result.append(text)
    return result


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

    def test_config_filters_date_and_datetime_independently(self) -> None:
        raw = "2026-12-27 和 2026-12-27 14:58:42"
        assert iter_date_runs(raw, DateHighlightConfig(date=True, datetime=False)) == [
            ("2026-12-27", True),
            (" 和 2026-12-27 14:58:42", False),
        ]
        assert iter_date_runs(raw, DateHighlightConfig(date=False, datetime=True)) == [
            ("2026-12-27 和 ", False),
            ("2026-12-27 14:58:42", True),
        ]
        assert iter_date_runs(raw, DateHighlightConfig(date=False, datetime=False)) == [
            (raw, False)
        ]


class TestDateSettings:
    def test_setting_keys_declared_once_and_default_enabled(self) -> None:
        assert DATE_HIGHLIGHT_SETTING_KEYS == {
            "date": "date_highlight",
            "datetime": "datetime_highlight",
        }
        for key in DATE_HIGHLIGHT_SETTING_KEYS.values():
            assert DEFAULT_SETTINGS[key] is True

    def test_config_from_settings_defaults_and_overrides(self) -> None:
        assert date_highlight_from_settings({}) == DateHighlightConfig(True, True)
        assert date_highlight_from_settings(None) == DateHighlightConfig(True, True)
        assert date_highlight_from_settings({"date_highlight": False}) == DateHighlightConfig(
            date=False, datetime=True
        )
        assert date_highlight_from_settings(
            {"date_highlight": True, "datetime_highlight": False}
        ) == DateHighlightConfig(date=True, datetime=False)
        # 非布尔 / 损坏值回退默认开启，不因脏配置静默关掉底色
        assert date_highlight_from_settings(
            {"date_highlight": "false", "datetime_highlight": 0}
        ) == DateHighlightConfig(True, True)

    def test_signature_encodes_flags(self) -> None:
        assert date_highlight_signature(DateHighlightConfig(True, True)) == 3
        assert date_highlight_signature(DateHighlightConfig(True, False)) == 1
        assert date_highlight_signature(DateHighlightConfig(False, True)) == 2
        assert date_highlight_signature(DateHighlightConfig(False, False)) == 0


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

    def test_active_config_disables_each_kind(self) -> None:
        line = _line("2026-12-27 和 2026-12-27 14:58:42")
        with _active_date(DateHighlightConfig(date=True, datetime=False)):
            spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
            assert [text for text, bg in _backgrounds(spans) if bg == DATE_BG] == ["2026-12-27"]
        with _active_date(DateHighlightConfig(date=False, datetime=True)):
            spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
            assert [text for text, bg in _backgrounds(spans) if bg == DATE_BG] == [
                "2026-12-27 14:58:42"
            ]
        with _active_date(DateHighlightConfig(date=False, datetime=False)):
            spans = raw_to_visible_spans(line, 16, cursor_raw_offset=None)
            assert all(bg is None for _text, bg in _backgrounds(spans))


class TestDateSettingsUI:
    def _render_dialog(self, settings: dict) -> tuple[RenderHarness, object, list[tuple[str, object]]]:
        calls: list[tuple[str, object]] = []
        mgr = ShortcutManager(settings, lambda k, v: calls.append((k, v)))
        harness = RenderHarness()
        tree = harness.render(
            lambda: sd.SettingsDialog(
                open_state=True,
                tab="edit",
                settings=settings,
                theme_mode=ft.ThemeMode.LIGHT,
                shortcut_focus=(None, None),
                shortcut_mgr=mgr,
                on_close=lambda: None,
                on_select_tab=lambda _tab: None,
                on_update=lambda k, v: calls.append((k, v)),
                on_reset_all=lambda: None,
                on_reset_shortcuts=lambda: None,
                on_import=lambda: None,
                on_export=lambda: None,
            )
        )
        return harness, tree, calls

    def test_edit_panel_has_independent_date_switches(self) -> None:
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        harness, tree, calls = self._render_dialog(settings)
        try:
            texts = [n.value for n in walk(tree) if isinstance(n, ft.Text)]
            assert "日期底色" in texts
            date_switch = _switch_in_row(tree, "日期")
            datetime_switch = _switch_in_row(tree, "日期时间")
            assert date_switch.value is True and datetime_switch.value is True
            harness.interact(
                invoke,
                date_switch.on_change,
                types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
            )
            assert ("date_highlight", False) in calls
            harness.interact(
                invoke,
                datetime_switch.on_change,
                types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
            )
            assert ("datetime_highlight", False) in calls
        finally:
            harness.dispose()

    def test_switches_reflect_disabled_values(self) -> None:
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["date_highlight"] = False
        settings["datetime_highlight"] = True
        harness, tree, _calls = self._render_dialog(settings)
        try:
            assert _switch_in_row(tree, "日期").value is False
            assert _switch_in_row(tree, "日期时间").value is True
        finally:
            harness.dispose()


def test_app_setting_toggles_update_rendered_date_backgrounds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """真实 App 端到端：设置面板关闭某类日期底色 → 文档即时重渲染。"""
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"sample_shown": False, "sidebar_open": False}),
        encoding="utf-8",
    )
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(path))
    monkeypatch.setattr(app_module, "SAMPLE_MD", "日期 2026-12-27 与 2026-12-27 14:58:42\n")
    harness = RenderHarness()
    try:
        set_active_date_highlight(DEFAULT_DATE_HIGHLIGHT)
        harness.render(App)
        assert _rendered_background_texts(harness.tree) == ["2026-12-27", "2026-12-27 14:58:42"]

        handler = harness.page.on_keyboard_event
        assert handler is not None
        harness.interact(
            handler,
            types.SimpleNamespace(key=",", ctrl=True, shift=False, alt=False, meta=False),
        )
        harness.interact(
            invoke,
            _switch_in_row(harness.tree, "日期时间").on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
        )
        assert _rendered_background_texts(harness.tree) == ["2026-12-27"]
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["datetime_highlight"] is False
        assert saved["date_highlight"] is True

        harness.interact(
            invoke,
            _switch_in_row(harness.tree, "日期").on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
        )
        assert _rendered_background_texts(harness.tree) == []
        assert json.loads(path.read_text(encoding="utf-8"))["date_highlight"] is False

        harness.interact(
            invoke,
            _switch_in_row(harness.tree, "日期时间").on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=True)),
        )
        assert _rendered_background_texts(harness.tree) == ["2026-12-27 14:58:42"]
    finally:
        set_active_date_highlight(DEFAULT_DATE_HIGHLIGHT)
        harness.dispose()
