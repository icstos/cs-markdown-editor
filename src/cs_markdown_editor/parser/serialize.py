"""文档序列化与 HTML 导出。

依赖项：
- parser.html（markdown_to_html 纯 Python HTML 渲染器）
- parser.block（parse_markdown）
- models（BlockType / Document / SegType）

对外接口：
- serialize(doc: Document) -> str：文档序列化为 Markdown 文本
- to_html(text: str) -> str：Markdown 文本转 HTML（用于导出）
- strip_markdown(text: str) -> str：Markdown 文本转纯文本（去除所有语法标记）

设计要点：
- serialize 直接拼接 line.raw，保证序列化稳定（不依赖 segments 重建）。
- to_html 走纯 Python 渲染器（parser.html），无第三方依赖，与行内解析
  共用同一套语法树，避免编辑器与导出行为分歧。
- strip_markdown 用于 Ctrl+Shift+V 纯文本粘贴：解析 Markdown 后提取可见文本，
  seg.text 已去除行内语法标记（** / * / ` / $ 等），只需跳过块级前缀段
  并对围栏块（CODE/MATH/TABLE/TOC/HR）做特殊处理。
"""

from cs_markdown_editor.models.document import BlockType, Document, SegType
from cs_markdown_editor.parser.block import parse_markdown
from cs_markdown_editor.parser.html import markdown_to_html
from cs_markdown_editor.parser.options import MarkdownExtensions


def serialize(doc: Document) -> str:
    """文档序列化为 Markdown 文本。

    **纯文本文档（`Document.plain`）不需要特例**：它只有一个 CODE 行，且
    `line.raw` 存的就是正文本身（见 `parser.plain`），拼接结果即文件内容。
    反过来，任何"给纯文本套 ``` 围栏"的写法都会把围栏写进 .py / .txt 文件。

    换行符：恒为 "\\n"（模型层的规范形态）。原文件的 CRLF 由保存路径负责
    还原（`app._file_io_ops._text_for_write`），这样撤销快照 / 字数统计 / 导出
    都只面对一种换行，不会出现"快照里带 \\r、再解析回来变成可见字符"。
    """
    return "\n".join(line.raw for line in doc.lines)



def to_html(text: str, *, extensions: MarkdownExtensions | None = None) -> str:
    """Markdown 文本转 HTML（用于导出；扩展语法开关透传给解析器）。"""
    return markdown_to_html(text, extensions=extensions)


def strip_markdown(text: str) -> str:
    """将 Markdown 文本转为纯文本（去除所有语法标记）。

    用于 Ctrl+Shift+V（粘贴为纯文本）：Typora 式行为——剥离所有 Markdown
    语法标记，仅保留可见文本内容。

    规则：
    - 块级前缀段（# / - / >）：跳过，仅保留内容文本
    - 包裹型段（** * ` ~~ == ^ ~ $）：seg.text 已是无标记内容，直接使用
    - 链接 [text](url)：仅保留 text
    - 图片 ![alt](url)：仅保留 alt
    - 围栏块 CODE：保留代码内容（seg.text 已是无 ``` 围栏的纯代码）
    - 围栏块 MATH：保留公式内容（seg.text 已是无 $$ 的 LaTeX）
    - 表格 TABLE：去除 | 分隔符，单元格以 Tab 分隔
    - TOC / HR：跳过（无文本内容）
    """
    if not text:
        return ""
    doc = parse_markdown(text)
    plain_lines: list[str] = []
    for line in doc.lines:
        bt = line.block_type
        if bt in (BlockType.CODE, BlockType.MATH, BlockType.FRONTMATTER):
            # 围栏块：seg.text 已是无围栏标记的纯内容
            plain_lines.append(line.segments[0].text if line.segments else "")
            continue
        if bt in (BlockType.TOC, BlockType.HR, BlockType.ALIGN_FENCE):
            # 目录标记 / 分隔线 / 文本对齐容器分隔行：跳过（无可见文本内容）
            continue
        if bt == BlockType.TABLE:
            # 表格行：去除 | 分隔符，单元格以 Tab 分隔
            row = line.raw.strip()
            if row.startswith("|"):
                row = row[1:]
            if row.endswith("|"):
                row = row[:-1]
            cells = [c.strip() for c in row.split("|")]
            plain_lines.append("\t".join(cells))
            continue
        # 普通行：拼接各段 text（seg.text 已去除行内语法标记）
        plain_parts: list[str] = []
        for seg in line.segments:
            # 跳过块级前缀段（标题 # / 列表 - / 引用 > ）
            if seg.seg_type in (SegType.HEADING_PREFIX, SegType.LIST_PREFIX, SegType.QUOTE_PREFIX):
                continue
            plain_parts.append(seg.text or "")
        plain_lines.append("".join(plain_parts))
    return "\n".join(plain_lines)
