"""文件树 F2 原位重命名测试（焦点在文件 / 文件夹上）。

需求：焦点在文件或文件夹上时按 F2 修改名称——在原行把名称变成预填且全选原名的
输入框（不弹对话框），回车 / 失焦提交，Esc 取消。覆盖：

1. 快捷键「重命名」登记进 ACTION_REGISTRY，浏览 / 编辑两层默认均为 F2；
2. 点击文件行 → F2 → 行内出现 TextField：value=原名、全选、autofocus；
   回车后磁盘改名成功，引用该路径的标签同步更新；
3. 文件夹行同理，改名后目录名更新；
4. Esc 取消：不落盘，输入框消失，焦点域 token 清空；
5. 右键菜单「重命名」走同一原位交互（不弹对话框）；
6. 未聚焦任何文件 / 文件夹时 F2 不产生输入框。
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
from cs_markdown_editor.services.shortcuts import (
    ACTION_REGISTRY,
    DEFAULT_SHORTCUTS,
    normalize,
)
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".inline-rename-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"


# ---------------- 辅助 ----------------


def _host(h: RenderHarness):
    """取当前 AppContext（GlobalMenu 的 host ref 由 App 每次渲染改写）。"""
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


def _row_click(h: RenderHarness, name: str):
    for node in walk(h.tree):
        if getattr(node, "on_click", None) is None:
            continue
        values = [getattr(n, "value", None) for n in walk(node)]
        if name in values:
            return node.on_click
    return None


def _inline_fields(h: RenderHarness, name: str) -> list[ft.TextField]:
    return [
        n
        for n in walk(h.tree)
        if isinstance(n, ft.TextField) and n.value == name
    ]


@pytest.fixture
def app(monkeypatch, tmp_path):
    """真实 App + 临时工作区文件夹（隔离设置文件）。"""
    _SETTINGS_FILE.unlink(missing_ok=True)
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SETTINGS_FILE))
    with patch(
        "cs_markdown_editor.services.ui_feedback.show_snack", lambda page, msg: None
    ):
        (tmp_path / "alpha.md").write_text("# A\n", encoding="utf-8")
        (tmp_path / "beta.md").write_text("# B\n", encoding="utf-8")
        (tmp_path / "adir").mkdir()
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


# ---------------- 1. 快捷键登记 ----------------


def test_rename_shortcut_registered_with_f2_defaults():
    action = next((a for a in ACTION_REGISTRY if a.id == "rename"), None)
    assert action is not None, "ACTION_REGISTRY 缺少「重命名」动作"
    assert action.scope == "both", "浏览态 / 编辑态都应可触发"
    assert normalize(action.default["browse"]) == "f2"
    assert normalize(action.default["edit"]) == "f2"
    assert normalize(DEFAULT_SHORTCUTS["browse"]["rename"]) == "f2"
    assert normalize(DEFAULT_SHORTCUTS["edit"]["rename"]) == "f2"


# ---------------- 2. 文件行内原位重命名 ----------------


def test_f2_renames_focused_file_inline_and_syncs_tabs(app):
    h, ctx, ws = app
    regular = [
        n.value for n in walk(h.tree) if isinstance(n, ft.Text) and isinstance(n.value, str)
    ]
    assert "alpha" in regular, "常态 .md 文件应隐藏后缀名"
    assert "alpha.md" not in regular, "常态不应显示 .md 后缀名"
    click = _row_click(h, "alpha")
    assert click is not None, "未找到 alpha 行的点击回调"
    h.interact(click, None)
    _settle(h)

    _press(h, "F2")
    _settle(h)
    fields = _inline_fields(h, "alpha.md")
    assert len(fields) == 1, "F2 后应在原行出现预填原名的原位输入框"
    field = fields[0]
    assert field.autofocus is True
    assert field.selection is not None
    assert field.selection.base_offset == 0
    assert field.selection.extent_offset == len("alpha.md"), "进入编辑必须全选原文件名"
    assert (ws / "alpha.md").exists(), "进入编辑阶段不应提前改盘"

    h.interact(
        field.on_change,
        types.SimpleNamespace(control=types.SimpleNamespace(value="alpha2.md")),
    )
    h.interact(
        field.on_submit,
        types.SimpleNamespace(control=types.SimpleNamespace(value="alpha2.md")),
    )
    _settle(h)

    assert not (ws / "alpha.md").exists(), "提交后旧文件应已改名"
    assert (ws / "alpha2.md").exists(), "提交后应落盘为新名称"
    tabs = ctx.tabs_ref.current
    want = os.path.normcase(os.path.abspath(str(ws / "alpha2.md")))
    assert any(
        t.get("file_path")
        and os.path.normcase(os.path.abspath(t["file_path"])) == want
        for t in tabs
    ), "引用重命名文件的标签路径应同步更新"
    assert not _inline_fields(h, "alpha.md"), "提交后输入框应退出编辑态"
    regular_names = [
        n.value for n in walk(h.tree) if isinstance(n, ft.Text) and isinstance(n.value, str)
    ]
    assert "alpha2" in regular_names, "常态应显示不含 .md 后缀的文件名"


def test_f2_renames_focused_folder_inline(app):
    h, _ctx, ws = app
    click = _row_click(h, "adir")
    assert click is not None, "未找到文件夹行的点击回调"
    h.interact(click, None)
    _settle(h)

    _press(h, "F2")
    _settle(h)
    fields = _inline_fields(h, "adir")
    assert len(fields) == 1, "文件夹行也应可原位重命名"
    field = fields[0]
    assert field.selection.base_offset == 0
    assert field.selection.extent_offset == len("adir")

    h.interact(
        field.on_submit,
        types.SimpleNamespace(control=types.SimpleNamespace(value="bdir")),
    )
    _settle(h)
    assert not (ws / "adir").exists()
    assert (ws / "bdir").is_dir()


# ---------------- 3. Esc 取消 / 右键入口 / 未聚焦静默 ----------------


def test_escape_cancels_inline_rename_without_touching_disk(app):
    h, ctx, ws = app
    h.interact(_row_click(h, "beta"), None)
    _settle(h)
    _press(h, "F2")
    _settle(h)
    fields = _inline_fields(h, "beta.md")
    assert len(fields) == 1
    field = fields[0]
    # 模拟输入框获得焦点：焦点域 token 置为 file_rename
    h.interact(field.on_focus, None)
    assert ctx.native_input_ref.current == "file_rename"

    _press(h, "Escape")
    _settle(h)
    assert not _inline_fields(h, "beta.md"), "Esc 应退出原位重命名"
    assert (ws / "beta.md").exists(), "取消不得改盘"
    assert ctx.native_input_ref.current is None, "取消后应清掉焦点域 token"


def test_context_menu_rename_uses_inline_editor_not_dialog(app):
    h, ctx, ws = app
    h.interact(
        lambda: ctx.on_sidebar_context_action("rename", str(ws / "beta.md"))
    )
    _settle(h)
    assert _inline_fields(h, "beta.md"), "右键「重命名」应走原位输入框"
    assert ctx.file_dialog is None, "不应弹出输入对话框"


def test_f2_without_focused_row_is_noop(app):
    h, _ctx, _ws = app
    _press(h, "F2")
    _settle(h)
    assert not _inline_fields(h, "alpha.md")
    assert not _inline_fields(h, "beta.md")
    assert not _inline_fields(h, "adir")


# ---------------- 4. 常态隐藏 .md 后缀 / 重命名视觉层级 ----------------


def test_markdown_suffix_hidden_in_regular_state_only():
    """常态隐藏 Markdown 扩展名（.md/.markdown），非 Markdown 文件保持全名。"""
    from cs_markdown_editor.views.sidebar import _display_file_name

    assert _display_file_name("note.md") == "note"
    assert _display_file_name("note.markdown") == "note"
    assert _display_file_name("NOTE.MD") == "NOTE"
    assert _display_file_name("main.py") == "main.py"
    assert _display_file_name("pic.png") == "pic.png"
    assert _display_file_name("archive.md.lnk") == "archive.md.lnk"


def test_rename_editing_visual_is_stronger_than_focus_and_normal():
    """重命名行（editing）的视觉层级明显强于聚焦行与常规行。"""
    from types import SimpleNamespace

    from cs_markdown_editor.views._widgets import _list_item

    c = SimpleNamespace(link="#1677FF", surface="#FFFFFF")
    body = ft.Text("x")
    normal = _list_item(body, c)
    focused = _list_item(body, c, focused=True)
    editing = _list_item(body, c, focused=True, editing=True)

    assert normal.bgcolor is None and normal.foreground_decoration is None
    assert focused.bgcolor is not None and focused.foreground_decoration is not None
    assert not focused.shadow, "聚焦态靠底色 + 细描边区分，不叠加聚焦环"
    assert editing.bgcolor == c.surface
    assert editing.foreground_decoration is not None
    assert editing.shadow, "编辑态应有聚焦环，与聚焦行明显区分"
    assert editing.bgcolor != focused.bgcolor


# ---------------- 5. 进入修改态后主动聚焦输入框 ----------------


def _spy_textfield_focus(monkeypatch):
    calls: list = []

    async def _record(self):
        calls.append(self)

    monkeypatch.setattr(ft.TextField, "focus", _record)
    return calls


def test_entering_rename_focuses_inline_field_with_caret(monkeypatch, app):
    """按 F2 进入修改态：必须显式把键盘焦点交给输入框并激活编辑光标。

    仅靠 autofocus 不够——Flutter 的 autofocus 只在焦点域里没有其他焦点时生效，
    编辑器光标 TextField 仍持有焦点时新输入框拿不到光标。
    """
    h, _ctx, _ws = app
    calls = _spy_textfield_focus(monkeypatch)
    h.interact(_row_click(h, "alpha"), None)
    _settle(h)
    _press(h, "F2")
    _settle(h)
    field = _inline_fields(h, "alpha.md")[0]
    assert field in calls, "进入修改态后应调用输入框的 focus()"
    assert calls.count(field) >= 1
    assert field.selection is not None
    assert field.selection.extent_offset == len("alpha.md"), "聚焦后仍全选原名"
    # 补焦：客户端应用新树后的第二次确认（同一次 effect 内完成，会话仍活跃）
    assert calls.count(field) >= 2, "应补焦一次，防止客户端重建把焦点冲掉"
