"""Markdown 扩展语法（上标 X^2^ / 下标 H~2~O）配置与解析测试。

覆盖五层承诺：
1. 解析默认：上标 / 下标映射到 SUPERSCRIPT / SUBSCRIPT 段，可组合其它格式。
2. 配置映射：settings 键 → MarkdownExtensions（缺键 / 非布尔按开启兼容）。
3. 开关语义：显式关闭后语法按原始文本保留（解析 / 序列化 / HTML 导出一致）；
   关闭上标不影响下标与删除线 `~~...~~`，反之亦然。
4. 生效配置与整篇重解析：active 配置驱动默认解析入口；reparse_document 保留
   行身份与 raw、不改脏标记，仅刷新 segments。
5. 测量与设置界面：上下标字号口径（渲染 / 测量）一致；设置 → 编辑 →「扩展语法」
   卡片提供上标 / 下标两个独立开关并写回正确键名。
"""

from __future__ import annotations

import contextlib
import copy
import json
import types
from collections.abc import Iterator
from pathlib import Path

from ui import ft

import cs_markdown_editor.config.settings as cs
import cs_markdown_editor.parser as parser
from cs_markdown_editor.app import App
from cs_markdown_editor.config.settings import DEFAULT_SETTINGS
from cs_markdown_editor.models.document import SegType, new_segment
from cs_markdown_editor.parser import MarkdownExtensions
from cs_markdown_editor.services.export import _pandoc_extension_args
from cs_markdown_editor.services.shortcuts import ShortcutManager
from cs_markdown_editor.styles import FONT_BOLD, FONT_MAIN, sup_sub_font_size
from cs_markdown_editor.views import settings_dialog as sd
from cs_markdown_editor.views.pixel_layout import _seg_font_metrics
from tests.harness import RenderHarness, invoke, walk


def _settings() -> dict:
    """DEFAULT_SETTINGS 的深拷贝（避免测试改写模块级默认值）。"""
    return copy.deepcopy(DEFAULT_SETTINGS)


@contextlib.contextmanager
def _active(extensions: MarkdownExtensions) -> Iterator[None]:
    """临时切换当前生效扩展配置，结束后恢复默认。"""
    parser.set_active_extensions(extensions)
    try:
        yield
    finally:
        parser.set_active_extensions(parser.DEFAULT_EXTENSIONS)


# ---------------------------------------------------------------------------
# 1. 解析默认语义
# ---------------------------------------------------------------------------

def test_default_parses_superscript_and_subscript():
    segs = parser.parse_inline("X^2^ H~2~O")
    kinds = [(s.seg_type, s.raw, s.text) for s in segs]
    assert (SegType.SUPERSCRIPT, "^2^", "2") in kinds
    assert (SegType.SUBSCRIPT, "~2~", "2") in kinds
    assert "".join(s.raw for s in segs) == "X^2^ H~2~O"


def test_default_extensions_enable_both():
    assert parser.DEFAULT_EXTENSIONS == MarkdownExtensions(True, True)
    assert parser.active_extensions() == parser.DEFAULT_EXTENSIONS


def test_sup_sub_combine_with_other_formats():
    seg = parser.parse_inline("**^2^**")[0]
    assert seg.seg_type == SegType.STRONG
    assert seg.marks == (SegType.STRONG, SegType.SUPERSCRIPT)
    assert seg.raw == "**^2^**" and seg.text == "2"


# ---------------------------------------------------------------------------
# 2. 配置映射
# ---------------------------------------------------------------------------

def test_settings_keys_are_declared_once():
    keys = parser.EXTENSION_SETTING_KEYS
    assert keys == {
        "superscript": "markdown_superscript",
        "subscript": "markdown_subscript",
        "text_align": "markdown_text_align",
        "image_size": "markdown_image_size",
    }
    for key in keys.values():
        assert key in DEFAULT_SETTINGS
        assert DEFAULT_SETTINGS[key] is True


def test_extensions_from_settings_defaults_and_overrides():
    assert parser.extensions_from_settings({}) == MarkdownExtensions(True, True)
    assert parser.extensions_from_settings(None) == MarkdownExtensions(True, True)
    got = parser.extensions_from_settings(
        {"markdown_superscript": False, "markdown_subscript": True}
    )
    assert got == MarkdownExtensions(superscript=False, subscript=True)
    # 非布尔 / 损坏值按默认开启兼容，不因脏配置静默关掉语法
    assert parser.extensions_from_settings(
        {"markdown_superscript": "false", "markdown_subscript": 0}
    ) == MarkdownExtensions(True, True)


def test_extensions_signature_encodes_flags():
    assert parser.extensions_signature(MarkdownExtensions(True, True, True, True)) == 15
    assert parser.extensions_signature(MarkdownExtensions(False, True, True, True)) == 14
    assert parser.extensions_signature(MarkdownExtensions(True, False, True, True)) == 13
    assert parser.extensions_signature(MarkdownExtensions(True, True, False, True)) == 11
    assert parser.extensions_signature(MarkdownExtensions(True, True, True, False)) == 7
    assert parser.extensions_signature(MarkdownExtensions(False, False, False, False)) == 0


def test_load_settings_adds_extension_defaults_for_old_file(tmp_path, monkeypatch):
    import json

    import cs_markdown_editor.config.settings as cs

    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"show_footer": False}), encoding="utf-8")
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(path))
    loaded = cs.load_settings()
    assert loaded["markdown_superscript"] is True
    assert loaded["markdown_subscript"] is True
    assert loaded["markdown_text_align"] is True
    assert loaded["markdown_image_size"] is True


# ---------------------------------------------------------------------------
# 3. 开关语义
# ---------------------------------------------------------------------------

def test_disabling_superscript_keeps_literal_text_and_other_syntax():
    segs = parser.parse_inline(
        "X^2^ H~2~O ~~del~~",
        extensions=MarkdownExtensions(superscript=False, subscript=True),
    )
    assert [(s.seg_type, s.raw) for s in segs] == [
        (SegType.TEXT, "X^2^ H"),
        (SegType.SUBSCRIPT, "~2~"),
        (SegType.TEXT, "O "),
        (SegType.STRIKE, "~~del~~"),
    ]


def test_disabling_subscript_keeps_strikethrough():
    segs = parser.parse_inline(
        "X^2^ H~2~O ~~del~~",
        extensions=MarkdownExtensions(superscript=True, subscript=False),
    )
    assert [(s.seg_type, s.raw) for s in segs] == [
        (SegType.TEXT, "X"),
        (SegType.SUPERSCRIPT, "^2^"),
        (SegType.TEXT, " H~2~O "),
        (SegType.STRIKE, "~~del~~"),
    ]


def test_parse_markdown_and_serialize_keep_raw_when_disabled():
    source = "X^2^ 与 H~2~O"
    doc = parser.parse_markdown(
        source, extensions=MarkdownExtensions(False, False)
    )
    line = doc.lines[0]
    assert line.raw == source
    assert parser.serialize(doc) == source
    assert [s.seg_type for s in line.segments] == [SegType.TEXT]
    assert line.segments[0].text == source


def test_html_export_respects_explicit_extensions():
    source = "X^2^ H~2~O"
    assert parser.to_html(source).rstrip("\n") == "<p>X<sup>2</sup> H<sub>2</sub>O</p>"
    assert (
        parser.to_html(source, extensions=MarkdownExtensions(False, False)).rstrip("\n")
        == "<p>X^2^ H~2~O</p>"
    )
    assert (
        parser.to_html(source, extensions=MarkdownExtensions(False, True)).rstrip("\n")
        == "<p>X^2^ H<sub>2</sub>O</p>"
    )


def test_pandoc_export_flags_follow_extensions():
    assert _pandoc_extension_args(MarkdownExtensions(True, True)) == []
    assert _pandoc_extension_args(MarkdownExtensions(False, True)) == [
        "-f", "markdown-superscript"
    ]
    assert _pandoc_extension_args(MarkdownExtensions(True, False)) == [
        "-f", "markdown-subscript"
    ]
    assert _pandoc_extension_args(MarkdownExtensions(False, False)) == [
        "-f", "markdown-superscript-subscript"
    ]


def test_active_profile_drives_default_entrypoints():
    with _active(MarkdownExtensions(False, False)):
        segs = parser.parse_inline("X^2^ H~2~O")
        assert [s.seg_type for s in segs] == [SegType.TEXT]
        assert parser.to_html("X^2^ H~2~O").rstrip("\n") == "<p>X^2^ H~2~O</p>"
    # 恢复后语义解析回来
    assert any(s.seg_type == SegType.SUPERSCRIPT for s in parser.parse_inline("X^2^"))


def test_explicit_extensions_do_not_mutate_active_profile():
    assert parser.active_extensions() == parser.DEFAULT_EXTENSIONS
    parser.parse_inline("X^2^", extensions=MarkdownExtensions(False, False))
    assert parser.active_extensions() == parser.DEFAULT_EXTENSIONS


# ---------------------------------------------------------------------------
# 4. 整篇重解析
# ---------------------------------------------------------------------------

def test_reparse_document_updates_segments_in_place():
    doc = parser.parse_markdown("X^2^ 与 H~2~O\n正文")
    lines_before = list(doc.lines)
    raw_before = [line.raw for line in doc.lines]
    assert any(s.seg_type == SegType.SUPERSCRIPT for s in lines_before[0].segments)

    count = parser.reparse_document(doc, extensions=MarkdownExtensions(False, False))
    assert count == 2
    # 行身份 / 行号 / 源码 / 脏标记均不变
    assert list(doc.lines) == lines_before
    assert all(a is b for a, b in zip(doc.lines, lines_before))
    assert [line.raw for line in doc.lines] == raw_before
    assert doc.dirty is False
    assert all(
        s.seg_type != SegType.SUPERSCRIPT and s.seg_type != SegType.SUBSCRIPT
        for s in doc.lines[0].segments
    )

    parser.reparse_document(doc, extensions=MarkdownExtensions(True, True))
    kinds = [s.seg_type for s in doc.lines[0].segments]
    assert SegType.SUPERSCRIPT in kinds and SegType.SUBSCRIPT in kinds
    assert doc.lines[0].raw == raw_before[0]


# ---------------------------------------------------------------------------
# 5. 测量口径与设置界面
# ---------------------------------------------------------------------------

def test_supsub_font_size_shared_between_render_and_measure():
    assert sup_sub_font_size(16) == 12
    assert sup_sub_font_size(12) == 10  # 下限 10px

    single = new_segment(
        SegType.SUPERSCRIPT, "^2^", "2", marks=(SegType.SUPERSCRIPT,)
    )
    assert _seg_font_metrics(single, 16) == (FONT_MAIN, 12)

    combined = new_segment(
        SegType.STRONG,
        "**^2^**",
        "2",
        marks=(SegType.STRONG, SegType.SUBSCRIPT),
    )
    assert _seg_font_metrics(combined, 16)[0] == FONT_BOLD
    assert _seg_font_metrics(combined, 16)[1] == 12


@contextlib.contextmanager
def _render_settings() -> Iterator[tuple[RenderHarness, object, list]]:
    settings = _settings()
    calls: list = []
    mgr = ShortcutManager(settings, lambda k, v: calls.append((k, v)))
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: sd.SettingsDialog(
                open_state=True,
                tab="edit",
                settings=settings,
                theme_mode=ft.ThemeMode.LIGHT,
                shortcut_focus=(None, None),
                shortcut_mgr=mgr,
                on_close=lambda: calls.append(("close",)),
                on_select_tab=lambda t: calls.append(("tab", t)),
                on_update=lambda k, v: calls.append((k, v)),
                on_reset_all=lambda: calls.append(("reset_all",)),
                on_reset_shortcuts=lambda: calls.append(("reset_shortcuts",)),
                on_import=lambda: calls.append(("import",)),
                on_export=lambda: calls.append(("export",)),
                capturing=(None, None),
                on_capture_click=lambda layer, aid: calls.append(("capture", layer, aid)),
                on_cancel_capture_click=lambda: calls.append(("cancel_capture",)),
                on_open_recovery=lambda: calls.append(("recovery",)),
                on_pick_backup_dir=lambda: calls.append(("pick_dir",)),
                on_open_url=lambda url: calls.append(("url", url)),
                on_copy=lambda text: calls.append(("copy", text)),
            )
        )
        yield harness, tree, calls
    finally:
        harness.dispose()


def _switch_in_row(tree, label: str) -> ft.Switch:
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


def test_settings_edit_panel_has_extension_card_and_switches():
    with _render_settings() as (harness, tree, calls):
        texts = [n.value for n in walk(tree) if isinstance(n, ft.Text)]
        assert "扩展语法" in texts
        assert "X^2^ 渲染为 X²" in texts
        assert "H~2~O 渲染为 H₂O" in texts
        assert "![图|200x100](url) 按指定宽高显示（可只写宽或高）" in texts

        sup = _switch_in_row(tree, "上标")
        assert sup.value is True
        harness.interact(
            invoke,
            sup.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
        )
        assert ("markdown_superscript", False) in calls

        sub = _switch_in_row(tree, "下标")
        assert sub.value is True
        harness.interact(
            invoke,
            sub.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
        )
        assert ("markdown_subscript", False) in calls

        img = _switch_in_row(tree, "图片大小")
        assert img.value is True
        harness.interact(
            invoke,
            img.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
        )
        assert ("markdown_image_size", False) in calls


def test_settings_switches_reflect_disabled_values():
    settings = _settings()
    settings["markdown_superscript"] = False
    settings["markdown_subscript"] = False
    settings["markdown_image_size"] = False
    calls: list = []
    mgr = ShortcutManager(settings, lambda k, v: calls.append((k, v)))
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: sd.SettingsDialog(
                open_state=True,
                tab="edit",
                settings=settings,
                theme_mode=ft.ThemeMode.LIGHT,
                shortcut_focus=(None, None),
                shortcut_mgr=mgr,
                on_close=lambda: None,
                on_select_tab=lambda t: None,
                on_update=lambda k, v: calls.append((k, v)),
                on_reset_all=lambda: None,
                on_reset_shortcuts=lambda: None,
                on_import=lambda: None,
                on_export=lambda: None,
            )
        )
        assert _switch_in_row(tree, "上标").value is False
        assert _switch_in_row(tree, "下标").value is False
        assert _switch_in_row(tree, "图片大小").value is False
    finally:
        harness.dispose()


def _rendered_span_text(tree) -> str:
    """拼接渲染树里所有 TextSpan 文本（用来断言行内可视内容）。"""
    parts: list[str] = []
    for node in walk(tree):
        if isinstance(node, ft.Text) and node.spans:
            for span in node.spans:
                text = getattr(span, "text", None)
                if text:
                    parts.append(text)
    return "".join(parts)


def test_app_setting_change_reparses_open_documents(monkeypatch, tmp_path):
    """真实 App 端到端：从设置面板关闭下标 → 已打开文档即时按字面重渲染。

    首启示例文档（sample_shown=False）包含 `H~2~O`；关闭开关后应显示原始
    `H~2~O`，重新开启恢复下标渲染，全程行源码不变。
    """
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"sample_shown": False, "sidebar_open": False}),
        encoding="utf-8",
    )
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(path))
    harness = RenderHarness()
    try:
        parser.set_active_extensions(parser.DEFAULT_EXTENSIONS)
        harness.render(App)
        assert "H~2~O" not in _rendered_span_text(harness.tree)

        handler = harness.page.on_keyboard_event
        assert handler is not None
        harness.interact(
            handler,
            types.SimpleNamespace(key=",", ctrl=True, shift=False, alt=False, meta=False),
        )
        sub = _switch_in_row(harness.tree, "下标")
        harness.interact(
            invoke,
            sub.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
        )
        assert "H~2~O" in _rendered_span_text(harness.tree)
        assert json.loads(path.read_text(encoding="utf-8"))["markdown_subscript"] is False

        sub = _switch_in_row(harness.tree, "下标")
        harness.interact(
            invoke,
            sub.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=True)),
        )
        assert "H~2~O" not in _rendered_span_text(harness.tree)
    finally:
        parser.set_active_extensions(parser.DEFAULT_EXTENSIONS)
        harness.dispose()


# 文件路径仅用于确认测试位于项目内（同其它测试模块惯例）
_ROOT = Path(__file__).resolve().parent.parent
assert (_ROOT / "src" / "cs_markdown_editor" / "parser" / "options.py").is_file()