"""大纲列（横向四列布局第四列）：VSCode / Obsidian 风格右侧大纲面板。

标题派生用 utils.toc.compute_toc，标题树渲染用 views.toc.render_outline_panel。
收起/展开不内嵌按钮，改由底部状态栏最右侧提供切换入口（与「切换侧边栏」
同款交互）；收起时内容宽度为 0（HARD_EDGE 裁剪 + 200ms 动画）。
头部高度锁定 styles.TOPBAR_H，与标签行一致——两列顶栏连成同一条水平带。
"""

from collections.abc import Callable

import ui

from cs_markdown_editor.models.document import BlockType, Document
from cs_markdown_editor.styles import FONT_MAIN, TOPBAR_H, Spacing, _current_colors, only_border
from cs_markdown_editor.utils.toc import compute_toc
from cs_markdown_editor.views.toc import render_outline_panel

_OUTLINE_W = 240  # 大纲列固定宽度（可折叠）


@ui.component
def OutlinePanel(
    document: Document,
    theme_mode: ui.ThemeMode,
    open: bool,
    on_jump_to_line: Callable[[int], None],
) -> ui.Control:
    """右侧大纲列：标题树，开合由底部状态栏最右侧按钮控制。"""
    c = _current_colors()

    # 大纲条目：按标题行签名 use_memo 缓存（仅标题增删改才重算）
    _toc_sig = (
        tuple(
            (i, ln.level, ln.raw)
            for i, ln in enumerate(document.lines)
            if ln.block_type == BlockType.HEADING
        )
        if document is not None
        else ()
    )
    toc_entries = ui.use_memo(lambda: compute_toc(document), [_toc_sig])

    # 行控件整批缓存：App 的任何重渲染（开合侧边栏 / 状态消息 / 弹对话框）都会
    # 以**新的** on_jump_to_line 闭包重新调用本组件，若按旧写法重建全部行，
    # 334 个标题实测 74ms（纯 Expander+Row+Text 的构造开销）。行本身只依赖
    # 标题数据和配色，故按 [_toc_sig, theme_mode] 缓存整批控件。
    #
    # 跳转回调不能跟着控件一起冻结：缓存行点击时经 ref 取**最新**回调
    # （同 App 层「稳定包装器 + ref」惯例），否则缓存的闭包会永久指向旧的
    # AppContext 快照。
    # 注意：use_ref(x) 把可调用对象当惰性初始化器（会立刻无参调用），
    # 所以回调必须"先建空 ref 再赋值"，不能写成 use_ref(on_jump_to_line)。
    jump_ref = ui.use_ref(None)
    jump_ref.current = on_jump_to_line

    def _make_jump():
        def _jump(li: int) -> None:
            fn = jump_ref.current
            if fn is not None:
                fn(li)

        return _jump

    _jump = ui.use_memo(_make_jump, [])
    panel_body_content = ui.use_memo(
        lambda: render_outline_panel(toc_entries, _jump, c),
        [_toc_sig, theme_mode],
    )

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
