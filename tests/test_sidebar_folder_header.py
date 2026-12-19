"""工作区文件夹标题带（当前打开文件夹行）动作按钮测试。

需求：左侧边栏当前打开文件夹行，在「关闭文件夹」按钮右侧依次添加
新建文件 / 新建文件夹 / 全部收起 / 定位到当前文件 四个按钮并配置对应功能。

覆盖：
1. 纯函数：_path_in_root / _ancestor_dirs_for（文件与目录目标）/ _flat_index_of /
   tree_reveal_offset（视口内不动 / 上方贴顶 / 下方贴底 / 部分可见不动 / 视口未知贴顶）。
2. 标题带按钮顺序：关闭文件夹 → 新建文件 → 新建文件夹 → 全部收起 → 定位到当前文件
   （同在一行动作区，关闭按钮紧邻右侧就是新建文件）。
3. 新建文件 / 新建文件夹：点击进入行内新建（预填默认名、全选、未回车不落盘、回车落盘），
   有焦点文件夹时按焦点创建到该文件夹内。
4. 全部收起：展开子目录后点击 → 子项隐藏、只剩根级；过滤词一并清空；
   无可收起内容时按钮置灰不可点；嵌套焦点行随收起一并清除。
5. 定位到当前文件：当前文件祖先被折叠 → 点击展开祖先、聚焦当前行、ListView 滚到
   由行高 × 行下标算出的偏移；行已在视口内 → 不滚动；当前文件不在工作区 → 置灰。
6. 关闭文件夹：点击仍清空 workspace_folder（既有行为不破坏）。
"""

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
from cs_markdown_editor.views.sidebar import (
    _TREE_ROW_H,
    _ancestor_dirs_for,
    _flat_index_of,
    _path_in_root,
    tree_reveal_offset,
)
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".folder-header-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"

# 标题带动作的固定顺序（关闭按钮在最左，其余四个在其右侧）
_TIP_CLOSE = "关闭文件夹"
_TIP_NEW_FILE = "新建文件"
_TIP_NEW_FOLDER = "新建文件夹"
_TIP_COLLAPSE = "全部收起"
_TIP_REVEAL = "定位到当前文件"
_HEADER_TIPS = (_TIP_CLOSE, _TIP_NEW_FILE, _TIP_NEW_FOLDER, _TIP_COLLAPSE, _TIP_REVEAL)


# ---------------- 通用辅助 ----------------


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


def _text_values(h: RenderHarness) -> set[str]:
    return {
        v for n in walk(h.tree)
        if isinstance(n, ft.Text) and isinstance((v := n.value), str)
    }


def _tree_text_values(h: RenderHarness) -> set[str]:
    """文件树 ListView 内可见行文本（只查树，不把编辑器正文里的同名文字算进来）。"""
    return {
        v for n in walk(_tree_list(h))
        if isinstance(n, ft.Text) and isinstance((v := n.value), str)
    }


def _header_actions(h: RenderHarness) -> list[ft.Container]:
    """标题带动作按钮（紧凑图标按钮：Container + tooltip + 图标 content），按树序返回。"""
    return [
        n for n in walk(h.tree)
        if isinstance(n, ft.Container)
        and n.tooltip in _HEADER_TIPS
        and isinstance(n.content, ft.Icon)
    ]


def _header_btn(h: RenderHarness, tooltip: str) -> ft.Container:
    matches = [b for b in _header_actions(h) if b.tooltip == tooltip]
    assert len(matches) == 1, f"预期 1 个 {tooltip!r} 按钮，实得 {len(matches)}"
    return matches[0]


def _click(h: RenderHarness, control: ft.Container) -> None:
    assert control.on_click is not None, f"{control.tooltip!r} 按钮不可点"
    h.interact(control.on_click, None)
    _settle(h)


def _enabled(btn: ft.Container) -> bool:
    return btn.on_click is not None and bool(btn.ink)


def _row_click(h: RenderHarness, name: str):
    """文件树内显示 name 的行的 on_click（只在树列表内找，避免命中编辑器正文）。"""
    for node in walk(_tree_list(h)):
        if getattr(node, "on_click", None) is None:
            continue
        values = [getattr(n, "value", None) for n in walk(node)]
        if name in values:
            return node.on_click
    return None


def _fields(h: RenderHarness, name: str) -> list[ft.TextField]:
    return [
        n for n in walk(h.tree)
        if isinstance(n, ft.TextField) and isinstance(n.value, str) and n.value == name
    ]


def _field(h: RenderHarness, name: str) -> ft.TextField:
    matches = _fields(h, name)
    assert len(matches) == 1, (
        f"预期 1 个 value={name!r} 的输入框，实得 {[f.value for f in _fields(h, name)]}"
    )
    return matches[0]


def _indent_of(tree, target) -> float | None:
    pads = []
    for node in walk(tree):
        if not isinstance(node, ft.Container) or node.content is None:
            continue
        if any(c is target for c in walk(node.content)):
            left = getattr(node.padding, "left", None)
            if left is not None:
                pads.append(left)
    return max(pads) if pads else None


def _submit(h: RenderHarness, field: ft.TextField, value: str) -> None:
    h.interact(field.on_change, types.SimpleNamespace(
        control=types.SimpleNamespace(value=value)))
    h.interact(field.on_submit, types.SimpleNamespace(
        control=types.SimpleNamespace(value=value)))
    _settle(h)


def _tree_list(h: RenderHarness) -> ft.ListView:
    """文件树 ListView：定长行 item_extent + 承载文件树行文本。"""
    for n in walk(h.tree):
        if isinstance(n, ft.ListView) and n.item_extent == _TREE_ROW_H:
            vals = {getattr(d, "value", None) for d in walk(n)}
            if "alpha" in vals or "adir" in vals:
                return n
    raise AssertionError("未找到文件树 ListView")


def _tree_list_wrapper(h: RenderHarness) -> ft.Container:
    lv = _tree_list(h)
    for n in walk(h.tree):
        if isinstance(n, ft.Container) and n.content is lv and n.on_size_change is not None:
            return n
    raise AssertionError("未找到文件树视口容器（on_size_change）")


def _row_index_by_text(h: RenderHarness, text: str) -> int:
    """文件树 ListView 里显示 text 的行下标（用于复算目标滚动偏移）。"""
    for i, row in enumerate(_tree_list(h).controls):
        if any(getattr(n, "value", None) == text for n in walk(row)):
            return i
    raise AssertionError(f"文件树里找不到 {text!r} 行")


def _focused_row_texts(h: RenderHarness) -> list[str]:
    """文件树里当前带焦点描边（_list_item：focused 态 foreground_decoration 非空）的行文本。"""
    out: list[str] = []
    for n in walk(_tree_list(h)):
        if not (
            isinstance(n, ft.Container)
            and n.height == _TREE_ROW_H
            and n.foreground_decoration is not None
        ):
            continue
        for d in walk(n):
            v = getattr(d, "value", None)
            if isinstance(d, ft.Text) and isinstance(v, str):
                out.append(v)
                break
    return out


def _set_tree_scroll(h: RenderHarness, *, offset: float, viewport: float) -> None:
    """注入文件树滚动 / 视口状态（真机上由 ListView.on_scroll / 容器 on_size_change 上报）。"""
    lv = _tree_list(h)
    h.interact(lv.on_scroll, types.SimpleNamespace(
        pixels=offset, viewport_dimension=viewport))
    wrapper = _tree_list_wrapper(h)
    h.interact(wrapper.on_size_change, types.SimpleNamespace(height=viewport))


def _spy_scroll_to(monkeypatch) -> list[dict]:
    calls: list[dict] = []

    async def _record(self, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(ft.ListView, "scroll_to", _record)
    return calls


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


# ---------------- 1. 纯函数 ----------------


def test_path_in_root(tmp_path):
    ws = tmp_path / "ws"
    (ws / "sub").mkdir(parents=True)
    f = ws / "sub" / "a.md"
    f.write_text("", encoding="utf-8")
    assert _path_in_root(str(f), str(ws)) is True
    assert _path_in_root(str(ws), str(ws)) is True
    assert _path_in_root(str(tmp_path / "other.md"), str(ws)) is False
    assert _path_in_root(str(tmp_path), str(ws)) is False
    assert _path_in_root(None, str(ws)) is False
    assert _path_in_root(str(f), None) is False


def test_ancestor_dirs_for_file_and_dir_target(tmp_path):
    ws = tmp_path / "ws"
    deep = ws / "a" / "b"
    deep.mkdir(parents=True)
    f = deep / "note.md"
    f.write_text("", encoding="utf-8")
    # 文件：祖先链不含文件名本身
    assert _ancestor_dirs_for(str(f), str(ws)) == frozenset({
        str(ws / "a"), str(ws / "a" / "b"),
    })
    # 根级直接子项 / 根目录自身 / 根外路径：无需展开
    assert _ancestor_dirs_for(str(ws / "root.md"), str(ws)) == frozenset()
    assert _ancestor_dirs_for(str(ws), str(ws), include_self=True) == frozenset()
    assert _ancestor_dirs_for(str(tmp_path / "x.md"), str(ws)) == frozenset()
    # 目录目标（行内新建落点）：include_self=True 时自身也要展开
    assert _ancestor_dirs_for(str(deep), str(ws), include_self=True) == frozenset({
        str(ws / "a"), str(ws / "a" / "b"),
    })
    assert _ancestor_dirs_for(str(deep), str(ws)) == frozenset({str(ws / "a")})


def test_flat_index_of(tmp_path):
    ws = tmp_path / "ws"
    inner = ws / "a" / "b.md"
    flat = [
        ("dir", "a", str(ws / "a"), 0),
        ("file", "b.md", str(inner), 1),
    ]
    assert _flat_index_of(flat, str(inner)) == 1
    assert _flat_index_of(flat, str(ws / "a")) == 0
    assert _flat_index_of(flat, str(ws / "missing.md")) is None
    assert _flat_index_of(flat, None) is None


def test_tree_reveal_offset_is_pure_arithmetic():
    # 已在视口内：不动
    assert tree_reveal_offset(0, offset=0.0, viewport=100.0) is None
    # 部分可见同样不动（还露着一截）
    assert tree_reveal_offset(1, offset=10.0, viewport=30.0) is None
    # 完全在视口下方：贴底（两端留呼吸位）
    below = tree_reveal_offset(5, offset=0.0, viewport=100.0)
    assert below == float(2 + 6 * _TREE_ROW_H + 2 - 100)  # bottom + pad - viewport
    # 完全在视口上方：贴顶
    assert tree_reveal_offset(0, offset=100.0, viewport=100.0) == 0.0
    # 视口未知（首帧未量到）：滚到该行贴顶
    assert tree_reveal_offset(4, offset=0.0, viewport=0.0) == float(4 * _TREE_ROW_H)
    assert tree_reveal_offset(0, offset=0.0, viewport=0.0) == 0.0


# ---------------- 2. 标题带按钮与顺序 ----------------


def test_header_buttons_follow_close_folder(app):
    h, _ctx, ws = app
    actions = _header_actions(h)
    assert tuple(a.tooltip for a in actions) == _HEADER_TIPS, (
        "关闭文件夹按钮右侧应依次为：新建文件 / 新建文件夹 / 全部收起 / 定位到当前文件"
    )
    # 标题带显示当前文件夹名
    assert ws.name in _text_values(h)
    # 常态化可用 / 不可用：无展开目录 → 全部收起置灰；无当前文件 → 定位置灰
    for tip in (_TIP_CLOSE, _TIP_NEW_FILE, _TIP_NEW_FOLDER):
        assert _enabled(_header_btn(h, tip)) is True, tip
    assert _enabled(_header_btn(h, _TIP_COLLAPSE)) is False
    assert _enabled(_header_btn(h, _TIP_REVEAL)) is False


def test_close_folder_button_still_works(app):
    h, ctx, _ws = app
    _click(h, _header_btn(h, _TIP_CLOSE))
    assert ctx.settings.get("workspace_folder") is None
    assert _header_actions(h) == [], "关闭文件夹后标题带应消失（回退到文件目录 / 最近文件）"


# ---------------- 3. 新建文件 / 新建文件夹 ----------------


def test_new_file_button_enters_inline_create_at_root(app):
    h, ctx, ws = app
    _click(h, _header_btn(h, _TIP_NEW_FILE))
    field = _field(h, "新建文件.md")
    assert field.autofocus is True
    assert field.selection is not None
    assert field.selection.base_offset == 0
    assert field.selection.extent_offset == len("新建文件.md"), "进入修改态应全选默认名"
    assert ctx.file_dialog is None, "应走原位输入不弹对话框"
    assert not (ws / "新建文件.md").exists(), "回车前不得落盘"
    _submit(h, field, "header_new.md")
    assert (ws / "header_new.md").exists(), "回车后应在工作区根目录创建文件"
    assert not _fields(h, "新建文件.md"), "提交后输入框应退出编辑态"


def test_new_file_button_respects_focused_folder(app):
    h, _ctx, ws = app
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    _click(h, _header_btn(h, _TIP_NEW_FILE))
    field = _field(h, "新建文件.md")
    indent = _indent_of(h.tree, field)
    assert indent is not None and indent > 12, "焦点在文件夹行时应创建到该文件夹内（缩进更深）"
    _submit(h, field, "inside.md")
    assert (ws / "adir" / "inside.md").exists()
    assert not (ws / "inside.md").exists(), "不应落到根目录"


def test_new_folder_button_enters_inline_create(app):
    h, ctx, ws = app
    # 焦点在文件夹内时新建文件夹 → 落在该文件夹内
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    _click(h, _header_btn(h, _TIP_NEW_FOLDER))
    field = _field(h, "新建文件夹")
    assert field.selection.base_offset == 0
    assert field.selection.extent_offset == len("新建文件夹")
    assert ctx.file_dialog is None
    assert not (ws / "adir" / "新建文件夹").exists(), "回车前不得落盘"
    _submit(h, field, "资料")
    assert (ws / "adir" / "资料").is_dir()
    assert not (ws / "资料").exists()


# ---------------- 4. 全部收起 ----------------


def test_collapse_all_hides_expanded_children_and_disables_itself(app):
    h, ctx, ws = app
    (ws / "adir" / "inner.md").write_text("# inner\n", encoding="utf-8")
    h.interact(lambda: ctx.bump_fs_version())
    _settle(h)
    h.interact(_row_click(h, "adir"), None)
    _settle(h)
    assert "inner" in _tree_text_values(h), "展开文件夹后应显示子项"
    btn = _header_btn(h, _TIP_COLLAPSE)
    assert _enabled(btn) is True, "有展开目录时全部收起应可用"

    _click(h, btn)
    assert "inner" not in _tree_text_values(h), "全部收起后子项应隐藏（只剩根级）"
    assert "adir" in _tree_text_values(h), "根级文件夹行仍在"
    assert _enabled(_header_btn(h, _TIP_COLLAPSE)) is False, "已无展开目录 → 置灰"


def test_collapse_all_clears_filter_and_nested_focus(app):
    h, ctx, ws = app
    (ws / "adir" / "inner.md").write_text("# inner\n", encoding="utf-8")
    h.interact(lambda: ctx.bump_fs_version())
    _settle(h)

    # 过滤态（强制全展开）：即使没有展开过的目录，全部收起也可用
    filter_field = next(
        n for n in walk(h.tree)
        if isinstance(n, ft.TextField) and n.hint_text == "过滤文件…"
    )
    h.interact(filter_field.on_change, types.SimpleNamespace(
        control=types.SimpleNamespace(value="inner")))
    _settle(h)
    assert "inner" in _tree_text_values(h), "过滤匹配后应能看到 inner"
    assert _enabled(_header_btn(h, _TIP_COLLAPSE)) is True, "过滤态下全部收起应可用"
    assert _focused_row_texts(h) == []

    # 嵌套行获得焦点（点击 inner 行：打开文件 + 置焦点行）
    h.interact(_row_click(h, "inner"), None)
    _settle(h)
    assert _focused_row_texts(h) == ["inner"], "点击行后应有聚焦描边"

    _click(h, _header_btn(h, _TIP_COLLAPSE))
    assert "inner" not in _tree_text_values(h), "收起后子项隐藏"
    assert _focused_row_texts(h) == [], "嵌套焦点行随收起隐藏 → 清掉幽灵焦点"
    filter_field = next(
        n for n in walk(h.tree)
        if isinstance(n, ft.TextField) and n.hint_text == "过滤文件…"
    )
    assert filter_field.value == "", "全部收起同时清空过滤词（否则过滤态强制全展开）"


# ---------------- 5. 定位到当前文件 ----------------


def _open_deep_file(h, ctx, ws) -> Path:
    sub = ws / "sub"
    sub.mkdir()
    inner = sub / "inner.md"
    inner.write_text("# inner\n", encoding="utf-8")
    h.interact(lambda: ctx.bump_fs_version())
    _settle(h)
    h.interact(lambda: ctx.open_file_by_path(str(inner)))
    _settle(h)
    return inner


def test_reveal_current_file_expands_focuses_and_scrolls(app, monkeypatch):
    h, ctx, ws = app
    _open_deep_file(h, ctx, ws)
    # 打开时自动展开了祖先链；手动折叠 sub → 当前文件行隐藏
    h.interact(_row_click(h, "sub"), None)
    _settle(h)
    assert "inner" not in _tree_text_values(h), "折叠后当前文件行应不可见"
    btn = _header_btn(h, _TIP_REVEAL)
    assert _enabled(btn) is True, "当前文件在（折叠的）工作区内 → 定位可用"
    assert _focused_row_texts(h) == ["sub"], "折叠后焦点仍停在根级文件夹行"

    calls = _spy_scroll_to(monkeypatch)
    _set_tree_scroll(h, offset=0.0, viewport=40.0)
    _click(h, btn)

    assert "inner" in _tree_text_values(h), "定位后应展开祖先目录让当前文件行可见"
    assert _focused_row_texts(h) == ["inner"], "当前文件行应获得聚焦描边"
    idx = _row_index_by_text(h, "inner")
    expected = tree_reveal_offset(idx, offset=0.0, viewport=40.0)
    assert expected is not None, "视口 40px 下 inner 行应在视口外"
    assert calls, "视口外定位应调用 ListView.scroll_to"
    assert calls[-1]["offset"] == pytest.approx(expected), (
        "滚动偏移应等于 行高×下标 算出的目标值（纯函数可复算）"
    )
    assert calls[-1]["duration"] == 160


def test_reveal_current_file_no_scroll_when_already_visible(app, monkeypatch):
    h, ctx, ws = app
    _open_deep_file(h, ctx, ws)
    # 祖先已展开、当前文件行可见；大视口 → 全部在视口内
    btn = _header_btn(h, _TIP_REVEAL)
    calls = _spy_scroll_to(monkeypatch)
    _set_tree_scroll(h, offset=0.0, viewport=1000.0)
    _click(h, btn)
    assert calls == [], "目标行已在视口内时不应滚动列表"
    assert _focused_row_texts(h) == ["inner"], "定位仍应把焦点落到当前文件行"


def test_reveal_button_disabled_when_current_file_outside_workspace(app):
    h, ctx, ws = app
    outside = ws.parent / "outside-header-test.md"
    outside.write_text("# out\n", encoding="utf-8")
    h.interact(lambda: ctx.open_file_by_path(str(outside)))
    _settle(h)
    assert _enabled(_header_btn(h, _TIP_REVEAL)) is False, (
        "当前文件不在工作区文件夹内 → 定位按钮应置灰不可点"
    )
