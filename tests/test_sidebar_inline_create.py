"""文件树行内新建测试：按焦点定位目标文件夹 / 默认名进入修改态 / 回车创建。

需求：创建文件或文件夹时，根据焦点直接在相应的文件夹下创建（焦点在文件夹 →
其内；焦点在文件 → 该文件所在目录；无焦点 → 菜单路径/工作区根目录），
名称为「新建文件 / 新建文件夹」，进入修改状态（预填并全选），回车即生成创建。

覆盖：
1. unique_new_name：默认名（新建文件.md / 新建文件夹）及重名去重；
2. 焦点文件夹 → 原位新建文件：输入框在目标文件夹下（缩进更深）、预填全选、
   未回车前不落盘，回车后创建并打开；
3. 焦点文件 → 新建在其所在目录；
4. 焦点文件夹 → 原位新建文件夹（默认名「新建文件夹」）；
5. Esc 取消：不生成任何项；空名回车同样不生成；
6. 失焦 / 点击其他行：提交创建并聚焦新行；
7. 默认名唯一：已有「新建文件」时预填「新建文件_1.md」，再有「_1」则「_2」；
8. 空白菜单（右键根目录）在有焦点时同样按焦点创建；
9. 侧边栏不可用（面板不在文件）时回退输入对话框。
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

_SANDBOX = Path(__file__).resolve().parent / ".inline-create-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"


# ---------------- 辅助 ----------------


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


def _press(h: RenderHarness, key: str) -> None:
    handler = h.page.on_keyboard_event
    assert handler is not None
    h.interact(handler, types.SimpleNamespace(
        key=key, ctrl=False, shift=False, alt=False, meta=False
    ))


def _row_click(h: RenderHarness, name: str):
    for node in walk(h.tree):
        if getattr(node, "on_click", None) is None:
            continue
        values = [getattr(n, "value", None) for n in walk(node)]
        if name in values:
            return node.on_click
    return None


def _fields(h: RenderHarness) -> list[ft.TextField]:
    return [
        n for n in walk(h.tree)
        if isinstance(n, ft.TextField) and isinstance(n.value, str) and n.value
    ]


def _field(h: RenderHarness, name: str) -> ft.TextField:
    matches = [f for f in _fields(h) if f.value == name]
    assert len(matches) == 1, f"预期一个 name={name!r} 的输入框，实得 {[f.value for f in _fields(h)]}"
    return matches[0]


def _indent_of(tree, target) -> float | None:
    """包含 target 控件的各层 Container 左内边距（取最大：行容器那层 = 缩进）。"""
    pads = []
    for node in walk(tree):
        if not isinstance(node, ft.Container) or node.content is None:
            continue
        if any(c is target for c in walk(node.content)):
            left = getattr(node.padding, "left", None)
            if left is not None:
                pads.append(left)
    return max(pads) if pads else None


def _submit(h, field: ft.TextField, value: str) -> None:
    h.interact(field.on_change, types.SimpleNamespace(
        control=types.SimpleNamespace(value=value)))
    h.interact(field.on_submit, types.SimpleNamespace(
        control=types.SimpleNamespace(value=value)))
    _settle(h)


@pytest.fixture
def app(monkeypatch, tmp_path):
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


# ---------------- 1. 默认名唯一 ----------------


def test_unique_new_name_defaults_and_dedupe(tmp_path):
    from cs_markdown_editor.services.file_ops import unique_new_name

    assert unique_new_name(str(tmp_path), "file") == "新建文件.md"
    assert unique_new_name(str(tmp_path), "folder") == "新建文件夹"
    (tmp_path / "新建文件.md").write_text("", encoding="utf-8")
    assert unique_new_name(str(tmp_path), "file") == "新建文件_1.md"
    (tmp_path / "新建文件_1.md").write_text("", encoding="utf-8")
    assert unique_new_name(str(tmp_path), "file") == "新建文件_2.md"
    (tmp_path / "新建文件夹").mkdir()
    assert unique_new_name(str(tmp_path), "folder") == "新建文件夹_1"


# ---------------- 2. 焦点文件夹下原位新建文件 ----------------


def test_new_file_created_in_focused_folder_via_inline_edit(app):
    h, ctx, ws = app
    # 点击文件夹行：焦点落到 adir（同时展开）
    h.interact(_row_click(h, "adir"), None)
    _settle(h)

    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws)))
    _settle(h)

    # 输入框出现在 adir 之下（缩进比根级行更深），预填全选「新建文件.md」
    field = _field(h, "新建文件.md")
    assert field.autofocus is True
    assert field.selection is not None
    assert field.selection.base_offset == 0
    assert field.selection.extent_offset == len("新建文件.md"), "进入修改状态应全选默认名"
    indent = _indent_of(h.tree, field)
    assert indent is not None and indent > 12, f"新行应在焦点文件夹内（缩进更深），实得 {indent}"
    assert (ws / "新建文件.md").exists() is False
    assert list((ws / "adir").iterdir()) == [], "回车前不得提前落盘"
    assert ctx.file_dialog is None, "应走原位输入，不弹对话框"

    _submit(h, field, "笔记.md")
    assert (ws / "adir" / "笔记.md").exists(), "回车后应在焦点文件夹内生成文件"
    assert not (ws / "笔记.md").exists(), "不应在根目录生成"
    assert not _fields(h), "提交后输入框应退出编辑态"
    # 新文件已在编辑器打开（与对话框创建路径同语义）
    want = os.path.normcase(os.path.abspath(str(ws / "adir" / "笔记.md")))
    assert any(
        t.get("file_path")
        and os.path.normcase(os.path.abspath(t["file_path"])) == want
        for t in ctx.tabs_ref.current
    ), "新建文件应同步打开为标签"


def test_new_file_on_focused_file_uses_its_parent_dir(app):
    h, ctx, ws = app
    h.interact(_row_click(h, "alpha"), None)
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws / "alpha.md")))
    _settle(h)
    field = _field(h, "新建文件.md")
    _submit(h, field, "gamma.md")
    assert (ws / "gamma.md").exists()
    assert (ws / "adir" / "gamma.md").exists() is False


# ---------------- 3. 焦点文件夹下原位新建文件夹 ----------------


def test_new_folder_created_in_focused_folder(app):
    h, ctx, ws = app
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_folder", str(ws / "adir")))
    _settle(h)
    field = _field(h, "新建文件夹")
    assert field.selection.base_offset == 0
    assert field.selection.extent_offset == len("新建文件夹")
    assert not (ws / "adir" / "新建文件夹").exists(), "回车前不得落盘"
    _submit(h, field, "sub")
    assert (ws / "adir" / "sub").is_dir()
    assert not (ws / "sub").exists()
    # 创建后焦点落到新行：紧接 F2 即原位重命名该新文件夹
    _settle(h)
    _press(h, "F2")
    _settle(h)
    assert _field(h, "sub")


# ---------------- 4. 取消 / 空名 ----------------


def test_escape_cancels_inline_create_without_touching_disk(app):
    h, ctx, ws = app
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws)))
    _settle(h)
    field = _field(h, "新建文件.md")
    h.interact(field.on_focus, None)
    assert ctx.native_input_ref.current == "file_rename"

    _press(h, "Escape")
    _settle(h)
    assert not _fields(h), "Esc 应退出行内新建"
    assert list((ws / "adir").iterdir()) == [], "Esc 取消不得创建任何项"
    assert ctx.native_input_ref.current is None, "取消后应清掉焦点域 token"


def test_empty_name_on_enter_does_not_create(app):
    h, ctx, ws = app
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws)))
    _settle(h)
    field = _field(h, "新建文件.md")
    _submit(h, field, "   ")
    assert not _fields(h)
    assert list((ws / "adir").iterdir()) == []


# ---------------- 5. 失焦 / 点击其他行提交 ----------------


def test_clicking_another_row_commits_inline_create(app):
    h, ctx, ws = app
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws)))
    _settle(h)
    field = _field(h, "新建文件.md")
    h.interact(field.on_change, types.SimpleNamespace(
        control=types.SimpleNamespace(value="blur_created.md")))
    # 点击另一行（alpha）：先把新建提交，再切换焦点
    click = _row_click(h, "alpha")
    h.interact(click, None)
    _settle(h)
    assert (ws / "adir" / "blur_created.md").exists(), "点击其他行应提交创建"
    assert not _fields(h)


def test_blur_commits_inline_create(app):
    h, ctx, ws = app
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_folder", str(ws)))
    _settle(h)
    field = _field(h, "新建文件夹")
    h.interact(field.on_change, types.SimpleNamespace(
        control=types.SimpleNamespace(value="from_blur")))
    h.interact(field.on_blur, types.SimpleNamespace(control=field))
    _settle(h)
    assert (ws / "adir" / "from_blur").is_dir()


# ---------------- 6. 默认名去重 / 空白菜单按焦点 ----------------


def test_default_name_dedupes_against_existing_file(app, tmp_path):
    h, ctx, ws = app
    (ws / "新建文件.md").write_text("", encoding="utf-8")
    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws)))
    _settle(h)
    field = _field(h, "新建文件_1.md")
    _submit(h, field, "新建文件_1.md")
    assert (ws / "新建文件_1.md").exists()


def test_blank_context_menu_uses_focused_folder(app):
    h, ctx, ws = app
    h.interact(_row_click(h, "adir"), None)  # 焦点在 adir
    _settle(h)
    # 空白菜单传的是根目录路径：按焦点应落在 adir 内
    h.interact(lambda: ctx.on_sidebar_context_action("new_folder", str(ws)))
    _settle(h)
    field = _field(h, "新建文件夹")
    _submit(h, field, "from_blank")
    assert (ws / "adir" / "from_blank").is_dir()
    assert not (ws / "from_blank").exists()


def test_explicit_dir_ignores_focus(app):
    """标签菜单等明确指定目录（use_focus=False）时尊重给定目录而非焦点行。"""
    h, ctx, ws = app
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    h.interact(lambda: ctx.request_sidebar_create("file", str(ws), False))
    _settle(h)
    field = _field(h, "新建文件.md")
    _submit(h, field, "tab_side.md")
    assert (ws / "tab_side.md").exists()
    assert not (ws / "adir" / "tab_side.md").exists()


# ---------------- 7. 不可行时回退对话框 ----------------


def test_fallback_to_dialog_when_sidebar_unavailable(app):
    h, ctx, ws = app
    # 切到搜索面板（文件树不可见）→ 行内新建不可行，应回退输入对话框
    h.interact(lambda: ctx.set_settings({**ctx.settings, "sidebar_panel": "search"}))
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws)))
    _settle(h)
    fresh = _host(h)  # 重渲染后取最新上下文（状态变更已落新快照）
    assert fresh.file_dialog is not None, "面板不可见时应回退输入对话框"
    assert fresh.file_dialog["action"] == "new_file"
    assert not _fields(h)


def test_sidebar_inline_create_does_not_use_dialog(app):
    h, ctx, ws = app
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_folder", str(ws / "adir")))
    _settle(h)
    assert _field(h, "新建文件夹")
    assert ctx.file_dialog is None


# ---------------- 8. 虚拟行位置：目标文件夹行的紧后、其子项之前 ----------------


def test_pending_row_sits_under_folder_before_existing_children(app):
    h, ctx, ws = app
    (ws / "adir" / "inner.md").write_text("# inner\n", encoding="utf-8")
    h.interact(lambda: ctx.bump_fs_version())
    _settle(h)
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws)))
    _settle(h)
    field = _field(h, "新建文件.md")

    tree_view = None
    for node in walk(h.tree):
        if isinstance(node, ft.ListView) and any(
            n is field for n in walk(node)
        ):
            tree_view = node
            break
    assert tree_view is not None, "未找到承载新建输入框的文件树列表"
    idx_dir = idx_pending = idx_inner = -1
    for i, row in enumerate(tree_view.controls):
        nodes = list(walk(row))
        if any(isinstance(n, ft.Text) and n.value == "adir" for n in nodes):
            idx_dir = i
        if any(n is field for n in nodes):
            idx_pending = i
        if any(isinstance(n, ft.Text) and n.value == "inner" for n in nodes):
            idx_inner = i
    assert idx_dir >= 0 and idx_pending >= 0 and idx_inner >= 0, (
        idx_dir, idx_pending, idx_inner
    )
    assert idx_pending == idx_dir + 1, "新建行应紧贴在目标文件夹行之后（其子项层级首位）"
    assert idx_inner > idx_pending, "现有子项排在新建行之后"


# ---------------- 9. 进入修改态后主动聚焦输入框 ----------------


def _spy_textfield_focus(monkeypatch):
    calls: list = []

    async def _record(self):
        calls.append(self)

    monkeypatch.setattr(ft.TextField, "focus", _record)
    return calls


def test_entering_inline_create_focuses_field(monkeypatch, app):
    h, ctx, ws = app
    calls = _spy_textfield_focus(monkeypatch)
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws)))
    _settle(h)
    field = _field(h, "新建文件.md")
    assert field in calls, "进入新建修改态后应调用输入框的 focus()"
    assert calls.count(field) >= 2, "应补焦一次，防止客户端重建把焦点冲掉"


def test_default_name_sequence_uses_underscore_index(app):
    """目录已有「新建文件」「新建文件_1」→ 默认名应为「新建文件_2.md」，且全选预填。"""
    h, ctx, ws = app
    (ws / "新建文件.md").write_text("", encoding="utf-8")
    (ws / "新建文件_1.md").write_text("", encoding="utf-8")
    h.interact(lambda: ctx.on_sidebar_context_action("new_file", str(ws)))
    _settle(h)
    field = _field(h, "新建文件_2.md")
    assert field.selection.base_offset == 0
    assert field.selection.extent_offset == len("新建文件_2.md")
