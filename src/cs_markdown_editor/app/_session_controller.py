"""会话恢复控制器：关闭时记住会话（写快照），再次启动时恢复。

两个入口：

- `plan_startup_session(settings) -> StartupSession`：App 首次渲染的惰性初始化器。
  设置开启（`restore_session`）且 session.json 有效时：装载快照里的文件，算出初始
  tabs / 拆分布局 / 各组激活 / 滚动锚点；否则返回空 `StartupSession`（走既有默认启动）。
- `build_session_controller(ctx) -> dict`：窗口关闭 / 失焦 / 断连钩子调用
  `ctx.save_session()` 采集并落盘；关闭「记住会话」开关时 `ctx.clear_session()` 清快照。

设计要点：

- 快照口径全部在 `services/session.py`（纯函数 + 薄 IO）；本模块只做「运行时状态 ↔ 快照」搬运。
- 恢复出的标签同样走 `new_tab()` 工厂（`_tid` / `group` 齐备，标签栏与拖拽排序按身份定位）。
- 滚动位置经既有 `initial_scroll_line` 锚点机制下发：`StartupSession.scroll_anchors`
  就是 `split_scroll` state 的初始值（形如 `((会话号, 行号), ...)`）；恢复拆分态时
  右组初始会话号用 1 与左组（0）错开，避免两侧锚点撞号。
- `save_session` / `clear_session` 是稳定闭包：只读 ref 最新值（窗口钩子在首次渲染
  的 effect 里绑定，捕获的 ctx 是首帧快照，读 state 值会拿不到后续变化）。
"""

import logging
from dataclasses import dataclass
from typing import Any

from cs_markdown_editor.app._contracts import SessionEnv
from cs_markdown_editor.app._tab_helpers import new_tab
from cs_markdown_editor.services.session import (
    RestoredTab,
    build_snapshot,
    clear_snapshot,
    load_snapshot,
    restore_plan,
    save_snapshot,
)
from cs_markdown_editor.utils import diagnostics

log = logging.getLogger(__name__)

# 恢复后的初始会话号：左组恒 0，右组用 1 与左组错开。
# 滚动锚点按会话号配对（`app/_render.py::_anchor_line`），两组初始若同为 0，
# 右侧编辑器取锚点时会命中左侧那条（_anchor_line 返回首个匹配）。
STARTUP_SESSION_LEFT: int = 0
STARTUP_SESSION_RIGHT: int = 1


@dataclass(frozen=True)
class StartupSession:
    """启动会话恢复计划的展开结果（可直接灌进各 App state 的初始值）。

    空实例（`tabs=()`）= 无可恢复会话 → App 沿用既有默认初始文档（首启示例 / 空白）。
    """

    tabs: tuple[dict[str, Any], ...] = ()
    split_editor: bool = False
    active_pane: int = 0
    active_index_left: int = 0
    active_index_right: int = 0
    active_index: int = 0
    scroll_anchors: tuple[tuple[int, int], ...] | None = None
    right_session_seed: int = 0  # 右组会话计数初始值（恢复拆分态时为 1，见上）
    restored: bool = False


def _tab_fields(tab: RestoredTab, group: int) -> dict[str, Any]:
    """把恢复出的标签转成 `new_tab(**fields)` 的字段（group 显式传，不依赖缺省）。"""
    fields: dict[str, Any] = {
        "document": tab.document,
        "file_path": tab.path,
        "dirty": False,
        "group": group,
    }
    if tab.display_name:
        fields["display_name"] = tab.display_name
    return fields


def plan_startup_session(settings: dict[str, Any]) -> StartupSession:
    """启动时的会话恢复计划；无会话 / 设置关闭 / 文件全部失效 → 空 StartupSession。

    首次渲染执行一次（App 用 `ui.use_state(initializer)` 惰性调用）：读快照并同步装载
    文件。典型会话是几个文本文件（`load_document` 毫秒级）；读取失败逐项跳过，绝不让
    一份坏文件拖垮启动。任何意外异常也在外层兜底：记一笔后回退默认启动。
    """
    if not settings.get("restore_session", True):
        return StartupSession()
    try:
        return _plan_startup_session(settings)
    except Exception:
        log.warning("启动会话恢复失败，按默认启动（不影响使用）", exc_info=True)
        return StartupSession()


def _plan_startup_session(settings: dict[str, Any]) -> StartupSession:
    """`plan_startup_session` 的实现体（异常由外层兜底）。"""
    with diagnostics.timed("启动 · 恢复会话", slow_ms=500):
        snapshot = load_snapshot()
        plan = restore_plan(snapshot) if snapshot is not None else None
    if plan is None:
        if snapshot is not None:
            log.info("会话快照里没有可恢复的文件（已被移动或删除？），按默认启动")
        return StartupSession()

    tabs: list[dict[str, Any]] = [new_tab(**_tab_fields(t, 0)) for t in plan.left]
    tabs.extend(new_tab(**_tab_fields(t, 1)) for t in plan.right)
    left_count = len(plan.left)
    active_left = plan.active_left
    active_right = left_count + plan.active_right if plan.split else 0
    focus = active_right if (plan.split and plan.active_pane == 1) else active_left

    anchors: list[tuple[int, int]] = []
    if plan.scroll_left:
        anchors.append((STARTUP_SESSION_LEFT, plan.scroll_left))
    if plan.split and plan.scroll_right:
        anchors.append((STARTUP_SESSION_RIGHT, plan.scroll_right))

    log.info(
        "启动恢复会话：标签 %d（左 %d / 右 %d），split=%s，focus=%d，滚动锚点=%s",
        len(tabs), left_count, len(plan.right), plan.split, focus, anchors or None,
    )
    return StartupSession(
        tabs=tuple(tabs),
        split_editor=plan.split,
        active_pane=plan.active_pane,
        active_index_left=active_left,
        active_index_right=active_right,
        active_index=focus,
        scroll_anchors=tuple(anchors) if anchors else None,
        right_session_seed=STARTUP_SESSION_RIGHT if plan.split else 0,
        restored=True,
    )


def build_session_controller(ctx: SessionEnv):
    """构造会话快照控制器闭包组。

    返回 dict[str, Callable]：save_session / clear_session
    """

    def _latest_settings() -> dict[str, Any]:
        """读最新设置（settings_ref 每渲染同步；闭包不捕获首帧快照）。"""
        ref = ctx.settings_ref
        current = ref.current if ref is not None else None
        return current if isinstance(current, dict) else {}

    def _read_top_line(pane: int) -> int | None:
        """读视口顶部可见行号（pane 0=左/单编辑器，1=右）；取不到返回 None。"""
        nav = ctx.nav_ref_split.current if pane == 1 else ctx.nav_ref.current
        reader = getattr(nav, "get_top_line", None) if nav is not None else None
        if reader is None:
            return None
        try:
            return int(reader())
        except (AttributeError, RuntimeError, TypeError):
            return None

    def save_session() -> bool:
        """采集当前会话并落盘（窗口关闭 / 失焦 / 断连钩子调用；幂等、静默）。

        设置关闭时不写盘直接返回 False：关闭开关的那一刻已清除旧快照。
        """
        if not _latest_settings().get("restore_session", True):
            return False
        try:
            split = bool(ctx.split_editor_ref.current)
            snapshot = build_snapshot(
                tabs=list(ctx.tabs_ref.current or []),
                active_index_left=int(ctx.active_index_left_ref.current),
                active_index_right=int(ctx.active_index_right_ref.current),
                split=split,
                active_pane=int(ctx.active_pane_ref.current) if split else 0,
                scroll_left=_read_top_line(0),
                scroll_right=_read_top_line(1) if split else None,
            )
            ok = save_snapshot(snapshot)
            if ok:
                log.info(
                    "会话快照已写入：左 %d / 右 %d 个标签，split=%s，active_pane=%d",
                    len(snapshot["left"]["tabs"]), len(snapshot["right"]["tabs"]),
                    split, snapshot["active_pane"],
                )
            return ok
        except Exception:
            log.warning("会话快照采集 / 写入失败（不影响退出）", exc_info=True)
            return False

    def clear_session() -> None:
        """清除已保存的会话快照（关闭「记住会话」开关时调用）。"""
        clear_snapshot()
        log.info("已清除会话快照")

    return {"save_session": save_session, "clear_session": clear_session}