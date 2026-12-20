"""app/_tab_management.py 控制器单测。

验证标签 CRUD 核心逻辑（不依赖 Flet runtime）：
- do_close_many 索引计算（removed_before / new_active 调整）
- do_close_many 关闭所有标签回退空白
- request_close 干净标签直接关 / 含脏标签弹确认
- close_tab 委托 request_close
- select_tab / activate_index 同值/越界守卫与组感知激活
- cycle_tab 循环切换（组内循环）
- 拆分组场景：右组清空收起拆分 / 组内邻居选择 / 会话按组递增 /
  append_and_activate / bump_tab_session
- save_and_close_pending 逐个保存脏标签后关闭

mock ctx 用 SimpleNamespace + Mock，覆盖 ctx 装配槽调用。
异步测试用 asyncio.run()（与 test_autosave.py 一致，无 pytest-asyncio 依赖）。
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from cs_markdown_editor.app._tab_management import build_tab_management


def _make_ctx(
    tabs: list,
    active_index: int,
    session: int = 0,
    confirm_close=None,
    split_editor: bool = False,
    active_pane: int = 0,
    active_index_left: int | None = None,
    active_index_right: int = 0,
    session_left: int = 0,
    session_right: int = 0,
    settings: dict | None = None,
    save_doc_sync: MagicMock | None = None,
) -> SimpleNamespace:
    """构造最小 mock ctx，含 tab_management 控制器所需字段（含拆分组状态）。

    单组场景（split_editor=False）：active_index_left 缺省同步 active_index。
    拆分场景：调用方显式传入两侧组激活索引与焦点视口。
    settings 缺省时自动保存相关开关默认关闭（不干扰既有用例）；
    save_doc_sync 缺省为成功 mock（返回 True），供切换/关闭自动保存用例断言。
    """
    if active_index_left is None:
        active_index_left = active_index
    settings = settings if settings is not None else {"auto_save": False}
    save_doc_sync = save_doc_sync or MagicMock(return_value=True)
    return SimpleNamespace(
        tabs=list(tabs),
        active_index=active_index,
        session=session,
        confirm_close=confirm_close,
        split_editor=split_editor,
        active_pane=active_pane,
        active_index_left=active_index_left,
        active_index_right=active_index_right,
        session_left=session_left,
        session_right=session_right,
        settings=settings,
        save_doc_sync=save_doc_sync,
        page_ref=SimpleNamespace(current=None),
        tabs_ref=SimpleNamespace(current=list(tabs)),
        active_index_ref=SimpleNamespace(current=active_index),
        # 「重新打开已关闭标签」栈（Ctrl+Shift+T）：do_close_many 入栈
        closed_tabs_ref=SimpleNamespace(current=[]),
        active_pane_ref=SimpleNamespace(current=active_pane),
        active_index_left_ref=SimpleNamespace(current=active_index_left),
        active_index_right_ref=SimpleNamespace(current=active_index_right),
        session_left_ref=SimpleNamespace(current=session_left),
        session_right_ref=SimpleNamespace(current=session_right),
        set_tabs=MagicMock(),
        set_active_index=MagicMock(),
        set_session=MagicMock(),
        set_confirm_close=MagicMock(),
        set_active_index_left=MagicMock(),
        set_active_index_right=MagicMock(),
        set_session_left=MagicMock(),
        set_session_right=MagicMock(),
        set_split_editor=MagicMock(),
        set_active_pane=MagicMock(),
        update_tab=MagicMock(),
        save_doc=AsyncMock(return_value=True),
    )


def _make_tab(file_path=None, dirty=False, doc_text="", group=0):
    """构造普通编辑标签（默认左组）。"""
    return {"file_path": file_path, "dirty": dirty, "document": doc_text, "group": group}


# ============ do_close_many 索引计算 ============

class TestDoCloseMany:
    def test_close_middle_active_stays_at_same_content(self):
        """关闭中间标签（active=1），new_active 指向原 2 号标签内容。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b"), _make_tab("c")], active_index=1)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([1])
        # 新 tabs = [a, c]，new_active=1 指向 c
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [t["file_path"] for t in new_tabs] == ["a", "c"]
        ctx.set_active_index.assert_called_once_with(1)
        assert ctx.active_index_ref.current == 1

    def test_close_before_active_shifts_active_down(self):
        """关闭 active 之前的标签，new_active 递减。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b"), _make_tab("c")], active_index=2)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([0])
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [t["file_path"] for t in new_tabs] == ["b", "c"]
        ctx.set_active_index.assert_called_once_with(1)

    def test_close_all_falls_back_to_blank(self):
        """关闭所有标签，回退为一个空白标签。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b")], active_index=1)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([0, 1])
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert len(new_tabs) == 1
        assert new_tabs[0]["file_path"] is None
        assert new_tabs[0]["dirty"] is False
        ctx.set_active_index.assert_called_once_with(0)

    def test_close_active_and_before(self):
        """关闭 active 及其之前的标签，new_active=0。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b"), _make_tab("c")], active_index=1)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([0, 1])
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [t["file_path"] for t in new_tabs] == ["c"]
        ctx.set_active_index.assert_called_once_with(0)

    def test_empty_indices_noop(self):
        """空 indices 列表不触发任何 set_*。"""
        ctx = _make_ctx([_make_tab("a")], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([])
        ctx.set_tabs.assert_not_called()
        ctx.set_active_index.assert_not_called()

    def test_invalid_indices_filtered(self):
        """越界 indices 被过滤。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b")], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([0, 5, -1])
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [t["file_path"] for t in new_tabs] == ["b"]

    def test_syncs_tabs_ref_and_session(self):
        """do_close_many 同步写 tabs_ref.current 并递增 session。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b")], active_index=0, session=3)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([1])
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert ctx.tabs_ref.current is new_tabs
        ctx.set_session.assert_called_once_with(4)


# ============ request_close / close_tab ============

class TestRequestClose:
    def test_clean_tabs_closed_directly(self):
        """干净标签直接关闭，不弹确认。"""
        ctx = _make_ctx([_make_tab("a", dirty=False), _make_tab("b", dirty=False)], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["request_close"]([0])
        ctx.set_confirm_close.assert_not_called()
        ctx.set_tabs.assert_called_once()

    def test_dirty_tabs_trigger_confirm(self):
        """含脏标签时弹确认（set_confirm_close）。"""
        ctx = _make_ctx([_make_tab("a", dirty=True)], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["request_close"]([0])
        ctx.set_confirm_close.assert_called_once_with([0])
        ctx.set_tabs.assert_not_called()

    def test_mixed_clean_dirty_triggers_confirm(self):
        """干净+脏混合时弹确认（保守策略，避免误丢数据）。"""
        ctx = _make_ctx([_make_tab("a", dirty=False), _make_tab("b", dirty=True)], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["request_close"]([0, 1])
        ctx.set_confirm_close.assert_called_once_with([0, 1])

    def test_empty_targets_noop(self):
        """空 targets 列表不触发任何操作。"""
        ctx = _make_ctx([_make_tab("a")], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["request_close"]([])
        ctx.set_confirm_close.assert_not_called()
        ctx.set_tabs.assert_not_called()

    def test_close_tab_delegates_to_request_close(self):
        """close_tab 单个关闭委托 request_close。"""
        ctx = _make_ctx([_make_tab("a")], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["close_tab"](0)
        ctx.set_tabs.assert_called_once()


# ============ select_tab / cycle_tab ============

class TestSelectAndCycle:
    def test_select_tab_same_index_noop(self):
        """切换到当前标签不触发 set_*。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b")], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["select_tab"](0)
        ctx.set_active_index.assert_not_called()
        ctx.set_session.assert_not_called()

    def test_select_tab_out_of_range_noop(self):
        """越界索引不触发切换。"""
        ctx = _make_ctx([_make_tab("a")], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["select_tab"](5)
        ctx.set_active_index.assert_not_called()

    def test_select_tab_switches_and_increments_session(self):
        """切换标签递增 session（强制编辑器重置内部状态）。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b")], active_index=0, session=2)
        cbs = build_tab_management(ctx)
        cbs["select_tab"](1)
        ctx.set_active_index.assert_called_once_with(1)
        ctx.set_session.assert_called_once_with(3)

    def test_cycle_tab_single_tab_noop(self):
        """单标签循环切换无操作。"""
        ctx = _make_ctx([_make_tab("a")], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["cycle_tab"](1)
        ctx.set_active_index.assert_not_called()

    def test_cycle_tab_forward_wraps(self):
        """正向循环：末尾回到开头。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b"), _make_tab("c")], active_index=2)
        ctx.active_index_ref.current = 2
        cbs = build_tab_management(ctx)
        cbs["cycle_tab"](1)
        ctx.set_active_index.assert_called_once_with(0)

    def test_cycle_tab_backward_wraps(self):
        """反向循环：开头回到末尾。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b"), _make_tab("c")], active_index=0)
        ctx.active_index_ref.current = 0
        cbs = build_tab_management(ctx)
        cbs["cycle_tab"](-1)
        ctx.set_active_index.assert_called_once_with(2)


# ============ save_and_close_pending ============

class TestSaveAndClosePending:
    def test_no_pending_noop(self):
        """无待确认标签时无操作。"""
        ctx = _make_ctx([_make_tab("a")], active_index=0, confirm_close=None)
        cbs = build_tab_management(ctx)
        asyncio.run(cbs["save_and_close_pending"]())
        ctx.save_doc.assert_not_called()
        ctx.set_tabs.assert_not_called()

    def test_saves_dirty_then_closes(self):
        """逐个保存脏标签后关闭整批。"""
        ctx = _make_ctx(
            [_make_tab("a", dirty=True), _make_tab("b", dirty=True)],
            active_index=0,
            confirm_close=[0, 1],
        )
        ctx.tabs_ref.current = ctx.tabs
        cbs = build_tab_management(ctx)
        asyncio.run(cbs["save_and_close_pending"]())
        assert ctx.save_doc.await_count == 2
        ctx.set_confirm_close.assert_called_once_with(None)
        ctx.set_tabs.assert_called_once()  # do_close_many

    def test_save_cancel_aborts_close(self):
        """保存被取消（返回 False）时中止关闭，保留标签。"""
        ctx = _make_ctx(
            [_make_tab("a", dirty=True), _make_tab("b", dirty=True)],
            active_index=0,
            confirm_close=[0, 1],
        )
        ctx.tabs_ref.current = ctx.tabs
        ctx.save_doc = AsyncMock(return_value=False)
        cbs = build_tab_management(ctx)
        asyncio.run(cbs["save_and_close_pending"]())
        ctx.save_doc.assert_awaited_once_with(0)
        ctx.set_confirm_close.assert_called_once_with(None)
        ctx.set_tabs.assert_not_called()  # 中止，不关闭

    def test_clean_pending_not_saved(self):
        """待确认中的干净标签不调用 save_doc。"""
        ctx = _make_ctx(
            [_make_tab("a", dirty=False), _make_tab("b", dirty=True)],
            active_index=0,
            confirm_close=[0, 1],
        )
        ctx.tabs_ref.current = ctx.tabs
        cbs = build_tab_management(ctx)
        asyncio.run(cbs["save_and_close_pending"]())
        # 只保存脏标签 1，不保存干净标签 0
        ctx.save_doc.assert_awaited_once_with(1)


# ============ close_without_save / cancel_close ============

class TestCloseWithoutSave:
    def test_close_without_save_closes_batch(self):
        """不保存直接关闭整批。"""
        ctx = _make_ctx([_make_tab("a"), _make_tab("b")], active_index=0, confirm_close=[0, 1])
        ctx.tabs_ref.current = ctx.tabs
        cbs = build_tab_management(ctx)
        cbs["close_without_save"]()
        ctx.set_confirm_close.assert_called_once_with(None)
        ctx.set_tabs.assert_called_once()

    def test_no_pending_noop(self):
        """无待确认时无操作。"""
        ctx = _make_ctx([_make_tab("a")], active_index=0, confirm_close=None)
        cbs = build_tab_management(ctx)
        cbs["close_without_save"]()
        ctx.set_tabs.assert_not_called()

    def test_cancel_close_clears_confirm(self):
        """cancel_close 清空确认状态。"""
        ctx = _make_ctx([_make_tab("a")], active_index=0, confirm_close=[0])
        cbs = build_tab_management(ctx)
        cbs["cancel_close"]()
        ctx.set_confirm_close.assert_called_once_with(None)


# ============ 拆分编辑组（group 0=左 / 1=右）============

class TestSplitGroups:
    """拆分模式下的组感知激活 / 关闭 / 循环 / 会话计数。"""

    def test_activate_right_tab_switches_pane_and_bumps_right_session_only(self):
        """激活右组另一标签：焦点切右组，仅右组会话递增（左编辑器不重置）。"""
        tabs = [_make_tab("a", group=0), _make_tab("b", group=0),
                _make_tab("r1", group=1), _make_tab("r2", group=1)]
        ctx = _make_ctx(tabs, active_index=0, split_editor=True, active_pane=0,
                        active_index_left=0, active_index_right=2)
        cbs = build_tab_management(ctx)
        cbs["activate_index"](3)  # 激活右组 r2（原右组激活 r1）
        # 焦点切到右组（pane=1），全局 active_index=右组激活
        ctx.set_active_pane.assert_called_once_with(1)
        assert ctx.active_pane_ref.current == 1
        ctx.set_active_index.assert_called_once_with(3)
        assert ctx.active_index_ref.current == 2 + 1
        # 右组激活变化（r1→r2）→ session_right 递增；session_left 不变
        ctx.set_session_right.assert_called_once_with(1)
        ctx.set_session_left.assert_not_called()
        # 右组激活索引更新
        ctx.set_active_index_right.assert_called_once_with(3)

    def test_activate_same_right_tab_only_switches_pane(self):
        """激活右组当前激活标签（焦点原在左组）：仅切焦点，不递增会话。"""
        tabs = [_make_tab("a", group=0), _make_tab("r1", group=1)]
        ctx = _make_ctx(tabs, active_index=0, split_editor=True, active_pane=0,
                        active_index_left=0, active_index_right=1)
        cbs = build_tab_management(ctx)
        cbs["activate_index"](1)
        ctx.set_active_pane.assert_called_once_with(1)
        # 同标签激活不重建编辑器
        ctx.set_session_right.assert_not_called()
        ctx.set_session_left.assert_not_called()

    def test_activate_same_tab_noop(self):
        """重复激活同组同标签（焦点已在）→ 完全 no-op。"""
        tabs = [_make_tab("a"), _make_tab("b")]
        ctx = _make_ctx(tabs, active_index=0)
        cbs = build_tab_management(ctx)
        cbs["activate_index"](0)
        ctx.set_active_index.assert_not_called()
        ctx.set_session.assert_not_called()
        ctx.set_active_index_left.assert_not_called()

    def test_close_right_last_tab_collapses_split(self):
        """右组最后一个标签关闭：自动收起拆分，焦点回左组。"""
        tabs = [_make_tab("a", group=0), _make_tab("r1", group=1)]
        ctx = _make_ctx(tabs, active_index=1, split_editor=True, active_pane=1,
                        active_index_left=0, active_index_right=1)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([1])
        ctx.set_split_editor.assert_called_once_with(False)
        assert ctx.active_pane_ref.current == 0
        # 焦点回左组 → 全局 active_index = 左组激活（a，索引 0）
        ctx.set_active_index.assert_called_once_with(0)

    def test_close_right_active_picks_right_neighbor_in_group(self):
        """关闭右组激活标签：组内右邻居优先（不跨组取左组标签）。"""
        tabs = [_make_tab("a", group=0),
                _make_tab("r1", group=1), _make_tab("r2", group=1), _make_tab("r3", group=1)]
        ctx = _make_ctx(tabs, active_index=1, split_editor=True, active_pane=1,
                        active_index_left=0, active_index_right=1)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([1])
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [t["file_path"] for t in new_tabs] == ["a", "r2", "r3"]
        # 右组新激活 = r2（全局索引 1），焦点在右组 → active_index=1
        ctx.set_active_index_right.assert_called_once_with(1)
        ctx.set_active_index.assert_called_once_with(1)

    def test_close_right_active_no_neighbor_picks_left_in_group(self):
        """关闭右组激活且右侧无邻居：取组内左邻居。"""
        tabs = [_make_tab("a", group=0),
                _make_tab("r1", group=1), _make_tab("r2", group=1)]
        ctx = _make_ctx(tabs, active_index=2, split_editor=True, active_pane=1,
                        active_index_left=0, active_index_right=2)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([2])
        ctx.set_active_index_right.assert_called_once_with(1)

    def test_close_left_active_keeps_right_session(self):
        """关闭左组激活：仅左组会话递增，右组编辑器状态不变。"""
        tabs = [_make_tab("a", group=0), _make_tab("b", group=0),
                _make_tab("r1", group=1)]
        ctx = _make_ctx(tabs, active_index=0, split_editor=True, active_pane=0,
                        active_index_left=0, active_index_right=2,
                        session_left=0, session_right=5)
        cbs = build_tab_management(ctx)
        cbs["do_close_many"]([0])
        # 左组激活变化（a→b）→ session_left 递增；session_right 保持 5
        ctx.set_session_left.assert_called_once_with(1)
        ctx.set_session_right.assert_not_called()
        assert ctx.session_right_ref.current == 5

    def test_cycle_tab_stays_in_focused_group(self):
        """Ctrl+Tab 仅在焦点侧组内循环（不切到另一组标签）。"""
        tabs = [_make_tab("a", group=0), _make_tab("b", group=0),
                _make_tab("r1", group=1)]
        ctx = _make_ctx(tabs, active_index=2, split_editor=True, active_pane=1,
                        active_index_left=0, active_index_right=2)
        cbs = build_tab_management(ctx)
        # 右组只有 r1：循环 no-op
        cbs["cycle_tab"](1)
        ctx.set_active_index.assert_not_called()
        # 焦点在左组：左组内 a→b
        ctx.active_pane_ref.current = 0
        ctx.active_index_ref.current = 0
        cbs["cycle_tab"](1)
        ctx.set_active_index.assert_called_once_with(1)

    def test_append_and_activate_appends_to_group(self):
        """append_and_activate 追加标签并激活到所属组。"""
        tabs = [_make_tab("a", group=0)]
        ctx = _make_ctx(tabs, active_index=0, split_editor=True, active_pane=1,
                        active_index_left=0, active_index_right=0)
        cbs = build_tab_management(ctx)
        idx = cbs["append_and_activate"]({
            "file_path": "r1", "dirty": False, "document": "", "group": 1,
        })
        assert idx == 1
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert len(new_tabs) == 2
        assert new_tabs[1]["group"] == 1
        assert "_tid" in new_tabs[1]
        # 激活到右组
        ctx.set_active_index_right.assert_called_once_with(1)

    def test_bump_tab_session_by_tab_group(self):
        """bump_tab_session 按标签所属组递增对应会话计数。"""
        tabs = [_make_tab("a", group=0), _make_tab("r1", group=1)]
        ctx = _make_ctx(tabs, active_index=0, split_editor=True, active_pane=0,
                        active_index_left=0, active_index_right=1)
        cbs = build_tab_management(ctx)
        cbs["bump_tab_session"](1)  # 右组标签
        ctx.set_session_right.assert_called_once_with(1)
        ctx.set_session_left.assert_not_called()
        cbs["bump_tab_session"](0)  # 左组标签
        ctx.set_session_left.assert_called_once_with(1)


# ============ 切换/关闭前同步自动保存（auto_save_on_switch）============

class TestAutosaveOnSwitch:
    """切换文档 / 关闭文档前的同步自动保存行为。"""

    def _saving_ctx(self, tabs, active_index, **kw):
        """构造开启 auto_save + auto_save_on_switch 的 ctx。

        save_doc_sync 的 side_effect 模拟真实落盘效果：清除目标标签 dirty。
        """
        ctx = _make_ctx(
            tabs,
            active_index,
            settings={"auto_save": True, "auto_save_on_switch": True},
            **kw,
        )

        def _save_sync(i, force=False):
            ts = ctx.tabs_ref.current
            if 0 <= i < len(ts):
                ts[i] = {**ts[i], "dirty": False}
            return True

        ctx.save_doc_sync = MagicMock(side_effect=_save_sync)
        return ctx

    def test_close_dirty_path_tab_autosaves_and_closes_directly(self):
        """关闭脏但有路径的标签：先同步自动保存，保存后直接关闭不弹确认。"""
        ctx = self._saving_ctx(
            [_make_tab("/a.md", dirty=True), _make_tab("b", dirty=False)],
            active_index=0,
        )
        cbs = build_tab_management(ctx)
        cbs["request_close"]([0])
        ctx.save_doc_sync.assert_called_once_with(0, force=True)
        ctx.set_confirm_close.assert_not_called()
        ctx.set_tabs.assert_called_once()  # 直接关闭

    def test_close_dirty_untitled_tab_still_confirms(self):
        """关闭脏但无路径（未命名）的标签：无法自动保存，仍弹确认。"""
        ctx = self._saving_ctx([_make_tab(None, dirty=True)], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["request_close"]([0])
        ctx.save_doc_sync.assert_not_called()  # 无路径不触发
        ctx.set_confirm_close.assert_called_once_with([0])
        ctx.set_tabs.assert_not_called()

    def test_close_autosave_disabled_keeps_confirm(self):
        """auto_save_on_switch 关闭 → 不自动保存，脏标签照旧弹确认。"""
        ctx = _make_ctx(
            [_make_tab("/a.md", dirty=True)],
            active_index=0,
            settings={"auto_save": True, "auto_save_on_switch": False},
        )
        cbs = build_tab_management(ctx)
        cbs["request_close"]([0])
        ctx.save_doc_sync.assert_not_called()
        ctx.set_confirm_close.assert_called_once_with([0])

    def test_switch_saves_leaving_tab(self):
        """切换文档：先同步自动保存即将离开的当前标签。"""
        ctx = self._saving_ctx(
            [_make_tab("/a.md", dirty=True), _make_tab("/b.md", dirty=False)],
            active_index=0,
        )
        cbs = build_tab_management(ctx)
        cbs["activate_index"](1)
        ctx.save_doc_sync.assert_called_once_with(0, force=True)
        # 切换本身正常执行
        ctx.set_active_index.assert_called_once_with(1)

    def test_switch_autosave_disabled_no_save(self):
        """切换文档但 auto_save 主开关关闭 → 不自动保存。"""
        ctx = _make_ctx(
            [_make_tab("/a.md", dirty=True), _make_tab("/b.md", dirty=False)],
            active_index=0,
            settings={"auto_save": False, "auto_save_on_switch": True},
        )
        cbs = build_tab_management(ctx)
        cbs["activate_index"](1)
        ctx.save_doc_sync.assert_not_called()

    def test_switch_same_tab_no_save(self):
        """重复激活同一标签（no-op）→ 不触发自动保存。"""
        ctx = self._saving_ctx([_make_tab("/a.md", dirty=True)], active_index=0)
        cbs = build_tab_management(ctx)
        cbs["activate_index"](0)
        ctx.save_doc_sync.assert_not_called()

# ============ 拖拽排序落库（reorder_tabs）============

class TestReorderTabs:
    """TabBar 拖拽排序 → reorder_tabs(keys)（keys = 标签 _tid 字符串的新顺序）。"""

    @staticmethod
    def _tab(tid, path, group=0):
        return {**_make_tab(path), "_tid": tid, "group": group}

    def test_full_list_reorder_keeps_active_tab_and_skips_session(self):
        """单栏全量重排：顺序按 keys 写回；激活跟着原标签（下标变）；不 bump 会话。"""
        tabs = [
            self._tab(1, "/a.md"),
            self._tab(2, "/b.md"),
            self._tab(3, "/c.md"),
        ]
        ctx = _make_ctx(tabs, active_index=1)
        cbs = build_tab_management(ctx)
        cbs["reorder_tabs"](["3", "1", "2"])
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [t["_tid"] for t in new_tabs] == [3, 1, 2]
        assert [t["_tid"] for t in ctx.tabs_ref.current] == [3, 1, 2]
        # 激活的是原 /b.md（tid=2）→ 新下标 2
        ctx.set_active_index.assert_called_once_with(2)
        assert ctx.active_index_ref.current == 2
        assert ctx.active_index_left_ref.current == 2
        # 只是位置变了：不重建编辑器（不递增会话）
        ctx.set_session.assert_not_called()
        ctx.set_session_left.assert_not_called()
        ctx.set_session_right.assert_not_called()

    def test_same_order_is_noop(self):
        """拖回原位（顺序没变）→ 不写任何状态。"""
        tabs = [self._tab(1, "/a.md"), self._tab(2, "/b.md")]
        ctx = _make_ctx(tabs, active_index=0)
        cbs = build_tab_management(ctx)
        cbs["reorder_tabs"](["1", "2"])
        ctx.set_tabs.assert_not_called()
        ctx.set_active_index.assert_not_called()

    def test_group_subset_keeps_other_group_layout(self):
        """拆分：只重排本组标签占据的位置；另一组原地不动；两组激活各自跟随原标签。"""
        tabs = [
            self._tab(1, "/a.md", group=0),
            self._tab(2, "/b.md", group=0),
            self._tab(3, "/c.md", group=1),
            self._tab(4, "/d.md", group=0),
        ]
        ctx = _make_ctx(
            tabs,
            active_index=1,
            split_editor=True,
            active_pane=0,
            active_index_left=1,
            active_index_right=2,
        )
        cbs = build_tab_management(ctx)
        # 左组 TabBar 拖成 4 → 1 → 2
        cbs["reorder_tabs"](["4", "1", "2"])
        new_tabs = ctx.set_tabs.call_args[0][0]
        # 左组占的位置 0/1/3 被依次填成 4,1,2；右组 tid=3 仍在位置 2
        assert [t["_tid"] for t in new_tabs] == [4, 1, 3, 2]
        # 左激活是原 tid=2（/b.md）→ 新下标 3；右激活 tid=3 未动 → 2
        ctx.set_active_index_left.assert_called_once_with(3)
        ctx.set_active_index_right.assert_called_once_with(2)
        ctx.set_active_index.assert_called_once_with(3)
        assert ctx.active_index_ref.current == 3
        assert ctx.active_index_left_ref.current == 3
        assert ctx.active_index_right_ref.current == 2
        ctx.set_session.assert_not_called()

    def test_incomplete_or_cross_group_keys_ignored(self):
        """键不全 / 跨组 / 含未知键 → 不是一份完整的组内显示列表，保持原样。"""
        tabs = [
            self._tab(1, "/a.md", group=0),
            self._tab(2, "/b.md", group=0),
            self._tab(3, "/c.md", group=1),
        ]
        ctx2 = _make_ctx(tabs, active_index=0)
        cbs2 = build_tab_management(ctx2)
        cbs2["reorder_tabs"](["1", "3", "2"])  # 跨组（左组 1/2 + 右组 3）
        ctx2.set_tabs.assert_not_called()
        cbs2["reorder_tabs"](["1", "2", "999"])  # 含未知键 → 左组不完整
        ctx2.set_tabs.assert_not_called()
        cbs2["reorder_tabs"](["1", "1"])  # 重复键 → 左组不完整
        ctx2.set_tabs.assert_not_called()
        cbs2["reorder_tabs"]([])  # 空 → 忽略
        ctx2.set_tabs.assert_not_called()

# ============ 跨组拖放落库（move_tab_to_group）============

class TestMoveTabToGroup:
    """拆分模式下把标签从一侧标签栏拖到另一侧（move_tab_to_group）。"""

    @staticmethod
    def _tab(tid, path, group=0):
        return {**_make_tab(path), "_tid": tid, "group": group}

    def test_move_left_tab_into_right_group_at_index(self):
        """左组标签拖入右组指定下标：只改该标签 group，成为目标组激活并聚焦。"""
        tabs = [
            self._tab(1, "/a.md", group=0),
            self._tab(2, "/b.md", group=0),
            self._tab(3, "/c.md", group=1),
            self._tab(4, "/d.md", group=1),
        ]
        ctx = _make_ctx(
            tabs,
            active_index=0,
            split_editor=True,
            active_pane=0,
            active_index_left=0,
            active_index_right=2,
        )
        cbs = build_tab_management(ctx)
        cbs["move_tab_to_group"]("1", 1, 1)  # 插入右组 [c, d] 的第 1 位（c 后、d 前）
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [(t["_tid"], t["group"]) for t in new_tabs] == [
            (2, 0), (3, 1), (1, 1), (4, 1),
        ]
        assert [t["_tid"] for t in ctx.tabs_ref.current] == [2, 3, 1, 4]
        # 焦点切到目标组；被拖标签成为右组激活
        ctx.set_active_pane.assert_called_once_with(1)
        assert ctx.active_pane_ref.current == 1
        ctx.set_active_index_right.assert_called_with(2)
        assert ctx.active_index_right_ref.current == 2
        # 左组原激活被拖走 → 选右邻 tid=2（新下标 0）
        ctx.set_active_index_left.assert_called_with(0)
        assert ctx.active_index_left_ref.current == 0
        # 全局 active_index 指向被拖标签（新全局下标 2）
        assert ctx.set_active_index.call_args[0][0] == 2
        assert ctx.active_index_ref.current == 2
        # 两侧激活标签都变了 → 两侧会话分别递增 + 全局会话递增
        ctx.set_session_left.assert_called_once()
        ctx.set_session_right.assert_called_once()
        ctx.set_session.assert_called_once()

    def test_move_non_active_tab_keeps_source_active_and_session(self):
        """拖走非激活标签：源组激活不变、不重建源侧；目标组激活变为被拖标签。"""
        tabs = [
            self._tab(1, "/a.md", group=0),
            self._tab(2, "/b.md", group=0),
            self._tab(3, "/c.md", group=0),
            self._tab(4, "/d.md", group=1),
        ]
        ctx = _make_ctx(
            tabs,
            active_index=2,
            split_editor=True,
            active_pane=0,
            active_index_left=2,
            active_index_right=3,
        )
        cbs = build_tab_management(ctx)
        cbs["move_tab_to_group"]("1", 1, 0)  # 插到右组最前
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [(t["_tid"], t["group"]) for t in new_tabs] == [
            (2, 0), (3, 0), (1, 1), (4, 1),
        ]
        ctx.set_active_index_left.assert_called_once_with(1)  # 原激活 tid=3 → 新下标 1
        ctx.set_active_index_right.assert_called_once_with(2)  # 被拖标签 tid=1
        ctx.active_pane_ref.current = 1
        assert ctx.active_index_ref.current == 2
        ctx.set_session_left.assert_not_called()
        ctx.set_session_right.assert_called_once()
        ctx.set_session.assert_called_once()

    def test_move_last_right_tab_to_left_collapses_split(self):
        """右组最后一枚标签拖到左组 → 右组清空，自动收起拆分为单组。"""
        tabs = [
            self._tab(1, "/a.md", group=0),
            self._tab(2, "/b.md", group=1),
        ]
        ctx = _make_ctx(
            tabs,
            active_index=1,
            split_editor=True,
            active_pane=1,
            active_index_left=0,
            active_index_right=1,
        )
        cbs = build_tab_management(ctx)
        cbs["move_tab_to_group"]("2", 0, 0)  # 拖到左组最前
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [(t["_tid"], t["group"]) for t in new_tabs] == [(2, 0), (1, 0)]
        ctx.set_split_editor.assert_called_once_with(False)
        ctx.set_active_pane.assert_called_once_with(0)
        assert ctx.active_pane_ref.current == 0
        assert ctx.active_index_left_ref.current == 0
        assert ctx.active_index_ref.current == 0  # 被拖标签 tid=2
        ctx.set_session_left.assert_called_once()  # 左视口换成了被拖标签
        ctx.set_session.assert_called_once()

    def test_move_last_left_tab_to_right_collapses_split(self):
        """左组最后一枚标签拖到右组 → 左组清空，合并为单组且保持右组内容。"""
        tabs = [
            self._tab(1, "/a.md", group=0),
            self._tab(2, "/b.md", group=1),
            self._tab(3, "/c.md", group=1),
        ]
        ctx = _make_ctx(
            tabs,
            active_index=0,
            split_editor=True,
            active_pane=0,
            active_index_left=0,
            active_index_right=1,
        )
        cbs = build_tab_management(ctx)
        cbs["move_tab_to_group"]("1", 1, 2)  # 追加到右组末尾
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [(t["_tid"], t["group"]) for t in new_tabs] == [
            (2, 0), (3, 0), (1, 0),
        ]
        ctx.set_split_editor.assert_called_once_with(False)
        assert ctx.active_pane_ref.current == 0
        assert ctx.active_index_ref.current == 2  # 被拖标签 tid=1
        ctx.set_session_left.assert_not_called()  # 左视口本来就在显示被拖标签
        ctx.set_session.assert_called_once()

    def test_move_noop_cases(self):
        """同组 / 未知标签 / 非拆分 / 非法组号 / 越界下标均安全处理。"""
        tabs = [
            self._tab(1, "/a.md", group=0),
            self._tab(2, "/b.md", group=0),
            self._tab(3, "/c.md", group=1),
        ]
        ctx = _make_ctx(
            tabs,
            active_index=0,
            split_editor=True,
            active_pane=0,
            active_index_left=0,
            active_index_right=2,
        )
        cbs = build_tab_management(ctx)
        cbs["move_tab_to_group"]("1", 0, 0)  # 同组
        cbs["move_tab_to_group"]("999", 1, 0)  # 未知标签
        cbs["move_tab_to_group"]("1", 2, 0)  # 非法组号
        ctx.set_tabs.assert_not_called()
        ctx.set_split_editor.assert_not_called()

        # 非拆分模式不允许跨组移动
        ctx_single = _make_ctx(tabs, active_index=0)
        cbs_single = build_tab_management(ctx_single)
        cbs_single["move_tab_to_group"]("1", 1, 0)
        ctx_single.set_tabs.assert_not_called()

        # 越界 dest_index 夹到组内范围（负数 → 开头，超大 → 末尾）
        cbs["move_tab_to_group"]("1", 1, -5)
        new_tabs = ctx.set_tabs.call_args[0][0]
        assert [t["_tid"] for t in new_tabs] == [2, 1, 3]
