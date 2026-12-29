"""焦点域（键盘焦点归属）单元测试。

背景：同一个按键在不同焦点位置语义不同——编辑区里 Backspace 删文档、搜索框里
Backspace 删查询词；文档搜索框里 Enter 跳下一个匹配、侧边栏全局搜索框里 Enter
跳下一个匹配、编辑区里 Enter 换行。区分这些语义的唯一依据是「键盘焦点属于谁」，
即 ``views/native_scope.py`` 的具名焦点域 token（写在 App 的 ``native_input_ref``）。

本文件覆盖四层：
1. ``native_scope`` 原语：具名域 token、A→B 焦点切换竞态、``release_foreign_focus``；
2. ``KeyDispatcher`` 按域路由：文档搜索域 / 全局搜索域 / 匿名外部输入 / 编辑区；
3. 拆分左右：``ActiveActionsRef`` 每次按键现查焦点视口（切换后不等重渲染即生效）；
4. 编辑器侧：外部输入框持焦时程序化光标移动不抢焦点；点击编辑区先收回焦点。
"""

import asyncio
import json
import types
from pathlib import Path

import pytest
from ui import ft

import cs_text_editor.app as app_module
import cs_text_editor.config.settings as cs_settings
from cs_text_editor.app import App
from cs_text_editor.services.shortcuts import ShortcutManager
from cs_text_editor.views.editor._cursor import build_cursor
from cs_text_editor.views.editor._focus import build_focus
from cs_text_editor.views.key_bindings import ActiveActionsRef, KeyDispatcher
from cs_text_editor.views.native_scope import (
    DOC_SEARCH_DOMAINS,
    DOMAIN_DOC_REPLACE,
    DOMAIN_DOC_SEARCH,
    DOMAIN_FILE_RENAME,
    DOMAIN_GIT_COMMIT,
    DOMAIN_GLOBAL_REPLACE,
    DOMAIN_GLOBAL_SEARCH,
    DOMAIN_SIDEBAR_FILTER,
    GLOBAL_SEARCH_DOMAINS,
    clear_native_focus,
    focused_domain,
    foreign_focus_active,
    native_focus_hooks,
    release_foreign_focus,
)
from tests.harness import RenderHarness, walk
from tests.test_boot_smoke import press
from tests.test_key_bindings import FakePage, FakeRef, evt, make_actions

# ---------------- native_scope 原语 ----------------


def test_named_focus_hooks_set_and_clear_domain():
    """具名输入框聚焦写入域名、失焦清空。"""
    ref = FakeRef(None)
    on_focus, on_blur = native_focus_hooks(ref, DOMAIN_DOC_SEARCH)
    on_focus(types.SimpleNamespace(control=None))
    assert ref.current == DOMAIN_DOC_SEARCH
    assert focused_domain(ref) == DOMAIN_DOC_SEARCH
    assert foreign_focus_active(ref) is True
    on_blur(None)
    assert ref.current is None
    assert foreign_focus_active(ref) is False


def test_focus_switch_a_to_b_keeps_new_domain():
    """A→B 焦点切换：B.on_focus 先于 A.on_blur 时，A 的失焦不能清掉 B 的 token。"""
    ref = FakeRef(None)
    a_focus, a_blur = native_focus_hooks(ref, DOMAIN_GLOBAL_SEARCH)
    b_focus, _b_blur = native_focus_hooks(ref, DOMAIN_GLOBAL_REPLACE)
    a_focus(None)
    b_focus(None)  # B 先拿到焦点
    a_blur(None)  # A 的失焦事件晚到
    assert ref.current == DOMAIN_GLOBAL_REPLACE
    assert focused_domain(ref) == DOMAIN_GLOBAL_REPLACE


def test_doc_search_and_replace_are_distinct_domains():
    """文档搜索框 / 替换框 token 必须不同，否则 A→B 切换会被误清。"""
    assert DOMAIN_DOC_SEARCH != DOMAIN_DOC_REPLACE
    assert DOMAIN_DOC_SEARCH in DOC_SEARCH_DOMAINS
    assert DOMAIN_DOC_REPLACE in DOC_SEARCH_DOMAINS
    assert DOMAIN_GLOBAL_SEARCH != DOMAIN_GLOBAL_REPLACE
    assert {DOMAIN_GLOBAL_SEARCH, DOMAIN_GLOBAL_REPLACE} == set(GLOBAL_SEARCH_DOMAINS)
    # 各域互不重叠：按域路由时不能串台
    assert not (DOC_SEARCH_DOMAINS & GLOBAL_SEARCH_DOMAINS)
    assert DOMAIN_FILE_RENAME not in DOC_SEARCH_DOMAINS | GLOBAL_SEARCH_DOMAINS
    assert DOMAIN_SIDEBAR_FILTER not in DOC_SEARCH_DOMAINS | GLOBAL_SEARCH_DOMAINS
    assert DOMAIN_GIT_COMMIT not in DOC_SEARCH_DOMAINS | GLOBAL_SEARCH_DOMAINS


def test_anonymous_token_is_not_a_named_domain():
    """不传 name 的输入框仍是匿名 token：只做编辑器/外部隔离，不参与按域路由。"""
    ref = FakeRef(None)
    on_focus, _on_blur = native_focus_hooks(ref)
    on_focus(None)
    assert ref.current is not None
    assert focused_domain(ref) is None
    assert foreign_focus_active(ref) is True


def test_release_foreign_focus_clears_token_and_blurs_last_control():
    """release_foreign_focus：清 token + 让最后聚焦的控件失焦（编辑器抢回焦点）。"""

    class _Ctrl:
        def __init__(self):
            self.blurred = 0

        async def blur(self):
            self.blurred += 1

    ctrl = _Ctrl()
    ref = FakeRef(None)
    on_focus, _on_blur = native_focus_hooks(ref, DOMAIN_DOC_SEARCH)
    on_focus(types.SimpleNamespace(control=ctrl))
    assert ref.current == DOMAIN_DOC_SEARCH

    # 用假 page 接住 run_task（不启动 Flet 上下文）
    scheduled: list = []
    fake_page = FakePage()
    fake_page.run_task = lambda fn, *a: scheduled.append(fn)  # type: ignore[assignment]
    import cs_text_editor.views.native_scope as ns

    orig = ns.ui.context
    ns.ui.context = types.SimpleNamespace(page=fake_page)
    try:
        release_foreign_focus(ref)
    finally:
        ns.ui.context = orig

    assert ref.current is None
    assert len(scheduled) == 1
    asyncio.run(scheduled[0]())
    assert ctrl.blurred == 1


def test_release_foreign_focus_is_noop_when_not_focused():
    ref = FakeRef(None)
    release_foreign_focus(ref)
    assert ref.current is None
    clear_native_focus(None)  # 不抛异常


# ---------------- KeyDispatcher 按域路由 ----------------


def _dispatcher(native_token, app_calls: list, *, doc_search_open: bool = False):
    """构造带指定焦点域 token 的 dispatcher（编辑区动作可观测）。"""
    calls: list = []
    actions = make_actions(calls, cursor_li=None)
    native_ref = FakeRef(native_token)
    open_ref = FakeRef(doc_search_open)

    def rec(name):
        def fn():
            app_calls.append(name)
        return fn

    cb = {
        "doc_search_open": rec("doc_search_open"),
        "doc_search_close": rec("doc_search_close"),
        "doc_search_next": rec("doc_search_next"),
        "doc_search_prev": rec("doc_search_prev"),
        "search_next": rec("search_next"),
        "search_prev": rec("search_prev"),
        "return_to_editor": rec("return_to_editor"),
        "save": rec("save"),
        "new": rec("new"),
        "open": rec("open"),
        "focus_search": rec("focus_search"),
        "doc_replace": rec("doc_replace"),
        "toggle_sidebar": rec("toggle_sidebar"),
        "toggle_theme": rec("toggle_theme"),
        "open_settings": rec("open_settings"),
    }
    d = KeyDispatcher(
        shortcut_mgr=ShortcutManager({}, lambda k, v: None),
        actions_ref=FakeRef(actions),
        clipboard_ref=FakeRef(None),
        page_ref=FakeRef(FakePage()),
        paste_old_draft=FakeRef(""),
        app_callbacks=cb,
        native_input_ref=native_ref,
        doc_search_open_ref=open_ref,
    )
    return d, calls


def test_doc_search_domain_enter_navigates_matches():
    for token in (DOMAIN_DOC_SEARCH, DOMAIN_DOC_REPLACE):
        app_calls: list = []
        d, _ = _dispatcher(token, app_calls, doc_search_open=True)
        d.handle(evt("enter"))
        assert app_calls == ["doc_search_next"], token
        app_calls.clear()
        d.handle(evt("enter", shift=True))
        assert app_calls == ["doc_search_prev"], token


def test_doc_search_domain_escape_closes_overlay():
    app_calls: list = []
    d, _ = _dispatcher(DOMAIN_DOC_SEARCH, app_calls, doc_search_open=True)
    d.handle(evt("escape"))
    assert app_calls == ["doc_search_close"]


def test_doc_search_domain_backspace_not_swallowed_into_editor():
    """文档搜索框持焦时 Backspace 不落到编辑器（交原生输入框删查询词）。"""
    app_calls: list = []
    d, calls = _dispatcher(DOMAIN_DOC_SEARCH, app_calls, doc_search_open=True)
    d.handle(evt("backspace"))
    assert app_calls == []
    assert not any("backspace" in str(c) for c in calls)


def test_overlay_open_but_focus_in_global_search_routes_to_global_search():
    """浮层开着但焦点在侧边栏搜索框：Enter / Esc 属于搜索框，不跳浮层匹配。"""
    app_calls: list = []
    d, _ = _dispatcher(DOMAIN_GLOBAL_SEARCH, app_calls, doc_search_open=True)
    d.handle(evt("enter"))
    assert app_calls == ["search_next"]
    app_calls.clear()
    d.handle(evt("escape"))
    assert app_calls == ["return_to_editor"]


def test_overlay_open_but_anonymous_foreign_input_does_not_steal_enter():
    """浮层开着 + 焦点在匿名外部输入框（对话框等）：Enter 不得被浮层拿去跳匹配。"""
    app_calls: list = []
    d, _ = _dispatcher(object(), app_calls, doc_search_open=True)
    d.handle(evt("enter"))
    assert "doc_search_next" not in app_calls
    app_calls.clear()
    d.handle(evt("escape"))
    assert "doc_search_close" not in app_calls


def test_global_search_domain_enter_and_escape():
    for token in (DOMAIN_GLOBAL_SEARCH, DOMAIN_GLOBAL_REPLACE):
        app_calls: list = []
        d, calls = _dispatcher(token, app_calls)
        d.handle(evt("enter"))
        assert app_calls == ["search_next"], token
        app_calls.clear()
        d.handle(evt("enter", shift=True))
        assert app_calls == ["search_prev"], token
        app_calls.clear()
        d.handle(evt("escape"))
        assert app_calls == ["return_to_editor"], token
        # 输入框内的文本编辑键仍归原生输入框（不碰文档）
        app_calls.clear()
        d.handle(evt("a", ctrl=True))
        assert app_calls == []
        assert not any("select_all" in str(c) for c in calls)


def test_global_search_domain_keeps_global_shortcuts():
    """搜索框持焦时窗口级快捷键（Ctrl+N 同步 / Ctrl+S 经 run_task）照常生效。"""
    app_calls: list = []
    d, _ = _dispatcher(DOMAIN_GLOBAL_SEARCH, app_calls)
    d.handle(evt("n", ctrl=True))
    assert app_calls == ["new"]
    d.handle(evt("s", ctrl=True))
    # save 走 page.run_task(cb["save"])，FakePage 仅记录不执行
    page = d._page_ref.current
    assert any(fn == d._app_callbacks["save"] for fn, _ in page.tasks)


def test_sidebar_filter_and_rename_domains_do_not_navigate_matches():
    """过滤框 / 重命名框不是搜索框：Enter 不跳匹配。"""
    for token in (DOMAIN_SIDEBAR_FILTER, DOMAIN_FILE_RENAME, DOMAIN_GIT_COMMIT):
        app_calls: list = []
        d, _ = _dispatcher(token, app_calls)
        d.handle(evt("enter"))
        assert "search_next" not in app_calls, token
        assert "doc_search_next" not in app_calls, token


def test_editor_domain_escape_closes_doc_search_overlay():
    """浮层开着、焦点已回到编辑区：Esc 先关浮层（VSCode 直觉）。"""
    app_calls: list = []
    d, _ = _dispatcher(None, app_calls, doc_search_open=True)
    d.handle(evt("escape"))
    assert app_calls == ["doc_search_close"]


def test_editor_domain_unaffected_when_no_foreign_token():
    """焦点在编辑区：文档编辑快捷键照常（Backspace 不被门控吞掉）。"""
    app_calls: list = []
    d, calls = _dispatcher(None, app_calls)
    d.handle(evt("a", ctrl=True))
    assert "select_all" in calls


# ---------------- 拆分左右：按键实时跟随焦点视口 ----------------


def test_active_actions_ref_resolves_current_pane_per_keystroke():
    """ActiveActionsRef 每次读取现查焦点视口：切到右视口后不等重渲染即生效。"""
    left_calls: list = []
    right_calls: list = []
    left = FakeRef(make_actions(left_calls, cursor_li=None))
    right = FakeRef(make_actions(right_calls, cursor_li=None))
    focus = {"pane": 0}

    def resolve():
        return right if focus["pane"] == 1 else left

    d = KeyDispatcher(
        shortcut_mgr=ShortcutManager({}, lambda k, v: None),
        actions_ref=ActiveActionsRef(resolve),
        clipboard_ref=FakeRef(None),
        page_ref=FakeRef(FakePage()),
        paste_old_draft=FakeRef(""),
        app_callbacks={},
        native_input_ref=FakeRef(None),
    )
    d.handle(evt("a", ctrl=True))
    assert "select_all" in left_calls and "select_all" not in right_calls

    focus["pane"] = 1  # 点击右视口：active_pane_ref 已更新，App 尚未重渲染
    d.handle(evt("a", ctrl=True))
    assert "select_all" in right_calls
    assert left_calls.count("select_all") == 1


def test_active_actions_ref_handles_missing_nav():
    """焦点视口还没有 nav（启动早期 / 无编辑器）时返回 None，不抛异常。"""
    assert ActiveActionsRef(lambda: None).current is None
    assert ActiveActionsRef(lambda: FakeRef(None)).current is None


# ---------------- 编辑器：外部输入框持焦时不抢焦点 ----------------


class _Field:
    def __init__(self):
        self.focus_calls = 0

    async def focus(self):
        self.focus_calls += 1


def _focus_ctx(token):
    field = _Field()
    ctx = types.SimpleNamespace(
        cursor_li=0,
        cursor_field_ref=FakeRef(field),
        line_heights_ref=FakeRef({0: 20.0}),  # 行已构建 → 不进入延迟重试
        ensure_visible=lambda li, **kw: None,
        math_field_ref=FakeRef(None),
        math_focus_li=None,
        native_input_ref=FakeRef(token),
    )
    return ctx, field


def test_programmatic_cursor_move_does_not_steal_focus_from_search_box():
    """文档搜索框持焦时，光标移动（Enter 跳下一个匹配）不把焦点抢回编辑器。"""
    ctx, field = _focus_ctx(DOMAIN_DOC_SEARCH)
    asyncio.run(build_focus(ctx)["focus_cursor_field"]())
    assert field.focus_calls == 0


def test_editor_focuses_normally_when_no_foreign_input():
    ctx, field = _focus_ctx(None)
    asyncio.run(build_focus(ctx)["focus_cursor_field"]())
    assert field.focus_calls == 1


def test_editor_focuses_normally_without_foreign_ref():
    """独立使用的编辑器（native_input_ref=None）不受影响。"""
    ctx, field = _focus_ctx(None)
    ctx.native_input_ref = None
    asyncio.run(build_focus(ctx)["focus_cursor_field"]())
    assert field.focus_calls == 1


def test_tap_line_releases_foreign_focus_before_refocusing():
    """点击编辑区：先释放外部输入焦点域（清 token + 失焦），再走定位 / 聚焦。"""
    from tests.test_cursor_tap_routing import _make_ctx

    calls: list = []
    ref = FakeRef(DOMAIN_DOC_SEARCH)
    ctx = _make_ctx(calls, native_input_ref=ref)
    build_cursor(ctx)["on_tap_line"](1, 2)
    assert ref.current is None
    assert ("set_focus_seq", 1) in calls


def test_click_below_content_releases_foreign_focus():
    from tests.test_cursor_tap_routing import _make_ctx

    calls: list = []
    ref = FakeRef(DOMAIN_GLOBAL_SEARCH)
    ctx = _make_ctx(calls, native_input_ref=ref)
    e = types.SimpleNamespace(local_position=types.SimpleNamespace(y=400.0))
    build_cursor(ctx)["on_tap_doc_end"](e)
    assert ref.current is None


# ---------------- 端到端（真实 App 渲染树）----------------



_E2E_SETTINGS = Path(__file__).resolve().parent / ".focus-domain-sandbox" / "settings.json"


@pytest.fixture
def app_harness(monkeypatch: pytest.MonkeyPatch):
    _E2E_SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    _E2E_SETTINGS.write_text(
        json.dumps({"sample_shown": False, "sidebar_open": False}), encoding="utf-8"
    )
    monkeypatch.setattr(cs_settings, "SETTINGS_PATH", str(_E2E_SETTINGS))
    monkeypatch.setattr(app_module, "SAMPLE_MD", "alpha beta alpha\nsecond alpha")
    h = RenderHarness()
    h.render(App)
    try:
        yield h
    finally:
        h.dispose()


def _app_ctx(h: RenderHarness):
    handler = h.page.on_keyboard_event
    return next(
        c.cell_contents
        for c in handler.__closure__
        if type(c.cell_contents).__name__ == "AppContext"
    )


def _field(h: RenderHarness, hint: str):
    return next(
        n for n in walk(h.tree) if isinstance(n, ft.TextField) and n.hint_text == hint
    )


def _overlay(h: RenderHarness):
    from tests._flet_internals import Component

    return next(
        n
        for n in walk(h.tree)
        if isinstance(n, Component) and n.fn.__name__ == "FloatingSearch"
    )


def _fire_focus(field, h: RenderHarness) -> None:
    """在页面上下文里触发输入框 on_focus（模拟 Flutter 把焦点交给它）。"""
    h.interact(field.on_focus, types.SimpleNamespace(control=field))


def test_e2e_doc_search_focus_domain_roundtrip(app_harness: RenderHarness):
    """Ctrl+F → 搜索框持焦 → Enter 跳匹配（焦点不丢）→ 点编辑区收回焦点域。"""
    h = app_harness
    ctx = _app_ctx(h)
    press(h, "F", ctrl=True)
    assert _overlay(h).kwargs["open"] is True

    search_field = _field(h, "搜索当前文档…")
    _fire_focus(search_field, h)
    assert ctx.native_input_ref.current == DOMAIN_DOC_SEARCH

    # 搜索框里输入查询词 → 有匹配
    h.interact(_overlay(h).kwargs["set_query"], "alpha")
    assert _overlay(h).kwargs["total"] == 3

    # Enter 跳到下一个匹配：光标移动，但焦点域仍属于搜索框（不被编辑器抢焦点）
    press(h, "enter")
    assert ctx.native_input_ref.current == DOMAIN_DOC_SEARCH
    # 文档内容未被改动（Enter 没有落成换行）
    assert [ln.raw for ln in ctx.document.lines] == ["alpha beta alpha", "second alpha"]

    # 命令式把焦点交还编辑器（focus_document：点击搜索结果 / 搜索框 Esc 走这里）：
    # 先收回外部焦点域，再把焦点给编辑器
    nav = ctx.get_active_nav().current
    h.interact(lambda: asyncio.run(nav.focus_document()))
    assert ctx.native_input_ref.current is None


def test_e2e_doc_search_close_releases_foreign_focus(app_harness: RenderHarness):
    """Esc 关闭浮层：显式释放外部输入焦点域（不能只靠 on_blur）。"""
    h = app_harness
    ctx = _app_ctx(h)
    press(h, "F", ctrl=True)
    _fire_focus(_field(h, "搜索当前文档…"), h)
    assert ctx.native_input_ref.current == DOMAIN_DOC_SEARCH

    press(h, "escape")
    assert _overlay(h).kwargs["open"] is False
    assert ctx.native_input_ref.current is None


def test_e2e_global_search_box_uses_named_domain(app_harness: RenderHarness):
    """侧边栏全局搜索框聚焦 → 具名域 global_search（与文档搜索区分开）。"""
    h = app_harness
    ctx = _app_ctx(h)
    press(h, "F", ctrl=True, shift=True)
    field = _field(h, "在文件夹中查找…")
    _fire_focus(field, h)
    assert ctx.native_input_ref.current == DOMAIN_GLOBAL_SEARCH


def test_e2e_editor_focus_releases_stale_domain(app_harness: RenderHarness):
    """编辑器真的拿到焦点（on_editor_focus）→ 残留的外部域 token 被清掉。"""
    h = app_harness
    ctx = _app_ctx(h)
    press(h, "F", ctrl=True)
    _fire_focus(_field(h, "搜索当前文档…"), h)
    assert ctx.native_input_ref.current == DOMAIN_DOC_SEARCH

    h.interact(ctx.on_editor_focus)
    assert ctx.native_input_ref.current is None


def test_e2e_sidebar_search_box_enter_navigates_matches(app_harness: RenderHarness):
    """侧边栏搜索框内 Enter → 下一个匹配（焦点留在搜索框，不抢回编辑器）。"""
    h = app_harness
    ctx = _app_ctx(h)
    press(h, "F", ctrl=True, shift=True)  # 展开侧边栏搜索面板
    # 切到「当前文档」搜索模式（该模式才有逐条匹配导航）
    h.interact(ctx.update_setting, "search_folder", False)
    field = _field(h, "在当前文档中查找…")
    _fire_focus(field, h)
    assert ctx.native_input_ref.current == DOMAIN_GLOBAL_SEARCH

    # 输入查询词（走输入框 on_change）
    h.interact(field.on_change, types.SimpleNamespace(control=types.SimpleNamespace(value="alpha")))
    bridge = ctx.sidebar_search_ref.current
    assert callable(bridge.get("next")) and callable(bridge.get("prev"))

    nav = ctx.get_active_nav().current
    before = nav.cursor_ref.current.base
    press(h, "enter")
    assert nav.cursor_ref.current.base != before
    # 焦点域仍在搜索框：连续 Enter 可以继续逐条跳
    assert ctx.native_input_ref.current == DOMAIN_GLOBAL_SEARCH


def test_e2e_outline_click_takes_focus_back_to_editor(app_harness: RenderHarness):
    """点击大纲条目：跳转后把键盘焦点交还编辑器（不再被搜索框「扣住」）。"""
    from tests._flet_internals import Component

    h = app_harness
    ctx = _app_ctx(h)
    press(h, "F", ctrl=True, shift=True)  # 侧边栏搜索面板
    _fire_focus(_field(h, "在文件夹中查找…"), h)
    assert ctx.native_input_ref.current == DOMAIN_GLOBAL_SEARCH

    outline = next(
        n
        for n in walk(h.tree)
        if isinstance(n, Component) and n.fn.__name__ == "OutlinePanel"
    )
    jump = outline.kwargs["on_jump_to_line"]
    h.interact(jump, 1, None)
    assert ctx.native_input_ref.current is None
