"""事件派发护栏：阻断「失效控件 ID」触发的全树扫描风暴。

为什么需要它
------------
flet 的 `Session.__resolve_event_control` 快路径是「`__index` 命中 **且** 控件仍挂载」；
一旦未命中，就退化为 `__find_live_control` —— **O(整棵控件树)** 的递归扫描，并且
**结果不写任何缓存**。于是同一个失效 ID 的每一个事件都会把整棵树重扫一遍。

两次真实冻结（`logs/crash-20261213-171034-freeze.log` 9.5s、
`logs/crash-20261220-202916-freeze.log` 5.1s）主线程都卡在
`__find_live_control` 的递归里（栈底停在 `dataclasses.is_dataclass` /
`value_types.__get__`）。后者发生在**拖选**过程中：每一下 `pan_update` 都会触发
重渲染与补丁，而失效 ID 的事件会持续上报，扫描一遍遍重来，量级轻松凑到数秒。

做法
----
护栏替掉解析入口，只在**语义完全等价**的前提下抄近路：

1. **索引缺失即卸载**：flet 的 `__index`（WeakValueDictionary）在每次
   `patch_control` 后收录所有挂载控件；控件还在树上时必然有强引用留在索引里。
   因此 `control_id not in index` ⇒ 该 ID 当前不在树上，原实现扫完整棵树也是
   返回 `None` —— 直接返回 `None`，**一次树都不用扫**。
2. **正向身份缓存**：控件还在索引里但挂载链断掉时（`control.page` 抛错），
   原实现走全树扫描把它找回。找回结果按「索引里仍是同一个对象」缓存：
   `cached is index.get(id)` 时直接返回，不再重复扫描；一旦补丁把该 ID 换成新
   实例（flet 协调会迁移 `_i`，同一 ID 可以重新绑定），身份比较失败，自然回落到
   原实现。这样既不会拦到重新挂载的控件，也不会让同一个 stale 控件的连环事件
   把整棵树扫到天荒地老。
3. **慢解析留痕**：真正走到原实现且耗时超过 `SLOW_RESOLVE_MS` 时记 WARNING
   （control_id + 耗时），下次再有冻结现场能从日志直接定位是哪类事件控件。
4. **降级**：flet 私有 API 改名、拿不到 `_Session__index` 时退回旧的「负缓存 +
   补丁清空」逻辑，保证护栏不会因为框架漂移把应用带走。

对外接口：
- install(page) -> bool   给该 page 的 session 装护栏（幂等；装不上返回 False）
- stats(page) -> dict     取计数器（诊断 / 测试用）
"""

from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

# 缓存容量上界：失效 ID / 解析结果只会随会话单调新增，长会话下仍需封顶。
# 超出后按 FIFO 淘汰最旧条目 —— 被淘汰的最多退化回「再解析一次」，不会出错。
_CACHE_MAX = 4096

# 私有属性 / 方法名（Python 名字改写）。flet 升级改名时 install() 会优雅降级。
_RESOLVE = "_Session__resolve_event_control"
_INDEX = "_Session__index"

# 单次控件解析超过该耗时即告警：正常路径是 O(1) 索引命中（微秒级），
# 只有退化到 O(整棵控件树) 的 __find_live_control 递归才会到这里。
SLOW_RESOLVE_MS = 200.0


class _GuardState:
    """单个 session 的护栏状态。挂在 session 实例上，不做模块级全局缓存。"""

    __slots__ = ("calls", "hits", "live", "missing", "mode", "scan_ms", "slow")

    def __init__(self, mode: str) -> None:
        self.mode = mode              # "index"（索引缺失短路 + 正向缓存）/ "cache"（降级负缓存）
        self.missing: dict[int, None] = {}
        self.live: dict[int, Any] = {}
        self.calls = 0                # 解析入口被调用总数
        self.hits = 0                 # 被护栏短路（省掉原实现调用）的次数
        self.scan_ms = 0.0            # 真正走原实现（含全树扫描）累计耗时
        self.slow = 0                 # 走原实现且耗时超过阈值的次数（扫描风暴信号）

    def remember_missing(self, control_id: int) -> None:
        self.missing[control_id] = None
        if len(self.missing) > _CACHE_MAX:
            self.missing.pop(next(iter(self.missing)))

    def remember_live(self, control_id: int, control: Any) -> None:
        self.live[control_id] = control
        if len(self.live) > _CACHE_MAX:
            self.live.pop(next(iter(self.live)))

    def clear_missing(self) -> None:
        self.missing.clear()


def install(page: Any) -> bool:
    """给 `page.session` 的事件解析装护栏。

    幂等：同一 session 只装一次。flet 私有 API 形态不符时**不抛异常**、返回 False
    —— 护栏是性能优化，绝不能因为框架版本漂移而把应用带走。
    """
    session = getattr(page, "session", None)
    if session is None:
        return False
    if getattr(session, "_cs_event_guard", None) is not None:
        return True

    orig_resolve = getattr(session, _RESOLVE, None)
    if orig_resolve is None:
        logger.debug("flet Session 私有 API 形态不符，事件护栏未安装")
        return False

    index = getattr(session, _INDEX, None)
    if index is None:
        # 索引不可用：降级模式还需要在补丁入口清空负缓存
        orig_patch = getattr(session, "patch_control", None)
        orig_page_patch = getattr(session, "get_page_patch", None)
        if orig_patch is None or orig_page_patch is None:
            logger.debug("flet Session 私有 API 形态不符，事件护栏未安装")
            return False
        state = _GuardState("cache")
    else:
        state = _GuardState("index")

    def _resolve_slow(control_id: int) -> Any:
        """走 flet 原实现（必要时全树扫描），记录耗时并在成功时缓存结果。"""
        started = time.perf_counter()
        control = orig_resolve(control_id)
        elapsed_ms = (time.perf_counter() - started) * 1000
        state.scan_ms += elapsed_ms
        if control is not None:
            state.remember_live(control_id, control)
        else:
            state.live.pop(control_id, None)
        if elapsed_ms >= SLOW_RESOLVE_MS:
            state.slow += 1
            logger.warning(
                "事件控件解析慢：control_id=%s 耗时=%.0fms（走了全树扫描回退路径）",
                control_id, elapsed_ms,
            )
        return control

    def _resolve(control_id: int) -> Any:
        state.calls += 1
        if index is not None:
            # 1) 正向缓存：索引里仍是上次验证过的同一对象 → 直接返回
            cached = state.live.get(control_id)
            if cached is not None:
                indexed = index.get(control_id)
                if indexed is cached:
                    state.hits += 1
                    return cached
                state.live.pop(control_id, None)
            # 2) 不在索引 = 已卸载 / 从未挂载：原实现也会扫完整棵树返回 None
            if index.get(control_id) is None:
                state.hits += 1
                return None
            # 3) 索引里有候选：交原实现（挂载则秒回，否则扫树找回并缓存）
            return _resolve_slow(control_id)

        # 降级模式：负缓存，树变（patch）时清空
        if control_id in state.missing:
            state.hits += 1
            return None
        control = _resolve_slow(control_id)
        if control is None:
            state.remember_missing(control_id)
        return control

    try:
        setattr(session, _RESOLVE, _resolve)
        if index is None:
            def _patch_control(*args: Any, **kwargs: Any) -> Any:
                # 树即将变化 → 已有的「不在树上」结论全部作废
                state.clear_missing()
                return orig_patch(*args, **kwargs)

            def _get_page_patch(*args: Any, **kwargs: Any) -> Any:
                state.clear_missing()
                return orig_page_patch(*args, **kwargs)

            session.patch_control = _patch_control
            session.get_page_patch = _get_page_patch
        session._cs_event_guard = state
    except Exception:
        logger.debug("事件护栏安装失败", exc_info=True)
        return False

    logger.debug("事件护栏已安装（模式=%s，缓存容量 %d）", state.mode, _CACHE_MAX)
    return True


def stats(page: Any) -> dict[str, Any]:
    """取该 page 的护栏计数器（未安装则返回全 0）。"""
    session = getattr(page, "session", None)
    state = getattr(session, "_cs_event_guard", None) if session is not None else None
    if state is None:
        return {
            "installed": False, "mode": None, "calls": 0, "hits": 0,
            "scan_ms": 0.0, "slow": 0, "cached": 0,
        }
    return {
        "installed": True,
        "mode": state.mode,
        "calls": state.calls,
        "hits": state.hits,
        "scan_ms": state.scan_ms,
        "slow": state.slow,
        "cached": len(state.missing) + len(state.live),
    }
