"""浮层复用分支的控件重绑回归（cs-ui ``_FloatLayer``）。

缺陷现场：右键菜单（标签 / 文件树同一套浮层）打开后宿主重渲染一次，浮层复用节点
并迁移控件 ID，但新子树既没重绑 ``_parent`` 也没登记进 session 索引；点击菜单项时
事件护栏按「索引里没有 = 已卸载」直接丢弃 → 界面表现为「点菜单项没反应、也没报错」。

本测试锁住：复用后新控件沿用旧 ``_i``、父子链已重绑、session 索引指向新对象。
"""

from __future__ import annotations

import weakref
from typing import Any

from ui import ft
from ui.core.float_layer import _FloatLayer


class _FakeSession:
    def __init__(self) -> None:
        self._Session__index: weakref.WeakValueDictionary[int, Any] = (
            weakref.WeakValueDictionary()
        )


class _FakePage:
    def __init__(self) -> None:
        self.overlay: list[ft.Control] = []
        self.session = _FakeSession()

    def update(self) -> None:
        pass


def _dismiss() -> None:
    pass


def _panel(tags: tuple[str, ...]) -> ft.Container:
    return ft.Container(
        content=ft.Column(
            controls=[
                ft.Container(on_click=lambda e: None, content=ft.Text(tag))
                for tag in tags
            ]
        )
    )


def test_float_layer_reuse_rebinds_parent_and_reindexes_controls() -> None:
    page = _FakePage()
    layer = _FloatLayer(page)
    first = _panel(("打开", "重命名"))
    layer.sync(
        visible=True, left=10, top=10, bottom=None,
        content=first, hole=None, on_dismiss=_dismiss,
    )
    first_rows = first.content.controls
    old_id = first_rows[0]._i
    index = page.session._Session__index
    for control in (first, first.content, *first_rows):
        index[control._i] = control

    second = _panel(("打开", "重命名"))
    layer.sync(
        visible=True, left=10, top=10, bottom=None,
        content=second, hole=None, on_dismiss=_dismiss,
    )
    new_row = second.content.controls[0]

    assert new_row._i == old_id, "复用沿用的控件 ID 不变（客户端不 remount）"
    assert index.get(old_id) is new_row, "session 索引必须指向复用后的新控件"
    assert new_row._parent is not None and new_row._parent() is second.content
    assert second._parent is not None, "内容根节点已挂回定位容器"


def test_float_layer_reuse_without_session_does_not_raise() -> None:
    class _PlainPage:
        def __init__(self) -> None:
            self.overlay: list[ft.Control] = []

        def update(self) -> None:
            pass

    page = _PlainPage()
    layer = _FloatLayer(page)
    for text in ("v1", "v2"):
        layer.sync(
            visible=True, left=0, top=10, bottom=None,
            content=ft.Container(on_click=lambda e: None, content=ft.Text(text)),
            hole=None, on_dismiss=_dismiss,
        )
