"""文件树多选与拖拽载荷的纯逻辑（无 UI 依赖，可单测、可复算）。

交互模型（对齐 VSCode 资源管理器 / Windows 资源管理器直觉）：
- 单击（REPLACE）：只选中该行，锚点落到该行，并执行原有的打开 / 展开折叠；
- Shift+单击（RANGE）：选中锚点到目标行之间的全部可见行（含两端），锚点不动；
  不触发打开 / 展开；锚点不可见时退化为单选；
- Ctrl+单击（TOGGLE）：把目标行加入或移出选区，锚点落到目标行；不触发打开；
- 选区始终按文件树可见行顺序保存（从上到下），拖拽载荷与移动顺序可复算。

所有路径比较经 ``path_key``（abspath + normcase），Windows 大小写 / 斜杠差异不敏感。
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


class SelectMode(StrEnum):
    """文件树行的点击选择模式。"""

    REPLACE = "replace"
    TOGGLE = "toggle"
    RANGE = "range"


def path_key(path: str) -> str:
    """路径比较键：绝对路径 + normcase（跨盘符大小写 / 分隔符归一）。"""
    return os.path.normcase(os.path.abspath(path))


@dataclass(frozen=True, slots=True)
class SelectionState:
    """文件树多选状态：可见行顺序的路径元组 + Shift 连选锚点。"""

    paths: tuple[str, ...] = ()
    anchor: str | None = None

    def contains(self, path: str | None) -> bool:
        """path 是否在选区内（路径比较归一）。"""
        if not path:
            return False
        key = path_key(path)
        return any(path_key(p) == key for p in self.paths)

    def __bool__(self) -> bool:
        return bool(self.paths)


def _visible_order(keys: set[str], visible: Sequence[str]) -> tuple[str, ...]:
    """把已选键集合按可见行顺序排成路径元组（保留可见行中的原始路径写法）。"""
    return tuple(p for p in visible if path_key(p) in keys)


def selection_for_click(
    state: SelectionState,
    *,
    mode: SelectMode,
    target: str,
    visible: Sequence[str],
) -> SelectionState:
    """点击一行后的选区状态（纯函数）。

    ``visible`` 为当前文件树可见行路径（按显示顺序）。选区结果按可见行顺序排列；
    目标 / 锚点不在可见行时按单选收敛，保证状态永远可解释、可复算。
    """
    target_key = path_key(target)
    selected_keys = {path_key(p) for p in state.paths}

    if mode is SelectMode.TOGGLE:
        if target_key in selected_keys:
            selected_keys.discard(target_key)
        else:
            selected_keys.add(target_key)
        return SelectionState(_visible_order(selected_keys, visible), target)

    if mode is SelectMode.RANGE and state.anchor is not None:
        anchor_key = path_key(state.anchor)
        keys = [path_key(p) for p in visible]
        try:
            anchor_idx = keys.index(anchor_key)
            target_idx = keys.index(target_key)
        except ValueError:
            pass
        else:
            lo, hi = sorted((anchor_idx, target_idx))
            return SelectionState(tuple(visible[lo : hi + 1]), state.anchor)

    # REPLACE 或 RANGE 没有有效锚点：单选
    ordered = _visible_order({target_key}, visible)
    return SelectionState(ordered or (target,), target)


def reconcile_selection(
    state: SelectionState, visible: Sequence[str]
) -> SelectionState:
    """把选区收敛到当前可见行（保持可见顺序）；隐藏 / 删除的行移出选区。

    锚点仍可见时保留（即使不在选区内，也保留 Shift 连选方向）；锚点不可见时
    退化为选区首行；选区为空时锚点一并清空，避免幽灵锚点。
    """
    selected_keys = {path_key(p) for p in state.paths}
    paths = _visible_order(selected_keys, visible)
    if not paths:
        return SelectionState()
    if state.anchor is not None:
        anchor_key = path_key(state.anchor)
        anchor = next((p for p in visible if path_key(p) == anchor_key), None)
    else:
        anchor = None
    if anchor is None:
        anchor = paths[0]
    return SelectionState(paths, anchor)


def remove_paths(
    state: SelectionState, removed: Sequence[str]
) -> SelectionState:
    """从选区移除已成功移动的路径（按比较键）。

    仍选中的项保持原顺序；锚点被移除时收敛到首行，选区为空则整体清空。
    """
    removed_keys = {path_key(p) for p in removed}
    paths = tuple(p for p in state.paths if path_key(p) not in removed_keys)
    if not paths:
        return SelectionState()
    anchor = state.anchor
    if anchor is None or path_key(anchor) in removed_keys:
        anchor = paths[0]
    return SelectionState(paths, anchor)


def remap_moved_path(
    path: str | None, moved: Sequence[tuple[str, str]]
) -> str | None:
    """把移动后失效的路径映射到新路径（精确匹配或父文件夹前缀匹配）。

    moved 为 (旧路径, 新路径) 列表；未被移动时原样返回 path。用于拖放后同步
    焦点行：父文件夹被移动时，焦点在其内子文件上也能跟随到新位置。
    """
    if not path:
        return None
    key = path_key(path)
    path_abs = os.path.abspath(path)
    for old, new in moved:
        old_abs = os.path.abspath(old)
        old_key = os.path.normcase(old_abs)
        if key == old_key:
            return new
        if key.startswith(old_key + os.sep):
            rel = path_abs[len(old_abs) + 1 :]
            return os.path.join(new, rel)
    return path


def drag_payload_for(path: str, selection: Sequence[str]) -> tuple[str, ...]:
    """拖起 path 行的拖拽载荷（路径元组，去重且保持选区顺序）。

    - path 在选区内：拖出整个选区（多选批量移动）；
    - path 不在选区内：只拖 path 自己（单选拖拽，不扰动现有选区）。
    """
    if not selection:
        return (path,)
    key = path_key(path)
    if not any(path_key(p) == key for p in selection):
        return (path,)
    deduped: list[str] = []
    seen: set[str] = set()
    for p in selection:
        p_key = path_key(p)
        if p_key not in seen:
            seen.add(p_key)
            deduped.append(p)
    return tuple(deduped)
