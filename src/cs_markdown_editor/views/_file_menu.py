"""文件功能区右键菜单浮层（参考标签右键效果，保持极速响应）。

设计口径（与 cs-ui ``AdvancedTabs`` 的标签右键菜单同一路）：

- **页面浮层，不是原生弹窗**：标签右键走 ``ui.use_float_layer``（页面 overlay 上
  自绘卡片），右键后下一帧即在指针处出现，没有平台 ``PopupMenu`` 的路由切换与
  展开动画。文件功能区此前用 Flet 原生 ``ContextMenu``（零尺寸共享载体 + 异步
  ``open()``）：右键 → 重渲染 Sidebar → effect → 异步 open → 客户端弹窗动画，
  视觉虽已对齐但响应要绕好几跳。现在改走同一浮层路径。
- **按需构建**：未右键时树里没有任何菜单控件；菜单条目只在 ``kind`` 非空时，
  由纯条目工厂（``file_context_items`` / ``blank_context_items``）当场构建。
- **observable 小对象只驱动浮层组件**：``FileMenuState`` 由 Sidebar 持有并写入，
  ``FileContextMenuLayer`` 是唯一订阅者。右键只重渲染这一小块组件（~1ms），
  Sidebar / 文件树 / 编辑器整棵树不跟着重渲染——这是「极速响应」的关键。
- **视觉与标签菜单逐像素同档**：面板与行由 ``views._menu_items.menu_panel`` 产出
  （212 宽 / 32 行高 / 16 图标 / 8 分隔 / Radius.LG + 发丝边 + 轻阴影 + 4px 内边距），
  位置经 ``clamp_menu_position`` 夹进视口（右侧 / 下方放不下时向回缩）。
- **关闭**：点击条目先收起浮层再执行动作（与原生菜单点击自动收起一致）；点击
  浮层外任意处、面板切换 / 侧栏关闭时收起（``enabled`` 变 False）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import ui

from cs_markdown_editor.views._menu_items import (
    MENU_MARGIN,
    MENU_WIDTH,
    clamp_menu_position,
    menu_panel,
)
from cs_markdown_editor.views._widgets import blank_context_items, file_context_items


@ui.observable
@dataclass
class FileMenuState:
    """文件功能区右键菜单状态（单写者：右键事件；单订阅者：浮层组件）。

    ``kind``：``""`` 关闭 / ``"row"`` 文件或文件夹行 / ``"blank"`` 空白区域。
    ``x`` / ``y``：右键时指针的全局坐标（浮层据此定位并夹进视口）。
    ``seq``：每次打开 +1——连点同一行同一位置也能触发通知重开。
    不带任何控件引用：菜单元件由浮层组件按需现构，关闭即释放。
    """

    kind: str = ""
    path: str = ""
    is_dir: bool = False
    x: float = 0.0
    y: float = 0.0
    seq: int = 0

    def open_row(self, path: str, is_dir: bool, position: Any) -> None:
        """右键文件 / 文件夹行：记下目标 + 指针位置。"""
        x, y = _position_xy(position)
        self.kind = "row"
        self.path = path or ""
        self.is_dir = bool(is_dir)
        self.x, self.y = x, y
        self.seq += 1

    def open_blank(self, path: str, position: Any) -> None:
        """右键文件面板空白区：记下根目录 + 指针位置。"""
        x, y = _position_xy(position)
        self.kind = "blank"
        self.path = path or ""
        self.is_dir = True
        self.x, self.y = x, y
        self.seq += 1

    def close(self) -> None:
        """收起菜单（已关闭时无操作，避免无谓通知）。"""
        if not self.kind:
            return
        self.kind = ""
        self.path = ""
        self.is_dir = False


def _position_xy(position: Any) -> tuple[float, float]:
    """把事件里的 global_position 归一成 (x, y) 浮点坐标（缺失按 0 处理）。"""
    if position is None:
        return 0.0, 0.0
    if isinstance(position, (tuple, list)) and len(position) >= 2:
        try:
            return float(position[0]), float(position[1])
        except (TypeError, ValueError):
            return 0.0, 0.0
    try:
        return (
            float(getattr(position, "x", 0.0) or 0.0),
            float(getattr(position, "y", 0.0) or 0.0),
        )
    except (TypeError, ValueError):
        return 0.0, 0.0


@ui.component
def FileContextMenuLayer(
    menu: FileMenuState,
    root_dir: str,
    compare_source: str | None,
    on_action: Callable[[str, str], None] | None,
    enabled: bool,
    inner_state: dict,
) -> ui.Control:
    """文件功能区右键菜单的页面浮层面板（不占布局，挂在 Sidebar 输出里即可）。

    Args:
        menu: 共享菜单状态（右键写入，本组件是唯一订阅者）。
        root_dir: 工作区根目录（空白区菜单的新建 / 复制路径 / 打开位置都以它为对象）。
        compare_source: 「已选择进行比较」的源路径；非空时文件菜单多出比较项。
        on_action: 文件上下文动作回调 ``(action, path)``（由 Sidebar 稳定代理传入）。
        enabled: 文件面板是否可用（面板切走 / 侧栏关闭 → 立即收起浮层）。
        inner_state: 行 / 空白右键分流标志所在会话字典（``menu_state``），关闭时复位。
    """
    page = ui.context.page
    kind = menu.kind

    def _dismiss() -> None:
        inner_state["inner_active"] = False
        menu.close()

    def _close_when_disabled() -> None:
        if not enabled and menu.kind:
            _dismiss()

    ui.use_effect(_close_when_disabled, [enabled])

    visible = bool(kind) and page is not None and on_action is not None
    panel: ui.Control = ui.Container()
    left = top = 0.0
    if visible:
        if kind == "blank":
            items = blank_context_items(root_dir, on_action)
        else:
            items = file_context_items(
                menu.path,
                menu.is_dir,
                on_action,
                compare_source,
            )

        def _pick(item: ui.PopupMenuItem, e: Any) -> None:
            # 先收起浮层再执行动作：与原生菜单点击后自动收起一致；
            # 动作若触发 App 状态变化，两次更新在同一次提交里合并。
            _dismiss()
            cb = item.on_click
            if cb is not None:
                cb(e)

        panel, height = menu_panel(items, on_pick=_pick)
        page_width = float(getattr(page, "width", 0) or 0)
        page_height = float(getattr(page, "height", 0) or 0)
        left, top = clamp_menu_position(
            menu.x,
            menu.y,
            page_width,
            page_height,
            MENU_WIDTH,
            height,
            MENU_MARGIN,
        )

    if page is not None:
        ui.use_float_layer(
            page=page,
            visible=visible,
            left=left,
            top=top,
            content=panel,
            on_dismiss=_dismiss,
        )
    return ui.Container(width=0, height=0)
