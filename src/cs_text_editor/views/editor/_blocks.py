"""块级格式工厂（从 views/editor.py 闭包抽取）。

闭包组：set_block / toggle_task / toggle_task_at_cursor /
format_task / format_table / change_lang

跨组依赖（通过 ctx 装配槽，调用时读取）：
- push_history / make_snapshot / maybe_push_history（history 组）
- cursor_base / set_cursor（cursor 组）
- mark_dirty（共享）
- outward_sel_ref / set_outward_sel（向外选区）
- secondary_cursors_ref / remap_secondary_cursors（多光标）

组内依赖（直接调用，不经 ctx）：
- toggle_task_at_cursor → toggle_task
- format_task → set_block
- format_table → set_block

依赖项：
- parser（reparse_line_atomic）
- models（BlockType / Line / Segment / SegType）
- utils.segment_helpers（is_fence / line_raw）
- utils.table_helpers（join_row）
- views._editor_helpers（_shift_cursor_off）
- views.editor._helpers（_inline_content / _RE_UO_MARKER / _make_code_line）
"""

import cs_text_editor.parser as parser
from cs_text_editor.config.settings import DEFAULT_CODE_BLOCK_LANG
from cs_text_editor.models.document import BlockType, Line, Segment, SegType
from cs_text_editor.utils.segment_helpers import (
    inner_prefix_segment,
    leading_prefix_len,
    quote_prefix_raw,
)
from cs_text_editor.utils.segment_helpers import is_fence as _is_fence
from cs_text_editor.utils.segment_helpers import line_raw as _line_raw
from cs_text_editor.utils.table_helpers import join_row
from cs_text_editor.views._editor_helpers import _shift_cursor_off
from cs_text_editor.views.editor._contracts import BlocksEnv
from cs_text_editor.views.editor._helpers import _RE_UO_MARKER, _inline_content, _make_code_line

# 高频编辑路径用原子化重解析（仅触发 1 次 observable 通知）
_reparse_atomic = parser.reparse_line_atomic

# 可按行批量转换的文本块类型（标题 / 列表 / 任务 / 引用 / 段落）。
# CODE / TABLE / MATH / HR / TOC 等多行或结构块保持单行语义，不随选区逐行复制。
_LINE_FORMAT_BLOCKS = (
    BlockType.PARAGRAPH,
    BlockType.HEADING,
    BlockType.LIST_UO,
    BlockType.LIST_O,
    BlockType.QUOTE,
)


def _prefix_raw_len(line: Line) -> int:
    """行首全部块级前缀段（引用 + 标题 / 列表标记）的长度。"""
    return leading_prefix_len(line)


def _line_block_plan(
    line: Line, block_type: BlockType, level: int, task: bool
) -> tuple[str, int, int] | None:
    """单行块级文本格式转换计划（纯计算）。

    返回 ``(new_raw, old_prefix_len, new_prefix_len)``；非行级文本块返回 None。
    单光标、多行 outward 选区、多光标共用同一套转换规则（单一真源）。

    提示卡正文行（``callout_role == "body"``）：保留外层引用前缀 ``> ``，
    只转换内层行级块——快捷键因此得到「卡片内嵌套」效果：
    ``> 文本`` + Ctrl+Shift+L → ``> - [ ] 文本``；嵌套列表再按 Ctrl+Q → ``> 文本``。
    """
    if block_type not in _LINE_FORMAT_BLOCKS:
        return None
    is_callout_body = getattr(line, "callout_role", "") == "body"
    outer = quote_prefix_raw(line) if is_callout_body else ""
    old_prefix_len = leading_prefix_len(line)
    content = _inline_content(line)
    if block_type == BlockType.HEADING:
        inner = "#" * level + " "
    elif block_type == BlockType.LIST_UO:
        indent_sp = (
            " " * (line.level or 0)
            if line.block_type in (BlockType.LIST_UO, BlockType.LIST_O)
            else ""
        )
        inner = indent_sp + ("- [ ] " if task else "- ")
    elif block_type == BlockType.LIST_O:
        indent_sp = (
            " " * (line.level or 0)
            if line.block_type in (BlockType.LIST_UO, BlockType.LIST_O)
            else ""
        )
        inner = f"{indent_sp}1. "
    elif block_type == BlockType.QUOTE:
        # 提示卡正文已在外层引用里：Ctrl+Q 退掉内层前缀、回到普通正文行
        inner = "" if is_callout_body else "> "
    else:
        inner = ""
    return outer + inner + content, old_prefix_len, len(outer) + len(inner)


def _bulk_protected(line: Line) -> bool:
    """批量块级转换跳过的结构行：围栏岛屿 / 元数据 / 分隔线不随选区改写。"""
    return (
        _is_fence(line)
        or line.block_type in (BlockType.FRONTMATTER, BlockType.HR)
    )


def _line_block_targets(ctx) -> tuple[list[int], bool]:
    """块级文本格式的目标行与批量上下文。

    优先级：多行 outward 选区（跳过落在下一行行首的尾部端点）→ 多光标所在行
    （主光标 + 副光标去重排序）→ 单光标 / 最近交互行。返回 ``(行号列表, 是否批量)``。
    """
    lines = ctx.document.lines
    n = len(lines)
    sel = ctx.outward_sel_ref.current if ctx.outward_sel_ref is not None else None
    if sel is not None:
        a_li, a_off, b_li, b_off = sel
        if (a_li, a_off) > (b_li, b_off):
            a_li, a_off, b_li, b_off = b_li, b_off, a_li, a_off
        if 0 <= a_li < n and 0 <= b_li < n:
            end_li = b_li
            if end_li > a_li and b_off == 0:
                end_li -= 1
            return list(range(a_li, end_li + 1)), True
        return [], True
    cursors = ctx.secondary_cursors_ref.current if ctx.secondary_cursors_ref is not None else None
    if cursors:
        target: set[int] = set()
        if ctx.cursor_li is not None and 0 <= ctx.cursor_li < n:
            target.add(ctx.cursor_li)
        for li, _, _ in cursors:
            if 0 <= li < n:
                target.add(li)
        return sorted(target), True
    li = ctx.cursor_li if ctx.cursor_li is not None else ctx.cursor_line
    if li is None or not (0 <= li < n):
        return [], False
    return [li], False


def _task_toggled_raw(line: Line) -> str:
    """任务列表项勾选状态切换后的新 raw（前缀长度不变）。

    提示卡正文里的嵌套任务行保留外层引用前缀，只改写内层任务标记。
    """
    outer = quote_prefix_raw(line)
    inner = inner_prefix_segment(line)
    prefix_raw = (
        inner.raw
        if inner is not None
        else (line.segments[0].raw if line.segments else "- ")
    )
    content = _inline_content(line)
    body = prefix_raw.lstrip()
    marker = m.group(1) if (m := _RE_UO_MARKER.match(body)) else "-"
    mark = " " if line.checked else "x"
    return outer + f"{' ' * (line.level or 0)}{marker} [{mark}] " + content


def build_blocks(ctx: BlocksEnv):
    """构造块级格式闭包组。

    返回 dict[str, Callable]：
    set_block / toggle_task / toggle_task_at_cursor /
    format_task / format_table / change_lang
    """

    def _format_line_blocks(block_type: BlockType, level: int, task: bool) -> None:
        """行级文本块批量转换（单光标 / 多光标 / 多行 outward 选区共用）。

        - 目标行：多行选区覆盖的行（尾部落在下一行行首的行不算）或多光标所在行；
        - 先计算全部计划再改文档，无实际变化不记历史、不重渲染；
        - 多行修改合并为一次历史记录与一次重渲染；
        - 选区端点与副光标随前缀长度变化平移，保留原始选区方向。
        """
        targets, bulk = _line_block_targets(ctx)
        if not targets:
            return
        lines = ctx.document.lines
        old_sel = ctx.outward_sel_ref.current if ctx.outward_sel_ref is not None else None
        primary_li: int | None = None
        primary_old_off: int | None = None
        if ctx.cursor_li is not None and 0 <= ctx.cursor_li < len(lines):
            primary_li = ctx.cursor_li
            primary_old_off = ctx.cursor_base(len(_line_raw(lines[primary_li])))
        elif old_sel is None and not bulk:
            primary_li = targets[0]
            primary_old_off = ctx.cursor_base(len(_line_raw(lines[primary_li])))

        plans: dict[int, tuple[Line, str, int, int, int]] = {}
        for li in targets:
            if not (0 <= li < len(lines)):
                continue
            line = lines[li]
            if bulk and _bulk_protected(line):
                continue
            plan = _line_block_plan(line, block_type, level, task)
            if plan is None:
                continue
            new_raw, old_prefix_len, new_prefix_len = plan
            old_raw = _line_raw(line)
            if new_raw == old_raw:
                continue
            plans[li] = (line, new_raw, old_prefix_len, new_prefix_len, len(new_raw))
        if not plans:
            # 按钮 / 菜单点击时 TextField 已失焦：即使无内容变化也保持光标可见
            if old_sel is None and primary_li is not None:
                if ctx.cursor_li is None and primary_old_off is not None:
                    ctx.set_cursor(primary_li, primary_old_off)
                ctx.set_focus_seq(ctx.focus_seq + 1)
            return

        ctx.push_history()
        ctx.undo_push_pending.current = True
        for line, new_raw, _, _, _ in plans.values():
            _reparse_atomic(line, new_raw, notify=False)
        ctx.document.notify()
        ctx.mark_dirty()

        def _map_off(li: int, off: int) -> int:
            plan = plans.get(li)
            if plan is None:
                return off
            _, _, old_prefix_len, new_prefix_len, new_raw_len = plan
            return _shift_cursor_off(off, old_prefix_len, new_prefix_len, new_raw_len)

        if old_sel is not None:
            oa_li, oa_off, ob_li, ob_off = old_sel
            ctx.set_outward_sel(
                (oa_li, _map_off(oa_li, oa_off), ob_li, _map_off(ob_li, ob_off))
            )
            return

        if ctx.secondary_cursors_ref is not None and ctx.secondary_cursors_ref.current:
            ctx.remap_secondary_cursors(_map_off)

        if primary_li is not None and primary_old_off is not None:
            if primary_li in plans:
                ctx.set_cursor(primary_li, _map_off(primary_li, primary_old_off))
            if primary_li in plans or ctx.cursor_li is not None:
                ctx.set_focus_seq(ctx.focus_seq + 1)

    def set_block(block_type: BlockType, level: int = 0, task: bool = False):
        """切换当前行块类型（Ctrl+0~6 / 工具栏）。

        纯文本文档（整篇一个代码块）一律忽略：文档只有这一个 CODE 行，
        把它改成标题 / 表格 / 段落会直接摧毁纯文本形态（保存时还会写成 Markdown），
        而用户在源码文件上按 Ctrl+1 的本意绝不是"把整个文件变成一行标题"。

        行级文本块（标题 / 列表 / 任务 / 引用 / 段落）在多行选区或多光标下
        对每个目标行都生效；表格 / 代码块 / 公式等多行结构块保持单行语义。
        """
        if getattr(ctx.document, "plain", False):
            return
        if block_type in _LINE_FORMAT_BLOCKS:
            _format_line_blocks(block_type, level, task)
            return
        li = ctx.cursor_li if ctx.cursor_li is not None else ctx.cursor_line
        if not (0 <= li < len(ctx.document.lines)):
            return
        ctx.push_history()
        ctx.undo_push_pending.current = True
        line = ctx.document.lines[li]
        # 记录旧前缀长度和光标位置（_reparse_atomic 前）
        old_prefix_len = _prefix_raw_len(line)
        old_off = ctx.cursor_base(len(_line_raw(line)))
        content = _inline_content(line)
        if block_type == BlockType.HEADING:
            new_raw = "#" * level + " " + content
        elif block_type == BlockType.LIST_UO:
            indent_sp = (
                " " * line.level
                if line.block_type in (BlockType.LIST_UO, BlockType.LIST_O)
                else ""
            )
            # task=True：转为任务列表项（- [ ] content）；默认 False 走普通无序列表
            prefix = "- [ ] " if task else "- "
            new_raw = indent_sp + prefix + content
        elif block_type == BlockType.LIST_O:
            indent_sp = (
                " " * line.level
                if line.block_type in (BlockType.LIST_UO, BlockType.LIST_O)
                else ""
            )
            new_raw = f"{indent_sp}1. " + content
        elif block_type == BlockType.QUOTE:
            new_raw = "> " + content
        elif block_type == BlockType.CODE:
            # CODE 是围栏岛屿（整行 ```\n...\n``` 合并为单编辑单元），不能用
            # _reparse_atomic：其普通块分支走 _build_line/_detect_block，而后者不
            # 识别围栏（围栏仅在 parse_markdown 全量解析时合并），会导致行停留在
            # PARAGRAPH（工具栏"代码块"按钮曾因此失效）。改用 _make_code_line
            # （基于 parse_markdown）整体替换，与 TABLE 一致的早返回模式。
            # 新建代码块默认语法为 Python（DEFAULT_CODE_BLOCK_LANG）。
            new_line = _make_code_line(DEFAULT_CODE_BLOCK_LANG, content)
            was_last = li == len(ctx.document.lines) - 1
            new_lines = [*ctx.document.lines[:li], new_line, *ctx.document.lines[li + 1:]]
            if was_last:
                # 末行生成代码块：在下方补一个空段落承接光标（Typora 式）。
                # 围栏块是岛屿、没有行内文本光标可落；代码块落在文档末行时
                # 下方没有行，光标就无处可去（点击下方空白 / Ctrl+End 都只能
                # 挤回代码块里），用户无法继续在代码块下方写内容。
                new_lines.append(parser.parse_markdown("").lines[0])
            ctx.document.lines = new_lines
            ctx.mark_dirty()
            # 退出光标编辑态，代码块待用户点击进入编辑（Typora 式）
            ctx.set_cursor_line(li)
            ctx.set_cursor_li(None)
            return
        elif block_type == BlockType.MATH:
            new_raw = f"$$\n{content}\n$$"
        elif block_type == BlockType.TABLE:
            # TABLE 是多行结构（header + sep + data 行），不能用 _reparse_atomic
            # （后者面向单行 CODE/MATH/HR），需直接切片替换 document.lines。
            # 当前行已是 TABLE 时静默返回（避免重复创建）。
            if line.block_type == BlockType.TABLE:
                return
            header_raw = join_row([content, ""])
            sep_raw = join_row(["---", "---"])
            data_raw = join_row(["", ""])

            def _mk_table_line(raw: str) -> Line:
                nl = Line(block_type=BlockType.TABLE, raw=raw)
                nl.segments = [Segment(SegType.TEXT, raw, raw)]
                return nl

            ctx.document.lines = [
                *ctx.document.lines[:li],
                _mk_table_line(header_raw),
                _mk_table_line(sep_raw),
                _mk_table_line(data_raw),
                *ctx.document.lines[li + 1 :],
            ]
            ctx.mark_dirty()
            # 退出光标编辑态，进入表格编辑态（TableView auto_focus 首格）
            ctx.set_cursor_line(li)
            ctx.set_cursor_li(None)
            ctx.set_table_focus_li(li)
            return
        elif block_type == BlockType.HR:
            new_raw = "---"
        else:
            new_raw = content
        _reparse_atomic(line, new_raw)
        ctx.mark_dirty()
        if block_type == BlockType.MATH:
            # 公式块：退出光标编辑态，自动进入公式编辑态（Typora 式：插入后立即可输入）
            ctx.set_cursor_line(li)
            ctx.set_cursor_li(None)
            ctx.math_edit_snapshot.current = ctx.make_snapshot()
            ctx.math_edit_changed.current = False
            ctx.math_focus_ref.current = li
            ctx.set_math_focus_li(li)
        elif block_type == BlockType.HR:
            # HR 创建后进入编辑态，光标在 --- 末尾（Typora 式：插入即可编辑）
            ctx.set_cursor_line(li)
            ctx.set_cursor(li, len(new_raw))
        elif block_type == BlockType.TOC:
            ctx.set_cursor_line(li)
            ctx.set_cursor_li(None)
        else:
            # 保持光标在内容部分的相对位置（Typora 式：切换标题/列表级别不跳到文字首部）
            new_line = ctx.document.lines[li]
            new_prefix_len = _prefix_raw_len(new_line)
            # 光标在内容部分的相对偏移（光标在前缀部分时视为 0）
            content_off = max(0, old_off - old_prefix_len)
            new_raw_len = len(_line_raw(new_line))
            new_off = min(new_prefix_len + content_off, new_raw_len)
            ctx.set_cursor(li, new_off)
            # 递增 focus_seq 强制重聚焦：行类型变化但 cursor_li 不变时，
            # focus_cursor_field effect 不触发（依赖 cursor_li/nav_seq/focus_seq），
            # 工具栏/快捷键点击已使 TextField 失焦 → 光标消失。与 _on_tap_line 一致。
            ctx.set_focus_seq(ctx.focus_seq + 1)

    # ============ 任务列表 ============
    def toggle_task(li: int):
        if not (0 <= li < len(ctx.document.lines)):
            return
        ctx.push_history()
        ctx.undo_push_pending.current = True
        line = ctx.document.lines[li]
        _reparse_atomic(line, _task_toggled_raw(line))
        ctx.mark_dirty()

    def toggle_task_at_cursor():
        """Alt+C：切换当前任务列表项的勾选状态。

        单光标：编辑态用 cursor_li；浏览态用 cursor_line（最近交互行）兜底，
        非任务行静默忽略。多行选区 / 多光标：对选区内每个任务列表项批量切换，
        合并为一次历史记录与一次重渲染。
        """
        targets, bulk = _line_block_targets(ctx)
        if not bulk:
            li = ctx.cursor_li if ctx.cursor_li is not None else ctx.cursor_line
            if li is None or not (0 <= li < len(ctx.document.lines)):
                return
            line = ctx.document.lines[li]
            if not line.task:
                return
            toggle_task(li)
            return
        lines = ctx.document.lines
        plans: dict[int, tuple[Line, str]] = {}
        for li in targets:
            if not (0 <= li < len(lines)):
                continue
            line = lines[li]
            if _bulk_protected(line) or not line.task:
                continue
            new_raw = _task_toggled_raw(line)
            if new_raw == _line_raw(line):
                continue
            plans[li] = (line, new_raw)
        if not plans:
            return
        ctx.push_history()
        ctx.undo_push_pending.current = True
        for line, new_raw in plans.values():
            _reparse_atomic(line, new_raw, notify=False)
        ctx.document.notify()
        ctx.mark_dirty()

    def format_task():
        """Ctrl+Shift+L：当前行转为任务列表项（- [ ] content）。

        复用 set_block 的 LIST_UO 分支 + task=True 标志，光标位置由
        set_block 末尾的重定位逻辑自动保持（前缀 2→6 字符自动处理）。
        """
        set_block(BlockType.LIST_UO, task=True)

    def format_table():
        """Ctrl+Alt+T：当前行转为 2×2 表格（1 表头 + 1 数据行）。

        复用 set_block 的 TABLE 分支：当前行内容作为表头第一列，创建后退出光标
        编辑态并进入表格编辑态（TableView auto_focus 表头首格）。
        """
        set_block(BlockType.TABLE)

    def change_lang(li: int, new_lang: str):
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if line.block_type != BlockType.CODE:
            return
        if getattr(ctx.document, "plain", False):
            # 纯文本文档：语言只影响高亮，正文（line.raw）就是文件内容，
            # **不能**重建成围栏形式（否则保存即把 ``` 写进源码文件）。
            ctx.maybe_push_history()
            line.lang = new_lang
            ctx.mark_dirty()
            return
        ctx.maybe_push_history()
        line.lang = new_lang
        code = line.segments[0].text if line.segments else ""
        full = f"```{new_lang}\n{code}\n```" if code else f"```{new_lang}\n```"
        _reparse_atomic(line, full)
        ctx.mark_dirty()

    return {
        "set_block": set_block,
        "toggle_task": toggle_task,
        "toggle_task_at_cursor": toggle_task_at_cursor,
        "format_task": format_task,
        "format_table": format_table,
        "change_lang": change_lang,
    }
