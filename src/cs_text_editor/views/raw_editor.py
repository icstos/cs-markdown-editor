"""原文模式编辑器：纯 Markdown 源码编辑视图。

从 views/editor.py 的 _raw_editor 闭包提取而来，职责单一：
仅负责原文 TextField 的声明式构建与受控值绑定，不直接操作文档。

记忆化策略（@ft.memo）：
- 主题色通过 theme_mode prop 显式传入（get_colors(theme_mode)）。
- on_change 回调由调用方稳定化后传入，避免输入时无谓重渲染。
- raw_draft 为受控值 prop，变化时同步 TextField.value。

依赖项：styles（配色/字体）、flet。

字体：英文 / 符号用随包等宽族（JetBrains Mono）；中文靠 cs-ui 等宽回退链优先
落到随包普惠体（Regular / Bold），与整页正文字体风格一致。样式统一由
`styles.mono_text_style()` 生成（族名 + 回退链成对下发，不手写 `TextStyle`）。
"""

from collections.abc import Callable
from typing import Any

import ui

from cs_text_editor.styles import Spacing, get_colors, mono_text_style


@ui.memo
@ui.component
def RawEditor(
    *,
    theme_mode: ui.ThemeMode,
    raw_draft: str,
    on_change: Callable[[str], None],
    content_padding: int,
    content_padding_top: int,
    body_font_size: int,
    selection: ui.TextSelection | None = None,
    on_selection_change: Callable[[Any], None] | None = None,
    field_ref: ui.Ref | None = None,
    on_focus: Callable[[Any], None] | None = None,
) -> ui.Control:
    """原文模式：等宽字体的多行 TextField，受控于 raw_draft。

    on_change(value) 由调用方实现文档同步（set_raw_draft + 重解析 + mark_dirty）。

    字体：等宽族 JetBrains Mono（英文 / 符号） + cs-ui 中文回退链（普惠体
    Regular / Bold），回退链由 `mono_text_style()` 成对带入——只写族名时中文会
    回退到 Flutter 默认系统字体，与整页字体风格不一致。

    selection：一次性光标 / 选区（进入源码模式时把光标放在与所见即所得同一处；
    客户端应用、编辑器重新聚焦（把光标滚进视口）之后由调用方清回 None —— 之后
    不再携带 selection，客户端收到 null 不动控制器选区，不影响用户继续输入）。
    on_selection_change：光标 / 选区变化回调（调用方据此记下源码光标偏移，
    退出源码模式时把光标还原到所见即所得的对应位置）。
    field_ref：TextField 引用（调用方据此 focus()，Flutter 聚焦会把光标滚进视口）。
    """
    c = get_colors(theme_mode)

    def _on_change(e: ui.ft.ControlEvent) -> None:
        """把 TextField 受控值回传给调用方（文档同步逻辑不在本组件）。"""
        on_change(e.control.value)

    field = ui.TextField(
        value=raw_draft,
        multiline=True,
        min_lines=20,
        border=ui.NoInputBorder(),
        text_size=body_font_size,
        text_style=mono_text_style(color=c.text),
        on_change=_on_change,
        # 聚焦源码编辑框 = 编辑器拿到键盘焦点：通知宿主（清外部输入焦点域 / 清文件树
        # 焦点行）。与光标 TextField 的 on_cursor_focus 同一语义。
        on_focus=on_focus,
        content_padding=ui.Padding.symmetric(
            horizontal=content_padding, vertical=Spacing.SM
        ),
        selection=selection,
        on_selection_change=on_selection_change,
        expand=True,
    )
    if field_ref is not None:
        field_ref.current = field

    return ui.Container(
        expand=True,
        alignment=ui.Alignment.TOP_LEFT,
        bgcolor=c.bg,
        # 垂直留白固定不随内容滚动；水平内边距移入 TextField（content_padding），
        # 使滚动条贴紧列最右缘，与所见即所得模式一致
        padding=ui.Padding.symmetric(vertical=content_padding_top),
        content=field,
    )
