"""事件派发护栏：给「失效控件 ID」加负缓存，阻断全树扫描风暴。

为什么需要它
------------
flet 的 `Session.__resolve_event_control` 快路径是「`__index` 命中 **且** 控件仍挂载」；
一旦未命中（控件已被卸载、而客户端仍按旧 ID 上报），就退化为
`__find_live_control` —— **O(整棵控件树)** 的递归扫描，并且**失败结果不写任何
缓存**。于是同一个失效 ID 的每一个事件都会把整棵树重扫一遍。

实测（`.workbuddy/probe/stale_event_storm.py`，本项目真实 App 树 687 控件）：

- 单次全树扫描 15.7ms；`dispatch_event` 每个事件要解析**两次**控件
  （`__admit_event` 一次 + `__run_event` 一次）→ 单事件 ≈ 31ms；
- 连续 120 个失效事件 ≈ 3.9s 主线程阻塞。

`logs/crash-20261213-171034-freeze.log` 记录的 9.5s 冻结，主线程正是卡在
`__find_live_control` 的递归里（栈底停在 `dataclasses.is_dataclass`），量级与上面
的事件风暴吻合：≈300 个失效事件即可凑出 9.5s。

做法
----
给解析入口加**负缓存**：某个控件 ID 经全树扫描确认不在树上之后记下来；树未发生
变化期间，同 ID 的后续事件直接返回 `None`（与原实现的结果完全一致），不再重扫。

正确性依据：控件 ID 由全局计数器 `ControlId` 单调分配、**从不复用**，所以「扫描
失败」只可能是该 ID 的控件不在当前树上；而树只会在 `patch_control` /
`get_page_patch` 两个入口发生变化，这两个入口都会清空负缓存 —— 因此缓存不可能
拦住任何后来真正挂载的控件。

护栏只拦截「本来就要扫整棵树、且必然扫不到」的调用；命中路径与原实现逐字一致。

对外接口：
- install(page) -> bool   给该 page 的 session 装护栏（幂等；装不上返回 False）
- stats(page) -> dict     取计数器（诊断 / 测试用）
"""

from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

# 负缓存容量上界：失效 ID 只会单调新增（ID 从不复用），长会话下仍需封顶。
# 超出后按 FIFO 淘汰最旧条目 —— 被淘汰的 ID 最多退化回「再扫一次」，不会出错。
_MISSING_MAX = 4096

# 私有方法名（Python 名字改写）。flet 升级改名时 install() 会优雅降级。
_RESOLVE = "_Session__resolve_event_control"


class _GuardState:
    """单个 session 的护栏状态。挂在 session 实例上，不做模块级全局缓存。"""

    __slots__ = ("calls", "hits", "missing", "scan_ms")

    def __init__(self) -> None:
        self.missing: dict[int, None] = {}
        self.calls = 0          # 解析入口被调用总数
        self.hits = 0           # 被负缓存短路（省掉一次全树扫描）的次数
        self.scan_ms = 0.0      # 真正走原实现（含全树扫描）累计耗时

    def remember(self, control_id: int) -> None:
        self.missing[control_id] = None
        if len(self.missing) > _MISSING_MAX:
            # FIFO：dict 保持插入序，弹出最早写入的键
            self.missing.pop(next(iter(self.missing)))

    def clear(self) -> None:
        self.missing.clear()


def install(page: Any) -> bool:
    """给 `page.session` 的事件解析装负缓存护栏。

    幂等：同一 session 只装一次。flet 私有 API 形态不符时**不抛异常**、返回 False
    —— 护栏是性能优化，绝不能因为框架版本漂移而把应用带走。
    """
    session = getattr(page, "session", None)
    if session is None:
        return False
    if getattr(session, "_cs_event_guard", None) is not None:
        return True

    orig_resolve = getattr(session, _RESOLVE, None)
    orig_patch = getattr(session, "patch_control", None)
    orig_page_patch = getattr(session, "get_page_patch", None)
    if orig_resolve is None or orig_patch is None or orig_page_patch is None:
        logger.debug("flet Session 私有 API 形态不符，事件护栏未安装")
        return False

    state = _GuardState()

    def _resolve(control_id: int) -> Any:
        state.calls += 1
        if control_id in state.missing:
            # 树未变、该 ID 确认不在树上 → 与原实现同样返回 None，但不再扫整棵树
            state.hits += 1
            return None
        started = time.perf_counter()
        control = orig_resolve(control_id)
        state.scan_ms += (time.perf_counter() - started) * 1000
        if control is None:
            state.remember(control_id)
        return control

    def _patch_control(*args: Any, **kwargs: Any) -> Any:
        # 树即将变化 → 已有的「不在树上」结论全部作废
        state.clear()
        return orig_patch(*args, **kwargs)

    def _get_page_patch(*args: Any, **kwargs: Any) -> Any:
        state.clear()
        return orig_page_patch(*args, **kwargs)

    try:
        setattr(session, _RESOLVE, _resolve)
        session.patch_control = _patch_control
        session.get_page_patch = _get_page_patch
        session._cs_event_guard = state
    except Exception:
        logger.debug("事件护栏安装失败", exc_info=True)
        return False

    logger.debug("事件护栏已安装（负缓存容量 %d）", _MISSING_MAX)
    return True


def stats(page: Any) -> dict[str, Any]:
    """取该 page 的护栏计数器（未安装则返回全 0）。"""
    session = getattr(page, "session", None)
    state = getattr(session, "_cs_event_guard", None) if session is not None else None
    if state is None:
        return {"installed": False, "calls": 0, "hits": 0, "scan_ms": 0.0, "cached": 0}
    return {
        "installed": True,
        "calls": state.calls,
        "hits": state.hits,
        "scan_ms": state.scan_ms,
        "cached": len(state.missing),
    }
