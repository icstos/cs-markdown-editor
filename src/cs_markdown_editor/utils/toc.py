"""目录（大纲）派生：从 Document 提取标题条目 + 「光标所在章节」定位。

纯函数、无 UI 依赖：编辑器与各类大纲面板共用同一口径的标题派生。
"""

from bisect import bisect_right
from collections.abc import Sequence
from operator import itemgetter

from cs_markdown_editor.models.document import BlockType, Document, SegType

#: 条目元组里「行号」所在的位置（compute_toc 的输出顺序：(line_idx, level, text)）
_LINE = itemgetter(0)


def compute_toc(document: Document) -> list[tuple[int, int, str]]:
    """复用 editor.toc_entries 的派生逻辑：返回 [(line_idx, level, text), ...]。"""
    if document is None:
        return []
    result: list[tuple[int, int, str]] = []
    for i, line in enumerate(document.lines):
        if line.block_type != BlockType.HEADING:
            continue
        text = "".join(
            s.text for s in line.segments if s.seg_type != SegType.HEADING_PREFIX
        ).strip()
        if text:
            result.append((i, line.level, text))
    return result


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
