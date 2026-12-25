"""文件树 Shift 多选与批量拖拽测试。

覆盖：
1. 纯选区逻辑：单选 / Shift 连选 / Ctrl 点选 / 可见行收敛 / 拖拽载荷；
2. 落点校验与拖拽部件：多载荷过滤、目标在被选文件夹内整组拒绝、批量反馈文案；
3. 批量移动服务：多文件同移、同名自动重命名、父子同时选中只移父、失败不影响其余项；
4. 真实 App + RenderHarness：Shift+点击连选不打开文件；拖起选中行即拖出整个选区；
   未选中行只拖自己；落盘结果与提示文案正确。
"""

from __future__ import annotations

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
from cs_markdown_editor.app._file_dialogs import _move_feedback
from cs_markdown_editor.services import file_ops
from cs_markdown_editor.views import _line_helpers, _widgets
from cs_markdown_editor.views._tree_selection import (
    SelectMode,
    SelectionState,
    drag_payload_for,
    reconcile_selection,
    remap_moved_path,
    remove_paths,
    selection_for_click,
)
from cs_markdown_editor.views._widgets import (
    _drag_feedback,
    _drop_payload,
    _list_item,
    _wrap_drop_target,
)
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".multi-select-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"
_ROW_H = 28


# ---------------- 纯选区逻辑 ----------------


def test_click_replace_single_selection():
    visible = ["a", "b", "c"]
    nxt = selection_for_click(
        SelectionState(), mode=SelectMode.REPLACE, target="b", visible=visible
    )
    assert nxt.paths == ("b",)
    assert nxt.anchor == "b"


def test_shift_range_selects_contiguous_visible_rows_and_keeps_anchor():
    visible = ["a", "b", "c", "d"]
    state = selection_for_click(
        SelectionState(), mode=SelectMode.REPLACE, target="b", visible=visible
    )
    nxt = selection_for_click(
        state, mode=SelectMode.RANGE, target="d", visible=visible
    )
    assert nxt.paths == ("b", "c", "d")
    assert nxt.anchor == "b", "锚点保持不动，后续 Shift 点击继续从原锚点扩展"
    back = selection_for_click(
        nxt, mode=SelectMode.RANGE, target="a", visible=visible
    )
    assert back.paths == ("a", "b")
    assert back.anchor == "b"


def test_shift_range_without_visible_anchor_falls_back_to_single():
    nxt = selection_for_click(
        SelectionState(("x",), "x"),
        mode=SelectMode.RANGE,
        target="b",
        visible=["a", "b"],
    )
    assert nxt.paths == ("b",)
    assert nxt.anchor == "b"


def test_ctrl_toggle_adds_and_removes_with_visible_order():
    visible = ["a", "b", "c"]
    state = selection_for_click(
        SelectionState(), mode=SelectMode.REPLACE, target="a", visible=visible
    )
    state = selection_for_click(
        state, mode=SelectMode.TOGGLE, target="c", visible=visible
    )
    assert state.paths == ("a", "c")
    assert state.anchor == "c"
    state = selection_for_click(
        state, mode=SelectMode.TOGGLE, target="c", visible=visible
    )
    assert state.paths == ("a",)
    assert state.anchor == "c"


def test_reconcile_prunes_hidden_paths_and_anchor():
    state = SelectionState(("a", "b", "c"), "b")
    nxt = reconcile_selection(state, ["a", "c"])
    assert nxt.paths == ("a", "c")
    assert nxt.anchor == "a", "锚点被隐藏时收敛到选区首行"
    assert reconcile_selection(state, []) == SelectionState()


def test_drag_payload_selected_row_drags_whole_selection_else_self():
    selection = ("a", "b")
    assert drag_payload_for("a", selection) == ("a", "b")
    assert drag_payload_for("z", selection) == ("z",)
    assert drag_payload_for("a", ()) == ("a",)


def test_remap_moved_path_maps_exact_and_descendant():
    moved = [(os.path.join("ws", "dir"), os.path.join("ws", "dst", "dir"))]
    assert remap_moved_path(os.path.join("ws", "dir"), moved) == os.path.join(
        "ws", "dst", "dir"
    )
    assert remap_moved_path(
        os.path.join("ws", "dir", "child.md"), moved
    ) == os.path.join("ws", "dst", "dir", "child.md")
    assert remap_moved_path(os.path.join("ws", "other.md"), moved) == os.path.join(
        "ws", "other.md"
    )
    assert remap_moved_path(None, moved) is None


def test_remove_paths_keeps_unmoved_selection_and_fixes_anchor():
    state = SelectionState(("a", "b", "c"), "a")
    nxt = remove_paths(state, ["a"])
    assert nxt.paths == ("b", "c")
    assert nxt.anchor == "b"
    assert remove_paths(SelectionState(("a",), "a"), ["a"]) == SelectionState()


# ---------------- 落点校验 / 拖拽部件 ----------------


def test_drop_payload_filters_multi_and_skips_items_already_in_dst(tmp_path):
    src_a = tmp_path / "a.md"
    src_b = tmp_path / "b.md"
    src_a.write_text("a")
    src_b.write_text("b")
    dst = tmp_path / "dst"
    dst.mkdir()
    (dst / "b.md").write_text("dup")
    payload = (str(src_a), str(src_b))
    assert _drop_payload(payload, str(dst)) == (str(src_a), str(src_b))
    # 目标不是目录 / None：全部拒绝
    assert _drop_payload(payload, None) == ()
    assert _drop_payload(payload, str(src_a)) == ()


def test_drop_payload_rejects_whole_group_when_dst_inside_selected_folder(tmp_path):
    folder = tmp_path / "folder"
    (folder / "inner").mkdir(parents=True)
    file_a = tmp_path / "a.md"
    file_a.write_text("a")
    payload = (str(folder), str(file_a))
    assert _drop_payload(payload, str(folder)) == (), "目标是选中文件夹本身 → 整组拒绝"
    assert _drop_payload(payload, str(folder / "inner")) == (), "目标在选中文件夹内 → 整组拒绝"
    dst = tmp_path / "dst"
    dst.mkdir()
    assert _drop_payload(payload, str(dst)) == payload


def test_wrap_drop_target_multi_payload_highlights_and_accepts_all(tmp_path):
    a = tmp_path / "a.md"
    b = tmp_path / "b.md"
    a.write_text("a")
    b.write_text("b")
    dst = tmp_path / "dst"
    dst.mkdir()
    registry: dict = {}
    src = ft.Draggable(group="filetree", content=ft.Container())
    registry[id(src)] = (str(a), str(b))
    drops: list = []
    hl: list = []
    dt = _wrap_drop_target(
        ft.Container(),
        str(dst),
        registry,
        lambda srcs, d: drops.append((srcs, d)),
        hl.append,
    )
    event = types.SimpleNamespace(src=src)
    dt.on_will_accept(event)
    assert hl == [str(dst)]
    dt.on_accept(event)
    assert drops == [((str(a), str(b)), str(dst))]
    assert hl == [str(dst), None]


def test_drag_feedback_shows_count_for_multi_selection():
    c = types.SimpleNamespace(
        surface="#FFFFFF", border="#DDD", text="#111", link="#1677FF", muted="#888"
    )
    single = _drag_feedback("a.md", ft.Icons.DESCRIPTION, c.muted, c)
    multi = _drag_feedback("a.md", ft.Icons.DESCRIPTION, c.muted, c, count=3)
    single_texts = [n.value for n in walk(single) if isinstance(n, ft.Text)]
    multi_texts = [n.value for n in walk(multi) if isinstance(n, ft.Text)]
    assert single_texts == ["a.md"]
    assert multi_texts == ["3 个项目"]


def test_list_item_selected_style_is_distinct_and_has_no_focus_outline():
    c = types.SimpleNamespace(link="#1677FF", surface="#FFFFFF")
    body = ft.Text("x")
    normal = _list_item(body, c)
    active = _list_item(body, c, active=True)
    selected = _list_item(body, c, selected=True)
    focused = _list_item(body, c, focused=True)
    assert normal.bgcolor is None
    assert selected.bgcolor is not None and selected.bgcolor != active.bgcolor
    assert selected.foreground_decoration is None, "描边只留给 focused 焦点态"
    assert focused.foreground_decoration is not None


# ---------------- 批量移动服务与提示文案 ----------------


def test_move_paths_moves_multiple_and_auto_renames_conflict(tmp_path):
    src_a = tmp_path / "a.md"
    src_b = tmp_path / "b.md"
    src_a.write_text("a")
    src_b.write_text("b")
    dst = tmp_path / "dst"
    dst.mkdir()
    (dst / "b.md").write_text("old")
    outcomes = file_ops.move_paths([str(src_a), str(src_b)], str(dst))
    assert len(outcomes) == 2
    assert outcomes[0].moved and outcomes[0].destination == str(dst / "a.md")
    assert outcomes[0].renamed is False
    assert outcomes[1].moved and outcomes[1].destination == str(dst / "b (1).md")
    assert outcomes[1].renamed is True
    assert not src_a.exists() and not src_b.exists()
    assert (dst / "b (1).md").read_text() == "b"


def test_move_paths_skips_child_when_parent_folder_also_selected(tmp_path):
    parent = tmp_path / "parent"
    parent.mkdir()
    child = parent / "child.md"
    child.write_text("child")
    other = tmp_path / "other.md"
    other.write_text("other")
    dst = tmp_path / "dst"
    dst.mkdir()
    outcomes = file_ops.move_paths(
        [str(parent), str(child), str(other)], str(dst)
    )
    sources = [o.source for o in outcomes]
    assert sources == [str(parent), str(other)], "被父文件夹包含的子项不单独移动"
    assert (dst / "parent" / "child.md").exists()
    assert (dst / "other.md").exists()


def test_move_paths_failure_does_not_block_other_items(tmp_path):
    good = tmp_path / "good.md"
    good.write_text("x")
    dst = tmp_path / "dst"
    dst.mkdir()
    outcomes = file_ops.move_paths(
        [str(tmp_path / "missing.md"), str(good)], str(dst)
    )
    assert len(outcomes) == 2
    assert outcomes[0].destination is None and outcomes[0].error
    assert outcomes[1].moved and (dst / "good.md").exists()


def test_move_feedback_density_for_single_multi_and_partial():
    ok = file_ops.MoveOutcome("/a/x.md", destination="/d/x.md")
    renamed = file_ops.MoveOutcome("/a/y.md", destination="/d/y (1).md", renamed=True)
    bad = file_ops.MoveOutcome("/a/z.md", error="无法移动：已在目标文件夹中")
    assert _move_feedback([ok]) == "已移动：x.md"
    assert _move_feedback([renamed]) == "目标已存在同名项，已移动并重命名为：y (1).md"
    assert _move_feedback([ok, renamed]) == "已移动 2 个项目（1 项同名已自动重命名）"
    feedback = _move_feedback([ok, bad])
    assert "已移动 1 个项目，1 个失败" in feedback
    assert _move_feedback([bad, bad]).startswith("2 个项目移动失败")


# ---------------- App + RenderHarness 集成 ----------------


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


def _row_click(h: RenderHarness, name: str):
    for node in walk(h.tree):
        if getattr(node, "on_click", None) is None:
            continue
        values = [getattr(n, "value", None) for n in walk(node)]
        if name in values:
            return node.on_click
    return None


def _draggable_for(h: RenderHarness, name: str) -> ft.Draggable:
    for node in walk(h.tree):
        if isinstance(node, ft.Draggable):
            values = [getattr(n, "value", None) for n in walk(node.content)]
            if name in values:
                return node
    raise AssertionError(f"找不到 {name} 行的 Draggable")


def _dir_target(h: RenderHarness, name: str) -> ft.DragTarget:
    for node in walk(h.tree):
        if not isinstance(node, ft.DragTarget):
            continue
        content = node.content
        if not isinstance(content, ft.Draggable):
            continue
        values = [getattr(n, "value", None) for n in walk(content.content)]
        if name in values:
            return node
    raise AssertionError(f"找不到 {name} 文件夹行的 DragTarget")


def _row_container(h: RenderHarness, name: str) -> ft.Container:
    for node in walk(h.tree):
        if (
            isinstance(node, ft.Container)
            and node.height == _ROW_H
            and node.foreground_decoration is None
            and any(
                getattr(n, "value", None) == name
                for n in walk(node)
            )
        ):
            return node
    raise AssertionError(f"找不到 {name} 行容器")


def _drop_on_folder(
    h: RenderHarness, src_name: str, dst_name: str
) -> None:
    src = _draggable_for(h, src_name)
    target = _dir_target(h, dst_name)
    event = types.SimpleNamespace(src=src)
    h.interact(target.on_will_accept, event)
    h.interact(target.on_accept, event)


@pytest.fixture
def app(monkeypatch, tmp_path):
    _SETTINGS_FILE.unlink(missing_ok=True)
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SETTINGS_FILE))
    monkeypatch.setattr(_line_helpers, "_shift_key_down", lambda: False)
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: False)
    snacks: list[str] = []
    with patch(
        "cs_markdown_editor.services.ui_feedback.show_snack",
        lambda page, msg: snacks.append(msg),
    ):
        for name in ("alpha.md", "beta.md", "gamma.md"):
            (tmp_path / name).write_text(f"# {name}\n", encoding="utf-8")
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
            yield h, ctx, tmp_path, snacks
        finally:
            h.dispose()


def test_shift_click_selects_range_without_opening_and_drag_moves_all(app, monkeypatch):
    h, ctx, ws, snacks = app
    h.interact(_row_click(h, "alpha"), None)
    _settle(h)
    assert ctx.tabs_ref.current, "普通点击仍应打开文件"
    opened_paths = {t.get("file_path") for t in ctx.tabs_ref.current}
    assert str(ws / "alpha.md") in opened_paths

    monkeypatch.setattr(_line_helpers, "_shift_key_down", lambda: True)
    h.interact(_row_click(h, "gamma"), None)
    _settle(h)
    assert {t.get("file_path") for t in ctx.tabs_ref.current} == opened_paths, (
        "Shift+点击只连选，不打开文件"
    )
    # 多选行有选中底色（beta 在 alpha..gamma 区间内，未被打开也应有选中底色）
    assert _row_container(h, "beta").bgcolor is not None

    monkeypatch.setattr(_line_helpers, "_shift_key_down", lambda: False)
    _drop_on_folder(h, "alpha", "adir")
    _settle(h)

    for name in ("alpha.md", "beta.md", "gamma.md"):
        assert (ws / "adir" / name).exists(), f"{name} 应移动到 adir"
        assert not (ws / name).exists(), f"原位置 {name} 应消失"
    assert any("已移动 3 个项目" in msg for msg in snacks), snacks


def test_dragging_unselected_row_moves_only_itself(app):
    h, _ctx, ws, snacks = app
    h.interact(_row_click(h, "alpha"), None)
    _settle(h)
    _drop_on_folder(h, "beta", "adir")
    _settle(h)
    assert (ws / "adir" / "beta.md").exists()
    assert (ws / "alpha.md").exists(), "选区中未被拖起的文件不应一起移动"
    assert any("已移动：beta.md" in msg for msg in snacks), snacks


def test_selection_pruned_when_rows_hidden(app):
    h, _ctx, ws, snacks = app
    h.interact(_row_click(h, "alpha"), None)
    _settle(h)
    # 过滤掉 alpha：选区应收敛为空（不能再拖出已隐藏的 alpha）
    field = next(
        n
        for n in walk(h.tree)
        if isinstance(n, ft.TextField) and n.hint_text == "过滤文件…"
    )
    h.interact(field.on_change, types.SimpleNamespace(control=types.SimpleNamespace(value="gamma")))
    _settle(h)
    # 清空过滤恢复可见行；此时选区已剪空，拖 gamma 只应移动 gamma 自己
    h.interact(field.on_change, types.SimpleNamespace(control=types.SimpleNamespace(value="")))
    _settle(h)
    _drop_on_folder(h, "gamma", "adir")
    _settle(h)
    assert (ws / "adir" / "gamma.md").exists()
    assert (ws / "alpha.md").exists(), "被过滤隐藏的选中项不应随拖拽移动"