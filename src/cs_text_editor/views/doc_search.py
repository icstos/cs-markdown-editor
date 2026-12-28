"""文档内搜索 / 替换计算（浮层搜索与替换共用，纯函数无 UI）。

复用 services.search 的行级正则匹配与反向引用展开：
- 匹配基于每行 raw 文本（与侧边栏当前文档搜索同口径），返回 (li, s, e) raw 区间；
- 编辑器渲染侧按 raw→flat 映射把区间落到可见文本做装饰高亮（装饰层，不改文档）；
- 替换计算只产出「已展开反向引用」的替换文本 / 批量 replacements 列表，实际写回
  由编辑器替换闭包（views.editor._replace）完成，本模块不持有文档状态。

对外接口：
- compute_doc_matches(document, query, case_sensitive, regex) -> list[(li, s, e)]
  按行号 → 行内起点的字典序排列；正则非法/空查询返回 []。
- expand_doc_match(document, li, start, end, query, replace_text, case_sensitive, regex) -> str
- build_doc_replacements(document, matches, query, replace_text, case_sensitive, regex)
  -> list[(li, [(s, e, new_text), ...])]
"""

from cs_text_editor.models.document import Document
from cs_text_editor.services.search import (
    build_query_regex,
    expand_replacement,
    find_match_at,
    match_lines,
)

# 单次渲染可接受的高亮区间上限（超长文档保护；超限截断并在 UI 层展示总数截断）
_MAX_DOC_MATCHES = 10000


def compute_doc_matches(
    document: Document | None,
    query: str,
    case_sensitive: bool,
    regex: bool,
    limit: int = _MAX_DOC_MATCHES,
) -> list[tuple[int, int, int]]:
    """计算当前文档的匹配列表 [(li, s, e), ...]（li / s 升序）。

    - 空查询 / document 为空 / 正则非法（build_query_regex 返回 None）→ []
    - 超过 limit 时截断（保前 limit 条，行号升序）
    """
    if document is None or not query.strip():
        return []
    pattern = build_query_regex(query, case_sensitive, False, regex)
    if pattern is None:
        return []
    results = match_lines(document, pattern)
    flat: list[tuple[int, int, int]] = []
    for li, matches in results:
        for s, e in matches:
            flat.append((li, s, e))
            if len(flat) >= limit:
                return flat
    return flat


def expand_doc_match(
    document: Document | None,
    li: int,
    start: int,
    end: int,
    query: str,
    replace_text: str,
    case_sensitive: bool,
    regex: bool,
) -> str:
    """展开单个匹配的替换文本：正则模式支持 $N / \\1 反向引用，字面量模式原样返回。

    找不到对应 Match（行号越界 / 模式无效 / 偏移已变化）时回退 replace_text，
    保证替换永远不会因展开失败而丢失文本。
    """
    if not regex:
        return replace_text
    if document is None or not (0 <= li < len(document.lines)):
        return replace_text
    pattern = build_query_regex(query, case_sensitive, False, True)
    if pattern is None:
        return replace_text
    raw = document.lines[li].raw or ""
    match = find_match_at(pattern, raw, start, end)
    if match is None:
        return replace_text
    return expand_replacement(match, replace_text, True)


def build_doc_replacements(
    document: Document | None,
    matches: list[tuple[int, int, int]],
    query: str,
    replace_text: str,
    case_sensitive: bool,
    regex: bool,
) -> list[tuple[int, list[tuple[int, int, str]]]]:
    """把匹配列表转换为 replace_all_in_doc 所需的 replacements 输入。

    返回 [(li, [(s, e, new_text), ...]), ...]（li 升序）；regex 模式下逐条展开
    反向引用，行号越界的匹配跳过。
    """
    if document is None or not matches:
        return []
    pattern = build_query_regex(query, case_sensitive, False, True) if regex else None
    grouped: dict[int, list[tuple[int, int, str]]] = {}
    for li, start, end in matches:
        if not (0 <= li < len(document.lines)):
            continue
        if regex and pattern is not None:
            raw = document.lines[li].raw or ""
            match = find_match_at(pattern, raw, start, end)
            new_text = (
                expand_replacement(match, replace_text, True)
                if match is not None
                else replace_text
            )
        else:
            new_text = replace_text
        grouped.setdefault(li, []).append((start, end, new_text))
    return sorted(grouped.items())
