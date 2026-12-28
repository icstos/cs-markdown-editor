"""自定义文本对齐扩展语法：HTML ``<div align="…">`` 块级容器（纯标准库）。

语法（标准 HTML ``div`` 对齐容器，开闭标签各占一行）::

    <div align="center">
    居中对齐的段落，支持 **Markdown** 行内格式
    </div>

    <div align="right">
    右对齐文本
    </div>

规则：
- 开头标签：``<div align="left|center|right|justify">``（属性名 / 值 / 标签名大小写
  不敏感，属性值可双引号 / 单引号 / 无引号，标签前后允许空白）；
- 闭合标签：``</div>``（大小写不敏感，允许空白）；按标准 HTML 嵌套栈配对；
- 对齐能力：``left`` / ``center`` / ``right`` / ``justify`` 四种，解析后归一为小写；
- 未配对的开头 / 闭合标签按普通文本保留，不影响其内部合法嵌套的容器；
- 围栏代码块 / 块级公式 / YAML 元数据内部的行不参与容器识别。

设计要点：
- 本模块是「对齐容器解析 → 每行状态」的唯一真相：编辑器渲染、选区工具条、
  HTML 导出、pandoc 预处理都调用 ``resolve_align_states``，各端口径一致。
- 对齐是**块级**属性：容器内容里的每个块（段落 / 标题 / 列表 / 引用等）按所在
  最内层容器的对齐方式排版；标签行本身不参与对齐（渲染态不占行，仅在块首行
  左侧对齐槽显示轻量图标；光标进入时作为可编辑源码行显示，见 `views/_align_div.py`）。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

#: 对齐方式（规范名，与 CSS text-align 值一致）。
ALIGN_LEFT: Final = "left"
ALIGN_CENTER: Final = "center"
ALIGN_RIGHT: Final = "right"
ALIGN_JUSTIFY: Final = "justify"

#: 支持的对齐类型（规范名，小写）。
ALIGN_TYPES: Final[tuple[str, ...]] = (
    ALIGN_LEFT,
    ALIGN_CENTER,
    ALIGN_RIGHT,
    ALIGN_JUSTIFY,
)

#: 工具条 / 展示顺序（左 → 右 → 两端 → 居中）。
ALIGN_ORDER: Final[tuple[str, ...]] = (
    ALIGN_LEFT,
    ALIGN_RIGHT,
    ALIGN_JUSTIFY,
    ALIGN_CENTER,
)

#: 对齐方式 → 中文名（设置子项 / 工具条 tooltip 共用）。
ALIGN_LABELS: Final[dict[str, str]] = {
    ALIGN_LEFT: "左对齐",
    ALIGN_RIGHT: "右对齐",
    ALIGN_JUSTIFY: "两端对齐",
    ALIGN_CENTER: "居中对齐",
}

#: 对齐容器内容行左侧「对齐槽」宽度（px）。
ALIGN_GUTTER_W: Final = 16

#: 对齐方式 → 选区工具条 / 快捷键动作的 fmt 名（与 EditorActions.apply_inline_format 一致）。
ALIGN_FORMAT_NAMES: Final[dict[str, str]] = {
    ALIGN_LEFT: "align_left",
    ALIGN_RIGHT: "align_right",
    ALIGN_JUSTIFY: "align_justify",
    ALIGN_CENTER: "align_center",
}

#: fmt 名 → 对齐方式（反向查表）。
ALIGN_BY_FORMAT: Final[dict[str, str]] = {
    fmt: align for align, fmt in ALIGN_FORMAT_NAMES.items()
}

#: 标准闭合标签。
ALIGN_CLOSE_TAG: Final = "</div>"

#: 单行开头标签：``<div …>``（前后允许空白，属性文本不允许包含 ``>``）。
_OPEN_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*<div\b(?P<attrs>[^>]*)>[ \t]*$", re.IGNORECASE
)
#: 单行闭合标签：``</div>``（大小写不敏感，允许标签内空白）。
_CLOSE_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*</div\s*>[ \t]*$", re.IGNORECASE
)
#: HTML 属性解析（双引号 / 单引号 / 无引号）。
_ATTR_RE: Final = re.compile(
    r"""(?P<name>[A-Za-z_:][A-Za-z0-9_.:-]*)
        (?:\s*=\s*(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\s"'=<>`]+)))?
    """,
    re.VERBOSE,
)

# 扫描 raw 行列表时的围栏保护（物理行名单 / HTML 导出使用）。
_CODE_FENCE_OPEN_RE: Final = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_MATH_FENCE_RE: Final = re.compile(r"^[ \t]*\$\$[ \t]*$")
_FRONTMATTER_RE: Final = re.compile(r"^---[ \t]*$")


@dataclass(frozen=True, slots=True)
class AlignLineState:
    """单行的块级对齐解析结果。

    - ``role``：``""``（普通内容行）| ``"open"``（开头标签行）| ``"close"``（闭合标签行）
    - ``align``：内容行 = 生效对齐方式（最内层容器，"" 表示未对齐）；标签行 =
      该标签所属容器的对齐方式
    - ``depth``：内容行所在容器层数（1=第一层，0=未在容器内）
    - ``owner``：内容行 = 最近的外层开头标签行下标；闭合行 = 配对开头行下标；其余 -1
    - ``partner``：开头行 = 配对闭合行下标；闭合行 = 配对开头行下标；其余 -1
    """

    role: str = ""
    align: str = ""
    depth: int = 0
    owner: int = -1
    partner: int = -1


@dataclass(slots=True)
class _Frame:
    index: int
    align: str


def parse_align_open_tag(raw: str) -> str | None:
    """解析对齐开头标签行 → 规范对齐方式（小写）；不是合法开头标签返回 None。"""
    if "\n" in raw or "\r" in raw:
        return None
    match = _OPEN_TAG_RE.match(raw)
    if match is None:
        return None
    attrs_text = match.group("attrs").strip()
    if attrs_text.endswith("/"):
        return None  # 自闭合 div 不是对齐容器
    align = ""
    for attr in _ATTR_RE.finditer(attrs_text):
        if attr.group("name").lower() != "align":
            continue
        value = attr.group("double")
        if value is None:
            value = attr.group("single")
        if value is None:
            value = attr.group("bare")
        align = (value or "").strip().lower()
        break
    return align if align in ALIGN_TYPES else None


def parse_align_close_tag(raw: str) -> bool:
    """该行是否为对齐闭合标签（``</div>``，大小写不敏感）。"""
    if "\n" in raw or "\r" in raw:
        return False
    return _CLOSE_TAG_RE.match(raw) is not None


def format_align_open_tag(align: str) -> str:
    """生成标准对齐开头标签源码（如 ``<div align="center">``）。"""
    normalized = align.strip().lower()
    if normalized not in ALIGN_TYPES:
        raise ValueError(f"不支持的对齐类型: {align!r}")
    return f'<div align="{normalized}">'


def _protected_lines(raws: Sequence[str]) -> list[bool]:
    """标出围栏代码块 / 块级公式 / YAML 元数据内的行（不参与容器识别）。

    同时兼容两种输入形态：
    - 编辑器 Document 的行（围栏块被合并成单个含换行符的 raw → 直接整体保护）；
    - HTML / pandoc 导出的物理行列表（逐行跟踪开闭围栏）。
    """
    n = len(raws)
    protected = [False] * n
    if not n:
        return protected
    # YAML 元数据：首行 --- + 后续闭合 ---（仅文档开头，与 parser.block 一致；
    # 找不到闭合时按普通 --- 分隔线 / 正文处理，不能把全文都保护起来）
    start = 0
    if _FRONTMATTER_RE.match(raws[0].replace("\r", "")):
        close_j = -1
        for j in range(1, n):
            if _FRONTMATTER_RE.match(raws[j].replace("\r", "")):
                close_j = j
                break
        if close_j > 0:
            for j in range(0, close_j + 1):
                protected[j] = True
            start = close_j + 1
    in_code: re.Pattern[str] | None = None
    in_math = False
    for i in range(start, n):
        raw = raws[i]
        if "\n" in raw or "\r" in raw:
            # 编辑器合并后的围栏块 / 公式块 / 元数据（单个 raw 含多行）整体保护
            protected[i] = True
            continue
        if in_code is not None:
            protected[i] = True
            if in_code.match(raw):
                in_code = None
            continue
        if in_math:
            protected[i] = True
            if _MATH_FENCE_RE.match(raw):
                in_math = False
            continue
        m = _CODE_FENCE_OPEN_RE.match(raw)
        if m is not None:
            protected[i] = True
            fence = m.group(1)
            ch = fence[0]
            in_code = re.compile(
                r"^ {0,3}" + re.escape(ch) + "{" + str(len(fence)) + r",}[ \t]*$"
            )
            continue
        if _MATH_FENCE_RE.match(raw):
            protected[i] = True
            in_math = True
            continue
    return protected


def resolve_align_states(
    raws: Sequence[str], *, enabled: bool = True
) -> list[AlignLineState]:
    """把一组行源码解析为逐行的块级对齐状态（唯一真源）。

    - 第一遍按 HTML 标签嵌套栈识别合法的 ``<div align="…">`` / ``</div>`` 配对；
      未配对的开头 / 闭合标签丢弃（按普通文本处理），其内部合法嵌套的容器仍有效。
    - 第二遍按配对结果给每行产出状态：内容行取最内层容器的对齐方式；标签行
      本身不参与对齐（``align`` 记录其所属容器的对齐方式）。
    """
    n = len(raws)
    if not enabled or n == 0:
        return [AlignLineState() for _ in range(n)]
    protected = _protected_lines(raws)
    opens: dict[int, _Frame] = {}
    open_to_close: dict[int, int] = {}
    close_to_open: dict[int, _Frame] = {}
    stack: list[_Frame] = []

    for i in range(n):
        if protected[i]:
            continue
        raw = raws[i]
        align = parse_align_open_tag(raw)
        if align is not None:
            frame = _Frame(index=i, align=align)
            opens[i] = frame
            stack.append(frame)
            continue
        if parse_align_close_tag(raw) and stack:
            frame = stack.pop()
            open_to_close[frame.index] = i
            close_to_open[i] = frame

    states = [AlignLineState() for _ in range(n)]
    active: list[_Frame] = []
    for i in range(n):
        frame = opens.get(i)
        if frame is not None and i in open_to_close:
            states[i] = AlignLineState(
                role="open",
                align=frame.align,
                depth=len(active) + 1,
                partner=open_to_close[i],
            )
            active.append(frame)
            continue
        closed_frame = close_to_open.get(i)
        if closed_frame is not None:
            while active and active[-1].index != closed_frame.index:
                active.pop()
            if active:
                active.pop()
            states[i] = AlignLineState(
                role="close",
                align=closed_frame.align,
                depth=len(active) + 1,
                owner=closed_frame.index,
                partner=closed_frame.index,
            )
            continue
        if active:
            top = active[-1]
            states[i] = AlignLineState(
                align=top.align,
                depth=len(active),
                owner=top.index,
            )
    return states


__all__ = [
    "ALIGN_BY_FORMAT",
    "ALIGN_CENTER",
    "ALIGN_CLOSE_TAG",
    "ALIGN_FORMAT_NAMES",
    "ALIGN_GUTTER_W",
    "ALIGN_JUSTIFY",
    "ALIGN_LABELS",
    "ALIGN_LEFT",
    "ALIGN_ORDER",
    "ALIGN_RIGHT",
    "ALIGN_TYPES",
    "AlignLineState",
    "format_align_open_tag",
    "parse_align_close_tag",
    "parse_align_open_tag",
    "resolve_align_states",
]
