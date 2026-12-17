"""目录（大纲）派生：从 Document 提取标题条目 + 「光标所在章节」定位。

纯函数、无 UI 依赖：编辑器与各类大纲面板共用同一口径的标题派生。

两种条目口径，用途不同（**别混用**）：

- `compute_toc(document)` → [(line_idx, level, text), ...]：**行号**口径。
  文档内 `[toc]` 卡片、编辑器 `toc_entries` 用它（它们要在正文里定位）。
- `compute_toc_nodes(document)` → [(Line, level, text), ...]：**行对象**口径。
  侧栏大纲用它：行对象是稳定的，插入一行不会让后面所有条目「重新编号」，
  于是大纲的行控件可以整批复用（详情见 views/outline_panel.py 的重渲染预算）。

两者共用同一段「标题 → 文本」的提取（`_heading_text`），口径不会分叉。
"""

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from operator import itemgetter

from cs_markdown_editor.models.document import BlockType, Document, Line, SegType

#: 行号口径条目里「行号」所在的位置
_LINE = itemgetter(0)


def _heading_text(line: Line) -> str:
    """标题行的显示文本：去掉 `#` 前缀段，拼其余段并 strip（唯一口径）。"""
    return "".join(
        s.text for s in line.segments if s.seg_type != SegType.HEADING_PREFIX
    ).strip()


def compute_toc(document: Document) -> list[tuple[int, int, str]]:
    """行号口径：返回 [(line_idx, level, text), ...]（`[toc]` 卡片 / 编辑器用）。"""
    if document is None:
        return []
    result: list[tuple[int, int, str]] = []
    for i, line in enumerate(document.lines):
        if line.block_type != BlockType.HEADING:
            continue
        text = _heading_text(line)
        if text:
            result.append((i, line.level, text))
    return result


def compute_toc_nodes(document: Document) -> list[tuple[Line, int, str]]:
    """行对象口径：返回 [(line, level, text), ...]（侧栏大纲用）。

    与 `compute_toc` 的差别只有「身份」：这里用**行对象**而不是行号指认目标。
    行对象在「插入/删除一行」时不会变，所以大纲的行控件不会因为行号整体挪位
    而全部重建（那次重建实测 40~60ms/行结构编辑）。
    """
    if document is None:
        return []
    result: list[tuple[Line, int, str]] = []
    for line in document.lines:
        if line.block_type != BlockType.HEADING:
            continue
        text = _heading_text(line)
        if text:
            result.append((line, line.level, text))
    return result


def toc_heading_signature(document: Document) -> tuple[tuple[int, str], ...]:
    """大纲的**缓存签名**：标题的 (级别, 原文) 序列 —— **不含行号**。

    行号会被任意一次「换行 / 删行」整体改写，但它并不改变「大纲长什么样」：
    条目文本、级别、顺序全都没变。签名里去掉行号，于是插入一行不再让大纲
    整列重建（`views/outline_panel.py` 的 use_memo 依赖它）。
    标题增删 / 改级别 / 改文字仍会变 → 该重建时照样重建。
    """
    if document is None:
        return ()
    return tuple(
        (line.level, line.raw)
        for line in document.lines
        if line.block_type == BlockType.HEADING and _heading_text(line)
    )


def line_indices(document: Document) -> dict[int, int]:
    """行对象 → 当前行号（按 `id(line)` 建表，O(n) 一次）。

    给「以行对象为目标」的视图在**动作时刻**解析真实行号（点击跳转、光标定位）。
    用身份而非 `==`：文档里可以有两行文本完全相同（两个空段落、两段一样的正文），
    值相等会把跳转送到错的那一行。
    """
    if document is None:
        return {}
    return {id(line): i for i, line in enumerate(document.lines)}


def active_node_index(
    nodes: Sequence[tuple[Line, int, str]],
    document: Document,
    cursor_line: int | None,
) -> int | None:
    """光标所在段落 → 它所属章节的行对象条目下标（无则 None）。

    与 `active_entry_index` 同一口径（光标行之前含本行最近的一条标题；首条标题
    之前的导语不属于任何章节），但输入是行对象条目，行号在**本次调用时**现查，
    因此插入/删除行之后依然准确。
    """
    if cursor_line is None or cursor_line < 0 or not nodes or document is None:
        return None
    index_of = line_indices(document)
    line_numbers = [
        index_of.get(id(line), -1) for line, _lvl, _text in nodes
    ]  # 与 nodes 同序（nodes 按文档顺序产出）
    found = bisect_left(line_numbers, cursor_line + 1) - 1
    return found if found >= 0 and line_numbers[found] >= 0 else None


def active_entry_index(
    toc_entries: Sequence[tuple[int, int, str]],
    cursor_line: int | None,
) -> int | None:
    """光标所在段落 → 它所属章节的标题在 `toc_entries` 里的下标（无则 None）。

    「所属章节」= 光标行之前（含光标行本身）最近的一条标题：光标在正文段落里，
    高亮的是它上面那个标题；光标停在标题行上，高亮的就是这条标题本身。

    口径（三处共用同一份回答，不允许各自再写一遍）：
    - `toc_entries` 由 `compute_toc` 生成，天然按行号升序 → 二分查 O(log n)；
    - 光标在**首条标题之前**（文档开头的导语）→ None：那里不属于任何章节，
      强行高亮第一条会骗人；
    - `cursor_line` 为 None / 负数（无光标，如对比视口失焦）→ None。

    例（标题在 0 / 4 / 9 行）：line=0→0, 3→0, 4→1, 8→1, 9→2, 100→2, -1→None。
    """
    if cursor_line is None or cursor_line < 0 or not toc_entries:
        return None
    # bisect_right(…, cursor_line, key=行号) - 1 = 「行号 ≤ 光标的最后一条」
    found = bisect_right(toc_entries, cursor_line, key=_LINE) - 1
    return found if found >= 0 else None
