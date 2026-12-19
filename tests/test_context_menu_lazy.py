"""右键菜单「惰性构建」性能护栏（文件树 + 表格）。

背景（实测）：旧做法为**每一行 / 每一格**预建一套 ContextMenu 菜单控件——
文件树 300 个文件 = 300 套菜单 ≈ 1.5 万个控件，首次渲染 ~1.2s 里 1.1s 全花在
菜单上；8 列 × 20 行的表一次渲染要跑 1659 次 menu_item（~525ms）。而菜单只有
用户真去右键那一刻才看得到。

现在：行/格上只挂 GestureDetector 上报右键 → 组件 state 记下「哪一行/哪一格 +
指针位置」→ 重渲染（只有 1 份菜单是新控件）→ effect 调**共享菜单载体**
（零尺寸 ContextMenu，key="row-menu" / "cell-menu"）open()。

本文件守护：
1. 未右键时不预建任何菜单项（树里只有共享载体，items 为空）；
2. 右键某行 → 载体换上该行条目并 open 到指针位置；点菜单项动作照常执行；
3. 菜单关闭（on_select / on_dismiss）后条目清空、行/空白右键分流标志复位；
4. 行右键菜单关闭后，空白区域右键菜单依旧能弹（不能被 inner_active 吞掉）。
"""

import asyncio
import inspect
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
from cs_markdown_editor.views import _widgets
from cs_markdown_editor.views._menu_items import is_separator, item_label
from tests.harness import RenderHarness, invoke, walk

_SANDBOX = Path(__file__).resolve().parent / ".context-menu-lazy-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"


def _host(h: RenderHarness):
    for node in walk(h.tree):
        if type(node).__name__ == "Component":
            ref = node._state.last_kwargs.get("host")
            if ref is not None and getattr(ref, "current", None) is not None:
                return ref.current
    raise AssertionError("渲染树里找不到 AppContext")


def _settle(h: RenderHarness, rounds: int = 5, delay: float = 0.08) -> None:
    for _ in range(rounds):
        time.sleep(delay)
        h.pump()


@pytest.fixture
def app(monkeypatch, tmp_path):
    """真实 App + 临时工作区（3 个文件），侧边栏文件面板打开。"""
    _SETTINGS_FILE.unlink(missing_ok=True)
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SETTINGS_FILE))
    for name in ("alpha.md", "beta.md", "gamma.md"):
        (tmp_path / name).write_text(f"# {name}\n", encoding="utf-8")
    with patch(
        "cs_markdown_editor.services.ui_feedback.show_snack", lambda page, msg: None
    ):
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


def _menus(h: RenderHarness) -> list:
    return [n for n in walk(h.tree) if isinstance(n, ft.ContextMenu)]


def _menu_by_key(h: RenderHarness, key: str):
    hits = [m for m in _menus(h) if getattr(m, "key", None) == key]
    assert len(hits) == 1, f"应有且仅有一份 key={key!r} 的共享菜单载体，实际 {len(hits)}"
    return hits[0]


def _row_trigger(h: RenderHarness, name: str):
    """含该文件名文本的行右键触发器（GestureDetector，同步回调）。"""
    for node in walk(h.tree):
        if (
            not isinstance(node, ft.GestureDetector)
            or node.on_secondary_tap_down is None
        ):
            continue
        if inspect.iscoroutinefunction(node.on_secondary_tap_down):
            continue  # 空白区菜单的 GD（async）
        values = [getattr(n, "value", None) for n in walk(node)]
        if name in values:
            return node
    return None


def _evt(x: float = 120.0, y: float = 220.0):
    return types.SimpleNamespace(
        global_position=types.SimpleNamespace(x=x, y=y)
    )


@pytest.fixture
def opened(monkeypatch):
    """记录共享菜单载体 open() 的调用（(control_key, position)）。"""
    calls: list = []

    async def _fake_open(self, global_position=None, local_position=None):
        pos = global_position
        calls.append(
            (
                getattr(self, "key", None),
                (getattr(pos, "x", None), getattr(pos, "y", None))
                if pos is not None
                else None,
            )
        )

    monkeypatch.setattr(ft.ContextMenu, "open", _fake_open)
    return calls


def test_rows_do_not_prebuild_context_menus(app):
    """未右键时：树里只有两份共享载体（空白区 / 行），没有任何预建菜单条目。"""
    h, _ctx, _ws = app
    menus = _menus(h)
    assert len(menus) == 2, [getattr(m, "key", None) for m in menus]
    keys = {m.key for m in menus}
    assert keys == {"blank-area", "row-menu"}
    assert all(not m.secondary_items for m in menus), "不应再有每行预建的菜单"
    assert _menu_by_key(h, "row-menu").items == [], "未右键时行菜单载体应为空"


def test_right_click_row_builds_menu_lazily_and_opens_at_pointer(app, opened):
    """右键某行 → 才构该行菜单 → 载体更新 → open 到指针位置 → 点项动作照常。"""
    h, _ctx, ws = app
    trigger = _row_trigger(h, "alpha")
    assert trigger is not None, "找不到 alpha 行的右键触发器"

    h.interact(invoke, trigger.on_secondary_tap_down, _evt(120.0, 220.0))

    holder = _menu_by_key(h, "row-menu")
    labels = [item_label(i) for i in holder.items if not is_separator(i)]
    assert labels and labels[0] == "打开" and labels[-1] == "删除", labels
    assert ("row-menu", (120.0, 220.0)) in opened, opened

    # 点「打开」：动作仍由菜单项回调触发（打开该文件）
    item_open = next(i for i in holder.items if item_label(i) == "打开")
    h.interact(invoke, item_open.on_click, None)
    _settle(h, rounds=12, delay=0.1)  # 打开文件是异步读盘 → 多等几拍
    # AppContext 每次渲染重建：动作之后要重新取最新快照
    assert _host(h).file_path == str(ws / "alpha.md")


def test_menu_close_clears_items_and_resets_split_flag(app, opened):
    """菜单关闭（on_select / on_dismiss）→ 条目清空；行/空白分流标志复位。"""
    h, _ctx, _ws = app
    trigger = _row_trigger(h, "beta")
    h.interact(invoke, trigger.on_secondary_tap_down, _evt())

    holder = _menu_by_key(h, "row-menu")
    assert holder.items, "右键后应有条目"

    # 模拟菜单关闭（flet ContextMenu 的 dismiss 事件）
    h.interact(invoke, holder.on_dismiss, None)
    holder = _menu_by_key(h, "row-menu")
    assert holder.items == [], "菜单关闭后条目应清空（不在树里常驻）"

    # 紧接着右键空白区：空白菜单必须照常弹（inner_active 已复位）
    blank_gd = next(
        n
        for n in walk(h.tree)
        if isinstance(n, ft.GestureDetector)
        and n.on_secondary_tap_down is not None
        and inspect.iscoroutinefunction(n.on_secondary_tap_down)
    )
    h.interact(lambda: asyncio.run(blank_gd.on_secondary_tap_down(_evt(50.0, 600.0))))
    assert any(k == "blank-area" for k, _pos in opened), opened


def test_row_trigger_gd_sets_flag_and_reports_event():
    """`_wrap_context_menu` 触发器：右键 → 置 inner_active、先聚焦该行、上报事件。"""
    state = {"inner_active": False}
    got: list = []
    focused: list = []
    gd = _widgets._wrap_context_menu(
        ft.Container(),
        lambda e: got.append(e),
        menu_state=state,
        on_focus=lambda: focused.append(1),
    )
    assert isinstance(gd, ft.GestureDetector)
    evt = _evt(1.0, 2.0)
    gd.on_secondary_tap_down(evt)
    assert got == [evt]
    assert state["inner_active"] is True
    assert focused == [1]
    # 触发器本身不携带菜单项（菜单由共享载体在右键时构建）
    assert not hasattr(gd, "secondary_items")
