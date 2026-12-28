"""提示卡交互工厂：标题点击切换展开 / 收起（纯阅读状态，不改文件）。

跨组依赖（通过 ctx 装配槽 / 状态，调用时读取）：
- document（props）：当前文档行（读提示卡首行的默认折叠标记 / 卡片范围）
- callout_flips / set_callout_flips（state）：{首行 uid: (fold_default, collapsed)}
- cursor_li / set_cursor（state）：收起时若光标在卡片正文里，先退出编辑
- outward_sel_ref / set_outward_sel：收起时清除可能跨到隐藏正文的向外选区

设计要点：
- 折叠状态**不写回文档**：不 push_history、不 mark_dirty，序列化结果恒等于原文；
- 状态记录为 ``(fold_default, collapsed)``：用户改了首行 `-` 标记后旧记录自动失效
  （`callout.resolve_collapsed`），不会出现过期翻转把卡片错误收起；
- 每次切换顺手清理已不存在的首行 uid，记录规模恒 ≤ 当前提示卡数量。
"""

from collections.abc import Callable
from typing import Any

from cs_markdown_editor.callout import effective_collapsed, toggle_collapsed_state
from cs_markdown_editor.views.editor._contracts import CalloutEnv


def build_callout(ctx: CalloutEnv) -> dict[str, Callable[..., Any]]:
    """构造提示卡交互闭包。"""

    def on_callout_toggle(li: int) -> None:
        """切换 li 行（提示卡首行）的展开 / 收起状态。"""
        lines = ctx.document.lines
        if not (0 <= li < len(lines)):
            return
        header = lines[li]
        if getattr(header, "callout_role", "") != "header":
            return
        header_uid = int(getattr(header, "callout_header_uid", -1))
        fold_default = bool(getattr(header, "callout_fold", False))
        flips = ctx.callout_flips or {}
        # 以「当前可见的收起态」取反：光标正停在正文里时卡片被自动展开（可见=展开），
        # 点击标题应得到收起，而不是把默认折叠标记再"展开"一次。
        current = effective_collapsed(
            lines, li, cursor_li=ctx.cursor_li, flips=flips
        )
        new_state = toggle_collapsed_state(fold_default, current)
        # 清理已不存在的首行 uid（记录规模恒 ≤ 当前提示卡数量），再写入新状态。
        alive = {
            int(getattr(line, "callout_header_uid", -1))
            for line in lines
            if getattr(line, "callout_role", "") == "header"
        }
        new_flips = {uid: state for uid, state in flips.items() if uid in alive}
        new_flips[header_uid] = new_state
        ctx.set_callout_flips(new_flips)
        if new_state[1]:
            # 收起了：若光标正停在卡片正文行（此前被"光标在正文 → 自动展开"撑着），
            # 先退出编辑并清除向外选区，让收起立即生效。
            end = int(getattr(header, "callout_end", li))
            cursor_li = ctx.cursor_li
            if cursor_li is not None and li < cursor_li <= end:
                ctx.set_cursor(None, 0)
            if ctx.outward_sel_ref.current is not None:
                ctx.set_outward_sel(None)

    return {"on_callout_toggle": on_callout_toggle}