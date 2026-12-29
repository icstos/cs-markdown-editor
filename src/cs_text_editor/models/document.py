"""文档状态模型：三级状态管理（文档 / 行 / 文本段）。

依赖项：
- 标准库 dataclasses、enum
- cs-ui（`@ui.observable` 装饰器，经 `ui` 门面透传 flet 声明式原语）

对外接口：
- SegType：段（Span）类型枚举（StrEnum）
- BlockType：行（Block）类型枚举（StrEnum）
- Segment：行内的一个子文本段（@ui.observable dataclass）
- Line：文档中的一行（@ui.observable dataclass）
- Document：整个文档（@ui.observable dataclass）

设计要点：
- Segment：行内的一个子文本段，对应最小可编辑单元（一段纯文本、加粗、斜体、
  行内代码、链接、图片，以及块级前缀如 `# `、`- `、`> `）。
- Line：文档中的一行，持有块类型与有序的 Segment 列表。
- Document：整个文档，持有行列表与文件元信息。

三者均用 @ui.observable 装饰，字段变更会自动触发依赖组件重绘，
符合 UI = f(state) 的声明式范式。

段类型与块类型使用 StrEnum（Python 3.11+）分组管理，兼顾类型安全与字符串兼容。
"""

import itertools
from dataclasses import dataclass, field
from enum import StrEnum

import ui
from ui import ObservableList


class SegType(StrEnum):
    """段（Span）类型。"""

    TEXT = "text"  # 普通文本
    STRONG = "strong"  # **加粗**
    EMPHASIS = "emphasis"  # *斜体*
    CODESPAN = "codespan"  # `行内代码`
    LINK = "link"  # [文本](url)
    IMAGE = "image"  # ![alt](url) / <img src alt width height>
    STRIKE = "strikethrough"  # ~~删除线~~
    HIGHLIGHT = "highlight"  # ==高亮==
    SUPERSCRIPT = "superscript"  # ^上标^
    SUBSCRIPT = "subscript"  # ~下标~
    ALIGN_DIV = "align_div"  # 块级文本对齐 HTML 标签行（<div align="…"> / </div>）
    INLINE_MATH = "inline_math"  # $...$ 行内公式

    # 块级前缀段（也作为 Segment，统一参与"点击即编辑"）
    HEADING_PREFIX = "heading_prefix"  # "# " ~ "###### "
    LIST_PREFIX = "list_prefix"  # "- " / "* " / "1. "
    QUOTE_PREFIX = "quote_prefix"  # "> "

    # 代码块整段（一个代码块作为一个编辑单元）
    CODE = "code"
    # 行间公式整段（$$...$$ 作为一个编辑单元）
    MATH = "math"


class BlockType(StrEnum):
    """行（Block）类型。"""

    PARAGRAPH = "paragraph"
    HEADING = "heading"
    LIST_UO = "list_unordered"
    LIST_O = "list_ordered"
    QUOTE = "quote"
    CODE = "code_block"
    TABLE = "table"
    HR = "hr"
    MATH = "math"  # $$...$$ 行间公式
    TOC = "toc"  # [toc] 目录
    FRONTMATTER = "frontmatter"  # YAML 前置元数据 ---...---
    ALIGN_DIV = "align_div"  # 块级文本对齐 HTML 标签行（可编辑，不是围栏岛）
    BLANK = "blank"


@dataclass
@ui.observable
class Segment:
    """行内的一个子文本段。

    seg_type：段类型
    raw：该段的原生 Markdown 源码，如 "**world**"
    text：渲染显示文本，如 "world"
    url：链接/图片地址
    level：heading 级别 / 列表缩进
    marks：组合格式标记（SegType 元组），如 (EMPHASIS, STRONG) 表示 ***加粗斜体***
    image_width / image_height：HTML <img> 的 width / height 属性（0 = 未指定，
        由原图尺寸或比例推算；仅 IMAGE 段使用）
    """

    seg_type: SegType = SegType.TEXT
    raw: str = ""
    text: str = ""
    url: str = ""
    level: int = 0
    marks: tuple = ()
    image_width: int = 0
    image_height: int = 0


# 行身份发放器：单进程内单调递增，行被删除后其 uid 也不会再被复用
# （`id(obj)` 会在对象释放后被复用，而控件 key / 缓存若按 id 记录，就会把
#  新行认成旧行）。uid 让「身份」可读、可断言、可复算。
_LINE_UIDS = itertools.count(1)


@dataclass
@ui.observable
class Line:
    """文档中的一行。

    block_type：块类型
    raw：整行原生源码（序列化用）
    segments：有序段列表
    level：heading 级别 / 列表缩进
    lang：代码块语言标识
    ordered：有序列表标记
    task：是否为任务列表项（- [ ] / - [x]）
    checked：任务是否已勾选
    uid：行的**身份**（进程内唯一、永不复用）。

    uid 存在的唯一理由：行号会漂移，身份不会。在光标处分行会让它后面每一行的
    行号 +1，若把行号当身份（控件 key / memo prop），一次回车就让整屏行重建；
    正确做法是「身份 = uid、位置 = 事件时刻现查」（见 utils.line_index）。
    它不参与 `==`（compare=False）——两行内容相同就是相同，与身份无关；
    也不进 repr，避免日志噪声。
    """

    block_type: BlockType = BlockType.PARAGRAPH
    raw: str = ""
    segments: list[Segment] = field(default_factory=list)
    level: int = 0
    lang: str = ""
    ordered: bool = False
    task: bool = False
    checked: bool = False
    # ---- 块级文本对齐（<div align="…"> 容器）上下文，由解析器 / 编辑器现算 ----
    # text_align：本行（内容行）生效的对齐方式（left/center/right/justify），""=未对齐；
    # align_role / align_kind：对齐标签行（open/close）的角色与对齐方式。
    # 这些字段不参与相等比较（上下文随文档其它行变化，不应影响行自身身份判断）。
    text_align: str = field(default="", compare=False)
    align_role: str = field(default="", compare=False)
    align_kind: str = field(default="", compare=False)
    # 对齐容器「空容器」：成对的开头 / 闭合标签行紧邻（中间没有任何内容行）。
    # 空容器在渲染态不收起（显示源码行），否则块消失、用户无从发现。
    align_empty: bool = field(default=False, compare=False)
    # 配对标签行下标（开头行 → 闭合行；闭合行 → 开头行；其余 -1）。
    # 光标进入任一标签行时，配对的另一行一并展开显示源码（容器语法成对完整可见）。
    align_partner: int = field(default=-1, compare=False)
    # ---- 提示卡（GitHub callout）上下文，由 `parser.block.apply_callout_context` 整篇现算 ----
    # callout_kind：所属提示卡类型（note/tip/important/warning/caution），""=不是提示卡；
    # callout_role："header"=卡片首行（[!type] 标题行）/ "body"=正文行 / ""=非提示卡；
    # callout_title：首行的自定义标题（""=用类型默认标题）；
    # callout_fold：首行类型后的 `-`（默认折叠）；
    # callout_header_uid：所属提示卡首行的行 uid（折叠状态键）；
    # callout_owner：所属提示卡首行的行下标；
    # callout_end：首行记录卡片末行下标；
    # callout_last：本行是否卡片末行（底部圆角 / 外侧间距）。
    # 提示卡正文行支持行级语法嵌套：嵌套标题 / 列表时 block_type 为内层块类型
    # （HEADING / LIST_UO / LIST_O），segments[0] 仍是外层 QUOTE_PREFIX 段。
    # 这些字段不参与相等比较（上下文随文档其它行变化，不应影响行自身身份判断）。
    callout_kind: str = field(default="", compare=False)
    callout_role: str = field(default="", compare=False)
    callout_title: str = field(default="", compare=False)
    callout_fold: bool = field(default=False, compare=False)
    callout_header_uid: int = field(default=-1, compare=False)
    callout_owner: int = field(default=-1, compare=False)
    callout_end: int = field(default=-1, compare=False)
    callout_last: bool = field(default=False, compare=False)
    uid: int = field(default_factory=lambda: next(_LINE_UIDS), compare=False, repr=False)

@dataclass
@ui.observable
class Document:
    """整个文档。

    lines：行列表
    file_path：关联的文件绝对路径（未保存时为 None）
    dirty：是否有未保存修改
    plain：是否为「纯文本文档」。True 时整篇文档就是 **一个 CODE 行**，
        渲染成单个代码块（语法高亮按扩展名判定），序列化直接输出正文本身
        （不套 ``` 围栏）——见 parser.plain 与 views.code_block。
    eol：原文件的换行符（"\\n" / "\\r\\n"）。只用于纯文本文档保存时还原；
        编辑器内部一律用 "\\n"。
    encoding：原文件的字符编码（"utf-8" / "gb18030" / "utf-8-sig" / "utf-16"）。
        同样只用于纯文本文档保存时还原：GBK 的 .py 里若写着
        `# -*- coding: gbk -*-`，按 UTF-8 写回会让 Python 直接判语法错误。
    """

    lines: list[Line] = field(default_factory=list)
    file_path: str | None = None
    dirty: bool = False
    plain: bool = False
    eol: str = "\n"
    encoding: str = "utf-8"


# ---------------------------------------------------------------------------
# 批量构造快速路径（整篇解析 / 行重建专用）
# ---------------------------------------------------------------------------
#
# 背景：`@ft.observable` 的 `Observable.__setattr__` 每次赋值都要走
# `_wrap_if_collection` → `value_equal` → `_notify`，而 `_notify` 即便
# **没有任何监听者**也会迭代 WeakSet 并自增版本号。整篇解析要构造
# 「行数 × 段数 × 字段数」个对象，实测解析 3 千行文档有 20 万次 `__setattr__`、
# 6 万次 `_notify`，**observable 通知机制占解析总耗时 57%**（cProfile）。
#
# 这些通知在解析期是纯浪费：解析发生在文档挂载之前，此时 Document/Line
# 上不可能存在监听者（监听由 flet 组件渲染时经 ObservableSubscription 建立）。
#
# 因此下面的构造器用 `object.__setattr__` 直写 `__dict__`，跳过通知链路，
# 但**产出的对象与常规构造完全同构**（`segments` / `lines` 仍是
# `ObservableList`，字段值一致），后续编辑期的可观察语义不受影响。
# 这与 `parser/reparse.py::reparse_line_atomic` 已在用的做法同源
# （该函数同样是 `object.__setattr__` + 末尾单次 notify）。
#
# 实测（3 千行混合文档）：30k 个 Segment 常规构造 206ms → 快速构造 36ms（5.7×）。


def new_segment(
    seg_type: SegType = SegType.TEXT,
    raw: str = "",
    text: str = "",
    url: str = "",
    level: int = 0,
    marks: tuple = (),
    image_width: int = 0,
    image_height: int = 0,
) -> Segment:
    """快速构造 Segment（跳过 observable 逐字段通知，见本节说明）。"""
    obj = Segment.__new__(Segment)
    _sa = object.__setattr__
    _sa(obj, "seg_type", seg_type)
    _sa(obj, "raw", raw)
    _sa(obj, "text", text)
    _sa(obj, "url", url)
    _sa(obj, "level", level)
    _sa(obj, "marks", marks)
    _sa(obj, "image_width", image_width)
    _sa(obj, "image_height", image_height)
    return obj


def new_line(
    block_type: BlockType = BlockType.PARAGRAPH,
    raw: str = "",
    segments: list[Segment] | tuple[Segment, ...] = (),
    level: int = 0,
    lang: str = "",
    ordered: bool = False,
    task: bool = False,
    checked: bool = False,
) -> Line:
    """快速构造 Line（跳过 observable 逐字段通知，见本节说明）。

    `segments` 仍包装为 `ObservableList`（归属本行），与常规构造的字段类型
    逐一对齐——编辑期 `line.segments` 的赋值/替换语义因此完全不变。
    """
    obj = Line.__new__(Line)
    _sa = object.__setattr__
    _sa(obj, "block_type", block_type)
    _sa(obj, "raw", raw)
    _sa(obj, "level", level)
    _sa(obj, "lang", lang)
    _sa(obj, "ordered", ordered)
    _sa(obj, "task", task)
    _sa(obj, "checked", checked)
    _sa(obj, "text_align", "")
    _sa(obj, "align_role", "")
    _sa(obj, "align_kind", "")
    _sa(obj, "align_empty", False)
    _sa(obj, "align_partner", -1)
    _sa(obj, "callout_kind", "")
    _sa(obj, "callout_role", "")
    _sa(obj, "callout_title", "")
    _sa(obj, "callout_fold", False)
    _sa(obj, "callout_header_uid", -1)
    _sa(obj, "callout_owner", -1)
    _sa(obj, "callout_end", -1)
    _sa(obj, "callout_last", False)
    _sa(obj, "uid", next(_LINE_UIDS))
    _sa(obj, "segments", ObservableList(obj, "segments", segments))
    return obj


def new_document(
    lines: list[Line] | None = None,
    file_path: str | None = None,
    dirty: bool = False,
    plain: bool = False,
    eol: str = "\n",
    encoding: str = "utf-8",
) -> Document:
    """快速构造 Document（跳过 observable 逐字段通知，见本节说明）。

    `lines` 仍包装为 `ObservableList`：编辑器大量使用
    `document.lines.insert / __setitem__ / __delitem__` 原地变更，
    依赖其 `_touch()` 触发重渲染，类型必须与常规构造一致。
    """
    obj = Document.__new__(Document)
    _sa = object.__setattr__
    _sa(obj, "lines", ObservableList(obj, "lines", lines or []))
    _sa(obj, "file_path", file_path)
    _sa(obj, "dirty", dirty)
    _sa(obj, "plain", plain)
    _sa(obj, "eol", eol)
    _sa(obj, "encoding", encoding)
    return obj
