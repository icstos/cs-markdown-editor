"""图片大小扩展语法（``![描述|宽x高](地址)``）测试。

覆盖：
1. 解析：同时指定宽高 / 只指定宽 / 只指定高 / 非法写法按字面描述处理；
2. 开关语义：关闭后 ``|宽x高`` 留在描述文本里、不写入尺寸字段，HTML 导出同步退回字面；
3. 整篇重解析：切换开关后保留行身份与 raw，仅刷新 segments 的尺寸字段；
4. HTML 导出：width / height 属性与描述文本（尺寸控制单元不进 alt）；
5. 显示：Segment 显示拆分把尺寸单元作为语法标记、按原图比例换算显示尺寸、
   RenderedLine 图片控件拿到指定宽高；
6. pandoc 预处理：改写为 link_attributes，代码 / 公式 / 元数据 / 行内代码不改写；
7. 选区部分格式化保留尺寸控制单元。
"""

from __future__ import annotations

import sys
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.parser as parser
from cs_markdown_editor.image_size_syntax import (
    ImageSizeSpec,
    compute_image_display_size,
    format_image_size_suffix,
    parse_image_size_suffix,
)
from cs_markdown_editor.models.document import SegType
from cs_markdown_editor.parser import MarkdownExtensions
from cs_markdown_editor.parser.selection import _wrap_partial
from cs_markdown_editor.services.export import (
    _pandoc_image_size_markdown,
    _pandoc_preprocess_markdown,
)
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.utils.segment_helpers import display_text, split_seg_for_display
from cs_markdown_editor.utils.text_layout import image_display_size, image_fit_size
from cs_markdown_editor.views import rendered_line
from tests._image_bytes import png_bytes
from tests.harness import walk


# ---------------------------------------------------------------------------
# 1. 解析
# ---------------------------------------------------------------------------

def test_parse_full_and_partial_sizes():
    full = parser.parse_inline("![图片大小使用示例|200x100](./images/xx.png)")[0]
    assert full.seg_type == SegType.IMAGE
    assert full.raw == "![图片大小使用示例|200x100](./images/xx.png)"
    assert full.text == "图片大小使用示例"
    assert full.url == "./images/xx.png"
    assert (full.image_width, full.image_height) == (200, 100)

    width_only = parser.parse_inline("![只指定宽度|200x_](./images/xx.png)")[0]
    assert width_only.text == "只指定宽度"
    assert (width_only.image_width, width_only.image_height) == (200, 0)

    height_only = parser.parse_inline("![只指定高度|_x100](./images/xx.png)")[0]
    assert height_only.text == "只指定高度"
    assert (height_only.image_width, height_only.image_height) == (0, 100)


def test_parse_uses_last_unescaped_pipe_only():
    seg = parser.parse_inline("![a|b|200x100](u.png)")[0]
    assert seg.text == "a|b"
    assert (seg.image_width, seg.image_height) == (200, 100)


def test_invalid_size_suffix_stays_in_alt_text():
    for text in ("![图|_x_](u.png)", "![图|0x100](u.png)", "![图|200x0](u.png)",
                 "![图|abcx100](u.png)", "![图|200X100](u.png)", "![图|200x100x](u.png)"):
        doc = parser.parse_markdown(text)
        line = doc.lines[0]
        assert line.raw == text
        assert [s.seg_type for s in line.segments] == [SegType.IMAGE], text
        seg = line.segments[0]
        assert (seg.image_width, seg.image_height) == (0, 0), text
        assert "|" in seg.text, text


def test_serialize_roundtrip_keeps_size_syntax():
    source = (
        "![图片大小使用示例|200x100](./images/xx.png)\n"
        "![只指定宽度|200x_](./images/xx.png)\n"
        "![只指定高度|_x100](./images/xx.png)"
    )
    doc = parser.parse_markdown(source)
    assert parser.serialize(doc) == source
    assert [(line.segments[0].image_width, line.segments[0].image_height)
            for line in doc.lines] == [(200, 100), (200, 0), (0, 100)]


# ---------------------------------------------------------------------------
# 2. 开关语义
# ---------------------------------------------------------------------------

def test_disabled_image_size_keeps_suffix_as_alt_text_and_no_size():
    source = "![图|200x100](a.png)"
    disabled = MarkdownExtensions(image_size=False)
    seg = parser.parse_inline(source, extensions=disabled)[0]
    assert seg.raw == source
    assert seg.text == "图|200x100"
    assert (seg.image_width, seg.image_height) == (0, 0)

    html = parser.to_html(source, extensions=disabled).rstrip("\n")
    assert html == '<p><img src="a.png" alt="图|200x100" /></p>'


def test_disabling_image_size_does_not_affect_other_extensions():
    segs = parser.parse_inline(
        "X^2^ H~2~O ![图|200x100](a.png)",
        extensions=MarkdownExtensions(image_size=False),
    )
    kinds = [s.seg_type for s in segs]
    assert SegType.SUPERSCRIPT in kinds and SegType.SUBSCRIPT in kinds
    img = next(s for s in segs if s.seg_type == SegType.IMAGE)
    assert img.text == "图|200x100" and img.image_width == 0


def test_reparse_document_refreshes_image_size_fields():
    doc = parser.parse_markdown("![图|200x100](a.png)")
    line = doc.lines[0]
    seg = line.segments[0]
    assert (seg.image_width, seg.image_height) == (200, 100)

    parser.reparse_document(doc, extensions=MarkdownExtensions(image_size=False))
    assert doc.lines[0] is line
    assert line.raw == "![图|200x100](a.png)"
    assert line.segments[0].text == "图|200x100"
    assert (line.segments[0].image_width, line.segments[0].image_height) == (0, 0)

    parser.reparse_document(doc, extensions=MarkdownExtensions(image_size=True))
    assert (line.segments[0].image_width, line.segments[0].image_height) == (200, 100)
    assert line.segments[0].text == "图"


# ---------------------------------------------------------------------------
# 3. HTML 导出
# ---------------------------------------------------------------------------

def test_html_export_adds_width_height_and_strips_suffix_from_alt():
    html = parser.to_html("![图|200x100](a.png)").rstrip("\n")
    assert html == '<p><img src="a.png" alt="图" width="200" height="100" /></p>'

    html_w = parser.to_html("![图|200x_](a.png)").rstrip("\n")
    assert html_w == '<p><img src="a.png" alt="图" width="200" /></p>'

    html_h = parser.to_html("![图|_x100](a.png)").rstrip("\n")
    assert html_h == '<p><img src="a.png" alt="图" height="100" /></p>'


def test_html_export_keeps_title_and_plain_image_unchanged():
    html = parser.to_html('![图|200x_](a.png "标题")').rstrip("\n")
    assert html == '<p><img src="a.png" alt="图" title="标题" width="200" /></p>'
    assert parser.to_html("![alt](img.png)").rstrip("\n") == (
        '<p><img src="img.png" alt="alt" /></p>'
    )


# ---------------------------------------------------------------------------
# 4. 显示与尺寸计算
# ---------------------------------------------------------------------------

def test_display_text_and_split_markers_for_sized_image():
    seg = parser.parse_inline("![alt|200x100](url)")[0]
    assert display_text(seg) == "alt"
    parts = split_seg_for_display(seg)
    assert parts == [
        ("![", True),
        ("alt", False),
        ("|200x100", True),
        ("](", True),
        ("url", True),
        (")", True),
    ]
    assert "".join(text for text, _ in parts) == seg.raw


def test_suffix_helpers_round_trip():
    assert parse_image_size_suffix("图|200x100") == ("图", ImageSizeSpec(200, 100))
    assert parse_image_size_suffix("图|200x_") == ("图", ImageSizeSpec(200, None))
    assert parse_image_size_suffix("图|_x100") == ("图", ImageSizeSpec(None, 100))
    assert parse_image_size_suffix("图|_x_") == ("图|_x_", None)
    assert parse_image_size_suffix("图") == ("图", None)
    assert format_image_size_suffix(200, 100) == "|200x100"
    assert format_image_size_suffix(200, 0) == "|200x_"
    assert format_image_size_suffix(0, 100) == "|_x100"
    assert format_image_size_suffix(0, 0) == ""


def test_compute_image_display_size_respects_spec_and_ratio():
    assert compute_image_display_size((400, 200), ImageSizeSpec(200, 100)) == (200, 100)
    assert compute_image_display_size((400, 200), ImageSizeSpec(200, None)) == (200, 100)
    assert compute_image_display_size((400, 200), ImageSizeSpec(None, 100)) == (200, 100)
    # 同时指定宽高 → 当作显示范围等比装入（不变形、不留空余区域）
    assert compute_image_display_size((375, 399), ImageSizeSpec(512, 100)) == (94, 100)
    assert compute_image_display_size((375, 399), ImageSizeSpec(100, 510)) == (100, 106)
    assert compute_image_display_size((1200, 800), ImageSizeSpec(40, 50)) == (40, 27)
    # 未指定尺寸沿用默认缩放：大图缩到 500、小图保持原尺寸
    assert compute_image_display_size((1000, 500), None) == (500, 250)
    assert compute_image_display_size((400, 200), None) == (400, 200)
    assert compute_image_display_size(None, None) == (None, None)
    # 原图不可读：同时指定宽高无法推算比例，保留指定值（由控件自行处理）
    assert compute_image_display_size(None, ImageSizeSpec(100, 510)) == (100, 510)


def test_image_display_size_reads_ratio_from_file(tmp_path):
    pic = tmp_path / "pic.png"
    pic.write_bytes(png_bytes(400, 200))
    assert image_display_size(str(pic), 200, 100) == (200, 100)
    assert image_display_size(str(pic), 200, 0) == (200, 100)
    assert image_display_size(str(pic), 0, 100) == (200, 100)
    # 未指定尺寸与原 image_fit_size 口径一致
    assert image_display_size(str(pic)) == image_fit_size(str(pic)) == (400, 200)
    # 图片不可读：只指定一边时另一边返回 None，交给控件按比例布局
    missing = str(tmp_path / "missing.png")
    assert image_display_size(missing, 200, 0) == (200, None)
    assert image_display_size(missing, 0, 100) == (None, 100)


def test_rendered_line_image_uses_explicit_size_and_ratio(tmp_path):
    pic = tmp_path / "pic.png"
    pic.write_bytes(png_bytes(400, 200))
    doc_path = tmp_path / "doc.md"

    def render(markdown: str) -> ft.Image:
        doc = parser.parse_markdown(markdown)
        line = doc.lines[0]
        index = LineIndex()
        index.reset(doc.lines)
        control = rendered_line.RenderedLine(
            line, index, base_size=16, content_width=800.0, file_path=str(doc_path)
        )
        images = [node for node in walk(control) if isinstance(node, ft.Image)]
        assert len(images) == 1
        return images[0]

    both = render("![图|120x60](pic.png)")
    assert (both.width, both.height) == (120, 60)
    width_only = render("![图|120x_](pic.png)")
    assert (width_only.width, width_only.height) == (120, 60)
    height_only = render("![图|_x80](pic.png)")
    assert (height_only.width, height_only.height) == (160, 80)
    # 同时指定宽高且比例与原图不一致：以指定宽高为范围等比装入，控件宽高与可视图片等大
    # （不会因指定的「大高度 / 大宽度」留下大块空白区域）。
    mismatch = render("![图|120x400](pic.png)")
    assert (mismatch.width, mismatch.height) == (120, 60)
    mismatch2 = render("![图|400x40](pic.png)")
    assert (mismatch2.width, mismatch2.height) == (80, 40)
    unsized = render("![图](pic.png)")
    assert (unsized.width, unsized.height) == (400, 200)


def test_partial_selection_wrap_keeps_size_suffix():
    seg = parser.parse_inline("![alt|200x100](url)")[0]
    assert _wrap_partial(seg, "al") == "![al|200x100](url)"


# ---------------------------------------------------------------------------
# 5. pandoc 预处理
# ---------------------------------------------------------------------------

def test_pandoc_image_size_rewrites_to_link_attributes():
    assert _pandoc_image_size_markdown("![图|200x100](a.png)") == (
        "![图](a.png){width=200px height=100px}"
    )
    assert _pandoc_image_size_markdown("![图|200x_](a.png)") == (
        "![图](a.png){width=200px}"
    )
    assert _pandoc_image_size_markdown("![图|_x100](a.png)") == (
        "![图](a.png){height=100px}"
    )
    assert _pandoc_image_size_markdown("![图](a.png)") == "![图](a.png)"


def test_pandoc_image_size_skips_code_math_frontmatter_and_inline_code():
    md = "![图|200x100](a.png)"
    assert _pandoc_image_size_markdown(f"`{md}`") == f"`{md}`"
    fenced = f"```\n{md}\n```\n"
    assert _pandoc_image_size_markdown(fenced) == fenced
    math = f"$$\n{md}\n$$\n"
    assert _pandoc_image_size_markdown(math) == math
    frontmatter = f"---\ntitle: x\n---\n{md}\n"
    out = _pandoc_image_size_markdown(frontmatter)
    assert out.startswith("---\ntitle: x\n---\n")
    assert out.endswith("![图](a.png){width=200px height=100px}\n")


def test_pandoc_image_size_disabled_returns_original():
    source = "![图|200x100](a.png)"
    disabled = MarkdownExtensions(image_size=False)
    assert _pandoc_image_size_markdown(source, disabled) == source


def test_pandoc_preprocess_combines_image_size_and_align_container():
    md = "::: center\n![图|200x_](a.png)\n:::\n"
    out = _pandoc_preprocess_markdown(md)
    assert out == (
        '::: {style="text-align:center"}\n'
        "![图](a.png){width=200px}\n"
        ":::\n"
    )