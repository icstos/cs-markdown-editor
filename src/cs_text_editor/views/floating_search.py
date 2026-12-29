"""文档内搜索 / 替换浮层（悬浮于编辑区右上角的搜索条）。

Ctrl+F 唤起搜索、Ctrl+H 唤起并展开替换行（均独立于侧边栏全局搜索）：
- 第一行（搜索行）：搜索输入框（自动聚焦，可直接打字）
  + 大小写开关（Aa） / 正则开关（.*）
  + 计数：实时「当前 / 总数」，无匹配显示「无匹配」
  + 上一个 / 下一个按钮（循环跳转，Enter / Shift+Enter 等价）
  + 关闭按钮（Esc 等价）
- 第二行（替换行，仅 Ctrl+H 展开）：替换输入框
  + 替换当前（Alt+Enter 等价）/ 全部替换（Ctrl+Alt+Enter 等价）

视觉：整条面板**就是一个搜索框**（填底 + 细边 + 大圆角 + 悬浮阴影），聚焦时
外框与图标一起转主题色并加一圈 focus ring —— 内部不再套第二层描边，避免
「框里还有框」的碎片感。紧凑按钮与选项开关复用 views/_widgets 的
_compact_btn / _option_pill；侧边栏搜索框走 ui.SearchField 统一外壳。

设计约束：
- 纯受控组件（props 驱动），不持有业务状态（仅内部焦点态用于 ring 高亮）；
- 输入框聚焦时由 App 置入 native_input_ref 焦点域（views/native_scope），
  保证 Ctrl+A/C/V/X/Z 等只作用于输入框自身，不波及编辑器文档；
- 焦点行为：open 置 True（或 focus_seq 递增）后 use_effect 按 focus_target
  聚焦搜索框 / 替换框；关闭时由 App 负责把焦点交还编辑器编辑区。
"""

import contextlib
from collections.abc import Callable

import ui

from cs_text_editor.styles import (
    FONT_MAIN,
    FONT_MONO,
    Elevation,
    Radius,
    Spacing,
    _current_colors,
    card_shadow,
    focus_ring,
)
from cs_text_editor.views._widgets import _compact_btn, _option_pill
from cs_text_editor.views.native_scope import (
    DOMAIN_DOC_REPLACE,
    DOMAIN_DOC_SEARCH,
    native_focus_hooks,
)

# 输入区宽度（含放大镜）：搜索词通常不长，留够一行可见即可；再宽就会把
# 计数与导航挤到面板边缘以外。
_FIELD_W = 190
# 计数区固定宽度：结果数变化时不改变面板宽度（否则整条搜索结果一亮一暗地抖）
_COUNT_W = 58
# 搜索行高度（逻辑 px）：比侧边栏搜索框（30）高一档，因为它是浮层主角，
# 也需要容下 22px 的选项 pill 与 24px 的图标按钮。
_PANEL_H = 40
# 替换行高度：比搜索行紧凑一档，展开时面板总高 = _PANEL_H + _REPLACE_H。
_REPLACE_H = 34


def _noop_set_text(_value: str) -> None:
    """默认替换文本 setter：未接入时静默忽略。"""
    return None


def _noop() -> None:
    """默认替换动作：未接入时静默忽略。"""
    return None


@ui.component
def FloatingSearch(
    open: bool,
    query: str,
    set_query: Callable[[str], None],
    case_on: bool,
    on_toggle_case: Callable[[bool], None],
    regex_on: bool,
    on_toggle_regex: Callable[[bool], None],
    current_idx: int,  # 0-based 当前匹配序号；无匹配时为 -1
    total: int,
    on_prev: Callable[[], None],
    on_next: Callable[[], None],
    on_close: Callable[[], None],
    # Ctrl+F / Ctrl+H 每次唤起都会递增 focus_seq，驱动本组件聚焦输入框
    focus_seq: int = 0,
    # ---- 替换行（Ctrl+H 展开）----
    replace_open: bool = False,
    replace_text: str = "",
    set_replace_text: Callable[[str], None] = _noop_set_text,
    on_replace_current: Callable[[], None] = _noop,
    on_replace_all: Callable[[], None] = _noop,
    # 焦点目标："search" 聚焦搜索框 / "replace" 聚焦替换框
    focus_target: str = "search",
    native_input_ref=None,  # 外部输入焦点域 ref（可空）
    theme_mode: ui.ThemeMode | None = None,
):
    """搜索 / 替换浮层面板。所有业务状态由父级（App）持有，本组件只做展示与转发。"""
    c = _current_colors()
    is_dark = theme_mode == ui.ThemeMode.DARK
    field_ref = ui.use_ref(None)
    replace_field_ref = ui.use_ref(None)
    focused, set_focused = ui.use_state(False)

    # 唤起后按 focus_target 聚焦搜索框 / 替换框（open / focus_seq / 目标变化触发）
    async def _focus_field():
        if not open:
            return
        target_ref = (
            replace_field_ref if replace_open and focus_target == "replace" else field_ref
        )
        f = target_ref.current
        if f is not None:
            with contextlib.suppress(Exception):
                await f.focus()

    ui.use_effect(_focus_field, [open, focus_seq, replace_open, focus_target])

    # 搜索框 / 替换框分别登记具名焦点域：KeyDispatcher 据此路由
    # Enter/Shift+Enter（下一个/上一个）、Esc（关闭）等浮层专属键，
    # 同时两者 token 不同，A→B 切换不会被对方的 on_blur 误清。
    search_focus_h, search_blur_h = native_focus_hooks(
        native_input_ref, DOMAIN_DOC_SEARCH
    )
    replace_focus_h, replace_blur_h = native_focus_hooks(
        native_input_ref, DOMAIN_DOC_REPLACE
    )

    def _on_search_focus(e=None):
        set_focused(True)
        if search_focus_h is not None:
            search_focus_h(e)

    def _on_search_blur(e=None):
        set_focused(False)
        if search_blur_h is not None:
            search_blur_h(e)

    def _on_replace_focus(e=None):
        set_focused(True)
        if replace_focus_h is not None:
            replace_focus_h(e)

    def _on_replace_blur(e=None):
        set_focused(False)
        if replace_blur_h is not None:
            replace_blur_h(e)

    def _divider() -> ui.Control:
        """组间分隔：1px 细线，比边框更弱，只切断节奏不制造格子。"""
        return ui.Container(
            width=1,
            height=18,
            bgcolor=ui.Colors.with_opacity(0.8, c.border),
        )

    def _count() -> ui.Control:
        """计数区：数字用等宽体（跳动不抖），无匹配时才出现中文提示。"""
        if not query.strip():
            body: ui.Control = ui.Container()
        elif total > 0:
            body = ui.Row(
                controls=[
                    ui.Text(
                        str(current_idx + 1),
                        size=12,
                        weight=ui.FontWeight.W_600,
                        color=c.text,
                        font_family=FONT_MONO,
                        max_lines=1,
                    ),
                    ui.Text(
                        f"/ {total}",
                        size=11,
                        color=c.muted,
                        font_family=FONT_MONO,
                        max_lines=1,
                    ),
                ],
                spacing=Spacing.SM,
                tight=True,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
            )
        else:
            body = ui.Text(
                "无匹配",
                size=11,
                color=c.muted,
                font_family=FONT_MAIN,
                max_lines=1,
            )
        return ui.Container(
            width=_COUNT_W,
            alignment=ui.Alignment.CENTER_RIGHT,
            content=body,
        )

    has_nav = total > 0
    text_style = ui.TextStyle(size=13, color=c.text, font_family=FONT_MAIN)
    hint_style = ui.TextStyle(size=13, color=c.muted, font_family=FONT_MAIN)
    input_padding = ui.Padding.symmetric(horizontal=0, vertical=Spacing.LG)

    search_row = ui.Container(
        height=_PANEL_H,
        alignment=ui.Alignment.CENTER_LEFT,
        content=ui.Row(
            controls=[
                # 输入区：放大镜 + 无边框输入框（底色/描边一律由外壳给）
                ui.Container(
                    width=_FIELD_W,
                    content=ui.Row(
                        controls=[
                            ui.Icon(
                                ui.Icons.SEARCH,
                                size=15,
                                color=c.link if focused else c.muted,
                            ),
                            ui.TextField(
                                ref=field_ref,
                                value=query,
                                hint_text="搜索当前文档…",
                                hint_style=hint_style,
                                dense=True,
                                border=ui.NoInputBorder(),
                                filled=False,
                                text_size=13,
                                text_style=text_style,
                                content_padding=input_padding,
                                cursor_color=c.link,
                                on_change=lambda e: set_query(e.control.value or ""),
                                on_focus=_on_search_focus,
                                on_blur=_on_search_blur,
                                expand=True,
                            ),
                        ],
                        spacing=Spacing.MD,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                ),
                _divider(),
                _option_pill("Aa", "区分大小写", case_on, on_toggle_case, c),
                _option_pill(".*", "正则表达式", regex_on, on_toggle_regex, c),
                _divider(),
                _count(),
                _compact_btn(
                    ui.Icons.KEYBOARD_ARROW_UP,
                    "上一个 (Shift+Enter)",
                    lambda e: on_prev(),
                    c,
                    box=24,
                    disabled=not has_nav,
                ),
                _compact_btn(
                    ui.Icons.KEYBOARD_ARROW_DOWN,
                    "下一个 (Enter)",
                    lambda e: on_next(),
                    c,
                    box=24,
                    disabled=not has_nav,
                ),
                _divider(),
                _compact_btn(
                    ui.Icons.CLOSE, "关闭 (Esc)", lambda e: on_close(), c, box=24
                ),
            ],
            spacing=Spacing.SM,
            tight=True,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )

    replace_row = ui.Container(
        visible=replace_open,
        height=_REPLACE_H if replace_open else 0,
        alignment=ui.Alignment.CENTER_LEFT,
        content=ui.Row(
            controls=[
                ui.Container(
                    width=_FIELD_W,
                    content=ui.Row(
                        controls=[
                            ui.Icon(
                                ui.Icons.FIND_REPLACE,
                                size=15,
                                color=c.link if focused else c.muted,
                            ),
                            ui.TextField(
                                ref=replace_field_ref,
                                value=replace_text,
                                hint_text="替换为…",
                                hint_style=hint_style,
                                dense=True,
                                border=ui.NoInputBorder(),
                                filled=False,
                                text_size=13,
                                text_style=text_style,
                                content_padding=input_padding,
                                cursor_color=c.link,
                                on_change=lambda e: set_replace_text(e.control.value or ""),
                                on_focus=_on_replace_focus,
                                on_blur=_on_replace_blur,
                                expand=True,
                            ),
                        ],
                        spacing=Spacing.MD,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                ),
                _divider(),
                _compact_btn(
                    ui.Icons.FIND_REPLACE,
                    "替换当前 (Alt+Enter)",
                    lambda e: on_replace_current(),
                    c,
                    box=24,
                    disabled=not has_nav,
                ),
                _compact_btn(
                    ui.Icons.AUTORENEW_OUTLINED,
                    "全部替换 (Ctrl+Alt+Enter)",
                    lambda e: on_replace_all(),
                    c,
                    box=24,
                    disabled=not has_nav,
                ),
            ],
            spacing=Spacing.SM,
            tight=True,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )

    return ui.Container(
        visible=open,
        height=_PANEL_H + (_REPLACE_H if replace_open else 0),
        bgcolor=c.surface,
        border=ui.Border.all(1, c.link if focused else c.border),
        border_radius=Radius.XL,
        padding=ui.Padding.symmetric(horizontal=14, vertical=0),
        shadow=card_shadow(Elevation.OVERLAY, is_dark=is_dark)
        + (focus_ring(c.link, is_dark) if focused else []),
        alignment=ui.Alignment.CENTER_LEFT,
        content=ui.Column(
            controls=[search_row, replace_row],
            spacing=0,
            tight=True,
        ),
    )
