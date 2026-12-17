"""大纲列（横向四列布局第四列）：VSCode / Obsidian 风格右侧大纲面板。

标题派生用 utils.toc.compute_toc，「光标所在章节」用 utils.toc.active_entry_index，
标题树渲染用 views.toc.render_outline_panel。收起/展开不内嵌按钮，改由底部状态栏
最右侧提供切换入口（与「切换侧边栏」同款交互）；收起时内容宽度为 0（HARD_EDGE
裁剪 + 200ms 动画）。头部高度锁定 styles.TOPBAR_H，与标签行一致——两列顶栏连成
同一条水平带。

**光标跟随（本面板的核心交互）**：编辑器经 App 的 `push_cursor_to_status` 上报
光标行，App 把它写进 `OutlineFocus.line`（`@ui.observable` 小对象）。本组件是
该对象唯一的订阅者，所以一次光标移动只会重渲染这**一列**：

    编辑器 effect ──(光标行)──► OutlineFocus.line（只在换章节时真正变值）
                                        │ 订阅
                                        ▼
                              OutlinePanel 重渲染
                                        │ active_index（整数）
                                        ▼
                       OutlineRow @ui.memo（其余行控件树整批复用）

为什么不用 App state：光标是最高频信号（每个字符、每次方向键都会上报）。走
App state 会让整棵树（编辑器 / 标签行 / 侧栏…）跟着重建；走 observable 则按
「谁读了谁重渲染」精确收缩到本列，且同章节内移动连这一列都不重渲染
（observable 值相等就不通知）。这是本项目「高频局部 UI 不进 set_state」的同一
条原则（状态栏光标同样如此）。

滚动跟随：视口高度 / 滚动偏移来自 `on_size_change` / `on_scroll`（写 ref，
不触发重渲染）；当前章节滚出视口时才 `scroll_to` 把它带回来，已经在视口里就
一根手指都别动——用户手动浏览大纲时不会被抢走位置。
"""

import contextlib
from collections.abc import Callable
from dataclasses import dataclass

import ui

from cs_markdown_editor.models.document import Document, Line
from cs_markdown_editor.styles import FONT_MAIN, TOPBAR_H, Spacing, _current_colors, only_border
from cs_markdown_editor.utils.toc import (
    active_node_index,
    compute_toc_nodes,
    line_indices,
    toc_heading_signature,
)
from cs_markdown_editor.views.toc import _REVEAL_DURATION, render_outline_panel, reveal_offset

_OUTLINE_W = 240  # 大纲列固定宽度（可折叠）


@ui.observable
@dataclass
class OutlineFocus:
    """光标跟随信号：光标所在段落的行号（-1 = 无光标 / 未上报）。

    写入方只有一个（App 的光标上报路由），读取方也只有一个（OutlinePanel）。
    `@ui.observable` 保证「值变了才通知」：同一段落内逐字输入是零重渲染。
    """

    line: int = -1


@ui.component
def OutlinePanel(
    document: Document,
    theme_mode: ui.ThemeMode,
    open: bool,
    on_jump_to_line: Callable[[int], None],
    focus: OutlineFocus,
) -> ui.Control:
    """右侧大纲列：标题树 + 当前章节高亮；开合由底部状态栏最右侧按钮控制。"""
    c = _current_colors()

    # 大纲条目的缓存签名 = 标题的 (级别, 原文) 序列，**不含行号**：换行 / 删行
    # 会把后面所有标题的行号改写，但大纲本身没变 → 签名不变 → 面板体不重建、
    # 334 行控件整批复用（这次重建实测 40~60ms，正好压在每次 Enter 的路径上）。
    _toc_sig = toc_heading_signature(document)
    toc_nodes = ui.use_memo(lambda: compute_toc_nodes(document), [_toc_sig])
    # 当前章节：光标行 → 条目下标。行号在**本次渲染时**由行对象现查，插入/删除行
    # 之后依然准确（条目本身带的是行对象，不是会漂移的行号）。
    active = active_node_index(toc_nodes, document, focus.line)

    # 行控件整批缓存：App 的任何重渲染（开合侧边栏 / 状态消息 / 弹对话框）都会
    # 以**新的** on_jump_to_line 闭包重新调用本组件，若按旧写法重建全部行，
    # 334 个标题实测 74ms（纯 Expander+Row+Text 的构造开销）。行本身只依赖
    # 标题数据、配色与「是否当前章节」，故按这三者缓存整批控件。
    #
    # 跳转回调不能跟着控件一起冻结：缓存行点击时经 ref 取**最新**回调
    # （同 App 层「稳定包装器 + ref」惯例），否则缓存的闭包会永久指向旧的
    # AppContext 快照。
    # 注意：use_ref(x) 把可调用对象当惰性初始化器（会立刻无参调用），
    # 所以回调必须"先建空 ref 再赋值"，不能写成 use_ref(on_jump_to_line)。
    jump_ref = ui.use_ref(None)
    jump_ref.current = on_jump_to_line
    # 行对象 → 行号的查表基准（点击时才用；每渲染同步成最新文档）
    _jump_doc_ref = ui.use_ref(None)
    _jump_doc_ref.current = document

    def _make_jump():
        def _jump(line: Line) -> None:
            """行对象 → 当前行号 → 跳转（行号在点击这一刻现查，故永不漂移）。"""
            fn = jump_ref.current
            if fn is None:
                return
            li = line_indices(_jump_doc_ref.current).get(id(line))
            if li is not None:
                fn(li)

        return _jump

    _jump = ui.use_memo(_make_jump, [])

    # ---- 滚动跟随的信号位（ref，不进 state：滚动/尺寸变化不该触发重渲染）----
    scroll_ref = ui.use_ref(lambda: {"offset": 0.0, "viewport": 0.0})
    list_ref = ui.use_ref(None)
    # 视口高度就绪序号：on_size_change 只在高度变化时递增 → 面板挂载/窗口缩放
    # 后再跑一次跟随（此时才第一次知道视口多高，光靠光标事件永远等不到）。
    viewport_seq, set_viewport_seq = ui.use_state(0)

    def _make_scroll_handler():
        def _on_scroll(e) -> None:
            st = scroll_ref.current
            st["offset"] = float(getattr(e, "pixels", 0.0) or 0.0)
            viewport = getattr(e, "viewport_dimension", None)
            if viewport:
                st["viewport"] = float(viewport)

        return _on_scroll

    # 身份稳定：ListView 被 use_memo 缓存，缓存的控件必须拿到同一份回调
    on_scroll = ui.use_memo(_make_scroll_handler, [])

    def _on_body_resize(e) -> None:
        """视口高度变化（>1px 才认）：记录 + 递增序号触发一次跟随。"""
        height = float(getattr(e, "height", 0.0) or 0.0)
        st = scroll_ref.current
        if height <= 0 or abs(height - st["viewport"]) <= 1:
            return
        st["viewport"] = height
        set_viewport_seq(lambda seq: seq + 1)  # 函数式更新：连点缩放也不会丢计数

    panel_body_content = ui.use_memo(
        lambda: render_outline_panel(
            toc_nodes,
            active,
            _jump,
            theme_mode,
            list_ref=list_ref,
            on_scroll=on_scroll,
        ),
        [_toc_sig, theme_mode, active],
    )

    async def _reveal():
        """当前章节完全滚出视口时把它带回来（还露着一截就不动）。"""
        st = scroll_ref.current
        if active is None or st["viewport"] <= 0:
            return
        target = reveal_offset(active, offset=st["offset"], viewport=st["viewport"])
        view = list_ref.current
        if target is None or view is None:
            return
        st["offset"] = target  # 乐观更新：动画期间的 scroll 事件只用来校正
        with contextlib.suppress(Exception):  # 会话销毁 / 控件未挂载：静默跳过
            await view.scroll_to(offset=target, duration=_REVEAL_DURATION)

    ui.use_effect(_reveal, [active, viewport_seq])

    panel_body = ui.Column(
        controls=[
            # 头部：大纲标题（开合入口在状态栏最右侧，不再内嵌按钮）
            # 与标签行**同物理结构**：定高的内容带（height=TOPBAR_H）+ 外挂 1px 底边线。
            # 底边线必须留在定高盒之外：`Container(height=H, border=bottom 1px)` 的总高
            # **就是 H**（边线被算进 H 内，内容带只剩 H-1），而标签栏的边线是加在内容带
            # 之外的（33 vs 32）——两者会差 1px、底线不共线（真机实测过）。
            # 显式定高而非靠 padding 撑：高度是跨模块契约，不能依赖「单行 11px 文本恰好
            # 多高」这种隐式事实。详见 styles.TOPBAR_H 与 tests/test_topbar_height.py。
            ui.Container(
                border=only_border(bottom=ui.BorderSide(1, c.border)),
                content=ui.Container(
                    bgcolor=c.toolbar_bg,
                    height=TOPBAR_H,
                    alignment=ui.Alignment.CENTER,
                    padding=ui.Padding.symmetric(
                        horizontal=Spacing.LG,
                        vertical=0,
                    ),
                    content=ui.Row(
                        controls=[
                            ui.Icon(
                                ui.Icons.FORMAT_LIST_BULLETED,
                                size=13,
                                color=c.muted,
                            ),
                            ui.Text(
                                "大纲",
                                size=11,
                                color=c.muted,
                                font_family=FONT_MAIN,
                                weight=ui.FontWeight.W_600,
                            ),
                        ],
                        spacing=Spacing.SM,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                ),
            ),
            ui.Container(
                expand=True,
                on_size_change=_on_body_resize,
                content=panel_body_content,
            ),
        ],
        spacing=0,
        expand=True,
    )

    return ui.Container(
        width=_OUTLINE_W if open else 0,
        animate=ui.Animation(200, ui.AnimationCurve.EASE_OUT),
        clip_behavior=ui.ClipBehavior.HARD_EDGE,
        bgcolor=c.surface,
        # 与侧边栏右缘对称：左侧 1px 细分割线，列边界清晰
        border=only_border(left=ui.BorderSide(1, c.border)),
        content=panel_body,
    )
