"""CODE 围栏块：项目专属外壳 + cs-ui 的原生 CodeEditor 内核。

内核已经整体迁到 ``ui.input.code.CodeEditor``（纯 Flet：TextSpan 高亮层 +
原生 TextField 叠加层，不使用 flet-code-editor），**顶部行也已迁进内核**——
语言菜单、复制、折叠、行数由 ``CodeHeader`` 配置一次交给 CodeEditor 渲染，
本模块不再自己拼工具栏。这里只做两件项目专属的事：

1. **块级装配**：``_block_frame.wrap_block`` 负责缩进 / diff / 当前行 / 高度上报；
2. **配色与度量注入**：原生 OpenType 精确字宽、主题色通过 ``palette`` / ``layout``
   注入 cs-ui，保证像素与以前一致；语法分词已完全交由 cs-ui 内置，语言标识
   经 ``language`` 传入；顶部行的文案 / 剪贴板 / 折叠回调走 ``CodeHeader``。

契约不变：``on_change / on_focus / on_blur / on_selection_change`` 四件套的语义、
``code_field_ref``、进入编辑的一次性请求（``enter_seq``/``enter_off``）都与旧实现
一致，``views/editor/_fence.py`` 与 ``views/key_bindings.py`` 无需改动。
测试里引用的 ``_HEADER_H`` / ``_COMMON_LANGS`` / ``_span_style`` 等仍从本模块导出，
但事实源在 cs-ui，避免两份常量各自漂移；``_PLAIN_SIMPLE_EDIT_LINES`` 则是编辑器
自己的大文件阈值策略（cs-ui 只保留 ``simple_edit`` 通用能力，不内置应用侧经验值）。
"""

from __future__ import annotations

from collections.abc import Callable

import ui
from ui.input import code as _code
from ui.input._code_text import (
    COMMON_LANGUAGES,
    CodeLineDecor,
    CodePalette,
    CodeTextLayout,
    emphasize_spec,
    lang_display,
    lang_entries,
)
from ui.input._code_text import (
    caret_offset_in_code as _caret_offset_core,
)
from ui.input._code_text import (
    code_line_h as _code_line_h_core,
)
from ui.input._code_text import (
    edit_strut as _edit_strut_core,
)
from ui.input._code_text import (
    span_style as _span_style_core,
)

from cs_text_editor.models.document import Line
from cs_text_editor.services.clipboard import copy_code_to_clipboard
from cs_text_editor.styles import (
    FONT_MAIN,
    FONT_MAIN_FALLBACK,
    FONT_MONO,
    FONT_MONO_FALLBACK,
    Radius,
    Spacing,
    _current_colors,
    only_border,
)
from cs_text_editor.utils.line_index import LineIndex
from cs_text_editor.utils.text_layout import measure_text_offsets, measure_text_width
from cs_text_editor.views import _block_frame
from cs_text_editor.views.segment_view import selection_highlight_bg

# 直接调用组件实现体：让 CodeEditor 的 hooks 挂在调用方（文档行组件）上，
# 与重构前完全一致——编辑态切换由同步事件驱动，而不是子组件 effect 的异步重绘。
_editor_impl = _code.CodeEditor

# ---- 测试 / 项目内的事实源别名（唯一定义在 cs-ui） ----
_CODE_LINE_HEIGHT = _code.LINE_HEIGHT
_HEADER_H = _code._HEADER_H
#: 纯文本大文件编辑态改用单层可见编辑框的行数阈值。
#: 阈值是编辑器自己的策略（多大的大文件才放弃编辑态高亮），cs-ui 只提供
#: ``CodeEditor(simple_edit=True)`` 这个通用能力，不再内置应用侧的经验值。
_PLAIN_SIMPLE_EDIT_LINES = 80
_COMMON_LANGS: list[tuple[str, str]] = list(COMMON_LANGUAGES)
_lang_display = lang_display
_lang_entries = lang_entries
_emphasize_spec = emphasize_spec


def _code_layout(size: int) -> CodeTextLayout:
    """把项目的原生整形度量注入 cs-ui 的点击定位与不换行宽度计算。"""
    return CodeTextLayout(
        offsets=lambda text: measure_text_offsets(text, FONT_MONO, size),
        width=lambda text: measure_text_width(text, FONT_MONO, size),
    )


def _span_style(
    color: str,
    size: int,
    bgcolor: str | None = None,
    weight: ui.FontWeight | None = None,
) -> ui.TextStyle:
    """项目字体下的代码 span 样式（注入 FONT_MONO；中文按字重回普惠体 Regular/Bold）。"""
    return _span_style_core(
        color,
        size,
        _CODE_LINE_HEIGHT,
        bgcolor,
        FONT_MONO,
        weight,
    )


def _edit_strut(size: int):
    return _edit_strut_core(size, _CODE_LINE_HEIGHT, FONT_MONO)


def _code_line_h(size: int) -> int:
    return _code_line_h_core(size, _CODE_LINE_HEIGHT)


def _caret_offset_in_code(
    code_text: str,
    row_idx: int,
    x: float,
    y: float,
    size: int,
    text_width: float,
) -> int:
    """点击坐标 → 代码全文字符偏移；折行算法与 cs-ui 内核同源。"""
    return _caret_offset_core(
        code_text,
        row_idx,
        x,
        y,
        size,
        text_width,
        height=_CODE_LINE_HEIGHT,
        layout=_code_layout(size),
    )


def uses_simple_edit(is_plain_doc: bool, line_count: int) -> bool:
    """纯文本大文件编辑态走单层可见编辑框（性能关键分支）。

    叠层每次击键都要逐行重建高亮（约 0.8ms/行），超过阈值后让 Flutter 自己
    排版可见文字，击键成本与行数无关；代价是编辑期间没有语法高亮（行号槽由
    cs-ui 内核独立保留，退出编辑立即恢复高亮）。
    """
    return bool(is_plain_doc) and line_count > _PLAIN_SIMPLE_EDIT_LINES


def diff_line_palette(c, side: int) -> dict[str, tuple[str, str]]:
    """对比视图里代码行的配色表：mark → (行底色, 行号列标记条颜色)。

    纯文本文档整篇只有一个逻辑行，块级染色会把整文件染成一种颜色，所以差异
    必须下沉到代码块的行级。``modified`` 左红右绿，与 Git 语义一致；``gap``
    是对侧独有的占位行，用更浅的一档，避免把空白误读成删除。
    """
    add_bg, del_bg = c.diff_add_bg, c.diff_del_bg
    add_bar = (getattr(c, "git", None) or {}).get("added") or c.link
    del_bar = (getattr(c, "git", None) or {}).get("deleted") or c.muted
    if (side or 0) != 0:
        return {
            "added": (add_bg, add_bar),
            "removed": (del_bg, del_bar),
            "modified": (add_bg, add_bar),
            "gap": (c.diff_gap_del_bg, ""),
        }
    return {
        "added": (add_bg, add_bar),
        "removed": (del_bg, del_bar),
        "modified": (del_bg, del_bar),
        "gap": (c.diff_gap_add_bg, ""),
    }


def render_code_block(
    line: Line,
    line_index: LineIndex,
    base: int,
    content_width: float | None,
    clipboard_ref: ui.Ref | None,
    on_change_code: Callable[[int, str], None] | None,
    on_code_focus: Callable[[int], None] | None,
    on_code_blur: Callable[[int], None] | None,
    on_change_lang: Callable[[int, str], None] | None,
    on_code_selection: Callable[..., None] | None,
    code_field_ref: ui.Ref | None,
    is_current_line: bool,
    is_flash: bool = False,
    on_line_size_change: Callable[[float], None] | None = None,
    diff_mark: str | None = None,
    word_wrap: bool = True,
    enter_seq: int = 0,
    enter_off: int | None = None,
    on_enter_consumed: Callable[[int], None] | None = None,
    is_plain_doc: bool = False,
    code_diff_marks: dict[int, str] | None = None,
    code_diff_gaps: dict[int, list[float]] | None = None,
    code_diff_ranges: dict[int, list[tuple[int, int]]] | None = None,
    diff_side: int = 0,
    is_selected: bool = False,
    pad_extra: tuple[float, float] = (0.0, 0.0),
) -> ui.Control:
    """渲染一个 CODE 围栏岛屿：项目工具栏 + cs-ui CodeEditor 内核。

    line_index：行 → 当前行号。编辑/语言/焦点/选区/进入编辑态这些回调一律在
    **事件时刻**现查（`_li()`）；渲染期不把行号塞进闭包——代码块控件按行身份
    复用，上方插入一行时它不该重建（重建=折叠状态、编辑态、滚动位置全丢）。

    on_line_size_change：本行实测高度上报，签名 `(height)`（同上：行号不在控件里，
    由调用方 LineView 在事件时刻现查）。
    """
    c = _current_colors()

    def _li() -> int:
        idx = line_index.of(line)
        return 0 if idx is None else idx

    code = line.segments[0].text if line.segments else ""
    lang = line.lang or ""
    page = ui.context.page
    is_dark = page is not None and page.theme_mode == ui.ThemeMode.DARK
    line_count = max(1, code.count("\n") + 1)

    # Hook 必须无条件调用：纯文本文档没有头部，但依然走同一套状态槽。
    click_seq, set_click_seq = ui.use_state(0)
    is_collapsed, set_collapsed = ui.use_state(False)
    copied, set_copied = ui.use_state(False)
    # CodeEditor 的交互状态由父级驱动：子组件 state 在滚动重建时会丢，
    # 而这里的组件实例与文档行一一对应，状态最稳。

    # ---- 顶部行：交给 cs-ui 的内建 CodeHeader ----
    # 布局 / 菜单 / 复制反馈 / 紧凑几何都由 CodeEditor 统一负责；这里只保留
    # Markdown 项目专属的"状态归属"：折叠状态在本组件、语言写回文档、剪贴板
    # 走项目服务。文案沿用既有中文串（通过 label 覆盖注入），与 UI 其余部分一致。
    header: _code.CodeHeader | None = None
    if not is_plain_doc:

        def _toggle_collapse() -> None:
            set_collapsed(not is_collapsed)

        header = _code.CodeHeader(
            language=lang,
            line_count=line_count,
            langs=lang_entries(lang),
            on_change_language=(
                (lambda key: on_change_lang(_li(), key))
                if on_change_lang is not None
                else None
            ),
            on_copy=lambda: (
                page.run_task(copy_code_to_clipboard, clipboard_ref, code, set_copied)
                if page is not None and not copied
                else None
            ),
            on_toggle_collapse=_toggle_collapse,
            copied=copied,
            collapsed=is_collapsed,
            fg=c.text,
            muted=c.muted,
            select_language_label="选择代码语言",
            fold_label="折叠",
            unfold_label="展开",
            copy_label="复制代码",
            copied_label="已复制",
            lines_label="{n} 行",
        )

    # ---- 对比视图的逐行装饰（普通文档得到全空的 decor，零开销） ----
    palette = diff_line_palette(c, diff_side) if code_diff_marks else None
    decor = (
        CodeLineDecor(
            backgrounds={
                i: palette[mark][0]
                for i, mark in (code_diff_marks or {}).items()
                if mark in (palette or {})
            },
            gutter_marks=dict(code_diff_marks or {}),
            mark_colors={k: v[1] for k, v in (palette or {}).items()},
            gap_lines=dict(code_diff_gaps or {}),
            gap_background=(palette or {}).get("gap", ("", ""))[0],
            char_ranges=dict(code_diff_ranges or {}),
        )
        if palette
        else None
    )

    # ---- 折叠摘要：由宿主提供预览，cs-ui 内核负责卸载正文 ----
    collapsed_preview: ui.Control | None = None
    if is_collapsed and not is_plain_doc:
        first_line = code.split("\n")[0]
        preview = first_line[:60] + ("…" if len(first_line) > 60 else "")
        # cs-ui 等宽族（JetBrains Mono）不含 CJK 字形：含中文的摘要走正文字体族 +
        # 正文回退链，纯 ASCII 源码才继续用等宽族。
        preview_text = preview or "(空代码块)"
        preview_family = FONT_MONO if preview_text.isascii() else FONT_MAIN
        preview_fallback = (
            FONT_MONO_FALLBACK if preview_family == FONT_MONO else FONT_MAIN_FALLBACK
        )
        collapsed_preview = ui.Container(
            content=ui.Row(
                controls=[
                    ui.Text(
                        value=preview_text,
                        size=12,
                        color=c.muted,
                        font_family=preview_family,
                        font_family_fallback=preview_fallback,
                        max_lines=1,
                        overflow=ui.TextOverflow.ELLIPSIS,
                        expand=True,
                    ),
                    ui.Text(
                        value=f"{line_count} 行",
                        size=11,
                        color=c.muted,
                        font_family=FONT_MAIN,
                        font_family_fallback=FONT_MAIN_FALLBACK,
                    ),
                ],
                spacing=Spacing.MD,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
            ),
            padding=ui.Padding.symmetric(horizontal=Spacing.MD, vertical=Spacing.SM),
            bgcolor=ui.Colors.with_opacity(0.5, c.code_block_bg),
            border_radius=Radius.MD,
            margin=ui.Margin.only(left=Spacing.MD, right=Spacing.MD, bottom=Spacing.SM),
            border=only_border(left=ui.BorderSide(2, ui.Colors.with_opacity(0.45, c.link))),
        )

    content = _editor_impl(
        code,
        language=lang,
        palette=CodePalette(
            fg=c.code_block_fg,
            bg=c.code_block_bg,
            gutter_bg=ui.Colors.with_opacity(0.18 if is_dark else 0.04, c.text),
            border=c.border,
            current_line=c.link,
            cursor=c.link,
            selection=selection_highlight_bg(),
            link=c.link,
            muted=c.muted,
        ),
        # 扁平化：**不给卡片阴影**。代码块与正文同在一张纸上，阴影会把它读成"浮起来
        # 的窗口"；定界交给 cs-ui 卡片自带的 1px 描边（`border_color = c.border`，
        # 与本项目 `block_edging` 同色同粗细），于是代码块 / 表格 / TOC 的边界完全一致。
        # 卡片形状、圆角（`RADIUS["md"]` = 6）与页内其它文档流块同值。
        font_family=FONT_MONO,
        font_size=base,
        line_height=_CODE_LINE_HEIGHT,
        word_wrap=word_wrap,
        content_width=content_width,
        layout=_code_layout(base),
        header=header,
        card=not is_plain_doc,
        divider=not is_plain_doc,
        selected=is_selected,
        decor=decor,
        simple_edit=uses_simple_edit(is_plain_doc, line_count),
        collapsed=collapsed_preview is not None,
        collapsed_content=collapsed_preview,
        # 块级点击与编辑器级方向键请求共用同一条一次性进入通道。
        edit_request=enter_seq + click_seq,
        edit_request_offset=enter_off,
        on_edit_request_consumed=(
            (lambda _seq: on_enter_consumed(_li())) if enter_seq and on_enter_consumed else None
        ),
        on_change=(lambda text: on_change_code(_li(), text))
        if on_change_code is not None
        else None,
        on_focus=(lambda e: on_code_focus(_li())) if on_code_focus is not None else None,
        on_blur=(lambda: on_code_blur(_li())) if on_code_blur is not None else None,
        on_selection_change=(lambda e: on_code_selection(_li(), e))
        if on_code_selection is not None
        else None,
        field_ref=code_field_ref,
        key=f"code-edit-{line.uid}",
    )
    if is_plain_doc:
        # 源码视图是视口本身：圆角 / 阴影 / 上下留白全部交给 _block_frame 归零。
        content = ui.Container(content=content, bgcolor=c.code_block_bg)

    return _block_frame.wrap_block(
        content,
        line,
        base,
        on_click=lambda e: (set_click_seq(lambda n: n + 1),),
        is_current_line=is_current_line,
        is_flash=is_flash,
        on_size_change=on_line_size_change,
        diff_mark=diff_mark,
        pad_v=0 if is_plain_doc else None,
        highlight_current=not is_plain_doc,
        # 段间距额外留白（只加在段落块之间；源码视图整篇一块，传 0 不加）
        pad_extra=pad_extra,
    )
