"""围栏岛屿（CODE/MATH/TABLE）编辑处理器工厂（从 views/editor.py 闭包抽取）。

闭包组：on_change_code / on_code_focus / on_code_blur / on_code_selection /
handle_code_backspace / handle_code_exit /
on_change_math / on_math_focus / on_math_blur /
on_change_cell / on_table_op / on_table_focus / on_table_blur

围栏岛屿自管理独立可编辑控件，不进入光标级 Stack，不参与光标导航/合并。
代码块/公式块采用"聚焦时取快照、首次修改时入栈"的防抖策略，整个编辑会话
仅占一个撤销条目；表格操作则在操作前整体 push_history。

跨组依赖（通过 ctx 装配槽）：
- history 组：make_snapshot / push_history / maybe_push_history
- 共享：mark_dirty
- cursor 组：set_cursor_li / set_math_focus_li / set_table_focus_li

依赖项：
- models（BlockType / Line / Segment / SegType）
- utils.segment_helpers（is_fence / line_raw）
- utils.table_helpers（ALIGN_RE / align_marker / join_row / split_row）
- views._editor_helpers（_table_cells）
"""


import cs_text_editor.parser as parser
from cs_text_editor.models.document import BlockType, Line, Segment, SegType
from cs_text_editor.utils.segment_helpers import line_raw as _line_raw
from cs_text_editor.utils.table_helpers import ALIGN_RE, align_marker, join_row
from cs_text_editor.views._editor_helpers import _table_cells
from cs_text_editor.views.editor._contracts import FenceEnv
from cs_text_editor.views.native_scope import release_foreign_focus

# 高频编辑路径用原子化重解析（仅触发 1 次 observable 通知）
_reparse_atomic = parser.reparse_line_atomic

# 非文本编辑行的岛屿块类型：代码块边界跳出时，相邻行若为岛屿块（无行内
# 文本光标可落），视为"无行"处理——在代码块前/后创建新空段落行承接光标。
# HR 走普通文本路径（激活态显示 --- 源码 + 光标），可正常承载光标，不在此列。
_ISLAND_BLOCK_TYPES: tuple[BlockType, ...] = (
    BlockType.CODE,
    BlockType.MATH,
    BlockType.TOC,
    BlockType.TABLE,
    BlockType.FRONTMATTER,
)


def _is_island_line(line: Line) -> bool:
    """是否岛屿块行（无行内文本光标可落，需跳过/新建行承接）。"""
    return line.block_type in _ISLAND_BLOCK_TYPES


def build_fence(ctx: FenceEnv):
    """构造围栏岛屿（CODE/MATH/TABLE）编辑处理器闭包组。

    返回 dict[str, Callable]：
    on_change_code / on_code_focus / on_code_blur / on_code_selection /
    handle_code_backspace / handle_code_exit /
    on_change_math / on_math_focus / on_math_blur /
    on_change_cell / on_table_op / on_table_focus / on_table_blur
    """

    # ============ 代码块 / YAML 前置元数据 ============
    def on_change_code(li: int, value: str) -> None:
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if line.block_type not in (BlockType.CODE, BlockType.FRONTMATTER):
            return
        old_text = line.segments[0].text if line.segments else ""
        if old_text == value:
            return
        # 撤销历史：修改前捕获/推入快照（必须在修改 line 之前执行）。
        # 聚焦会话（字段聚焦）：首次修改推入聚焦快照，整个会话只占一个撤销条目；
        # 撤销/重做后聚焦快照被清空，此处惰性重新捕获，保证继续编辑仍可撤销。
        # 未聚焦的离散操作（×删除/拖拽排序/粘贴行/剪切行等，无聚焦快照）：
        # 惰性捕获修改前状态并推入，每次操作独立撤销条目，修复 Ctrl+Z 无效。
        if not ctx.restoring.current:
            if ctx.code_focus_ref.current == li:
                if ctx.code_edit_snapshot.current is None:
                    ctx.code_edit_snapshot.current = ctx.make_snapshot()
                    ctx.code_edit_changed.current = False
                if not ctx.code_edit_changed.current:
                    ctx.history_ref.current.push(ctx.code_edit_snapshot.current)
                    ctx.code_edit_changed.current = True
            else:
                ctx.history_ref.current.push(ctx.make_snapshot())
        # 应用修改
        if line.block_type == BlockType.CODE:
            line.segments[0].text = value
            line.segments[0].raw = value
            # 纯文本文档（.py/.txt/…）：整篇就是一个代码块，**行源码即正文本身**。
            # 这里若照常套 ``` 围栏，保存时围栏会被写进源码文件（打开 .py 全是
            # ``` 的那次事故就是这么来的）；行数也不会变——围栏只是 raw 的前后缀。
            line.raw = (
                value
                if getattr(ctx.document, "plain", False)
                else f"```{line.lang}\n{value}\n```"
            )
        else:
            line.segments[0].text = value
            line.segments[0].raw = value
            line.raw = f"---\n{value}\n---" if value else "---\n---"
        if not ctx.document.dirty:
            ctx.mark_dirty()

    def on_code_focus(li: int) -> None:
        # 编辑器侧的输入面（代码块 / 公式 / 表格）拿到键盘焦点 = 回到编辑器域：
        # 释放可能残留的外部输入焦点域 token（文档搜索框 / 侧边栏搜索框），
        # 否则代码块里的 Backspace / Tab 缩进会被外部域门控挡掉。
        release_foreign_focus(ctx.native_input_ref)
        # 同一行重复聚焦不重启撤销会话：代码块组件按 Tab 插入缩进后，需要把被 Flutter
        # 焦点遍历带走的焦点收回（组件内已抑制这次失焦，未清理聚焦态），随后编辑框会再
        # 送来一次 on_focus。此时若重新捕获快照，整个编辑会话就会多占一个撤销条目，
        # 破坏"一个聚焦会话 = 一个撤销条目"的防抖语义。
        if ctx.code_focus_ref.current == li:
            return
        ctx.code_focus_ref.current = li
        # 代码块/frontmatter 聚焦时退出光标编辑态
        if ctx.cursor_li is not None:
            ctx.suppress_blur.current = True
            ctx.set_cursor_li(None)
        # 保存聚焦时的快照，用于失焦时与修改前比较
        ctx.code_edit_snapshot.current = ctx.make_snapshot()
        ctx.code_edit_changed.current = False
        # 重置光标/选区跟踪（首次聚焦尚无 on_selection_change 事件）
        if getattr(ctx, "code_caret_ref", None) is not None:
            ctx.code_caret_ref.current = None

    def on_code_blur(li: int) -> None:
        if ctx.code_focus_ref.current == li:
            ctx.code_focus_ref.current = None
        # 代码块/frontmatter 失焦时：清理状态
        # 注意：快照已在第一次修改时推入历史，此处不再重复推入
        ctx.code_edit_snapshot.current = None
        ctx.code_edit_changed.current = False
        if getattr(ctx, "code_caret_ref", None) is not None:
            ctx.code_caret_ref.current = None

    def on_code_selection(li: int, e) -> None:
        """代码块编辑框光标/选区变化：记录 (value, base, extent) 供边界跳出检测。

        value 取编辑框内部全文（与 selection 偏移同一坐标系）；
        base/extent 为选区两端偏移（折叠光标时二者相等）。记录到
        ctx.code_caret_ref，KeyDispatcher 收到方向键时据此判定是否在代码块
        边界（第一行 / 首行行首 / 最后一行 / 末行行尾）。
        """
        if ctx.code_focus_ref.current != li:
            return
        try:
            control = getattr(e, "control", None)
            value = getattr(control, "value", None)
            if value is None:
                value = ""
            sel = getattr(e, "selection", None)
            base = getattr(sel, "base_offset", 0)
            extent = getattr(sel, "extent_offset", 0)
        except Exception:
            return
        if getattr(ctx, "code_caret_ref", None) is not None:
            ctx.code_caret_ref.current = (value, base, extent)

    def handle_code_exit(norm: str) -> bool:
        """代码块边界方向键：光标跳出代码块（Typora 式）。

        触发场景（代码块编辑框聚焦时 KeyDispatcher 检测到方向键）：
        - ↑：光标在第一行 → 跳出到代码块上一行行尾
        - ←：光标在第一行行首 → 跳出到上一行行尾（换行回绕）
        - ↓：光标在最后一行 → 跳出到下一行行首
        - →：光标在最后一行行尾 → 跳出到下一行行首（换行回绕）
        若代码块前/后无行（或相邻行同为岛屿块），则创建新空段落行承接光标。

        反向（代码块外 → 内）在 views/editor/_navigation.py 的 `_move_vline`：
        ↓ 在代码块上一行、↑ 在代码块下一行时，光标直接进入代码块。两个方向
        都只负责"算出行与偏移"，进入编辑态由 code_block 组件自己完成。

        返回 True 已处理（消费按键），False 未处理（非边界 / 有选区 / 表格 / 公式聚焦，
        继续放行原生编辑框导航）。
        """
        if norm not in ("arrowup", "arrowleft", "arrowdown", "arrowright"):
            return False
        # 纯文本文档：整篇只有这一个代码块，没有"相邻行"可跳。放行给原生编辑框
        # （在首行按 ↑ / 末行按 ↓ 就是停在原地），也避免在文件里凭空插入空段落行。
        if getattr(ctx.document, "plain", False):
            return False
        li = ctx.code_focus_ref.current
        if li is None or getattr(ctx, "code_caret_ref", None) is None:
            return False
        if not (0 <= li < len(ctx.document.lines)):
            return False
        line = ctx.document.lines[li]
        if line.block_type not in (BlockType.CODE, BlockType.FRONTMATTER):
            return False
        caret = ctx.code_caret_ref.current
        if not caret:
            return False
        _value, base, extent = caret
        # 文本以**文档**为唯一真相：`code_caret_ref[0]` 是编辑框控件上一个渲染周期的
        # value，flet 不会把客户端输入回写进控件属性；用它分行会拿到偏旧的行结构，
        # 光标恰好落在刚输入/删除的换行附近时就会误判"是否在首行/末行"。
        # 偏移仍来自客户端事件（那是唯一来源），越界一律钳制。
        value = line.segments[0].text if line.segments else ""
        # 有选区（Shift+方向键扩展中）：交给原生控件处理，不拦截
        if base != extent:
            return False
        pos = max(0, min(int(base), len(value)))
        code_lines = value.split("\n")
        # 定位光标所在行 / 列（offset → (line_idx, col)）
        line_idx = 0
        col = pos
        acc = 0
        for i, ln in enumerate(code_lines):
            if pos <= acc + len(ln):
                line_idx = i
                col = pos - acc
                break
            acc += len(ln) + 1
        else:
            line_idx = len(code_lines) - 1
            col = len(code_lines[line_idx]) if code_lines else 0
        last_idx = len(code_lines) - 1
        last_len = len(code_lines[last_idx]) if code_lines else 0

        # 边界判定
        if norm == "arrowup":
            if line_idx != 0:
                return False
        elif norm == "arrowleft":
            if line_idx != 0 or col != 0:
                return False
        elif norm == "arrowdown":
            if line_idx != last_idx:
                return False
        else:  # arrowright
            if line_idx != last_idx or col != last_len:
                return False

        # 执行跳出：上一行行尾 / 下一行行首；无可用相邻行则创建新空段落行
        doc_lines = ctx.document.lines
        if norm in ("arrowup", "arrowleft"):
            target = li - 1
            if target >= 0 and not _is_island_line(doc_lines[target]):
                target_li, target_off = target, len(_line_raw(doc_lines[target]))
            else:
                ctx.push_history()
                ctx.undo_push_pending.current = True
                new_line = Line(block_type=BlockType.PARAGRAPH, raw="")
                new_line.segments = [Segment(SegType.TEXT, "", "")]
                doc_lines.insert(li, new_line)
                ctx.document.notify()
                ctx.mark_dirty()
                target_li, target_off = li, 0
        else:
            target = li + 1
            if target < len(doc_lines) and not _is_island_line(doc_lines[target]):
                target_li, target_off = target, 0
            else:
                ctx.push_history()
                ctx.undo_push_pending.current = True
                new_line = Line(block_type=BlockType.PARAGRAPH, raw="")
                new_line.segments = [Segment(SegType.TEXT, "", "")]
                doc_lines.insert(li + 1, new_line)
                ctx.document.notify()
                ctx.mark_dirty()
                target_li, target_off = li + 1, 0

        # 清理代码块聚焦态（防编辑框失焦时序竞争 + 后续按键路由误判），
        # 模拟 on_code_blur 的清理，与 handle_code_backspace 一致
        ctx.code_focus_ref.current = None
        ctx.code_edit_snapshot.current = None
        ctx.code_edit_changed.current = False
        if getattr(ctx, "code_caret_ref", None) is not None:
            ctx.code_caret_ref.current = None
        ctx.suppress_blur.current = True
        ctx.set_cursor(target_li, target_off)
        return True

    def handle_code_backspace(li: int) -> bool:
        """空代码块/空 frontmatter Backspace 删除：替换为空白段落行（Typora 式）。

        返回 True 表示已处理（消费 Backspace，阻止传给原生编辑框）；
        False 表示未处理（非空块 / 非代码块/frontmatter / 越界，继续走原生删除）。

        触发场景：代码块编辑框聚焦时全局 KeyDispatcher 检测到 BackSpace，
        先尝试本函数；若块内容为空（含仅空白字符）则整体删除。
        删除后进入段落编辑态（光标定位到行首），与 set_block 的早返回模式一致。
        """
        if not (0 <= li < len(ctx.document.lines)):
            return False
        # 纯文本文档：删掉这个块 = 删掉整个文档结构（没有别的行承接光标）。
        # 清空内容由编辑框自身的删除处理，这里绝不整体替换成空段落。
        if getattr(ctx.document, "plain", False):
            return False
        line = ctx.document.lines[li]
        if line.block_type not in (BlockType.CODE, BlockType.FRONTMATTER):
            return False
        # 块内容为空（含仅空白字符）才触发整体删除
        code = line.segments[0].text if line.segments else ""
        if code.strip():
            return False
        # 替换为空白段落行（保持光标行位置），push_history 记录删除前状态供撤销
        ctx.push_history()
        ctx.undo_push_pending.current = True
        new_line = Line(block_type=BlockType.PARAGRAPH, raw="")
        new_line.segments = [Segment(SegType.TEXT, "", "")]
        ctx.document.lines = [*ctx.document.lines[:li], new_line, *ctx.document.lines[li + 1:]]
        ctx.mark_dirty()
        # 清理代码块聚焦状态（模拟 on_code_blur 的清理，防止编辑框卸载时
        # on_blur 未触发导致 code_focus_ref 残留，_native_field_focused 误判）
        ctx.code_focus_ref.current = None
        ctx.code_edit_snapshot.current = None
        ctx.code_edit_changed.current = False
        if getattr(ctx, "code_caret_ref", None) is not None:
            ctx.code_caret_ref.current = None
        # 进入段落编辑态（光标定位到行首）；suppress_blur 防编辑框卸载
        # 级联 blur 干扰新聚焦的 cursor TextField
        ctx.suppress_blur.current = True
        ctx.set_cursor(li, 0)
        return True

    # ============ 块级公式 ============
    def on_change_math(li: int, value: str) -> None:
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if line.block_type != BlockType.MATH:
            return
        old_text = line.segments[0].text if line.segments else ""
        if old_text == value:
            return
        # 更新公式源码：segments[0].text/raw 同步，line.raw 重建为 $$\n...\n$$
        line.segments[0].text = value
        line.segments[0].raw = value
        line.raw = f"$$\n{value}\n$$"
        # 公式编辑防抖：第一次修改时将快照推入历史，整个编辑会话只占一个撤销条目
        if (
            not ctx.math_edit_changed.current
            and ctx.math_edit_snapshot.current is not None
            and not ctx.restoring.current
        ):
            ctx.history_ref.current.push(ctx.math_edit_snapshot.current)
        ctx.math_edit_changed.current = True
        if not ctx.document.dirty:
            ctx.mark_dirty()

    def on_math_focus(li: int) -> None:
        release_foreign_focus(ctx.native_input_ref)
        ctx.math_focus_ref.current = li
        ctx.set_math_focus_li(li)
        # 公式聚焦时退出光标编辑态
        if ctx.cursor_li is not None:
            ctx.suppress_blur.current = True
            ctx.set_cursor_li(None)
        # 保存聚焦时的快照，用于首次修改时推入历史
        ctx.math_edit_snapshot.current = ctx.make_snapshot()
        ctx.math_edit_changed.current = False

    def on_math_blur(li: int) -> None:
        if ctx.math_focus_ref.current == li:
            ctx.math_focus_ref.current = None
        ctx.set_math_focus_li(None)
        # 公式失焦时：清理状态（快照已在首次修改时推入历史）
        ctx.math_edit_snapshot.current = None
        ctx.math_edit_changed.current = False

    # ============ 表格 ============
    def on_change_cell(li: int, cell_idx: int, value: str) -> None:
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if line.block_type != BlockType.TABLE:
            return
        cells = _table_cells(line)
        if cell_idx < len(cells):
            if cells[cell_idx] == value:
                return
            cells[cell_idx] = value
        new_raw = join_row(cells)
        line.raw = new_raw
        if line.segments:
            line.segments[0].text = new_raw
            line.segments[0].raw = new_raw
        ctx.maybe_push_history()
        if not ctx.document.dirty:
            ctx.mark_dirty()

    def on_table_op(op: str, params: dict) -> None:
        ctx.push_history()
        ctx.undo_push_pending.current = True
        lines = list(ctx.document.lines)

        def _find_table_start_from_li(li: int) -> int:
            if not (0 <= li < len(lines)):
                return li
            j = li
            while j > 0 and lines[j - 1].block_type == BlockType.TABLE:
                j -= 1
            return j

        ts = params.get("table_start")
        if ts is None:
            ref_li = params.get("after_li", params.get("li", 0))
            ts = _find_table_start_from_li(ref_li)

        def _find_table_range(start: int) -> tuple[int, int]:
            i = start
            while i < len(lines) and lines[i].block_type == BlockType.TABLE:
                i += 1
            return start, i - 1

        def _find_sep_line(start: int) -> int:
            if start + 1 < len(lines) and lines[start + 1].block_type == BlockType.TABLE:
                cells = [c.strip() for c in lines[start + 1].raw.strip().strip("|").split("|")]
                if all(c and ALIGN_RE.fullmatch(c) for c in cells):
                    return start + 1
            return start + 1

        def _rebuild_table_line(idx: int, new_raw: str) -> None:
            new_line = Line(block_type=BlockType.TABLE, raw=new_raw)
            new_line.segments = [Segment(SegType.TEXT, new_raw, new_raw)]
            lines[idx] = new_line

        if op == "add_row":
            after_li = params["after_li"]
            col_count = params["col_count"]
            new_raw = "| " + " | ".join([""] * col_count) + " |"
            new_line = Line(block_type=BlockType.TABLE, raw=new_raw)
            new_line.segments = [Segment(SegType.TEXT, new_raw, new_raw)]
            lines.insert(after_li + 1, new_line)
            ctx.document.lines = lines
            ctx.mark_dirty()
        elif op == "delete_row":
            li = params["li"]
            ts2, te2 = _find_table_range(ts)
            sep = _find_sep_line(ts2)
            data_indices = [i for i in range(ts2, te2 + 1) if i != ts2 and i != sep]
            if li in data_indices and len(data_indices) > 1:
                del lines[li]
                ctx.document.lines = lines
                ctx.mark_dirty()
        elif op == "clear_row":
            li = params["li"]
            if 0 <= li < len(lines):
                cells = _table_cells(lines[li])
                _rebuild_table_line(li, join_row([""] * len(cells)))
                ctx.document.lines = lines
                ctx.mark_dirty()
        elif op == "add_col":
            ts2, te2 = _find_table_range(ts)
            col_idx = params["col_idx"]
            sep_li = _find_sep_line(ts2)
            for i in range(ts2, te2 + 1):
                cells = _table_cells(lines[i])
                if i == sep_li:
                    cells.insert(col_idx, "---")
                else:
                    cells.insert(col_idx, "")
                _rebuild_table_line(i, join_row(cells))
            ctx.document.lines = lines
            ctx.mark_dirty()
        elif op == "delete_col":
            ts2, te2 = _find_table_range(ts)
            col_idx = params["col_idx"]
            for i in range(ts2, te2 + 1):
                cells = _table_cells(lines[i])
                if 0 <= col_idx < len(cells):
                    del cells[col_idx]
                _rebuild_table_line(i, join_row(cells))
            ctx.document.lines = lines
            ctx.mark_dirty()
        elif op == "set_align":
            ts2, te2 = _find_table_range(ts)
            col_idx = params["col_idx"]
            align = params["align"]
            sep_li = _find_sep_line(ts2)
            cells = _table_cells(lines[sep_li])
            if 0 <= col_idx < len(cells):
                # align 为语义字符串（"left"/"center"/"right"），需转为 Markdown
                # 对齐标记（"---"/":---:"/"---:"）写入分隔行。直接写 "center"
                # 不匹配 _ALIGN_RE，下次解析该行会被当作数据行，导致"在下方单元格
                # 写入了 center 字符"且对齐失效。
                cells[col_idx] = align_marker(align)
            _rebuild_table_line(sep_li, join_row(cells))
            ctx.document.lines = lines
            ctx.mark_dirty()
        elif op == "delete_table":
            # 整表删除（工具栏垃圾桶 / 右键菜单「删除表格」）。
            # 表格是**多行**结构：直接删干净会让原位置没有任何可落光标的块 ——
            # 光标行、滚动定位、`_snap_window` 都会指向一个不存在的行。故与
            # `handle_code_backspace` 删空代码块同款：替换为一行空段落承接光标。
            ts2, te2 = _find_table_range(ts)
            blank = Line(block_type=BlockType.PARAGRAPH, raw="")
            blank.segments = [Segment(SegType.TEXT, "", "")]
            lines[ts2 : te2 + 1] = [blank]
            ctx.document.lines = lines
            ctx.mark_dirty()
            # 清理表格聚焦状态：`table_focus_li` 若仍指向已消失的表，KeyDispatcher
            # 会继续把 Tab / 方向键路由给不存在的表格（`table_nav_ref` 闭包读过期
            # 的行号），表现为"按 Tab 没反应"。
            ctx.set_table_focus_li(None)
            # 进入段落编辑态（光标落在承接行行首）；suppress_blur 防表格编辑框
            # 卸载时级联 blur 干扰新聚焦的光标框（与删空代码块同一处收尾）。
            ctx.suppress_blur.current = True
            ctx.set_cursor(ts2, 0)

    def on_table_focus() -> None:
        release_foreign_focus(ctx.native_input_ref)
        ctx.maybe_push_history()

    def on_table_blur() -> None:
        ctx.undo_push_pending.current = True
        # 清空表格聚焦 state：退出表格编辑态，恢复全局快捷键（_native_field_focused）
        ctx.set_table_focus_li(None)

    return {
        "on_change_code": on_change_code,
        "on_code_focus": on_code_focus,
        "on_code_blur": on_code_blur,
        "on_code_selection": on_code_selection,
        "handle_code_backspace": handle_code_backspace,
        "handle_code_exit": handle_code_exit,
        "on_change_math": on_change_math,
        "on_math_focus": on_math_focus,
        "on_math_blur": on_math_blur,
        "on_change_cell": on_change_cell,
        "on_table_op": on_table_op,
        "on_table_focus": on_table_focus,
        "on_table_blur": on_table_blur,
    }
