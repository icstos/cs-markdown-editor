"""自定义文本对齐扩展语法：标记组合 ↔ 对齐方式（纯标准库、无项目内依赖）。

语法（四种标记组合一一对应四种对齐方式）::

    左对齐      :<文字<:
    右对齐      :>文字>:
    两端对齐    :<文字>:
    居中对齐    :>文字<:

设计要点：
- 本模块只声明「标记组合 → 对齐方式」这一份唯一真相，解析器、段渲染、
  选区工具条、HTML 导出都从这里取映射，避免多处硬编码漂移。
- 对齐是**行级（段落级）**属性：当一行的内容被一对对齐标记完整包裹时，
  该行按对应方式对齐；标记内部照常解析全部行内 Markdown 语法。
- ``ALIGN_ORDER`` 同时作为工具条按钮顺序与展示顺序。
"""

from __future__ import annotations

from typing import Final

#: 对齐方式（内部规范名，与 CSS text-align 值一致，便于 HTML 导出直接复用）。
ALIGN_LEFT: Final = "left"
ALIGN_RIGHT: Final = "right"
ALIGN_JUSTIFY: Final = "justify"
ALIGN_CENTER: Final = "center"

#: 工具条 / 展示顺序（左 → 右 → 两端 → 居中）。
ALIGN_ORDER: Final[tuple[str, ...]] = (
    ALIGN_LEFT,
    ALIGN_RIGHT,
    ALIGN_JUSTIFY,
    ALIGN_CENTER,
)

#: 对齐方式 → (开头标记, 结尾标记)。
ALIGN_SYNTAX: Final[dict[str, tuple[str, str]]] = {
    ALIGN_LEFT: (":<", "<:"),
    ALIGN_RIGHT: (":>", ">:"),
    ALIGN_JUSTIFY: (":<", ">:"),
    ALIGN_CENTER: (":>", "<:"),
}

#: (开头标记, 结尾标记) → 对齐方式（解析闭合时查表）。
ALIGN_BY_PAIR: Final[dict[tuple[str, str], str]] = {
    markers: align for align, markers in ALIGN_SYNTAX.items()
}

#: 对齐方式 → 中文名（设置子项 / 工具条 tooltip 共用）。
ALIGN_LABELS: Final[dict[str, str]] = {
    ALIGN_LEFT: "左对齐",
    ALIGN_RIGHT: "右对齐",
    ALIGN_JUSTIFY: "两端对齐",
    ALIGN_CENTER: "居中对齐",
}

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

#: 开头标记 / 结尾标记字符集合（解析器主正则与归位用）。
OPEN_MARKERS: Final[tuple[str, ...]] = (":<", ":>")
CLOSE_MARKERS: Final[tuple[str, ...]] = ("<:", ">:")


def alignment_for_markers(open_marker: str, close_marker: str) -> str | None:
    """给定开头与结尾标记，返回对应对齐方式；非法组合返回 None。"""
    return ALIGN_BY_PAIR.get((open_marker, close_marker))