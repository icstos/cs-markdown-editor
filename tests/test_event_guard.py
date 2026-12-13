"""事件派发护栏：失效控件 ID 的负缓存（阻断全树扫描风暴）。

这些测试保护的是 2026-12-13 的 9.5s 界面冻结修复（现场文件
`logs/crash-20261213-171034-freeze.log`，主线程卡在
`Session.__find_live_control` 的 O(整棵树) 递归扫描上）。

断言落在行为上：
- 失效 ID 第二次起不再扫树（负缓存生效）；
- 树变化后负缓存必须清空（否则会拦住真正新挂载的控件 —— 这是护栏唯一可能
  引入的回归，必须钉死）；
- 真实控件的事件解析不受影响；
- 安装幂等、装不上时优雅降级（flet 私有 API 漂移不能把应用带走）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.app import App
from cs_markdown_editor.utils import event_guard
from tests._flet_internals import _context_page
from tests.harness import RenderHarness

_SANDBOX = Path(__file__).resolve().parent / ".boot-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)

# 一个绝不可能存在于树上的控件 ID（ControlId 单调分配，从不复用）
_STALE_ID = 10**9


@pytest.fixture
def guarded(monkeypatch):
    """渲染真实 App 并装上护栏。"""
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SANDBOX / "settings-guard.json"))
    h = RenderHarness()
    h.render(App)
    assert event_guard.install(h.page) is True
    try:
        yield h
    finally:
        h.dispose()


def _resolve(h):
    return h.session._Session__resolve_event_control


def test_stale_id_scanned_once_then_cached(guarded):
    """失效 ID 第一次扫树，之后全部走负缓存。"""
    resolve = _resolve(guarded)
    for _ in range(10):
        assert resolve(_STALE_ID) is None

    st = event_guard.stats(guarded.page)
    assert st["installed"] is True
    assert st["calls"] == 10
    # 第 1 次真扫树，后 9 次命中负缓存
    assert st["hits"] == 9
    assert st["cached"] == 1


def test_negative_cache_cleared_on_tree_change(guarded):
    """树变化后负缓存必须作废 —— 否则会拦住真正新挂载的控件。"""
    resolve = _resolve(guarded)
    resolve(_STALE_ID)
    assert event_guard.stats(guarded.page)["cached"] == 1

    guarded.session.patch_control(guarded.page)
    assert event_guard.stats(guarded.page)["cached"] == 0


def test_page_patch_also_clears_cache(guarded):
    """get_page_patch 同样会改树（注册客户端时全量挂载），也必须作废缓存。"""
    resolve = _resolve(guarded)
    resolve(_STALE_ID)
    assert event_guard.stats(guarded.page)["cached"] == 1

    # get_page_patch 内部要读 ft.context.page，必须在页面上下文内调用
    token = _context_page.set(guarded.page)
    try:
        guarded.session.get_page_patch()
    finally:
        _context_page.reset(token)
    assert event_guard.stats(guarded.page)["cached"] == 0


def test_real_control_never_blocked(guarded):
    """真实控件的事件解析不受护栏影响。"""
    idx = guarded.session._Session__index
    real_id = next(iter(idx))
    real_ctrl = idx[real_id]

    assert _resolve(guarded)(real_id) is real_ctrl


def test_install_is_idempotent(guarded):
    """重复安装返回 True，且不叠加包装层。"""
    resolve_before = _resolve(guarded)
    assert event_guard.install(guarded.page) is True
    assert _resolve(guarded) is resolve_before


def test_install_degrades_gracefully_without_session():
    """没有 session 的对象上装护栏必须返回 False 而不是抛异常。"""

    class _NoSession:
        pass

    assert event_guard.install(_NoSession()) is False
    assert event_guard.stats(_NoSession())["installed"] is False


def test_negative_cache_is_bounded(guarded):
    """负缓存必须有容量上界（长会话下失效 ID 单调新增）。"""
    resolve = _resolve(guarded)
    # 每个 ID 都要真扫一次树才能进缓存，故只灌到刚好越过上界
    for cid in range(_STALE_ID, _STALE_ID + event_guard._MISSING_MAX + 50):
        resolve(cid)

    st = event_guard.stats(guarded.page)
    assert st["cached"] <= event_guard._MISSING_MAX


def test_guard_installed_in_bootstrap():
    """启动流程必须真的装上护栏（护栏装在 main() 里，结构上钉死）。

    这是本组测试里唯一的源码级断言：install 调用在 `bootstrap.main()` 的
    事件循环内，无法用夹具驱动（夹具自己就绕过了 main()），只能查源码。
    """
    src = (
        Path(__file__).resolve().parents[1] / "src" / "cs_markdown_editor" / "bootstrap.py"
    ).read_text(encoding="utf-8")
    assert "event_guard.install(page)" in src
