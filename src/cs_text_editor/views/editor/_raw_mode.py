"""原文模式工厂（从 views/editor.py 闭包抽取）。

闭包组：toggle_raw / toggle_focus_mode / on_blur / on_cursor_focus /
suppress_blur_for_click / _on_raw_change

跨组依赖（通过 ctx 装配槽，调用时读取）：
- push_history（history 组）
- mark_dirty（共享）
- set_raw_draft / set_cursor_li / set_raw_mode（共享 state setter）
- raw_mode / raw_draft / undo_push_pending / selection_text_ref（共享 state/ref）
- suppress_blur（共享 ref）
- on_editor_focus（父组件回调）

依赖项：
- parser（serialize / parse_markdown）
- flet（ft.context.page）
"""

import ui

import cs_text_editor.parser as parser
from cs_text_editor.views._editor_helpers import (
    line_col_at_raw_offset,
    parse_draft_lines,
    raw_offset_at,
)
from cs_text_editor.views.editor._contracts import RawModeEnv


def build_raw_mode(ctx: RawModeEnv):
    """构造原文模式闭包组。

    返回 dict[str, Callable]：
    toggle_raw / toggle_focus_mode / on_blur / on_cursor_focus /
    suppress_blur_for_click / on_raw_change
    """

    def _view_anchor() -> tuple[str, float]:
        """切换前记下「视图锚点」（退出源码模式时照此把视图摆回原处）。

        光标在视口里（正常编辑场景）→ ("cursor", d)：d = 光标距视口顶的像素距离，
        退出时把光标所在行摆在离顶 d 处（＝该行在屏幕上的相对位置不变）。
        光标不在视口里（用户在别处阅读）→ ("line", top)：记住视口最上面那行，
        退出时把它贴回视口顶部（＝正在看的区域不变）。
        """
        li = ctx.cursor_li
        lines = ctx.document.lines
        if li is not None and 0 <= li < len(lines):
            try:
                y = ctx.estimate_line_offset(li) - ctx.scroll_offset_ref.current
            except Exception:
                y = -1.0
            viewport = ctx.viewport_h_ref.current or 0.0
            if viewport > 0 and 0.0 <= y <= viewport - 40.0:
                return ("cursor", y)
        top = ctx.get_top_line()
        return ("line", float(top if top is not None else 0))

    def toggle_raw():
        ctx.push_history()
        ctx.undo_push_pending.current = True
        if not ctx.raw_mode:
            ctx.set_raw_draft(parser.serialize(ctx.document))
            ctx.selection_text_ref.current = ""
            # 光标不变：所见即所得里的 (行, 行内偏移) → 整篇源码文本的同一偏移，
            # 作为源码 TextField 的一次性光标种子（selection + 聚焦滚动到光标）
            seed = raw_offset_at(ctx.document.lines, ctx.cursor_li, ctx.cursor_off)
            ctx.raw_caret_ref.current = seed
            # 视图不变：记住视图锚点，退出时恢复（见 _view_anchor）
            ctx.raw_view_anchor_ref.current = _view_anchor()
            ctx.set_raw_seed(seed)
            ctx.set_cursor_li(None)
            ctx.set_raw_mode(True)
        else:
            # 纯文本文档（.py/.txt…）回写时仍是「整篇一个代码块」，不能按
            # Markdown 解析（详见 views._editor_helpers.parse_draft_lines）
            new_lines = parse_draft_lines(ctx.document, ctx.raw_draft)
            ctx.document.lines = new_lines
            ctx.mark_dirty()
            ctx.set_raw_mode(False)
            # 光标不变：源码光标（整篇偏移）→ 新文档的 (行, 行内偏移)。
            # 宿主（editor）据此恢复光标 + 视图（effect 里滚动到锚点）。
            caret = ctx.raw_caret_ref.current
            if caret is not None:
                li, col = line_col_at_raw_offset(new_lines, caret)
                ctx.set_cursor(li, col)
                ctx.set_raw_exit_seq(ctx.raw_exit_seq + 1)

    def toggle_focus_mode():
        page = ui.context.page
        if page is None:
            return
        try:
            page.window.full_screen = not bool(page.window.full_screen)
            page.update()
        except Exception:
            pass

    def on_blur():
        """cursor TextField 失焦：若非抑制，退出光标编辑态。"""
        if ctx.suppress_blur.current:
            ctx.suppress_blur.current = False
            return
        # 不主动退出：保留光标位置（Typora 式，点击别处由 on_tap 处理）
        # 真实失焦（焦点移出编辑器）→ 通知父组件触发即时自动保存
        if ctx.on_editor_blur is not None:
            ctx.on_editor_blur()
        # 真实失焦 → 结束 IME 输入会话（rebuild=False：只清 mirror value / session，
        # 不重建 TextField → nav_seq 不递增 → 不会被聚焦 effect 立刻拉回焦点）。
        # 否则焦点回来时（切回窗口 / 点回编辑区）cursor TextField 里还留着刚输入的
        # value，Flutter 聚焦会把整段 value 选中 → 「先异常选中刚才编辑的内容」。
        ctx.end_input_session(rebuild=False)
        # 失焦 → 补全弹层让位（去点侧边栏 / 切标签 / 点另一窗口时弹层不该悬在原处）。
        # 先记下「未聚焦」：end_input_session 清空 cursor_field_value 会再触发一次
        # 补全刷新 effect，没有这道闸就会立刻把弹层重新弹回来。
        ctx.cursor_focused_ref.current = False
        ctx.completion_cancel()

    def on_cursor_focus():
        """cursor TextField 聚焦：通知父组件当前编辑器获得焦点（拆分视口跟踪 active pane）。"""
        ctx.cursor_focused_ref.current = True
        if ctx.on_editor_focus is not None:
            ctx.on_editor_focus()

    def suppress_blur_for_click():
        ctx.suppress_blur.current = True

    def _on_raw_change(value: str):
        """原文模式输入同步：更新草稿 + 重解析整篇 + 标脏。

        由 RawEditor 组件的 on_change 触发，文档同步逻辑集中在 editor 闭包，
        RawEditor 仅负责受控 TextField 的声明式构建。
        """
        ctx.set_raw_draft(value)
        # 按文档类型解析：纯文本文档 → 单代码块（行源码即正文），Markdown → 行结构
        ctx.document.lines = parse_draft_lines(ctx.document, value)
        ctx.mark_dirty()

    return {
        "toggle_raw": toggle_raw,
        "toggle_focus_mode": toggle_focus_mode,
        "on_blur": on_blur,
        "on_cursor_focus": on_cursor_focus,
        "suppress_blur_for_click": suppress_blur_for_click,
        "on_raw_change": _on_raw_change,
    }
