"""图片渲染组件：悬停操作按钮、选中态缩放拖拽与尺寸反馈。

交互约定（与编辑器渲染层解耦，纯展示 + 局部状态）：
- 悬停图片：右上角浮出「放大」「编辑源码」两个按钮；
- 单击图片：选区激活（选中态显示边框、8 个缩放手柄与当前尺寸标签）；
- 再次单击图片内部 / 双击图片：放大预览（由编辑器弹出预览弹窗）；
- 拖拽四条边中点：单方向调整宽 / 高；拖拽四角：同时调整宽 / 高；
- 拖拽过程用组件局部 state 做实时尺寸预览，松手才通过 ``on_resize`` 提交一次
  （避免每帧重解析文档 + 制造大量历史快照）。

组件只持有「悬停 / 拖拽中间态」这类局部 UI 状态；「哪张图片被选中」由编辑器
持有并作为 ``selected`` prop 传入，保证跨图片选中互斥、点击文本可统一清除。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

import ui

from cs_markdown_editor.styles import (
    FONT_MAIN,
    FONT_MONO,
    FONT_MONO_FALLBACK,
    Radius,
    Spacing,
    _current_colors,
)

#: 最小 / 最大显示边长（逻辑像素）：防止拖成 0 宽 / 无限大
MIN_IMAGE_SIZE: int = 24
MAX_IMAGE_SIZE: int = 4096

#: 手柄圆点直径与命中区边长
HANDLE_DOT: int = 8
HANDLE_HIT: int = 16

#: 浮动按钮尺寸
BUTTON_SIZE: int = 26

ResizeEdge = Literal["n", "s", "e", "w", "ne", "nw", "se", "sw"]

_VALID_EDGES: tuple[ResizeEdge, ...] = ("n", "s", "e", "w", "ne", "nw", "se", "sw")


def _clamp_size(value: float) -> int:
    """把尺寸钳制为 [MIN_IMAGE_SIZE, MAX_IMAGE_SIZE] 的整数。"""
    return max(MIN_IMAGE_SIZE, min(MAX_IMAGE_SIZE, round(value)))


def _edge_cursor(edge: ResizeEdge) -> ui.MouseCursor:
    """不同拖拽边对应的鼠标指针形状。"""
    if edge in ("e", "w"):
        return ui.MouseCursor.RESIZE_LEFT_RIGHT
    if edge in ("n", "s"):
        return ui.MouseCursor.RESIZE_UP_DOWN
    if edge in ("nw", "se"):
        return ui.MouseCursor.RESIZE_UP_LEFT_DOWN_RIGHT
    return ui.MouseCursor.RESIZE_UP_RIGHT_DOWN_LEFT


def _resized_size(
    base_w: float,
    base_h: float,
    edge: ResizeEdge,
    dx: float,
    dy: float,
    *,
    width_factor: float = 1.0,
) -> tuple[int, int]:
    """按拖拽方向与累计位移计算新尺寸（边只改一维，角同时改两维）。

    ``width_factor``：图片在行内水平居中时（编辑器默认布局），宽度变化会向
    左右两侧均分，指针位移 dx 对应宽度变化 2×dx，手柄才能跟住指针。
    """
    width = base_w
    height = base_h
    if "e" in edge:
        width += dx * width_factor
    elif "w" in edge:
        width -= dx * width_factor
    if "s" in edge:
        height += dy
    elif "n" in edge:
        height -= dy
    return _clamp_size(width), _clamp_size(height)


@ui.component
def ImageView(
    src: str,
    alt: str,
    width: float,
    height: float,
    *,
    fill: bool = False,
    centered: bool = False,
    selected: bool = False,
    theme_mode: ui.ThemeMode = ui.ThemeMode.LIGHT,
    on_select: Callable[[], None] | None = None,
    on_edit: Callable[[], None] | None = None,
    on_zoom: Callable[[], None] | None = None,
    on_resize: Callable[[int, int], None] | None = None,
) -> ui.Control:
    """图片控件（含悬停按钮 / 选中边框 / 八向缩放手柄 / 尺寸标签）。

    Args:
        src: 已解析为可加载地址的图片源（相对路径已按文档目录转为绝对路径）。
        alt: 图片描述（tooltip 与加载失败占位文案）。
        width / height: 当前显示宽 / 高（逻辑像素）；拖拽时覆盖为实时尺寸。
        fill: True 时按 width×height 精确铺满（HTML 显式宽高），否则等比容纳。
        centered: 图片在行内水平居中（宽度拖拽按 2× 指针位移，手柄跟住指针）。
        selected: 是否处于选中态（由编辑器统一管理，跨图片互斥）。
        theme_mode: 主题模式（渲染失效 prop，组件取色随主题切换刷新）。
        on_select: 单击未选中图片 → 激活选中态。
        on_edit: 点击「编辑」按钮 → 进入源码编辑。
        on_zoom: 放大预览（点击按钮 / 双击 / 选中态下再次单击图片）。
        on_resize: 拖拽结束提交新尺寸 (width, height)；仅在尺寸确实变化时调用。
    """
    c = _current_colors()
    _ = theme_mode  # 仅作组件失效 prop：切换主题时让本组件重新取色

    # 悬停态与拖拽中间态都是组件局部状态：只重渲染本图片，不惊动整行 / 整篇。
    hovered, set_hovered = ui.use_state(False)
    override, set_override = ui.use_state(None)  # tuple[float, float] | None
    drag_ref = ui.use_ref(None)  # dict | None

    # 提交后父层会重新解析出新的 width / height：与中间态一致后清掉覆盖值
    def _sync_override() -> None:
        if override is not None and (
            abs(override[0] - float(width)) < 0.5
            and abs(override[1] - float(height)) < 0.5
        ):
            set_override(None)

    ui.use_effect(_sync_override, [width, height, override])

    disp_w = float(override[0]) if override is not None else float(width)
    disp_h = float(override[1]) if override is not None else float(height)

    def _enter(_e: object) -> None:
        if not hovered:
            set_hovered(True)

    def _exit(_e: object) -> None:
        if hovered:
            set_hovered(False)

    def _tap(_e: object) -> None:
        if selected:
            if on_zoom is not None:
                on_zoom()
        elif on_select is not None:
            on_select()

    def _double_tap(_e: object) -> None:
        if on_zoom is not None:
            on_zoom()

    def _pan_start(edge: ResizeEdge) -> Callable[[object], None]:
        def _start(_e: object) -> None:
            pos = getattr(_e, "global_position", None)
            drag_ref.current = {
                "edge": edge,
                "base": (disp_w, disp_h),
                "acc": [0.0, 0.0],
                "origin": (
                    float(getattr(pos, "x", 0.0) or 0.0),
                    float(getattr(pos, "y", 0.0) or 0.0),
                ) if pos is not None else None,
                "cur": (round(disp_w), round(disp_h)),
            }

        return _start

    def _pan_update(_e: object) -> None:
        state = drag_ref.current
        if state is None:
            return
        acc = state["acc"]
        delta = getattr(_e, "local_delta", None)
        if delta is not None:
            acc[0] += float(getattr(delta, "x", 0.0) or 0.0)
            acc[1] += float(getattr(delta, "y", 0.0) or 0.0)
        else:
            # 某些平台事件不带增量：用指针全局坐标相对起点的位移兜底
            pos = getattr(_e, "global_position", None)
            origin = state.get("origin")
            if pos is not None and origin is not None:
                acc[0] = float(getattr(pos, "x", 0.0) or 0.0) - origin[0]
                acc[1] = float(getattr(pos, "y", 0.0) or 0.0) - origin[1]
        new_w, new_h = _resized_size(
            state["base"][0],
            state["base"][1],
            state["edge"],
            state["acc"][0],
            state["acc"][1],
            width_factor=2.0 if centered else 1.0,
        )
        if state["cur"] != (new_w, new_h):
            state["cur"] = (new_w, new_h)
            set_override((float(new_w), float(new_h)))

    def _pan_end(_e: object) -> None:
        state = drag_ref.current
        drag_ref.current = None
        if state is None:
            return
        cur_w, cur_h = state["cur"]
        if (cur_w, cur_h) != (round(width), round(height)) and on_resize is not None:
            on_resize(cur_w, cur_h)

    def _pan_cancel(_e: object) -> None:
        drag_ref.current = None
        set_override(None)

    def _zoom_button(_e: object) -> None:
        if on_zoom is not None:
            on_zoom()

    def _edit_button(_e: object) -> None:
        if on_edit is not None:
            on_edit()

    img_kw: dict = {
        "src": src,
        "width": disp_w,
        "height": disp_h,
        "fit": ui.BoxFit.FILL if fill else ui.BoxFit.CONTAIN,
        "tooltip": alt or None,
        "error_content": ui.Container(
            content=ui.Row(
                controls=[
                    ui.Icon(
                        ui.Icons.IMAGE_NOT_SUPPORTED_OUTLINED,
                        color=c.muted,
                        size=max(16, min(20, int(disp_h / 4))),
                    ),
                    ui.Text(
                        value=alt or "图片无法加载",
                        color=c.muted,
                        size=13,
                        font_family=FONT_MAIN,
                    ),
                ],
                spacing=Spacing.LG,
                alignment=ui.MainAxisAlignment.CENTER,
            ),
            padding=ui.Padding.symmetric(horizontal=Spacing.XXL, vertical=Spacing.XL),
            bgcolor=c.code_block_bg,
            border_radius=Radius.MD,
            alignment=ui.Alignment.CENTER,
        ),
    }
    image = ui.ft.Image(**img_kw)

    children: list[ui.Control] = [image]

    # 悬停 / 选中态边框：细线提示可交互，选中时为主题色 2px 描边
    if selected or hovered:
        children.append(
            ui.Container(
                width=disp_w,
                height=disp_h,
                border_radius=Radius.SM,
                border=ui.Border.all(
                    2 if selected else 1,
                    c.link if selected else ui.Colors.with_opacity(0.55, c.link),
                ),
                ignore_interactions=True,
            )
        )

    # 选中态：尺寸标签（左上角）+ 8 个缩放手柄
    if selected:
        if disp_w >= 96 and disp_h >= 44:
            children.append(
                ui.Container(
                    left=8,
                    top=8,
                    bgcolor=ui.Colors.with_opacity(0.88, c.surface),
                    border_radius=Radius.SM,
                    padding=ui.Padding.symmetric(horizontal=Spacing.MD, vertical=1),
                    ignore_interactions=True,
                    content=ui.Text(
                        f"{round(disp_w)} × {round(disp_h)}",
                        size=10,
                        color=c.muted_strong,
                        font_family=FONT_MONO,
                        font_family_fallback=FONT_MONO_FALLBACK,
                    ),
                )
            )

        anchors: dict[ResizeEdge, tuple[float, float]] = {
            "n": (disp_w / 2, 0.0),
            "s": (disp_w / 2, disp_h),
            "w": (0.0, disp_h / 2),
            "e": (disp_w, disp_h / 2),
            "nw": (0.0, 0.0),
            "ne": (disp_w, 0.0),
            "sw": (0.0, disp_h),
            "se": (disp_w, disp_h),
        }
        for edge in _VALID_EDGES:
            cx, cy = anchors[edge]
            children.append(
                ui.GestureDetector(
                    left=cx - HANDLE_HIT / 2,
                    top=cy - HANDLE_HIT / 2,
                    width=HANDLE_HIT,
                    height=HANDLE_HIT,
                    content=ui.Container(
                        width=HANDLE_HIT,
                        height=HANDLE_HIT,
                        alignment=ui.Alignment.CENTER,
                        content=ui.Container(
                            width=HANDLE_DOT,
                            height=HANDLE_DOT,
                            bgcolor=c.surface,
                            border=ui.Border.all(1.5, c.link),
                            border_radius=2,
                        ),
                    ),
                    mouse_cursor=_edge_cursor(edge),
                    on_pan_start=_pan_start(edge),
                    on_pan_update=_pan_update,
                    on_pan_end=_pan_end,
                    on_pan_cancel=_pan_cancel,
                    on_tap=lambda _e: None,
                    on_double_tap_down=lambda _e: None,
                )
            )

    # 悬停 / 选中态：右上角「放大」「编辑」浮动按钮
    if hovered or selected:
        def _overlay_btn(
            icon: str, tooltip: str, on_click: Callable[[object], None]
        ) -> ui.Control:
            return ui.Container(
                width=BUTTON_SIZE,
                height=BUTTON_SIZE,
                border_radius=Radius.MD,
                bgcolor=c.surface,
                border=ui.Border.all(1, c.border),
                alignment=ui.Alignment.CENTER,
                ink=True,
                tooltip=tooltip,
                on_click=on_click,
                content=ui.Icon(icon, size=15, color=c.muted_strong),
            )

        children.append(
            ui.Row(
                controls=[
                    _overlay_btn(ui.Icons.ZOOM_IN, "放大查看", _zoom_button),
                    _overlay_btn(ui.Icons.EDIT_OUTLINED, "编辑源码", _edit_button),
                ],
                spacing=Spacing.SM,
                right=6,
                top=6,
            )
        )

    return ui.GestureDetector(
        content=ui.Stack(
            controls=children,
            width=disp_w,
            height=disp_h,
            alignment=ui.Alignment.TOP_LEFT,
            clip_behavior=ui.ClipBehavior.NONE,
        ),
        on_tap=_tap,
        on_double_tap_down=_double_tap,
        on_enter=_enter,
        on_exit=_exit,
        mouse_cursor=ui.MouseCursor.CLICK,
    )


__all__ = ["ImageView", "MAX_IMAGE_SIZE", "MIN_IMAGE_SIZE"]