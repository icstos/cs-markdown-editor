"""光标核心工厂（IME 核心组，紧耦合不拆散）。

闭包组：_end_input_session / _set_cursor / _cursor_base / _on_tap_line /
_on_tap_doc_end / handle_char_input / handle_paste / backspace_core /
delete_core / on_submit

跨组依赖（通过 ctx 装配槽，调用时读取）：
- push_history / push_line_edit（history 组）
- handle_outward_delete（outward 组）
- set_outward_sel（共享）
- ensure_visible（scroll 组）
- mark_dirty（共享）

硬约束：
- cursor_ref 必须是 use_ref（非 state），避免重渲染打断 IME
- cursor TextField value=cursor_field_value（非空镜像），重渲染时 Flet 同步到
  Flutter 端保留 IME 内部状态（Phase 0 验证：value="" 会被同步清空打断 IME）
- nav_seq 仅在撤销/重做/光标移动/会话结束时递增（同行输入不递增以保 IME 组合态）
- IME 热路径必须用 _reparse_atomic（仅 1 次 observable 通知）

依赖项：
- parser（parse_markdown / reparse_line_atomic）
- models（BlockType）
- utils.segment_helpers（is_fence / line_raw）
- views._editor_helpers（_fix_ime_doubling）
- views.editor._helpers（_next_line_raw / _RE_O_PREFIX / _RE_FENCE_TRIGGER / _make_code_line）
"""

import asyncio
import contextlib
import time

import ui

import cs_text_editor.parser as parser
from cs_text_editor.config.settings import DEFAULT_CODE_BLOCK_LANG
from cs_text_editor.models.document import BlockType
from cs_text_editor.services.paste_normalize import normalize_pasted_markdown
from cs_text_editor.styles import block_text_size
from cs_text_editor.utils.segment_helpers import (
    inner_prefix_segment,
    leading_prefix_len,
    leading_prefix_segments,
    quote_prefix_raw,
)
from cs_text_editor.utils.segment_helpers import is_fence as _is_fence
from cs_text_editor.utils.segment_helpers import line_raw as _line_raw
from cs_text_editor.views._editor_helpers import (
    _fix_ime_doubling,
    _rebuild_list_prefix,
    _snap_indent_down,
    split_line_clipboard,
)
from cs_text_editor.views.editor._contracts import CursorEnv
from cs_text_editor.views.editor._helpers import (
    _LIST_INDENT_UNIT,
    _RE_FENCE_TRIGGER,
    _RE_O_PREFIX,
    _RE_UO_MARKER,
    _inline_content,
    _make_code_line,
    _next_line_raw,
)
from cs_text_editor.views.native_scope import release_foreign_focus

# 高频编辑路径用原子化重解析（仅触发 1 次 observable 通知）
_reparse_atomic = parser.reparse_line_atomic

# 同行移动脉冲节流窗口（秒）：Flutter 光标闪烁半周期约 250ms，窗口内只重建
# 一次 TextField 即可保证光标始终处于可见相位；长按/连击方向键时不逐键重建
# （逐键仅更新位置渲染），显著降低 TextField 销毁重建与焦点往返开销。
_CURSOR_PULSE_INTERVAL = 0.25
# 模块级别名：测试可 patch（views.editor._cursor._monotonic）控制节流时间
_monotonic = time.monotonic


def _vline_signature(ctx, line, off: int) -> tuple[int, int] | None:
    """激活行视觉行签名 (num_vlines, cursor_vline_idx)；围栏块返回 None。

    与渲染层/光标层共用 _line_visual_layout（换行点天然一致），用于检测编辑使
    行的视觉行数或光标所在视觉行变化（软换行触发/收拢）——此时 cursor TextField
    的 top 属性从 0 跳变到 vline_idx*text_h（或反向），Flutter 端属性更新短暂
    移除焦点，而 cursor_li/nav_seq/focus_seq 均不变 → focus effect 不触发 →
    光标丢失、无法继续编辑（与 word_wrap/viewport_w 切换同型问题）。

    编辑前后签名不同 → 递增 focus_seq 强制重聚焦（_refocus_on_wrap_change，不重建
    TextField，保 IME 组合态）；光标跨视觉行定位由 _cursor_overlay 的
    _value_linear_width 处理（left = caret_x - textwidth，caret 精确落回光标位置）。
    word_wrap 关闭（content_width=inf）时恒为单视觉行，签名不变化，调用方据
    _wrap_on 跳过计算。
    """
    if _is_fence(line):
        return None
    from cs_text_editor.views.pixel_layout import (
        _find_vline_for_raw,
        _line_visual_layout,
        _line_wrap_width,
    )

    base = block_text_size(line.block_type, line.level, getattr(ctx, "body_font_size", 16))
    wrap_width = _line_wrap_width(line, getattr(ctx, "content_width", None))
    vlines = _line_visual_layout(
        line,
        base,
        wrap_width,
        cursor_raw_offset=off,
        line_height=getattr(ctx, "line_height", 1.6),
    )
    vline = _find_vline_for_raw(vlines, off)
    return (len(vlines), vline.vline_idx if vline is not None else 0)


def _wrap_on(ctx) -> bool:
    """软换行是否生效：content_width 有限（word_wrap 开启）时才有换行检测意义。

    与布局层同源：word_wrap=False 时 content_width=float("inf")，恒单视觉行。
    ctx 无 content_width（旧测试 mock）时视为未开启，跳过检测保持原行为。
    """
    cw = getattr(ctx, "content_width", None)
    if cw is None:
        return False
    return cw != float("inf") and cw > 0


def _prefix_sig(line) -> tuple:
    """块级前缀结构签名：行首全部前缀段（类型 / raw / 层级）+ level + task。

    用于检测输入过程中引用/列表/标题前缀的出现、消失或变化（如输入 ">"
    创建引用、"> " 补齐前缀、">> " 加深层级、提示卡正文内输入 "- [ ] " 形成
    嵌套任务）。前缀结构变化时：
    - 渲染树形状变化 → cursor TextField 重建 → 需 nav_seq 递增重聚焦（否则光标消失）
    - 会话 last_value 含旧前缀（引用前缀渲染零宽度）→ 光标 X 漂移 → 需结束会话
    """
    prefixes = tuple(
        (seg.seg_type, seg.raw, seg.level) for seg in leading_prefix_segments(line)
    )
    return (prefixes, line.level, line.task)


def build_cursor(ctx: CursorEnv):
    """构造光标核心闭包组（IME 核心组，紧耦合不拆散）。

    返回 dict[str, Callable]：
    cursor_base / end_input_session / set_cursor / on_tap_line / on_tap_doc_end /
    handle_char_input / handle_paste / backspace_core / delete_core / on_submit
    """

    def _cursor_base(raw_len: int | None = None) -> int:
        """IME 实时光标偏移（ref 优先，回退 state；可选钳制到 raw_len）。"""
        base = ctx.cursor_ref.current.base if ctx.cursor_ref.current else ctx.cursor_off
        if raw_len is not None:
            base = max(0, min(base, raw_len))
        return base

    def _end_input_session(*, rebuild: bool = True):
        """结束 IME 输入会话：同步 cursor_off + 重置状态 + 清空 cursor_field_value。

        rebuild=True（默认）：递增 nav_seq 强制 TextField 重建（key 变 → 控件销毁
        +重建+重聚焦）。用于同行会话结束（光标位置不连续但 li 不变）。
        rebuild=False：不递增 nav_seq，仅靠 cursor_field_value="" 通过 Flet diff
        同步清空 TextField 内部值。用于跨行场景（cursor_li 变化已使 TextField
        key 变化 → 自动重建，nav_seq++ 冗余）。
        """
        state = ctx.input_session_ref.current
        had_session = state["li"] >= 0 and state["start_off"] >= 0
        if had_session:
            ctx.set_cursor_off(state["start_off"] + len(state["last_value"]))
            ctx.set_cursor_line(state["li"])
        ctx.input_session_ref.current = {"li": -1, "line": None, "start_off": -1, "last_value": ""}
        ctx.set_cursor_field_value("")
        if had_session and rebuild:
            ctx.set_nav_seq(ctx.nav_seq + 1)

    def _set_cursor(li: int | None, off: int = 0, *, clear_preferred: bool = True):
        """设置光标位置：cursor_li + cursor_off + 节流移动脉冲（nav_seq++）。

        移动脉冲：同行移动递增 nav_seq → TextField key 变化 → 重建 + 重聚焦，
        Flutter 光标在重建聚焦瞬间以不透明相位重启闪烁，保证快速移动时光标
        持续可视。性能优化（低负载、极速响应）：
        - 同位置移动（点击同一位置等）：零状态写入，直接返回
        - 跨行移动：key=li 已触发重建，不再递增 nav_seq（省 1 次 state 更新）
        - 会话结束已重建（_end_input_session 递增 nav_seq）时不再重复脉冲
        - 快速连击/长按方向键：_CURSOR_PULSE_INTERVAL 窗口内只脉冲一次
          （首个移动立即脉冲保证即时可见；位置更新本身仍逐键渲染）
        打字路径（handle_char_input / _move_cursor_inline）不经过本函数，
        IME 组合态不受影响。
        """
        if li is None:
            ctx.set_cursor_li(None)
            _end_input_session()
            return
        if not (0 <= li < len(ctx.document.lines)):
            return
        raw_len = len(_line_raw(ctx.document.lines[li]))
        off = max(0, min(off, raw_len))

        # 会话清理（先于同位置判断：异位会话需结束，即使落点与当前一致）
        state = ctx.input_session_ref.current
        rebuilt = False
        if state["li"] >= 0:
            if state["li"] != li:
                # 跨行：cursor_li 变化已使 TextField key 变化 → 自动重建，
                # nav_seq++ 冗余，用 rebuild=False 跳过（减少 1 次 state 更新）
                _end_input_session(rebuild=False)
            elif state["start_off"] >= 0:
                expected_off = state["start_off"] + len(state["last_value"])
                if off != expected_off:
                    _end_input_session()  # nav_seq++ → 已重建
                    rebuilt = True

        old_li, old_off = ctx.cursor_li, ctx.cursor_off
        if li == old_li and off == old_off:
            # 同位置移动：无任何状态变化（Flet setter 同值自动跳过），零开销返回
            return

        ctx.set_cursor_li(li)
        ctx.set_cursor_off(off)
        ctx.set_cursor_line(li)
        if clear_preferred:
            ctx.preferred_col_ref.current = None
        ctx.cursor_ref.current.reset(off, raw_len)

        # 移动脉冲（仅同行移动需要；跨行 key=li 已重建、会话结束已重建则跳过）。
        # 节流：窗口内只重建一次 TextField，避免长按/连击方向键逐键销毁重建。
        if li == old_li and not rebuilt:
            now = _monotonic()
            if now - (ctx.cursor_pulse_ref.current or 0.0) >= _CURSOR_PULSE_INTERVAL:
                ctx.cursor_pulse_ref.current = now
                ctx.set_nav_seq(ctx.nav_seq + 1)

    def _move_cursor_inline(li: int, new_off: int, new_raw_len: int):
        """同行内轻量光标移动：不递增 nav_seq，不重建 TextField。

        用于 Backspace 等同行编辑，避免 _set_cursor → _end_input_session →
        nav_seq++ → TextField 重建的性能开销（每次 Backspace 重建控件+重聚焦）。

        策略：
        - 光标在会话末尾删除最后字符 → 缩短 last_value + cursor_field_value，
          保持会话连续（下次输入不需重建会话，省 push_line_edit）
        - 光标不在会话末尾 → 静默清空会话（cursor_field_value="" 不重建，
          Flet diff 同步空串到 Flutter 清理 IME 内部状态）
        - 无活动会话 → 仅更新 cursor_off + cursor_ref
        """
        state = ctx.input_session_ref.current
        if state["li"] == li and state["start_off"] >= 0:
            old_lv = state["last_value"]
            sess_end = state["start_off"] + len(old_lv)
            if new_off == sess_end - 1 and old_lv:
                # 光标在会话末尾删除最后字符：缩短 last_value，保持会话连续
                new_lv = old_lv[:-1]
                state["last_value"] = new_lv
                ctx.set_cursor_field_value(new_lv)
            else:
                # 光标不在会话末尾：静默清空会话（不递增 nav_seq）
                ctx.input_session_ref.current = {
                    "li": -1,
                    "line": None,
                    "start_off": -1,
                    "last_value": "",
                }
                ctx.set_cursor_field_value("")
        ctx.set_cursor_off(new_off)
        ctx.preferred_col_ref.current = None
        ctx.cursor_ref.current.reset(new_off, new_raw_len)

    def _on_tap_line(li: int, raw_off: int):
        """渲染层点击：定位光标到 (li, raw_off)。

        Alt+Click → 切换副光标（VSCode 式多光标）。
        Alt+Shift+Click → 列光标（主光标行与点击行之间所有行插入对应位置光标）。
        """
        if not (0 <= li < len(ctx.document.lines)):
            return
        # 点击编辑区 = 明确要回编辑器：先释放外部输入焦点域（文档搜索框 /
        # 侧边栏搜索框 / 对话框），否则残留 token 会让聚焦 effect 被「外部输入
        # 框持焦」挡掉，而键位又仍被外部域门控吞掉（点回文档却打不了字 / 退格）。
        release_foreign_focus(ctx.native_input_ref)
        line = ctx.document.lines[li]
        # Alt+Click / Alt+Shift+Click：多光标操作（优先于其他路由）
        # RenderedLine._on_tap 已确保 Alt 时调用此函数，此处检查 alt_pressed_ref
        # 决定具体多光标动作。
        if ctx.alt_pressed_ref.current:
            if ctx.shift_pressed_ref.current:
                ctx.add_column_cursors(li, raw_off)
            else:
                ctx.add_secondary_cursor(li, raw_off)
            # 点击 GestureDetector 会使主光标 TextField 失焦，递增 focus_seq
            # 强制重聚焦，否则多光标模式下无法继续键盘输入。
            ctx.suppress_blur.current = True
            ctx.set_focus_seq(ctx.focus_seq + 1)
            return
        # 点击非公式行时退出公式编辑态
        if ctx.math_focus_li is not None and ctx.math_focus_li != li:
            ctx.set_math_focus_li(None)
        # 围栏块点击：更新 cursor_line，不进入光标编辑
        if _is_fence(line):
            ctx.set_cursor_line(li)
            if ctx.outward_sel_ref.current is not None:
                ctx.set_outward_sel(None)
            return
        # 既有向外选区：先清除，然后继续定位光标到点击位置
        if ctx.outward_sel_ref.current is not None:
            ctx.set_outward_sel(None)
        # 常规点击（无 Alt）：清除多光标（退出多光标模式）
        if ctx.secondary_cursors_ref.current:
            ctx.clear_secondary_cursors()
        _set_cursor(li, raw_off)
        # 点击同一位置时 cursor_li/cursor_off 不变，use_effect 不触发重新聚焦；
        # 但点击已使 cursor TextField 失焦——递增 focus_seq 强制重聚焦，避免光标丢失。
        ctx.set_focus_seq(ctx.focus_seq + 1)
        # 常规点击编辑：用户点击的行必然已构建（可见才能点击），ensure_visible
        # 据 line_heights 缓存判定跳过滚动，避免滚动条滚动后估算偏差导致文档
        # 上下滚动调整。行未构建的兜底由 _focus_cursor_field 内部处理。
        # 对齐容器标签行（点击左侧对齐图标激活）例外：该行渲染态不占行、没有
        # 实测高度缓存，走滚动分支会让视口无故上下跳一下；它本来就在点击处，
        # 激活后原地展开即可。
        if line.block_type != BlockType.ALIGN_DIV:
            ctx.ensure_visible(li, only_when_offscreen=True)

    def _on_tap_doc_end(e) -> None:
        """正文区空白处点击：落在文档内容下方时把光标置于文档末尾（Typora 式）。

        挂在正文外层容器（包住 ListView 的 GestureDetector）上：点击行内由各行的
        GestureDetector 赢得手势，不会走到这里；走到这里的点击包括上方留白、左右
        页边距与内容下方空白。仅当点击点位于文档内容下方（含底部留白）时生效，
        上方留白 / 侧边距点击保持原样（静默忽略）。

        位置换算：事件 local_position.y 相对正文外层容器顶；容器顶部留白
        content_padding_top 之后才是 ListView 视口，视口内文档纵向坐标 =
        scroll_offset + (y - content_padding_top)；大于文档内容总高即落在内容下方。

        落点语义与行点击一致（清公式编辑态 / 向外选区 / 多光标），并按末行类型分流：
        - 代码块：进入代码编辑态、光标落在代码正文末尾（与 ↓ 进入代码块同语义）；
        - 其它围栏块（表格/公式/TOC）：落在该块（与 Ctrl+End 一致）；
        - 普通行（含空文档首行）：落在末行行尾。
        """
        lines = ctx.document.lines
        if not lines:
            return
        pos = getattr(e, "local_position", None)
        y = getattr(pos, "y", None) if pos is not None else None
        if y is None:
            return
        total_h = float(ctx.estimate_line_offset(len(lines)))
        # 对比模式下 ListView 里还有对齐间隙占位（不在行高前缀和里）：
        # 补上间隙总高，否则点中间间隙会被误判成“内容下方”。
        gaps = ctx.diff_gaps
        if gaps:
            total_h += float(sum(sum(hs) for hs in gaps.values()))
        scroll_y = float(ctx.scroll_offset_ref.current or 0.0)
        content_y = scroll_y + float(y) - float(ctx.content_padding_top)
        if content_y <= total_h:
            return
        # 同 _on_tap_line：点击编辑区 = 要回编辑器，先释放外部输入焦点域
        release_foreign_focus(ctx.native_input_ref)
        if ctx.math_focus_li is not None:
            ctx.set_math_focus_li(None)
        if ctx.outward_sel_ref.current is not None:
            ctx.set_outward_sel(None)
        if ctx.secondary_cursors_ref.current:
            ctx.clear_secondary_cursors()
        last = len(lines) - 1
        last_line = lines[last]
        if last_line.block_type == BlockType.CODE:
            # 末行是代码块：光标进入代码正文末尾（与方向键进入代码块同一语义）
            body_len = len(last_line.segments[0].text) if last_line.segments else 0
            ctx.set_cursor_line(last)
            ctx.set_cursor_li(None)
            ctx.set_code_enter(last, body_len)
            ctx.set_focus_seq(ctx.focus_seq + 1)
            return
        if _is_fence(last_line):
            ctx.set_cursor_line(last)
            ctx.set_cursor_li(None)
            ctx.set_focus_seq(ctx.focus_seq + 1)
            return
        ctx.set_cursor(last, len(_line_raw(last_line)))
        # 点击外层 GestureDetector 会使主光标 TextField 失焦，递增 focus_seq 强制
        # 重聚焦（与 _on_tap_line 一致）；点击落点恰为当前光标位置时状态不变，
        # 靠这一下 focus_seq 变化让 focus effect 重新聚焦。
        ctx.set_focus_seq(ctx.focus_seq + 1)

    def _refocus_on_wrap_change(old_vsig, new_vsig) -> None:
        """软换行边界变化（触发换行/收拢）时重聚焦 TextField（不重建，保 IME 组合态）。

        换行时 cursor TextField 的 top 从 0 跳变到 vline_idx*text_h（或反向），
        Flutter 端属性更新可能短暂移除焦点，而 cursor_li/nav_seq/focus_seq 均不变
        → focus effect 不触发 → 光标丢失、组合态中断。递增 focus_seq 强制重聚焦；
        不递增 nav_seq（不重建 TextField）：IME 组合态保持，换行瞬间正在拼写的
        拼音/五笔编码不被打断、不上屏（可继续选择候选字）。

        客户端在下一帧才应用 Stack children move + left/top 属性更新，移除焦点
        发生在重建之后：立即 focus() 可能在其之前执行（已聚焦 → no-op）。延迟
        一帧（0.1s）再聚焦一次，确保重建后焦点仍在该 TextField。同时确保光标
        所在视觉行可见（换行使行变高，视口底部输入时光标可能被推出可视区）。
        光标跨视觉行定位由 _cursor_overlay 的 _value_linear_width 处理。
        """
        if old_vsig is None or old_vsig == new_vsig:
            return
        ctx.set_focus_seq(ctx.focus_seq + 1)
        # 一次性选区折叠：换行边界变化时 IME 可能因失焦/重挂载提交并选中刚输入的文本
        # （继续输入会覆盖选区）。递增 wrap_sel_seq → 渲染层给 TextField 传 collapsed
        # 选区（caret 在 value 末尾），use_effect 随即复位（一次性，不干扰后续 IME）。
        if getattr(ctx, "set_wrap_sel_seq", None) is not None:
            ctx.set_wrap_sel_seq(getattr(ctx, "wrap_sel_seq", 0) + 1)
        try:
            page = ui.context.page
        except Exception:
            page = None
        if page is not None:

            async def _delayed_refocus():
                await asyncio.sleep(0.1)
                field = ctx.cursor_field_ref.current
                if field is not None:
                    with contextlib.suppress(Exception):
                        await field.focus()

            with contextlib.suppress(Exception):
                page.run_task(_delayed_refocus)
        if getattr(ctx, "ensure_visible", None) is not None and ctx.cursor_li is not None:
            with contextlib.suppress(Exception):
                ctx.ensure_visible(ctx.cursor_li)

    def handle_char_input(value: str):
        """字符输入：delta 计算同步文档（IME 友好，单分支模型）。

        用公共前缀计算 old_value→new_value 的 removed/inserted delta，统一处理
        ASCII 追加 / IME composing 增长 / IME 上屏替换 / composing 取消/缩短。

        _fix_ime_doubling 保留：Flet 同步 value 打断 IME 导致翻倍根因仍在
        （Phase 0 验证：value="" 会被 Flet 同步清空，cursor_field_value 非空
        镜像保留 IME 状态，但特定 IME 仍可能翻倍）。

        自动覆盖场景：
        - ASCII 追加：old="" new="a" → cp=0, insert "a"
        - composing 增长：old="w" new="wq" → cp=1, insert "q"
        - IME 上屏：old="wq" new="你" → cp=0, removed="wq" insert="你"
        - 连续上屏第二字：old="你vb" new="你好" → cp=1, removed="vb" insert="好"
        - composing 取消：old="你vb" new="你" → cp=1, removed="vb" insert=""
        - composing 全部放弃：old="vb" new="" → cp=0, removed="vb" insert=""
        - 无变化：old="a" new="a" → cp=1, removed="" insert="" → 忽略
        """
        if ctx.cursor_li is None:
            return
        # 有 outward 选区时忽略 IME 输入：on_pan_start_outward 不清 cursor_li
        # （避免重渲染中断 pan 手势），选区期间的字符替换由 KeyDispatcher
        # 路由到 handle_outward_type_char 处理，此处显式拦截防止 TextField
        # 意外聚焦时 IME 输入写到旧光标位置。
        if ctx.outward_sel_ref.current is not None:
            return
        # 粘贴进行中：跳过原生 TextField 单行粘贴的 on_change 干扰。
        # Ctrl+V 时单行 TextField（multiline=False）会把多行文本的 \n 移除拼接
        # 成一行触发 on_change，与 _do_paste_check 的 handle_paste 形成重复插入。
        # KeyDispatcher 在 Ctrl+V 时置 paste_in_progress=True，此处统一拦截，
        # 由 _do_paste_check 走 handle_paste 处理（单行/多行均统一路径）。
        if ctx.paste_in_progress_ref.current:
            return
        # 正在往文档里输入 = 输入框此刻必然聚焦（兜底：聚焦事件丢失时补全也能恢复）
        ctx.cursor_focused_ref.current = True

        # IME 翻倍修正（保留：Flet 同步 value 打断 IME 导致翻倍根因仍在）
        _last_val = (ctx.input_session_ref.current or {}).get("last_value", "")
        value = _fix_ime_doubling(value, _last_val)

        # 空值处理：composing 全部放弃时 value="" 需清理文档区域
        # （last_value 非空 → delta 裁剪为空），不能直接 return。
        # 仅在无活动会话或 last_value 也为空时跳过空值。
        if not value and not _last_val:
            return

        li = ctx.cursor_li
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if _is_fence(line):
            return

        # 多光标模式：主光标有选区时（Shift+Arrow 扩展），输入替换选区
        # 选区由 cursor_ref.base/extent 跟踪（非 outward_sel），需单独处理。
        # 副光标的选区由 broadcast_char_input 内部按各自 base/extent 处理。
        if ctx.secondary_cursors_ref.current and ctx.cursor_ref.current:
            cs = ctx.cursor_ref.current
            if cs.base != cs.extent and value:
                raw = _line_raw(line)
                sel_start = min(cs.base, cs.extent)
                sel_end = max(cs.base, cs.extent)
                new_raw = raw[:sel_start] + value + raw[sel_end:]
                new_off = sel_start + len(value)
                ctx.push_line_edit(li, raw)
                _old_vsig = _vline_signature(ctx, line, cs.base) if _wrap_on(ctx) else None
                _reparse_atomic(line, new_raw)
                ctx.mark_dirty()
                _refocus_on_wrap_change(_old_vsig, _vline_signature(ctx, line, new_off))
                cs.reset(new_off, len(new_raw))
                ctx.set_cursor_off(new_off)
                ctx.set_cursor_field_value(value)
                # 启动输入会话供后续 IME composing
                _state = ctx.input_session_ref.current
                _state["li"] = li
                _state["line"] = line
                _state["start_off"] = sel_start
                _state["last_value"] = value
                # 同步副光标：broadcast_char_input 内部处理各自选区
                ctx.broadcast_char_input(sel_end - sel_start, value)
                return

        state = ctx.input_session_ref.current

        # 新会话启动
        if state["li"] != li or state["start_off"] < 0:
            raw = _line_raw(line)
            off = ctx.cursor_off
            if off + len(value) <= len(raw) and raw[off : off + len(value)] == value:
                state["li"] = li
                state["line"] = line
                state["start_off"] = off
                state["last_value"] = value
                ctx.cursor_ref.current.reset(off + len(value), len(raw))
                ctx.set_cursor_field_value(value)
                return
            ctx.push_line_edit(li, raw)
            state["li"] = li
            state["line"] = line
            state["start_off"] = ctx.cursor_off
            state["last_value"] = ""

        start_off = state["start_off"]
        old_value = state["last_value"]
        new_value = value

        # Delta 计算：公共前缀后的 removed/inserted
        cp = 0
        while cp < len(old_value) and cp < len(new_value) and old_value[cp] == new_value[cp]:
            cp += 1
        removed = old_value[cp:]  # 被删除部分
        inserted = new_value[cp:]  # 被插入部分

        # 无变化：忽略（防重复 on_change）
        if not removed and not inserted:
            return

        raw = _line_raw(line)
        doc_start = start_off + cp
        doc_end = start_off + len(old_value)

        # 钳制到合法范围（防御性：cursor_base 与文档失同步时不过度越界）
        doc_start = max(0, min(doc_start, len(raw)))
        doc_end = max(0, min(doc_end, len(raw)))
        if doc_start > doc_end:
            doc_start = doc_end

        new_raw = raw[:doc_start] + inserted + raw[doc_end:]

        state["last_value"] = new_value
        new_off = start_off + len(new_value)
        ctx.cursor_ref.current.reset(new_off, len(new_raw))
        # 先设置 cursor_field_value（state），再触发 observable 通知：
        # 确保 line.notify() 引发的重渲染使用最新的 cursor_field_value，
        # 避免双重渲染（render #1 用旧 value → IME 重复 on_change）。
        ctx.set_cursor_field_value(new_value)
        old_psig = _prefix_sig(line)
        # 软换行检测：编辑前后视觉行签名变化（触发换行/收拢）→ 递增 focus_seq
        # 强制重聚焦（不递增 nav_seq，不重建 TextField，保 IME 组合态——换行瞬间
        # 正在拼写的五笔/拼音编码不被打断、不上屏，可继续选择候选字）。中文输入法
        # 在满行末尾输入首个拼音触发软换行时，cursor TextField 的 top 从 0 跳变到
        # vline_idx*text_h，Flutter 属性更新可能短暂移除焦点，而 cursor_li/nav_seq/
        # focus_seq 均不变 → focus effect 不触发 → 光标丢失、组合态中断。
        _old_vsig = _vline_signature(ctx, line, doc_end) if _wrap_on(ctx) else None
        _reparse_atomic(line, new_raw)
        ctx.mark_dirty()
        _refocus_on_wrap_change(_old_vsig, _vline_signature(ctx, line, new_off))
        # 多光标：同步 delta（removed_len, inserted）到所有副光标
        ctx.broadcast_char_input(len(removed), inserted)
        # 块级前缀结构变化（输入 ">" 创建引用 / "- " 创建列表 / "#" 创建
        # 标题，或补齐/加深前缀）：
        # 1. 渲染树形状变化使 cursor TextField 重建（与 on_submit 同型问题），
        #    需显式递增 nav_seq 触发 use_effect 重聚焦，否则光标消失；
        # 2. 会话 last_value 仍含旧前缀（如 "> "），但引用前缀渲染零宽度，
        #    光标 X 漂移（_eff_value 含前缀 → caret 偏右一个前缀宽度）；
        # 3. last_value 含前缀时后续 Backspace 的 _move_cursor_inline 会缩短
        #    前缀字符，导致"异常编辑引用/列表标识"。
        # 结束会话清空 cursor_field_value，下次输入启动新会话时 start_off 已
        # 在前缀之后，last_value 只含内容部分，cursor_overlay 位置正确。
        if _prefix_sig(line) != old_psig:
            _end_input_session(rebuild=False)
            ctx.suppress_blur.current = True
            ctx.set_nav_seq(ctx.nav_seq + 1)

    def handle_paste(clip_text: str, old_draft: str = ""):
        """粘贴：在光标处插入 clip_text，多行时拆分为新行。

        整行剪贴板（整行复制 Ctrl+C / 整行剪切 Ctrl+X 写入的是「行 raw + 末尾换行」，
        见 split_line_clipboard）：不做光标处插入，而是把整行插到光标所在整行之前
        （VSCode 式整行粘贴），光标仍留在原来那行（被新行推到下方）、列位置不变。

        paste_in_progress 路径（Ctrl+V / Ctrl+Shift+V）：
        - 插入完成后重置 paste_in_progress_ref（恢复 on_change 处理）
        - 清空 input_session（防止下次 on_change 用旧 session 计算错误 delta）
        - 单行粘贴时 cursor_li 不变，TextField 不自动重建，需手动递增 nav_seq
          重建控件清空 Flutter 端 value（原生 TextField 已写入拼接内容）
        - 多行粘贴时 cursor_li 变化使 TextField key 变化自动重建，无需手动重建
        - 粘贴文本先经 normalize_pasted_markdown：只统一换行符，**保留来源里的
          原生空行**（空行解析为真实空段落）；异常多空行已在 HTML→Markdown
          转换层修正（块边界不再无条件插空行）
        """
        if ctx.cursor_li is None or not clip_text:
            # 防御性：重置 paste_in_progress（避免 handle_char_input 永久被拦截）
            if ctx.paste_in_progress_ref.current:
                ctx.paste_in_progress_ref.current = False
            return
        li = ctx.cursor_li
        if not (0 <= li < len(ctx.document.lines)):
            if ctx.paste_in_progress_ref.current:
                ctx.paste_in_progress_ref.current = False
            return
        line = ctx.document.lines[li]
        if _is_fence(line):
            if ctx.paste_in_progress_ref.current:
                ctx.paste_in_progress_ref.current = False
            return
        # 检测 paste_in_progress 路径：重置标志 + 清空 input_session
        paste_active = bool(ctx.paste_in_progress_ref.current)
        if paste_active:
            ctx.paste_in_progress_ref.current = False
            # 清空 input_session：防止下次 on_change 用旧 session 计算错误 delta
            # （原生 TextField 粘贴可能已触发 on_change 但被 handle_char_input 跳过，
            # input_session 仍保留旧值，需重置以启动新会话）
            ctx.input_session_ref.current = {
                "li": -1,
                "line": None,
                "start_off": -1,
                "last_value": "",
            }
            ctx.set_cursor_field_value("")
        # 整行剪贴板判定先于规范化：整行复制/剪切写入的是「行 raw + 末尾换行」，
        # 末尾换行是标记，不能被规范化顺手去掉。
        line_clip = split_line_clipboard(clip_text)
        raw = _line_raw(line)
        off = _cursor_base(len(raw))
        if line_clip is not None:
            normalized = normalize_pasted_markdown("\n".join(line_clip))
        else:
            normalized = normalize_pasted_markdown(clip_text)
            if not normalized:
                # 只有空白的粘贴：与空文本粘贴一致，不产生多余空行
                return
        ctx.push_history()
        ctx.undo_push_pending.current = True
        # ===== 整行剪贴板：整行插到光标所在行之前（VSCode 式） =====
        # 整行复制/剪切写入的是「行 raw + 末尾换行」；末尾换行即标记。
        # 整行插到当前行之前（不把内容拆进当前行的光标处），当前行原样保留；
        # 光标跟着原行下移 len(new_lines) 行、列位置不变。
        if line_clip is not None:
            new_lines = list(parser.parse_markdown(normalized).lines)
            # 原地插入（切片赋值）+ notify()，避免 O(N) 列表重建
            ctx.document.lines[li:li] = new_lines
            ctx.document.notify()
            ctx.mark_dirty()
            ctx.suppress_blur.current = True
            _set_cursor(li + len(new_lines), off)
            return
        parts = normalized.split("\n")
        if len(parts) == 1:
            new_raw = raw[:off] + parts[0] + raw[off:]
            _reparse_atomic(line, new_raw)
            ctx.mark_dirty()
            ctx.suppress_blur.current = True
            _set_cursor(li, off + len(parts[0]))
            if paste_active:
                # 单行粘贴：cursor_li 不变，TextField 不自动重建，需手动递增
                # nav_seq 重建控件清空 Flutter 端 value（原生 TextField 已写入
                # 粘贴内容，不重建会导致下次 on_change 计算错误 delta）
                ctx.set_nav_seq(ctx.nav_seq + 1)
        else:
            before = raw[:off]
            after = raw[off:]
            # reparse 用 notify=False 静默更新当前行，由紧接的切片赋值 +
            # document.notify() 统一触发唯一一次重渲染（多行粘贴原触发
            # line.notify() + ObservableList 通知 + document.notify() = 3 次冗余通知）
            _reparse_atomic(line, before + parts[0], notify=False)
            middle = [parser.parse_markdown(p).lines[0] for p in parts[1:-1]]
            last_raw = parts[-1] + after
            last_line = parser.parse_markdown(last_raw).lines[0]
            # 原地插入多行 + notify()，避免 O(N) 列表重建
            ctx.document.lines[li + 1 : li + 1] = [*middle, last_line]
            ctx.document.notify()
            ctx.mark_dirty()
            last_li = li + 1 + len(middle)
            ctx.suppress_blur.current = True
            _set_cursor(last_li, len(parts[-1]))
            # 多行粘贴：cursor_li 变化使 TextField key 变化自动重建，无需手动重建

    def handle_paste_plain(clip_text: str, old_draft: str = ""):
        """纯文本粘贴（Ctrl+Shift+V）：剥离 Markdown 语法后插入。

        Typora 式：先 strip_markdown 去除所有语法标记（# / ** / ` / []() 等），
        再走 handle_paste 插入纯文本。多行文本中每行独立剥离，保持行结构。
        """
        if not clip_text:
            return
        line_clip = split_line_clipboard(clip_text)
        # 整行剪贴板的末尾换行是「整行插入」标记，不属于正文：先拆掉标记再规范化，
        # 保留正文里的原生空行，最后把标记补回（否则 Ctrl+Shift+V 会把整行内容
        # 插进当前行光标处，或把末尾空行吃掉 / 多加）
        content = "\n".join(line_clip) if line_clip is not None else clip_text
        normalized = normalize_pasted_markdown(content)
        plain_text = parser.strip_markdown(normalized)
        if line_clip is not None and plain_text:
            plain_text += "\n"
        handle_paste(plain_text, old_draft)

    def backspace_core():
        """光标级 Backspace：删光标前字符；行首则与前一行合并。"""
        if ctx.outward_sel_ref.current is not None:
            ctx.handle_outward_delete()
            return
        if ctx.cursor_li is None:
            return
        li = ctx.cursor_li
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if _is_fence(line):
            return
        # 多光标模式：主光标有选区时，删除选区（非单字符）
        if ctx.secondary_cursors_ref.current and ctx.cursor_ref.current:
            cs = ctx.cursor_ref.current
            if cs.base != cs.extent:
                raw = _line_raw(line)
                sel_start = min(cs.base, cs.extent)
                sel_end = max(cs.base, cs.extent)
                new_raw = raw[:sel_start] + raw[sel_end:]
                ctx.push_line_edit(li, raw)
                _reparse_atomic(line, new_raw)
                ctx.mark_dirty()
                cs.reset(sel_start, len(new_raw))
                ctx.set_cursor_off(sel_start)
                ctx.broadcast_backspace()
                return
        off = ctx.cursor_ref.current.base if ctx.cursor_ref.current else ctx.cursor_off
        # HR 行行首 Backspace：删除 HR 转为空段落（不合并 --- 到前一行，Typora 式）
        if line.block_type == BlockType.HR and off == 0:
            ctx.clear_secondary_cursors()
            ctx.push_history()
            ctx.undo_push_pending.current = True
            new_line = parser.parse_markdown("").lines[0]
            ctx.document.lines[li] = new_line
            ctx.document.notify()
            ctx.mark_dirty()
            ctx.suppress_blur.current = True
            ctx.set_cursor(li, 0)
            return
        if off > 0:
            raw = _line_raw(line)
            # 任务行内容首 Backspace：转为普通列表项（Typora 式，不破坏前缀）
            # 光标在内容起点（off == prefix_len）时，- [ ] → -（无论内容是否为空）。
            # 空内容也降级：否则走默认删除会删掉前缀字符 "]"，破坏 task 标识。
            if line.task and off == leading_prefix_len(line):
                ctx.clear_secondary_cursors()
                ctx.push_history()
                ctx.undo_push_pending.current = True
                outer = quote_prefix_raw(line)
                inner = inner_prefix_segment(line)
                prefix_raw = (
                    inner.raw
                    if inner is not None
                    else (line.segments[0].raw if line.segments else "- ")
                )
                body = prefix_raw.lstrip()
                marker = m.group(1) if (m := _RE_UO_MARKER.match(body)) else "-"
                indent_sp = " " * (line.level or 0)
                new_prefix = f"{indent_sp}{marker} "
                content = _inline_content(line)
                new_raw = outer + new_prefix + content
                _reparse_atomic(line, new_raw)
                ctx.mark_dirty()
                ctx.suppress_blur.current = True
                _set_cursor(li, len(outer) + len(new_prefix))
                return
            ctx.push_line_edit(li, raw)
            new_raw = raw[: off - 1] + raw[off:]
            # 软换行检测：删除使行收拢（视觉行数/光标视觉行变化）时重聚焦
            # （不递增 nav_seq，不重建 TextField；与 handle_char_input 同型）
            _old_vsig = _vline_signature(ctx, line, off) if _wrap_on(ctx) else None
            _reparse_atomic(line, new_raw)
            ctx.mark_dirty()
            _refocus_on_wrap_change(_old_vsig, _vline_signature(ctx, line, off - 1))
            # 轻量光标更新：不递增 nav_seq，避免 TextField 重建（性能优化）
            _move_cursor_inline(li, off - 1, len(new_raw))
            # 多光标：同步 Backspace 到所有副光标
            ctx.broadcast_backspace()
        elif li > 0:
            prev = ctx.document.lines[li - 1]
            if _is_fence(prev):
                return
            ctx.clear_secondary_cursors()
            ctx.push_history()
            ctx.undo_push_pending.current = True
            prev_raw = _line_raw(prev)
            cur_raw = _line_raw(line)
            junction = len(prev_raw)
            merged = prev_raw + cur_raw
            # reparse 用 notify=False 静默更新前一行，由紧接的 del + document.notify()
            # 统一触发唯一一次重渲染（合并行原触发 line.notify() + ObservableList 通知
            # + document.notify() = 3 次冗余通知）
            _reparse_atomic(prev, merged, notify=False)
            # 原地删除行 + notify()，避免 O(N) 列表重建
            del ctx.document.lines[li]
            ctx.document.notify()
            ctx.mark_dirty()
            ctx.suppress_blur.current = True
            _set_cursor(li - 1, junction)

    def delete_core():
        """光标级 Delete：删光标后字符；行尾则与下一行合并。"""
        if ctx.outward_sel_ref.current is not None:
            ctx.handle_outward_delete()
            return
        if ctx.cursor_li is None:
            return
        li = ctx.cursor_li
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if _is_fence(line):
            return
        raw = _line_raw(line)
        # 多光标模式：主光标有选区时，删除选区（非单字符）
        if ctx.secondary_cursors_ref.current and ctx.cursor_ref.current:
            cs = ctx.cursor_ref.current
            if cs.base != cs.extent:
                sel_start = min(cs.base, cs.extent)
                sel_end = max(cs.base, cs.extent)
                new_raw = raw[:sel_start] + raw[sel_end:]
                ctx.push_line_edit(li, raw)
                _reparse_atomic(line, new_raw)
                ctx.mark_dirty()
                cs.reset(sel_start, len(new_raw))
                ctx.set_cursor_off(sel_start)
                ctx.broadcast_delete()
                return
        off = ctx.cursor_ref.current.base if ctx.cursor_ref.current else ctx.cursor_off
        # HR 行行尾 Delete：删除 HR 转为空段落（不合并下一行，Typora 式）
        if line.block_type == BlockType.HR and off >= len(raw):
            ctx.clear_secondary_cursors()
            ctx.push_history()
            ctx.undo_push_pending.current = True
            new_line = parser.parse_markdown("").lines[0]
            ctx.document.lines[li] = new_line
            ctx.document.notify()
            ctx.mark_dirty()
            ctx.suppress_blur.current = True
            ctx.set_cursor(li, 0)
            return
        if off < len(raw):
            ctx.push_line_edit(li, raw)
            new_raw = raw[:off] + raw[off + 1 :]
            # 软换行检测：删除使行收拢（视觉行数/光标视觉行变化）时重聚焦
            # （不递增 nav_seq，不重建 TextField；与 handle_char_input 同型）
            _old_vsig = _vline_signature(ctx, line, off) if _wrap_on(ctx) else None
            _reparse_atomic(line, new_raw)
            ctx.mark_dirty()
            _refocus_on_wrap_change(_old_vsig, _vline_signature(ctx, line, off))
            # 光标位置不变，仅更新 cursor_ref 的 raw_len（不触发 _set_cursor 开销）
            ctx.cursor_ref.current.reset(off, len(new_raw))
            # 多光标：同步 Delete 到所有副光标
            ctx.broadcast_delete()
        elif li < len(ctx.document.lines) - 1:
            nxt = ctx.document.lines[li + 1]
            if _is_fence(nxt):
                return
            ctx.clear_secondary_cursors()
            ctx.push_history()
            ctx.undo_push_pending.current = True
            junction = len(raw)
            merged = raw + _line_raw(nxt)
            # reparse 用 notify=False 静默更新当前行，由紧接的 del + document.notify()
            # 统一触发唯一一次重渲染（合并行原触发 line.notify() + ObservableList 通知
            # + document.notify() = 3 次冗余通知）
            _reparse_atomic(line, merged, notify=False)
            # 原地删除行 + notify()，避免 O(N) 列表重建
            del ctx.document.lines[li + 1]
            ctx.document.notify()
            ctx.mark_dirty()
            ctx.suppress_blur.current = True
            _set_cursor(li, junction)

    def on_submit(
        value: str,
        *,
        override_li: int | None = None,
        override_off: int | None = None,
        skip_history: bool = False,
    ):
        """Enter：在光标处分割行，续行加列表/引用前缀。

        override_li/override_off：外部调用（如 outward 选区删除后换行）时强制指定
        光标位置，绕过 ctx.cursor_li 快照（浏览态时为 None）。
        skip_history：跳过 push_history（已由调用方 push 过，避免双倍历史记录）。
        """
        li = override_li if override_li is not None else ctx.cursor_li
        if li is None:
            return
        if not (0 <= li < len(ctx.document.lines)):
            return
        line = ctx.document.lines[li]
        if _is_fence(line):
            return

        # IME 清理仅 TextField 原生 on_submit 触发时需要（override 调用跳过）
        if override_li is None:
            # 回车前清理未上屏 IME composing 文本（安全网）：composing 期间按回车，
            # IME 放弃 composing，on_change 的 value 为已上屏前缀。handle_char_input
            # 的 delta 模型已裁剪文档区域，但部分 IME 可能不触发 on_change（仅 on_submit），
            # 或事件顺序不确定 → 此处用 delta 模型再次检测同步，确保 composing 残留被清除。
            # 若 handle_char_input 已同步（last_value==value），delta 无变化不会重复裁剪。
            # push_history 之前执行：未上屏 composing 不应进入撤销栈（undo 不恢复废字符）。
            _sess = ctx.input_session_ref.current
            if _sess is not None and _sess.get("li") == li and _sess.get("start_off", -1) >= 0:
                _lv = _sess.get("last_value", "")
                if _lv and _lv != value:
                    _so = _sess["start_off"]
                    _raw = _line_raw(line)
                    # delta 计算：公共前缀后的 removed/inserted
                    _cp = 0
                    while _cp < len(_lv) and _cp < len(value) and _lv[_cp] == value[_cp]:
                        _cp += 1
                    _removed = _lv[_cp:]
                    _inserted = value[_cp:]
                    if _removed or _inserted:
                        _ds = max(0, min(_so + _cp, len(_raw)))
                        _de = max(0, min(_so + len(_lv), len(_raw)))
                        if _ds > _de:
                            _ds = _de
                        _new_raw = _raw[:_ds] + _inserted + _raw[_de:]
                        _reparse_atomic(line, _new_raw)
                        _sess["last_value"] = value
                        ctx.cursor_ref.current.reset(_so + len(value), len(_new_raw))
                        ctx.set_cursor_field_value(value)
                        ctx.mark_dirty()
                        # 多光标：同步 IME composing 清理 delta 到副光标
                        ctx.broadcast_char_input(len(_removed), _inserted)

        if not skip_history:
            ctx.push_history()
            ctx.undo_push_pending.current = True
        # HR 行 Enter：在下方插入新空行（不分割 ---，Typora 式）
        if line.block_type == BlockType.HR:
            ctx.clear_secondary_cursors()
            new_line = parser.parse_markdown("").lines[0]
            ctx.document.lines.insert(li + 1, new_line)
            ctx.document.notify()
            ctx.mark_dirty()
            ctx.suppress_blur.current = True
            ctx.set_cursor(li + 1, 0)
            return
        raw = _line_raw(line)
        if override_off is not None:
            off = max(0, min(override_off, len(raw)))
        else:
            off = ctx.cursor_ref.current.base if ctx.cursor_ref.current else ctx.cursor_off
            # 行内选区：先删除选区内容（与换行合并为一个撤销操作）
            if (
                ctx.cursor_ref.current
                and ctx.cursor_ref.current.base != ctx.cursor_ref.current.extent
            ):
                cs = ctx.cursor_ref.current
                sel_start = min(cs.base, cs.extent)
                sel_end = max(cs.base, cs.extent)
                sel_start = max(0, min(sel_start, len(raw)))
                sel_end = max(0, min(sel_end, len(raw)))
                if sel_start < sel_end:
                    new_raw = raw[:sel_start] + raw[sel_end:]
                    _reparse_atomic(line, new_raw, notify=False)
                    ctx.mark_dirty()
                    raw = _line_raw(line)
                    off = sel_start
                    cs.reset(off, len(raw))
            off = max(0, min(off, len(raw)))
        before = raw[:off]
        after = raw[off:]
        # 提示卡正文行保留外层引用前缀：Enter / 退出列表 / 空任务回退都以它为锚点
        _outer = (
            quote_prefix_raw(line)
            if getattr(line, "callout_role", "") == "body"
            else ""
        )
        _inner_before = (
            before[len(_outer):]
            if _outer and before.startswith(_outer)
            else before
        )

        # Typora 式：```[lang] 独占一行 + 回车（光标在行尾）→ 当前行转为代码块。
        # 未显式写语言（```）时默认语法为 Python（DEFAULT_CODE_BLOCK_LANG）。
        # 仅段落行触发（标题/列表/引用的 before 含前缀，正则不匹配，自然不触发）。
        # 代码块创建走 _make_code_line（parse_markdown 合并围栏），不能用 _reparse_atomic
        # （后者无法把段落转为 CODE 块）。创建后退出光标编辑态，待点击进入编辑。
        if (
            line.block_type == BlockType.PARAGRAPH
            and not after.strip()
            and (m := _RE_FENCE_TRIGGER.match(before)) is not None
        ):
            ctx.clear_secondary_cursors()
            new_line = _make_code_line(m.group(1) or DEFAULT_CODE_BLOCK_LANG, "")
            # 原地替换行 + notify()，避免 O(N) 列表重建
            ctx.document.lines[li] = new_line
            if li == len(ctx.document.lines) - 1:
                # 末行生成代码块：下方补一个空段落承接光标（Typora 式）。
                # 否则代码块占住末行、下方无行可编辑（与 set_block(CODE) 同口径）。
                ctx.document.lines.insert(li + 1, parser.parse_markdown("").lines[0])
            ctx.document.notify()
            ctx.mark_dirty()
            ctx.suppress_blur.current = True
            ctx.set_cursor_line(li)
            ctx.set_cursor_li(None)
            return

        # 标题：一律在光标处分割成两行
        # （旧逻辑在 before 为空即光标在标题行首时，试图「清空前缀」：用
        #  after.lstrip() 重解析——但 after 仍以 "# " 开头，重解析后还是标题，
        #  整行毫无变化 → 回车无法换行。现统一走分割：行首回车时上方得到空
        #  段落，标题（含前缀）完整移到新行，与普通段落行首回车一致。）
        if line.block_type == BlockType.HEADING:
            ctx.clear_secondary_cursors()
            _reparse_atomic(line, before, notify=False)
            # 提示卡内嵌套标题：换行后的新行保留引用前缀（仍留在卡片正文）
            new_line = parser.parse_markdown(_outer + after).lines[0]
            # 原地插入行 + notify()，避免 O(N) 列表重建
            # reparse 用 notify=False 静默更新旧行，由本次 document.notify() 统一触发
            # 唯一一次重渲染（原 reparse 的 line.notify() + document.notify() = 2 次）
            ctx.document.lines.insert(li + 1, new_line)
            ctx.document.notify()
            ctx.mark_dirty()
            ctx.suppress_blur.current = True
            _set_cursor(li + 1, len(_outer))
            return

        # 列表 / 引用：before 仅前缀（空内容）→ 退出列表/引用
        if line.block_type in (BlockType.LIST_UO, BlockType.LIST_O, BlockType.QUOTE):
            # 引用空内容（before 仅引用标记，光标在前缀内或内容起点）→ Enter 退出引用
            # Typora 式：空引用回车回退为常规段落，保持光标位置（行变空后仍在同一点）。
            # 不能复用通用 before.strip() 判断："> " 的 strip() 得 ">" 非空，
            # 需按引用标记集 strip（">x" 等无空格写法也会被正确剥离）。
            if line.block_type == BlockType.QUOTE and not before.strip("> "):
                ctx.clear_secondary_cursors()
                stripped = after.lstrip("> ")
                _reparse_atomic(line, stripped)
                ctx.mark_dirty()
                ctx.suppress_blur.current = True
                ctx.set_nav_seq(ctx.nav_seq + 1)
                _set_cursor(li, 0)
                return
            # 多级列表 / 任务列表空内容 + Enter：往回退一级（Typora 智能响应）。
            # 三级空 → 二级、二级空 → 一级；顶级空 → 普通段落。
            # 判断用行内内容（去前缀）而非 before 文本，避免带缩进的“  - ”
            # 不命中旧的顶层标记判断而误走分割、不断复制空列表项。
            if (
                line.block_type in (BlockType.LIST_UO, BlockType.LIST_O)
                and not _inline_content(line).strip()
            ):
                ctx.clear_secondary_cursors()
                level = line.level or 0
                inner = inner_prefix_segment(line)
                prefix_raw = (
                    inner.raw
                    if inner is not None
                    else (line.segments[0].raw if line.segments else "")
                )
                if level > 0:
                    new_level = _snap_indent_down(level, _LIST_INDENT_UNIT)
                    new_prefix = _rebuild_list_prefix(
                        new_level,
                        prefix_raw.lstrip(),
                        line.block_type,
                        line.task,
                        line.checked,
                        restart_num=False,
                    )
                    new_raw = _outer + new_prefix
                    new_off = len(_outer) + len(new_prefix)
                else:
                    # 一级空列表项：退出列表，转为普通空行（提示卡内保留引用前缀）
                    new_raw = _outer
                    new_off = len(_outer)
                _reparse_atomic(line, new_raw)
                ctx.mark_dirty()
                ctx.suppress_blur.current = True
                ctx.set_nav_seq(ctx.nav_seq + 1)
                _set_cursor(li, new_off)
                return
            if not before.strip():
                ctx.clear_secondary_cursors()
                # 引用已由上方专用分支处理；此处仅剩列表（光标在行首 before=""）
                stripped = after.lstrip()
                _reparse_atomic(line, stripped)
                ctx.mark_dirty()
                # 递增 nav_seq + suppress_blur：block_type 变化使 TextField 重建，
                # cursor_li 不变（同一行）需显式递增 nav_seq 触发 use_effect 聚焦
                # 新控件，否则光标丢失（input_session 不活跃时 _set_cursor 内部
                # 不调用 _end_input_session → nav_seq 不递增）
                ctx.suppress_blur.current = True
                ctx.set_nav_seq(ctx.nav_seq + 1)
                _set_cursor(li, 0)
                return
            # 任务项空内容（before 仅前缀，无内容）→ Enter 退出任务列表转为普通段落
            # 必须检查 before 仅含前缀（- [ ] / - [x]），不能仅用 _RE_TASK_MARKER.match
            # 否则 `- [ ] task` 光标在末尾时 before="- [ ] task" 也会匹配，误清空内容
            if line.task and _inner_before.strip() in ("- [ ]", "- [x]", "- [X]"):
                ctx.clear_secondary_cursors()
                _reparse_atomic(line, _outer + after.lstrip())
                ctx.mark_dirty()
                ctx.suppress_blur.current = True
                ctx.set_nav_seq(ctx.nav_seq + 1)
                _set_cursor(li, len(_outer))
                return
            if line.block_type == BlockType.LIST_UO and _inner_before.rstrip() in (
                "-",
                "*",
                "+",
            ):
                ctx.clear_secondary_cursors()
                _reparse_atomic(line, _outer + after.lstrip())
                ctx.mark_dirty()
                ctx.suppress_blur.current = True
                ctx.set_nav_seq(ctx.nav_seq + 1)
                _set_cursor(li, len(_outer))
                return
            if line.block_type == BlockType.LIST_O and _RE_O_PREFIX.match(
                _inner_before.rstrip()
            ):
                ctx.clear_secondary_cursors()
                _reparse_atomic(line, _outer + after.lstrip())
                ctx.mark_dirty()
                ctx.suppress_blur.current = True
                ctx.set_nav_seq(ctx.nav_seq + 1)
                _set_cursor(li, len(_outer))
                return

        # 默认：分割当前行，续行加列表/引用前缀
        cont_prefix = _next_line_raw(line)
        # reparse 用 notify=False 静默更新旧行，由紧接的 lines.insert() +
        # document.notify() 统一触发唯一一次重渲染（原 reparse 的 line.notify()
        # + ObservableList 通知 + document.notify() = 3 次冗余通知）
        _reparse_atomic(line, before, notify=False)
        new_line = parser.parse_markdown(cont_prefix + after).lines[0]
        # 原地插入行 + notify()，避免 O(N) 列表重建
        ctx.document.lines.insert(li + 1, new_line)
        ctx.document.notify()
        ctx.mark_dirty()
        ctx.suppress_blur.current = True
        _set_cursor(li + 1, len(cont_prefix))
        # 多光标：同步 Enter 分行到所有副光标（从下往上处理避免行号偏移）
        # override 调用（outward 选区换行）时跳过广播
        if override_li is None:
            ctx.broadcast_submit(value)

    return {
        "cursor_base": _cursor_base,
        "end_input_session": _end_input_session,
        "set_cursor": _set_cursor,
        "on_tap_line": _on_tap_line,
        "on_tap_doc_end": _on_tap_doc_end,
        "handle_char_input": handle_char_input,
        "handle_paste": handle_paste,
        "handle_paste_plain": handle_paste_plain,
        "backspace_core": backspace_core,
        "delete_core": delete_core,
        "on_submit": on_submit,
    }
