"""行控件复用（`RowCache`）：props 没变就别让框架再问一遍。

## 问题

flet 的组件 diff 按**对象**走：每次渲染都新建一个 `Component`，就要付
「构造 50 个 prop + 迁移 hook 状态 + 逐项浅比较 + 过一遍协议差分」的全套代价。
160 行窗口一次回车实测 ~25ms 花在这里，而真正变了的行通常只有 1~2 行。

## 做法

props 与本行上一版**逐项相等**时，复用同一个 `LineView` 组件对象。flet 的列表
差分在原对象上直接短路（`src is dst` 分支），于是：不发补丁、不迁移状态、
不重跑组件体。这与 `views/outline_panel.py` 对大纲行的整批缓存是同一条思路。

## 判据就是整个 kwargs 字典

比较语义与 flet 的 `@ui.memo` 完全一致（键集相同 + 逐值 `is` 或 `==`）。
好处是**新增 prop 不需要记得往指纹里补一条**——它天然在字典里；任何一个 prop
变了都会自动落到"新建"分支。宁可多建一行，也不会让界面停在旧值上。

## 生命周期

实例由编辑器用 `use_ref` 持有（跨渲染身份不变）。每次渲染收尾调 `keep()`，
只留下本轮用到的行：滚出窗口的行、被删除的行就地淘汰，缓存规模恒等于窗口行数，
不随编辑次数增长。

"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class RowCache:
    """行控件复用：props 与上一版逐项相等时，复用**同一个** `LineView` 组件对象。

    ## 为什么值得

    flet 的组件 diff 是按"对象"走的：每次渲染都新建一个 `Component`，就要付
    构造 50 个 prop、迁移 hook 状态、逐项浅比较、再过一遍协议差分的钱。160 行
    窗口实测 ~25ms/次；而一次回车真正变了的行通常只有 1~2 行——剩下 158 行
    是在为"没变化"付出全套代价。

    复用同一对象后，flet 的列表差分在原对象上直接短路（`src is dst` 分支），
    既不发补丁、也不迁移状态、更不会重跑组件体。这与 `views/outline_panel.py`
    对大纲行的整批缓存是同一条思路：**能证明没变的东西，别让框架再问一遍**。

    ## 为什么安全（而不是一套容易漏的手写指纹）

    判据就是**整个 kwargs 字典**，用与 flet 的 `@ui.memo` 完全相同的语义比较
    （键集相同 + 逐值 `is` 或 `==`）。新增一个 prop 不需要记得往指纹里补一条：
    它天然在字典里。反过来，任何一个 prop 变了，都会自动落到"新建"分支——
    宁可多建一行，也不会让界面停在旧值上。

    ## 生命周期

    缓存由编辑器用 `use_ref` 持有（跨渲染身份不变）。每次渲染结束时
    `keep()` 只留下当次构造过的行：滚出窗口的行、被删除的行自然被淘汰，
    缓存规模恒等于窗口行数，不会随编辑次数增长。
    """

    __slots__ = ("_live", "_prev")

    def __init__(self) -> None:
        self._prev: dict[int, tuple[dict, Any]] = {}
        self._live: dict[int, tuple[dict, Any]] = {}

    def get(self, key: int, kwargs: dict, make: Callable[[], Any]) -> Any:
        """取这一行的控件：props 与上一版全等则复用，否则新建并记下。"""
        prev = self._prev.get(key)
        if prev is not None and _props_equal(prev[0], kwargs):
            self._live[key] = prev
            return prev[1]
        obj = make()
        self._live[key] = (kwargs, obj)
        return obj

    def keep(self) -> None:
        """只保留本轮用到的行（窗口外 / 已删除的行就地淘汰）。"""
        self._prev = self._live
        self._live = {}


def _props_equal(a: dict, b: dict) -> bool:
    """props 逐项浅比较（语义与 flet `@ui.memo` 一致，见 `RowCache` 的说明）。"""
    if a.keys() != b.keys():
        return False
    for k, va in a.items():
        vb = b[k]
        if va is vb:
            continue
        try:
            if va == vb:
                continue
        except Exception:
            pass
        return False
    return True


