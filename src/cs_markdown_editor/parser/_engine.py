"""parser 包基础设施：块级正则 + 行内包裹器表（纯标准库，无第三方依赖）。

依赖项：
- 标准库 re
- models（SegType）

对外接口：
- _RE_* 正则常量：块级前缀识别
- _INLINE_WRAPPERS：行内语法节点 → (SegType, 包裹器) 映射

设计要点：
- 本模块是 parser 包依赖图的叶子（仅依赖 models + 标准库），
  不导入包内任何子模块，避免循环。
"""

import re

from cs_markdown_editor.models.document import SegType

# ---- 正则：块级前缀识别 ----
_RE_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_RE_UO_LIST = re.compile(r"^(\s*)([-*+])\s+(.*)$")
_RE_O_LIST = re.compile(r"^(\s*)(\d+)\.\s+(.*)$")
_RE_QUOTE = re.compile(r"^>\s?(.*)$")
_RE_HR = re.compile(r"^(\s*)([-*_])\2\2+\s*$")  # --- ** ___ 等
_RE_CODE_FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([\w+-]*)\s*$")
_RE_TASK = re.compile(r"^(\s*)([-*+])\s+\[( |x|X)\]\s+(.*)$")
_RE_MATH_BLOCK = re.compile(r"^\$\$(.+?)\$\$\s*$", re.DOTALL)
_RE_MATH_FENCE = re.compile(r"^\$\$\s*$")  # 块级公式围栏：$$ 独占一行开/闭
_RE_INLINE_MATH = re.compile(r"\$([^$\n]+?)\$")
_RE_TOC = re.compile(r"^\[toc\]\s*$", re.IGNORECASE)
# YAML 前置元数据开闭围栏：--- 独占一行（Obsidian/Pandoc/Jekyll 风格）
# 仅文档首行匹配开启；与 HR（--- ** ___）区分：HR 可在任意位置，frontmatter
# 仅在 i==0 时检测，且必须有配对的关闭围栏。
_RE_FRONTMATTER_FENCE = re.compile(r"^---\s*$")


# 行内 AST 节点类型 -> (SegType, 包裹器) 映射；codespan/link/image 单独处理
# 这些包裹器可任意嵌套组合（如 ***加粗斜体*** = emphasis→strong→text）
_INLINE_WRAPPERS: dict[str, tuple[SegType, str]] = {
    "strong": (SegType.STRONG, "**"),
    "emphasis": (SegType.EMPHASIS, "*"),
    "strikethrough": (SegType.STRIKE, "~~"),
    "mark": (SegType.HIGHLIGHT, "=="),
    "superscript": (SegType.SUPERSCRIPT, "^"),
    "subscript": (SegType.SUBSCRIPT, "~"),
}
