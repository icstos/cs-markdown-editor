"""编辑区焦点下 F2 重命名当前文件测试。

需求：编辑文件时（焦点在编辑区），按 F2 修改当前文件的文件名。
- 侧边栏可用且当前文件可见 → 复用文件树原位重命名（预填全名、全选、回车落盘）；
- 侧边栏不可用（关闭 / 非文件面板）→ 回退重命名输入对话框；
- 无文件路径（未保存新文件）→ 不产生输入框 / 对话框；
- 文件树焦点行上的 F2 仍重命名该行（原有语义回归）。
"""

import os
import sys
import time
import types
from pathlib import Path
from unittest.mock import patch

import pytest
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.app import App
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".editor-f2-rename-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"


def _host(h: RenderHarness):
    for node in walk(h.tree):
        if type(node).__name__ == "Component":
            ref = node._state.last_kwargs.get("host")
            if ref is not None and getattr(ref, "current", None) is not None:
                return ref.current
    raise AssertionError("渲染树里找不到 AppContext")


def _settle(h: RenderHarness, rounds: int = 5, delay: float = 0.1) -> None:
    for _ in range(rounds):
        time.sleep(delay)
        h.pump()


def _press(h: RenderHarness, key: str, ctrl=False, shift=False, alt=False) -> None:
    handler = h.page.on_keyboard_event
    assert handler is not None
    event = types.SimpleNamespace(key=key, ctrl=ctrl, shift=shift, alt=alt, meta=False)
    h.interact(handler, event)


def _inline_fields(h: RenderHarness, name: str) -> list[ft.TextField]:
    return [
        n for n in walk(h.tree)
        if isinstance(n, ft.TextField) and n.value == name
    ]


def _row_click(h: RenderHarness, name: str):
    for node in walk(h.tree):
        if getattr(node, "on_click", None) is None:
            continue
        values = [getattr(n, "value", None) for n in walk(node)]
        if name in values:
            return node.on_click
    return None


@pytest.fixture
def app(monkeypatch, tmp_path):
    _SETTINGS_FILE.unlink(missing_ok=True)
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SETTINGS_FILE))
    with patch(
        "cs_markdown_editor.services.ui_feedback.show_snack", lambda page, msg: None
    ):
        (tmp_path / "alpha.md").write_text("# A\n", encoding="utf-8")
        (tmp_path / "beta.md").write_text("# B\n", encoding="utf-8")
        h = RenderHarness()
        h.render(App)
        _settle(h)
        ctx = _host(h)
        h.interact(
            lambda: ctx.set_settings(
                {
                    **ctx.settings,
                    "workspace_folder": str(tmp_path),
                    "sidebar_open": True,
                    "sidebar_panel": "files",
                }
            )
        )
        _settle(h)
        try:
            yield h, ctx, tmp_path
        finally:
            h.dispose()


def _open_in_editor(h, ctx, path: Path):
    """打开文件并模拟焦点落到编辑区（清除文件树焦点行）。"""
    h.interact(lambda: ctx.open_file_by_path(str(path)))
    _settle(h)
    h.interact(lambda: ctx.clear_sidebar_focus())
    _settle(h)


def test_editor_f2_renames_current_file_inline(app):
    """焦点在编辑区 + 侧边栏文件树可见 → F2 原位重命名当前文件并同步标签。"""
    h, ctx, ws = app
    _open_in_editor(h, ctx, ws / "alpha.md")
    assert not _inline_fields(h, "alpha.md")

    _press(h, "F2")
    _settle(h)
    fields = _inline_fields(h, "alpha.md")
    assert len(fields) == 1, "编辑区焦点按 F2 应出现当前文件的原位重命名输入框"
    assert ctx.host_ref.current.file_dialog is None, "侧边栏可用时不应弹对话框"
    field = fields[0]
    assert field.selection is not None
    assert field.selection.base_offset == 0
    assert field.selection.extent_offset == len("alpha.md"), "应全选原文件名"

    h.interact(
        field.on_change,
        types.SimpleNamespace(control=types.SimpleNamespace(value="alpha2.md")),
    )
    h.interact(
        field.on_submit,
        types.SimpleNamespace(control=types.SimpleNamespace(value="alpha2.md")),
    )
    _settle(h)

    assert not (ws / "alpha.md").exists()
    assert (ws / "alpha2.md").exists()
    tabs = ctx.tabs_ref.current
    want = os.path.normcase(os.path.abspath(str(ws / "alpha2.md")))
    assert any(
        t.get("file_path")
        and os.path.normcase(os.path.abspath(t["file_path"])) == want
        for t in tabs
    ), "当前标签路径应随重命名同步"


def test_editor_f2_falls_back_to_dialog_when_sidebar_closed(app):
    """侧边栏关闭 / 不可用时，编辑区 F2 回退重命名输入对话框（预填当前文件名）。"""
    h, ctx, ws = app
    _open_in_editor(h, ctx, ws / "beta.md")
    h.interact(
        lambda: ctx.update_setting("sidebar_open", False)
    )
    _settle(h)

    _press(h, "F2")
    _settle(h)
    dlg = ctx.host_ref.current.file_dialog
    assert dlg is not None, "侧边栏关闭时应回退弹出重命名对话框"
    assert dlg["action"] == "rename"
    assert os.path.normcase(os.path.abspath(dlg["target"])) == os.path.normcase(
        os.path.abspath(str(ws / "beta.md"))
    )
    assert dlg["input_value"] == "beta.md"


def test_editor_f2_with_untitled_doc_is_noop(app):
    """未保存的新文件没有文件名可改：F2 不弹窗、不出现输入框。"""
    h, ctx, _ws = app
    _press(h, "F2")
    _settle(h)
    assert ctx.host_ref.current.file_dialog is None
    assert not any(
        isinstance(n, ft.TextField) and getattr(n, "value", None) in ("alpha.md", "beta.md")
        for n in walk(h.tree)
    )


def test_sidebar_focused_row_f2_still_renames_that_row(app):
    """回归：焦点在文件树行上时 F2 仍重命名该聚焦行，不被编辑区逻辑抢走。"""
    h, ctx, _ws = app
    click = _row_click(h, "alpha")
    assert click is not None
    h.interact(click, None)
    _settle(h)
    _press(h, "F2")
    _settle(h)
    assert _inline_fields(h, "alpha.md"), "文件树焦点行 F2 应原位重命名该行"
    assert ctx.host_ref.current.file_dialog is None
