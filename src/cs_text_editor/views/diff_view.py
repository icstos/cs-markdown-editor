"""文件对比：双编辑器行级 diff 计算 + 间隙对齐。

基于 difflib.SequenceMatcher 做行级 diff，为两个 MarkdownEditor 实例计算：
- marks：每行的 diff 标记（"equal"|"added"|"removed"|"modified"）
- gaps：对齐间隙（一侧有行另一侧没有时，在缺失侧插入等高占位容器）

这样两个编辑器可以原生编辑，同时通过背景色 + 间隙对齐直观展示差异。

对外只暴露两个纯函数：
- compute_diff_for_editors：行级标记 + 间隙，返回 (marks_left, marks_right,
  gaps_left, gaps_right)
- compute_changed_ranges：改行的字符级变更区间，叠加在行底色之上
"""

import difflib

# 行内字符级细化（compute_changed_ranges）的行数上限：它是"整行红绿"之上的
# 锦上添花，而每多算一次就等于把行级 difflib 再跑一遍（同一份文本）。超过这个
# 规模时直接放弃字符区间，行级底色照旧 —— 编辑期间每次击键都会重算一次 diff，
# 大文件上这层开销必须有个硬上限。
_MAX_CHAR_DIFF_LINES = 4000

# 间隙默认估算高度：body_font_size(16) * line_height(1.6) + padding(4) ≈ 30
_DEFAULT_GAP_HEIGHT = 30.0


def compute_diff_for_editors(
    left_text: str,
    right_text: str,
    gap_height: float = _DEFAULT_GAP_HEIGHT,
) -> tuple[dict, dict, dict, dict]:
    """为双编辑器模式计算 diff 标记和间隙。

    返回 (marks_left, marks_right, gaps_left, gaps_right)：
    - marks_left: {line_idx: "equal"|"removed"|"modified"} 左侧每行标记
    - marks_right: {line_idx: "equal"|"added"|"modified"} 右侧每行标记
    - gaps_left: {after_line_idx: [height, ...]} 左侧需插入的间隙（-1=首行前）
    - gaps_right: {after_line_idx: [height, ...]} 右侧需插入的间隙（-1=首行前）

    算法：difflib 行级 diff，delete→左侧标记 removed + 右侧插入间隙，
    insert→右侧标记 added + 左侧插入间隙，replace→两侧标记 modified + 短侧补间隙。
    """
    left_lines = left_text.splitlines()
    right_lines = right_text.splitlines()
    matcher = difflib.SequenceMatcher(None, left_lines, right_lines, autojunk=False)

    marks_left: dict[int, str] = {}
    marks_right: dict[int, str] = {}
    gaps_left: dict[int, list[float]] = {}
    gaps_right: dict[int, list[float]] = {}

    last_left = -1   # 最后处理的左侧行号（间隙插入锚点）
    last_right = -1  # 最后处理的右侧行号（间隙插入锚点）

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2), strict=True):
                marks_left[i] = "equal"
                marks_right[j] = "equal"
                last_left = i
                last_right = j
        elif tag == "replace":
            left_count = i2 - i1
            right_count = j2 - j1
            for i in range(i1, i2):
                marks_left[i] = "modified"
                last_left = i
            for j in range(j1, j2):
                marks_right[j] = "modified"
                last_right = j
            # 短侧补间隙对齐
            if left_count > right_count:
                gaps_right.setdefault(last_right, []).extend(
                    [gap_height] * (left_count - right_count)
                )
            elif right_count > left_count:
                gaps_left.setdefault(last_left, []).extend(
                    [gap_height] * (right_count - left_count)
                )
        elif tag == "delete":
            # 仅左侧有行：标记 removed，右侧补间隙
            for i in range(i1, i2):
                marks_left[i] = "removed"
                last_left = i
            gaps_right.setdefault(last_right, []).extend(
                [gap_height] * (i2 - i1)
            )
        elif tag == "insert":
            # 仅右侧有行：标记 added，左侧补间隙
            for j in range(j1, j2):
                marks_right[j] = "added"
                last_right = j
            gaps_left.setdefault(last_left, []).extend(
                [gap_height] * (j2 - j1)
            )

    return marks_left, marks_right, gaps_left, gaps_right


def compute_changed_ranges(
    left_text: str,
    right_text: str,
) -> tuple[dict[int, list[tuple[int, int]]], dict[int, list[tuple[int, int]]]]:
    """行内**字符级**变更区间：{行号: [(起, 止), ...]}，左右各一份。

    为什么需要：仅有整行红 / 绿底色时，"这一行被改了"看得见、"改了哪几个字"看不见
    —— 一行 80 个字符里改了 3 个，整行铺满红底等于没有信息。VSCode 的并排对比正是
    在行底色之上再叠一层更深的字符高亮，这里复刻同一层。

    只处理行级 diff 里的 `replace`（改行）配对：纯增 / 纯删的行不需要字符区间
    （整行就是变更），而 `equal` 行没有变更。多出来的那几行（一侧比另一侧多）
    按整行标记。

    规模上限见 `_MAX_CHAR_DIFF_LINES`：超过时返回空 dict，行级底色照旧。

    配对方式是**按序对齐**（第 k 行对第 k 行），不是最优字符串对齐：VSCode 对
    改行块内部也做近似对齐，但对我们的用途（同段内改写）顺序配对在绝大多数情况下
    与之一致，且不会引入"看起来更对、实际更乱"的跨行错配。

    返回空 dict 表示没有改行 —— 调用方据此完全不叠加字符层（零开销）。
    """
    left_lines = left_text.splitlines()
    right_lines = right_text.splitlines()
    if len(left_lines) + len(right_lines) > _MAX_CHAR_DIFF_LINES:
        return {}, {}
    matcher = difflib.SequenceMatcher(None, left_lines, right_lines, autojunk=False)
    ranges_left: dict[int, list[tuple[int, int]]] = {}
    ranges_right: dict[int, list[tuple[int, int]]] = {}

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "replace":
            continue
        for k in range(max(i2 - i1, j2 - j1)):
            li, rj = i1 + k, j1 + k
            has_l, has_r = li < i2, rj < j2
            if has_l and has_r:
                l_ranges, r_ranges = _line_char_ranges(left_lines[li], right_lines[rj])
                if l_ranges:
                    ranges_left[li] = l_ranges
                if r_ranges:
                    ranges_right[rj] = r_ranges
            elif has_l:
                ranges_left[li] = [(0, len(left_lines[li]))]
            elif has_r:
                ranges_right[rj] = [(0, len(right_lines[rj]))]

    return ranges_left, ranges_right


def _line_char_ranges(left: str, right: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """两行的字符级差异区间（各自的"非 equal"片段），空区间不入列。"""
    matcher = difflib.SequenceMatcher(None, left, right, autojunk=False)
    left_ranges: list[tuple[int, int]] = []
    right_ranges: list[tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i2 > i1:
            left_ranges.append((i1, i2))
        if j2 > j1:
            right_ranges.append((j1, j2))
    return left_ranges, right_ranges
