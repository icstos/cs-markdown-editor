"""全文 Markdown 格式化闭包组（Shift+Alt+F）。

- format_document：对整篇文档执行 services.markdown_format.format_markdown，
  变化时推入全文撤销快照并重建 document.lines；原文模式（raw_mode）下
  格式化 raw_draft。格式化后光标回到浏览态（行结构可能整体变化，
  旧光标位置无意义），编辑器通过 nav_seq 递增强制重建光标层。

依赖项：
- parser（serialize / parse_markdown）
- services.markdown_format（纯函数格式化器）
- services.frontmatter（头文件：缺失添加 / 更新时间 = 当前时间或文件最后修改时间）
"""

import time

import cs_markdown_editor.parser as parser
from cs_markdown_editor.services.frontmatter import (
    apply_header,
    file_times,
    format_timestamp,
)
from cs_markdown_editor.services.markdown_format import format_markdown as _format_markdown
from cs_markdown_editor.views.editor._contracts import FormatEnv

_reparse = parser.parse_markdown


def _header_enabled(ctx: FormatEnv) -> bool:
    """设置开关：格式化时是否维护头文件（缺省开启，兼容旧 settings）。"""
    settings = ctx.settings or {}
    return bool(settings.get("format_frontmatter", True))


def _with_header(ctx: FormatEnv, text: str, *, changed: bool) -> str:
    """按设置口径在格式化结果上添加/更新文档头文件。

    时间口径：创建时间默认取文件创建时间；更新时间在本次格式化改动了内容时
    取当前时间，否则取文件最后修改时间（见 services.frontmatter）。
    """
    created_at, updated_at = file_times(ctx.file_path)
    return apply_header(
        text,
        created_at=created_at,
        updated_at=updated_at,
        now=format_timestamp(time.time()),
        changed=changed,
    )


def build_format(ctx: FormatEnv):
    """构造全文格式化闭包组。

    返回 dict[str, Callable]：format_document
    """

    def format_document() -> None:
        """全文格式化：清理行尾/末尾换行、行内代码、任务列表、引用、中英文空格。

        设置 `format_frontmatter` 开启时，再按 services.frontmatter 的口径
        添加/更新文档头文件；关闭时行为与旧版完全一致。
        """
        if ctx.restoring.current:
            return
        header_on = _header_enabled(ctx)
        if ctx.raw_mode:
            text = ctx.raw_draft
            formatted = _format_markdown(text)
            if header_on:
                changed = formatted.rstrip("\n") != text.rstrip("\n")
                formatted = _with_header(ctx, formatted, changed=changed)
            if formatted == text:
                return
            ctx.push_history()
            ctx.set_raw_draft(formatted)
            ctx.mark_dirty()
            return
        md = parser.serialize(ctx.document)
        formatted = _format_markdown(md)
        # 行级存储无“末尾换行”概念：serialize 拼接不携带末尾 \n，
        # 比较时对齐两侧末尾换行，避免已规范文档每次格式化都被判为变化。
        if header_on:
            changed = formatted.rstrip("\n") != md.rstrip("\n")
            formatted = _with_header(ctx, formatted, changed=changed)
        if formatted.rstrip("\n") == md.rstrip("\n"):
            return
        ctx.push_history()
        ctx.document.lines = _reparse(formatted).lines
        ctx.mark_dirty()
        # 行结构整体变化：退出编辑态，强制重建光标层
        ctx.set_cursor_li(None)
        ctx.set_cursor_off(0)
        ctx.set_nav_seq(ctx.nav_seq + 1)

    return {"format_document": format_document}
