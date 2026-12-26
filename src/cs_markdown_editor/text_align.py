"""自定义文本对齐扩展语法（块级容器）：`::: center ... :::`（纯标准库、无项目内依赖）。

语法（块级容器，以冒号数量区分嵌套层级）::

    ::: center
    居中对齐的段落，支持 **Markdown** 行内格式
    :::

    ::: right
    右对齐文本
    :::

    ::: justify
    两端对齐文本
    :::

    :::: center          ← 外层 4 个冒号
    ::: right            ← 内层 3 个冒号（外层冒号数 > 内层）
    嵌套内容
    :::
    ::::

标记规则：
- 开头标记：3 个及以上连续英文冒号，紧跟对齐类型（left / center / right /
  justify），前后允许空白；对齐类型后可跟行尾空白。
- 闭合标记：与开头冒号数量一致，整行仅包含冒号（允许行首 / 行尾空白）。
- 嵌套规则：外层冒号数量 > 内层，通过冒号数量区分层级；不满足时该行不构成
  容器（按普通文本内容保留）。
- 转义规则：行首加反斜杠 ``\\:::`` 原样输出，不解析为容器（由块级识别 skip）。
- 围栏代码块 / 块级公式 / YAML 元数据内部的行不参与容器识别。

设计要点：
- 本模块是「容器解析 → 每行状态」的唯一真相：编辑器渲染、HTML 导出、
  pandoc 预处理都调用 ``resolve_align_states``，保证各端层级 / 对齐语义一致。
- 对齐是**块级**属性：容器内容里的每个块（段落 / 标题 / 列表 / 引用等）按所在
  最内层容器的对齐方式排版；容器标记行本身不参与对齐（渲染态不占行、仅在
  对齐块首行左侧对齐槽显示轻量图标；光标进入时作为可编辑的源码行显示，
  见 `views/_align_fence.py`）。
- 未闭合的开头标记不构成容器（按普通文本显示），不影响其内部合法闭合的
  嵌套容器。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

#: 对齐方式（内部规范名，与 CSS text-align 值一致，便于 HTML 导出直接复用）。
ALIGN_LEFT: Final = "left"
ALIGN_RIGHT: Final = "right"
ALIGN_JUSTIFY: Final = "justify"
ALIGN_CENTER: Final = "center"

#: 支持的对齐类型（规范名，语法中严格小写）。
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
#: 槽位对所有容器内正文行一致（保证同块文字起点一致），仅对齐块首行在槽顶显示
#: 一枚轻量对齐图标（点击可激活开头分隔行、显示 ``::: center`` 源码）。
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

#: 围栏最少冒号数量。
MIN_FENCE_COLONS: Final = 3

#: 开头标记：3+ 连续英文冒号 + 对齐类型（前后允许空白）。
_OPEN_RE: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*(?P<colons>:{3,})[ \t]*(?P<align>left|center|right|justify)[ \t]*$"
)
#: 闭合标记：整行仅连续冒号（前后允许空白）。
_CLOSE_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*(?P<colons>:{3,})[ \t]*$")
#: 行首转义：行首（空白后）反斜杠 + 3 个以上冒号 → 不识别为容器。
_ESCAPED_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*\\:{3,}")

# 扫描 raw 行列表时的围栏保护（物理行名单 / HTML 导出使用）。
_CODE_FENCE_OPEN_RE: Final = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_MATH_FENCE_RE: Final = re.compile(r"^[ \t]*\$\$[ \t]*$")
_FRONTMATTER_RE: Final = re.compile(r"^---[ \t]*$")


@dataclass(frozen=True, slots=True)
class AlignLineState:
    """单行的块级对齐解析结果。

    - ``role``：``""``（普通内容行）| ``"open"``（容器开头行）| ``"close"``（闭合行）
    - ``align``：内容行 = 生效对齐方式（最内层容器，"" 表示未对齐）；围栏行 =
      该围栏声明的对齐方式（闭合行取其配对开头行的类型）
    - ``colons``：围栏行的冒号数量（内容行为 0）
    - ``depth``：内容行所在容器层数（1=第一层，0=未在容器内）
    - ``owner``：内容行 = 最近的外层开头行下标；闭合行 = 配对开头行下标；其余 -1
    - ``partner``：开头行 = 配对闭合行下标；闭合行 = 配对开头行下标；其余 -1
    - ``parent``：开头行 = 紧邻外层容器的开头行下标（顶层 -1）
    - ``parent_colons``：开头行 = 紧邻外层容器的冒号数（顶层 0）
    """

    role: str = ""
    align: str = ""
    colons: int = 0
    depth: int = 0
    owner: int = -1
    partner: int = -1
    parent: int = -1
    parent_colons: int = 0


@dataclass(slots=True)
class _Frame:
    index: int
    colons: int
    align: str
    parent: int
    parent_colons: int


def parse_open_fence(raw: str) -> tuple[int, str] | None:
    """解析容器开头行 → ``(冒号数量, 对齐类型)``；不匹配返回 None。"""
    if "\n" in raw or "\r" in raw:
        return None
    if _ESCAPED_RE.match(raw):
        return None
    m = _OPEN_RE.match(raw)
    if m is None:
        return None
    return len(m.group("colons")), m.group("align")


def parse_close_fence(raw: str) -> int | None:
    """解析容器闭合行 → 冒号数量；不匹配返回 None。"""
    if "\n" in raw or "\r" in raw:
        return None
    m = _CLOSE_RE.match(raw)
    if m is None:
        return None
    return len(m.group("colons"))


def is_escaped_align_fence(raw: str) -> bool:
    """是否行首转义的对齐标记（``\\:::`` 开头，原样输出、不解析为容器）。"""
    return bool(_ESCAPED_RE.match(raw))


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

    - 第一遍识别合法容器配对：开头行冒号数必须小于当前最内层容器（外层 > 内层），
      闭合行必须与当前最内层开头行冒号数一致；否则该行按普通内容对待。
    - 第二遍按配对结果给每行产出状态：内容行取最内层容器的对齐方式；围栏行
      本身不参与对齐（``align`` 记录其声明类型，供渲染分隔行 / 工具条使用）。
    - 未闭合的开头行丢弃（按普通内容处理）；其内部合法闭合的嵌套容器仍有效。
    """
    n = len(raws)
    if not enabled or n == 0:
        return [AlignLineState() for _ in range(n)]
    protected = _protected_lines(raws)
    stack: list[_Frame] = []
    open_frames: dict[int, _Frame] = {}
    close_to_open: dict[int, _Frame] = {}
    paired_open: dict[int, int] = {}

    for i in range(n):
        if protected[i]:
            continue
        raw = raws[i]
        opened = parse_open_fence(raw)
        if opened is not None:
            colons, align = opened
            if not stack or colons < stack[-1].colons:
                parent = stack[-1] if stack else None
                frame = _Frame(
                    index=i,
                    colons=colons,
                    align=align,
                    parent=parent.index if parent is not None else -1,
                    parent_colons=parent.colons if parent is not None else 0,
                )
                stack.append(frame)
                open_frames[i] = frame
            continue
        closed = parse_close_fence(raw)
        if closed is not None:
            if stack and closed == stack[-1].colons:
                frame = stack.pop()
                close_to_open[i] = frame
                paired_open[frame.index] = i
            continue

    states = [AlignLineState() for _ in range(n)]
    # 只保留最终配对成功的开头行（未闭合的丢弃）
    active: list[_Frame] = []
    for i in range(n):
        frame = open_frames.get(i)
        if frame is not None and i in paired_open:
            states[i] = AlignLineState(
                role="open",
                align=frame.align,
                colons=frame.colons,
                depth=len(active) + 1,
                partner=paired_open[i],
                parent=frame.parent,
                parent_colons=frame.parent_colons,
            )
            active.append(frame)
            continue
        closed_frame = close_to_open.get(i)
        if closed_frame is not None:
            # 弹出到对应开头行
            while active and active[-1].index != closed_frame.index:
                active.pop()
            if active:
                active.pop()
            states[i] = AlignLineState(
                role="close",
                align=closed_frame.align,
                colons=closed_frame.colons,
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


def align_open_line(align: str, colons: int = MIN_FENCE_COLONS) -> str:
    """生成对齐容器开头行源码（如 ``::: center``）。"""
    return f"{':' * max(colons, MIN_FENCE_COLONS)} {align}"


def align_close_line(colons: int = MIN_FENCE_COLONS) -> str:
    """生成对齐容器闭合行源码（如 ``:::``）。"""
    return ":" * max(colons, MIN_FENCE_COLONS)