"""剪贴板 Markdown 粘贴规范化（纯函数，无 UI 依赖）。

外部编辑器（VS Code / Typora / 浏览器等）复制的 Markdown 通常按标准文档习惯
用空行分隔标题、段落、列表等块；本项目是所见即所得的行模型——段间距由排版设置
承担，空行会被解析成真实的空段落（界面上表现为异常多出的空行，尤其是在标题
和段落之后）。粘贴前把「仅作块分隔的空行」收紧掉，围栏块内部的空行保持原样。

规则：
- CRLF / CR 统一为 LF；
- 代码围栏（``` / ~~~）、块级公式围栏（独占一行的 $$）与首行 YAML frontmatter
  内部原样保留（含空行）；
- 围栏外的空行（含仅空白行）全部删除，非空行保持原顺序与内容。
"""

from __future__ import annotations

import re

_RE_CODE_FENCE = re.compile(r"^\s*([`~]{3,})")
_RE_MATH_FENCE = "$$"
_RE_FRONTMATTER_FENCE = "---"


def _is_code_fence_close(line: str, marker: str, length: int) -> bool:
    """该行是否为代码围栏的闭合线（同字符、不少于开启长度，允许尾随内容）。"""
    stripped = line.lstrip()
    return stripped.startswith(marker * length)


def normalize_pasted_markdown(text: str) -> str:
    """规范化粘贴的 Markdown 文本：去掉围栏块外的块分隔空行。

    例：外部复制的 ``# 标题\n\n段落`` 在行模型里应当直接是标题行 + 段落行，
    不夹空段落；代码块内的空行、frontmatter 内空行保持原样。返回文本不带末尾
    换行（由调用方按行拆分）。
    """
    if not text:
        return ""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    # 首行 --- 只有在存在配对闭合线时才按 frontmatter 处理（否则是分隔线）
    has_frontmatter = (
        bool(lines)
        and lines[0].strip() == _RE_FRONTMATTER_FENCE
        and any(line.strip() == _RE_FRONTMATTER_FENCE for line in lines[1:])
    )

    kept: list[str] = []
    fence: tuple[str, int] | None = None  # 代码围栏：开启字符 + 长度
    in_math = False
    in_frontmatter = False

    for i, line in enumerate(lines):
        stripped = line.strip()
        if fence is not None:
            kept.append(line)
            if _is_code_fence_close(line, fence[0], fence[1]):
                fence = None
            continue
        if in_math:
            kept.append(line)
            if stripped == _RE_MATH_FENCE:
                in_math = False
            continue
        if in_frontmatter:
            kept.append(line)
            if stripped == _RE_FRONTMATTER_FENCE:
                in_frontmatter = False
            continue

        if i == 0 and has_frontmatter:
            kept.append(line)
            in_frontmatter = True
            continue
        code_open = _RE_CODE_FENCE.match(line)
        if code_open:
            kept.append(line)
            fence = (code_open.group(1)[0], len(code_open.group(1)))
            continue
        if stripped == _RE_MATH_FENCE:
            kept.append(line)
            in_math = True
            continue
        if not stripped:
            continue
        kept.append(line)

    return "\n".join(kept)
