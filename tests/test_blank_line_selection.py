"""空白行（空 / 仅空格）在拖拽多行选区中的高亮口径测试。

背景：空白行没有可见字符，渲染层只画一个空格占位；此前该类行完全忽略
`outward_range`，鼠标拖选跨过空行时中间断成白洞。修复分三层：

1. `_build_highlight_map`：空白行只写入真正参与选区的行（`_blank_line_selected`
   区分"被跨过"与"终点在行首"），并保留真实字符级范围（仅空格行只高亮选中的
   那段空格）；空行 raw_len=0 恒为 (0,0)；
2. `_outward_eol_selected`：行尾换行符是否选中单独判定（选区跨到后续行才包含）；
   `_render.py` 把该布尔值作为 `outward_eol_selected` prop 下发；
3. `RenderedLine` 空白行分支：仅空格行按原始空格渲染并对选中部分铺常规字符级
   选区底色（`blank_line_spans`）；行尾换行符选中时额外叠一个空字符窄色块
   （一个空格宽），色值与正文选区同一取色口（`selection_highlight_bg`）。
"""

import sys
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.styles import FONT_MAIN
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.utils.text_layout import measure_text_width
from cs_markdown_editor.views._editor_helpers import (
    _blank_line_selected,
    _build_highlight_map,
    _outward_eol_selected,
)
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.pixel_layout import _line_raw_offsets_x
from cs_markdown_editor.views.segment_view import selection_highlight_bg
from tests.harness import RenderHarness

MD = "first\n\nsecond\n   \nlast"
# 行号：0=段落 1=空行 2=段落 3=仅空格行 4=段落
EMPTY_LI = 1
SPACES_LI = 3


def _lines():
    return parse_markdown(MD).lines


# ============ 1. 纯判定：空白行是否被选区覆盖 ============
def test_blank_line_selected_rules():
    """规则表：单行非零选区 / 锚点向下跨出 / 终点行首不含 / 中间跨过必含。"""
    # 同一行：偏移不同才选中
    assert not _blank_line_selected(1, 1, 0, 1, 0)
    assert _blank_line_selected(3, 3, 1, 3, 2)
    # 锚点行（选区从本行向下跨出）
    assert _blank_line_selected(1, 1, 0, 2, 2)
    # 终点行：b_off == 0 不含本行，b_off > 0 含
    assert not _blank_line_selected(1, 0, 1, 1, 0)
    assert not _blank_line_selected(3, 0, 1, 3, 0)
    assert _blank_line_selected(3, 0, 1, 3, 2)
    # 严格中间行
    assert _blank_line_selected(1, 0, 1, 4, 2)


def test_outward_eol_selected_rules():
    """换行符选中判定：仅跨到后续行时本行行尾换行符才在选区内。"""
    assert not _outward_eol_selected(0, None)
    # 单行选区：不含行尾换行符
    assert not _outward_eol_selected(0, (0, 1, 0, 4))
    # 多行选区：锚点行与中间行换行符选中，终点行不选中
    sel = (0, 1, 2, 2)
    assert _outward_eol_selected(0, sel)
    assert _outward_eol_selected(1, sel)
    assert not _outward_eol_selected(2, sel)
    # 反向选区同样自动归一化
    assert _outward_eol_selected(0, (2, 2, 0, 1))
    assert not _outward_eol_selected(2, (2, 2, 0, 1))


# ============ 2. 映射：只为真正覆盖的空白行写入条目 ============
def test_highlight_map_includes_interior_empty_and_space_lines():
    """选区跨过空白行：空行与仅空格行都进入映射（空格按字符级范围）。"""
    lines = _lines()
    result = _build_highlight_map(lines, (0, 1, 4, 2))
    assert result[EMPTY_LI] == (0, 0)
    assert result[SPACES_LI] == (0, 3)


def test_highlight_map_includes_blank_anchor():
    """从空行锚点向下拖选：空行本身属于选区。"""
    lines = _lines()
    result = _build_highlight_map(lines, (EMPTY_LI, 0, 2, 2))
    assert EMPTY_LI in result


def test_highlight_map_excludes_blank_target_at_line_start():
    """选区终点在空白行行首：本行尚未被选中，不应多亮一行。"""
    lines = _lines()
    result = _build_highlight_map(lines, (0, 1, EMPTY_LI, 0))
    assert EMPTY_LI not in result
    result2 = _build_highlight_map(lines, (0, 1, SPACES_LI, 0))
    assert SPACES_LI not in result2


def test_highlight_map_blank_zero_length_and_partial():
    """零长度选区不亮；仅空格行保留真实选区范围（只铺被选中的那段空格）。"""
    lines = _lines()
    map_zero = _build_highlight_map(lines, (EMPTY_LI, 0, EMPTY_LI, 0))
    assert EMPTY_LI not in map_zero
    map_partial = _build_highlight_map(lines, (SPACES_LI, 1, SPACES_LI, 2))
    assert map_partial[SPACES_LI] == (1, 2)
    map_empty_sel = _build_highlight_map(lines, (SPACES_LI, 0, SPACES_LI, 0))
    assert SPACES_LI not in map_empty_sel


def test_highlight_map_blank_space_endpoints_keep_actual_range():
    """仅空格行作为选区端点：只取实际选中的空格范围，不无条件铺满整行。"""
    lines = _lines()
    # 终点行：只选中前 2 个空格（换行符不在选区内）
    as_target = _build_highlight_map(lines, (0, 1, SPACES_LI, 2))
    assert as_target[SPACES_LI] == (0, 2)
    # 锚点行：从第 1 个空格延伸到行尾全部空格
    as_anchor = _build_highlight_map(lines, (SPACES_LI, 1, 4, 1))
    assert as_anchor[SPACES_LI] == (1, 3)


# ============ 3. 渲染：空格常规选区 + 行尾换行符空字符色块 ============
def _render_blank_line(
    raw: str,
    outward_range,
    *,
    eol_selected: bool = False,
    capture: dict | None = None,
):
    """渲染文档中夹在两段之间的一行空白行（真实 LineView 组件）。"""
    doc = parse_markdown(f"a\n{raw}\nb")
    line = doc.lines[1]
    if capture is not None:
        capture["line"] = line
    index = LineIndex()
    index.reset(doc.lines)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                line,
                index,
                cursor_off=None,
                content_width=800.0,
                is_current_line=False,
                outward_range=outward_range,
                outward_eol_selected=eol_selected,
                theme_mode=ft.ThemeMode.LIGHT,
            )
        )
        return harness, tree
    except BaseException:
        harness.dispose()
        raise


def _eol_markers(tree) -> list:
    """渲染树里代表空白行换行符的选区色块（按选区高亮色筛选）。"""
    bg = selection_highlight_bg()
    found = []

    def visit(node):
        if isinstance(node, ft.Container) and getattr(node, "bgcolor", None) == bg:
            found.append(node)
        for attr in ("controls", "content"):
            value = getattr(node, attr, None)
            if isinstance(value, (list, tuple)):
                for child in value:
                    visit(child)
            elif isinstance(value, ft.BaseControl):
                visit(value)

    visit(tree)
    return found


def _highlighted_span_texts(tree) -> list[str]:
    """渲染树里铺了选区底色的文本片段（字符级常规选区）。"""
    bg = selection_highlight_bg()
    found: list[str] = []

    def visit(node):
        if isinstance(node, ft.Text):
            for sp in (getattr(node, "spans", None) or []):
                style = getattr(sp, "style", None)
                if style is not None and getattr(style, "bgcolor", None) == bg:
                    found.append(getattr(sp, "text", ""))
        for attr in ("controls", "content"):
            value = getattr(node, attr, None)
            if isinstance(value, (list, tuple)):
                for child in value:
                    visit(child)
            elif isinstance(value, ft.BaseControl):
                visit(value)

    visit(tree)
    return found


def test_selected_blank_line_marks_eol_newline_cell():
    """换行符被选中：在行尾画一个空字符（空格宽）色块，不铺满整行。"""
    cell_w = measure_text_width(" ", FONT_MAIN, 16)
    for raw, outward_range in (("", (0, 0)), ("   ", (0, 3))):
        captured: dict = {}
        harness, tree = _render_blank_line(
            raw, outward_range, eol_selected=True, capture=captured
        )
        try:
            markers = _eol_markers(tree)
            assert len(markers) == 1, f"空白行 {raw!r} 应有且仅有一个换行符选中色块"
            marker = markers[0]
            assert marker.width == cell_w, marker.width
            assert marker.width != float("inf"), "不得铺满整行宽度"
            assert marker.height == 16 * 1.6, marker.height
            expected_left = _line_raw_offsets_x(captured["line"], 16, None)[-1]
            assert abs(marker.left - expected_left) < 1e-6, (marker.left, expected_left)
        finally:
            harness.dispose()


def test_blank_line_spaces_have_normal_selection_highlight():
    """仅空格行的空格按字符级常规选区铺底色：只铺选中的那段空格。"""
    # 选中前 2 个空格（换行符未选中）：文本区只高亮 "  "，无换行符色块
    harness, tree = _render_blank_line("   ", (0, 2), eol_selected=False)
    try:
        assert _highlighted_span_texts(tree) == ["  "]
        assert _eol_markers(tree) == []
    finally:
        harness.dispose()
    # 全部 3 个空格 + 换行符选中：空格全高亮，且行尾出现换行符色块
    harness, tree = _render_blank_line("   ", (0, 3), eol_selected=True)
    try:
        assert _highlighted_span_texts(tree) == ["   "]
        assert len(_eol_markers(tree)) == 1
    finally:
        harness.dispose()
    # 选区落在行中段（1..2）：只高亮中间那个空格
    harness, tree = _render_blank_line("   ", (1, 2), eol_selected=False)
    try:
        assert _highlighted_span_texts(tree) == [" "]
        assert _eol_markers(tree) == []
    finally:
        harness.dispose()


def test_blank_line_spaces_render_without_selection():
    """未选中：仅空格行按原始空格渲染（宽度与光标偏移一致），无任何选区装饰。"""
    harness, tree = _render_blank_line("   ", None)
    try:
        assert _highlighted_span_texts(tree) == []
        assert _eol_markers(tree) == []
        texts = [
            getattr(sp, "text", "")
            for node in _text_nodes(tree)
            for sp in (getattr(node, "spans", None) or [])
        ]
        assert "".join(texts) == "   "
    finally:
        harness.dispose()


def test_unselected_blank_line_has_no_marker():
    """未选中：空行不出现任何选区色块（既有渲染保持不变）。"""
    harness, tree = _render_blank_line("", None)
    try:
        assert _eol_markers(tree) == []
        assert _highlighted_span_texts(tree) == []
    finally:
        harness.dispose()


def _text_nodes(tree) -> list:
    found: list = []

    def visit(node):
        if isinstance(node, ft.Text):
            found.append(node)
        for attr in ("controls", "content"):
            value = getattr(node, attr, None)
            if isinstance(value, (list, tuple)):
                for child in value:
                    visit(child)
            elif isinstance(value, ft.BaseControl):
                visit(value)

    visit(tree)
    return found
