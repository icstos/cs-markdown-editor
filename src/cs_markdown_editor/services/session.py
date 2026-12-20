"""会话快照：关闭程序时记住「打开的文件夹、文件、布局与滚动位置」，下次启动恢复。

职责划分（本项目严格分层：纯逻辑可单测，App 层只做状态搬运）：

- 本模块（services，零 UI 依赖）：
  - 快照的数据口径与构造函数 `build_snapshot(...)`（纯函数：当前标签布局 → 快照 dict）
  - 读写 `load_snapshot()` / `save_snapshot()` / `clear_snapshot()`（薄 IO：原子写、失败静默）
  - 校验 `normalize(raw)`（版本 / 类型 / 范围规整）
  - 还原 `restore_plan(snapshot)`（快照 → 已装载文档的可装配初始布局）
- App 层（`app/_session_controller.py` + `app/__init__.py`）：
  - 关闭 / 失焦 / 断连时采集运行时状态调 `build_snapshot` 并落盘
  - 首次渲染时把 `restore_plan` 灌进初始 state（tabs / 拆分 / 激活 / 滚动锚点）

快照内容（version=1）::

    {
      "version": 1,
      "saved_at": "2026-12-20T11:41:54",
      "split": true,                 # 是否开启拆分编辑
      "active_pane": 1,              # 焦点视口（0=左 / 1=右）
      "left":  {"tabs": [...], "active": 0},   # 左组标签（单编辑器时即全部标签）
      "right": {"tabs": [...], "active": 0}    # 右组标签（仅拆分时非空）
    }

每条 tab 记录：``{"path": 绝对路径, "display_name": 标签覆盖名 | null, "scroll_top": 顶部可见行 | null}``。

设计口径：

- **文件夹**：由 `settings.workspace_folder` 持久化（打开文件夹即落盘），本快照不重复存。
- **滚动位置只记「视野中的文档」**：每组的**激活标签**记录其视口顶部可见行
  （`get_top_line()` 的行号口径，与拆分滚动锚点同源），非激活标签为 null。
  纯行号（非像素偏移）：重启后窗格宽度可能不同，软换行口径随宽度变化，像素偏移会落到别的行上。
- **未命名草稿（无 path）与对比标签（type="diff"）不进快照**：草稿内容由既有的
  退出备份 / 恢复面板兜底；对比视图是两个文件的派生视图，不属「打开的文件」。
- **失效条目跳过**：恢复时路径已不存在 / 非可编辑文本类型 / 读取失败 → 跳过该项，
  其余照常恢复；文档在磁盘上变短时，滚动行号按装载后的行数钳制。
"""

from __future__ import annotations

import datetime
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cs_markdown_editor.config.settings import session_path
from cs_markdown_editor.models.document import Document
from cs_markdown_editor.services.document_loader import load_document
from cs_markdown_editor.utils import text_formats

log = logging.getLogger(__name__)

# 快照结构版本：结构发生不兼容变化时 +1（旧版本快照直接忽略，按无会话启动）
SESSION_VERSION: int = 1

# 单条 tab 记录（快照 JSON 内的元素）
type TabRecord = dict[str, Any]


# ---------------------------------------------------------------------------
# 快照构造（纯函数）
# ---------------------------------------------------------------------------


def _coerce_scroll(value: Any) -> int | None:
    """滚动行号规整：仅正整数有效（0 / 非法值视为「未滚动」，记为 None）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value > 0 else None


def _collect_group(
    tabs: list[dict[str, Any]], group: int, active_index: int, scroll_top: int | None
) -> tuple[list[TabRecord], int]:
    """收集某一组（0=左 / 1=右）里可进快照的标签，返回 (记录列表, 激活位置)。

    - 只收有路径的普通编辑标签（对比标签 / 未命名草稿跳过）；
    - 只有该组当前激活标签携带 scroll_top（视野中文档的滚动位置）；
    - 激活标签被跳过时，激活位置回落到 0（首个可恢复标签）；组空则为 -1。
    """
    records: list[TabRecord] = []
    active_pos = -1
    seen: set[str] = set()
    for i, tab in enumerate(tabs):
        if int(tab.get("group", 0) or 0) != group:
            continue
        if tab.get("type") == "diff":
            continue
        path = tab.get("file_path")
        if not isinstance(path, str) or not path:
            continue
        if path in seen:
            continue  # 组内同路径重复（防御）：只记一次
        seen.add(path)
        is_active = i == active_index
        if is_active:
            active_pos = len(records)
        display_name = tab.get("display_name")
        records.append({
            "path": path,
            "display_name": display_name if isinstance(display_name, str) and display_name else None,
            "scroll_top": _coerce_scroll(scroll_top) if is_active else None,
        })
    if records and active_pos < 0:
        active_pos = 0
    return records, active_pos


def build_snapshot(
    tabs: list[dict[str, Any]],
    active_index_left: int,
    active_index_right: int,
    split: bool,
    active_pane: int,
    scroll_left: int | None = None,
    scroll_right: int | None = None,
    saved_at: str | None = None,
) -> dict[str, Any]:
    """由当前标签布局产出会话快照（纯函数）。

    Args:
        tabs: 当前 App 的标签列表（含 group / file_path / type 等字段）。
        active_index_left / active_index_right: 两组各自激活标签的全局索引。
        split: 是否开启拆分编辑（未拆分时右组不记录）。
        active_pane: 焦点视口（0=左 / 1=右；未拆分归一为 0）。
        scroll_left / scroll_right: 对应视口顶部可见行号（None = 未滚动 / 不可得）。
        saved_at: 快照时间戳文本（缺省取当前时间，测试可注入）。
    """
    left_records, active_left = _collect_group(tabs, 0, active_index_left, scroll_left)
    if split:
        right_records, active_right = _collect_group(
            tabs, 1, active_index_right, scroll_right
        )
    else:
        right_records, active_right = [], -1
    split_now = bool(split and right_records)
    return {
        "version": SESSION_VERSION,
        "saved_at": saved_at or datetime.datetime.now().isoformat(timespec="seconds"),
        "split": split_now,
        "active_pane": 1 if split_now and active_pane == 1 else 0,
        "left": {"tabs": left_records, "active": active_left},
        "right": {
            "tabs": right_records if split_now else [],
            "active": active_right if split_now else -1,
        },
    }


# ---------------------------------------------------------------------------
# 校验 / 规整
# ---------------------------------------------------------------------------


def _normalize_group(raw: Any) -> dict[str, Any] | None:
    """规整一组标签 {"tabs": [...], "active": int}；结构非法返回 None。"""
    if raw is None:
        return {"tabs": [], "active": -1}
    if not isinstance(raw, dict):
        return None
    tabs_raw = raw.get("tabs")
    if not isinstance(tabs_raw, list):
        return None
    records: list[TabRecord] = []
    seen: set[str] = set()
    for item in tabs_raw:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        if not isinstance(path, str) or not path.strip() or path in seen:
            continue
        seen.add(path)
        display_name = item.get("display_name")
        records.append({
            "path": path,
            "display_name": display_name if isinstance(display_name, str) and display_name else None,
            "scroll_top": _coerce_scroll(item.get("scroll_top")),
        })
    active_raw = raw.get("active")
    active = active_raw if (isinstance(active_raw, int) and not isinstance(active_raw, bool)) else 0
    active = min(max(active, 0), len(records) - 1) if records else -1
    return {"tabs": records, "active": active}


def normalize(raw: Any) -> dict[str, Any] | None:
    """校验并规整读到的会话 JSON；不合法（版本不符 / 结构错误 / 空快照）返回 None。"""
    if not isinstance(raw, dict) or raw.get("version") != SESSION_VERSION:
        return None
    left = _normalize_group(raw.get("left"))
    right = _normalize_group(raw.get("right"))
    if left is None or right is None:
        return None
    split = raw.get("split") is True
    if not split:
        right = {"tabs": [], "active": -1}
    if not left["tabs"] and not right["tabs"]:
        return None
    return {
        "version": SESSION_VERSION,
        "saved_at": str(raw.get("saved_at") or ""),
        "split": split,
        "active_pane": 1 if split and raw.get("active_pane") == 1 else 0,
        "left": left,
        "right": right,
    }


# ---------------------------------------------------------------------------
# 读写（薄 IO：失败静默，不影响主流程）
# ---------------------------------------------------------------------------


def load_snapshot(path: str | None = None) -> dict[str, Any] | None:
    """读取并规整会话快照；文件不存在 / 损坏 / 版本不符 → None。"""
    target = path or session_path()
    try:
        with open(target, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        log.warning("读取会话快照失败，按无会话启动 path=%s", target, exc_info=True)
        return None
    snapshot = normalize(raw)
    if snapshot is None:
        log.info("会话快照版本或结构不符，已忽略 path=%s", target)
    return snapshot


def save_snapshot(snapshot: dict[str, Any], path: str | None = None) -> bool:
    """原子写入会话快照（临时文件 → 替换）。失败返回 False（不阻塞退出）。"""
    target = path or session_path()
    tmp = target + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
        return True
    except OSError:
        log.warning("写入会话快照失败 path=%s", target, exc_info=True)
        return False


def clear_snapshot(path: str | None = None) -> None:
    """删除会话快照（文件不存在视为成功）。"""
    target = path or session_path()
    try:
        os.remove(target)
    except FileNotFoundError:
        return
    except OSError:
        log.debug("清除会话快照失败 path=%s", target, exc_info=True)


# ---------------------------------------------------------------------------
# 恢复计划（快照 → 初始标签布局）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RestoredTab:
    """恢复计划中的一枚标签（文档已从磁盘装载）。"""

    path: str
    display_name: str | None
    scroll_top: int | None  # 仅该组激活标签且 > 0 时非空（视口顶部可见行号）
    document: Document


@dataclass(frozen=True)
class RestorePlan:
    """快照还原出的初始布局：App 首次渲染据此灌入初始 state。"""

    left: tuple[RestoredTab, ...]
    right: tuple[RestoredTab, ...]
    active_left: int
    active_right: int
    active_pane: int
    split: bool
    scroll_left: int | None
    scroll_right: int | None


def _load_group(
    raw_group: Any, loader: Callable[[str], Document]
) -> tuple[list[RestoredTab], int]:
    """装载一组标签：跳过失效条目，映射激活位置，滚动行号按文档行数钳制。"""
    if not isinstance(raw_group, dict):
        return [], -1
    records = raw_group.get("tabs")
    if not isinstance(records, list):
        return [], -1
    active_raw = raw_group.get("active")
    active_index = active_raw if isinstance(active_raw, int) and not isinstance(active_raw, bool) else 0
    loaded: list[RestoredTab] = []
    active = -1
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            continue
        path = rec.get("path")
        if not isinstance(path, str) or not path:
            continue
        if not os.path.isfile(path) or not text_formats.is_supported_text_path(path):
            continue
        try:
            document = loader(path)
        except Exception:
            log.warning("会话恢复：读取失败，已跳过 path=%s", path, exc_info=True)
            continue
        scroll_top: int | None = None
        if idx == active_index:
            scroll = _coerce_scroll(rec.get("scroll_top"))
            if scroll is not None:
                last_line = max(0, len(document.lines) - 1)
                clamped = min(scroll, last_line)
                scroll_top = clamped if clamped > 0 else None
            active = len(loaded)
        display_name = rec.get("display_name")
        loaded.append(RestoredTab(
            path=path,
            display_name=display_name if isinstance(display_name, str) and display_name else None,
            scroll_top=scroll_top,
            document=document,
        ))
    if loaded and active < 0:
        active = 0
    return loaded, active


def _active_scroll(tabs: list[RestoredTab], active: int) -> int | None:
    """取出激活标签的滚动行号（无有效激活 → None）。"""
    if 0 <= active < len(tabs):
        return tabs[active].scroll_top
    return None


def restore_plan(
    snapshot: dict[str, Any] | None,
    loader: Callable[[str], Document] = load_document,
) -> RestorePlan | None:
    """把（已 normalize 的）快照还原成初始标签布局；没有任何可恢复标签返回 None。

    `loader` 可注入（测试用；默认 `services.document_loader.load_document`，
    与普通「打开文件」同一装载口径：.py/.txt 按纯文本、.md 按 Markdown）。
    """
    if snapshot is None:
        return None
    left, active_left = _load_group(snapshot.get("left"), loader)
    right, active_right = _load_group(snapshot.get("right"), loader)
    if not left and not right:
        return None
    if not left:
        # 左组全失效而右组仍有可恢复标签：整体收归左组（单编辑器），拆分不再成立
        left, active_left = right, active_right
        right, active_right = [], -1
    split = bool(snapshot.get("split")) and bool(right)
    if not split:
        right, active_right = [], -1
    active_pane = 1 if split and snapshot.get("active_pane") == 1 else 0
    return RestorePlan(
        left=tuple(left),
        right=tuple(right),
        active_left=active_left if active_left >= 0 else 0,
        active_right=active_right if (split and active_right >= 0) else 0,
        active_pane=active_pane,
        split=split,
        scroll_left=_active_scroll(left, active_left),
        scroll_right=_active_scroll(right, active_right) if split else None,
    )