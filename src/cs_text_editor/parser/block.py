"""块级解析：Markdown 文本 → Document（行级 + 块类型识别 + 代码块/数学块/表格合并）。

依赖项：
- parser._engine（块级正则常量）
- parser.inline（parse_inline）
- models（BlockType / Document / Line / SegType / Segment）
- utils.table_helpers（is_table_separator）

对外接口：
- parse_markdown(text: str) -> Document：解析 Markdown 文本
- _detect_block / _make_prefix_segment / _build_line / _is_table_row

设计要点：
- 行级（Line）：按行扫描，识别块类型（标题 / 列表 / 引用 / 代码块 / 分隔线 / 段落）。
- 段级（Segment）：块级前缀与行内内容统一抽象为 Segment 列表，从而让
  "点击即编辑"对前缀与行内 span 行为一致（参考 Typora）。
- 代码块 / 数学块围栏 / 表格作为编辑单元合并，保留分隔行（对齐信息持久化）。
"""

from dataclasses import dataclass

from cs_text_editor.callout import (
    CALLOUT_KINDS,
    CalloutHeader,
    parse_callout_header,
)
from cs_text_editor.models.document import (
    BlockType,
    Document,
    Line,
    Segment,
    SegType,
    new_document,
    new_line,
    new_segment,
)
from cs_text_editor.parser._engine import (
    _RE_CODE_FENCE,
    _RE_FRONTMATTER_FENCE,
    _RE_HEADING,
    _RE_HR,
    _RE_MATH_BLOCK,
    _RE_MATH_FENCE,
    _RE_O_LIST,
    _RE_QUOTE,
    _RE_TASK,
    _RE_TOC,
    _RE_UO_LIST,
)
from cs_text_editor.parser.inline import parse_inline
from cs_text_editor.parser.options import (
    MarkdownExtensions,
    active_extensions,
)
from cs_text_editor.text_align import resolve_align_states
from cs_text_editor.utils.table_helpers import is_table_separator

# 块级文本对齐上下文的应用缓存：id(lines) → (行 uid 元组, 行 raw 元组, 开关)。
# 只存轻量签名（不持有行列表引用，避免文档关闭后泄漏），最多保留 8 个文档。
_ALIGN_APPLY_CACHE: dict[
    int, tuple[tuple[tuple[int, ...], tuple[str, ...], bool], list]
] = {}


def _detect_block(raw: str) -> tuple[BlockType, dict]:
    """识别一行的块类型，返回 (block_type, info)。"""
    if not raw.strip():
        return BlockType.BLANK, {}

    # 顺序敏感：TOC / TASK / HR 需先于普通列表识别
    m = _RE_TOC.match(raw)
    if m:
        return BlockType.TOC, {}

    m = _RE_HEADING.match(raw)
    if m:
        return BlockType.HEADING, {
            "level": len(m.group(1)),
            "content": m.group(2).strip(),
            # 前缀 raw 取源码实际字符（含 `#` 后的原始空白），保持
            # line.raw == "".join(segments.raw) 不变量（光标偏移依赖）。
            "prefix": raw[: m.start(2)],
        }

    m = _RE_TASK.match(raw)
    if m:
        return BlockType.LIST_UO, {
            "indent": len(m.group(1).expandtabs(4)),
            "marker": m.group(2),
            "task": True,
            "checked": m.group(3).lower() == "x",
            "content": m.group(4),
            "prefix": raw[: m.start(4)],
        }

    m = _RE_UO_LIST.match(raw)
    if m:
        return BlockType.LIST_UO, {
            "indent": len(m.group(1).expandtabs(4)),
            "marker": m.group(2),
            "content": m.group(3),
            "prefix": raw[: m.start(3)],
        }

    m = _RE_O_LIST.match(raw)
    if m:
        return BlockType.LIST_O, {
            "indent": len(m.group(1).expandtabs(4)),
            "num": m.group(2),
            "content": m.group(3),
            "prefix": raw[: m.start(3)],
        }

    m = _RE_QUOTE.match(raw)
    if m:
        # 嵌套引用：循环剥离 > 前缀，计算嵌套深度；同时累计实际前缀字符
        # （">" / "> " / ">> " 等，保持 line.raw == "".join(segments.raw)
        # 不变量，避免 ">x"、">>x" 等无空格写法段/行长度不一致导致
        # 光标偏移数组错位）。
        level = 1
        content = m.group(1)
        prefix = raw[: m.start(1)]
        while True:
            m2 = _RE_QUOTE.match(content)
            if not m2:
                break
            level += 1
            prefix += content[: m2.start(1)]
            content = m2.group(1)
        return BlockType.QUOTE, {
            "level": level,
            "content": content,
            "prefix": prefix,
        }

    if _RE_HR.match(raw):
        return BlockType.HR, {}

    m = _RE_MATH_BLOCK.match(raw)
    if m:
        return BlockType.MATH, {"content": m.group(1).strip()}

    return BlockType.PARAGRAPH, {"content": raw}


def _make_prefix_segment(block_type: BlockType, info: dict) -> tuple[Segment, dict]:
    """构造块级前缀段，返回 (segment, line_attrs)。

    line_attrs 含应赋给 Line 的属性（level / task / checked）；由 _build_line
    统一赋值，不在构造过程中副作用修改 Line——分离"构造"与"修改"职责。
    """
    if block_type == BlockType.HEADING:
        lvl = info["level"]
        # 前缀 raw 优先用源码实际字符（保留 `#` 后的原始空白），
        # 缺失时退回规范格式（新建行 / 单测直接构造 info）。
        prefix = info.get("prefix") or ("#" * lvl + " ")
        return new_segment(SegType.HEADING_PREFIX, prefix, "", level=lvl), {
            "level": lvl
        }
    if block_type == BlockType.LIST_UO:
        indent = info.get("indent", 0)
        marker = info["marker"]
        # 前缀段 raw 含缩进与实际空白，保证 "".join(segments) 重建行源码时
        # 不丢失级别（编辑提交 / 续行 / 块切换均依赖此不变量）
        indent_sp = " " * indent
        if info.get("task"):
            attrs = {"level": indent, "task": True, "checked": info["checked"]}
            prefix = info.get("prefix") or (
                f"{indent_sp}{marker} [{'x' if info['checked'] else ' '}] "
            )
            return new_segment(
                SegType.LIST_PREFIX, prefix, "", level=indent
            ), attrs
        prefix = info.get("prefix") or f"{indent_sp}{marker} "
        return new_segment(
            SegType.LIST_PREFIX, prefix, "", level=indent
        ), {"level": indent}
    if block_type == BlockType.LIST_O:
        indent = info.get("indent", 0)
        indent_sp = " " * indent
        prefix = info.get("prefix") or f"{indent_sp}{info['num']}. "
        return (
            new_segment(SegType.LIST_PREFIX, prefix, "", level=indent),
            {"level": indent},
        )
    if block_type == BlockType.QUOTE:
        lvl = info.get("level", 1)
        # 前缀 raw 用源码实际字符（">" / "> " / ">> "），保证
        # line.raw == "".join(segments.raw) 不变量（编辑/序列化/光标偏移依赖）
        prefix = info.get("prefix") or "> " * lvl
        return new_segment(SegType.QUOTE_PREFIX, prefix, "", level=lvl), {"level": lvl}
    return new_segment(SegType.TEXT, "", ""), {}


def _build_line(
    raw: str, extensions: MarkdownExtensions | None = None
) -> Line:
    """把一行源码解析为 Line（非代码块行）。

    统一走 `models.new_line` / `new_segment` 快速构造器：整篇解析要构造
    「行数 × 段数」个对象，常规构造每次都触发 observable 通知链路
    （无监听者时也迭代 WeakSet），实测占解析总耗时 57%。详见
    `models/document.py` 的「批量构造快速路径」说明。
    """
    bt, info = _detect_block(raw)

    if bt == BlockType.BLANK:
        return new_line(bt, raw, [new_segment(SegType.TEXT, "", "")])

    if bt == BlockType.HR:
        # 保留原 raw（---/***/___），确保 line.raw == "".join(s.raw)，
        # 激活态编辑时光标位置与 raw 同步
        return new_line(bt, raw, [new_segment(SegType.TEXT, raw, raw)])

    if bt == BlockType.MATH:
        content = info["content"]
        return new_line(bt, raw, [new_segment(SegType.MATH, content, content)])

    if bt == BlockType.TOC:
        return new_line(bt, raw, [new_segment(SegType.TEXT, "[toc]", "[toc]")])

    if bt == BlockType.TABLE:
        # 表格行由专门的表格视图渲染，segments 只保留原始行源码，便于编辑回写。
        return new_line(bt, raw, [new_segment(SegType.TEXT, raw, raw)])

    # 带前缀的块（heading / list / quote）
    if bt in (BlockType.HEADING, BlockType.LIST_UO, BlockType.LIST_O, BlockType.QUOTE):
        prefix_seg, attrs = _make_prefix_segment(bt, info)
        return new_line(
            block_type=bt,
            raw=raw,
            segments=[prefix_seg, *parse_inline(info["content"], extensions=extensions)],
            **attrs,
        )

    # paragraph
    return new_line(bt, raw, parse_inline(raw, extensions=extensions))


def _is_table_row(raw: str) -> bool:
    """表格数据行判定：含 | 且首尾为 |。"""
    return "|" in raw and raw.strip().startswith("|") and raw.strip().endswith("|")


def parse_markdown(
    text: str, *, extensions: MarkdownExtensions | None = None
) -> Document:
    """把 Markdown 文本解析为 Document。代码块作为一个编辑单元合并。

    行缓冲在普通 list 中累积，最后一次性交给 `new_document` 包装为
    `ObservableList`——避免逐行 `doc.lines.append()` 触发 observable 通知
    （解析期无监听者，通知是纯开销）。产出的 Document 与逐行 append
    完全同构。
    """
    lines_src = text.split("\n")
    out: list[Line] = []
    i, n = 0, len(lines_src)
    while i < n:
        raw = lines_src[i]
        # ---- YAML 前置元数据（仅文档首行，---...--- 围栏）----
        # Obsidian/Pandoc/Jekyll 风格：文档以 --- 开头，配对 --- 闭合。
        # 整块合并为一个 FRONTMATTER 编辑单元（与代码块同等处理），
        # 渲染为 Obsidian 风格的属性卡片。无配对关闭围栏时降级为普通行（HR/段落）。
        if i == 0 and _RE_FRONTMATTER_FENCE.match(raw):
            inner_lines: list[str] = []
            j = i + 1
            while j < n and not _RE_FRONTMATTER_FENCE.match(lines_src[j]):
                inner_lines.append(lines_src[j])
                j += 1
            if j < n:
                # 找到配对关闭围栏，合并为 frontmatter 块
                content = "\n".join(inner_lines)
                full = "---\n" + (content + "\n" if inner_lines else "") + "---"
                out.append(
                    new_line(
                        BlockType.FRONTMATTER, full,
                        [new_segment(SegType.CODE, content, content)],
                    )
                )
                i = j + 1
                continue
            # 无配对关闭围栏：降级为普通行（不作为 frontmatter 处理）
        m = _RE_CODE_FENCE.match(raw)
        if m:
            _, fence, lang = m.group(1), m.group(2), m.group(3)
            inner: list[str] = []
            j = i + 1
            while j < n and not (
                _RE_CODE_FENCE.match(lines_src[j])
                and lines_src[j].lstrip().startswith(fence[0] * len(fence))
            ):
                inner.append(lines_src[j])
                j += 1
            code = "\n".join(inner)
            closing = lines_src[j] if j < n else fence
            full = f"{raw}\n" + (code + "\n" if inner else "") + closing
            out.append(
                new_line(
                    BlockType.CODE, full,
                    [new_segment(SegType.CODE, code, code)],
                    lang=lang,
                )
            )
            i = j + 1
            continue
        # 块级公式围栏：$$ 独占一行开闭，中间为公式正文（可多行）。
        # 单行 $$...$$ 仍由 _detect_block -> _RE_MATH_BLOCK 处理。
        if _RE_MATH_FENCE.match(raw):
            inner_m: list[str] = []
            j = i + 1
            while j < n and not _RE_MATH_FENCE.match(lines_src[j]):
                inner_m.append(lines_src[j])
                j += 1
            formula = "\n".join(inner_m)
            closing = lines_src[j] if j < n else "$$"
            full = "$$\n" + (formula + "\n" if inner_m else "") + closing
            out.append(
                new_line(
                    BlockType.MATH, full,
                    [new_segment(SegType.MATH, formula, formula)],
                )
            )
            i = j + 1
            continue
        if _is_table_row(raw) and i + 1 < n and is_table_separator(lines_src[i + 1]):
            # 保留分隔行：对齐信息（:---: / ---: / :---）必须持久化到
            # document.lines，否则 set_align 找不到分隔行会把 :---: 写到
            # 数据行，且表格渲染时对齐信息丢失（所有列默认 left）。
            # 此前实现跳过分隔行（j = i + 2），导致：
            #   1. set_align 写到数据行（"在下方单元格写入了 center 字符"）
            #   2. 已有对齐信息丢失（打开 | :---: | 文件后渲染为 left）
            table_lines = [raw, lines_src[i + 1]]
            j = i + 2
            while j < n and _is_table_row(lines_src[j]) and lines_src[j].strip():
                table_lines.append(lines_src[j])
                j += 1
            for row in table_lines:
                out.append(
                    new_line(
                        BlockType.TABLE, row, [new_segment(SegType.TEXT, row, row)]
                    )
                )
            i = j
            continue
        out.append(_build_line(raw, extensions))
        i += 1

    if not out:
        out.append(_build_line("", extensions))
    apply_text_align_context(out, extensions=extensions)
    apply_callout_context(out, extensions=extensions)
    return new_document(out)


def apply_text_align_context(
    lines: list[Line] | tuple[Line, ...],
    *,
    extensions: MarkdownExtensions | None = None,
) -> None:
    """按 HTML 对齐标签语法刷新每行的对齐上下文（静默更新，不触发 observable 通知）。

    - 用 ``text_align.resolve_align_states`` 对整篇行源码解析 div 标签配对，得到
      每行状态（标签行 / 内容行生效对齐 / 嵌套归属）；
    - 标签行（已配对的 ``<div align="…">`` / ``</div>``）标记为
      ``BlockType.ALIGN_DIV``，段改为单个 ``SegType.ALIGN_DIV``（可编辑的弱化行）；
    - 内容行写入 ``line.text_align`` = 最内层容器对齐方式（未在容器内为 ""）；
    - 曾为标签行但不再是标签行（被编辑 / 容器失效 / 扩展语法关闭）时，用
      ``_build_line`` 恢复它的普通块形态。

    解析时（parse_markdown）与编辑期（editor 渲染前）都调用本函数：
    改一个标签行会连带改变后续行的对齐归属，因此必须整篇重算。
    """
    ext = active_extensions() if extensions is None else extensions
    enabled = bool(ext.text_align)
    # 快速路径：同一行列表（文档）且所有行身份 / raw / 开关都没变 → 上次已应用过，
    # 无需重复扫描（编辑任意字符都会改 raw 签名；插入/删除会改 uid 元组）。
    sig = (
        tuple(line.uid for line in lines),
        tuple(line.raw for line in lines),
        enabled,
    )
    cache_key = id(lines)
    cached = _ALIGN_APPLY_CACHE.get(cache_key)
    if cached is not None and cached[0] == sig:
        # 状态解析可复用缓存；字段仍逐行校准（reparse 可能以相同 raw 重建过行）
        states = cached[1]
    else:
        raws = list(sig[1])
        states = resolve_align_states(raws, enabled=enabled)
    sa = object.__setattr__
    for i, (line, state) in enumerate(zip(lines, states, strict=True)):
        raw = line.raw
        if state.role:
            # 空容器：成对的开头 / 闭合标签行紧邻（中间没有任何内容行）→ 渲染态
            # 不收起（显示源码行），否则整个块凭空消失、用户无从发现。
            empty = state.partner >= 0 and abs(state.partner - i) == 1
            if (
                line.block_type == BlockType.ALIGN_DIV
                and line.align_role == state.role
                and line.align_kind == state.align
                and line.align_empty == empty
                and line.align_partner == state.partner
                and line.text_align == ""
            ):
                segs = line.segments
                if (
                    len(segs) == 1
                    and segs[0].seg_type == SegType.ALIGN_DIV
                    and segs[0].raw == raw
                    and segs[0].text == raw
                ):
                    continue
            sa(line, "block_type", BlockType.ALIGN_DIV)
            sa(line, "text_align", "")
            sa(line, "align_role", state.role)
            sa(line, "align_kind", state.align)
            sa(line, "align_empty", empty)
            sa(line, "align_partner", state.partner)
            sa(line, "level", 0)
            sa(line, "lang", "")
            sa(line, "task", False)
            sa(line, "checked", False)
            sa(
                line,
                "segments",
                [new_segment(SegType.ALIGN_DIV, raw, raw)],
            )
            continue
        if (
            line.text_align == state.align
            and line.align_role == ""
            and line.align_kind == ""
            and line.align_empty is False
            and line.align_partner == -1
            and line.block_type != BlockType.ALIGN_DIV
        ):
            continue
        sa(line, "text_align", state.align)
        sa(line, "align_role", "")
        sa(line, "align_kind", "")
        sa(line, "align_empty", False)
        sa(line, "align_partner", -1)
        if line.block_type == BlockType.ALIGN_DIV:
            rebuilt = _build_line(raw, ext)
            sa(line, "block_type", rebuilt.block_type)
            sa(line, "level", rebuilt.level)
            sa(line, "lang", rebuilt.lang)
            sa(line, "task", rebuilt.task)
            sa(line, "checked", rebuilt.checked)
            sa(line, "segments", rebuilt.segments)
    if cached is None or cached[0] != sig:
        if len(_ALIGN_APPLY_CACHE) >= 8:
            _ALIGN_APPLY_CACHE.clear()
        _ALIGN_APPLY_CACHE[cache_key] = (sig, states)


# ---------------------------------------------------------------------------
# 提示卡（GitHub callout）上下文
# ---------------------------------------------------------------------------

#: 行上的提示卡字段（顺序与 `_CalloutRecord` 一致）。
_CALLOUT_FIELDS: tuple[str, ...] = (
    "callout_kind",
    "callout_role",
    "callout_title",
    "callout_fold",
    "callout_header_uid",
    "callout_owner",
    "callout_end",
    "callout_last",
)

#: 非提示卡行的默认提示卡字段值。
_CALLOUT_DEFAULT_FIELDS: tuple = ("", "", "", False, -1, -1, -1, False)

#: 提示卡正文行中支持嵌套的**行级块类型**（单行语法：标题 / 无序列表 / 有序列表；
#: 任务列表是 `LIST_UO + task=True`）。其余块（引用 / 围栏 / 分隔线等）仍按正文文本。
_CALLOUT_NESTED_BLOCKS: tuple[BlockType, ...] = (
    BlockType.HEADING,
    BlockType.LIST_UO,
    BlockType.LIST_O,
)


@dataclass(frozen=True, slots=True)
class _CalloutNestedSpec:
    """提示卡正文行的嵌套形态描述（纯数据，供上下文应用与单行重解析共用）。

    ``block_type`` 为 ``BlockType.QUOTE`` 表示普通正文行（无内层行级语法）；
    否则为嵌套的标题 / 列表类型，``prefix_raw`` 是内层前缀段源码
    （如 ``"## "`` / ``"- [ ] "``），``content`` 是去掉外层引用前缀后的完整
    内容源码（含内层前缀，可直接交给 ``_build_line`` 重建）。
    """

    block_type: BlockType
    level: int
    task: bool
    checked: bool
    prefix_raw: str
    content: str


#: 非提示卡行 / 非正文行的默认记录：((8 个提示卡字段), 嵌套形态)。
_CALLOUT_DEFAULT: tuple[tuple, _CalloutNestedSpec | None] = (_CALLOUT_DEFAULT_FIELDS, None)

#: 提示卡上下文应用缓存：id(lines) → (行 uid 元组 + raw 元组 + 开关签名, 每行记录)。
_CALLOUT_APPLY_CACHE: dict[
    int,
    tuple[
        tuple[tuple[int, ...], tuple[str, ...], bool],
        list[tuple[tuple, _CalloutNestedSpec | None]],
    ],
] = {}


def _quote_prefix_level(line: Line) -> int:
    """行首引用前缀的层级（0 = 不是引用行）。

    提示卡正文行支持行级语法嵌套后，正文行的 ``block_type`` 会是标题 / 列表，
    但行首仍是 ``QUOTE_PREFIX`` 段；引用块范围判定统一看前缀段而不是块类型。
    """
    segs = line.segments
    if segs and segs[0].seg_type == SegType.QUOTE_PREFIX:
        return int(segs[0].level or 1)
    return 0


def _quote_content(line: Line) -> str:
    """引用行去掉一层 ``> `` 前缀后的内容源码（用于识别提示卡首行）。"""
    raw = line.raw
    segs = line.segments
    if segs and segs[0].seg_type == SegType.QUOTE_PREFIX:
        prefix_len = len(segs[0].raw)
        if prefix_len <= len(raw):
            return raw[prefix_len:]
    return raw.lstrip(">").lstrip()


def _nested_spec(content: str) -> _CalloutNestedSpec:
    """由引用内容源码计算提示卡正文行的嵌套形态（纯函数，不解析行内）。

    只有标题 / 无序列表 / 有序列表（含任务）会被识别为嵌套行级语法；其余
    内容按普通正文行（``BlockType.QUOTE``）处理。前缀段由 ``_make_prefix_segment``
    构造，与 ``_build_line`` 共用同一套前缀格式，保证 raw 拼接守恒。
    """
    stripped = content.lstrip()
    if not stripped or stripped[0] not in "#-*+0123456789":
        # 快速路径：普通正文（绝大多数行）无需逐条跑块级正则
        return _CalloutNestedSpec(BlockType.QUOTE, 1, False, False, "", content)
    block_type, info = _detect_block(content)
    if block_type in _CALLOUT_NESTED_BLOCKS:
        prefix_seg, attrs = _make_prefix_segment(block_type, info)
        return _CalloutNestedSpec(
            block_type=block_type,
            level=int(attrs.get("level", info.get("level", 0))),
            task=bool(attrs.get("task", False)),
            checked=bool(attrs.get("checked", False)),
            prefix_raw=prefix_seg.raw,
            content=content,
        )
    return _CalloutNestedSpec(
        block_type=BlockType.QUOTE,
        level=1,
        task=False,
        checked=False,
        prefix_raw="",
        content=content,
    )


def _has_nested_quote_state(line: Line) -> bool:
    """该行是否残留提示卡嵌套形态（不再是正文行时需要恢复为普通引用）。"""
    segs = line.segments
    if not segs or segs[0].seg_type != SegType.QUOTE_PREFIX:
        return False
    if len(segs) >= 2 and segs[1].seg_type in (
        SegType.HEADING_PREFIX,
        SegType.LIST_PREFIX,
    ):
        return True
    return line.block_type != BlockType.QUOTE


def _restore_quote_line(
    line: Line, extensions: MarkdownExtensions | None = None
) -> None:
    """把残留嵌套形态的行恢复为普通引用行（静默更新）。"""
    rebuilt = _build_line(line.raw, extensions)
    sa = object.__setattr__
    sa(line, "block_type", rebuilt.block_type)
    sa(line, "level", rebuilt.level)
    sa(line, "lang", rebuilt.lang)
    sa(line, "task", rebuilt.task)
    sa(line, "checked", rebuilt.checked)
    sa(line, "segments", rebuilt.segments)


def _apply_callout_nested(
    line: Line,
    spec: _CalloutNestedSpec,
    extensions: MarkdownExtensions | None = None,
) -> None:
    """把提示卡正文行刷新为 spec 描述的嵌套形态（静默更新，幂等）。

    形态已一致时直接返回（不重建 segments，热路径零额外解析）；仅在行刚被
    重解析 / 卡片范围变化 / 内容变化时重建。
    """
    segs = line.segments
    quote_seg = segs[0] if segs and segs[0].seg_type == SegType.QUOTE_PREFIX else None
    if quote_seg is None:
        return
    if (
        line.block_type == spec.block_type
        and line.level == spec.level
        and line.task is spec.task
        and line.checked is spec.checked
    ):
        if spec.block_type == BlockType.QUOTE:
            # 普通正文：只允许引用前缀，不能残留内层标题 / 列表前缀
            if len(segs) < 2 or segs[1].seg_type not in (
                SegType.HEADING_PREFIX,
                SegType.LIST_PREFIX,
            ):
                return
        elif (
            len(segs) >= 2
            and segs[1].seg_type in (SegType.HEADING_PREFIX, SegType.LIST_PREFIX)
            and segs[1].raw == spec.prefix_raw
        ):
            return
    sa = object.__setattr__
    if spec.block_type == BlockType.QUOTE:
        sa(line, "block_type", BlockType.QUOTE)
        sa(line, "level", 1)
        sa(line, "task", False)
        sa(line, "checked", False)
        sa(
            line,
            "segments",
            [quote_seg, *parse_inline(spec.content, extensions=extensions)],
        )
        return
    rebuilt = _build_line(spec.content, extensions)
    sa(line, "block_type", rebuilt.block_type)
    sa(line, "level", rebuilt.level)
    sa(line, "task", rebuilt.task)
    sa(line, "checked", rebuilt.checked)
    sa(line, "segments", [quote_seg, *rebuilt.segments])


def apply_callout_body_nested(
    line: Line, *, extensions: MarkdownExtensions | None = None
) -> None:
    """单行编辑期刷新：提示卡正文行按 raw 重新解析嵌套行级语法（静默）。

    由 ``reparse_line`` / ``reparse_line_atomic`` 在重建普通行后调用：编辑中的
    正文行（``callout_role == "body"``）必须立即保持嵌套形态（任务勾选框 / 标题
    字号 / 列表标记），否则输入瞬间会退回普通引用文本。
    """
    if getattr(line, "callout_role", "") != "body":
        return
    segs = line.segments
    if not segs or segs[0].seg_type != SegType.QUOTE_PREFIX:
        return
    _apply_callout_nested(line, _nested_spec(_quote_content(line)), extensions)


def _resolve_callout_records(
    lines: list[Line] | tuple[Line, ...], enabled: bool
) -> list[tuple[tuple, _CalloutNestedSpec | None]]:
    """计算整篇每行的提示卡上下文记录（纯扫描，不改行）。

    规则见 `callout.py` 模块文档：引用块首行（前一行不是引用行）且层级为 1
    的 ``[!type]`` 才是提示卡首行；其后连续的层级 1 引用行都归入卡片正文。
    正文行同时计算嵌套行级语法形态（``_CalloutNestedSpec``），供应用层复用。
    """
    n = len(lines)
    records: list[tuple[tuple, _CalloutNestedSpec | None]] = [_CALLOUT_DEFAULT] * n
    if not enabled or n == 0:
        return records
    i = 0
    while i < n:
        line = lines[i]
        if _quote_prefix_level(line) != 1:
            i += 1
            continue
        # 必须是引用块首行：前一行不是引用行
        if i > 0 and _quote_prefix_level(lines[i - 1]) > 0:
            i += 1
            continue
        header: CalloutHeader | None = parse_callout_header(_quote_content(line))
        if header is None or header.kind not in CALLOUT_KINDS:
            i += 1
            continue
        j = i + 1
        while j < n and _quote_prefix_level(lines[j]) == 1:
            j += 1
        end = j - 1
        header_uid = line.uid
        records[i] = (
            (
                header.kind,
                "header",
                header.title,
                header.folded,
                header_uid,
                i,
                end,
                end == i,
            ),
            None,
        )
        for k in range(i + 1, j):
            records[k] = (
                (
                    header.kind,
                    "body",
                    "",
                    False,
                    header_uid,
                    i,
                    end,
                    k == end,
                ),
                _nested_spec(_quote_content(lines[k])),
            )
        i = j
    return records


def apply_callout_context(
    lines: list[Line] | tuple[Line, ...],
    *,
    extensions: MarkdownExtensions | None = None,
) -> None:
    """按提示卡语法刷新每行的提示卡上下文（静默更新，不触发 observable 通知）。

    - 提示卡首行行写入 ``callout_role="header"`` / ``callout_kind`` /
      ``callout_title`` / ``callout_fold`` / ``callout_header_uid`` /
      ``callout_owner``（自身行下标）/ ``callout_end`` / ``callout_last``；
    - 正文行写入 ``callout_role="body"`` / ``callout_kind`` / ``callout_header_uid`` /
      ``callout_owner`` / ``callout_end`` / ``callout_last``；
    - 其余行（含曾经是提示卡、现在不是的行）重置为默认值。

    **不改行源码、块类型与 segments**：提示卡只是渲染层语义，序列化结果恒等于
    原文。解析时（``parse_markdown``）与编辑期（editor 每次渲染前）都调用本函数：
    编辑任意行（插入 / 删除引用行、改 ``[!type]``）都会改变卡片范围，必须整篇重算。
    """
    ext = active_extensions() if extensions is None else extensions
    enabled = bool(getattr(ext, "callout", True))
    sig = (
        tuple(line.uid for line in lines),
        tuple(line.raw for line in lines),
        enabled,
    )
    cache_key = id(lines)
    cached = _CALLOUT_APPLY_CACHE.get(cache_key)
    if cached is not None and cached[0] == sig:
        records = cached[1]
    else:
        records = _resolve_callout_records(lines, enabled)
        if len(_CALLOUT_APPLY_CACHE) >= 8:
            _CALLOUT_APPLY_CACHE.clear()
        _CALLOUT_APPLY_CACHE[cache_key] = (sig, records)
    sa = object.__setattr__
    for line, record in zip(lines, records, strict=True):
        fields, nested = record
        current = tuple(getattr(line, name) for name in _CALLOUT_FIELDS)
        if current != fields:
            for name, value in zip(_CALLOUT_FIELDS, fields, strict=True):
                sa(line, name, value)
        if nested is not None:
            _apply_callout_nested(line, nested, ext)
        elif _has_nested_quote_state(line):
            _restore_quote_line(line, ext)
