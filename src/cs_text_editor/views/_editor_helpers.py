"""编辑器纯计算助手：从 MarkdownEditor 闭包剥离的无状态函数。

依赖项：
- models（Line / BlockType 类型注解）
- utils.segment_helpers（is_fence / line_raw：行级判定与源码）
- views.pixel_layout（hit_test_line_x_raw：X 像素 → raw 偏移命中）

对外接口（均为内部助手，下划线前缀）：
- _snap_indent_up / _snap_indent_down：列表缩进 / 降级对齐到单位倍数
- _shift_cursor_off：前缀长度变化后平移光标，保留内容内相对位置
- _vline_off_at_x：视觉行上 X 像素命中 raw 偏移
- _table_cells：表格行 raw 拆分为单元格文本列表
- _rebuild_list_prefix：按缩进级别重建列表前缀（无序/有序/任务）
- _char_kind / _select_word_bounds：VSCode 风格词边界分类与扩展
- _build_highlight_map：向外选区高亮映射预计算
- _step_left / _step_right：raw 偏移步进（跨行跳过围栏块）
- _build_offset_prefix：行高前缀和数组构建
- make_snapshot：编辑器快照构造（撤销/重做栈元素）
- compute_delete_result：删除选区决策（新行列表 + 合并行 raw）

设计要点：
- 这些函数原本定义在 MarkdownEditor 组件闭包内（每次重渲染重新创建）或模块级，
  统一迁出到本模块后：①不再随渲染重建（输入响应微优化）；②可独立单元测试；
  ③为阶段 5 控制器封装提供无状态复用基础。
- 纯度判定：函数体内不读 cursor_li / cursor_off / document / *_ref.current / set_*，
  只通过参数进出。读取闭包状态的函数（如 _estimate_line_height / _get_cursor_row_col）
  不在此处，仍留在闭包内。
"""

import re

import cs_text_editor.parser as parser
from cs_text_editor.core.history import EditorSnapshot
from cs_text_editor.models.document import BlockType, Line
from cs_text_editor.utils.segment_helpers import is_fence, line_raw
from cs_text_editor.views.pixel_layout import hit_test_line_x_raw

# 列表 / 任务标记正则：模块级预编译（与 editor.py 共享同一份定义）
_RE_TASK_MARKER = re.compile(r"^([-*+])\s+\[[ xX]\]\s+")  # 任务项前缀 - [ ] / - [x]
_RE_UO_MARKER = re.compile(r"^([-*+])\s+")  # 无序列表标记 - / * / +
_RE_O_MARKER = re.compile(r"^(\d+)\.\s+")  # 有序列表标记 N.


def _snap_indent_up(level: int, unit: int, limit: int) -> int:
    """缩进：向 unit 的倍数上取一级，钳制到 limit。"""
    return min(((level // unit) + 1) * unit, limit)


def _snap_indent_down(level: int, unit: int) -> int:
    """降级：向 unit 的倍数下取一级（不含当前），最小 0。"""
    if level <= 0:
        return 0
    return max(((level - 1) // unit) * unit, 0)


def _shift_cursor_off(cur_off: int, old_prefix_len: int, new_prefix_len: int, new_raw_len: int) -> int:
    """缩进 / 降级后光标位置：保留内容内相对偏移；光标在前缀内则落到内容首。

    仅前缀长度变化时同步平移光标，使光标在文字中的位置保持不变（自然丝滑）。
    """
    if cur_off >= old_prefix_len:
        off = cur_off + (new_prefix_len - old_prefix_len)
    else:
        off = new_prefix_len
    return max(0, min(off, new_raw_len))


def split_line_clipboard(clip_text: str) -> list[str] | None:
    """整行剪贴板判定：以换行结尾 → 返回去掉末尾换行后的行列表；否则 None。

    整行复制（Ctrl+C）/整行剪切（Ctrl+X）写入剪贴板的文本是「行 raw + 末尾换行」，
    末尾换行即整行剪贴板的标记（VSCode 约定）。handle_paste 据此把整行插到光标
    所在整行之前，而不是插进光标处把行劈开。
    """
    if not clip_text:
        return None
    text = clip_text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.endswith("\n"):
        return None
    return text[:-1].split("\n")


def raw_offset_at(lines: list[Line], li: int | None, off: int) -> int:
    """光标（行号 + 行内 raw 偏移）→ 整篇源码文本里的偏移（源码模式切换用）。

    整篇文本 = ``"
".join(line.raw)``（parser.serialize 的口径）：第 i 行首偏移
    = 前 i 行的 (len(raw) + 1) 之和。``li`` 为 None（浏览态 / 未定位光标）时退回
    文档开头 0。
    """
    if li is None or not (0 <= li < len(lines)):
        return 0
    total = 0
    for i in range(li):
        total += len(lines[i].raw) + 1
    raw_len = len(lines[li].raw)
    return total + max(0, min(off, raw_len))


def line_col_at_raw_offset(lines: list[Line], offset: int) -> tuple[int, int]:
    """整篇源码文本偏移 → (行号, 行内 raw 偏移)：``raw_offset_at`` 的逆映射。

    偏移落在行尾（该行 raw 末）→ 该行行尾；落在行间换行符上/越界 → 贴到相邻
    行的行首 / 末行行尾（不越界）。空文档返回 (0, 0)。
    """
    if not lines:
        return 0, 0
    offset = max(0, offset)
    acc = 0
    for i, line in enumerate(lines):
        raw_len = len(line.raw)
        if offset <= acc + raw_len:
            return i, offset - acc
        acc += raw_len + 1  # 跨过本行 + 它的换行符
    last = len(lines) - 1
    return last, len(lines[last].raw)


def _fix_ime_doubling(value: str, last_value: str) -> str:
    """修正 Windows IME composing/commit text 完美翻倍（value = X + X）。

    Windows 五笔/拼音等输入法在特定 TextField 配置下，composing 或 commit text
    会被完美翻倍（value = X + X，如 "wqwq"、"你你"）。按 ASCII/非 ASCII 分策略：

    - ASCII（composing 编码，如 "wqwq"）：阈值 >= 4 才折叠。避免误伤 "ww"、"//"
      等快速连击——len=2 双叠更可能是用户连击而非 IME 翻倍，折叠会丢字
      （last_value 已含首字符，折叠后 value==last_value 触发 ignore 吞掉第二个）。
      len>=4 时再用 last_value 区分合法连续输入：连续输入相同字符时 value 逐步
      累积（每次 +1 字符），last_value 是 value 去掉末字符，满足
      len(value)==len(last_value)+1 且 value.startswith(last_value)；IME 翻倍时
      value=X+X，len(value)=2*len(X)，不满足该条件（如 "wqwq" len=4 != len("wq")+1=3）。

    - 非 ASCII（commit 上屏中文/日文等，如 "你你"）：阈值 >= 2，但用 last_value
      区分 IME 翻倍 vs 合法连续输入：
      - last_value != X → IME 翻倍（新会话单次上屏 / composing 转上屏翻倍）→ 折叠
      - last_value == X → 合法连续（上一次已上屏 X，本次再上屏 X）→ 不折叠

    既修复单次上屏 "你你" 翻倍，又不误伤 "好好" / "aaaa" 合法连续输入。
    """
    if len(value) < 2 or len(value) % 2 != 0:
        return value
    half = len(value) // 2
    if value[:half] != value[half:]:
        return value
    x = value[:half]
    if all(ord(c) < 128 for c in value):
        # ASCII composing 翻倍：阈值 >= 4
        if len(value) >= 4:
            # 合法连续输入（value = last_value + 1 字符）不折叠：
            # 连续输入相同字符时 value 逐步累积，last_value 是 value 去掉末字符，
            # 满足 len(value)==len(last_value)+1 且 value.startswith(last_value)。
            # IME 翻倍时 value=X+X，len(value)=2*len(X)，不满足该条件。
            if last_value and len(value) == len(last_value) + 1 and value.startswith(last_value):
                return value
            return x
        return value
    # 非 ASCII commit 翻倍：last_value 区分合法连续
    # 合法连续输入（value = last_value + 1 字符，逐步累积，如 "你你你你" ← "你你你"）
    # 不折叠：满足 len(value)==len(last_value)+1 且 value.startswith(last_value)，
    # 与 ASCII 分支同型。IME 翻倍时 value=X+X，len(value)=2*len(X)，不满足该条件。
    if last_value and len(value) == len(last_value) + 1 and value.startswith(last_value):
        return value
    if not last_value:
        # 新会话单次上屏翻倍（如 "你你" ← ""）→ 折叠
        return x
    # composing 编码（全 ASCII，如 "wq"）转上屏翻倍：整段被 X+X 替换 → 折叠。
    # 其余情况（last_value 含非 ASCII，如 "你"*13+"i" → "你"*14、连续上屏同字）
    # 一律保留——折叠会吞掉用户已输入内容（整行丢失根因），宁可保留重复字符。
    if all(ord(c) < 128 for c in last_value):
        return x
    return value


def _vline_off_at_x(visual_lines, vline_idx: int, x: float) -> int | None:
    """在指定视觉行上用 X 像素命中 raw 偏移（vline.start_raw + local_off）。"""
    if vline_idx < 0 or vline_idx >= len(visual_lines):
        return None
    vline = visual_lines[vline_idx]
    local_off = hit_test_line_x_raw(vline.offsets_x, x - vline.offset_x)
    return vline.start_raw + local_off


def _table_cells(line: Line) -> list[str]:
    """表格行 raw 拆分为单元格文本列表（去首尾 | 与空白后按 | 切分）。"""
    return [cell.strip() for cell in line.raw.strip().strip("|").split("|")]


# ============ 列表前缀重建 ============
def _rebuild_list_prefix(
    level: int, body: str, block_type: BlockType, task: bool, checked: bool,
    restart_num: bool,
) -> str:
    """按缩进级别重建列表前缀。

    restart_num=True 时有序列表序号重置为 1（嵌套子列表自然重新计数）。
    任务列表保留原标记符号与勾选状态。
    body 为去掉前导缩进的前缀原文（含标记符号），用于提取原 marker / 序号。
    """
    indent_sp = " " * level
    if task:
        marker = m.group(1) if (m := _RE_UO_MARKER.match(body)) else "-"
        return f"{indent_sp}{marker} [{'x' if checked else ' '}] "
    if block_type == BlockType.LIST_O:
        num = "1" if restart_num else m.group(1) if (m := _RE_O_MARKER.match(body)) else "1"
        return f"{indent_sp}{num}. "
    marker = m.group(1) if (m := _RE_UO_MARKER.match(body)) else "-"
    return f"{indent_sp}{marker} "


# ============ VSCode 风格词边界 ============
def _char_kind(ch: str) -> str:
    """字符类别分类（VSCode 风格词边界）。

    - space：空白字符
    - cjk：CJK 统一表意文字 + 日韩文（连续视为一词）
    - word：字母数字 + 下划线
    - punct：标点 / Markdown 语法字符等
    """
    if ch.isspace():
        return "space"
    cp = ord(ch)
    if (
        0x4E00 <= cp <= 0x9FFF  # CJK 统一表意
        or 0x3040 <= cp <= 0x30FF  # 平假名 + 片假名
        or 0xAC00 <= cp <= 0xD7AF  # 韩文音节
        or 0x3400 <= cp <= 0x4DBF  # CJK 扩展 A
        or 0xF900 <= cp <= 0xFAFF  # CJK 兼容表意
    ):
        return "cjk"
    if ch.isalnum() or ch == "_":
        return "word"
    return "punct"


def _select_word_bounds(raw: str, off: int) -> tuple[int, int] | None:
    """从 raw[off] 向左右扩展到同类词边界，返回 (start, end) 或 None。

    VSCode 风格：同类别连续区间。CJK 与 word 互相合并（中英混排词）。
    空白字符不选（改为选最近非空字符）；整行全空白返回 None。
    off 会被钳制到 [0, len(raw)]。

    行尾边界（off == len(raw)）：左侧字符若为 punct 则选中末尾标点段（VSCode 行为）；
    左侧字符若为 word/cjk 则无词可选，返回 None（保留光标，不丢失编辑态）。
    """
    n = len(raw)
    if n == 0:
        return None
    off = max(0, min(off, n))
    # 行尾边界：根据左侧字符决定是否可选词
    if off == n:
        kind = _char_kind(raw[n - 1])
        if kind == "space":
            return None  # 末尾是空白，无词可选
        if kind in ("cjk", "word"):
            return None  # 末尾是字母/CJK，行尾双击无词可选（保留光标）
        # kind == "punct"：选中末尾连续标点段
        end = n
        start = n - 1
        while start > 0 and _char_kind(raw[start - 1]) == "punct":
            start -= 1
        return (start, end)
    kind = _char_kind(raw[off])
    if kind == "space":
        # 向左找首个非空
        left = off
        while left > 0 and raw[left - 1].isspace():
            left -= 1
        if left > 0 and not raw[left - 1].isspace():
            left -= 1
            kind = _char_kind(raw[left])
            off = left
        else:
            # 向右找首个非空
            right = off
            while right < n and raw[right].isspace():
                right += 1
            if right < n:
                off = right
                kind = _char_kind(raw[off])
            else:
                return None  # 整行全空白
    # 同类向左扩展
    start = off
    if kind in ("cjk", "word"):
        while start > 0 and _char_kind(raw[start - 1]) in ("cjk", "word"):
            start -= 1
    else:  # punct
        while start > 0 and _char_kind(raw[start - 1]) == "punct":
            start -= 1
    # 同类向右扩展
    end = off + 1
    if kind in ("cjk", "word"):
        while end < n and _char_kind(raw[end]) in ("cjk", "word"):
            end += 1
    else:  # punct
        while end < n and _char_kind(raw[end]) == "punct":
            end += 1
    return (start, end)


# ============ 向外选区高亮映射 ============
def _blank_line_selected(
    li: int, a_li: int, a_off: int, b_li: int, b_off: int,
) -> bool:
    """空白行（空 / 仅空格）是否参与选区（纯判定，供高亮映射使用）。

    空白行没有可见字符，必须把「被选区跨过」与「选区终点恰在行首」区分开：
    - 单行选区：首尾偏移不同才算有选区；
    - 选区从本行向下跨出：本行属于选区（含空行锚点 a_off == 0）；
    - 选区在本行结束：终点在行首（b_off == 0）不含本行，落在行内才含；
    - 严格介于首尾之间的行：整行被跨过，必选中。

    仅空格行内的空格按真实选区范围做字符级高亮；行尾换行符是否选中是另一
    维度，由 `_outward_eol_selected` 单独判定。
    """
    if a_li == b_li:
        return a_off != b_off
    if li == a_li:
        return True
    if li == b_li:
        return b_off > 0
    return a_li < li < b_li


def _outward_eol_selected(
    li: int, outward_sel: tuple[int, int, int, int] | None,
) -> bool:
    """本行行尾的换行符是否在选区内（纯判定）。

    换行符位于行 li 末尾、行 li+1 开头；选区（自动归一化）跨到后续行
    即 b_li > li 时，该换行符才被选中。单行选区、选区终点行的换行符
    都不在内；锚点行的换行符随向下跨越被选中。
    """
    if outward_sel is None:
        return False
    a_li, a_off, b_li, b_off = outward_sel
    if (a_li, a_off) > (b_li, b_off):
        a_li, a_off, b_li, b_off = b_li, b_off, a_li, a_off
    return a_li <= li < b_li


def _build_highlight_map(
    lines: list[Line], outward_sel: tuple[int, int, int, int] | None,
) -> dict[int, tuple[int, int]]:
    """预计算向外选区高亮映射 {li: (start_off, end_off)}。

    选区边界自动归一化（a <= b）。
    返回稳定 dict，供 LineView 的 @ft.memo 命中（身份比较稳定，避免逐行重算）。

    **围栏岛屿（代码块/表格/公式/TOC）按整块参与**：只要它的行号落在选区范围内，
    映射里就是整块的范围 (0, len(raw))，而不是边界行被裁出来的那一小截。
    原因有两条，都是围栏块的结构决定的：
    - 屏幕上没有"代码内部第 N 个字符的 raw 偏移"这种东西（行号列、软折行、
      头部工具栏都不在 raw 里），按 raw 偏移做字符级高亮只会错位；
    - 拖选命中围栏块时目标偏移恒为该行行首（见 `LineLayoutCache.hit_test`），
      若照抄边界规则，块会得到 (0, 0) 这种零长度区间 —— 整块渲染不出任何选中态，
      而它明明是选区的一部分。
    整块参与后，`outward_range` 非空即"本块被选中"，渲染层据此整块着色。

    **空白行（空 / 仅空格）同样以「出现即选中」表达**：空白行没有字符可铺
    字形底色，渲染层看到 outward_range 非空就在行尾画一个代表换行符的
    「空字符」选中色块。因此映射只为真正被选区覆盖的空白行写入条目
    （规则见 `_blank_line_selected`），终点在行首的空白行与零长度选区不写入
    ——否则一拖过行首就会多亮一行。
    """
    if outward_sel is None:
        return {}
    a_li, a_off, b_li, b_off = outward_sel
    if (a_li, a_off) > (b_li, b_off):
        a_li, a_off, b_li, b_off = b_li, b_off, a_li, a_off
    n = len(lines)
    lo = max(a_li, 0)
    hi = min(b_li, n - 1)
    result: dict[int, tuple[int, int]] = {}
    for li in range(lo, hi + 1):
        raw = line_raw(lines[li])
        line_raw_len = len(raw)
        if is_fence(lines[li]):
            # 围栏块：整块原子参与（见 docstring）
            result[li] = (0, line_raw_len)
        elif not raw.strip():
            # 空白行：只写入确实参与选区的行（见 docstring），并保留真实字符级
            # 范围（仅空格行选中部分空格时只铺那一截）；空行 raw_len=0 恒为 (0,0)。
            if _blank_line_selected(li, a_li, a_off, b_li, b_off):
                if li == a_li and li == b_li:
                    result[li] = (a_off, b_off)
                elif li == a_li:
                    result[li] = (a_off, line_raw_len)
                elif li == b_li:
                    result[li] = (0, b_off)
                else:
                    result[li] = (0, line_raw_len)
        elif li == a_li and li == b_li:
            result[li] = (a_off, b_off)
        elif li == a_li:
            result[li] = (a_off, line_raw_len)
        elif li == b_li:
            result[li] = (0, b_off)
        else:
            result[li] = (0, line_raw_len)
    return result


# ============ raw 偏移步进 ============
def _step_left(lines: list[Line], li: int, off: int) -> tuple[int, int] | None:
    """向左步进一个 raw 偏移：行内左移，行首则跳上一行尾（跳过围栏块）。

    返回 None 表示已到文档起点。
    """
    if off > 0:
        return (li, off - 1)
    if li <= 0:
        return None
    prev = lines[li - 1]
    if is_fence(prev):
        return None
    return (li - 1, len(line_raw(prev)))


def _step_right(lines: list[Line], li: int, off: int) -> tuple[int, int] | None:
    """向右步进一个 raw 偏移：行内右移，行尾则跳下一行首（跳过围栏块）。

    返回 None 表示已到文档末尾。
    """
    if not (0 <= li < len(lines)):
        return None
    cur_raw = line_raw(lines[li])
    if off < len(cur_raw):
        return (li, off + 1)
    if li >= len(lines) - 1:
        return None
    nxt = lines[li + 1]
    if is_fence(nxt):
        return None
    return (li + 1, 0)


# ============ 行高前缀和 ============
def _build_offset_prefix(heights: list[float]) -> list[float]:
    """从行高列表构建前缀和数组：prefix[i] = sum(heights[0..i-1])。

    prefix[0] = 0.0，prefix[n] = 总高度。O(n) 一次性构建，后续 O(1) 查表。
    用于 _estimate_line_offset 的前缀和缓存。
    """
    prefix = [0.0] * (len(heights) + 1)
    for j, h in enumerate(heights):
        prefix[j + 1] = prefix[j] + h
    return prefix


# ============ 编辑器快照 ============
def _make_snapshot(
    cursor_li: int | None, cursor_off: int, raw_mode: bool,
    raw_draft: str, markdown: str,
) -> EditorSnapshot:
    """构造编辑器快照（撤销/重做栈元素）。

    markdown：序列化后的 Markdown 文本（raw_mode 下为 raw_draft）
    cursor_li：激活行号 | None（浏览态）
    cursor_off：行级 raw 偏移 0..len(line.raw)
    """
    return EditorSnapshot(
        markdown=markdown,
        cursor_li=cursor_li,
        cursor_off=cursor_off,
        raw_mode=raw_mode,
        raw_draft=raw_draft,
    )


# ============ 删除选区决策 ============
def _compute_delete_result(
    lines: list[Line], start_li: int, start_off: int,
    end_li: int, end_off: int, *, fence_atomic: bool = True,
) -> tuple[int, str, list[Line]] | None:
    """计算删除选区后的结果，返回 (合并行索引, 合并行 raw, 新行列表) 或 None。

    - 单行删除：新行列表 = 原 lines（同一引用，行数不变），仅合并行 raw 变化
    - 多行删除：新行列表 = lines[:start_li+1] + lines[end_li+1:]（行数减少）
    - 围栏块（代码块/表格/公式/TOC）按**整块原子**参与：起点落在围栏行按行首 0
      处理，终点落在围栏行按行尾 len(raw) 处理，与高亮映射 / extract_outward_text
      的整块口径一致（拖选命中围栏块时偏移恒为行首，按偏移裁切会得到半截围栏）。
      若合并行原本是围栏块，调用方负责替换为重新解析的新行（reparse_line_atomic
      不会把 CODE/MATH/TABLE 转回普通块）。
      ``fence_atomic=False`` 供纯文本文档（整篇一个 CODE 行、raw 即正文）走普通
      raw 切片，避免单行选区被误判成「整篇一个围栏块」而删光全文。

    纯决策函数：不触发 reparse / mark_dirty / set_cursor，调用方负责执行副作用。
    边界无效（行号越界）时返回 None。
    """
    n = len(lines)
    if not (0 <= start_li < n and 0 <= end_li < n) or start_li > end_li:
        return None
    if start_li == end_li:
        line = lines[start_li]
        if fence_atomic and is_fence(line):
            return (start_li, "", lines)
        cur_raw = line_raw(line)
        start = max(0, min(start_off, len(cur_raw)))
        end = max(start, min(end_off, len(cur_raw)))
        new_raw = cur_raw[:start] + cur_raw[end:]
        return (start_li, new_raw, lines)
    start_line = lines[start_li]
    end_line = lines[end_li]
    start_raw = line_raw(start_line)
    end_raw = line_raw(end_line)
    start = 0 if fence_atomic and is_fence(start_line) else max(
        0, min(start_off, len(start_raw))
    )
    end = len(end_raw) if fence_atomic and is_fence(end_line) else max(
        0, min(end_off, len(end_raw))
    )
    merged = start_raw[:start] + end_raw[end:]
    new_lines = lines[:start_li + 1] + lines[end_li + 1:]
    return (start_li, merged, new_lines)


# ============ 源码草稿 → 文档行（按文档类型分流）============
def parse_draft_lines(document, text: str) -> list:
    """把「源码草稿文本」解析成文档行，按文档类型选择解析器。

    为什么必须分流：源码模式（RawEditor）/ 撤销恢复拿到的是**整篇纯文本**，
    对 Markdown 文档要按行结构解析；而纯文本文档（.py/.txt…）整篇就是一个
    代码块，按 Markdown 解析会把源码拆成一堆段落/标题（`#include` 变 H1、
    `---` 变分隔线），回写文档即丢失纯文本形态。

    Args:
        document: 目标文档（只读 `plain` 与首行 lang，不修改它）。
        text: 整篇文本（\\n 换行）。

    Returns:
        可直接赋给 `document.lines` 的行列表。
    """
    if getattr(document, "plain", False):
        lang = document.lines[0].lang if document.lines else ""
        return parser.parse_plain_text(text, lang).lines
    return parser.parse_markdown(text).lines
