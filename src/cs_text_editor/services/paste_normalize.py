"""剪贴板 Markdown 粘贴规范化（纯函数，无 UI 依赖）。

外部编辑器（VS Code / Typora / 浏览器等）复制的 Markdown 里，空行是文档的原生
内容（段间空行、代码块里的空行、列表松紧等）。本编辑器是所见即所得的按行模型，
空行会解析成真实的空段落——**原生空行必须原样保留**，不能被粘贴流程抹掉。

真正的「异常多空行」来自 HTML→Markdown 转换器：它此前在每个块（标题 / 段落 /
div 行）之间无条件插入空行，即使来源文本并没有空行。该问题已在
``services.html_to_markdown`` 修正（块边界只保一个换行；来源里的空段落
——``<p><br></p>`` / ``<p>&nbsp;</p>`` / 空 ``<p></p>`` / 空 ``<div></div>``
以及段内 ``<br>``——才产出空行），此处只做换行符统一：
- CRLF / CR 统一为 LF；
- 全空白剪贴板视为空文本（不产生空行）；
- 其余内容（含空行、围栏块内部）原样返回。
"""

from __future__ import annotations


def normalize_pasted_markdown(text: str) -> str:
    """规范化粘贴的 Markdown 文本：统一换行符，保留原生空行。

    只有纯空白文本归一为空串（与空文本粘贴一致，不制造多余空行）；
    其它内容只把 ``\\r\\n`` / ``\\r`` 统一为 ``\\n``，空行与正文顺序不变。
    """
    if not text or not text.strip():
        return ""
    return text.replace("\r\n", "\n").replace("\r", "\n")
