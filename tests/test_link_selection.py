"""超链接段在编辑态拖拽选区的渲染口径测试。

背景：光标在超链接段内（编辑链接语法）时拖拽选中链接文字，选区渲染走
`spans_with_selection` → `segment_to_spans_partial` 原本一律跳过语法标记，
于是拖选瞬间 `[文本](url)` 折叠成渲染态的 `文本`，而 `_line_raw_offsets_x`
仍按“光标在段内 → 含标记可见”测量，文本宽度跳变、选区偏移错位，表现为
异常切到渲染态且无法选中文本；同时选区态还给链接 span 绑定了 on_click
（点击会直接打开浏览器，绕过 Ctrl+Click 交互）。

修复口径：
1. 光标所在段即使被选区覆盖也保留标记（keep_markers）——与测量口径一致；
2. 非光标所在段维持原有标记折叠（渲染态一致）；
3. 选区渲染不给链接绑定 on_click，仅保留 tooltip；
4. `build_raw_to_flat_map` 与 spans 同一真源，平铺位置与可见字符逐一对齐。
"""

import sys
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views._editor_helpers import _build_highlight_map
from cs_markdown_editor.views._spans import (
    build_raw_to_flat_map,
    spans_with_selection,
)
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.pixel_layout import _line_raw_offsets_x
from cs_markdown_editor.views.segment_view import selection_highlight_bg
from tests.harness import RenderHarness

MD = "前文 [链接文字](https://example.com/very/long/url) 后文"
BASE = 16


def _line_and_ranges():
    doc = parse_markdown(MD)
    line = doc.lines[0]
    # 链接文字在 raw 中的起止（选区只覆盖“链接文字”四字）
    text_start = line.raw.index("链接文字")
    text_end = text_start + len("链接文字")
    selection = _build_highlight_map(doc.lines, (0, text_start, 0, text_end))[0]
    # 光标在链接段内的链接文字中间
    cursor_in_link = text_start + 1
    return doc, line, selection, cursor_in_link, text_start, text_end


def _visible_text(spans) -> str:
    return "".join(getattr(s, "text", "") for s in spans)


def test_editing_link_selection_keeps_syntax_markers():
    """编辑超链接时拖选：语法标记保留（不切换到渲染态），选区只高亮选中内容。"""
    _, line, selection, cursor, _, _ = _line_and_ranges()
    spans = spans_with_selection(line, BASE, cursor, 0, selection)

    assert _visible_text(spans) == line.raw, "编辑态拖选不得折叠链接语法标记"
    highlight = selection_highlight_bg()
    highlighted = "".join(
        s.text for s in spans
        if s.style is not None and s.style.bgcolor == highlight
    )
    assert highlighted == "链接文字", f"应只高亮选中的链接文字，实际: {highlighted!r}"

    # 测量口径（光标在段内 → 标记含 URL 可见）与渲染文本逐字符对齐
    offsets = _line_raw_offsets_x(line, BASE, cursor_raw_offset=cursor)
    assert len(offsets) - 1 == len(_visible_text(spans))


def test_editing_link_selection_flat_map_matches_spans():
    """raw→flat 映射与可见 spans 一致：编辑态保持逐字符恒等映射。"""
    _, line, selection, cursor, _, _ = _line_and_ranges()
    spans = spans_with_selection(line, BASE, cursor, 0, selection)
    r2f = build_raw_to_flat_map(line, cursor, selection)

    assert len(r2f) == len(line.raw) + 1
    assert r2f == list(range(len(line.raw) + 1))
    assert r2f[-1] == len(_visible_text(spans))


def test_link_selection_has_no_open_link_click():
    """选区渲染不绑定打开链接回调（避免拖选/点击误开浏览器）。"""
    _, line, selection, cursor, _, _ = _line_and_ranges()
    for cursor_off in (cursor, None, 0):
        spans = spans_with_selection(line, BASE, cursor_off, 0, selection)
        assert all(getattr(s, "on_click", None) is None for s in spans), (
            f"cursor_off={cursor_off}: 选区渲染的 span 不应绑定 on_click"
        )


def test_browse_link_selection_folds_markers_as_before():
    """浏览态（无光标）拖选：链接保持渲染态折叠，行为不回归。"""
    _, line, selection, _, _, _ = _line_and_ranges()
    spans = spans_with_selection(line, BASE, None, 0, selection)

    assert _visible_text(spans) == "前文 链接文字 后文"
    highlight = selection_highlight_bg()
    highlighted = "".join(
        s.text for s in spans
        if s.style is not None and s.style.bgcolor == highlight
    )
    assert highlighted == "链接文字"
    r2f = build_raw_to_flat_map(line, None, selection)
    assert r2f[-1] == len("前文 链接文字 后文")


def test_cursor_outside_link_selection_folds_link():
    """光标在行内其他段时拖选链接：链接按非光标段折叠，与测量口径一致。"""
    _, line, selection, _, _, _ = _line_and_ranges()
    spans = spans_with_selection(line, BASE, 0, 0, selection)
    visible = _visible_text(spans)
    assert visible == "前文 链接文字 后文"

    # 光标在段外，测量同样折叠链接 → 渲染宽度与测量末端一致
    offsets = _line_raw_offsets_x(line, BASE, cursor_raw_offset=0)
    r2f = build_raw_to_flat_map(line, 0, selection)
    assert r2f[-1] == len(visible)
    assert len(offsets) - 1 == len(line.raw)


def test_editing_link_selection_line_view_keeps_markers():
    """真实 LineView 渲染：激活行 + 链接选区，渲染文本仍是完整链接语法。"""
    doc, line, selection, cursor, _, _ = _line_and_ranges()
    index = LineIndex()
    index.reset(doc.lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                line,
                index,
                cursor_off=cursor,
                content_width=800.0,
                is_current_line=True,
                outward_range=selection,
                theme_mode=ft.ThemeMode.LIGHT,
            )
        )
        texts: list[str] = []

        def visit(node):
            if isinstance(node, ft.Text):
                for sp in getattr(node, "spans", None) or []:
                    texts.append(getattr(sp, "text", ""))
            for attr in ("controls", "content"):
                value = getattr(node, attr, None)
                if isinstance(value, (list, tuple)):
                    for child in value:
                        visit(child)
                elif isinstance(value, ft.BaseControl):
                    visit(value)

        visit(tree)
        assert "".join(texts) == line.raw
    finally:
        harness.dispose()


def test_editing_link_selection_with_partial_url_highlight():
    """选区横跨链接语法标记（含 URL 部分）时，标记也参与字符级高亮。"""
    doc, line, _, cursor, start, _ = _line_and_ranges()
    # 从链接内容选中到 URL 中间
    url_mid = line.raw.index("example") + 3
    selection = _build_highlight_map(doc.lines, (0, start, 0, url_mid))[0]
    spans = spans_with_selection(line, BASE, cursor, 0, selection)

    assert _visible_text(spans) == line.raw
    r2f = build_raw_to_flat_map(line, cursor, selection)
    assert r2f == list(range(len(line.raw) + 1))
    # 至少存在被高亮的 URL 标记片段
    highlight = selection_highlight_bg()
    highlighted = "".join(
        s.text for s in spans
        if s.style is not None and s.style.bgcolor == highlight
    )
    assert "链接文字](https://exa" in highlighted


def _edit_vs_sel(block_src: str):
    """返回 (edit 可见文本, 拖选可见文本)：光标放在链接文字里，选区覆盖链接文字前两字。"""
    from cs_markdown_editor.views._spans import spans_with_highlight

    doc = parse_markdown(block_src)
    line = doc.lines[0]
    raw = line.raw
    i1 = raw.index("](")
    i0 = raw.rindex("[", 0, i1)
    cursor = i0 + 1
    heading_level = line.level if line.block_type.name == "HEADING" else 0
    skip = bool(line.task)
    edit = _visible_text(
        spans_with_highlight(line, BASE, cursor, heading_level, None, skip_prefix=skip)
    )
    hm = _build_highlight_map(doc.lines, (0, i0 + 1, 0, i0 + 3)).get(0)
    sel = _visible_text(
        spans_with_selection(line, BASE, cursor, heading_level, hm, skip_prefix=skip)
    )
    return edit, sel


def test_drag_selection_does_not_change_visible_text_in_any_block():
    """拖选超链接文字不得让行内任何语法折叠/展开（可见文本与编辑态逐字一致）。

    回归：`spans_with_selection` 漏了「标题行光标在本行 → `# ` 前缀可见」的规则，
    拖选标题行（含标题里的链接）时 `## ` 会瞬间消失 → 整行看起来「切回渲染态」。
    """
    cases = [
        "前文 [链接文字](https://example.com/a) 后文",
        "## 标题 [链接文字](https://example.com/a) 尾",
        "# [链接文字](https://example.com/a)",
        "- 列表 [链接文字](https://example.com/a) 尾",
        "> 引用 [链接文字](https://example.com/a)",
        "- [ ] 任务 [链接文字](https://example.com/a)",
        "**加粗 [链接文字](https://example.com/a)**",
    ]
    for src in cases:
        edit, sel = _edit_vs_sel(src)
        assert sel == edit, f"{src!r}\n  edit={edit!r}\n  sel ={sel!r}"


def test_heading_drag_selection_keeps_hash_prefix_and_measures_equal():
    """标题行拖选：`## ` 前缀仍在（灰色），且与测量口径逐字符对齐。"""
    src = "## 标题 [链接文字](https://example.com/a) 尾"
    edit, sel = _edit_vs_sel(src)
    assert "## " in sel, "拖选标题行时 # 前缀不得消失"
    assert sel == edit

    doc = parse_markdown(src)
    line = doc.lines[0]
    i1 = line.raw.index("](")
    i0 = line.raw.rindex("[", 0, i1)
    cursor = i0 + 1
    assert len(_line_raw_offsets_x(line, BASE, cursor_raw_offset=cursor)) - 1 == len(sel)
