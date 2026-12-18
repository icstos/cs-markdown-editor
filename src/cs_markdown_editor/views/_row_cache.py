"""行控件复用（`RowCache`）：props 没变就别让框架再问一遍。

## 问题

flet 的组件 diff 按**对象**走：每次渲染都新建一个控件，就要付
「构造几十个子控件 + 逐项浅比较 + 过一遍协议差分」的全套代价。
编辑器的 160 行窗口一次回车实测 ~25ms 花在这里，而真正变了的行通常只有 1~2 行；
侧边栏文件树的 30 行同理——App 每次重渲染（切标签 / 推状态消息 / 弹对话框）都把
整棵树的行重建一遍（实测 ~100ms），变化的只有「当前文件高亮」那一两行。

## 做法

props 与本项上一版**逐项相等**时，复用同一个控件对象。flet 的差分在原对象上
直接短路（`src is dst` 分支），于是：不发补丁、不迁移状态、不重跑组件体。
这与 `views/outline_panel.py` 对大纲行的整批缓存是同一条思路。

## 谁在用

- `views/editor/_render.py`：行控件（`LineView`，key = 行对象 uid）
- `views/sidebar.py`：文件树行（key = 类型 + 路径）

## 判据就是整个 kwargs 字典

比较语义与 flet 的 `@ui.memo` 完全一致（键集相同 + 逐值 `is` 或 `==`）。
好处是**新增 prop 不需要记得往指纹里补一条**——它天然在字典里；任何一个 prop
变了都会自动落到"新建"分支。宁可多建一行，也不会让界面停在旧值上。

## 生命周期

实例由持有方用 `use_ref` 持有（跨渲染身份不变）。每次渲染收尾调 `keep()`，
只留下本轮用到的项：滚出窗口的行、被删除的行就地淘汰，缓存规模恒等于
当前可见项数，不随渲染次数增长。

注意：缓存下来的控件里若含事件回调，回调必须跨渲染**身份稳定**（经 ref 读最新
实现，同 App 层「稳定包装器」惯例）——否则会调到上一版渲染的旧闭包。
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from typing import Any


class RowCache:
    """行控件复用：props 与上一版逐项相等时，复用**同一个**控件对象。

    ## 为什么值得

    flet 的组件 diff 是按"对象"走的：每次渲染都新建一个控件，就要付构造全部
    子控件、迁移状态、逐项浅比较、再过一遍协议差分的钱。160 行窗口实测
    ~25ms/次；一次回车真正变了的行通常只有 1~2 行——剩下 158 行是在为
    "没变化"付出全套代价。复用同一对象后，flet 的差分在原对象上直接短路
    （`src is dst` 分支），既不发补丁、也不重跑组件体。

    ## 为什么安全（而不是一套容易漏的手写指纹）

    判据就是**整个 props 字典**，用与 flet 的 `@ui.memo` 完全相同的语义比较
    （键集相同 + 逐值 `is` 或 `==`）。新增一个 prop 不需要记得往指纹里补一条：
    它天然在字典里。反过来，任何一个 prop 变了，都会自动落到"新建"分支——
    宁可多建一行，也不会让界面停在旧值上。

    ## 生命周期

    缓存由持有方用 `use_ref` 持有（跨渲染身份不变）。每次渲染结束时
    `keep()` 只留下当次构造过的项：滚出窗口 / 被删除的项自然被淘汰，
    缓存规模恒等于当前可见项数，不会随渲染/编辑次数增长。
    """

    __slots__ = ("_live", "_prev")

    def __init__(self) -> None:
        self._prev: dict[Hashable, tuple[dict, Any]] = {}
        self._live: dict[Hashable, tuple[dict, Any]] = {}

    def get(self, key: Hashable, kwargs: dict, make: Callable[[], Any]) -> Any:
        """取这一项的控件：props 与上一版全等则复用，否则新建并记下。"""
        prev = self._prev.get(key)
        if prev is not None and _props_equal(prev[0], kwargs):
            self._live[key] = prev
            return prev[1]
        obj = make()
        self._live[key] = (kwargs, obj)
        return obj

    def keep(self) -> None:
        """只保留本轮用到的项（窗口外 / 已删除的项就地淘汰）。"""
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
