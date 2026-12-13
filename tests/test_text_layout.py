"""utils/text_layout 单元测试。

覆盖 measure_text_width / measure_text_offsets 缓存与单调性、
image_fit_size 缩放与缓存、clear_text_layout_cache。
字体由 cs-ui 随包提供；文件缺失时跳过相关断言。
测量走原生 OpenType 整形（utils/font_shaper），本文件只验证**对外契约**；
整形器自身（cmap / hmtx / kern / liga / calt）由 tests/test_font_shaper.py 守护。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from cs_markdown_editor.utils.text_layout import (  # noqa: E402
    FONT_FILES,
    FONT_MAIN,
    FONT_MONO,
    _FLET_DEFAULT_LETTER_SPACING,
    _IMG_MAX,
    _font_covers_cjk,
    _shape_width,
    clear_text_layout_cache,
    image_fit_size,
    measure_text_offsets,
    measure_text_width,
    resolve_image_src,
)

# 字体文件是否可用（决定能否做正值断言）：清单来自 cs-ui，本项目不再自带字体
_FONT_AVAILABLE = bool(FONT_FILES.get(FONT_MAIN)) and os.path.exists(FONT_FILES[FONT_MAIN])
_MONO_FONT_AVAILABLE = bool(FONT_FILES.get(FONT_MONO)) and os.path.exists(
    FONT_FILES[FONT_MONO]
)
skip_no_font = pytest.mark.skipif(not _FONT_AVAILABLE, reason="正文字体文件缺失")
skip_no_mono_font = pytest.mark.skipif(
    not _MONO_FONT_AVAILABLE, reason="等宽字体文件缺失"
)


# ---------------- measure_text_width ----------------
def test_measure_empty_text_zero():
    assert measure_text_width("", FONT_MAIN, 16) == 0.0


@skip_no_font
def test_measure_single_char_positive():
    assert measure_text_width("a", FONT_MAIN, 16) > 0.0


@skip_no_font
def test_measure_single_char_cached():
    """单字符宽度缓存：重复调用返回同值。"""
    clear_text_layout_cache()
    w1 = measure_text_width("x", FONT_MAIN, 16)
    w2 = measure_text_width("x", FONT_MAIN, 16)
    assert w1 == w2


@skip_no_font
def test_measure_multi_char_positive():
    assert measure_text_width("hello", FONT_MAIN, 16) > 0.0


@skip_no_font
def test_measure_multi_char_cached():
    clear_text_layout_cache()
    w1 = measure_text_width("hello", FONT_MAIN, 16)
    w2 = measure_text_width("hello", FONT_MAIN, 16)
    assert w1 == w2


@skip_no_font
def test_measure_cjk_positive():
    assert measure_text_width("你好", FONT_MAIN, 16) > 0.0


@skip_no_mono_font
def test_measure_mono_font_positive():
    """FONT_MONO（cs-ui 随包的 JetBrains Mono）测量拉丁字符。"""
    assert measure_text_width("abc", FONT_MONO, 14) > 0.0


@skip_no_mono_font
def test_measure_mono_is_strictly_halfwidth_for_latin():
    """FONT_MONO 的拉丁字宽严格等于 0.6em —— 等宽栅格的基石（JetBrains Mono）。

    容差取 1e-4：`_shape_width` 对「设计单位 × size」的大整数求和后再除以 upem，
    浮点除法会带出 ~1e-4 量级的末位误差，与字体设计值无关，不影响像素级光标对齐。
    容差再收紧就会变成脆断言。

    代码块的列对齐、行号列宽估算、不换行模式的宽度撑开都依赖该比例；
    0.6 也是 cs-ui `mono_advance_em()` 对 JetBrains Mono 的取值（没有精确测量器时
    用它估算），两处必须一致。
    """
    for size in (12, 16, 20):
        expected = size * 10 * 0.6 + 10 * 0.25  # 10 字形 × 0.6em + 字距补偿
        assert measure_text_width("abcdefghij", FONT_MONO, size) == pytest.approx(
            expected, abs=1e-4
        ), "拉丁字宽不是 0.6em，等宽栅格被破坏"


@skip_no_mono_font
def test_measure_mono_cjk_falls_back_to_one_em_per_char():
    """等宽族没有 CJK 字形：中文按整字宽 1em 排（与 Skia 回退到系统中文字体一致）。

    JetBrains Mono 只含拉丁字形，代码块里的中文注释由平台中文屏显字体提供字形
    （雅黑 / 苹方 / Noto CJK），这些字体的汉字 advance 恒为 1.0em。所以测量端
    按 1em/字累加，而不是去用正文族（阿里巴巴普惠体，汉字 0.984em）整形——
    后者会让每个汉字少 0.256px，光标随中文注释长度左偏。

    期望值含 `_FLET_DEFAULT_LETTER_SPACING`（0.25/字形）：测量端要补偿 Flet
    `TextStyle.letter_spacing` 的默认值才能和 Skia 实际渲染宽度对齐。
    """
    ls = _FLET_DEFAULT_LETTER_SPACING
    # 2 个汉字 = 2 × 1.0em + 2 × 字距
    assert measure_text_width("中文", FONT_MONO, 16) == pytest.approx(
        16 * 2 + 2 * ls, abs=1e-3
    )
    cjk = measure_text_width("汉", FONT_MONO, 16)
    latin = measure_text_width("a", FONT_MONO, 16)
    assert cjk > latin * 1.6, "CJK 字形疑似缺失（回退到 .notdef 宽度）"
    # 逐字求和：2 个汉字 + 2 个拉丁（0.6em）
    assert measure_text_width("中文ab", FONT_MONO, 16) == pytest.approx(
        16 * 2 + 16 * 0.6 * 2 + 4 * ls, abs=1e-3
    ), "中英混排宽度不等于逐字求和（栅格被破坏）"


@skip_no_mono_font
def test_mono_cjk_fallback_matches_rendered_fallback_font():
    """回退判据是**逐字体探测 CJK 覆盖率**：正文族覆盖，等宽族不覆盖。

    等宽族没有 CJK 字形 → 中文走回退分支（1em/字）；正文族自带 CJK → 直接整形
    （阿里巴巴普惠体汉字 0.984em，与屏幕上看到的正文同宽）。两者不能互换，
    否则测量与渲染分家，光标随字符数累积偏移。
    """
    assert _font_covers_cjk(FONT_MAIN), "正文族应被探测为覆盖 CJK"
    assert not _font_covers_cjk(FONT_MONO), "JetBrains Mono 不含 CJK 字形"

    # 正文族：测量 = 直接整形（不切段）
    direct = _shape_width("中文ab", FONT_MAIN, 16)
    assert measure_text_width("中文ab", FONT_MAIN, 16) == pytest.approx(direct, abs=1e-6)
    # 等宽族：汉字 1em/字，拉丁 0.6em/字
    offsets = measure_text_offsets("中文ab", FONT_MONO, 16)
    assert offsets[1] - offsets[0] == pytest.approx(
        16 + _FLET_DEFAULT_LETTER_SPACING, abs=1e-3
    )
    assert offsets[3] - offsets[2] == pytest.approx(
        16 * 0.6 + _FLET_DEFAULT_LETTER_SPACING, abs=1e-3
    )


@skip_no_font
def test_measure_clear_cache_then_remeasure_same():
    clear_text_layout_cache()
    w1 = measure_text_width("clear test", FONT_MAIN, 16)
    clear_text_layout_cache()
    w2 = measure_text_width("clear test", FONT_MAIN, 16)
    assert w1 == w2  # 清缓存后重测应一致


# ---------------- 字体来源一致性 ----------------
def test_fonts_come_from_cs_ui():
    """字体族一律来自 cs-ui，本应用不写任何字体名。

    渲染层（styles.FONT_*）与测量层（FONT_FILES）都从 `ui.core.fonts` 取，单一来源：
    改字体只改 cs-ui 一处，两边不会漂移。
    """
    import ui

    import cs_markdown_editor.styles as styles

    assert styles.FONT_MAIN == FONT_MAIN == ui.BODY_FAMILY
    assert styles.FONT_MONO == FONT_MONO == ui.monospace_family()
    assert styles.FONT_BOLD == ui.BOLD_FAMILY, "粗体应用同族 Bold 字面"


def test_measurable_fonts_match_cs_ui_registry():
    """测量用的「族名 → 文件」表必须就是 cs-ui 登记给渲染层的那张表。

    两边同源（`ui.font_sources()`），“渲染用哪个文件、测量就用哪个文件”是结构上
    成立的，而不是靠两处手工对齐；文件缺失（打包漏带）也由本测试当场拦住。
    """
    import ui

    assert FONT_FILES == ui.font_sources()
    for family, path in FONT_FILES.items():
        assert os.path.exists(path), f"{family} 的字体文件不存在：{path}"
    for family in (FONT_MAIN, FONT_MONO):
        assert family in FONT_FILES, f"{family} 不在 cs-ui 的字体清单里"


def test_font_files_ship_with_cs_ui_not_system():
    """字体文件随 cs-ui 包分发（`ui/data/fonts`），不依赖系统字体目录。

    系统字体在精简系统/其他平台上可能不存在，测量会静默归零；随包字体才可复现。
    """
    from pathlib import Path

    import ui

    ui_root = Path(ui.__file__).resolve().parent
    for family in (FONT_MAIN, FONT_MONO):
        path = Path(FONT_FILES[family]).resolve()
        assert ui_root in path.parents, f"{family} 应指向 cs-ui 包内字体，实际 {path}"
        assert path.name.endswith((".otf", ".ttf")), f"{family} 不是字体文件：{path}"


@skip_no_font
def test_measure_longer_text_wider():
    a = measure_text_width("a", FONT_MAIN, 16)
    ab = measure_text_width("ab", FONT_MAIN, 16)
    assert ab >= a  # 多字符不窄于单字符（含 letter_spacing 补偿）


# ---------------- measure_text_offsets ----------------
def test_offsets_empty_text():
    assert measure_text_offsets("", FONT_MAIN, 16) == [0.0]


def test_offsets_single_char_two_entries():
    """单字符返回 [0.0, width] 两个偏移。"""
    offsets = measure_text_offsets("a", FONT_MAIN, 16)
    assert len(offsets) == 2
    assert offsets[0] == 0.0


@skip_no_font
def test_offsets_length_n_plus_1():
    text = "hello"
    offsets = measure_text_offsets(text, FONT_MAIN, 16)
    assert len(offsets) == len(text) + 1


@skip_no_font
def test_offsets_monotonic_non_decreasing():
    """偏移序列单调非递减（光标 X 不回退）。"""
    offsets = measure_text_offsets("hello world", FONT_MAIN, 16)
    for i in range(len(offsets) - 1):
        assert offsets[i] <= offsets[i + 1]


@skip_no_font
def test_offsets_first_zero_last_equals_width():
    text = "measure"
    offsets = measure_text_offsets(text, FONT_MAIN, 16)
    width = measure_text_width(text, FONT_MAIN, 16)
    assert offsets[0] == 0.0
    assert offsets[-1] == width


@skip_no_font
def test_offsets_cached_returns_copy():
    """缓存命中返回副本，外部篡改不影响缓存。"""
    clear_text_layout_cache()
    o1 = measure_text_offsets("cache", FONT_MAIN, 16)
    o1.append(999.0)
    o2 = measure_text_offsets("cache", FONT_MAIN, 16)
    assert 999.0 not in o2


# ---------------- resolve_image_src ----------------
def test_resolve_image_src_url_passthrough():
    """URL / data URI / file:// 原样返回，不基于文档目录解析。"""
    assert resolve_image_src("https://a.com/b.png", "C:/docs/note.md") == "https://a.com/b.png"
    assert resolve_image_src("http://a.com/b.png", "C:/docs/note.md") == "http://a.com/b.png"
    assert resolve_image_src("data:image/png;base64,xxxx", "C:/docs/note.md") == "data:image/png;base64,xxxx"
    assert resolve_image_src("file:///C:/docs/b.png", "C:/docs/note.md") == "file:///C:/docs/b.png"


def test_resolve_image_src_absolute_path_passthrough(tmp_path):
    """绝对路径原样返回。"""
    abs_p = str(tmp_path / "img.png")
    assert resolve_image_src(abs_p, "C:/docs/note.md") == abs_p


def test_resolve_image_src_relative_resolves_against_doc_dir(tmp_path):
    """相对路径基于文档所在目录解析为绝对路径。"""
    doc = tmp_path / "note.md"
    doc.write_text("x")
    resolved = resolve_image_src("assets/image-1.png", str(doc))
    expected = os.path.normpath(os.path.join(str(tmp_path), "assets", "image-1.png"))
    assert resolved == expected


def test_resolve_image_src_relative_subdir(tmp_path):
    """相对路径含子目录时正确拼接。"""
    doc = tmp_path / "note.md"
    doc.write_text("x")
    resolved = resolve_image_src("assets/sub/img.png", str(doc))
    expected = os.path.normpath(os.path.join(str(tmp_path), "assets", "sub", "img.png"))
    assert resolved == expected


def test_resolve_image_src_no_file_path_passthrough():
    """file_path 为 None（未保存文档）→ 相对路径原样返回（向后兼容）。"""
    assert resolve_image_src("assets/image-1.png", None) == "assets/image-1.png"
    assert resolve_image_src("assets/image-1.png", "") == "assets/image-1.png"


def test_resolve_image_src_empty_url():
    """空 url 原样返回。"""
    assert resolve_image_src("", "C:/docs/note.md") == ""


def test_resolve_image_src_normalizes_path(tmp_path):
    """解析结果经过 normpath，消除 ./ ../ 等冗余。"""
    doc = tmp_path / "note.md"
    doc.write_text("x")
    resolved = resolve_image_src("./assets/../assets/img.png", str(doc))
    expected = os.path.normpath(os.path.join(str(tmp_path), "assets", "img.png"))
    assert resolved == expected


# ---------------- image_fit_size ----------------
def test_image_fit_size_invalid_src_returns_none(tmp_path):
    w, h = image_fit_size(str(tmp_path / "nope.png"))
    assert (w, h) == (None, None)


def test_image_fit_size_small_image_keeps_original(tmp_path):
    """小图（<=max_size）保持原尺寸。"""
    try:
        from PIL import Image as PILImage
    except ImportError:
        pytest.skip("Pillow 缺失")
    p = tmp_path / "small.png"
    PILImage.new("RGB", (100, 80), "red").save(p)
    w, h = image_fit_size(str(p), max_size=500)
    assert (w, h) == (100, 80)


def test_image_fit_size_large_image_scaled(tmp_path):
    """大图等比缩放到 max_size。"""
    try:
        from PIL import Image as PILImage
    except ImportError:
        pytest.skip("Pillow 缺失")
    p = tmp_path / "large.png"
    PILImage.new("RGB", (1000, 500), "blue").save(p)
    w, h = image_fit_size(str(p), max_size=500)
    assert w == 500  # 宽边缩到 500
    assert h == 250  # 高度等比


def test_image_fit_size_tall_image_scaled(tmp_path):
    """高图（高 > 宽）缩放：高度边到 max_size。"""
    try:
        from PIL import Image as PILImage
    except ImportError:
        pytest.skip("Pillow 缺失")
    p = tmp_path / "tall.png"
    PILImage.new("RGB", (400, 800), "green").save(p)
    w, h = image_fit_size(str(p), max_size=400)
    assert h == 400
    assert w == 200


def test_image_fit_size_cached(tmp_path):
    """同 src 二次调用命中缓存（不重复 IO）。"""
    try:
        from PIL import Image as PILImage
    except ImportError:
        pytest.skip("Pillow 缺失")
    p = tmp_path / "cached.png"
    PILImage.new("RGB", (50, 50), "yellow").save(p)
    r1 = image_fit_size(str(p))
    # 删除源文件后仍能返回缓存值
    p.unlink()
    r2 = image_fit_size(str(p))
    assert r1 == r2


def test_image_max_default():
    assert _IMG_MAX == 500


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
