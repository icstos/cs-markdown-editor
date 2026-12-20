"""标签栏适配层（cs-ui ``AdvancedTabs``）行为测试。

``views/tab_bar.TabBar`` 是 cs-ui ``AdvancedTabs`` 的项目级适配器：标签栏本体
（定宽标签 / 关闭 × / 新建 + / 溢出滚动 / 拖拽排序 / 右键菜单浮层）由通用组件
提供，本层只负责「app 语义 ↔ 组件语义」的投影与回写。本文件锁定四类约定：

1. **投影口径**：标题 / 脏标记 / 对比标签的图标与宽度 —— 与应用层
   ``tab_display_name`` / ``tab_is_dirty`` 同口径（交叉断言，防两处漂移）；
2. **右键菜单**：``_tab_menu_items`` 的条目、分隔线与动作名（文件操作 / 对比
   交换 / 关闭组），点击上抛 ``on_context_action(action, index)``；
3. **交互回写**：点标签 → ``on_select(index)``；点关闭 × → ``on_close(index)``
   且组件内部**不**删项（``on_close`` 恒返回 False，删除只走 App 状态）；
   新建 + → ``on_new()``；拖拽 → ``on_reorder(新的 _tid 顺序)``；
4. **回灌**：App 状态变化（切换 / 关闭 / 变脏）后组件树跟着变（``set_tabs``
   同步）；控件树身份（同一组件实例）不因 App 渲染而重建。

索引口径：本层回调的下标都是**本 TabBar 显示列表**里的下标（拆分下由调用方
``app/_render._group_tab_bar`` 映射回全局索引）。
"""

import sys
from pathlib import Path

import pytest
import ui
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.app import _tab_helpers as tab_helpers
from cs_markdown_editor.views import tab_bar as tb
from cs_markdown_editor.views.tab_bar import TabBar
from tests.harness import RenderHarness, walk


def _tabs():
    return [
        {"_tid": 1, "file_path": r"C:\docs\a.md", "dirty": False},
        {"_tid": 2, "file_path": r"C:\docs\b.md", "dirty": True},
    ]


def _mount(tabs=None, active_index=0, compare_source=None, drag_group=None, on_tab_drop=None):
    """渲染一个带状态的 TabBar（tabs / active 可在测试里改，模拟 App 状态更新）。"""
    initial = [dict(t) for t in (tabs if tabs is not None else _tabs())]
    calls = {"select": [], "close": [], "new": [], "action": [], "reorder": [], "drop": []}
    ctrl: dict = {}
    drop_cb = on_tab_drop or (lambda key, index: calls["drop"].append((key, index)))

    @ft.component
    def Probe():
        tabs_state, set_tabs = ft.use_state(initial)
        active_state, set_active = ft.use_state(active_index)
        ctrl["set_tabs"] = set_tabs
        ctrl["set_active"] = set_active
        return TabBar(
            tabs=tabs_state,
            active_index=active_state,
            on_select=lambda i: calls["select"].append(i),
            on_close=lambda i: calls["close"].append(i),
            on_new=lambda: calls["new"].append(True),
            on_context_action=lambda a, i: calls["action"].append((a, i)),
            on_reorder=lambda keys: calls["reorder"].append(list(keys)),
            compare_source=compare_source,
            drag_group=drag_group,
            on_tab_drop=drop_cb if drag_group is not None else None,
        )

    h = RenderHarness()
    h.render(Probe)
    return h, calls, ctrl


def _texts(h: RenderHarness) -> list[str]:
    return [
        n.value
        for n in walk(h.tree)
        if isinstance(n, ft.Text) and isinstance(n.value, str)
    ]


def _view(h: RenderHarness):
    """渲染树里的 ``AdvancedTabs`` 实例（组件节点的 self 参数）。"""
    for comp in h.find(lambda n: type(n).__name__ == "Component"):
        args = getattr(comp, "args", ())
        if args and hasattr(args[0], "_open_menu"):
            return args[0]
    raise AssertionError("渲染树里找不到 AdvancedTabs 实例")


def _containers(h: RenderHarness) -> list[ft.Container]:
    return [n for n in walk(h.tree) if isinstance(n, ft.Container)]


def _find_by_tooltip_prefix(h: RenderHarness, prefix: str, *, ink: bool = False):
    for n in _containers(h):
        tip = getattr(n, "tooltip", None)
        if isinstance(tip, str) and tip.startswith(prefix):
            if ink and not getattr(n, "ink", False):
                continue
            return n
    return None


def _tap_for(h: RenderHarness, title: str):
    """标题为 ``title`` 的标签的点击区（GestureDetector.on_tap）。"""
    for n in walk(h.tree):
        if getattr(n, "on_tap", None) is None:
            continue
        texts = [x.value for x in walk([n]) if isinstance(x, ft.Text)]
        if title in texts:
            return n
    return None


# ---------------------------------------------------------------------------
# 1. 投影口径
# ---------------------------------------------------------------------------


def test_title_and_dirty_match_app_helpers():
    """适配层的标题 / 脏判定与应用层 ``tab_display_name`` / ``tab_is_dirty`` 同口径。"""
    samples = [
        {"file_path": r"C:\docs\a.md", "dirty": True},
        {"file_path": None, "dirty": False},
        {"file_path": r"C:\x\y.md", "display_name": "链接.md", "dirty": False},
        {
            "type": "diff",
            "left_path": r"C:\a\1.md",
            "right_path": r"C:\b\2.md",
            "left_dirty": False,
            "right_dirty": True,
        },
        {"type": "diff", "left_path": None, "right_path": r"C:\b\2.md"},
        {"type": "diff", "left_path": r"C:\a\1.md", "right_path": None},
    ]
    for tab in samples:
        assert tb._tab_title(tab) == tab_helpers.tab_display_name(tab), tab
        assert tb._tab_dirty(tab) == tab_helpers.tab_is_dirty(tab), tab


def test_tab_item_projection_fields():
    """普通标签：无图标 / 无宽度覆盖；脏 → 后缀小圆点 + 带「（未保存）」的 tooltip。"""
    plain = tb._tab_item({"file_path": r"C:\docs\a.md"}, 0)
    assert (plain.title, plain.key, plain.icon, plain.width, plain.suffix) == (
        "a.md",
        "tab-0",
        None,
        None,
        None,
    )
    dirty = tb._tab_item({"_tid": 7, "file_path": r"C:\docs\b.md", "dirty": True}, 4)
    assert dirty.key == "7"
    assert dirty.suffix is not None, "脏标签应有未保存标记"
    assert dirty.tooltip == "b.md（未保存）"
    diff = tb._tab_item(
        {"type": "diff", "left_path": r"C:\a.md", "right_path": r"C:\b.md"}, 0
    )
    assert diff.title == "a.md ⟷ b.md"
    assert diff.icon == ui.Icons.COMPARE_ARROWS
    assert diff.width == tb._TAB_WIDTH_DIFF
    assert diff.data is not None


# ---------------------------------------------------------------------------
# 2. 右键菜单条目
# ---------------------------------------------------------------------------


def test_menu_items_for_file_tab():
    """有路径的普通标签：完整文件操作 + 关闭组（与旧菜单逐项一致）。"""
    got: list = []
    items = tb._tab_menu_items(
        {"file_path": r"C:\docs\a.md"}, 3, None, lambda a, i: got.append((a, i))
    )
    labels = [it.label if it is not None else None for it in items]
    assert labels == [
        "打开",
        "选择以进行比较",
        None,
        "查看文件历史",
        None,
        "新建文件",
        "新建文件夹",
        None,
        "复制路径",
        "打开文件位置",
        None,
        "重命名",
        "创建副本",
        "删除",
        None,
        "关闭",
        "关闭其他",
        "关闭全部",
    ]
    items[0].on_click()
    assert got == [("open", 3)], "动作名与显示下标应原样上抛"


def test_menu_items_compare_entries_follow_compare_source():
    """有比较源且不是自己 → 多「与已选项目进行比较」；比较源就是自己 → 不多。"""
    other = tb._tab_menu_items(
        {"file_path": r"C:\docs\a.md"}, 0, r"C:\docs\z.md", lambda a, i: None
    )
    labels = [it.label if it is not None else None for it in other]
    assert labels.index("与已选项目进行比较") == 2, "应紧跟「选择以进行比较」"

    itself = tb._tab_menu_items(
        {"file_path": r"C:\docs\a.md"}, 0, r"C:\docs\a.md", lambda a, i: None
    )
    assert all(
        it is None or it.label != "与已选项目进行比较" for it in itself
    )


def test_menu_items_for_untitled_and_diff_tabs():
    """无路径标签只有关闭组；对比标签先是「交换左右侧」再关闭组。"""
    untitled = tb._tab_menu_items({"file_path": None}, 0, None, lambda a, i: None)
    assert [it.label if it else None for it in untitled] == [
        "关闭",
        "关闭其他",
        "关闭全部",
    ]
    diff = tb._tab_menu_items(
        {"type": "diff", "left_path": r"C:\a.md", "right_path": r"C:\b.md"},
        2,
        None,
        lambda a, i: None,
    )
    assert [it.label if it else None for it in diff] == [
        "交换左右侧",
        None,
        "关闭",
        "关闭其他",
        "关闭全部",
    ]


# ---------------------------------------------------------------------------
# 3. 交互回写
# ---------------------------------------------------------------------------


def test_rendered_tabs_show_titles_and_dirty_marker():
    """渲染树：标题文字齐全；脏标签独有一颗橙色小圆点 + 带提示的 tooltip。"""
    h, _calls, _ctrl = _mount()
    try:
        texts = _texts(h)
        assert "a.md" in texts and "b.md" in texts
        dots = [n for n in _containers(h) if getattr(n, "bgcolor", None) == tb._DIRTY_COLOR]
        assert len(dots) == 1, f"应只有脏标签带未保存圆点，实际 {len(dots)}"
        assert dots[0].tooltip == "未保存的修改"
        faces = [
            n
            for n in _containers(h)
            if getattr(n, "on_hover", None) is not None
            and getattr(n, "height", None) == tb.TOPBAR_H
        ]
        assert {f.tooltip for f in faces} == {"a.md", "b.md（未保存）"}
        diff = tb._tab_item({"type": "diff", "left_path": r"C:\a.md", "right_path": r"C:\b.md"}, 0)
        assert diff.width == tb._TAB_WIDTH_DIFF
        assert diff.icon == ui.Icons.COMPARE_ARROWS
    finally:
        h.dispose()


def test_click_tab_reports_select_index():
    """点标签 → ``on_select(本列表下标)``；组件乐观切到新选中项。"""
    h, calls, _ctrl = _mount()
    try:
        tap = _tap_for(h, "b.md")
        assert tap is not None, "找不到 b.md 的标签点击区"
        h.interact(tap.on_tap, None)
        assert calls["select"] == [1]
        assert _view(h).active_index == 1
    finally:
        h.dispose()


def test_close_button_reports_close_but_keeps_item_until_app_state_changes():
    """关闭 × → ``on_close(index)``，组件内部**不**删项；App 状态变了才同步掉。"""
    h, calls, ctrl = _mount()
    try:
        close_btn = _find_by_tooltip_prefix(h, "关闭 b.md", ink=True)
        assert close_btn is not None, "找不到 b.md 的关闭按钮"
        h.interact(close_btn.on_click, None)
        assert calls["close"] == [1]
        assert len(_view(h).items) == 2, "组件不应自行删除标签（on_close 恒 False）"
        assert "b.md" in _texts(h)

        # App 确认关闭后：状态只剩 a.md → 回灌 → 组件树跟着少一个标签
        remaining = [dict(_tabs()[0])]
        h.interact(lambda: ctrl["set_tabs"](remaining))
        h.pump()
        assert _texts(h) == ["a.md"]
        assert [it.key for it in _view(h).items] == ["1"]
        assert _view(h).active_index == 0
    finally:
        h.dispose()


def test_new_button_reports_on_new():
    """新建 + → ``on_new()``（新建由 App 做：它往 tabs 里追加并激活）。"""
    h, calls, _ctrl = _mount()
    try:
        new_btn = _find_by_tooltip_prefix(h, "新建标签页", ink=True)
        assert new_btn is not None, "找不到新建按钮"
        h.interact(new_btn.on_click, None)
        assert calls["new"] == [True]
        assert len(_view(h).items) == 2, "组件不应自行追加标签"
    finally:
        h.dispose()


def test_drag_reorder_reports_new_key_order():
    """拖拽排序 → ``on_reorder(新的 _tid 顺序)``；App 重排后回灌树顺序跟着变。"""
    h, calls, ctrl = _mount()
    try:
        view = _view(h)
        keys = [it.key for it in view.items]
        assert keys == ["1", "2"]
        h.interact(lambda: view.reorder("2", "1", "before"))
        assert calls["reorder"] == [["2", "1"]]

        reordered = [dict(_tabs()[1]), dict(_tabs()[0])]
        h.interact(lambda: ctrl["set_tabs"](reordered))
        h.pump()
        texts = _texts(h)
        assert texts.index("b.md") < texts.index("a.md")
        assert [it.key for it in _view(h).items] == ["2", "1"]
    finally:
        h.dispose()


# ---------------------------------------------------------------------------
# 4. 回灌（App 状态 → 组件树）
# ---------------------------------------------------------------------------


def test_active_tab_follows_app_state():
    """App 的 active_index 变化 → 回灌 ``selected_index`` → 选中面换人。"""
    h, _calls, ctrl = _mount()
    try:
        from ui.core.tokens import selected_layer

        active_bg = selected_layer("normal")

        def _active_tooltip():
            for n in _containers(h):
                if (
                    getattr(n, "on_hover", None) is not None
                    and getattr(n, "height", None) == tb.TOPBAR_H
                    and n.bgcolor == active_bg
                ):
                    return n.tooltip
            return None

        assert _active_tooltip() == "a.md"
        h.interact(lambda: ctrl["set_active"](1))
        h.pump()
        assert _active_tooltip() == "b.md（未保存）"
    finally:
        h.dispose()


def test_dirty_flip_updates_marker_without_recreating_view():
    """标签变脏 → 投影签名变化 → 回灌；组件实例（同一对象）不被重建。"""
    h, _calls, ctrl = _mount()
    try:
        view = _view(h)
        clean_dots = [
            n for n in _containers(h) if getattr(n, "bgcolor", None) == tb._DIRTY_COLOR
        ]
        assert len(clean_dots) == 1
        tabs = _tabs()
        tabs[0]["dirty"] = True  # a.md 变脏
        h.interact(lambda: ctrl["set_tabs"]([dict(t) for t in tabs]))
        h.pump()
        dots = [
            n for n in _containers(h) if getattr(n, "bgcolor", None) == tb._DIRTY_COLOR
        ]
        assert len(dots) == 2, "变脏后应新增一颗未保存圆点"
        assert _view(h) is view, "回灌不应重建 AdvancedTabs 实例"
    finally:
        h.dispose()



# ---------------------------------------------------------------------------
# 5. 拆分跨栏拖放（共享 drag_group + on_tab_drop）
# ---------------------------------------------------------------------------


def test_split_drag_group_wires_shared_group_and_drop_callback():
    """拆分两栏传同一 drag_group → 组件共享拖拽组，外部落点回调上抛 key/index。"""
    from types import SimpleNamespace

    h, calls, _ctrl = _mount(drag_group="split-x")
    try:
        view = _view(h)
        assert view.drag_group == "split-x"
        assert view.on_tab_drop is not None
        # 模拟另一栏标签拖到本栏空白区：回调收到 (key, 末尾下标)
        h.interact(
            lambda: view._on_blank_accept(
                SimpleNamespace(src=SimpleNamespace(data="99"))
            )
        )
        assert calls["drop"] == [("99", 2)]
        # 落在目标标签前/后：按本栏显示列表计算插入下标
        ev = SimpleNamespace(
            src=SimpleNamespace(data="88"), local_position=SimpleNamespace(x=-100)
        )
        h.interact(lambda: view._on_accept("1", ev))
        assert calls["drop"][-1] == ("88", 0)
    finally:
        h.dispose()


def test_single_tab_bar_has_no_cross_drag():
    """未传 drag_group：不启用跨栏拖放回调（单栏保持内部排序即可）。"""
    h, _calls, _ctrl = _mount()
    try:
        view = _view(h)
        assert view.drag_group is None
        assert view.on_tab_drop is None
    finally:
        h.dispose()

if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
