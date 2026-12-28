"""GitHub 风格提示卡（``> [!NOTE]``）语法 / 渲染 / 交互 / 导出测试。

覆盖：
1. 纯语法：五种类型、大小写不敏感、自定义标题、默认折叠 ``-``、非法写法；
2. 整篇上下文：引用块首行才识别、正文归属、默认折叠字段、序列化不变、开关关闭；
3. 折叠状态：默认折叠 / 用户翻转 / 过期翻转失效 / 光标进正文自动展开 / 对比视图 /
   搜索命中展开；隐藏正文行集合与单行判定；
4. 几何：外侧间距 / 内置内边距 / 总内边距一致；卡片左缩进与换行宽度扣右内边距；
5. LineView 渲染：标题组件（图标 + 标题 + 折叠箭头）、卡片容器配色 / 圆角 / 强调条、
   点击切换 / 点击编辑、激活态显示源码、搜索命中回退源码；
6. MarkdownEditor 端到端：默认折叠隐藏正文、点击标题展开 / 再收起、不改文件内容与脏状态、
   点击不可折叠标题进入源码编辑；
7. HTML 导出：GitHub ``markdown-alert`` 结构 / 自定义标题 / 折叠属性 / 开关关闭 /
   代码块不解析；
8. 设置：扩展语法「提示卡」开关写回 ``markdown_callout``。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import ui
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.parser as parser
from cs_markdown_editor.callout import (
    CALLOUT_HEADER_PAD_BOTTOM,
    CALLOUT_HEADER_PAD_TOP,
    CALLOUT_INDENT,
    CALLOUT_MARGIN,
    CALLOUT_PAD_RIGHT,
    CALLOUT_KINDS,
    CalloutHeader,
    callout_label,
    callout_outer_padding,
    callout_total_padding,
    collapse_view,
    effective_collapsed,
    format_callout_header,
    is_hidden_callout_body,
    parse_callout_header,
    resolve_collapsed,
    toggle_collapsed_state,
)
from cs_markdown_editor.models.document import BlockType
from cs_markdown_editor.parser import MarkdownExtensions
from cs_markdown_editor.parser.block import apply_callout_context
from cs_markdown_editor.styles import callout_accent_color, callout_bg_color
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views.editor import MarkdownEditor
from cs_markdown_editor.views.editor._callout import build_callout
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.pixel_layout import _block_padding, _line_wrap_width
from tests.harness import RenderHarness, walk


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------

def _visible_text(tree: object) -> str:
    """拼接渲染树里所有可见文本（Text.value 与 TextSpan.text）。"""
    parts: list[str] = []
    for node in walk(tree):
        if isinstance(node, ft.Text):
            if node.value:
                parts.append(str(node.value))
            for span in node.spans or []:
                text = getattr(span, "text", None)
                if text:
                    parts.append(str(text))
    return "".join(parts)


def _render_line(doc, li: int, **kwargs):
    idx = LineIndex()
    idx.reset(doc.lines)
    harness = RenderHarness()
    kwargs.setdefault("content_width", 800.0)
    kwargs.setdefault("theme_mode", ft.ThemeMode.LIGHT)
    tree = harness.render(
        lambda: LineView(doc.lines[li], idx, **kwargs)
    )
    return harness, tree


def _find_card_container(tree: object, kind: str):
    bg = callout_bg_color(kind)
    return [
        n
        for n in walk(tree)
        if isinstance(n, ft.Container) and getattr(n, "bgcolor", None) == bg
    ]


# ---------------------------------------------------------------------------
# 1. 纯语法
# ---------------------------------------------------------------------------

def test_parse_callout_header_all_kinds_and_case_insensitive():
    for kind in CALLOUT_KINDS:
        for spelling in (kind, kind.upper(), kind.capitalize()):
            header = parse_callout_header(f"[!{spelling}]")
            assert header == CalloutHeader(kind=kind, title="", folded=False)
    assert CALLOUT_KINDS == ("note", "tip", "important", "warning", "caution")
    assert callout_label("note") == "Note"
    assert callout_label("caution") == "Caution"
    assert callout_label("unknown") == "unknown"


def test_parse_callout_header_title_and_fold_marker():
    assert parse_callout_header("[!tip] 标题可以自定义") == CalloutHeader(
        kind="tip", title="标题可以自定义", folded=False
    )
    assert parse_callout_header("[!warning]- 这张卡默认收起") == CalloutHeader(
        kind="warning", title="这张卡默认收起", folded=True
    )
    assert parse_callout_header("[!warning]-") == CalloutHeader(
        kind="warning", title="", folded=True
    )
    # 前后空白忽略；`-` 后无空格也接受
    assert parse_callout_header("  [!NOTE]   带空格的标题  ") == CalloutHeader(
        kind="note", title="带空格的标题", folded=False
    )
    assert parse_callout_header("[!caution]-紧贴标题") == CalloutHeader(
        kind="caution", title="紧贴标题", folded=True
    )


def test_parse_callout_header_rejects_unknown_or_malformed():
    assert parse_callout_header("[!foo]") is None
    assert parse_callout_header("[!note") is None
    assert parse_callout_header("note") is None
    assert parse_callout_header("[!note] x [extra]") is not None  # 其余文字就是标题
    assert parse_callout_header("[!note] x [extra]").title == "x [extra]"
    assert parse_callout_header("") is None


def test_format_callout_header_round_trip_and_invalid_kind():
    content = format_callout_header("tip", "标题", folded=True)
    assert content == "[!tip]- 标题"
    assert parse_callout_header(content) == CalloutHeader("tip", "标题", True)
    assert format_callout_header("NOTE") == "[!note]"
    assert format_callout_header("note", "  ") == "[!note]"
    try:
        format_callout_header("unknown")
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("未知类型应抛 ValueError")


# ---------------------------------------------------------------------------
# 2. 整篇上下文
# ---------------------------------------------------------------------------

def test_context_marks_header_body_and_defaults():
    md = (
        "> [!tip] 标题可以自定义\n"
        "> 正文第一行\n"
        "> 正文第二行\n"
        "\n"
        "普通段落\n"
        "\n"
        "> [!warning]-\n"
        "> 默认折叠正文\n"
    )
    doc = parser.parse_markdown(md)
    lines = doc.lines
    assert [line.block_type for line in lines[:3]] == [BlockType.QUOTE] * 3
    header = lines[0]
    assert header.callout_role == "header"
    assert header.callout_kind == "tip"
    assert header.callout_title == "标题可以自定义"
    assert header.callout_fold is False
    assert header.callout_header_uid == header.uid
    assert header.callout_owner == 0
    assert header.callout_end == 2
    assert header.callout_last is False
    for idx in (1, 2):
        line = lines[idx]
        assert line.callout_role == "body"
        assert line.callout_kind == "tip"
        assert line.callout_title == ""
        assert line.callout_header_uid == header.uid
        assert line.callout_owner == 0
        assert line.callout_end == 2
        assert line.callout_last is (idx == 2)
    assert lines[3].callout_role == ""
    assert lines[4].callout_role == ""
    folded = lines[6]
    assert folded.callout_role == "header"
    assert folded.callout_kind == "warning"
    assert folded.callout_fold is True
    assert folded.callout_title == ""
    assert folded.callout_owner == 6
    assert folded.callout_end == 7
    assert lines[7].callout_role == "body"
    assert lines[7].callout_last is True
    # 提示卡只是渲染语义：源码 / 序列化 / 行类型不变
    assert parser.serialize(doc) == md


def test_context_requires_first_line_of_level1_quote_block():
    # 不在引用块首行：普通引用
    doc = parser.parse_markdown("> 普通引用\n> [!note]\n> 内容\n")
    assert all(line.callout_role == "" for line in doc.lines)
    # 嵌套引用（层级 2）不识别
    doc2 = parser.parse_markdown("> > [!note]\n> > 内容\n")
    assert all(line.callout_role == "" for line in doc2.lines)
    # 非五种类型不识别
    doc3 = parser.parse_markdown("> [!info]\n> 内容\n")
    assert all(line.callout_role == "" for line in doc3.lines)
    # 空白行切断引用块：后半段若以引用首行重新开始仍是提示卡
    doc4 = parser.parse_markdown("> [!note]\n> a\n\n> [!tip]\n> b\n")
    roles = [line.callout_role for line in doc4.lines]
    assert roles == ["header", "body", "", "header", "body", ""]
    # 卡片只覆盖连续的层级 1 引用行
    doc5 = parser.parse_markdown("> [!note]\n> a\n> > 嵌套\n> b\n")
    assert doc5.lines[0].callout_end == 1
    assert doc5.lines[1].callout_last is True
    assert doc5.lines[2].callout_role == ""


def test_context_edit_refreshes_fields_and_resets_stale_lines():
    doc = parser.parse_markdown("> [!note]\n> a\n> b\n")
    assert doc.lines[0].callout_role == "header"
    # 首行改成普通引用：整块不再是提示卡，字段全部复位
    parser.reparse_line_atomic(doc.lines[0], "> 普通引用", notify=False)
    apply_callout_context(doc.lines)
    assert all(line.callout_role == "" for line in doc.lines)
    assert all(line.callout_kind == "" for line in doc.lines)
    assert all(line.callout_owner == -1 for line in doc.lines)
    # 改回提示卡：重新识别
    parser.reparse_line_atomic(doc.lines[0], "> [!tip] 新标题", notify=False)
    apply_callout_context(doc.lines)
    assert doc.lines[0].callout_role == "header"
    assert doc.lines[0].callout_title == "新标题"
    assert doc.lines[2].callout_last is True


def test_extension_switch_disables_callout_context_and_reparse_restores():
    md = "> [!note]\n> 内容\n"
    disabled = MarkdownExtensions(callout=False)
    doc = parser.parse_markdown(md, extensions=disabled)
    assert all(line.callout_role == "" for line in doc.lines)
    assert parser.serialize(doc) == md
    parser.reparse_document(doc, extensions=MarkdownExtensions(callout=True))
    assert doc.lines[0].callout_role == "header"
    assert doc.lines[1].callout_role == "body"
    parser.reparse_document(doc, extensions=disabled)
    assert all(line.callout_role == "" for line in doc.lines)


# ---------------------------------------------------------------------------
# 3. 折叠状态
# ---------------------------------------------------------------------------

def test_resolve_and_toggle_collapsed_state():
    assert resolve_collapsed(True, None) is True
    assert resolve_collapsed(False, None) is False
    # 记录时的默认为 True、用户展开（collapsed=False）：仍生效
    assert resolve_collapsed(True, (True, False)) is False
    assert resolve_collapsed(True, (True, True)) is True
    # 默认标记改过（False ≠ 记录里的 True）：丢弃过期记录，回退到新默认值
    assert resolve_collapsed(False, (True, False)) is False
    assert resolve_collapsed(False, (True, True)) is False
    assert toggle_collapsed_state(True, True) == (True, False)
    assert toggle_collapsed_state(True, False) == (True, True)
    assert toggle_collapsed_state(False, False) == (False, True)


def test_collapse_view_hidden_bodies_and_temp_expansions():
    doc = parser.parse_markdown("> [!warning]-\n> 隐藏一\n> 隐藏二\n")
    lines = doc.lines
    assert collapse_view(lines) == ((0,), (1, 2))
    assert is_hidden_callout_body(lines, 1) is True
    assert is_hidden_callout_body(lines, 0) is False
    # 光标在正文行 → 自动展开（点击 / 键盘进入正文可编辑）
    assert collapse_view(lines, cursor_li=1) == ((), ())
    assert is_hidden_callout_body(lines, 1, cursor_li=2) is False
    # 光标停在标题行不强制展开
    assert collapse_view(lines, cursor_li=0) == ((0,), (1, 2))
    # 对比视图强制展开
    assert collapse_view(lines, in_diff_view=True) == ((), ())
    # 正文里有搜索命中 → 展开；只在标题行命中不展开
    assert collapse_view(lines, search_hits={2: [(0, 1, True)]}) == ((), ())
    assert collapse_view(lines, search_hits={0: [(0, 1, True)]}) == ((0,), (1, 2))
    # 用户翻转记录（已展开）
    assert collapse_view(lines, flips={lines[0].uid: (True, False)}) == ((), ())
    # 非折叠提示卡永不收起
    doc2 = parser.parse_markdown("> [!tip]\n> 正文\n")
    assert collapse_view(doc2.lines) == ((), ())
    assert effective_collapsed(doc2.lines, 0) is False
    # 单行提示卡（无正文行）：收起时也不隐藏任何行
    doc3 = parser.parse_markdown("> [!caution]-\n")
    assert collapse_view(doc3.lines) == ((0,), ())
    assert effective_collapsed(doc3.lines, 0) is True


# ---------------------------------------------------------------------------
# 4. 几何口径
# ---------------------------------------------------------------------------

def test_callout_padding_and_wrap_width_are_consistent():
    doc = parser.parse_markdown(
        "> [!warning]- 标题\n> 正文一\n> 正文二\n\n> [!note]\n"
    )
    lines = doc.lines
    header, body1, body2, blank, single_header = lines[0], lines[1], lines[2], lines[3], lines[4]
    assert callout_outer_padding(header) == (CALLOUT_MARGIN, 0.0)
    assert callout_outer_padding(body1) == (0.0, 0.0)
    assert callout_outer_padding(body2) == (0.0, CALLOUT_MARGIN)
    assert callout_total_padding(header) == (
        CALLOUT_MARGIN + CALLOUT_HEADER_PAD_TOP,
        float(CALLOUT_HEADER_PAD_BOTTOM),
    )
    assert callout_total_padding(body1)[1] == 2.0
    assert callout_total_padding(body2)[1] == float(CALLOUT_MARGIN + 10)
    # 单行提示卡：首行即末行，上下对称（外侧间距 + 标题内边距 + 卡片底部内边距）
    assert callout_outer_padding(single_header) == (CALLOUT_MARGIN, CALLOUT_MARGIN)
    top, bottom = callout_total_padding(single_header)
    assert top == bottom == CALLOUT_MARGIN + CALLOUT_HEADER_PAD_TOP
    # 非提示卡：全 0
    assert callout_total_padding(blank) == (0.0, 0.0)
    # _block_padding：左侧缩进 = 引用同宽 15；上下 = callout_total_padding
    assert _block_padding(header) == (18.0, 4.0, float(CALLOUT_INDENT))
    assert _block_padding(body2) == (2.0, 18.0, float(CALLOUT_INDENT))
    # 换行宽度：卡片左右内边距都要扣除（左侧 15 + 右侧 12）
    assert _line_wrap_width(header, 500.0) == 500.0 - CALLOUT_INDENT - CALLOUT_PAD_RIGHT
    assert _line_wrap_width(blank, 500.0) == 500.0


# ---------------------------------------------------------------------------
# 5. LineView 渲染
# ---------------------------------------------------------------------------

def test_lineview_header_renders_title_card_without_raw_syntax():
    doc = parser.parse_markdown("> [!tip] 自定义标题\n> 正文\n")
    harness, tree = _render_line(doc, 0)
    try:
        text = _visible_text(tree)
        assert "自定义标题" in text
        assert "[!tip]" not in text
        cards = _find_card_container(tree, "tip")
        assert len(cards) == 1
        card = cards[0]
        assert card.border.left.width == 4
        assert card.border.left.color == callout_accent_color("tip")
        assert card.border_radius.top_left == 6
        assert card.border_radius.top_right == 6
        assert card.border_radius.bottom_left == 0  # 非末行：底部方角接正文
        assert card.padding.left == 11
        assert card.padding.right == CALLOUT_PAD_RIGHT
        # 标题组件 tooltip：类型 + 用途
        tooltips = [
            n.tooltip for n in walk(tree)
            if isinstance(n, ft.Container) and isinstance(n.tooltip, str)
        ]
        assert any("Tip" in tip and "建议" in tip for tip in tooltips)
    finally:
        harness.dispose()


def test_lineview_body_line_uses_card_style_and_bottom_rounding():
    doc = parser.parse_markdown("> [!tip] 标题\n> 正文\n")
    harness, tree = _render_line(doc, 1)
    try:
        assert "正文" in _visible_text(tree)
        cards = _find_card_container(tree, "tip")
        assert len(cards) == 1
        card = cards[0]
        assert card.border_radius.top_left == 0  # 中间正文行：上方方角
        assert card.border_radius.bottom_left == 6  # 末行：底部圆角
        assert card.padding.bottom == 10
    finally:
        harness.dispose()


def test_lineview_folded_header_shows_chevron_and_click_toggles():
    doc = parser.parse_markdown("> [!warning]- 默认收起\n> 隐藏内容\n")
    calls: list[tuple[int, int]] = []
    toggles: list[int] = []
    harness, tree = _render_line(
        doc,
        0,
        callout_collapsed=True,
        on_tap=lambda li, off: calls.append((li, off)),
        on_callout_toggle=lambda li: toggles.append(li),
    )
    try:
        icons = [n.icon for n in walk(tree) if isinstance(n, ft.Icon)]
        assert ft.Icons.CHEVRON_RIGHT in icons
        assert ft.Icons.EXPAND_MORE not in icons
        # 收起态标题行 = 卡片末行：底部圆角 + 卡片底部内边距
        card = _find_card_container(tree, "warning")[0]
        assert card.border_radius.bottom_left == 6
        assert card.border_radius.bottom_right == 6
        assert card.padding.bottom == 10
        gesture = next(
            n
            for n in walk(tree)
            if isinstance(n, ft.GestureDetector)
            and getattr(n, "on_tap", None) is not None
            and getattr(n, "mouse_cursor", None) == ui.MouseCursor.CLICK
        )
        gesture.on_tap(types.SimpleNamespace())
        assert toggles == [0]  # 可折叠标题：点击切换，不进入编辑
        assert calls == []
    finally:
        harness.dispose()


def test_lineview_folded_header_expanded_shows_expand_chevron():
    doc = parser.parse_markdown("> [!warning]- 标题\n> 正文\n")
    harness, tree = _render_line(doc, 0, callout_collapsed=False)
    try:
        icons = [n.icon for n in walk(tree) if isinstance(n, ft.Icon)]
        assert ft.Icons.EXPAND_MORE in icons
    finally:
        harness.dispose()


def test_lineview_non_foldable_header_click_enters_editor():
    doc = parser.parse_markdown("> [!tip] 可编辑标题\n> 正文\n")
    calls: list[tuple[int, int]] = []
    harness, tree = _render_line(
        doc, 0, on_tap=lambda li, off: calls.append((li, off))
    )
    try:
        gesture = next(
            n
            for n in walk(tree)
            if isinstance(n, ft.GestureDetector)
            and getattr(n, "on_tap", None) is not None
        )
        gesture.on_tap(types.SimpleNamespace())
        # 光标落到引用内容起点（`> ` 之后）
        assert calls == [(0, len("> "))]
    finally:
        harness.dispose()


def test_lineview_active_header_shows_source_and_cursor_field():
    doc = parser.parse_markdown("> [!tip] 可编辑标题\n> 正文\n")
    harness, tree = _render_line(
        doc,
        0,
        cursor_off=4,
        is_current_line=True,
        on_cursor_change=lambda v: None,
    )
    try:
        text = _visible_text(tree)
        assert "[!tip] 可编辑标题" in text
        assert any(isinstance(n, ft.TextField) for n in walk(tree))
    finally:
        harness.dispose()


def test_lineview_search_hit_falls_back_to_source_text():
    doc = parser.parse_markdown("> [!tip] 可搜索标题\n> 正文\n")
    harness, tree = _render_line(doc, 0, search_hits=[(2, 7, True)])
    try:
        assert "[!tip]" in _visible_text(tree)
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 6. 编辑器闭环
# ---------------------------------------------------------------------------

def _render_editor(md: str, settings: dict | None = None):
    doc = parser.parse_markdown(md)
    harness = RenderHarness()
    harness.render(MarkdownEditor, document=doc, settings=settings or {"word_wrap": True})
    return harness, doc


def _line_keys(tree: object) -> set[str]:
    keys: set[str] = set()
    for node in walk(tree):
        key = getattr(node, "key", None)
        if isinstance(key, str) and key.startswith("line-"):
            keys.add(key)
    return keys


def _toggle_containers(tree: object, keyword: str):
    return [
        n
        for n in walk(tree)
        if isinstance(n, ft.Container)
        and isinstance(getattr(n, "tooltip", None), str)
        and keyword in n.tooltip
    ]


def test_editor_folded_callout_toggle_expand_collapse_without_touching_file():
    harness, doc = _render_editor(
        "> [!warning]- 默认收起\n> 隐藏内容\n\n普通段落\n"
    )
    try:
        hidden_uid_key = f"line-{doc.lines[1].uid}"
        assert "隐藏内容" not in _visible_text(harness.tree)
        assert hidden_uid_key not in _line_keys(harness.tree)
        collapsed_toggle = _toggle_containers(harness.tree, "点击展开")
        assert len(collapsed_toggle) == 1

        gesture = collapsed_toggle[0].content
        harness.interact(gesture.on_tap, types.SimpleNamespace())
        assert "隐藏内容" in _visible_text(harness.tree)
        assert hidden_uid_key in _line_keys(harness.tree)
        assert len(_toggle_containers(harness.tree, "点击收起")) == 1
        # 展开 / 收起只是阅读状态：文件内容与脏标记不变
        assert parser.serialize(doc) == "> [!warning]- 默认收起\n> 隐藏内容\n\n普通段落\n"
        assert doc.dirty is False

        # 再次点击收起
        gesture2 = _toggle_containers(harness.tree, "点击收起")[0].content
        harness.interact(gesture2.on_tap, types.SimpleNamespace())
        assert "隐藏内容" not in _visible_text(harness.tree)
        assert hidden_uid_key not in _line_keys(harness.tree)
        assert parser.serialize(doc) == "> [!warning]- 默认收起\n> 隐藏内容\n\n普通段落\n"
    finally:
        harness.dispose()


def test_editor_non_foldable_header_click_activates_source_editing():
    harness, _doc = _render_editor("> [!tip] 可编辑标题\n> 正文\n")
    try:
        gestures = [
            n
            for n in walk(harness.tree)
            if isinstance(n, ft.GestureDetector)
            and getattr(n, "on_tap", None) is not None
            and getattr(n, "mouse_cursor", None) == ui.MouseCursor.TEXT
        ]
        # 标题卡片手势（tooltip 所在容器内的第一个文本光标手势）
        header_container = next(
            n
            for n in walk(harness.tree)
            if isinstance(n, ft.Container)
            and isinstance(getattr(n, "tooltip", None), str)
            and "Tip" in n.tooltip
        )
        header_gesture = header_container.content
        assert header_gesture in gestures
        harness.interact(header_gesture.on_tap, types.SimpleNamespace())
        assert "[!tip] 可编辑标题" in _visible_text(harness.tree)
        assert any(isinstance(n, ft.TextField) for n in walk(harness.tree))
    finally:
        harness.dispose()


# ---- build_callout 闭包（折叠状态 + 光标 / 选区清理） ----


class _FakeCalloutCtx:
    def __init__(self, md: str, *, cursor_li: int | None = None, outward=None):
        self.document = parser.parse_markdown(md)
        self.callout_flips: dict[int, tuple[bool, bool]] = {}
        self.cursor_li = cursor_li
        self.outward_sel_ref = types.SimpleNamespace(current=outward)
        self.calls: list[tuple] = []

    def set_callout_flips(self, flips):
        self.callout_flips = flips
        self.calls.append(("flips", dict(flips)))

    def set_cursor(self, li, off):
        self.cursor_li = li
        self.calls.append(("cursor", li, off))

    def set_outward_sel(self, value):
        self.outward_sel_ref.current = value
        self.calls.append(("outward", value))


def test_build_callout_toggle_flips_state_and_clears_cursor_in_body():
    md = "> [!warning]-\n> 正文一\n> 正文二\n"
    ctx = _FakeCalloutCtx(md, cursor_li=1, outward=(0, 0, 1, 1))
    _toggle = build_callout(ctx)["on_callout_toggle"]
    header = ctx.document.lines[0]
    # 光标在卡片正文中：此前因自动展开为可见；点击标题 → 收起并退出编辑 + 清选区
    _toggle(0)
    assert ctx.callout_flips[header.uid] == (True, True)
    assert ("cursor", None, 0) in ctx.calls
    assert ("outward", None) in ctx.calls
    # 再次点击 → 展开（光标已不在正文，不会触发清理）
    _toggle(0)
    assert ctx.callout_flips[header.uid] == (True, False)


def test_build_callout_toggle_ignores_non_header_and_prunes_stale_ids():
    md = "> [!tip]\n> 正文\n"
    ctx = _FakeCalloutCtx(md)
    _toggle = build_callout(ctx)["on_callout_toggle"]
    ctx.set_callout_flips({999: (True, True)})
    ctx.calls.clear()
    _toggle(1)  # 正文行不是标题：忽略
    assert ctx.calls == []
    _toggle(0)  # 合法标题：清理已不存在的 999
    assert 999 not in ctx.callout_flips
    assert ctx.document.lines[0].uid in ctx.callout_flips
    # 越界行号静默忽略
    _toggle(99)


# ---------------------------------------------------------------------------
# 7. HTML 导出
# ---------------------------------------------------------------------------

def test_html_export_github_alert_structure_default_and_custom_titles():
    md = "> [!note]\n> 这是一张 note 提示卡。\n"
    assert parser.to_html(md) == (
        '<div class="markdown-alert markdown-alert-note" data-callout="note">\n'
        '<p class="markdown-alert-title">Note</p>\n'
        "<p>这是一张 note 提示卡。</p>\n"
        "</div>\n"
    )
    md_tip = "> [!tip] 标题可以自定义\n> 正文\n"
    assert parser.to_html(md_tip) == (
        '<div class="markdown-alert markdown-alert-tip" data-callout="tip">\n'
        '<p class="markdown-alert-title">标题可以自定义</p>\n'
        "<p>正文</p>\n"
        "</div>\n"
    )


def test_html_export_folded_attrs_and_inline_markdown_title():
    md = "> [!IMPORTANT] **重点**\n>\n> 内容\n"
    html = parser.to_html(md)
    assert 'class="markdown-alert markdown-alert-important"' in html
    assert '<p class="markdown-alert-title"><strong>重点</strong></p>' in html
    assert "<p>内容</p>" in html
    folded = parser.to_html("> [!warning]- 折叠\n> 内容\n")
    assert "markdown-alert-warning markdown-alert-folded" in folded
    assert 'data-collapsed="true"' in folded
    assert "markdown-alert-title" in folded
    # 五种类型类名齐全
    for kind in CALLOUT_KINDS:
        out = parser.to_html(f"> [!{kind}]\n> x\n")
        assert f'markdown-alert-{kind}' in out
        assert f'data-callout="{kind}"' in out


def test_html_export_disabled_switch_and_code_fence_protected():
    md = "> [!note]\n> 内容\n"
    disabled = MarkdownExtensions(callout=False)
    assert parser.to_html(md, extensions=disabled) == (
        "<blockquote>\n<p>[!note]\n内容</p>\n</blockquote>\n"
    )
    fenced = "```\n> [!note]\n> x\n```\n"
    html = parser.to_html(fenced)
    assert "markdown-alert" not in html
    assert "&gt; [!note]" in html


# ---------------------------------------------------------------------------
# 8. 设置开关
# ---------------------------------------------------------------------------

def test_settings_key_for_callout_declared_and_enabled_default():
    assert parser.EXTENSION_SETTING_KEYS["callout"] == "markdown_callout"
    from cs_markdown_editor.config.settings import DEFAULT_SETTINGS

    assert DEFAULT_SETTINGS["markdown_callout"] is True
    assert parser.extensions_from_settings({}).callout is True
    assert parser.extensions_from_settings({"markdown_callout": False}).callout is False
    assert parser.DEFAULT_EXTENSIONS.callout is True