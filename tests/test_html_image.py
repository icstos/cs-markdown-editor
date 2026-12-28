"""HTML 图片语法与图片交互组件测试。

覆盖：
1. ``html_image`` 纯函数：解析 / 格式化 / 显示尺寸换算；
2. 解析与模型：``<img src alt width height>`` → IMAGE 段、Markdown 图片不再识别
   旧 ``|宽x高`` 后缀、序列化 roundtrip；
3. 显示拆分与选区：HTML / Markdown 图片的可见片段、部分选区包裹；
4. 导出：HTML 规范化输出、pandoc 预处理把 HTML 图片改写为原生图片 + 属性；
5. 文件加载失败也能渲染占位；
6. 图片交互组件 ImageView：选中态手柄 / 尺寸标签 / 悬停按钮 / 点击语义；
7. 编辑器图片工厂：选择 / 清除 / 源码编辑 / 缩放提交为 HTML 格式 / 预览弹窗。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import ui
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.parser as parser
from cs_markdown_editor.html_image import (
    HtmlImageSpec,
    compute_image_display_size,
    format_html_image,
    parse_html_image,
    split_html_image_display,
)
from cs_markdown_editor.models.document import SegType
from cs_markdown_editor.parser.selection import _wrap_partial
from cs_markdown_editor.services.export import (
    _pandoc_html_image_markdown,
    _pandoc_preprocess_markdown,
)
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.utils.segment_helpers import display_text, split_seg_for_display
from cs_markdown_editor.utils.text_layout import image_display_size, image_fit_size
from cs_markdown_editor.views import rendered_line
from cs_markdown_editor.views.editor import MarkdownEditor
from cs_markdown_editor.views.editor._image import (
    build_image,
    build_preview_dialog,
)
from cs_markdown_editor.views.image_view import (
    MIN_IMAGE_SIZE,
    ImageView,
    _resized_size,
)
from tests._image_bytes import png_bytes
from tests.harness import RenderHarness, walk


# ---------------------------------------------------------------------------
# 1. html_image 纯函数
# ---------------------------------------------------------------------------

def test_parse_html_image_standard_and_variants():
    spec = parse_html_image(
        '<img src="./images/xx.png" alt="示例图" width="300" height="200">'
    )
    assert spec == HtmlImageSpec(src="./images/xx.png", alt="示例图", width=300, height=200)

    # 单引号 / 无引号 / 自闭合 / 大小写 / 字符引用还原
    spec2 = parse_html_image(
        "<IMG SRC='a.png' ALT='x &amp; y' WIDTH=120px HEIGHT=80 />"
    )
    assert spec2 == HtmlImageSpec(src="a.png", alt="x & y", width=None, height=80)

    assert parse_html_image('<img src="a.png" width=120>') == HtmlImageSpec(
        src="a.png", width=120
    )
    assert parse_html_image('<img src="a.png" width="0" height="-1">') == HtmlImageSpec(
        src="a.png"
    )


def test_parse_html_image_rejects_non_images():
    assert parse_html_image("") is None
    assert parse_html_image("![alt](a.png)") is None
    assert parse_html_image("<div>hi</div>") is None
    assert parse_html_image("<img>") is None
    assert parse_html_image('<img alt="x">') is None
    assert parse_html_image('<img src="a.png"') is None


def test_format_html_image_canonical_order_and_escaping():
    assert format_html_image("./a.png", "示例图", 300, 200) == (
        '<img src="./a.png" alt="示例图" width="300" height="200">'
    )
    assert format_html_image("a.png", "x") == '<img src="a.png" alt="x">'
    assert format_html_image('a"b.png', "x&y", 0, -1) == (
        '<img src="a&quot;b.png" alt="x&amp;y">'
    )
    # 解析 ↔ 格式化往返
    raw = format_html_image("p.png", "描述", 120, 80)
    assert format_html_image(
        parse_html_image(raw).src,
        parse_html_image(raw).alt,
        parse_html_image(raw).width,
        parse_html_image(raw).height,
    ) == raw


def test_compute_image_display_size_html_semantics():
    assert compute_image_display_size((400, 200), 200, 100) == (200, 100)
    # 同时指定宽高 → 精确使用指定值（HTML 盒模型，不再按原图比例装入）
    assert compute_image_display_size((375, 399), 512, 100) == (512, 100)
    # 只指定一边 → 按原图比例推算
    assert compute_image_display_size((400, 200), 200, 0) == (200, 100)
    assert compute_image_display_size((400, 200), 0, 100) == (200, 100)
    # 都未指定 → 默认缩放（大图 500 封顶、小图原尺寸）
    assert compute_image_display_size((1000, 500)) == (500, 250)
    assert compute_image_display_size((400, 200)) == (400, 200)
    assert compute_image_display_size(None) == (None, None)
    assert compute_image_display_size(None, 100, 50) == (100, 50)
    assert compute_image_display_size(None, 200, 0) == (200, None)


# ---------------------------------------------------------------------------
# 2. 解析 / 模型 / 序列化
# ---------------------------------------------------------------------------

def test_markdown_image_supported_and_old_size_suffix_removed():
    seg = parser.parse_inline("![示例图](./images/xx.png)")[0]
    assert seg.seg_type == SegType.IMAGE
    assert seg.raw == "![示例图](./images/xx.png)"
    assert seg.text == "示例图" and seg.url == "./images/xx.png"
    assert (seg.image_width, seg.image_height) == (0, 0)

    old = parser.parse_inline("![图片大小使用示例|200x100](./images/xx.png)")[0]
    assert old.seg_type == SegType.IMAGE
    assert old.text == "图片大小使用示例|200x100"
    assert (old.image_width, old.image_height) == (0, 0)


def test_html_image_parses_to_image_segment():
    raw = '<img src="./images/xx.png" alt="示例图" width="300" height="200">'
    seg = parser.parse_inline(raw)[0]
    assert seg.seg_type == SegType.IMAGE
    assert seg.raw == raw
    assert seg.text == "示例图" and seg.url == "./images/xx.png"
    assert (seg.image_width, seg.image_height) == (300, 200)

    w_only = parser.parse_inline('<img src="a.png" alt="图" width="120">')[0]
    assert (w_only.image_width, w_only.image_height) == (120, 0)


def test_non_image_inline_html_stays_text():
    segs = parser.parse_inline('前 <span class="x">文</span> 后')
    assert any(s.seg_type == SegType.TEXT and "<span" in s.raw for s in segs)
    assert all(s.seg_type != SegType.IMAGE for s in segs)


def test_serialize_roundtrip_html_and_markdown_images():
    source = (
        "![原生图片](./images/a.png)\n"
        '<img src="./images/xx.png" alt="示例图" width="300" height="200">'
    )
    doc = parser.parse_markdown(source)
    assert parser.serialize(doc) == source
    assert [s.seg_type for ln in doc.lines for s in ln.segments] == [
        SegType.IMAGE,
        SegType.IMAGE,
    ]


# ---------------------------------------------------------------------------
# 3. 显示拆分 / 选区
# ---------------------------------------------------------------------------

def test_display_split_preserves_raw_for_html_image():
    raw = '<img src="a.png" alt="示例图" width="300" height="200">'
    seg = parser.parse_inline(raw)[0]
    assert display_text(seg) == "示例图"
    pieces = split_seg_for_display(seg)
    assert "".join(text for text, _ in pieces) == raw
    assert ("示例图", False) in pieces
    assert pieces[0][1] is True and pieces[-1][1] is True


def test_display_split_markdown_image_plain():
    seg = parser.parse_inline("![示例图](a.png)")[0]
    assert split_seg_for_display(seg) == [
        ("![", True),
        ("示例图", False),
        ("](", True),
        ("a.png", True),
        (")", True),
    ]
    assert display_text(seg) == "示例图"
    assert split_html_image_display("not html") is None


def test_partial_selection_wrap_keeps_html_and_markdown_form():
    md = parser.parse_inline("![alt](url)")[0]
    assert _wrap_partial(md, "al") == "![al](url)"

    html = parser.parse_inline('<img src="u.png" alt="alt" width="120" height="80">')[0]
    assert _wrap_partial(html, "al") == '<img src="u.png" alt="al" width="120" height="80">'


# ---------------------------------------------------------------------------
# 4. 导出与尺寸读取
# ---------------------------------------------------------------------------

def test_html_export_html_and_markdown_images():
    assert parser.to_html('<img src="a.png" alt="图" width="300" height="200">').rstrip(
        "\n"
    ) == '<p><img src="a.png" alt="图" width="300" height="200" /></p>'
    assert parser.to_html("![图](a.png)").rstrip("\n") == (
        '<p><img src="a.png" alt="图" /></p>'
    )


def test_pandoc_html_image_rewrites_to_link_attributes():
    assert _pandoc_html_image_markdown(
        '<img src="a.png" alt="图" width="200" height="100">'
    ) == "![图](a.png){width=200px height=100px}"
    assert _pandoc_html_image_markdown('<img src="a.png" alt="图" width="200">') == (
        "![图](a.png){width=200px}"
    )
    assert _pandoc_html_image_markdown('<img src="a.png" alt="图">') == "![图](a.png)"
    # Markdown 图片保持原样
    assert _pandoc_html_image_markdown("![图](a.png)") == "![图](a.png)"


def test_pandoc_html_image_skips_code_math_frontmatter_and_inline_code():
    tag = '<img src="a.png" alt="图" width="20" height="10">'
    assert _pandoc_html_image_markdown(f"`{tag}`") == f"`{tag}`"
    fenced = f"```\n{tag}\n```\n"
    assert _pandoc_html_image_markdown(fenced) == fenced
    math = f"$$\n{tag}\n$$\n"
    assert _pandoc_html_image_markdown(math) == math
    frontmatter = f"---\ntitle: x\n---\n{tag}\n"
    out = _pandoc_html_image_markdown(frontmatter)
    assert out.startswith("---\ntitle: x\n---\n")
    assert out.endswith("![图](a.png){width=20px height=10px}\n")


def test_pandoc_preprocess_combines_html_image_and_align_container():
    md = '<div align="center">\n<img src="a.png" alt="图" width="200" height="100">\n</div>\n'
    out = _pandoc_preprocess_markdown(md)
    assert out == (
        '::: {style="text-align:center"}\n'
        "![图](a.png){width=200px height=100px}\n"
        ":::\n"
    )


def test_image_display_size_reads_ratio_from_file(tmp_path):
    pic = tmp_path / "pic.png"
    pic.write_bytes(png_bytes(400, 200))
    assert image_display_size(str(pic), 200, 100) == (200, 100)
    assert image_display_size(str(pic), 200, 0) == (200, 100)
    assert image_display_size(str(pic), 0, 100) == (200, 100)
    assert image_display_size(str(pic)) == image_fit_size(str(pic)) == (400, 200)
    # 显式指定宽高但比例不一致 → 使用指定值（HTML 语义）
    assert image_display_size(str(pic), 120, 400) == (120, 400)
    missing = str(tmp_path / "missing.png")
    assert image_display_size(missing, 200, 0) == (200, None)
    assert image_display_size(missing, 0, 100) == (None, 100)
    assert image_display_size(missing) == (None, None)


# ---------------------------------------------------------------------------
# 5. 渲染 + 交互组件
# ---------------------------------------------------------------------------

def _render_rendered_line(
    markdown: str,
    file_path: str,
    *,
    image_selected_seg: int = -1,
    on_select=None,
    on_edit=None,
    on_zoom=None,
    on_resize=None,
) -> tuple[object, RenderHarness]:
    doc = parser.parse_markdown(markdown)
    line = doc.lines[0]
    index = LineIndex()
    index.reset(doc.lines)

    @ui.component
    def Root():
        return rendered_line.RenderedLine(
            line,
            index,
            base_size=16,
            content_width=800.0,
            file_path=file_path,
            theme_mode=ft.ThemeMode.LIGHT,
            image_selected_seg=image_selected_seg,
            on_image_select=on_select,
            on_image_edit=on_edit,
            on_image_zoom=on_zoom,
            on_image_resize=on_resize,
        )

    harness = RenderHarness()
    tree = harness.render(Root)
    return tree, harness


def test_rendered_line_html_image_uses_explicit_size(tmp_path):
    pic = tmp_path / "pic.png"
    pic.write_bytes(png_bytes(400, 200))
    doc_path = tmp_path / "doc.md"
    tree, harness = _render_rendered_line(
        '<img src="pic.png" alt="图" width="120" height="300">', str(doc_path)
    )
    try:
        images = [node for node in walk(tree) if isinstance(node, ft.Image)]
        assert len(images) == 1
        assert (images[0].width, images[0].height) == (120.0, 300.0)
        assert images[0].fit == ui.BoxFit.FILL
    finally:
        harness.dispose()


def test_rendered_line_markdown_image_default_fit(tmp_path):
    pic = tmp_path / "pic.png"
    pic.write_bytes(png_bytes(400, 200))
    tree, harness = _render_rendered_line("![图](pic.png)", str(tmp_path / "doc.md"))
    try:
        images = [node for node in walk(tree) if isinstance(node, ft.Image)]
        assert len(images) == 1
        assert (images[0].width, images[0].height) == (400.0, 200.0)
        assert images[0].fit == ui.BoxFit.CONTAIN
    finally:
        harness.dispose()


def test_rendered_line_selected_image_shows_handles_and_buttons(tmp_path):
    pic = tmp_path / "pic.png"
    pic.write_bytes(png_bytes(300, 200))
    tree_unselected, h1 = _render_rendered_line("![图](pic.png)", str(tmp_path / "doc.md"))
    try:
        unselected_gestures = [
            n for n in walk(tree_unselected) if isinstance(n, ft.GestureDetector)
        ]
    finally:
        h1.dispose()
    tree, harness = _render_rendered_line(
        "![图](pic.png)", str(tmp_path / "doc.md"), image_selected_seg=0
    )
    try:
        text_values = [n.value for n in walk(tree) if isinstance(n, ft.Text)]
        assert "300 × 200" in text_values
        tooltips = [
            n.tooltip for n in walk(tree) if isinstance(n, ft.Container) and n.tooltip
        ]
        assert "放大查看" in tooltips and "编辑源码" in tooltips
        selected_gestures = [n for n in walk(tree) if isinstance(n, ft.GestureDetector)]
        # 8 个缩放手柄 + 外层图片手势
        assert len(selected_gestures) >= len(unselected_gestures) + 8
    finally:
        harness.dispose()


def _render_image_view(**kwargs) -> tuple[object, RenderHarness]:
    @ui.component
    def Root():
        return ImageView(src="a.png", alt="图", width=200.0, height=100.0, **kwargs)

    harness = RenderHarness()
    tree = harness.render(Root)
    return tree, harness


def test_image_view_hover_buttons_and_click_semantics():
    calls: list[str] = []
    tree, harness = _render_image_view(
        selected=False,
        on_select=lambda: calls.append("select"),
        on_edit=lambda: calls.append("edit"),
        on_zoom=lambda: calls.append("zoom"),
    )
    def outer_gesture(t):
        return next(
            n
            for n in walk(t)
            if isinstance(n, ft.GestureDetector) and n.on_enter is not None
        )

    try:
        # 未悬停：无浮动按钮
        tooltips = [
            n.tooltip for n in walk(tree) if isinstance(n, ft.Container) and n.tooltip
        ]
        assert "放大查看" not in tooltips
        # 悬停显示按钮
        harness.interact(outer_gesture(tree).on_enter, None)
        tree = harness.tree
        tooltips = [
            n.tooltip for n in walk(tree) if isinstance(n, ft.Container) and n.tooltip
        ]
        assert "放大查看" in tooltips and "编辑源码" in tooltips
        harness.interact(outer_gesture(tree).on_exit, None)
        tree = harness.tree
        # 单击（未选中）→ 选择；双击 / 选中后单击 → 预览
        g = outer_gesture(tree)
        harness.interact(g.on_tap, None)
        harness.interact(outer_gesture(harness.tree).on_double_tap_down, None)
        assert calls == ["select", "zoom"]
    finally:
        harness.dispose()

    calls2: list[str] = []
    tree2, harness2 = _render_image_view(
        selected=True,
        on_select=lambda: calls2.append("select"),
        on_zoom=lambda: calls2.append("zoom"),
    )
    try:
        harness2.interact(outer_gesture(tree2).on_tap, None)
        assert calls2 == ["zoom"]
    finally:
        harness2.dispose()


def test_image_view_resize_math_and_handles():
    assert _resized_size(200, 100, "e", 50, 99) == (250, 100)
    assert _resized_size(200, 100, "w", -50, 99) == (250, 100)
    assert _resized_size(200, 100, "s", 99, 30) == (200, 130)
    assert _resized_size(200, 100, "n", 99, -30) == (200, 130)
    assert _resized_size(200, 100, "se", 20, 10) == (220, 110)
    assert _resized_size(200, 100, "nw", -20, -10) == (220, 110)
    assert _resized_size(10, 10, "e", -100, 0) == (MIN_IMAGE_SIZE, MIN_IMAGE_SIZE)


def test_image_view_drag_commits_once_with_final_size():
    commits: list[tuple[int, int]] = []
    tree, harness = _render_image_view(
        selected=True, on_resize=lambda w, h: commits.append((w, h))
    )
    try:
        handles = [
            n
            for n in walk(tree)
            if isinstance(n, ft.GestureDetector)
            and n.mouse_cursor in (ui.MouseCursor.RESIZE_LEFT_RIGHT,)
        ]
        assert handles
        handle = handles[0]
        harness.interact(handle.on_pan_start, None)
        update = types.SimpleNamespace(local_delta=ui.Offset(30, 0))
        harness.interact(handle.on_pan_update, update)
        update2 = types.SimpleNamespace(local_delta=ui.Offset(10, 0))
        # 重渲染后重新取左侧手柄的 on_pan_update（闭包最新）
        tree = harness.tree
        handles = [
            n
            for n in walk(tree)
            if isinstance(n, ft.GestureDetector)
            and n.mouse_cursor == ui.MouseCursor.RESIZE_LEFT_RIGHT
        ]
        target = handles[-1] if handles else handle
        # 这里直接用原回调测试累计位移（组件回调从 ref 读取状态）
        harness.interact(handle.on_pan_update, update2)
        harness.interact(target.on_pan_end if target is not handle else handle.on_pan_end, None)
        assert commits == [(240, 100)]
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 6. 图片工厂：选择 / 清除 / 编辑 / 缩放 / 预览弹窗
# ---------------------------------------------------------------------------

class _Ref:
    def __init__(self, value=None):
        self.current = value


def _image_ctx(lines):
    ctx = types.SimpleNamespace()
    ctx.document = types.SimpleNamespace(lines=lines)
    ctx.file_path = None
    ctx.clipboard_ref = None
    ctx.picker_ref = None
    ctx.outward_sel_ref = _Ref(None)
    ctx.cursor_li = None
    ctx.selected_image = None
    ctx.undo_push_pending = _Ref(False)
    state = {"history": 0, "dirty": 0, "selected": [], "taps": [], "outward": []}
    ctx.push_history = lambda: state.__setitem__("history", state["history"] + 1)
    ctx.mark_dirty = lambda: state.__setitem__("dirty", state["dirty"] + 1)
    ctx.set_cursor = lambda li, off: state.__setitem__("cursor", (li, off))
    ctx.set_cursor_line = lambda li: None
    ctx.set_nav_seq = lambda v: None
    ctx.set_outward_sel = lambda v: state["outward"].append(v)
    ctx.set_selected_image = lambda v: (
        setattr(ctx, "selected_image", v),
        state["selected"].append(v),
    )
    ctx.on_tap_line = lambda li, off: state["taps"].append((li, off))
    return ctx, state


def test_image_factory_select_clear_edit_and_context_menu():
    doc = parser.parse_markdown("![图](a.png)")
    line = doc.lines[0]
    ctx, state = _image_ctx(doc.lines)
    cbs = build_image(ctx)

    # 选择：光标在编辑行时退出文本编辑 + 记录 (行身份 uid, 段下标)
    ctx.cursor_li = 0
    cbs["on_image_select"](0, 0)
    assert state["cursor"] == (None, 0)
    assert ctx.selected_image == (line.uid, 0)
    cbs["clear_image_selection"]()
    assert ctx.selected_image is None

    # 编辑：清除选中并定位光标到图片段起点（进入源码显示）
    cbs["on_image_select"](0, 0)
    cbs["on_image_edit"](0, 0)
    assert ctx.selected_image is None
    assert state["taps"] == [(0, 0)]


def test_image_factory_resize_converts_markdown_and_updates_html():
    doc = parser.parse_markdown("![图](a.png)\n<img src=\"b.png\" alt=\"B\" width=\"10\" height=\"20\">")
    ctx, state = _image_ctx(doc.lines)
    cbs = build_image(ctx)

    cbs["on_image_resize"](0, 0, 300, 200)
    assert doc.lines[0].raw == '<img src="a.png" alt="图" width="300" height="200">'
    assert doc.lines[0].segments[0].image_width == 300
    assert state["history"] == 1 and state["dirty"] == 1

    cbs["on_image_resize"](1, 0, 150, 80)
    assert doc.lines[1].raw == '<img src="b.png" alt="B" width="150" height="80">'
    # 相同尺寸不重复写历史
    cbs["on_image_resize"](1, 0, 150, 80)
    assert state["history"] == 2


def test_build_preview_dialog_shows_image_and_closes():
    page = types.SimpleNamespace(width=1000, height=700)
    popped: list[int] = []
    page.pop_dialog = lambda: popped.append(1)
    dlg = build_preview_dialog("images/a.png", "示例图", page)
    assert isinstance(dlg, ft.AlertDialog)
    images = [n for n in walk(dlg) if isinstance(n, ft.Image)]
    assert images and images[0].src == "images/a.png"
    texts = [n.value for n in walk(dlg) if isinstance(n, ft.Text)]
    assert "图片预览" in texts and "示例图" in texts
    close_btns = [
        n
        for n in walk(dlg)
        if isinstance(n, ft.Container)
        and any(isinstance(t, ft.Text) and t.value == "关闭" for t in walk(n))
    ]
    assert close_btns
    close_btns[0].on_click(None)
    assert popped == [1]

def test_editor_image_select_resize_and_edit_end_to_end():
    """真实 MarkdownEditor：单击选中 → 出现手柄 → 拖拽后源码变为 HTML → 编辑按钮回到源码。"""
    doc = parser.parse_markdown('<img src="a.png" alt="图" width="200" height="100">')
    harness = RenderHarness()
    harness.render(MarkdownEditor, document=doc, settings={"word_wrap": True})
    try:
        tree = harness.tree

        def image_gesture(t):
            return next(
                n
                for n in walk(t)
                if isinstance(n, ft.GestureDetector) and n.on_enter is not None
            )

        harness.interact(image_gesture(tree).on_tap, None)
        tree = harness.tree
        assert any(
            isinstance(n, ft.Text) and n.value == "200 × 100" for n in walk(tree)
        )
        handles = [
            n
            for n in walk(tree)
            if isinstance(n, ft.GestureDetector)
            and n.mouse_cursor == ui.MouseCursor.RESIZE_LEFT_RIGHT
        ]
        assert len(handles) == 2  # 左右两条边的中点手柄
        handle = handles[0]
        harness.interact(handle.on_pan_start, None)
        harness.interact(
            handle.on_pan_update,
            types.SimpleNamespace(local_delta=ui.Offset(50, 0)),
        )
        harness.interact(handle.on_pan_end, None)
        # 图片在行内居中：右侧手柄拖动 50px → 宽度增加 100px（手柄跟住指针）
        assert doc.lines[0].raw == (
            '<img src="a.png" alt="图" width="300" height="100">'
        )
        tree = harness.tree
        edit_btns = [
            n
            for n in walk(tree)
            if isinstance(n, ft.Container) and n.tooltip == "编辑源码"
        ]
        assert edit_btns
        harness.interact(edit_btns[0].on_click, None)
        tree = harness.tree
        spans_text = "".join(
            span.text or ""
            for n in walk(tree)
            if isinstance(n, ft.Text) and n.spans
            for span in n.spans
        )
        assert '<img src="a.png" alt="图" width="300" height="100">' in spans_text
    finally:
        harness.dispose()
