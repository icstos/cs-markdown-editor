"""段落间距（settings.paragraph_spacing）：段落与段落之间额外留出的垂直空白。

口径（唯一真相：渲染 / 命中 / 滚动估算 / 布局缓存共用本模块）：

- 「行高」（settings.line_height）管一段文字**内部**的行距（含软换行后的各行）。
- 「段间距」（settings.paragraph_spacing）管**段落块之间**额外留出的空白：
  每个段落块的上、下各加一半（`段间距 × 正文字号 × 行高 / 2`），相邻两块之间
  合计正好空出「段间距 × 正文单行行高」的距离。
  默认 0.0 = 不留额外空白（与未开放本设置之前逐像素一致）；需要段落间留白时
  在「设置 → 外观 → 字体与排版 → 段间距」里调大。
- 一个「段落块」= 一个行块（正文 / 标题 / 引用 / 代码块 / 公式 / 目录 /
  属性卡 / 分隔线）。**连续引用行**、**整张提示卡**、**同一个列表的连续列表项**
  各算一个块（块内不加，否则引用条 / 卡片底色 / 列表会被切断）；**空行**本身就是
  段落之间的空白，不再加；表格由 TableView 自管留白，不参与（它两侧的段落各贡献一半）。
- 基准是「正文单行行高」（正文字号 × 行高）：段间距与字号 / 行高 / 界面缩放联动。
- 判定按**可见**行做：收起的对齐容器标签行、收起的提示卡正文行不参与（它们不占行，
  否则「同一块」会被不可见的行误判成跨块）。

对外接口：
- PARAGRAPH_SPACING_SETTING_KEY：设置键名（settings.json / 设置面板唯一来源）
- DEFAULT_PARAGRAPH_SPACING / MIN_PARAGRAPH_SPACING / MAX_PARAGRAPH_SPACING /
  PARAGRAPH_SPACING_STEP：默认值、取值范围与滑杆步长
- normalize_paragraph_spacing(value) -> float：任意输入 → 合法段间距（1 位小数）
- paragraph_spacing_from_settings(settings) -> float：从设置字典取值（缺键 / 非法回退默认）
- block_gap_px(paragraph_spacing, body_font_size, line_height) -> float：两块之间的空白（px）
- same_visual_block(prev_line, line) -> bool：两行是否属于同一个视觉块
- block_padding_extra(lines, li, paragraph_spacing, body_font_size, line_height, zero_height=None)
  -> tuple[float, float]：该行额外增加的 (上, 下) 内边距（px）
"""

import math
from collections.abc import Callable, Sequence
from typing import Any

from cs_text_editor.models.document import BlockType, Line

PARAGRAPH_SPACING_SETTING_KEY: str = "paragraph_spacing"
# 默认 0.0 = 不留额外空白（与未开放本设置之前逐像素一致）：默认排版不做改动，
# 想要段落间留白由用户在设置里自己调（滑杆 0.0–2.0 行，0.1 一档）。
# 列表 / 连续引用 / 提示卡内恒不空（同一个视觉块），调大也不会把列表拉松。
DEFAULT_PARAGRAPH_SPACING: float = 0.0
MIN_PARAGRAPH_SPACING: float = 0.0
MAX_PARAGRAPH_SPACING: float = 2.0
PARAGRAPH_SPACING_STEP: float = 0.1

# 整张表格由 TableView 一个控件承载（自管留白、不上报尺寸），不参与段间距的逐行加白：
# 它两侧的段落各贡献一半，表格自身的上下留白由 `_TB_H` / 组高公式负责。
_NO_EXTRA_BLOCK_TYPES = frozenset({BlockType.BLANK, BlockType.TABLE})

# 列表块类型：同一个列表的连续列表项算一个视觉块（项与项之间不空段间距）。
_LIST_BLOCK_TYPES = frozenset({BlockType.LIST_UO, BlockType.LIST_O})


def normalize_paragraph_spacing(value: object) -> float:
    """任意输入 → 合法段间距（1 位小数，钳制到 [MIN, MAX]）。

    非数值 / NaN / 无穷回退默认值：设置文件可被手改成任何东西，读取端不能抛。
    """
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_PARAGRAPH_SPACING
    if not math.isfinite(number):
        return DEFAULT_PARAGRAPH_SPACING
    clamped = min(max(number, MIN_PARAGRAPH_SPACING), MAX_PARAGRAPH_SPACING)
    return round(clamped, 1)


def paragraph_spacing_from_settings(settings: dict[str, Any] | None) -> float:
    """从设置字典读段间距（缺键 / 非字典 / 非法值回退默认值）。"""
    if not isinstance(settings, dict):
        return DEFAULT_PARAGRAPH_SPACING
    return normalize_paragraph_spacing(settings.get(PARAGRAPH_SPACING_SETTING_KEY))


def block_gap_px(paragraph_spacing: float, body_font_size: float, line_height: float) -> float:
    """相邻两个段落块之间额外空出的总高度（px）= 段间距（行）× 正文字号 × 行高。"""
    if paragraph_spacing <= 0:
        return 0.0
    return round(paragraph_spacing * body_font_size * line_height, 2)


def same_visual_block(prev_line: Line, line: Line) -> bool:
    """两行是否属于同一个视觉块（块内不加段间距）。

    三种「多行一块」的情形：连续引用行（共用左侧强调条与底色）、
    同一张提示卡的连续行（共用卡片底色，卡片在头尾才有圆角）、
    同一个列表的连续列表项（列表是一个块，项间按行距排、不空段间距）。
    """
    prev_card = bool(getattr(prev_line, "callout_role", ""))
    cur_card = bool(getattr(line, "callout_role", ""))
    if prev_card != cur_card:
        return False  # 提示卡与普通引用不是同一块
    if cur_card:
        return True  # 提示卡内：连续行同属一张卡
    if prev_line.block_type == BlockType.QUOTE and line.block_type == BlockType.QUOTE:
        return True
    # 同一个列表：同类列表项连续（无序 / 有序分别成块；嵌套项也是同类）
    return (
        prev_line.block_type in _LIST_BLOCK_TYPES
        and line.block_type == prev_line.block_type
    )


def _visible_neighbor(
    lines: Sequence[Line],
    start: int,
    step: int,
    zero_height: Callable[[int], bool] | None,
) -> int | None:
    """从 start 起沿 step 方向找第一个**可见**（非零高）行的下标；找不到返回 None。"""
    i = start
    while 0 <= i < len(lines):
        if zero_height is None or not zero_height(i):
            return i
        i += step
    return None


def block_padding_extra(
    lines: Sequence[Line],
    li: int,
    paragraph_spacing: float,
    body_font_size: float,
    line_height: float,
    zero_height: Callable[[int], bool] | None = None,
) -> tuple[float, float]:
    """该行在段间距下额外增加的 (上, 下) 内边距（px）；默认 0.0 即不加。

    zero_height：该行是否「渲染态不占行」（收起的对齐标签行 / 收起的提示卡正文行），
    判定与渲染 / 行高估算 / 布局缓存同一口径；不传时按「所有行可见」处理。
    """
    if paragraph_spacing <= 0 or not (0 <= li < len(lines)):
        return (0.0, 0.0)
    if zero_height is not None and zero_height(li):
        return (0.0, 0.0)
    line = lines[li]
    if line.block_type in _NO_EXTRA_BLOCK_TYPES:
        return (0.0, 0.0)
    half = block_gap_px(paragraph_spacing, body_font_size, line_height) / 2
    prev_i = _visible_neighbor(lines, li - 1, -1, zero_height)
    next_i = _visible_neighbor(lines, li + 1, 1, zero_height)
    top = 0.0 if prev_i is not None and same_visual_block(lines[prev_i], line) else half
    bottom = 0.0 if next_i is not None and same_visual_block(line, lines[next_i]) else half
    return (top, bottom)
