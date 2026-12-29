"""缩进工厂（从 views/editor.py 闭包抽取）。

闭包组：indent_or_outdent / indent_outward_lists / new_line_after

跨组依赖（通过 ctx 装配槽，调用时读取）：
- cursor_base / set_cursor（cursor 组）
- push_history（history 组）
- mark_dirty（共享）
- cursor_li / undo_push_pending（state 快照 / ref）

跨组依赖：
- outward_sel_ref / set_outward_sel（共享）

依赖项：
- parser（parse_markdown / reparse_line_atomic）
- models（BlockType）
- utils.segment_helpers（is_fence / line_raw）
- views._editor_helpers（_rebuild_list_prefix / _shift_cursor_off /
  _snap_indent_down / _snap_indent_up）
- views.editor._helpers（_inline_content / _next_line_raw /
  _LIST_INDENT_UNIT / _LIST_MAX_SPACES / _QUOTE_MAX_LEVEL）
"""

import cs_text_editor.parser as parser
from cs_text_editor.models.document import BlockType, Line
from cs_text_editor.utils.segment_helpers import (
    inner_prefix_segment,
    leading_prefix_len,
    quote_prefix_raw,
)
from cs_text_editor.utils.segment_helpers import line_raw as _line_raw
from cs_text_editor.views._editor_helpers import (
    _rebuild_list_prefix,
    _shift_cursor_off,
    _snap_indent_down,
    _snap_indent_up,
)
from cs_text_editor.views.editor._contracts import IndentEnv
from cs_text_editor.views.editor._helpers import (
    _LIST_INDENT_UNIT,
    _LIST_MAX_SPACES,
    _QUOTE_MAX_LEVEL,
    _inline_content,
    _next_line_raw,
)

# 高频编辑路径用原子化重解析（仅触发 1 次 observable 通知，替代 reparse_line 的 2-7 次）
_reparse_atomic = parser.reparse_line_atomic


def _list_indent_new_raw(line: Line, delta: int) -> tuple[str, int, int] | None:
    """列表行 Tab/Shift+Tab 后的新 raw 与前缀长度变化（纯计算）。

    返回 ``(new_raw, old_prefix_len, new_prefix_len)``；非列表行返回 None。
    单行光标缩进与多行 outward 选区缩进共用同一套层级规则：
    - delta > 0：缩进一级（+2 空格，上限 10 空格），有序列表序号重置为 1；
    - delta < 0：顶级列表项转为普通段落（移除标记，保留内容），否则降一级。
    """
    if line.block_type not in (BlockType.LIST_UO, BlockType.LIST_O):
        return None
    level = line.level or 0
    outer = quote_prefix_raw(line)
    inner = inner_prefix_segment(line)
    prefix_raw = (
        inner.raw
        if inner is not None
        else (line.segments[0].raw if line.segments else "")
    )
    old_prefix_len = leading_prefix_len(line)
    content = _inline_content(line)
    body = prefix_raw.lstrip()
    if delta > 0:
        new_level = _snap_indent_up(level, _LIST_INDENT_UNIT, _LIST_MAX_SPACES)
        new_prefix = _rebuild_list_prefix(
            new_level, body, line.block_type, line.task, line.checked, restart_num=True)
        return outer + new_prefix + content, old_prefix_len, len(outer) + len(new_prefix)
    if level <= 0:
        # 顶级列表项退为普通段落；提示卡内保留外层引用前缀（留在卡片正文）
        return outer + content, old_prefix_len, len(outer)
    new_level = _snap_indent_down(level, _LIST_INDENT_UNIT)
    new_prefix = _rebuild_list_prefix(
        new_level, body, line.block_type, line.task, line.checked, restart_num=False)
    return outer + new_prefix + content, old_prefix_len, len(outer) + len(new_prefix)


def build_indent(ctx: IndentEnv):
    """构造缩进闭包组。

    返回 dict[str, Callable]：
    indent_or_outdent / indent_outward_lists / new_line_after
    """

    def indent_or_outdent(delta: int):
        """Tab / Shift+Tab：列表缩进 / 引用层级（桌面端直觉式）。

        列表（无序 / 有序 / 任务）：
        - Tab：缩进一级（+2 空格，与 list_color_level 色阶一致），上限 10 空格（6 色）；
          有序列表缩进时序号重置为 1（嵌套子列表自然计数）。
        - Shift+Tab：减少缩进一级；顶级（0 空格）时转为普通段落（移除标记，保留内容）。
        引用：
        - Tab：增加一级嵌套（+1 个 > ），上限 6 级（6 色边框）。
        - Shift+Tab：减少一级；顶级（1 级）时转为普通段落。
        光标：保留在内容中的相对偏移（仅前缀长度变化时同步平移），自然丝滑。
        """
        if ctx.cursor_li is None:
            return
        li = ctx.cursor_li
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        raw = _line_raw(line)
        cur_off = ctx.cursor_base(len(raw))

        if line.block_type in (BlockType.LIST_UO, BlockType.LIST_O):
            plan = _list_indent_new_raw(line, delta)
            if plan is None:
                return
            new_raw, old_prefix_len, new_prefix_len = plan
            ctx.push_history()
            ctx.undo_push_pending.current = True
            _reparse_atomic(line, new_raw)
            ctx.mark_dirty()
            ctx.set_cursor(li, _shift_cursor_off(cur_off, old_prefix_len, new_prefix_len, len(new_raw)))
        elif line.block_type == BlockType.QUOTE:
            level = line.level or 1
            content = _inline_content(line)
            old_prefix_len = level * 2  # "> " * level

            if delta > 0:
                # Tab：增加一级嵌套，上限 6
                new_level = min(level + 1, _QUOTE_MAX_LEVEL)
                new_raw = "> " * new_level + content
                ctx.push_history()
                ctx.undo_push_pending.current = True
                _reparse_atomic(line, new_raw)
                ctx.mark_dirty()
                ctx.set_cursor(li, _shift_cursor_off(cur_off, old_prefix_len, new_level * 2, len(new_raw)))
            else:
                # Shift+Tab：降级或转段落
                if level <= 1:
                    # 顶级引用 → 普通段落
                    new_raw = content
                    ctx.push_history()
                    ctx.undo_push_pending.current = True
                    _reparse_atomic(line, new_raw)
                    ctx.mark_dirty()
                    ctx.set_cursor(li, _shift_cursor_off(cur_off, old_prefix_len, 0, len(new_raw)))
                else:
                    new_level = level - 1
                    new_raw = "> " * new_level + content
                    ctx.push_history()
                    ctx.undo_push_pending.current = True
                    _reparse_atomic(line, new_raw)
                    ctx.mark_dirty()
                    ctx.set_cursor(li, _shift_cursor_off(cur_off, old_prefix_len, new_level * 2, len(new_raw)))
        else:
            # 普通段落：Tab 插入 4 空格（Shift+Tab 无操作）
            if delta > 0:
                off = cur_off
                new_raw = raw[:off] + "    " + raw[off:]
                ctx.push_history()
                ctx.undo_push_pending.current = True
                _reparse_atomic(line, new_raw)
                ctx.mark_dirty()
                ctx.set_cursor(li, off + 4)
            else:
                # Shift+Tab 普通段落无操作，提前返回避免递增 focus_seq
                return
        # 递增 focus_seq 强制重聚焦：Tab/Shift+Tab 改变前缀但 cursor_li 不变时，
        # focus_cursor_field effect 不触发（依赖 cursor_li/nav_seq/focus_seq），
        # TextField 未重新聚焦 → 光标消失。与 set_block / _on_tap_line 一致。
        ctx.set_focus_seq(ctx.focus_seq + 1)

    def indent_outward_lists(delta: int) -> bool:
        """outward 选区跨行时 Tab/Shift+Tab：对选中范围内所有列表项统一调整层级。

        - 仅处理无序 / 有序 / 任务列表项，其余行（段落、引用、围栏块等）保持不动；
        - 选区尾部端点落在下一行行首（偏移 0）时，该行无字符被选中，不参与缩进；
        - 多行修改合并为一次历史记录与一次重渲染；
        - 选区端点随各行前缀长度变化同步平移，保留原始选区方向。
        返回是否实际产生了修改。
        """
        sel = ctx.outward_sel_ref.current
        if sel is None:
            return False
        a_li, a_off, b_li, b_off = sel
        if (a_li, a_off) > (b_li, b_off):
            a_li, a_off, b_li, b_off = b_li, b_off, a_li, a_off
        lines = ctx.document.lines
        if not (0 <= a_li < len(lines) and 0 <= b_li < len(lines)):
            return False
        end_li = b_li
        if end_li > a_li and b_off == 0:
            end_li -= 1
        # 先计算后修改：未实际变化的行不进入计划，无任何变化时不产生历史记录
        plans: dict[int, tuple[Line, str, int, int]] = {}
        for li in range(a_li, end_li + 1):
            line = lines[li]
            plan = _list_indent_new_raw(line, delta)
            if plan is None:
                continue
            new_raw, old_prefix_len, new_prefix_len = plan
            if new_raw == line.raw:
                continue
            plans[li] = (line, new_raw, old_prefix_len, new_prefix_len)
        if not plans:
            return False
        ctx.push_history()
        ctx.undo_push_pending.current = True
        for line, new_raw, _, _ in plans.values():
            # 逐行静默更新，末尾 document.notify() 统一触发唯一一次重渲染
            _reparse_atomic(line, new_raw, notify=False)
        ctx.document.notify()
        ctx.mark_dirty()

        def _map_off(li: int, off: int) -> int:
            plan = plans.get(li)
            if plan is None:
                return off
            _, new_raw, old_prefix_len, new_prefix_len = plan
            return _shift_cursor_off(off, old_prefix_len, new_prefix_len, len(new_raw))

        oa_li, oa_off, ob_li, ob_off = sel
        ctx.set_outward_sel((oa_li, _map_off(oa_li, oa_off), ob_li, _map_off(ob_li, ob_off)))
        return True

    def new_line_after(li: int):
        if not (0 <= li < len(ctx.document.lines)):
            return
        ctx.push_history()
        ctx.undo_push_pending.current = True
        new_raw = _next_line_raw(ctx.document.lines[li])
        new_line = parser.parse_markdown(new_raw).lines[0]
        ctx.document.lines = [*ctx.document.lines[:li + 1], new_line, *ctx.document.lines[li + 1:]]
        ctx.mark_dirty()
        ctx.set_cursor(li + 1, len(new_raw))

    return {
        "indent_or_outdent": indent_or_outdent,
        "indent_outward_lists": indent_outward_lists,
        "new_line_after": new_line_after,
    }
