"""原生 OpenType 文本整形（零第三方依赖，替代 uharfbuzz）。

为什么自己解析字体
------------------
光标 X 必须与渲染层（Flutter/Skia）画出来的文字像素级贴合，而文字宽度 = 字形
advance 之和。advance 来自字体文件本身，所以只要**按同一份字体文件、同一套规则**
把字形算出来，测量端与渲染端就必然一致——不需要引入 HarfBuzz 绑定。

本模块解析的表
--------------
===============  ==========================================================
表                作用
===============  ==========================================================
``cmap``          码点 → 字形号（format 4 / 12）
``hmtx``          字形 advance（设计单位）
``GDEF``          字形类别（只取「组合符号」，供 IgnoreMarks 过滤）
``GSUB``          ``ccmp`` / ``locl`` / ``liga`` / ``calt`` / ``clig`` / ``rlig``
``GPOS``          ``kern``（PairPos 格式 1 / 2）
===============  ==========================================================

为什么是这几张表：它们是**会改变 advance** 的全部来源。``mark`` / ``mkmk`` /
``curs`` 只挪动墨迹位置，不动 advance；``dist`` / ``palt`` 等在本项目字体里未被
默认启用。实测（一次性探针 `.workbuddy/probe/hb_scan.py`，ASCII 全二元组 9216 条
+ 全三元组 76 万条）：

- JetBrains Mono：字形数与 advance **零偏离** nominal（等宽 0.6em 恒成立）；
- 阿里巴巴普惠体 Regular/Bold：advance 偏离来自 ``kern``（PairPos）与 ``calt``
  （中英混排处换字形），字形合并来自 ``liga``（ff / fi / fl / ffi）。

可查可复算
----------
- **入库守护**：`tests/test_font_shaper.py` 只用标准库与随包字体，断言表解析 /
  liga / calt / kern / 零宽 / cluster / 缓存，任何环境都能重跑。
- **一次性对拍**：`.workbuddy/probe/shaper_vs_harfbuzz.py`（4 万+ 条语料，含真实
  文档全文；退出码 0/1）不在版本控制内，且需自行 ``pip install uharfbuzz``——
  它是**验证工具，不是项目依赖**，产品代码与测试都不 import 它。
- **自述**：未实现的查找表类型记录在 :attr:`OpenTypeFont.unsupported`，
  :meth:`OpenTypeFont.describe` 一次给出「这份字体量得准不准」。

单位约定
--------
advance 一律是**字体设计单位**（1 em = ``upem``）。像素宽度由调用方换算：
``设计单位 × 字号 / upem``——整数字段全程不落地浮点，最后一次除法，与 HarfBuzz
``scale = 字号 × upem`` 的取值路径逐位一致。

快速上手
--------
>>> font = load_font(path)            # 解析一次，按路径缓存
>>> font.shape("AV")                  # [Glyph(gid, cluster, advance), ...]
>>> font.has_glyphs("中文")           # CJK 覆盖探测（text_layout 用它决定回退）
>>> font.describe()                   # 能力自述：启用的特性 / 跳过的查找表
"""

from __future__ import annotations

import logging
import os
import struct
from typing import NamedTuple

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 能力边界（对外可查：describe() 会原样报告）
# ---------------------------------------------------------------------------

#: 启用的 GSUB 特性：连字、组合、上下文替换——都可能换掉字形进而改变 advance。
GSUB_FEATURES: tuple[str, ...] = ("ccmp", "locl", "liga", "calt", "clig", "rlig")
#: 启用的 GPOS 特性：字偶间距。
GPOS_FEATURES: tuple[str, ...] = ("kern",)
#: 本模块能执行的查找表类型（其余记录进 unsupported 后跳过）。
SUPPORTED_GSUB_LOOKUPS: tuple[int, ...] = (1, 4, 6, 7)  # 单字 / 连字 / 链式上下文 / 扩展
SUPPORTED_GPOS_LOOKUPS: tuple[int, ...] = (1, 2, 9)  # 单字调整 / 字偶调整 / 扩展

_LOOKUP_FLAG_IGNORE_MARKS = 0x0008
_VALUE_X_ADVANCE = 0x0004
_GDEF_CLASS_MARK = 3

# ---------------------------------------------------------------------------
# 容量上界（模块级缓存一律有界，FIFO 淘汰）
# ---------------------------------------------------------------------------
_FONT_CACHE_MAX = 16
_SHAPE_CACHE_MAX = 2048
_PAIR_MEMO_MAX = 16384
_MISS = object()  # memo 未命中哨兵（None 是合法结果：不适用）

#: Unicode「默认忽略字符」：渲染层画成 0 宽（零宽连接符、变体选择符、方向控制符…）。
#: 与 HarfBuzz 的默认忽略集合一致；测量端不同步的话，光标会在 emoji 序列后漂移。
_DEFAULT_IGNORABLE_RANGES: tuple[tuple[int, int], ...] = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x061C, 0x061C),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180E),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x2065),
    (0x2066, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)
_DEFAULT_IGNORABLE: frozenset[int] = frozenset(
    cp for first, last in _DEFAULT_IGNORABLE_RANGES for cp in range(first, last + 1)
)
#: 同一集合的字符形式：整形时用它做一次 C 级 `isdisjoint` 快速否决（绝大多数文本没有）
_DEFAULT_IGNORABLE_CHARS: frozenset[str] = frozenset(chr(cp) for cp in _DEFAULT_IGNORABLE)

_fonts: dict[str, OpenTypeFont | None] = {}


class Glyph(NamedTuple):
    """整形后的一个字形。

    - ``gid``：字形号（0 = .notdef，字体缺字时）
    - ``cluster``：该字形覆盖的**首个字符下标**（连字覆盖多个字符时取第一个）
    - ``advance``：advance 宽度，字体设计单位（已含 kerning 调整）
    """

    gid: int
    cluster: int
    advance: int


class _ParseError(Exception):
    """字体表结构不合法（越界 / 未知格式）。"""


# ---------------------------------------------------------------------------
# 二进制读取（全部大端；越界统一抛 _ParseError，由调用方决定降级）
# ---------------------------------------------------------------------------
def _u16(data: bytes, off: int) -> int:
    try:
        return struct.unpack_from(">H", data, off)[0]
    except struct.error as exc:  # 越界
        raise _ParseError(f"u16 @{off}") from exc


def _i16(data: bytes, off: int) -> int:
    try:
        return struct.unpack_from(">h", data, off)[0]
    except struct.error as exc:
        raise _ParseError(f"i16 @{off}") from exc


def _u32(data: bytes, off: int) -> int:
    try:
        return struct.unpack_from(">I", data, off)[0]
    except struct.error as exc:
        raise _ParseError(f"u32 @{off}") from exc


def _tag(data: bytes, off: int) -> str:
    try:
        return data[off : off + 4].decode("latin-1")
    except Exception as exc:  # 任何解码/越界都按表损坏处理
        raise _ParseError(f"tag @{off}") from exc


def _table_directory(data: bytes) -> dict[str, tuple[int, int]]:
    """读表目录：表标签 → (偏移, 长度)。"""
    count = _u16(data, 4)
    tables: dict[str, tuple[int, int]] = {}
    for i in range(count):
        base = 12 + i * 16
        tag = _tag(data, base)
        try:
            offset, length = struct.unpack_from(">II", data, base + 8)
        except struct.error as exc:
            raise _ParseError("表目录越界") from exc
        tables[tag] = (offset, length)
    return tables


# ---------------------------------------------------------------------------
# cmap / hmtx / GDEF
# ---------------------------------------------------------------------------
def _parse_cmap(data: bytes, base: int) -> dict[int, int]:
    """解析 cmap，返回「码点 → 字形号」。优先 format 12（支持 BMP 外），其次 format 4。"""
    count = _u16(data, base + 2)
    best_off = -1
    best_rank = (9, 9)
    for i in range(count):
        pid, _eid, sub_off = struct.unpack_from(">HHI", data, base + 4 + i * 8)
        off = base + sub_off
        fmt = _u16(data, off)
        if fmt not in (4, 12):
            continue
        rank = (0 if fmt == 12 else 1, 0 if pid == 3 else 1)
        if rank < best_rank:
            best_rank, best_off = rank, off
    if best_off < 0:
        raise _ParseError("cmap 无 format 4/12 子表")
    if _u16(data, best_off) == 12:
        return _parse_cmap12(data, best_off)
    return _parse_cmap4(data, best_off)


def _parse_cmap4(data: bytes, off: int) -> dict[int, int]:
    seg_count = _u16(data, off + 6) // 2
    end_base = off + 14
    start_base = end_base + seg_count * 2 + 2
    delta_base = start_base + seg_count * 2
    range_base = delta_base + seg_count * 2
    mapping: dict[int, int] = {}
    for i in range(seg_count):
        end = _u16(data, end_base + i * 2)
        start = _u16(data, start_base + i * 2)
        delta = _i16(data, delta_base + i * 2)
        range_off = _u16(data, range_base + i * 2)
        if start > end:
            continue
        for cp in range(start, end + 1):
            if range_off == 0:
                gid = (cp + delta) & 0xFFFF
            else:
                addr = range_base + i * 2 + range_off + (cp - start) * 2
                gid = _u16(data, addr)
                if gid:
                    gid = (gid + delta) & 0xFFFF
            if gid:
                mapping[cp] = gid
    return mapping


def _parse_cmap12(data: bytes, off: int) -> dict[int, int]:
    group_count = _u32(data, off + 12)
    mapping: dict[int, int] = {}
    for i in range(group_count):
        start, end, start_gid = struct.unpack_from(">III", data, off + 16 + i * 12)
        if end < start or end - start > 0x10FFFF:  # 明显损坏的分组：跳过而不是爆内存
            continue
        for k, cp in enumerate(range(start, end + 1)):
            mapping[cp] = start_gid + k
    return mapping


def _parse_advances(data: bytes, tables: dict[str, tuple[int, int]], num_glyphs: int) -> list[int]:
    """读 hmtx：每个字形的 advance（设计单位）。未列出的字形沿用最后一个值。"""
    hhea_off, _ = tables["hhea"]
    hmtx_off, _ = tables["hmtx"]
    num_metrics = _u16(data, hhea_off + 34)
    if num_metrics == 0:
        raise _ParseError("hhea.numberOfHMetrics = 0")
    advances = [0] * max(num_glyphs, num_metrics)
    for i in range(num_metrics):
        advances[i] = _u16(data, hmtx_off + i * 4)
    last = advances[num_metrics - 1]
    for i in range(num_metrics, len(advances)):
        advances[i] = last
    return advances


def _parse_class_def(data: bytes, off: int) -> dict[int, int]:
    """ClassDef：字形 → 类别值（format 1 数组 / format 2 区间）。"""
    fmt = _u16(data, off)
    classes: dict[int, int] = {}
    if fmt == 1:
        start = _u16(data, off + 2)
        count = _u16(data, off + 4)
        for i in range(count):
            classes[start + i] = _u16(data, off + 6 + i * 2)
    elif fmt == 2:
        count = _u16(data, off + 2)
        for i in range(count):
            first, last, cls = struct.unpack_from(">HHH", data, off + 4 + i * 6)
            for gid in range(first, last + 1):
                classes[gid] = cls
    return classes


def _parse_coverage(data: bytes, off: int) -> dict[int, int]:
    """Coverage：字形 → 覆盖序号（format 1 列表 / format 2 区间）。"""
    fmt = _u16(data, off)
    covered: dict[int, int] = {}
    if fmt == 1:
        count = _u16(data, off + 2)
        for i in range(count):
            covered[_u16(data, off + 4 + i * 2)] = i
    elif fmt == 2:
        count = _u16(data, off + 2)
        for i in range(count):
            first, last, start_index = struct.unpack_from(">HHH", data, off + 4 + i * 6)
            for k, gid in enumerate(range(first, last + 1)):
                covered[gid] = start_index + k
    return covered


def _parse_marks(data: bytes, tables: dict[str, tuple[int, int]]) -> frozenset[int]:
    """GDEF GlyphClassDef 里类别 = 3 的字形（组合符号），供 IgnoreMarks 过滤用。"""
    if "GDEF" not in tables:
        return frozenset()
    gdef_off, _ = tables["GDEF"]
    class_def_off = _u16(data, gdef_off + 4)
    if not class_def_off:
        return frozenset()
    classes = _parse_class_def(data, gdef_off + class_def_off)
    return frozenset(gid for gid, cls in classes.items() if cls == _GDEF_CLASS_MARK)


# ---------------------------------------------------------------------------
# GSUB / GPOS 公共骨架：脚本 → 特性 → 查找表
# ---------------------------------------------------------------------------
def _select_lookups(
    data: bytes,
    base: int,
    script: str,
    wanted: tuple[str, ...],
) -> tuple[int, ...]:
    """按脚本取默认 LangSys，收集 ``wanted`` 特性引用的查找表序号（升序、去重）。

    找不到该脚本时退回 ``DFLT``，再退回第一份脚本记录——与 HarfBuzz 的回退顺序一致。
    """
    script_list = base + _u16(data, base + 4)
    feature_list = base + _u16(data, base + 6)
    lookup_list = base + _u16(data, base + 8)

    script_count = _u16(data, script_list)
    records: dict[str, int] = {}
    for i in range(script_count):
        records[_tag(data, script_list + 2 + i * 6)] = _u16(data, script_list + 6 + i * 6)
    script_off = records.get(script) or records.get("DFLT")
    if script_off is None and records:
        script_off = next(iter(records.values()))
    if script_off is None:
        return ()

    script_table = script_list + script_off
    lang_sys_off = _u16(data, script_table)
    if not lang_sys_off and _u16(data, script_table + 2):
        lang_sys_off = _u16(data, script_table + 8)  # 无默认 LangSys：取第一个（tag 4 + 偏移 2）
    if not lang_sys_off:
        return ()
    lang_sys = script_table + lang_sys_off
    feature_indices: list[int] = []
    required = _u16(data, lang_sys + 2)
    if required != 0xFFFF:
        feature_indices.append(required)
    count = _u16(data, lang_sys + 4)
    feature_indices.extend(_u16(data, lang_sys + 6 + i * 2) for i in range(count))

    feature_count = _u16(data, feature_list)
    lookups: set[int] = set()
    for index in feature_indices:
        if index >= feature_count:
            continue
        rec = feature_list + 2 + index * 6
        if _tag(data, rec) not in wanted:
            continue
        feature = feature_list + _u16(data, rec + 4)
        lookup_count = _u16(data, feature + 2)
        lookups.update(_u16(data, feature + 4 + i * 2) for i in range(lookup_count))
    if not lookups:
        return ()
    # 查找表必须按序号升序执行（HarfBuzz 同样按序号排序后逐个应用）
    total = _u16(data, lookup_list)
    return tuple(sorted(i for i in lookups if i < total))


def _read_lookup(data: bytes, lookup_list: int, index: int) -> tuple[int, int, tuple[int, ...]]:
    """读查找表头：返回 (类型, 标志, 子表绝对偏移元组)。

    子表偏移相对**查找表表头**（不是整张 GSUB/GPOS 表），这是最容易踩错的一处。
    """
    lookup = lookup_list + _u16(data, lookup_list + 2 + index * 2)
    lookup_type = _u16(data, lookup)
    flag = _u16(data, lookup + 2)
    count = _u16(data, lookup + 4)
    subtables = tuple(lookup + _u16(data, lookup + 6 + i * 2) for i in range(count))
    return lookup_type, flag, subtables


def _resolve_subtable(data: bytes, lookup_type: int, off: int, ext_type: int) -> tuple[int, int]:
    """返回 (子表绝对偏移, 真实查找表类型)；扩展查找表（type 7 / 9）先解一层包装。"""
    if lookup_type != ext_type:
        return off, lookup_type
    return off + _u32(data, off + 4), _u16(data, off + 2)


def _x_advance(data: bytes, off: int, value_format: int) -> int:
    """ValueRecord 里的 XAdvance（没有该字段返回 0）。"""
    if not value_format & _VALUE_X_ADVANCE:
        return 0
    skip = 0
    if value_format & 0x0001:
        skip += 2
    if value_format & 0x0002:
        skip += 2
    return _i16(data, off + skip)


def _value_size(value_format: int) -> int:
    """ValueRecord 字节长度 = 字段个数 × 2。"""
    return bin(value_format & 0xFF).count("1") * 2


# ---------------------------------------------------------------------------
# GSUB：单字替换 / 连字 / 链式上下文
# ---------------------------------------------------------------------------
class _SingleSubst(NamedTuple):
    mapping: dict[int, int]


class _LigatureRule(NamedTuple):
    components: tuple[int, ...]  # 首字形之后的组件
    glyph: int  # 合成后的字形


class _LigatureSubst(NamedTuple):
    #: 首字形 → 候选连字规则（组件多的排前面，优先匹配最长）
    rules: dict[int, tuple[_LigatureRule, ...]]


class _GlyphSet:
    """字形集合：精确成员，或「除成员外全部」（class 0 的补集，避免展开成大集合）。"""

    __slots__ = ("complement", "members")

    def __init__(self, members: frozenset[int] | None, complement: bool = False) -> None:
        self.members = members
        self.complement = complement

    def __contains__(self, gid: int) -> bool:
        if self.members is None:
            return True
        return (gid in self.members) != self.complement


_EMPTY_SET = _GlyphSet(frozenset())


class _ChainRule(NamedTuple):
    """一条链式上下文规则（三种格式统一归一化到这里）。"""

    backtrack: tuple[_GlyphSet, ...]  # [0] = 紧邻输入起点之前的那个字形
    input: tuple[_GlyphSet, ...]  # input[0] 在匹配起点
    lookahead: tuple[_GlyphSet, ...]
    records: tuple[tuple[int, int], ...]  # (输入序号, 嵌套查找表序号)


class _ChainSubst(NamedTuple):
    rules: tuple[_ChainRule, ...]
    #: 输入首字形 → 规则索引；命中不了的规则留在 wildcard 里逐位置尝试
    by_first: dict[int, tuple[_ChainRule, ...]]
    wildcard: tuple[_ChainRule, ...]


def _parse_single_subst(data: bytes, off: int) -> _SingleSubst:
    fmt = _u16(data, off)
    coverage = _parse_coverage(data, off + _u16(data, off + 2))
    mapping: dict[int, int] = {}
    if fmt == 1:
        delta = _i16(data, off + 4)
        for gid in coverage:
            mapping[gid] = (gid + delta) & 0xFFFF
    elif fmt == 2:
        for gid, index in coverage.items():
            mapping[gid] = _u16(data, off + 6 + index * 2)
    return _SingleSubst(mapping)


def _parse_ligature_subst(data: bytes, off: int) -> _LigatureSubst:
    coverage = _parse_coverage(data, off + _u16(data, off + 2))
    by_index = {index: gid for gid, index in coverage.items()}
    set_count = _u16(data, off + 4)
    rules: dict[int, tuple[_LigatureRule, ...]] = {}
    for i in range(set_count):
        first_gid = by_index.get(i)
        if first_gid is None:
            continue
        lig_set = off + _u16(data, off + 6 + i * 2)
        lig_count = _u16(data, lig_set)
        parsed: list[_LigatureRule] = []
        for k in range(lig_count):
            lig = lig_set + _u16(data, lig_set + 2 + k * 2)
            glyph = _u16(data, lig)
            comp_count = _u16(data, lig + 2)
            if comp_count < 2:
                continue
            components = tuple(_u16(data, lig + 4 + j * 2) for j in range(comp_count - 1))
            parsed.append(_LigatureRule(components, glyph))
        if parsed:
            # 最长匹配优先：字体通常已按此顺序排列，这里再保证一次
            parsed.sort(key=lambda rule: len(rule.components), reverse=True)
            rules[first_gid] = tuple(parsed)
    return _LigatureSubst(rules)


def _read_subst_records(data: bytes, off: int) -> tuple[tuple[int, int], ...]:
    """链式规则的 SubstLookupRecord 列表：(输入序号, 嵌套查找表序号)。"""
    count = _u16(data, off)
    return tuple(
        (_u16(data, off + 2 + i * 4), _u16(data, off + 4 + i * 4)) for i in range(count)
    )


def _parse_chain_subst(data: bytes, off: int) -> _ChainSubst:
    """ChainContextSubst 三种格式 → 统一的 :class:`_ChainRule` 列表。

    注意：format 3 的 coverage 偏移相对**子表起点**（``off``），不是计数字段。
    """
    fmt = _u16(data, off)
    rules: list[_ChainRule] = []
    if fmt == 3:
        pos = off + 2
        backtrack = _read_glyph_sets(data, off, pos, coverage=True)
        pos += 2 + len(backtrack) * 2
        inputs = _read_glyph_sets(data, off, pos, coverage=True)
        pos += 2 + len(inputs) * 2
        lookahead = _read_glyph_sets(data, off, pos, coverage=True)
        pos += 2 + len(lookahead) * 2
        rules.append(_ChainRule(backtrack, inputs, lookahead, _read_subst_records(data, pos)))
    elif fmt == 1:
        coverage = _parse_coverage(data, off + _u16(data, off + 2))
        by_index = {index: gid for gid, index in coverage.items()}
        set_count = _u16(data, off + 4)
        for i in range(set_count):
            first_gid = by_index.get(i)
            rule_set_off = _u16(data, off + 6 + i * 2)
            if first_gid is None or not rule_set_off:
                continue
            rule_set = off + rule_set_off
            for k in range(_u16(data, rule_set)):
                # 规则表**没有 format 字段**：偏移指向 backtrackGlyphCount 本身
                rule = rule_set + _u16(data, rule_set + 2 + k * 2)
                pos = rule
                backtrack = _read_glyph_sets(data, rule, pos, coverage=False)
                pos += 2 + len(backtrack) * 2
                # 输入序列的**首字形由 coverage 决定**，表里只存后续 inputCount-1 个
                input_count = _u16(data, pos)
                pos += 2
                rest = _read_glyph_values(data, pos, max(0, input_count - 1))
                pos += max(0, input_count - 1) * 2
                inputs = (_GlyphSet(frozenset({first_gid})), *rest)
                lookahead = _read_glyph_sets(data, rule, pos, coverage=False)
                pos += 2 + len(lookahead) * 2
                rules.append(
                    _ChainRule(backtrack, inputs, lookahead, _read_subst_records(data, pos))
                )
    elif fmt == 2:
        backtrack_classes = _class_index(_parse_class_def(data, off + _u16(data, off + 4)))
        input_classes = _class_index(_parse_class_def(data, off + _u16(data, off + 6)))
        lookahead_classes = _class_index(_parse_class_def(data, off + _u16(data, off + 8)))
        set_count = _u16(data, off + 10)
        for i in range(set_count):
            set_off = _u16(data, off + 12 + i * 2)
            if not set_off:
                continue
            class_set = off + set_off
            first_class = input_classes.get(i, _EMPTY_SET)
            for k in range(_u16(data, class_set)):
                # 同上：类别规则也没有 format 字段
                rule = class_set + _u16(data, class_set + 2 + k * 2)
                pos = rule
                backtrack = _read_class_sets(data, pos, backtrack_classes)
                pos += 2 + len(backtrack) * 2
                input_count = _u16(data, pos)
                pos += 2
                rest = _read_class_values(data, pos, input_classes, max(0, input_count - 1))
                pos += max(0, input_count - 1) * 2
                inputs = (first_class, *rest)
                lookahead = _read_class_sets(data, pos, lookahead_classes)
                pos += 2 + len(lookahead) * 2
                rules.append(
                    _ChainRule(backtrack, inputs, lookahead, _read_subst_records(data, pos))
                )
    else:
        raise _ParseError(f"ChainContextSubst 未知格式 {fmt}")
    return _index_chain_rules(rules)


def _read_glyph_sets(data: bytes, base: int, pos: int, *, coverage: bool) -> tuple[_GlyphSet, ...]:
    """读一段「字形列表」或「coverage 偏移列表」，统一成 :class:`_GlyphSet`。

    ``base`` 是偏移的基准（format 3 = 子表起点；format 1 的规则里无偏移，用不到）。
    """
    count = _u16(data, pos)
    out: list[_GlyphSet] = []
    for i in range(count):
        value = _u16(data, pos + 2 + i * 2)
        if coverage:
            out.append(_GlyphSet(frozenset(_parse_coverage(data, base + value))))
        else:
            out.append(_GlyphSet(frozenset({value})))
    return tuple(out)


def _read_glyph_values(data: bytes, pos: int, count: int) -> tuple[_GlyphSet, ...]:
    """读 ``count`` 个字形号（不带计数字段），每个都当作单元素集合。"""
    return tuple(_GlyphSet(frozenset({_u16(data, pos + i * 2)})) for i in range(count))


def _class_index(classes: dict[int, int]) -> dict[int, _GlyphSet]:
    """ClassDef → 「类别值 → 字形集合」；类别 0 = 不在 ClassDef 里的全部字形（取补集）。"""
    grouped: dict[int, set[int]] = {}
    for gid, cls in classes.items():
        grouped.setdefault(cls, set()).add(gid)
    index: dict[int, _GlyphSet] = {0: _GlyphSet(frozenset(classes), complement=True)}
    for cls, members in grouped.items():
        if cls:
            index[cls] = _GlyphSet(frozenset(members))
    return index


def _read_class_sets(data: bytes, pos: int, index: dict[int, _GlyphSet]) -> tuple[_GlyphSet, ...]:
    """读一段「类别值列表」（带计数字段），映射成字形集合。"""
    return _read_class_values(data, pos + 2, index, _u16(data, pos))


def _read_class_values(
    data: bytes, pos: int, index: dict[int, _GlyphSet], count: int
) -> tuple[_GlyphSet, ...]:
    """读 ``count`` 个类别值（不带计数字段）；类别 0 用补集，避免展开成大集合。"""
    return tuple(index.get(_u16(data, pos + i * 2), _EMPTY_SET) for i in range(count))


def _index_chain_rules(rules: list[_ChainRule]) -> _ChainSubst:
    """按「输入首字形」建索引：绝大多数位置一次查表就落空，避免逐规则试匹配。"""
    by_first: dict[int, list[_ChainRule]] = {}
    wildcard: list[_ChainRule] = []
    for rule in rules:
        if not rule.input:
            continue
        first = rule.input[0]
        if first.members is None or first.complement:
            wildcard.append(rule)
            continue
        for gid in first.members:
            by_first.setdefault(gid, []).append(rule)
    return _ChainSubst(
        tuple(rules),
        {gid: tuple(found) for gid, found in by_first.items()},
        tuple(wildcard),
    )


# ---------------------------------------------------------------------------
# GPOS：单字调整 / 字偶调整
# ---------------------------------------------------------------------------
class _SinglePos(NamedTuple):
    coverage: dict[int, int]
    advances: tuple[int, ...]  # 按覆盖序号排列的 XAdvance 调整

    def adjust(self, gid: int) -> int:
        index = self.coverage.get(gid)
        if index is None:
            return 0
        return self.advances[index] if index < len(self.advances) else 0


class _PairPos(NamedTuple):
    """PairPos：返回 (首字形 XAdvance 调整, 次字形 XAdvance 调整)，不适用返回 None。"""

    coverage: dict[int, int]
    # format 1：显式字偶表；format 2：两个 ClassDef + 类别矩阵
    pairs: dict[tuple[int, int], tuple[int, int]] | None
    class1: dict[int, int] | None
    class2: dict[int, int] | None
    matrix: tuple[tuple[tuple[int, int], ...], ...] | None

    def adjust(self, left: int, right: int) -> tuple[int, int] | None:
        if left not in self.coverage:
            return None
        if self.pairs is not None:
            return self.pairs.get((left, right))
        if self.matrix is None or self.class1 is None or self.class2 is None:
            return None
        c1 = self.class1.get(left, 0)
        c2 = self.class2.get(right, 0)
        if c1 >= len(self.matrix):
            return None
        row = self.matrix[c1]
        if c2 >= len(row):
            return None
        return row[c2]


def _parse_single_pos(data: bytes, off: int) -> _SinglePos:
    fmt = _u16(data, off)
    coverage = _parse_coverage(data, off + _u16(data, off + 2))
    value_format = _u16(data, off + 4)
    size = _value_size(value_format)
    if fmt == 1:
        value = _x_advance(data, off + 6, value_format)
        advances = tuple(value for _ in coverage)
    else:
        count = _u16(data, off + 6)
        advances = tuple(_x_advance(data, off + 8 + i * size, value_format) for i in range(count))
    return _SinglePos(coverage, advances)


def _parse_pair_pos(data: bytes, off: int) -> _PairPos:
    fmt = _u16(data, off)
    coverage = _parse_coverage(data, off + _u16(data, off + 2))
    fmt1 = _u16(data, off + 4)
    fmt2 = _u16(data, off + 6)
    size1 = _value_size(fmt1)
    size2 = _value_size(fmt2)
    record_size = 2 + size1 + size2
    if fmt == 1:
        pairs: dict[tuple[int, int], tuple[int, int]] = {}
        set_count = _u16(data, off + 8)
        by_index = {index: gid for gid, index in coverage.items()}
        for i in range(set_count):
            first_gid = by_index.get(i)
            if first_gid is None:
                continue
            pair_set = off + _u16(data, off + 10 + i * 2)
            count = _u16(data, pair_set)
            for k in range(count):
                rec = pair_set + 2 + k * record_size
                second = _u16(data, rec)
                pairs[(first_gid, second)] = (
                    _x_advance(data, rec + 2, fmt1),
                    _x_advance(data, rec + 2 + size1, fmt2),
                )
        return _PairPos(coverage, pairs, None, None, None)
    if fmt == 2:
        class1 = _parse_class_def(data, off + _u16(data, off + 8))
        class2 = _parse_class_def(data, off + _u16(data, off + 10))
        class1_count = _u16(data, off + 12)
        class2_count = _u16(data, off + 14)
        base = off + 16
        rows: list[tuple[tuple[int, int], ...]] = []
        for r in range(class1_count):
            row: list[tuple[int, int]] = []
            for c in range(class2_count):
                rec = base + (r * class2_count + c) * (size1 + size2)
                row.append((_x_advance(data, rec, fmt1), _x_advance(data, rec + size1, fmt2)))
            rows.append(tuple(row))
        return _PairPos(coverage, None, class1, class2, tuple(rows))
    raise _ParseError(f"PairPos 未知格式 {fmt}")


# ---------------------------------------------------------------------------
# 查找表（归一化后：扩展表已解包，嵌套查找表按需解析）
# ---------------------------------------------------------------------------
class _SubstLookup(NamedTuple):
    index: int
    flag: int
    single: tuple[_SingleSubst, ...]
    ligature: tuple[_LigatureSubst, ...]
    chain: tuple[_ChainSubst, ...]


class _PosLookup(NamedTuple):
    index: int
    flag: int
    single: tuple[_SinglePos, ...]
    pair: tuple[_PairPos, ...]


class _LayoutParser:
    """解析一张排版表（GSUB / GPOS）的查找表；嵌套查找表按需递归解析并缓存。"""

    def __init__(
        self,
        data: bytes,
        base: int,
        script: str,
        features: tuple[str, ...],
        supported: tuple[int, ...],
        ext_type: int,
        unsupported: list[str],
    ) -> None:
        self._data = data
        self._base = base
        self._script = script
        self._features = features
        self._supported = supported
        self._ext_type = ext_type
        self._unsupported = unsupported
        self._lookup_list = base + _u16(data, base + 8)
        self._memo: dict[int, object] = {}

    def selected(self) -> tuple[int, ...]:
        return _select_lookups(self._data, self._base, self._script, self._features)

    def parse(self, index: int) -> object | None:
        """解析指定序号的查找表；不支持的类型返回 ``None`` 并留痕。"""
        if index in self._memo:
            return self._memo[index]
        self._memo[index] = None  # 防递归（链式规则理论上不会自引用）
        data = self._data
        try:
            lookup_type, flag, subtables = _read_lookup(data, self._lookup_list, index)
        except _ParseError as exc:
            self._unsupported.append(f"lookup#{index} 表头损坏：{exc}")
            return None
        if lookup_type not in self._supported:
            self._unsupported.append(f"lookup#{index} type={lookup_type}")
            return None
        singles: list[object] = []
        ligatures: list[object] = []
        chains: list[object] = []
        pairs: list[object] = []
        for sub_off in subtables:
            try:
                off, real = _resolve_subtable(data, lookup_type, sub_off, self._ext_type)
                if self._ext_type == 7:
                    if real == 1:
                        singles.append(_parse_single_subst(data, off))
                    elif real == 4:
                        ligatures.append(_parse_ligature_subst(data, off))
                    elif real == 6:
                        chains.append(_parse_chain_subst(data, off))
                    else:
                        self._unsupported.append(f"lookup#{index} type={real}")
                else:
                    if real == 1:
                        singles.append(_parse_single_pos(data, off))
                    elif real == 2:
                        pairs.append(_parse_pair_pos(data, off))
                    else:
                        self._unsupported.append(f"lookup#{index} type={real}")
            except _ParseError as exc:
                self._unsupported.append(f"lookup#{index} 子表损坏：{exc}")
        if self._ext_type == 7:
            parsed: object = _SubstLookup(index, flag, tuple(singles), tuple(ligatures), tuple(chains))
        else:
            parsed = _PosLookup(index, flag, tuple(singles), tuple(pairs))
        self._memo[index] = parsed
        return parsed


# ---------------------------------------------------------------------------
# 字体对象
# ---------------------------------------------------------------------------
class OpenTypeFont:
    """一份解析好的字体：整形 + 能力自述。

    实例除内部 memo 缓存外不可变，可跨线程共享；按路径由 :func:`load_font` 缓存。
    """

    __slots__ = (
        "_advances",
        "_chain_always",
        "_chain_triggers",
        "_cmap",
        "_gpos",
        "_gpos_relevant",
        "_gsub",
        "_gsub_relevant",
        "_ligature_firsts",
        "_marks",
        "_nested",
        "_pair_cover",
        "_pair_memo",
        "_shape_cache",
        "num_glyphs",
        "path",
        "unsupported",
        "upem",
    )

    def __init__(
        self,
        path: str,
        upem: int,
        num_glyphs: int,
        cmap: dict[int, int],
        advances: list[int],
        marks: frozenset[int],
        gsub: tuple[_SubstLookup, ...],
        gpos: tuple[_PosLookup, ...],
        nested: dict[int, _SubstLookup],
        unsupported: tuple[str, ...],
    ) -> None:
        self.path = path
        self.upem = upem
        self.num_glyphs = num_glyphs
        self._cmap = cmap
        self._advances = advances
        self._marks = marks
        self._gsub = gsub
        self._gpos = gpos
        self._nested = nested
        self._chain_triggers, self._chain_always = _build_chain_triggers(gsub)
        self._ligature_firsts = {
            lookup.index: frozenset(gid for sub in lookup.ligature for gid in sub.rules)
            for lookup in gsub
            if lookup.ligature
        }
        # 快速路径的触发集：**能触发任何规则的字形**。GSUB 的单字替换 / 连字 / 链式
        # 上下文都要求输入首字形落在某个 coverage 里，GPOS 同理；文本里一个这样的字形
        # 都没有时，整段 GSUB / GPOS 都不可能生效，直接跳过——结果与完整流程逐字相同，
        # 而等宽族（157 个 calt 查找表）与纯中文段落正是这种情形。
        gsub_relevant = set(self._chain_triggers)
        for lookup in gsub:
            for sub in lookup.single:
                gsub_relevant.update(sub.mapping)
            for sub in lookup.ligature:
                gsub_relevant.update(sub.rules)
        self._gsub_relevant = frozenset(gsub_relevant)
        self._gpos_relevant = frozenset(
            gid
            for lookup in gpos
            for sub in (*lookup.single, *lookup.pair)
            for gid in sub.coverage
        )
        self._pair_cover = {
            lookup.index: frozenset(gid for sub in lookup.pair for gid in sub.coverage)
            for lookup in gpos
            if lookup.pair
        }
        self._shape_cache: dict[str, tuple[Glyph, ...]] = {}
        self._pair_memo: dict[tuple[int, int, int], tuple[int, int] | None] = {}
        self.unsupported = unsupported

    # -- 查询 ---------------------------------------------------------------
    def glyph_id(self, codepoint: int) -> int:
        """码点 → 字形号；字体缺字返回 0（.notdef）。"""
        return self._cmap.get(codepoint, 0)

    def has_glyphs(self, text: str) -> bool:
        """``text`` 里每个字符是否都有字形（缺任意一个即 False）。"""
        return all(self._cmap.get(ord(ch), 0) for ch in text)

    def has_kerning(self) -> bool:
        return any(lookup.pair for lookup in self._gpos)

    def has_ligatures(self) -> bool:
        return any(lookup.ligature for lookup in self._gsub)

    # -- 整形 ---------------------------------------------------------------
    def shape(self, text: str) -> list[Glyph]:
        """整形 ``text``，返回字形序列（advance 为设计单位，含 kerning）。

        流程与 HarfBuzz 的横向 LTR 路径一致：码点 → 名义字形 → GSUB 替换 →
        hmtx advance → GPOS 调整 → 默认忽略字符（零宽）收尾。``cluster`` 记录
        字形覆盖的首个字符下标，连字（多字符 → 1 字形）因此只保留首字符下标。

        结果按文本记忆化（有界 FIFO）：同一段文本既量宽度又量光标偏移时会整形两次，
        命中后第二次是 O(1)。返回的是新列表，调用方可自由改动。
        """
        if not text:
            return []
        cached = self._shape_cache.get(text)
        if cached is not None:
            return list(cached)
        cmap = self._cmap
        gids = [cmap.get(ord(ch), 0) for ch in text]
        clusters = list(range(len(text)))
        # 触发集快速路径（见 __init__）：无触发字形且没有通配起点的链式规则 → 跳过 GSUB
        if self._gsub and (self._chain_always or not self._gsub_relevant.isdisjoint(gids)):
            gids, clusters = self._apply_gsub(gids, clusters)
        advances = [self._advances[gid] for gid in gids]
        if self._gpos and not self._gpos_relevant.isdisjoint(gids):
            self._apply_gpos(gids, advances)
        if not _DEFAULT_IGNORABLE_CHARS.isdisjoint(text):
            # 渲染层同样把默认忽略字符（零宽连接符 / 变体选择符等）画成 0 宽，
            # 测量端必须跟上，否则光标在 emoji 序列后逐字漂移。
            hidden = {i for i, ch in enumerate(text) if ch in _DEFAULT_IGNORABLE_CHARS}
            for i, cluster in enumerate(clusters):
                if cluster in hidden:
                    advances[i] = 0
        glyphs = tuple(Glyph(g, c, a) for g, c, a in zip(gids, clusters, advances, strict=True))
        self._shape_cache[text] = glyphs
        if len(self._shape_cache) > _SHAPE_CACHE_MAX:
            self._shape_cache.pop(next(iter(self._shape_cache)))
        return list(glyphs)

    # -- GSUB ---------------------------------------------------------------
    def _apply_gsub(self, gids: list[int], clusters: list[int]) -> tuple[list[int], list[int]]:
        """按查找表序号升序依次应用 GSUB（HarfBuzz 的应用顺序）。

        链式上下文靠「字形 → 可能触发的查找表」倒排索引先算出**每个查找表的候选位置**：
        等宽字体有上百个 calt 查找表，一次整形里绝大多数既不触发也不扫描。
        """
        lookups = self._gsub
        hits = self._chain_hits(gids)
        for pos, lookup in enumerate(lookups):
            changed = False
            for sub in lookup.single:
                mapping = sub.mapping
                if not mapping:  # 空覆盖的子表：整趟扫描只会得到原样列表
                    continue
                new_gids = [mapping.get(gid, gid) for gid in gids]
                if new_gids != gids:
                    changed = True
                    gids = new_gids
            if lookup.ligature:
                gids, clusters, matched = self._apply_ligatures(lookup, gids, clusters)
                changed = changed or matched
            positions = hits.get(pos)
            if lookup.chain and positions:
                gids, clusters, matched = self._apply_chain(lookup, gids, clusters, positions)
                changed = changed or matched
            if changed and pos + 1 < len(lookups):
                # 字形被换过：后面的链式规则可能因此被触发，重算一次候选位置
                hits = self._chain_hits(gids)
        return gids, clusters

    def _chain_hits(self, gids: list[int]) -> dict[int, list[int]]:
        """候选位置表：查找表下标 → 可能命中规则的字形下标（升序）。

        带通配起点（class 0 补集）的查找表无法索引，直接给全位置。
        """
        triggers = self._chain_triggers
        hits: dict[int, list[int]] = {pos: list(range(len(gids))) for pos in self._chain_always}
        for i, gid in enumerate(gids):
            found = triggers.get(gid)
            if found is None:
                continue
            for pos in found:
                bucket = hits.get(pos)
                if bucket is None:
                    hits[pos] = [i]
                else:
                    bucket.append(i)
        return hits

    def _apply_ligatures(
        self, lookup: _SubstLookup, gids: list[int], clusters: list[int]
    ) -> tuple[list[int], list[int], bool]:
        """连字替换：多字形合成 1 个；返回 (字形, cluster, 是否有命中)。"""
        ignore_marks = bool(lookup.flag & _LOOKUP_FLAG_IGNORE_MARKS)
        marks = self._marks
        first_glyphs = self._ligature_firsts.get(lookup.index, frozenset())
        out_gids: list[int] = []
        out_clusters: list[int] = []
        matched = False
        i = 0
        n = len(gids)
        while i < n:
            gid = gids[i]
            if gid not in first_glyphs:
                out_gids.append(gid)
                out_clusters.append(clusters[i])
                i += 1
                continue
            found = self._match_ligature(lookup.ligature, gids, i, marks, ignore_marks)
            if found is None:
                out_gids.append(gid)
                out_clusters.append(clusters[i])
                i += 1
            else:
                rule, end = found
                out_gids.append(rule)
                out_clusters.append(clusters[i])
                i = end
                matched = True
        return out_gids, out_clusters, matched

    def _match_ligature(
        self,
        subtables: tuple[_LigatureSubst, ...],
        gids: list[int],
        i: int,
        marks: frozenset[int],
        ignore_marks: bool,
    ) -> tuple[int, int] | None:
        """在位置 i 尝试连字：返回 (合成字形, 消耗后的位置) 或 None。"""
        n = len(gids)
        for sub in subtables:
            for rule in sub.rules.get(gids[i], ()):
                pos = i + 1
                ok = True
                for component in rule.components:
                    if ignore_marks:
                        while pos < n and gids[pos] in marks:
                            pos += 1
                    if pos >= n or gids[pos] != component:
                        ok = False
                        break
                    pos += 1
                if ok:
                    return rule.glyph, pos
        return None

    def _apply_chain(
        self,
        lookup: _SubstLookup,
        gids: list[int],
        clusters: list[int],
        positions: list[int],
    ) -> tuple[list[int], list[int], bool]:
        """链式上下文替换：只在候选位置上匹配前后文 → 在指定输入位应用嵌套查找表。

        ``positions`` 是倒排索引给出的候选位置（升序）；命中规则消耗了字形后，
        落在消耗范围内的候选位置直接跳过（``i_min`` 守卫）。
        """
        ignore_marks = bool(lookup.flag & _LOOKUP_FLAG_IGNORE_MARKS)
        marks = self._marks
        nested_lookups = self._nested
        subtables = lookup.chain
        matched = False
        i_min = 0
        for i in positions:
            if i < i_min or i >= len(gids):
                continue
            gid = gids[i]
            for sub in subtables:
                applied = False
                for rule in sub.by_first.get(gid) or sub.wildcard:
                    length = self._chain_input_len(rule, gids, i, marks, ignore_marks)
                    if not length:
                        continue
                    matched = True
                    applied = True
                    delta = 0
                    for seq_index, nested_index in rule.records:
                        pos = i + seq_index + delta
                        if pos < 0 or pos >= len(gids):
                            continue
                        nested = nested_lookups.get(nested_index)
                        if nested is None:
                            continue
                        delta += self._apply_nested(nested, gids, clusters, pos)
                    i_min = i + max(1, length + delta)
                    break
                if applied:
                    break
        return gids, clusters, matched

    def _chain_input_len(
        self,
        rule: _ChainRule,
        gids: list[int],
        i: int,
        marks: frozenset[int],
        ignore_marks: bool,
    ) -> int:
        """匹配输入 + 后文 + 前文；匹配成功返回消耗的输入字形数，否则 0。"""
        n = len(gids)
        if not rule.input or gids[i] not in rule.input[0]:
            return 0
        pos = i + 1
        for expected in rule.input[1:]:
            if ignore_marks:
                while pos < n and gids[pos] in marks:
                    pos += 1
            if pos >= n or gids[pos] not in expected:
                return 0
            pos += 1
        consumed = pos - i
        for expected in rule.lookahead:
            if ignore_marks:
                while pos < n and gids[pos] in marks:
                    pos += 1
            if pos >= n or gids[pos] not in expected:
                return 0
            pos += 1
        back = i - 1
        for expected in rule.backtrack:
            if ignore_marks:
                while back >= 0 and gids[back] in marks:
                    back -= 1
            if back < 0 or gids[back] not in expected:
                return 0
            back -= 1
        return consumed

    def _apply_nested(
        self, lookup: _SubstLookup, gids: list[int], clusters: list[int], pos: int
    ) -> int:
        """在 pos 处应用一个嵌套查找表；返回字形数量变化（连字合并为负数）。"""
        for sub in lookup.single:
            gid = gids[pos]
            if gid in sub.mapping:
                gids[pos] = sub.mapping[gid]
                return 0
        if lookup.ligature:
            found = self._match_ligature(lookup.ligature, gids, pos, self._marks, False)
            if found is not None:
                glyph, end = found
                gids[pos:end] = [glyph]
                clusters[pos:end] = [clusters[pos]]
                return 1 - (end - pos)
        return 0

    # -- GPOS ---------------------------------------------------------------
    def _apply_gpos(self, gids: list[int], advances: list[int]) -> None:
        for lookup in self._gpos:
            for sub in lookup.single:
                if not sub.coverage:
                    continue
                for i, gid in enumerate(gids):
                    advances[i] += sub.adjust(gid)
            if not lookup.pair:
                continue
            ignore_marks = bool(lookup.flag & _LOOKUP_FLAG_IGNORE_MARKS)
            marks = self._marks
            memo = self._pair_memo
            lookup_index = lookup.index
            subtables = lookup.pair
            cover = self._pair_cover.get(lookup_index, frozenset())
            n = len(gids)
            for i in range(n - 1):
                left = gids[i]
                if left not in cover:  # 首字形不在任何字偶表的 coverage：不可能有调整
                    continue
                j = i + 1
                if ignore_marks:
                    while j < n and gids[j] in marks:
                        j += 1
                    if j >= n:
                        break
                # 记忆化内联：命中即两次加法，未命中才进子表（等宽/正文的字偶集合很小）
                key = (lookup_index, left, gids[j])
                adjust = memo.get(key, _MISS)
                if adjust is _MISS:
                    adjust = self._pair_adjust(lookup_index, subtables, left, gids[j])
                if adjust is not None:
                    advances[i] += adjust[0]
                    advances[j] += adjust[1]

    def _pair_adjust(
        self,
        lookup_index: int,
        subtables: tuple[_PairPos, ...],
        left: int,
        right: int,
    ) -> tuple[int, int] | None:
        """同一查找表内按子表顺序取**第一个适用**的调整（HarfBuzz 语义）。

        结果按 (查找表, 字偶) 记忆化：字偶集合很小，命中率极高，命中后退化为查表。
        """
        result: tuple[int, int] | None = None
        for sub in subtables:
            found = sub.adjust(left, right)
            if found is not None:
                result = found
                break
        memo = self._pair_memo
        memo[(lookup_index, left, right)] = result
        if len(memo) > _PAIR_MEMO_MAX:
            memo.pop(next(iter(memo)))
        return result

    def clear_cache(self) -> None:
        """清空整形与字偶记忆化缓存（字体文件变更时调用）。"""
        self._shape_cache.clear()
        self._pair_memo.clear()

    # -- 自述 ---------------------------------------------------------------
    def describe(self) -> dict[str, object]:
        """能力自述：给开发者与 AI 智能体查「这份字体量得准不准」。"""
        return {
            "path": self.path,
            "upem": self.upem,
            "glyphs": self.num_glyphs,
            "codepoints": len(self._cmap),
            "kerning": self.has_kerning(),
            "ligatures": self.has_ligatures(),
            "contextual": any(lookup.chain for lookup in self._gsub),
            "marks": len(self._marks),
            "unsupported": list(self.unsupported),
        }


# ---------------------------------------------------------------------------
# 解析入口
# ---------------------------------------------------------------------------
def _build_chain_triggers(
    gsub: tuple[_SubstLookup, ...],
) -> tuple[dict[int, tuple[int, ...]], frozenset[int]]:
    """倒排索引：字形 → 可能以它为起点触发规则的链式查找表（按 gsub 下标）。

    带「通配起点」（class 0 补集）的查找表无法索引，单独放进 always 集合。
    """
    triggers: dict[int, set[int]] = {}
    always: set[int] = set()
    for pos, lookup in enumerate(gsub):
        for sub in lookup.chain:
            if sub.wildcard:
                always.add(pos)
            for gid in sub.by_first:
                triggers.setdefault(gid, set()).add(pos)
    return {gid: tuple(sorted(found)) for gid, found in triggers.items()}, frozenset(always)


def _collect_nested(parser: _LayoutParser, lookups: tuple[_SubstLookup, ...]) -> dict[int, _SubstLookup]:
    """收集链式规则引用到的嵌套查找表（它们不属于任何启用特性，只被上下文触发）。"""
    nested: dict[int, _SubstLookup] = {}
    pending = [
        index
        for lookup in lookups
        for sub in lookup.chain
        for rule in sub.rules
        for _seq, index in rule.records
    ]
    seen: set[int] = set()
    while pending:
        index = pending.pop()
        if index in seen:
            continue
        seen.add(index)
        parsed = parser.parse(index)
        if not isinstance(parsed, _SubstLookup):
            continue
        nested[index] = parsed
        for sub in parsed.chain:
            for rule in sub.rules:
                pending.extend(nested_index for _seq, nested_index in rule.records)
    return nested


def parse_font(path: str, script: str = "latn") -> OpenTypeFont:
    """解析字体文件（不缓存）。结构损坏时抛 :class:`ValueError`。

    ``script`` 决定取哪套脚本的特性表（``latn`` / ``hani`` / ``cyrl`` / ``grek``），
    缺失时自动退回 ``DFLT``。本项目启用的特性（liga / calt / kern…）跨脚本差异
    可忽略，故调用方用默认值即可。
    """
    with open(path, "rb") as fh:
        data = fh.read()
    try:
        tables = _table_directory(data)
    except _ParseError as exc:
        raise ValueError(f"字体文件结构非法（{exc}）：{path}") from exc
    for required in ("head", "maxp", "hhea", "hmtx", "cmap"):
        if required not in tables:
            raise ValueError(f"字体缺少 {required} 表：{path}")
    upem = _u16(data, tables["head"][0] + 18)
    num_glyphs = _u16(data, tables["maxp"][0] + 4)
    if upem == 0 or num_glyphs == 0:
        raise ValueError(f"字体 head/maxp 非法：{path}")
    try:
        cmap = _parse_cmap(data, tables["cmap"][0])
        advances = _parse_advances(data, tables, num_glyphs)
    except _ParseError as exc:
        raise ValueError(f"字体 cmap/hmtx 结构非法（{exc}）：{path}") from exc
    marks = _parse_marks(data, tables)

    unsupported: list[str] = []
    gsub: tuple[_SubstLookup, ...] = ()
    gpos: tuple[_PosLookup, ...] = ()
    nested: dict[int, _SubstLookup] = {}
    if "GSUB" in tables:
        parser = _LayoutParser(
            data, tables["GSUB"][0], script, GSUB_FEATURES, SUPPORTED_GSUB_LOOKUPS, 7, unsupported
        )
        try:
            parsed = [parser.parse(i) for i in parser.selected()]
            gsub = tuple(p for p in parsed if isinstance(p, _SubstLookup))
            nested = _collect_nested(parser, gsub)
        except _ParseError as exc:
            unsupported.append(f"GSUB 解析失败：{exc}")
    if "GPOS" in tables:
        parser = _LayoutParser(
            data, tables["GPOS"][0], script, GPOS_FEATURES, SUPPORTED_GPOS_LOOKUPS, 9, unsupported
        )
        try:
            parsed = [parser.parse(i) for i in parser.selected()]
            gpos = tuple(p for p in parsed if isinstance(p, _PosLookup))
        except _ParseError as exc:
            unsupported.append(f"GPOS 解析失败：{exc}")

    if unsupported:
        log.debug("字体 %s 有未实现的查找表：%s", path, unsupported)
    return OpenTypeFont(
        path, upem, num_glyphs, cmap, advances, marks, gsub, gpos, nested, tuple(unsupported)
    )


def load_font(path: str | None) -> OpenTypeFont | None:
    """按路径缓存的字体解析；文件缺失或损坏返回 ``None``（调用方退化为 0 宽）。"""
    if not path:
        return None
    if path in _fonts:
        return _fonts[path]
    font: OpenTypeFont | None
    if not os.path.exists(path):
        font = None
    else:
        try:
            font = parse_font(path)
        except (OSError, ValueError, _ParseError) as exc:
            log.warning("字体解析失败，文本测量退化为 0 宽：%s（%s）", path, exc)
            font = None
    _fonts[path] = font
    if len(_fonts) > _FONT_CACHE_MAX:
        _fonts.pop(next(iter(_fonts)))
    return font


def clear_font_cache() -> None:
    """清空字体解析缓存（字体文件变更时调用）。"""
    _fonts.clear()


def clear_shape_caches() -> None:
    """只清空已解析字体的整形记忆化缓存（保留解析结果，避免重复解析）。"""
    for font in _fonts.values():
        if font is not None:
            font.clear_cache()
