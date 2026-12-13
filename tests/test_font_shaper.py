"""utils/font_shaper 单元测试（原生 OpenType 整形）。

守的是**整形器自身的正确性**，不依赖 uharfbuzz（产品已彻底移除该依赖）：

- 表解析：cmap（含 BMP 外码点）、hmtx、upem；
- GSUB：连字（fi / ffi）合并字形、链式上下文（calt 在中英混排处换字形）；
- GPOS：字偶间距（AV / To / P. 等）确实生效；
- 默认忽略字符（零宽连接符 / 变体选择符）画成 0 宽；
- cluster 语义：连字内部不可停留光标；
- 缓存上界与清理入口。

与 HarfBuzz 的逐字符对拍（4 万+ 条语料）用的一次性探针
`.workbuddy/probe/shaper_vs_harfbuzz.py` 不在版本控制内、需自行安装 uharfbuzz，
所以不进测试套件——本文件才是任何环境都能重跑的入库守护。
"""

from __future__ import annotations

import os

import pytest
import ui

from cs_markdown_editor.utils.font_shaper import (
    GPOS_FEATURES,
    GSUB_FEATURES,
    Glyph,
    OpenTypeFont,
    clear_font_cache,
    load_font,
    parse_font,
)

FONT_MAIN = ui.BODY_FAMILY
FONT_MONO = ui.monospace_family()
FONT_BOLD = ui.BOLD_FAMILY

_MAIN_PATH = ui.font_sources().get(FONT_MAIN)
_MONO_PATH = ui.font_sources().get(FONT_MONO)
skip_no_font = pytest.mark.skipif(
    not _MAIN_PATH or not os.path.exists(_MAIN_PATH), reason="正文字体文件缺失"
)
skip_no_mono = pytest.mark.skipif(
    not _MONO_PATH or not os.path.exists(_MONO_PATH), reason="等宽字体文件缺失"
)


@pytest.fixture(scope="module")
def main_font() -> OpenTypeFont:
    return parse_font(_MAIN_PATH)


@pytest.fixture(scope="module")
def mono_font() -> OpenTypeFont:
    return parse_font(_MONO_PATH)


# ---------------- 表解析 ----------------
@skip_no_font
def test_parse_basic_tables(main_font: OpenTypeFont):
    """head / maxp / hmtx / cmap 都读得到，且数值合理。"""
    assert main_font.upem > 0
    assert main_font.num_glyphs > 100
    assert main_font.glyph_id(ord("a")) > 0
    assert main_font.glyph_id(0x10FFFF) == 0, "未收录的码点应落 .notdef"


@skip_no_font
def test_cmap_covers_cjk_probe(main_font: OpenTypeFont):
    """正文族自带常用汉字字形（text_layout 的 CJK 回退判据）。"""
    assert main_font.has_glyphs("中文的了是国汉字")


@skip_no_mono
def test_mono_font_has_no_cjk(mono_font: OpenTypeFont):
    """等宽族不含 CJK 字形 → 中文必须走 1em/字 的回退分支。"""
    assert not mono_font.has_glyphs("中文的了是国汉字")


@skip_no_mono
def test_mono_advance_is_strict_halfwidth(mono_font: OpenTypeFont):
    """等宽栅格的基石：每个拉丁字形 advance 恒为 0.6em。"""
    for ch in "abcXYZ019 !=":
        glyphs = mono_font.shape(ch)
        assert len(glyphs) == 1
        assert glyphs[0].advance == pytest.approx(0.6 * mono_font.upem, abs=1)


# ---------------- GSUB ----------------
@skip_no_font
def test_ligature_merges_glyphs(main_font: OpenTypeFont):
    """fi 整形为 1 个字形，cluster 保留首字符下标。"""
    glyphs = main_font.shape("fi")
    assert len(glyphs) == 1
    assert glyphs[0].cluster == 0


@skip_no_font
def test_ligature_longest_match_wins(main_font: OpenTypeFont):
    """ffi 优先匹配三字形连字（规则按组件数降序）。"""
    assert len(main_font.shape("ffi")) == 1
    assert len(main_font.shape("ffb")) == 2


@skip_no_font
def test_contextual_subst_changes_glyph(main_font: OpenTypeFont):
    """calt：中英混排处拉丁字形被替换成非 nominal 字形（advance 随之改变）。"""
    nominal = main_font.glyph_id(ord("A"))
    mixed = main_font.shape("（Alibaba）")
    assert mixed[1].gid != nominal, "上下文替换未生效"
    assert mixed[1].advance != main_font.shape("A")[0].advance


@skip_no_font
def test_shaping_is_order_sensitive_but_stable(main_font: OpenTypeFont):
    """同一文本重复整形结果一致（记忆化不改变语义）。"""
    first = main_font.shape("AV fi To")
    second = main_font.shape("AV fi To")
    assert first == second


@skip_no_font
def test_fast_path_matches_full_pipeline(main_font: OpenTypeFont):
    """触发集快速路径：跳过 GSUB/GPOS 与完整流程逐字相同。

    覆盖三类文本：纯中文（无触发字形，整段被跳过）、纯 ASCII、含连字/字偶的混排。
    """
    for text in ("这是一段纯中文段落", "plain ascii without triggers", "fi AV To 中英mixed混排"):
        gids = [main_font.glyph_id(ord(ch)) for ch in text]
        clusters = list(range(len(text)))
        full_gids, full_clusters = main_font._apply_gsub(gids, clusters)
        advances = [main_font._advances[gid] for gid in full_gids]
        main_font._apply_gpos(full_gids, advances)
        expected = tuple(
            Glyph(g, c, a) for g, c, a in zip(full_gids, full_clusters, advances, strict=True)
        )
        assert tuple(main_font.shape(text)) == expected, text


# ---------------- GPOS ----------------
@skip_no_font
def test_kerning_shrinks_pair(main_font: OpenTypeFont):
    """AV 有负 kerning：整段整形比逐字 advance 之和更窄。"""
    a = main_font.shape("A")[0].advance
    v = main_font.shape("V")[0].advance
    pair = main_font.shape("AV")
    assert sum(g.advance for g in pair) < a + v


@skip_no_font
def test_kerning_does_not_fire_without_pair(main_font: OpenTypeFont):
    """没有字偶表时保持 nominal advance。"""
    glyphs = main_font.shape("nn")
    assert glyphs[0].advance == main_font.shape("n")[0].advance


@skip_no_mono
def test_mono_has_no_kerning(mono_font: OpenTypeFont):
    """等宽族没有 kern 特性，advance 不受相邻字形影响。"""
    assert not mono_font.has_kerning()


# ---------------- cluster / 零宽 ----------------
@skip_no_font
def test_clusters_are_monotonic(main_font: OpenTypeFont):
    """LTR 文本的 cluster 单调非递减（二分查找的前提）。"""
    clusters = [g.cluster for g in main_font.shape("Hello, 世界 fi")]
    assert clusters == sorted(clusters)


@skip_no_font
def test_default_ignorable_is_zero_width(main_font: OpenTypeFont):
    """变体选择符 / 零宽连接符画成 0 宽（与渲染层一致）。"""
    base = main_font.shape("a")
    with_vs = main_font.shape("a️")
    assert with_vs[-1].advance == 0
    assert sum(g.advance for g in with_vs) == sum(g.advance for g in base)


# ---------------- 能力自述 / 缓存 ----------------
@skip_no_font
def test_describe_reports_capabilities(main_font: OpenTypeFont):
    info = main_font.describe()
    assert info["upem"] == main_font.upem
    assert info["kerning"] is True
    assert info["ligatures"] is True
    assert isinstance(info["unsupported"], list)


@skip_no_font
def test_no_unsupported_lookups_in_shipped_fonts(main_font: OpenTypeFont, mono_font: OpenTypeFont):
    """随包字体里没有本模块未实现的查找表（否则宽度可能与渲染分家）。"""
    assert main_font.unsupported == ()
    assert mono_font.unsupported == ()


def test_feature_sets_are_declared():
    """启用的特性表是公开常量（AI / 开发者可查）。"""
    assert "liga" in GSUB_FEATURES and "calt" in GSUB_FEATURES
    assert GPOS_FEATURES == ("kern",)


@skip_no_font
def test_load_font_is_cached_and_clearable():
    clear_font_cache()
    first = load_font(_MAIN_PATH)
    second = load_font(_MAIN_PATH)
    assert first is second, "同一路径应复用同一解析结果"
    clear_font_cache()
    assert load_font(_MAIN_PATH) is not first


def test_load_font_missing_path_returns_none(tmp_path):
    assert load_font(str(tmp_path / "nope.otf")) is None
    assert load_font(None) is None


def test_parse_font_rejects_garbage(tmp_path):
    bad = tmp_path / "bad.otf"
    bad.write_bytes(b"not a font at all")
    with pytest.raises(ValueError):
        parse_font(str(bad))


@skip_no_font
def test_shape_cache_returns_fresh_list(main_font: OpenTypeFont):
    """记忆化返回副本：调用方改动不污染缓存。"""
    first = main_font.shape("cache me")
    first.append(Glyph(0, 0, 0))
    second = main_font.shape("cache me")
    assert len(second) == len(first) - 1


@skip_no_font
def test_clear_cache_resets_memo(main_font: OpenTypeFont):
    main_font.shape("memo me")
    main_font.clear_cache()
    assert main_font.shape("memo me")  # 清缓存后仍能重新整形
