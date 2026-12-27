"""行内解析：Markdown 行内内容 → Segment 列表。

依赖项：
- parser._engine（_INLINE_WRAPPERS / _RE_INLINE_MATH）
- parser._inline（纯 Python 行内语法树解析）
- models（SegType / Segment）

对外接口：
- parse_inline(content: str) -> list[Segment]：行内 Markdown 解析
- _split_inline_math / _flatten_text / _node_raw_text / _collect_marks / _token_to_segments

设计要点：
- 语法扫描交给 `parser._inline`（纯标准库实现，无第三方依赖），本模块只负责
  「行内语法树 → Segment」的语义映射：包裹节点重建规范语法、保留 marks 链、
  在文本节点内提取 `$...$` 行内公式。
- `_node_raw_text` 递归重建嵌套包裹器语法，保证 "".join(segments raw) 能还原
  行源码（规范写法：`*` / `**` / `~~` / `==` / `^` / `~`）。
"""

from cs_markdown_editor.image_size_syntax import parse_image_size_suffix
from cs_markdown_editor.models.document import Segment, SegType, new_segment
from cs_markdown_editor.parser._engine import _INLINE_WRAPPERS, _RE_INLINE_MATH
from cs_markdown_editor.parser._inline import InlineToken, parse_inline_tokens
from cs_markdown_editor.parser.options import MarkdownExtensions, active_extensions


def _split_inline_math(text: str) -> list[Segment]:
    """把文本中的 $...$ 提取为行内公式段，其余保留为纯文本段。"""
    parts: list[Segment] = []
    last = 0
    for m in _RE_INLINE_MATH.finditer(text):
        start, end = m.span()
        if start > last:
            parts.append(new_segment(SegType.TEXT, text[last:start], text[last:start]))
        formula = m.group(1)
        parts.append(new_segment(SegType.INLINE_MATH, f"${formula}$", formula))
        last = end
    if last < len(text):
        parts.append(new_segment(SegType.TEXT, text[last:], text[last:]))
    return parts or [new_segment(SegType.TEXT, text, text)]


def _flatten_text(children: list[InlineToken]) -> str:
    """递归压平 children 为纯文本（用于展示）。"""
    out: list[str] = []
    for child in children or []:
        kind = child.kind
        if kind == "text":
            out.append(child.raw)
        elif kind in ("softbreak", "linebreak"):
            out.append("\n")
        else:
            out.append(_flatten_text(child.children))
    return "".join(out)


def _node_raw_text(tok: InlineToken) -> tuple[str, str]:
    """任意语法节点的 (raw, text)。raw 保留完整 Markdown 语法，text 为纯展示文本。

    递归重建嵌套包裹器语法，保证 "".join(segments raw) 能还原行源码。
    """
    kind = tok.kind
    if kind == "text":
        return tok.raw, tok.raw
    if kind in ("softbreak", "linebreak"):
        return "\n", "\n"
    if kind in _INLINE_WRAPPERS:
        _, wrap = _INLINE_WRAPPERS[kind]
        parts_raw: list[str] = []
        parts_text: list[str] = []
        for child in tok.children:
            raw, text = _node_raw_text(child)
            parts_raw.append(raw)
            parts_text.append(text)
        inner_raw = "".join(parts_raw)
        inner_text = "".join(parts_text)
        return f"{wrap}{inner_raw}{wrap}", inner_text
    if kind == "codespan":
        return f"`{tok.raw}`", tok.raw
    if kind == "link":
        text = _flatten_text(tok.children)
        return f"[{text}]({tok.url})", text
    if kind == "image":
        alt = _flatten_text(tok.children)
        return f"![{alt}]({tok.url})", alt
    if kind == "inline_html":
        return tok.raw, tok.raw
    # 未识别节点退化为纯文本
    text = _flatten_text(tok.children) or tok.raw
    return text, text


def _collect_marks(tok: InlineToken) -> list[SegType]:
    """沿单子节点包裹器链向下收集所有包裹 SegType（外→内顺序）。

    顶层包裹器始终计入 marks（外层格式作用于整段）。仅当包裹器只有一个
    子节点且该子节点也是包裹器时才继续下钻；多子节点（如 *斜==体==* ：
    emphasis 含 text + mark）时停止，内层语法仅作用于部分文本，不加入
    marks（但 _node_raw_text 仍会重建其语法，保证 raw 完整）。
    """
    marks: list[SegType] = []
    cur = tok
    if cur.kind not in _INLINE_WRAPPERS:
        return marks
    while True:
        seg_type, _ = _INLINE_WRAPPERS[cur.kind]
        marks.append(seg_type)
        if len(cur.children) != 1:
            break
        cur = cur.children[0]
        if cur.kind not in _INLINE_WRAPPERS:
            break
    return marks


def _token_to_segments(
    tok: InlineToken, *, image_size: bool = True
) -> list[Segment]:
    """把一个行内语法树节点转成 Segment 列表。

    ``image_size`` 为图片大小扩展语法开关：关闭时 ``|宽x高`` 留在描述文本里，
    不写入尺寸字段（编辑器与导出都按字面文本处理）。
    """
    kind = tok.kind

    match kind:
        # 普通文本：提取 $...$ 行内公式
        case "text":
            return _split_inline_math(tok.raw) if tok.raw else []

        # 软换行 / 硬换行
        case "softbreak" | "linebreak":
            return [new_segment(SegType.TEXT, "\n", "\n")]

        # 包裹型节点（加粗 / 斜体 / 删除线 / 高亮 / 上下标，含任意嵌套组合）
        case _ if kind in _INLINE_WRAPPERS:
            raw, text = _node_raw_text(tok)
            marks = _collect_marks(tok)
            seg_type = marks[0] if marks else SegType.TEXT
            return [new_segment(seg_type, raw, text, marks=tuple(marks))]

        # 行内代码：raw 保留原始围栏与填充空白（保证 raw 拼接能还原行源码），
        # text 是 CommonMark 规范化后的展示内容（去掉围栏与首尾填充空格）。
        case "codespan":
            raw = tok.markup or f"`{tok.raw}`"
            return [new_segment(SegType.CODESPAN, raw, tok.raw)]

        # 链接 / 图片
        case "link":
            text = _flatten_text(tok.children)
            return [new_segment(SegType.LINK, f"[{text}]({tok.url})", text, url=tok.url)]
        case "image":
            full_alt = _flatten_text(tok.children)
            alt = full_alt
            image_width = 0
            image_height = 0
            if image_size:
                alt, spec = parse_image_size_suffix(full_alt)
                if spec is not None:
                    image_width = spec.width or 0
                    image_height = spec.height or 0
            return [
                new_segment(
                    SegType.IMAGE,
                    f"![{full_alt}]({tok.url})",
                    alt,
                    url=tok.url,
                    image_width=image_width,
                    image_height=image_height,
                )
            ]

        # 内联 HTML
        case "inline_html":
            raw = tok.raw
            return [new_segment(SegType.TEXT, raw, raw)]

        # 未识别节点退化为纯文本
        case _:
            text = _flatten_text(tok.children) or tok.raw
            return [new_segment(SegType.TEXT, text, text)] if text else []


def parse_inline(
    content: str, *, extensions: MarkdownExtensions | None = None
) -> list[Segment]:
    """解析行内 Markdown 为 Segment 列表。

    与既有语义保持一致：首尾 ASCII 空白不进入行内段（纯空白内容保留原文，
    保证行始终可被点击编辑）。`extensions` 为 None 时读取当前生效配置。
    """
    if not content:
        return [new_segment(SegType.TEXT, "", "")]
    stripped = content.strip(" \r\n\t\f")
    if not stripped:
        return [new_segment(SegType.TEXT, content, content)]
    tokens = parse_inline_tokens(stripped, extensions=extensions)
    ext = active_extensions() if extensions is None else extensions
    segs: list[Segment] = []
    for tok in tokens:
        segs.extend(_token_to_segments(tok, image_size=bool(ext.image_size)))
    return segs or [new_segment(SegType.TEXT, content, content)]
