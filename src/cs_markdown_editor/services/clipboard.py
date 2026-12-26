"""系统剪贴板辅助（无 UI 依赖，供代码块/表格/前置元数据行复用）。

从 views/line_view.py 迁出：这些函数原先定义在行视图模块内，导致
views/table_view.py 需要反向导入另一个视图模块的私有函数。剪贴板读写
属于服务层能力，与渲染无关。

`read_smart_paste_text` 是「智能粘贴」取文本的唯一入口：Ctrl+V（KeyDispatcher）
与选区悬浮工具条的「粘贴」都走它，口径（HTML→Markdown 优先、回退纯文本）
只在一处。
"""

import asyncio
import contextlib
from collections.abc import Callable

import ui

from cs_markdown_editor.services.clipboard_html import get_clipboard_html_async
from cs_markdown_editor.services.html_to_markdown import html_to_markdown


async def read_smart_paste_text(clipboard: ui.Clipboard | None) -> str:
    """读「智能粘贴」文本：优先 HTML Format → Markdown，回退剪贴板纯文本。

    浏览器 / Word / 外部编辑器复制富文本时会同时写入 CF_UNICODETEXT 和
    HTML Format：纯文本丢了链接与格式信息，HTML 转换保留完整结构（含空行）。
    非 Windows 平台、HTML 不存在、转换失败或结果为空时回退纯文本。

    返回按粘贴口径裁掉尾部换行（避免整段文本被当成「整行剪贴板」），
    无可用内容返回空串。
    """
    try:
        html = await get_clipboard_html_async()
    except Exception:
        html = None
    if html and html.strip():
        md = html_to_markdown(html)
        if md and md.strip():
            return md.rstrip("\n")
    if clipboard is None:
        return ""
    try:
        return await clipboard.get() or ""
    except Exception:
        return ""


def _clipboard(clipboard_ref: ui.Ref | None):
    return clipboard_ref.current if clipboard_ref is not None else None


async def copy_code_to_clipboard(
    clipboard_ref: ui.Ref | None,
    text: str,
    set_copied: Callable[[bool], None],
) -> None:
    """复制文本并在 1.2 秒内把 set_copied 置 True（按钮"已复制"反馈）。"""
    clipboard = _clipboard(clipboard_ref)
    if clipboard is None:
        return
    try:
        await clipboard.set(text)
    except Exception:
        return
    set_copied(True)
    await asyncio.sleep(1.2)
    set_copied(False)


async def copy_text_to_clipboard(clipboard_ref: ui.Ref | None, text: str) -> None:
    """把文本写入系统剪贴板（无反馈闪烁版本，供前置元数据行复制/剪切）。"""
    clipboard = _clipboard(clipboard_ref)
    if clipboard is None:
        return
    with contextlib.suppress(Exception):
        await clipboard.set(text)


async def paste_row_from_clipboard(
    clipboard_ref: ui.Ref | None,
    on_insert: Callable[[str, str], None],
) -> None:
    """读取剪贴板文本，按 "key: value" 解析后插入新属性行。

    无冒号则整段作为值、键为空（用户可补键名）。
    """
    clipboard = _clipboard(clipboard_ref)
    if clipboard is None:
        return
    try:
        text = await clipboard.get()
    except Exception:
        return
    if not text:
        return
    if ":" in text:
        key, _, val = text.partition(":")
        on_insert(key.strip(), val.strip())
    else:
        on_insert("", text.strip())
