"""事件派发护栏：阻断失效控件 ID 的全树扫描风暴。

保护两次冻结修复：`logs/crash-20261213-171034-freeze.log`（9.5s）与
`logs/crash-20261220-202916-freeze.log`（拖选期间 5.1s），主线程都卡在
`Session.__find_live_control` 的 O(整棵树) 递归扫描里。

断言落在行为上：
- 失效 ID（不在 session 索引里）一次扫描都不做，直接返回 None；
- 索引里有控件时解析结果与原实现一致；连续同 ID 命中正向身份缓存；
- 同一 ID 在补丁里重新绑定（flet 协调迁移 `_i`）后不会被缓存拦住；
- 解析退化到全树扫描且耗时超阈值时留 WARNING 证据；
- 拿不到 `_Session__index` 时退回「负缓存 + 补丁清空」并照常工作；
- 安装幂等、装不上时优雅降级（flet 私有 API 漂移不能把应用带走）。
"""

from __future__ import annotations

import logging
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.app import App
from cs_markdown_editor.utils import event_guard
from tests.harness import RenderHarness

_SANDBOX = Path(__file__).resolve().parent / ".boot-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)

# 一个绝不可能存在于树上的控件 ID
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


def _fake_session(orig_resolve, index=None, with_patch=False, patch_cb=None):
    session = types.SimpleNamespace()
    setattr(session, "_Session__resolve_event_control", orig_resolve)
    if index is not None:
        setattr(session, "_Session__index", index)
    if with_patch:
        session.patch_control = patch_cb or (lambda *a, **k: None)
        session.get_page_patch = lambda *a, **k: None
    page = types.SimpleNamespace(session=session)
    assert event_guard.install(page) is True
    return session, page


# ---------------- 真实 App 集成 ----------------


def test_guard_installed_in_index_mode_on_real_app(guarded):
    assert event_guard.stats(guarded.page)["mode"] == "index"


def test_stale_id_never_scans_tree(guarded):
    """失效 ID（不在索引里）→ 直接 None，不触发任何全树扫描。"""
    resolve = _resolve(guarded)
    for _ in range(10):
        assert resolve(_STALE_ID) is None

    st = event_guard.stats(guarded.page)
    assert st["calls"] == 10
    assert st["hits"] == 10          # 全部被索引缺失短路
    assert st["scan_ms"] == 0.0      # 一次原实现（含全树扫描）都没走
    assert st["slow"] == 0


def test_real_control_resolves_and_repeat_hits_positive_cache(guarded):
    """真实控件解析结果不变；再次解析走正向缓存（不再调原实现）。"""
    idx = guarded.session._Session__index
    real_id = next(iter(idx))
    real_ctrl = idx[real_id]
    resolve = _resolve(guarded)

    assert resolve(real_id) is real_ctrl
    first_scan_ms = event_guard.stats(guarded.page)["scan_ms"]
    hits_before = event_guard.stats(guarded.page)["hits"]

    assert resolve(real_id) is real_ctrl
    st = event_guard.stats(guarded.page)
    assert st["hits"] == hits_before + 1   # 第二次被正向身份缓存短路
    assert st["scan_ms"] == first_scan_ms  # 没有再次进入原实现


def test_rebound_id_is_not_blocked(guarded):
    """同一 ID 被补丁重新绑定（索引重新收录）后，护栏不得拦住它。"""
    idx = guarded.session._Session__index
    real_id = next(iter(idx))
    real_ctrl = idx[real_id]
    resolve = _resolve(guarded)

    # 模拟短暂不在索引里（已卸载）
    idx.pop(real_id, None)
    assert resolve(real_id) is None
    # 同 ID 重新出现在索引里（flet 协调迁移 _i 的重新挂载）
    idx[real_id] = real_ctrl
    assert resolve(real_id) is real_ctrl


# ---------------- 确定性假 session ----------------


def test_index_miss_short_circuits_without_calling_original():
    calls = []

    def orig(cid):
        calls.append(cid)
        return None

    session, page = _fake_session(orig, index={})
    assert session._Session__resolve_event_control(_STALE_ID) is None
    assert calls == []   # 根本没调原实现（原实现会扫整棵树）
    st = event_guard.stats(page)
    assert st["hits"] == 1 and st["calls"] == 1


def test_positive_cache_skips_original_and_revalidates_identity():
    ctrl = object()
    idx = {7: ctrl}
    calls = []

    def orig(cid):
        calls.append(cid)
        return idx.get(cid)

    session, page = _fake_session(orig, index=idx)
    assert session._Session__resolve_event_control(7) is ctrl
    assert calls == [7]
    # 第二次同 ID：缓存命中，不再调原实现
    assert session._Session__resolve_event_control(7) is ctrl
    assert calls == [7]
    # 索引换成新对象（同 ID 重新绑定）：缓存失效 → 回原实现
    new_ctrl = object()
    idx[7] = new_ctrl
    assert session._Session__resolve_event_control(7) is new_ctrl
    assert calls == [7, 7]


def test_slow_resolve_logs_warning(monkeypatch, caplog):
    """退化到全树扫描且耗时超阈值 → WARNING 留痕（下次冻结可追）。"""
    import time as _time

    monkeypatch.setattr(event_guard, "SLOW_RESOLVE_MS", 1.0)

    def orig(cid):
        _time.sleep(0.01)
        return None

    session, page = _fake_session(orig, index={7: object()})
    with caplog.at_level(logging.WARNING, logger="cs_markdown_editor.utils.event_guard"):
        session._Session__resolve_event_control(7) is None
    assert event_guard.stats(page)["slow"] == 1
    assert any("事件控件解析慢" in r.getMessage() for r in caplog.records)


def test_degrade_mode_without_index_uses_negative_cache():
    """拿不到 _Session__index → 降级负缓存；补丁后清空。"""
    calls = []

    def orig(cid):
        calls.append(cid)
        return None

    session, page = _fake_session(orig, index=None, with_patch=True)
    assert event_guard.stats(page)["mode"] == "cache"
    resolve = session._Session__resolve_event_control
    assert resolve(_STALE_ID) is None
    assert resolve(_STALE_ID) is None
    assert calls == [_STALE_ID]        # 第二次走负缓存
    session.patch_control(None)        # 树变化 → 清空负缓存
    assert resolve(_STALE_ID) is None
    assert calls == [_STALE_ID, _STALE_ID]


def test_cache_is_bounded():
    """缓存必须有容量上界（长会话下失效 ID 单调新增）。"""
    session, page = _fake_session(lambda cid: None, index={})
    resolve = session._Session__resolve_event_control
    for cid in range(_STALE_ID, _STALE_ID + event_guard._CACHE_MAX + 50):
        resolve(cid)
    assert event_guard.stats(page)["cached"] <= event_guard._CACHE_MAX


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


def test_guard_installed_in_bootstrap():
    """启动流程必须真的装上护栏（护栏装在 main() 里，结构上钉死）。"""
    src = (
        Path(__file__).resolve().parents[1] / "src" / "cs_markdown_editor" / "bootstrap.py"
    ).read_text(encoding="utf-8")
    assert "event_guard.install(page)" in src