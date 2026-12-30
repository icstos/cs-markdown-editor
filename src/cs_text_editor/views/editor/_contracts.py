"""编辑器工厂的显式依赖契约（`typing.Protocol`）。

背景：`EditorContext` 曾是 ~200 字段的单体容器，20 个 `build_xxx(ctx)` 工厂
各自从中读取任意字段——「这个模块依赖什么」只能靠通读函数体才知道。本模块为
每个工厂声明一份**精确依赖契约**（只列该工厂实际读取的字段），于是：

- 工厂签名即依赖清单，`build_cursor(env: CursorEnv)` 一眼看清边界；
- 结构调整时静态可查（配 mypy/pyright 时字段改名会在调用点报错）；
- `EditorContext` 结构性满足全部契约，运行期行为与性能零变化。

契约字段集合由 AST 从各工厂函数体静态提取，并由
``tests/test_editor_contracts.py`` 守护其与实际读取集合一致。
"""

from collections.abc import Callable
from typing import Any, Protocol

import ui

from cs_text_editor.models.document import Document


class CursorEnv(Protocol):
    """光标 / IME 输入核心组 的依赖契约（build_cursor 实际读取的 40 个字段）。"""

    add_column_cursors: Callable[..., Any]
    add_secondary_cursor: Callable[..., Any]
    alt_pressed_ref: ui.Ref
    broadcast_backspace: Callable[..., Any]
    broadcast_char_input: Callable[..., Any]
    broadcast_delete: Callable[..., Any]
    broadcast_submit: Callable[..., Any]
    clear_secondary_cursors: Callable[..., Any]
    content_padding_top: int
    cursor_field_ref: ui.Ref
    cursor_focused_ref: ui.Ref
    cursor_li: int | None
    cursor_off: int
    cursor_pulse_ref: ui.Ref
    cursor_ref: ui.Ref
    diff_gaps: dict[int, list[float]] | None
    document: Document
    ensure_visible: Callable[..., Any]
    estimate_line_offset: Callable[..., Any]
    focus_seq: int
    handle_outward_delete: Callable[..., Any]
    input_session_ref: ui.Ref
    mark_dirty: Callable[..., None]
    math_focus_li: int
    native_input_ref: ui.Ref | None
    nav_seq: int
    outward_sel_ref: ui.Ref
    paste_in_progress_ref: ui.Ref
    preferred_col_ref: ui.Ref
    push_history: Callable[..., Any]
    push_line_edit: Callable[..., Any]
    scroll_offset_ref: ui.Ref
    secondary_cursors_ref: ui.Ref
    set_code_enter: Callable[..., None]
    set_cursor: Callable[..., None]
    set_cursor_field_value: Callable[..., None]
    set_cursor_li: Callable[..., None]
    set_cursor_line: Callable[..., None]
    set_cursor_off: Callable[..., None]
    set_focus_seq: Callable[..., None]
    set_math_focus_li: Callable[..., None]
    set_nav_seq: Callable[..., None]
    set_outward_sel: Callable[..., None]
    set_wrap_sel_seq: Callable[..., None]
    shift_pressed_ref: ui.Ref
    suppress_blur: Any
    undo_push_pending: Any


class HistoryEnv(Protocol):
    """撤销 / 重做 的依赖契约（build_history 实际读取的 19 个字段）。"""

    code_edit_changed: bool
    code_edit_snapshot: Any
    cursor_base: Callable[..., Any]
    cursor_li: int | None
    document: Document
    history_ref: ui.Ref
    mark_dirty: Callable[..., None]
    nav_seq: int
    raw_draft: str
    raw_mode: bool
    restoring: bool
    set_cursor_li: Callable[..., None]
    set_cursor_line: Callable[..., None]
    set_cursor_off: Callable[..., None]
    set_nav_seq: Callable[..., None]
    set_raw_draft: Callable[..., None]
    set_raw_mode: Callable[..., None]
    suppress_blur: Any
    undo_push_pending: Any


class FormatEnv(Protocol):
    """全文 Markdown 格式化 的依赖契约（build_format 实际读取的 13 个字段）。"""

    document: Document
    file_path: str | None
    mark_dirty: Callable[..., None]
    nav_seq: int
    push_history: Callable[..., Any]
    raw_draft: str
    raw_mode: bool
    restoring: bool
    set_cursor_li: Callable[..., None]
    set_cursor_off: Callable[..., None]
    set_nav_seq: Callable[..., None]
    set_raw_draft: Callable[..., None]
    settings: dict | None


class ScrollEnv(Protocol):
    """滚动 / 行高缓存 / 命中测试 的依赖契约（build_scroll 实际读取的字段）。

    `request_line_window`：窗口化（大文件首屏优化）下请求物化 0..li 行；
    滚动事件与跳转路径调用，见 views/editor/_render.py 模块 docstring。
    """

    body_font_size: float
    callout_flips: dict[int, tuple[bool, bool]]
    content_padding_top: int
    content_width: float
    cursor_base: Callable[..., Any]
    cursor_li: int | None
    cursor_line: int
    cursor_off: int
    cursor_vline_info: Any
    diff_gaps: dict[int, list[float]] | None
    diff_marks: dict[int, str] | None
    diff_side: int
    document: Document
    layout_cache_ref: ui.Ref
    line_height: float
    line_heights_ref: ui.Ref
    list_view_ref: ui.Ref
    max_scroll_ref: ui.Ref
    move_vline: Callable[..., Any]
    offset_prefix_ref: ui.Ref
    on_scroll_change: Callable[..., Any]
    outward_sel: tuple[int, int, int, int] | None
    paragraph_spacing: float
    refresh_completion_position: Callable[..., None]
    refresh_selection_toolbar: Callable[..., None]
    request_line_window: Callable[..., None]
    scroll_offset_ref: ui.Ref
    search_hits: dict[int, list]
    secondary_cursors: list[tuple[int, int, int]]
    set_cursor: Callable[..., None]
    set_cursor_li: Callable[..., None]
    set_cursor_line: Callable[..., None]
    set_flash_li: Callable[..., None]
    set_viewport_w: Callable[..., None]
    viewport_h_ref: ui.Ref
    viewport_w_ref: ui.Ref


class NavigationEnv(Protocol):
    """光标移动（视觉行 / 垂直导航） 的依赖契约（build_navigation 实际读取的 17 个字段）。"""

    body_font_size: float
    broadcast_move_left: Callable[..., Any]
    broadcast_move_right: Callable[..., Any]
    clear_secondary_cursors: Callable[..., Any]
    content_width: float
    cursor_base: Callable[..., Any]
    cursor_li: int | None
    document: Document
    ensure_visible: Callable[..., Any]
    layout_cache_ref: ui.Ref
    line_height: float
    preferred_col_ref: ui.Ref
    secondary_cursors_ref: ui.Ref
    set_code_enter: Callable[..., None]
    set_cursor: Callable[..., None]
    set_cursor_li: Callable[..., None]
    set_cursor_line: Callable[..., None]


class OutwardEnv(Protocol):
    """向外选区 的依赖契约（build_outward 实际读取的 19 个字段）。"""

    clipboard_ref: ui.Ref
    cursor_base: Callable[..., Any]
    cursor_li: int | None
    cursor_vline_info: Any
    document: Document
    focus_seq: int
    get_line_visual_lines: Callable[..., Any]
    mark_dirty: Callable[..., None]
    on_submit: Callable[..., None]
    outward_drag_ref: ui.Ref
    outward_sel: tuple[int, int, int, int] | None
    outward_sel_ref: ui.Ref
    preferred_col_ref: ui.Ref
    push_history: Callable[..., Any]
    refresh_selection_toolbar: Callable[..., None]
    set_cursor: Callable[..., None]
    set_cursor_li: Callable[..., None]
    set_focus_seq: Callable[..., None]
    set_outward_sel: Callable[..., None]
    suppress_blur: Any
    undo_push_pending: Any


class IndentEnv(Protocol):
    """缩进 / 反缩进 的依赖契约（build_indent 实际读取的 11 个字段）。"""

    cursor_base: Callable[..., Any]
    cursor_li: int | None
    document: Document
    focus_seq: int
    mark_dirty: Callable[..., None]
    outward_sel_ref: ui.Ref
    push_history: Callable[..., Any]
    set_cursor: Callable[..., None]
    set_focus_seq: Callable[..., None]
    set_outward_sel: Callable[..., None]
    undo_push_pending: Any


class BlocksEnv(Protocol):
    """块级操作（标题 / 任务 / 表格） 的依赖契约（build_blocks 实际读取的 23 个字段）。"""

    cursor_base: Callable[..., Any]
    cursor_li: int | None
    cursor_line: int
    document: Document
    focus_seq: int
    make_snapshot: Callable[..., Any]
    mark_dirty: Callable[..., None]
    math_edit_changed: bool
    math_edit_snapshot: Any
    math_focus_ref: ui.Ref
    maybe_push_history: Callable[..., Any]
    outward_sel_ref: ui.Ref
    push_history: Callable[..., Any]
    remap_secondary_cursors: Callable[..., Any]
    secondary_cursors_ref: ui.Ref
    set_cursor: Callable[..., None]
    set_cursor_li: Callable[..., None]
    set_cursor_line: Callable[..., None]
    set_focus_seq: Callable[..., None]
    set_math_focus_li: Callable[..., None]
    set_outward_sel: Callable[..., None]
    set_table_focus_li: Callable[..., None]
    undo_push_pending: Any


class InlineFormatEnv(Protocol):
    """行内格式（加粗 / 斜体 / 链接） 的依赖契约（build_inline_format 实际读取的 12 个字段）。"""

    cursor_base: Callable[..., Any]
    cursor_li: int | None
    document: Document
    mark_dirty: Callable[..., None]
    nav_seq: int
    outward_sel_ref: ui.Ref
    push_history: Callable[..., Any]
    push_line_edit: Callable[..., Any]
    set_cursor: Callable[..., None]
    set_nav_seq: Callable[..., None]
    set_outward_sel: Callable[..., None]
    undo_push_pending: Any


class ClipboardEnv(Protocol):
    """剪贴板 / SelectionArea 选区 的依赖契约（build_clipboard 实际读取的 20 个字段）。"""

    apply_inline_format: Callable[..., Any]
    clipboard_ref: ui.Ref
    cursor_base: Callable[..., Any]
    cursor_li: int | None
    cursor_line: int
    delete_raw_range: Callable[..., Any]
    document: Document
    insert_inline_at: Callable[..., Any]
    mark_dirty: Callable[..., None]
    nav_seq: int
    outward_sel_ref: ui.Ref
    push_history: Callable[..., Any]
    raw_mode: bool
    selection_text_ref: ui.Ref
    set_cursor: Callable[..., None]
    set_cursor_li: Callable[..., None]
    set_cursor_line: Callable[..., None]
    set_nav_seq: Callable[..., None]
    set_outward_sel: Callable[..., None]
    undo_push_pending: Any


class FenceEnv(Protocol):
    """围栏岛屿（代码 / 公式 / 表格） 的依赖契约（build_fence 实际读取的 22 个字段）。"""

    code_caret_ref: ui.Ref
    code_edit_changed: bool
    code_edit_snapshot: Any
    code_focus_ref: ui.Ref
    cursor_li: int | None
    document: Document
    history_ref: ui.Ref
    make_snapshot: Callable[..., Any]
    mark_dirty: Callable[..., None]
    math_edit_changed: bool
    math_edit_snapshot: Any
    math_focus_ref: ui.Ref
    maybe_push_history: Callable[..., Any]
    native_input_ref: ui.Ref | None
    push_history: Callable[..., Any]
    restoring: bool
    set_cursor: Callable[..., None]
    set_cursor_li: Callable[..., None]
    set_math_focus_li: Callable[..., None]
    set_table_focus_li: Callable[..., None]
    suppress_blur: Any
    undo_push_pending: Any


class RawModeEnv(Protocol):
    """原文模式 / 聚焦模式 的依赖契约（build_raw_mode 实际读取的全部字段）。"""

    cursor_li: int | None
    cursor_off: int
    document: Document
    completion_cancel: Callable[..., Any]
    cursor_focused_ref: ui.Ref
    end_input_session: Callable[..., Any]
    estimate_line_offset: Callable[..., Any]
    get_top_line: Callable[..., Any]
    mark_dirty: Callable[..., None]
    on_editor_blur: Callable[..., Any]
    on_editor_focus: Callable[..., Any]
    push_history: Callable[..., Any]
    raw_caret_ref: ui.Ref
    raw_draft: str
    raw_exit_seq: int
    raw_mode: bool
    raw_view_anchor_ref: ui.Ref
    scroll_offset_ref: ui.Ref
    selection_text_ref: ui.Ref
    set_cursor: Callable[..., None]
    set_cursor_li: Callable[..., None]
    set_raw_draft: Callable[..., None]
    set_raw_exit_seq: Callable[..., None]
    set_raw_mode: Callable[..., None]
    set_raw_seed: Callable[..., None]
    suppress_blur: Any
    undo_push_pending: Any
    viewport_h_ref: ui.Ref


class FocusEnv(Protocol):
    """光标 / 公式输入框聚焦 的依赖契约（build_focus 实际读取的全部字段）。"""

    cursor_field_ref: ui.Ref
    cursor_li: int | None
    ensure_visible: Callable[..., Any]
    line_heights_ref: ui.Ref
    math_field_ref: ui.Ref
    math_focus_li: int
    native_input_ref: ui.Ref | None


class KeyEnv(Protocol):
    """组件级键盘事件 的依赖契约（build_key 实际读取的字段）。"""

    alt_pressed_ref: ui.Ref
    arrow_repeat_ref: ui.Ref
    clear_secondary_cursors: Callable[..., Any]
    completion: Any
    completion_cancel: Callable[..., Any]
    ctrl_pressed_ref: ui.Ref
    nav_ref: ui.Ref
    secondary_cursors_ref: ui.Ref
    shift_pressed_ref: ui.Ref
    table_focus_ref: ui.Ref
    table_nav_ref: ui.Ref


class ImageEnv(Protocol):
    """图片交互 的依赖契约（build_image 实际读取的 19 个字段）。"""

    clipboard_ref: ui.Ref
    cursor_base: Callable[..., Any]
    cursor_li: int | None
    cursor_line: int
    document: Document
    file_path: str | None
    mark_dirty: Callable[..., None]
    nav_seq: int
    on_tap_line: Callable[..., Any]
    outward_sel_ref: ui.Ref
    picker_ref: ui.Ref
    push_history: Callable[..., Any]
    selected_image: tuple[int, int] | None
    set_cursor: Callable[..., None]
    set_cursor_line: Callable[..., None]
    set_nav_seq: Callable[..., None]
    set_outward_sel: Callable[..., None]
    set_selected_image: Callable[..., None]
    undo_push_pending: Any


class CalloutEnv(Protocol):
    """提示卡交互 的依赖契约（build_callout 实际读取的 7 个字段）。"""

    callout_flips: dict[int, tuple[bool, bool]]
    cursor_li: int | None
    document: Document
    outward_sel_ref: ui.Ref
    set_callout_flips: Callable[..., Any]
    set_cursor: Callable[..., Any]
    set_outward_sel: Callable[..., Any]


class MultiCursorEnv(Protocol):
    """多光标 的依赖契约（build_multi_cursor 实际读取的 24 个字段）。"""

    clipboard_ref: ui.Ref
    cursor_li: int | None
    cursor_off: int
    cursor_ref: ui.Ref
    document: Document
    end_input_session: Callable[..., None]
    handle_paste: Callable[..., Any]
    input_session_ref: ui.Ref
    mark_dirty: Callable[..., None]
    nav_seq: int
    paste_in_progress_ref: ui.Ref
    preferred_col_ref: ui.Ref
    push_history: Callable[..., Any]
    push_line_edit: Callable[..., Any]
    secondary_cursors_ref: ui.Ref
    secondary_cursors_version: int
    set_cursor_field_value: Callable[..., None]
    set_cursor_off: Callable[..., None]
    set_nav_seq: Callable[..., None]
    set_secondary_cursors: Callable[..., None]
    set_secondary_cursors_version: Callable[..., None]
    step_end: Callable[..., Any]
    step_home: Callable[..., Any]
    undo_push_pending: Any


class ReplaceEnv(Protocol):
    """搜索面板替换 的依赖契约（build_replace 实际读取的 5 个字段）。"""

    document: Document
    mark_dirty: Callable[..., None]
    push_history: Callable[..., Any]
    restoring: bool
    undo_push_pending: Any


class ActionsEnv(Protocol):
    """EditorActions 装配（对外动作契约） 的依赖契约（build_actions 实际读取的字段）。"""

    alt_pressed_ref: ui.Ref
    completion: Any
    completion_accept: Callable[..., Any]
    completion_cancel: Callable[..., Any]
    completion_move: Callable[..., Any]
    completion_pick: Callable[..., Any]
    apply_inline_format: Callable[..., Any]
    apply_inline_format_to_selection: Callable[..., Any]
    backspace_core: Callable[..., None]
    clear_outward_sel: Callable[..., None]
    clear_secondary_cursors: Callable[..., Any]
    code_caret_ref: ui.Ref
    code_focus_ref: ui.Ref
    compute_markdown_from_text: Callable[..., Any]
    copy_multi_cursor_selection: Any
    ctrl_pressed_ref: ui.Ref
    cursor_li: int | None
    cursor_off: int
    cursor_ref: ui.Ref
    cut_current_line: Any
    copy_current_line: Any
    cut_multi_cursor_selection: Any
    delete_core: Callable[..., None]
    document: Document
    extend_outward_step: Callable[..., Any]
    extend_selection_end: Callable[..., Any]
    extend_selection_home: Callable[..., Any]
    extend_selection_left: Callable[..., Any]
    extend_selection_right: Callable[..., Any]
    format_document: Callable[..., Any]
    format_table: Callable[..., Any]
    format_task: Callable[..., Any]
    get_cursor_row_col: Callable[..., tuple[int, int]]
    get_scroll_state: Callable[..., tuple[float, float, float]]
    get_top_line: Callable[..., int]
    handle_code_backspace: Callable[..., bool]
    handle_code_exit: Callable[..., bool]
    handle_cut: Any
    handle_delete_selection: Callable[..., Any]
    handle_outward_copy: Any
    handle_outward_cut: Any
    handle_outward_delete: Callable[..., Any]
    handle_outward_enter: Callable[..., Any]
    handle_outward_type_char: Callable[..., Any]
    handle_paste: Callable[..., Any]
    handle_paste_plain: Callable[..., Any]
    has_multi_cursor_selection: Callable[..., bool]
    has_secondary_cursors: Callable[..., bool]
    indent_or_outdent: Callable[..., None]
    indent_outward_lists: Callable[..., bool]
    insert_text: Callable[..., Any]
    jump_to: Callable[..., Any]
    link_tab_jump: Callable[..., bool]
    math_focus_ref: ui.Ref
    move_doc_end: Callable[..., None]
    move_doc_start: Callable[..., None]
    move_down: Callable[..., None]
    move_end: Callable[..., None]
    move_home: Callable[..., None]
    move_left: Callable[..., None]
    move_right: Callable[..., None]
    move_up: Callable[..., None]
    nav_ref: ui.Ref
    nav_seq: int
    outward_sel: tuple[int, int, int, int] | None
    page_down: Callable[..., None]
    page_up: Callable[..., None]
    paste_image_from_clipboard: Any
    paste_in_progress_ref: ui.Ref
    paste_to_multi_cursors: Callable[..., Any]
    paste_to_multi_cursors_plain: Callable[..., Any]
    raw_mode: bool
    redo: Callable[..., None]
    refresh_selection_toolbar: Callable[..., Any]
    replace_all_in_doc: Callable[..., Any]
    replace_match_in_doc: Callable[..., Any]
    scroll_to_offset: Callable[..., Any]
    select_all: Callable[..., None]
    selection_text_ref: ui.Ref
    set_block: Callable[..., None]
    shift_pressed_ref: ui.Ref
    step_down: Callable[..., Any]
    step_end: Callable[..., Any]
    step_home: Callable[..., Any]
    step_left: Callable[..., Any]
    step_right: Callable[..., Any]
    step_up: Callable[..., Any]
    table_focus_ref: ui.Ref
    toggle_focus_mode: Callable[..., None]
    toggle_raw: Callable[..., None]
    toggle_task_at_cursor: Callable[..., Any]
    undo: Callable[..., None]


class CompletionEnv(Protocol):
    """语法补全工厂（build_completion）的依赖契约。"""

    completion: Any
    completion_dismissed_ref: ui.Ref
    completion_ref: ui.Ref
    completion_tick: int
    completion_visible_ref: ui.Ref
    document: Document
    line_index: Any
    mark_dirty: Callable[..., Any]
    push_line_edit: Callable[..., Any]
    set_completion: Callable[..., Any]
    set_completion_tick: Callable[..., Any]
    set_cursor: Callable[..., Any]
    undo_push_pending: ui.Ref


class SelectionToolbarEnv(Protocol):
    """选区悬浮工具条 的依赖契约（build_selection_toolbar 实际读取的字段）。"""

    apply_inline_format: Callable[..., Any]
    clipboard_ref: ui.Ref
    handle_outward_copy: Any
    handle_outward_cut: Any
    handle_outward_delete: Callable[..., Any]
    handle_paste: Callable[..., Any]
    nav_ref: ui.Ref | None
    outward_sel_ref: ui.Ref
    paste_image_from_clipboard: Any
    paste_in_progress_ref: ui.Ref
    raw_mode: bool
    selection_toolbar_sync_ref: ui.Ref
    selection_toolbar_tick: int
    set_selection_toolbar_tick: Callable[..., None]
