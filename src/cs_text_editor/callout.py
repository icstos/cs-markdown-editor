"""GitHub 风格提示卡（Callout）语法：``> [!NOTE]``（纯标准库，无 UI 依赖）。

语法（写在引用块首行的 ``[!类型]``，其余引用行是卡片内容）::

    > [!note]
    > 这是一张 note 提示卡。

    > [!tip] 标题可以自定义
    > `[!tip]` 后面的文字会成为卡片标题。

    > [!warning]- 这张卡默认收起
    > 类型后面跟 `-` 表示默认折叠。

规则：
- 类型关键词五个：``note`` / ``tip`` / ``important`` / ``warning`` / ``caution``，
  大小写不敏感，解析后归一为小写；
- 必须是**引用块首行**（前一行不是引用行）且引用层级为 1 才会被识别为提示卡；
  其余行（以及未识别类型的行）按普通内容 / 普通引用保留；
- ``[!类型]`` 之后可直接跟 ``-`` 表示默认折叠，再往后的文字（去除首尾空白）
  即自定义标题；标题为空时使用类型名（``Note`` / ``Tip`` / ``Important`` /
  ``Warning`` / ``Caution``）作为默认标题；
- 提示卡正文行支持**行级语法嵌套**：``> # 标题`` / ``> - 列表`` / ``> 1. 有序`` /
  ``> - [ ] 任务`` 会按嵌套的行级块类型渲染（标题字号 / 列表标记 / 任务复选框），
  ``line.block_type`` 为内层块类型、``segments[0]`` 仍保留外层引用前缀段；
  其余内容（普通正文 / 围栏 / 分隔线等）仍按普通引用正文渲染；
- 提示卡是**渲染层语义**：行源码与序列化结果完全不变（``line.raw`` 始终是原文）；
  折叠只是阅读状态（不写回文件）。

设计要点：
- 本模块是提示卡语法解析 / 默认标题 / 折叠状态换算的**唯一真相**：解析器
  （``parser.block.apply_callout_context``）、渲染层、HTML 导出、编辑器状态
  共用同一组纯函数，各端口径一致、可单测、可复算；
- 折叠状态存储值统一为 ``(fold_default, collapsed)`` 二元组：只有当记录时的
  ``fold_default`` 与当前行一致才生效（用户删掉 / 加上 ``-`` 后自动回落到新
  默认值，不会带着过期翻转状态）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:  # pragma: no cover - 仅类型标注用，运行期零依赖
    from cs_text_editor.models.document import Line

# ---- 类型 ----

CALLOUT_NOTE: Final = "note"
CALLOUT_TIP: Final = "tip"
CALLOUT_IMPORTANT: Final = "important"
CALLOUT_WARNING: Final = "warning"
CALLOUT_CAUTION: Final = "caution"

#: 支持的类型（规范名，解析后统一小写）。
CALLOUT_KINDS: Final[tuple[str, ...]] = (
    CALLOUT_NOTE,
    CALLOUT_TIP,
    CALLOUT_IMPORTANT,
    CALLOUT_WARNING,
    CALLOUT_CAUTION,
)

#: 类型 → 默认标题（未自定义标题时显示，GitHub 风格首字母大写）。
CALLOUT_LABELS: Final[dict[str, str]] = {
    CALLOUT_NOTE: "Note",
    CALLOUT_TIP: "Tip",
    CALLOUT_IMPORTANT: "Important",
    CALLOUT_WARNING: "Warning",
    CALLOUT_CAUTION: "Caution",
}

#: 首行标记正则：``[!type]`` + 可选折叠符 ``-`` + 可选标题（已置于引用内容内）。
CALLOUT_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"^\[!(?P<kind>note|tip|important|warning|caution)\](?P<fold>-)?[ \t]*(?P<title>.*)$",
    re.IGNORECASE,
)

# ---- 几何常量（渲染 / 测量共用；与 HTML 导出无关）----

#: 卡片左侧强调条宽度（px）。
CALLOUT_BAR_WIDTH: Final = 4
#: 卡片内容左内边距（px）：与强调条相加 = 15，与引用缩进同宽。
CALLOUT_PAD_LEFT: Final = 11
#: 卡片内容右内边距（px）。
CALLOUT_PAD_RIGHT: Final = 12
#: 卡片内正文的文本区左缩进（px）：`左侧强调条 + 左内边距`。
CALLOUT_INDENT: Final = CALLOUT_BAR_WIDTH + CALLOUT_PAD_LEFT
#: 卡片与相邻正文之间的透明间距（px）：仅卡片顶部 / 底部外侧。
CALLOUT_MARGIN: Final = 8
#: 标题行内边距（px）。
CALLOUT_HEADER_PAD_TOP: Final = 10
CALLOUT_HEADER_PAD_BOTTOM: Final = 4
#: 卡片末尾（最后一行）内边距（px）。
CALLOUT_CARD_PAD_BOTTOM: Final = 10
#: 正文行内边距（px）。
CALLOUT_BODY_PAD_V: Final = 2


@dataclass(frozen=True, slots=True)
class CalloutHeader:
    """提示卡首行解析结果。"""

    kind: str  # 类型规范名（小写）
    title: str  # 自定义标题（"" 表示用默认标题）
    folded: bool  # 类型后是否紧跟 `-`（默认折叠）


def parse_callout_header(content: str) -> CalloutHeader | None:
    """解析引用内容首行的提示卡标记。

    ``content`` 是去掉 `> ` 前缀后的行内容；首尾空白忽略。不是提示卡首行时
    返回 ``None``（调用方按普通引用处理）。
    """
    match = CALLOUT_HEADER_RE.match(content.strip())
    if match is None:
        return None
    return CalloutHeader(
        kind=match.group("kind").lower(),
        title=match.group("title").strip(),
        folded=match.group("fold") is not None,
    )


def format_callout_header(
    kind: str, title: str = "", *, folded: bool = False
) -> str:
    """把提示卡首行格式化为规范语法（``[!kind]- title``）。

    非法类型抛 ``ValueError``；``title`` 为空时省略标题部分。
    """
    normalized = (kind or "").strip().lower()
    if normalized not in CALLOUT_KINDS:
        raise ValueError(f"未知提示卡类型：{kind!r}")
    marker = "[!" + normalized + "]" + ("-" if folded else "")
    text = (title or "").strip()
    return f"{marker} {text}" if text else marker


def callout_label(kind: str) -> str:
    """类型 → 展示名（未知类型原样返回）。"""
    return CALLOUT_LABELS.get(kind, kind)


# ---- 折叠状态换算 ----


def resolve_collapsed(
    fold_default: bool, state: tuple[bool, bool] | None
) -> bool:
    """由默认折叠标记与用户翻转记录算出当前是否收起。

    ``state`` = ``(记录时的 fold_default, 用户设置的 collapsed)``；记录时的默认
    值与当前默认值不一致（用户改了 ``-`` 标记）时丢弃记录，回退到新默认值。
    """
    if state is not None and state[0] == fold_default:
        return bool(state[1])
    return bool(fold_default)


def toggle_collapsed_state(
    fold_default: bool, current_collapsed: bool
) -> tuple[bool, bool]:
    """点击标题后的新状态记录：``(当前 fold_default, 取反后的 collapsed)``。"""
    return (bool(fold_default), not bool(current_collapsed))


# ---- 整篇提示卡上下文（供解析 / 渲染 / 测量共用）----


def _callout_end(lines: Sequence[Line], header_idx: int) -> int:
    """提示卡末行下标（越界时钳到文档末行）。"""
    header = lines[header_idx]
    end = int(getattr(header, "callout_end", -1))
    if end < header_idx:
        end = header_idx
    return min(end, len(lines) - 1)


def effective_collapsed(
    lines: Sequence[Line],
    header_idx: int,
    *,
    cursor_li: int | None = None,
    flips: Mapping[int, tuple[bool, bool]] | None = None,
    search_hits: Mapping[int, object] | None = None,
    in_diff_view: bool = False,
) -> bool:
    """该提示卡当前是否处于（可见的）收起态。

    收起 = 默认折叠 + 用户翻转记录，且以下"临时展开"条件都不成立：
    - 光标在卡片正文行上（键盘 / 点击进入正文 → 自动展开供编辑）；
    - 对比视图（diff 需要左右逐行对齐）；
    - 卡片正文里有搜索命中（需要露出命中高亮）。
    仍在标题行上的光标不算（在标题行点击 / 编辑不应把正文强制展开）。
    """
    if not (0 <= header_idx < len(lines)):
        return False
    header = lines[header_idx]
    if getattr(header, "callout_role", "") != "header":
        return False
    state = (
        flips.get(int(getattr(header, "callout_header_uid", -1)))
        if flips
        else None
    )
    collapsed = resolve_collapsed(bool(getattr(header, "callout_fold", False)), state)
    if not collapsed:
        return False
    if in_diff_view:
        return False
    end = _callout_end(lines, header_idx)
    if cursor_li is not None and header_idx < cursor_li <= end:
        return False
    if search_hits:
        for index in range(header_idx + 1, end + 1):
            if index in search_hits:
                return False
    return True


def is_hidden_callout_body(
    lines: Sequence[Line],
    li: int,
    *,
    cursor_li: int | None = None,
    flips: Mapping[int, tuple[bool, bool]] | None = None,
    search_hits: Mapping[int, object] | None = None,
    in_diff_view: bool = False,
) -> bool:
    """``li`` 行是否为收起的提示卡正文行（收起的正文行不渲染、高度 0）。

    O(1) 单行判断：正文行记录所属提示卡首行下标（``callout_owner``），
    直接向首行求当前收起态，不做整篇扫描（滚动高度估算热路径调用）。
    """
    if not (0 <= li < len(lines)):
        return False
    line = lines[li]
    if getattr(line, "callout_role", "") != "body":
        return False
    owner = int(getattr(line, "callout_owner", -1))
    if not (0 <= owner < len(lines)):
        return False
    return effective_collapsed(
        lines,
        owner,
        cursor_li=cursor_li,
        flips=flips,
        search_hits=search_hits,
        in_diff_view=in_diff_view,
    )


def collapse_view(
    lines: Sequence[Line],
    *,
    cursor_li: int | None = None,
    flips: Mapping[int, tuple[bool, bool]] | None = None,
    search_hits: Mapping[int, object] | None = None,
    in_diff_view: bool = False,
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """整篇提示卡的收起视图：``(收起的首行下标们, 被隐藏的正文行下标们)``。

    单一判据出口：装配层（跳过正文控件）、高度缓存失效签名与编辑器状态
    共用这一份结果，保证渲染 / 滚动 / 测量口径一致。
    """
    headers: list[int] = []
    hidden: list[int] = []
    for index, line in enumerate(lines):
        if getattr(line, "callout_role", "") != "header":
            continue
        if not effective_collapsed(
            lines,
            index,
            cursor_li=cursor_li,
            flips=flips,
            search_hits=search_hits,
            in_diff_view=in_diff_view,
        ):
            continue
        headers.append(index)
        end = _callout_end(lines, index)
        hidden.extend(range(index + 1, end + 1))
    return tuple(headers), tuple(hidden)


def callout_outer_padding(line: Line) -> tuple[float, float]:
    """行外侧透明间距 ``(top, bottom)``（渲染层 ``wrap_block`` 使用）。

    只在卡片首行上方、卡片末行下方留透明间距，卡片内部各行之间为 0，保证
    卡片底色连续。
    """
    role = getattr(line, "callout_role", "")
    if not role:
        return (0.0, 0.0)
    top = float(CALLOUT_MARGIN) if role == "header" else 0.0
    bottom = (
        float(CALLOUT_MARGIN) if getattr(line, "callout_last", False) else 0.0
    )
    return (top, bottom)


def callout_total_padding(line: Line) -> tuple[float, float]:
    """行上下总内边距 ``(top, bottom)``（行高估算 / 命中测试使用）。

    = 外侧透明间距 + 卡片内部上下内边距。测量层只看总量，渲染层再拆成
    "外侧（wrap_block）+ 内侧（卡片容器）"两段，两边合计逐项相等。
    """
    role = getattr(line, "callout_role", "")
    if not role:
        return (0.0, 0.0)
    is_last = bool(getattr(line, "callout_last", False))
    if role == "header":
        top = CALLOUT_MARGIN + CALLOUT_HEADER_PAD_TOP
        bottom = (
            CALLOUT_MARGIN + CALLOUT_CARD_PAD_BOTTOM
            if is_last
            else CALLOUT_HEADER_PAD_BOTTOM
        )
        return (float(top), float(bottom))
    top = float(CALLOUT_BODY_PAD_V)
    bottom = (
        float(CALLOUT_MARGIN + CALLOUT_CARD_PAD_BOTTOM)
        if is_last
        else float(CALLOUT_BODY_PAD_V)
    )
    return (top, bottom)
