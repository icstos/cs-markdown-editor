"""文本像素测量与图片尺寸读取。

依赖项：标准库 + `utils/font_shaper`（原生 OpenType 整形）、`utils/image_size`
（原生图片头部解析）、`ui`（随包字体清单）。**零第三方图像库**。
对外接口：
- measure_text_width(text, font_family, size) -> float：文本像素宽度
- measure_text_offsets(text, font_family, size) -> list[float]：逐字符光标 X 偏移
- image_fit_size(src, max_size=500) -> tuple[int|None, int|None]：图片默认显示尺寸
- image_display_size(src, width=0, height=0, max_size=500) -> tuple[int|None, int|None]：
  按图片大小扩展语法（指定宽 / 高）返回显示尺寸
- FONT_FILES：dict[str, str]，cs-ui 随包字体的「族名 → 文件」表（测量用）

设计要点：
- 字体文件一律取 cs-ui 的（`ui.font_sources()`）：本项目不携带、也不登记字体，
  渲染层用哪几个文件，这里就量哪几个文件——两处清单同源，不会漂移。
- 文本测量用**原生 OpenType 整形**（`utils/font_shaper`，零第三方依赖）：按字体
  文件的 cmap / hmtx / GSUB / GPOS 把字形算出来，advance 与渲染层（Skia 走
  FreeType+HarfBuzz）逐位一致，光标像素坐标因此与 TextSpan 贴合。
  不用 Pillow `getlength`：它会截断字形 advance（575/1000×16=9.2 截成 9.0），
  数字每字偏差 0.2px，多字累积导致光标与文字重叠。
- Flet letter_spacing 补偿：Flet 渲染时每个字形 advance 都加 0.25px（含末字形）。
  整形返回的是字体原始 advance，需按字形数补偿 _FLET_DEFAULT_LETTER_SPACING，
  否则光标偏移随字符数线性累积（10 位数字累积 2.5px）。渲染层未显式设置 letter_spacing，
  真机实测（flet 1.2）不设与显式 0.25 的渲染宽度逐位相同，即 Flutter 端默认就落到
  0.25，故测量端统一按 0.25/字形补偿。
- CJK 回退：请求字体不含 CJK 字形时按 CJK 边界切分，CJK 片段用 cs-ui 等宽回退链
  首位的随包中文字体（阿里巴巴普惠体 Regular / Bold）整形得到真实 advance（汉字
  0.984em），与 Skia 按 `fontFamilyFallback` 回退渲染的宽度一致（等宽族 JetBrains
  Mono 不含 CJK，走这条分支；正文族自带 CJK，直接整形）。回退字体不可用时退回
  1em/字 的保守估算。
- 单字符宽度缓存（_char_width_cache）：行内 X 偏移逐字符累加时高频调用，缓存后
  首次测量外均为 O(1) 查表。
- 图片尺寸按 src 缓存，避免重复 IO / 网络请求；读取本身走原生头部解析
  （`utils/image_size`，只读开头几十字节，不解码整帧）。

从 styles.py 拆出：原 styles.py 混合了主题颜色、排版样式、文本测量、图片尺寸
四个职责，此处将后两者（测量相关）独立到 utils/text_layout.py。
"""

import logging
import os
import re
from collections import OrderedDict

import ui

from cs_markdown_editor.image_size_syntax import (
    ImageSizeSpec,
    compute_image_display_size,
)
from cs_markdown_editor.styles import FONT_MAIN, FONT_MONO
from cs_markdown_editor.utils.font_shaper import OpenTypeFont, clear_shape_caches, load_font
from cs_markdown_editor.utils.image_size import read_image_size

log = logging.getLogger(__name__)

# 字体族 → 字体文件：**唯一来源是 cs-ui**（随包分发，已存在才列出）。
# 渲染侧登记的表与测量侧这张表因此永远指向同一批文件。
FONT_FILES: dict[str, str] = dict(ui.font_sources())
_missing_fonts = [f for f in (FONT_MAIN, FONT_MONO) if f not in FONT_FILES]
if _missing_fonts:
    # 打包漏带字体时不拦启动（界面仍能起），但必须留痕：否则表现为"光标全错、
    # 命中全偏"，无从定位。
    log.warning("cs-ui 随包字体缺失，文本测量将退化为 0 宽：%s", _missing_fonts)

# CJK 与全角字符范围：主字体（如 Consolas）不含这些字形时需回退到主中文字体
_CJK_RE = re.compile(
    r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\ufeff\uff00-\uffef]"
)

# 渲染层每个字形（含末字形）的 advance 都加 0.25px，故整形得到的原始 advance
# 需按字形数补偿，否则光标偏移随字符数线性累积（10 位数字累积 2.5px 偏差）。
# 渲染层（styles.segment_style / prefix_style / rendered_line._line_style 等）均未
# 显式设置 letter_spacing；真机实测（flet 1.2）不设与显式 0.25 的渲染宽度逐位相同，
# 即 Flutter 端默认就落到 0.25，故测量端按 0.25/字形补偿即可对齐。
_FLET_DEFAULT_LETTER_SPACING = 0.25


# ---------------------------------------------------------------------------
# 原生 OpenType 整形测量（与 Skia 渲染对齐）
# ---------------------------------------------------------------------------
# 单字符宽度缓存：(字符, 字体族, 字号) -> 像素宽度（行内逐字符累加高频调用）
# 长会话里读过多份文档后字符集合会持续累积，故同样设上界（FIFO 淘汰）。
_CHAR_WIDTH_CACHE_MAX = 32768
_char_width_cache: dict[tuple[str, str, int], float] = {}

# 多字符文本测量 LRU 缓存：(text, font_family, size) -> 测量结果
# width_cache 缓存 float；offsets_cache 缓存 tuple[float, ...]
# 两者分开存储：同一 (text, font, size) 可能被 measure_text_width 和
# measure_text_offsets 同时查询，但返回类型不同，混用会类型冲突。
# 激活行重渲染时非激活段文本不变，命中缓存跳过整形（O(1) 查表）。
# 单字符仍走 _char_width_cache（独立小缓存，命中率更高，避免被多字符 LRU 淘汰）。
_MEASURE_CACHE_MAXLEN = 4096          # 条目数上限（~3MB 内存）
_MEASURE_CACHE_MAX_TEXT_LEN = 256     # 单条文本长度上限（超长段落不缓存）
_width_cache: OrderedDict[tuple[str, str, int], float] = OrderedDict()
_offsets_cache: OrderedDict[tuple[str, str, int], tuple[float, ...]] = OrderedDict()

# 字体族 -> 该字体是否自带常用 CJK 字形（**必须逐个字体探测，不能按字体族硬编码**：
# `FONT_FILES` 的路径是可被外部替换的，判定要跟着真实文件走）
_HAS_CJK_CACHE_MAX = 256
_has_cjk_cache: dict[str, bool] = {}

# 请求字体族 -> 其缺 CJK 时实际承接中文的随包回退族（按 cs-ui 等宽回退链顺序解析）。
_CJK_FALLBACK_CACHE_MAX = 64
_cjk_fallback_cache: dict[str, str | None] = {}

# CJK 覆盖探测样本：常用汉字 + 全角标点 + 全角字母。
# 取"最常用"字，因为字体裁掉 CJK 时裁的正是这些；只要有一个查不到字形就认为该
# 字体不足以直接承担中文排版，需要回退。
_CJK_PROBE = "中文的了是国汉字"


def _width_cache_get(key: tuple[str, str, int]) -> float | None:
    val = _width_cache.get(key)
    if val is not None:
        _width_cache.move_to_end(key)
    return val


def _width_cache_put(key: tuple[str, str, int], val: float) -> None:
    _width_cache[key] = val
    if len(_width_cache) > _MEASURE_CACHE_MAXLEN:
        _width_cache.popitem(last=False)


def _offsets_cache_get(key: tuple[str, str, int]) -> tuple[float, ...] | None:
    val = _offsets_cache.get(key)
    if val is not None:
        _offsets_cache.move_to_end(key)
    return val


def _offsets_cache_put(key: tuple[str, str, int], val: tuple[float, ...]) -> None:
    _offsets_cache[key] = val
    if len(_offsets_cache) > _MEASURE_CACHE_MAXLEN:
        _offsets_cache.popitem(last=False)


def clear_text_layout_cache() -> None:
    """清空所有文本测量缓存（字体文件变更、主题切换时调用）。"""
    _char_width_cache.clear()
    _width_cache.clear()
    _offsets_cache.clear()
    _has_cjk_cache.clear()
    _cjk_fallback_cache.clear()
    clear_shape_caches()


def _get_font(font_family: str) -> OpenTypeFont | None:
    """按字体族取已解析的字体；文件缺失/损坏时返回 None（调用方退化为 0 宽）。"""
    return load_font(FONT_FILES.get(font_family))


def _font_covers_cjk(font_family: str) -> bool:
    """该字体族是否自带 CJK 字形（可独立承担中文排版，无需回退）。

    逐字查 cmap：探测样本里缺任意一个字形即视为不自足；文件不可用时返回 False，
    让调用方走回退分支（随包普惠体整形，不可用时退回 1em/字 的保守估算）。判定结果按字体族缓存。
    """
    cached = _has_cjk_cache.get(font_family)
    if cached is not None:
        return cached
    font = _get_font(font_family)
    covers = font is not None and font.has_glyphs(_CJK_PROBE)
    _has_cjk_cache[font_family] = covers
    if len(_has_cjk_cache) > _HAS_CJK_CACHE_MAX:
        _has_cjk_cache.pop(next(iter(_has_cjk_cache)))
    return covers


def _shape_width(text: str, font_family: str, size: int) -> float:
    """整形 text，返回像素 advance 总宽（含 Flet letter_spacing 补偿）。

    单位换算：整形给出的是**设计单位**（1 em = upem），像素 = 设计单位 × 字号 / upem。
    先对整数设计单位求和、最后一次除法——与 Skia 在同字号下的 advance 取值路径一致
    （HarfBuzz 用 scale = 字号 × upem，本质是同一个整数和）。

    letter_spacing 补偿按**字形数**计：Flutter TextPainter 对每个字形（含末字形）的
    advance 都加 letterSpacing；连字 'fi' 整形为 1 个字形时就只加一次，与渲染一致。
    """
    font = _get_font(font_family)
    if font is None:
        return 0.0
    glyphs = font.shape(text)
    return sum(g.advance for g in glyphs) * size / font.upem + len(glyphs) * _FLET_DEFAULT_LETTER_SPACING


def _resolve_cjk_fallback(font_family: str) -> str | None:
    """请求字体缺 CJK 字形时，按 cs-ui 等宽回退链找实际承接中文的随包字体族。

    cs-ui 的等宽回退链首位是随包阿里巴巴普惠体（Regular / Bold），渲染层缺 CJK
    字形时会按这条链逐族回退；测量层用同一个族整形中文片段，advance 才与屏幕
    一致（普惠体汉字 0.984em）。链上没有可用字体时返回 None，调用方退回 1em/字
    的保守估算。结果按请求族缓存，``clear_text_layout_cache`` 一并清理。
    """
    if font_family in _cjk_fallback_cache:
        return _cjk_fallback_cache[font_family]
    chosen: str | None = None
    for family in ui.monospace_font_fallback():
        if family in FONT_FILES and _font_covers_cjk(family):
            chosen = family
            break
    _cjk_fallback_cache[font_family] = chosen
    if len(_cjk_fallback_cache) > _CJK_FALLBACK_CACHE_MAX:
        _cjk_fallback_cache.pop(next(iter(_cjk_fallback_cache)))
    return chosen


def _cjk_run_width(text: str, size: int, fallback_family: str | None) -> float:
    """CJK/全角片段宽度：有随包回退字体就按真实字形整形，否则按 1em/字 估算。"""
    if fallback_family is not None:
        return _shape_width(text, fallback_family, size)
    step = size + _FLET_DEFAULT_LETTER_SPACING
    return step * len(text)


def _cjk_run_offsets(
    text: str, size: int, fallback_family: str | None = None
) -> list[float]:
    """CJK/全角片段的逐字偏移。

    回退分支只在**请求字体没有 CJK 字形**时走（等宽族 JetBrains Mono 就是这种）。
    渲染层按 cs-ui 等宽回退链把中文交给随包普惠体（Regular / Bold）；这里同样用
    该字体整形，保留其真实 advance（汉字 0.984em）与字距补偿。回退字体不可用时
    退回系统中文屏显字体常见的 1em/字 估算。
    """
    if fallback_family is not None:
        return _cluster_offsets(text, fallback_family, size)
    step = size + _FLET_DEFAULT_LETTER_SPACING
    return [i * step for i in range(len(text) + 1)]


def _measure_uncached(text: str, font_family: str, size: int) -> float:
    """无缓存测量：字体自带 CJK（或文本无 CJK）时直接整形；否则按 CJK 边界切分。

    CJK 回退原理：
    - 缺字现象：请求字体不含 CJK 字形时，整形只能给 .notdef（glyph id=0），其
      advance 与实际渲染宽度严重不符。
    - Skia 渲染回退：Flutter 的 TextPainter 在 FontCollection 中查找字形时，若
      主字体缺失会按 `fontFamilyFallback` 回退；cs-ui 等宽回退链首位是随包普惠体。
      CJK 字符实际由该字体渲染（汉字 advance 0.984em）。
    - 切分策略：按 _CJK_RE 边界将文本切为「非 CJK 段 + CJK 段」交替序列，
      非 CJK 段用请求字体整形（捕获拉丁字符间 kerning），CJK 段用回退链解析到的
      随包中文字体整形（见 `_resolve_cjk_fallback`）；无可用回退字体时退回 1em/字。
    - 段间 kerning 损失：CJK 与拉丁字符之间通常无 GPOS kerning 表。

    ⚠️ 触发条件是**逐字体探测 CJK 覆盖率**（`_font_covers_cjk`），不按字体族硬编码：
    正文族（阿里巴巴普惠体）自带 CJK，直接整形；等宽族（JetBrains Mono）没有 CJK
    字形，中文走回退分支。若按字体族硬编码，换字体后中文会被送去错的字面，测量与
    渲染宽度分家，光标随字符数累积偏移。
    保留该分支是为了兜住"字体文件缺失 / 外部替换成不含 CJK 的等宽字体"这类退化情形。
    """
    if not _CJK_RE.search(text) or _font_covers_cjk(font_family):
        return _shape_width(text, font_family, size)
    fallback_family = _resolve_cjk_fallback(font_family)
    total = 0.0
    pos = 0
    for m in _CJK_RE.finditer(text):
        if m.start() > pos:
            # 非 CJK 段：用请求字体整形（保留拉丁字符间 kerning）
            total += _shape_width(text[pos:m.start()], font_family, size)
        # CJK 段：用渲染层回退到的随包中文字体整形
        total += _cjk_run_width(m.group(), size, fallback_family)
        pos = m.end()
    if pos < len(text):
        # 尾部非 CJK 段
        total += _shape_width(text[pos:], font_family, size)
    return total


def measure_text_width(text: str, font_family: str, size: int) -> float:
    """测量文本在指定字体/字号下的像素宽度（与 Skia 渲染一致）。

    返回值为 Flet 逻辑像素宽度。测量走原生 OpenType 整形（`utils/font_shaper`），
    与 Flutter/Skia 同源（同一份字体文件的 cmap/hmtx/GSUB/GPOS），
    保证光标定位与渲染层 TextSpan 像素级对齐。

    缓存策略：
    - 单字符：_char_width_cache（独立小缓存，逐字符累加高频场景命中率高）
    - 多字符（≤256 字符）：LRU 缓存（激活行重渲染时非激活段文本不变，O(1) 查表）
    - 超长文本（>256 字符）：不缓存（避免单条占用过大内存；代码块走原生渲染
      独立路径，不经过此函数）
    需要逐字符光标偏移时优先用 measure_text_offsets（cluster 级，含 kerning）。
    """
    if not text:
        return 0.0
    if len(text) == 1:
        key = (text, font_family, size)
        cached = _char_width_cache.get(key)
        if cached is not None:
            return cached
        width = _measure_uncached(text, font_family, size)
        _char_width_cache[key] = width
        if len(_char_width_cache) > _CHAR_WIDTH_CACHE_MAX:
            _char_width_cache.pop(next(iter(_char_width_cache)))
        return width
    # 多字符：LRU 缓存（文本长度上限 _MEASURE_CACHE_MAX_TEXT_LEN）
    if len(text) <= _MEASURE_CACHE_MAX_TEXT_LEN:
        key = (text, font_family, size)
        cached = _width_cache_get(key)
        if cached is not None:
            return cached
        width = _measure_uncached(text, font_family, size)
        _width_cache_put(key, width)
        return width
    return _measure_uncached(text, font_family, size)


def measure_text_offsets(text: str, font_family: str, size: int) -> list[float]:
    """整形 text 返回逐字符光标 X 偏移（len(text)+1 个，与 Skia 渲染像素级一致）。

    - offsets[i] = 光标在字符偏移 i 处的 X（相对文本起点，含 kerning/连字）。
    - 为什么不能用「逐字符 measure_text_width 累加」：后者对每个字符单独整形，
      丢失字符间 GPOS kerning（如 "AV" 有 -1.12px 调整，逐字符累加会偏）。
      这里整段一次整形，完整捕获所有 kerning/连字位置调整。
    - cluster 概念：整形后每个字形记录 cluster = 该字形覆盖的**起始字符下标**。
      1 字符 → 1 字形时 cluster 即字符索引；连字（"fi"→ﬁ）多字符 → 1 字形时
      cluster = 起始字符索引。
    - 零宽：默认忽略字符（零宽连接符 / 变体选择符）advance 记 0，与渲染层一致。
    - 连字光标吸附：'fi' 整形为 1 字形（cluster=0）时，char_off=0/1 都映射到
      glyph_cum[0]=0，char_off=2 映射到 glyph_cum[1]。光标在 'fi' 中间无法停留
      （标准行为：连字内部不可插入光标，左右键跳过整个连字）。
    - RTL 假设簇单调递增：本编辑器以 LTR/CJK 为主，未处理 RTL 复杂情况。
    """
    if not text:
        return [0.0]
    if len(text) == 1:
        # 单字符：直接查宽度缓存，offsets = [0, width]
        return [0.0, measure_text_width(text, font_family, size)]
    # 多字符：LRU 缓存（缓存 tuple 不可变，返回 list 副本防外部篡改）
    if len(text) <= _MEASURE_CACHE_MAX_TEXT_LEN:
        key = (text, font_family, size)
        cached = _offsets_cache_get(key)
        if cached is not None:
            return list(cached)
        offsets_tuple = tuple(_compute_offsets(text, font_family, size))
        _offsets_cache_put(key, offsets_tuple)
        return list(offsets_tuple)
    return _compute_offsets(text, font_family, size)


def _compute_offsets(text: str, font_family: str, size: int) -> list[float]:
    """多字符 offsets 计算内部函数（CJK 回退切分 + _cluster_offsets 拼接）。

    被 measure_text_offsets 调用，独立出来便于 LRU 缓存包裹。
    """
    # CJK 回退：字体自带 CJK 字形（或文本无 CJK）时直接整形；否则按 CJK 边界切分，
    # CJK 片段用 cs-ui 等宽回退链首位的随包中文字体整形（与 _measure_uncached 同一判据）。
    if not _CJK_RE.search(text) or _font_covers_cjk(font_family):
        return _cluster_offsets(text, font_family, size)
    # 混合 CJK：逐段计算后按段拼接偏移（CJK 段按随包中文字体，非 CJK 段用原字体整形）
    # 各段独立计算，段间累计 acc 拼接，与 Skia 按 fallback 链分段回退一致
    fallback_family = _resolve_cjk_fallback(font_family)
    offsets: list[float] = [0.0]
    acc = 0.0  # 段间累计 X 偏移
    pos = 0
    for m in _CJK_RE.finditer(text):
        if m.start() > pos:
            # 非 CJK 段：原字体整形，偏移叠加到 acc 上
            sub = text[pos:m.start()]
            sub_off = _cluster_offsets(sub, font_family, size)
            for o in sub_off[1:]:  # 跳过 sub_off[0]=0（已含在 acc 中）
                offsets.append(acc + o)
            acc += sub_off[-1]
        # CJK 段：用渲染层回退到的随包中文字体整形
        sub = m.group()
        sub_off = _cjk_run_offsets(sub, size, fallback_family)
        for o in sub_off[1:]:
            offsets.append(acc + o)
        acc += sub_off[-1]
        pos = m.end()
    if pos < len(text):
        # 尾部非 CJK 段
        sub = text[pos:]
        sub_off = _cluster_offsets(sub, font_family, size)
        for o in sub_off[1:]:
            offsets.append(acc + o)
        acc += sub_off[-1]
    return offsets


def _cluster_offsets(text: str, font_family: str, size: int) -> list[float]:
    """整形单段文本，返回 cluster 级光标偏移（不含 CJK 回退切分）。

    cluster 二分查找：
    - clusters[j] = 字形 j 覆盖的起始字符下标（整形保证 LTR 下单调非递减）。
    - glyph_cum[i] = 第 i 个字形前的累计 advance（含 letter_spacing 补偿）；
      glyph_cum[0]=0，glyph_cum[-1]=文本总宽（与 `_shape_width` 同一整数和，末位一致）。
    - 对字符偏移 i，找「首个 cluster >= i 的字形位置 lo」，光标 X = glyph_cum[lo]。
      原理：cluster[j] >= i 表示字形 j 的覆盖范围起点在 i 处或之后，即它是光标在 i
      处遇到的第一个字形，光标应位于它之前。
    - 边界：i=0 → lo=0（文本起点）；i=len(text) → lo=len(clusters)（文本末尾）；
      连字内部（'fi' clusters=[0]，i=1）→ lo=len → 光标落在连字末尾（中间不可停留）。
    """
    font = _get_font(font_family)
    if font is None:
        return [0.0] * (len(text) + 1)
    glyphs = font.shape(text)
    scale = size / font.upem
    letter_spacing = _FLET_DEFAULT_LETTER_SPACING
    # 累计 advance（设计单位整数）+ 字距，最后统一换算成像素
    glyph_cum = [0]
    acc = 0
    for g in glyphs:
        acc += g.advance
        glyph_cum.append(acc)
    clusters = [g.cluster for g in glyphs]
    n = len(text)
    offsets = [0.0] * (n + 1)
    # clusters 单调非递减 → 「首个 cluster >= char_off」的下标随 char_off 单调右移，
    # 一次线性扫描即可（等价于对每个 char_off 做 bisect_left，但省掉 O(n log n) 次比较）
    lo = 0
    last = len(clusters)
    for char_off in range(n + 1):
        while lo < last and clusters[lo] < char_off:
            lo += 1
        offsets[char_off] = glyph_cum[lo] * scale + lo * letter_spacing
    return offsets


# ---------------------------------------------------------------------------
# 图片尺寸读取与缩放
# ---------------------------------------------------------------------------
_IMG_MAX = 500  # 图片最大边长（像素）
_IMG_SIZE_CACHE_MAX = 512  # 多文档滚动时图片 URL 会持续累积
_img_size_cache: dict[str, tuple[int, int] | None] = {}


def resolve_image_src(url: str, file_path: str | None) -> str:
    """将相对路径基于文档所在目录解析为绝对路径。

    解决粘贴图片 ![](assets/xxx.png) 无法显示的问题：相对路径默认基于 cwd
    解析，而程序 cwd 不是文档所在目录，ft.Image 找不到文件。

    解析规则：
    - URL（http/https）/ data URI / file:// → 原样返回
    - 绝对路径 → 原样返回
    - 相对路径 → 基于 file_path 所在目录拼接为绝对路径
    - file_path 为 None（未保存文档）→ 原样返回（没有基准目录可解析）
    """
    if not url:
        return url
    if url.startswith(("http://", "https://", "data:", "file://")):
        return url
    if os.path.isabs(url):
        return url
    if not file_path:
        return url
    doc_dir = os.path.dirname(os.path.abspath(file_path))
    return os.path.normpath(os.path.join(doc_dir, url))


def _read_image_size(src: str) -> tuple[int, int] | None:
    """读取图片真实 (width, height)；本地路径 / URL 都支持，失败返回 None。

    走 `utils/image_size` 的原生头部解析（零第三方依赖）：只读文件开头几十字节，
    不解码整帧，远程大图也不必整张下载。
    """
    return read_image_size(src)


def _cached_image_size(src: str) -> tuple[int, int] | None:
    """读取并缓存图片原始 (width, height)；缓存有上界（多文档滚动 URL 会累积）。"""
    if src not in _img_size_cache:
        _img_size_cache[src] = _read_image_size(src)
        if len(_img_size_cache) > _IMG_SIZE_CACHE_MAX:
            _img_size_cache.pop(next(iter(_img_size_cache)))
    return _img_size_cache[src]


def image_fit_size(src: str, max_size: int = _IMG_MAX) -> tuple[int | None, int | None]:
    """返回图片在 UI 中应使用的 (width, height)。

    大图等比例缩放到最大边 = max_size；小图保持原尺寸；读取失败返回 (None, None)。
    """
    return compute_image_display_size(_cached_image_size(src), None, max_size=max_size)


def image_display_size(
    src: str,
    width: int = 0,
    height: int = 0,
    max_size: int = _IMG_MAX,
) -> tuple[int | None, int | None]:
    """按图片大小扩展语法（指定宽 / 高，0 = 未指定）返回显示 (width, height)。

    - 都未指定：等价于 ``image_fit_size``（大图缩放到 max_size，小图原尺寸）；
    - 只指定一边：按原图宽高比推算另一边（读取失败时另一边返回 None）；
    - 两边都指定：以指定宽高为显示范围按原图比例等比缩放（刚好装入、不留空白区域）。
    """
    spec = ImageSizeSpec(
        width=width if width and width > 0 else None,
        height=height if height and height > 0 else None,
    )
    return compute_image_display_size(_cached_image_size(src), spec, max_size=max_size)
