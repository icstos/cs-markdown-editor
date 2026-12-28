"""文档内搜索：匹配计算 + 行渲染装饰切分（纯函数单测）。

不启动 Flet 页面；compute_doc_matches 基于 parser 解析的 Document，
decorate_search_hits 构造纯 ft.TextSpan 列表验证区间切分/着色。
"""



from ui import ft

import cs_text_editor.parser as parser
from cs_text_editor.views._spans import decorate_search_hits
from cs_text_editor.views.doc_search import (
    build_doc_replacements,
    compute_doc_matches,
    expand_doc_match,
)


def _span(text: str) -> ft.TextSpan:
    return ft.TextSpan(text, style=ft.TextStyle(size=14, color="#111111"))


def test_compute_matches_basic():
    doc = parser.parse_markdown("# Hello\nworld hello")
    m = compute_doc_matches(doc, "hello", case_sensitive=False, regex=False)
    # 行 0 "# Hello" 命中 "Hello"（raw 2..7）；行 1 "world hello" 命中末尾
    assert (0, 2, 7) in m
    assert (1, 6, 11) in m
    assert m == sorted(m)


def test_compute_matches_case_sensitive():
    doc = parser.parse_markdown("# Hello\nhello")
    m = compute_doc_matches(doc, "hello", case_sensitive=True, regex=False)
    # "# Hello" 内含大写 Hello，不命中小写 hello → 仅第 2 行
    assert m == [(1, 0, 5)]


def test_compute_matches_regex_and_invalid():
    doc = parser.parse_markdown("abc abc\nxyz")
    m = compute_doc_matches(doc, r"a.c", case_sensitive=False, regex=True)
    assert len(m) == 2
    # 非法正则 → 无匹配（不抛异常）
    assert compute_doc_matches(doc, "[", case_sensitive=False, regex=True) == []
    # 空查询 → 无匹配
    assert compute_doc_matches(doc, "  ", case_sensitive=False, regex=False) == []


def test_decorate_slices_and_colors():
    # flat text = "hello world"，两个 span：text_a="hello"，text_b=" world"
    spans = [_span("hello"), _span(" world")]
    # raw 与 flat 同构（无折叠标记），len=12
    raw_to_flat = list(range(12))
    hits = [(1, 4, False), (6, 11, True)]  # "ell" 普通 + "world" 当前
    out = decorate_search_hits(spans, raw_to_flat, hits, "#FFE082", "#FFB300")
    joined = "".join(s.text for s in out)
    assert joined == "hello world"  # 切分不改文本
    colored = [s for s in out if s.style.bgcolor is not None]
    assert any(s.text == "world" and s.style.bgcolor == "#FFB300" for s in colored)
    assert any(s.text == "ell" and s.style.bgcolor == "#FFE082" for s in colored)
    plain = "".join(s.text for s in out if s.style.bgcolor is None)
    assert plain == "ho "  # 未命中部分保持无色且不丢字


def test_decorate_empty_or_zero_width_safe():
    spans = [_span("abc")]
    raw_to_flat = list(range(4))
    # 零宽命中（折叠退化）与无命中都不应炸、不丢字
    out = decorate_search_hits(spans, raw_to_flat, [], "#FFE082", "#FFB300")
    assert [s.text for s in out] == ["abc"]
    out2 = decorate_search_hits(
        spans, raw_to_flat, [(2, 2, True)], "#FFE082", "#FFB300"
    )
    assert "".join(s.text for s in out2) == "abc"
    assert all(s.style.bgcolor is None for s in out2)


# ---------------- 文档内替换计算（纯函数） ----------------


def test_expand_doc_match_literal_is_verbatim():
    doc = parser.parse_markdown("hello world")
    assert expand_doc_match(doc, 0, 0, 5, "hello", "$1", False, False) == "$1"


def test_expand_doc_match_regex_backrefs():
    doc = parser.parse_markdown("foo123bar")
    # 同时支持 VSCode $1 与 Python \\1 写法
    assert expand_doc_match(doc, 0, 0, 9, r"foo(\d+)bar", "[$1]", False, True) == "[123]"
    assert expand_doc_match(doc, 0, 0, 9, r"foo(\d+)bar", r"[\1]", False, True) == "[123]"


def test_expand_doc_match_fallback_on_invalid_target():
    doc = parser.parse_markdown("hello")
    assert expand_doc_match(doc, 99, 0, 5, "hello", "X", False, True) == "X"
    assert expand_doc_match(None, 0, 0, 5, "hello", "X", False, True) == "X"
    # 正则非法 / 找不到对应 Match：回退原文替换文本
    assert expand_doc_match(doc, 0, 0, 5, "[", "X", False, True) == "X"
    assert expand_doc_match(doc, 0, 1, 3, "hello", "X", False, True) == "X"


def test_build_doc_replacements_groups_and_expands():
    doc = parser.parse_markdown("foo123bar foo456bar\nplain\nfoo789bar")
    matches = compute_doc_matches(doc, r"foo(\d+)bar", False, True)
    reps = build_doc_replacements(doc, matches, r"foo(\d+)bar", "<$1>", False, True)
    assert reps == [
        (0, [(0, 9, "<123>"), (10, 19, "<456>")]),
        (2, [(0, 9, "<789>")]),
    ]


def test_build_doc_replacements_literal_and_empty():
    doc = parser.parse_markdown("abc abc")
    matches = compute_doc_matches(doc, "abc", False, False)
    reps = build_doc_replacements(doc, matches, "abc", "XYZ", False, False)
    assert reps == [(0, [(0, 3, "XYZ"), (4, 7, "XYZ")])]
    assert build_doc_replacements(doc, [], "abc", "XYZ", False, False) == []
    assert build_doc_replacements(None, matches, "abc", "XYZ", False, False) == []


def test_build_doc_replacements_skips_invalid_line():
    doc = parser.parse_markdown("foo")
    reps = build_doc_replacements(
        doc, [(0, 0, 3), (99, 0, 1)], "foo", "bar", False, False
    )
    assert reps == [(0, [(0, 3, "bar")])]
