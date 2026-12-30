"""EditorContext：编辑器状态容器（每次渲染整体重建）。

双区设计：
- 稳定区：所有 use_ref 对象 + 所有 set_* setter（身份跨渲染不变）+ document
- 快照区：当次渲染的 state 值（cursor_li / cursor_off / outward_sel 等）

工厂函数签名统一：build_xxx(ctx: EditorContext) -> dict[str, Callable]。
工厂内禁止任何 use_* hook（硬性规则）。跨工厂调用通过 ctx 装配槽（普通属性赋值）。

装配顺序（依赖拓扑序）：
  scroll → focus → key → cursor → history → navigation → outward
  → indent → blocks → inline_format → clipboard → fence → raw_mode

依赖项：
- flet（ft.Ref / ft.ThemeMode）
- models（Document）
- core.cursor（CursorState）
- core.history（EditHistory）
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import ui

from cs_text_editor.models.document import Document
from cs_text_editor.utils.line_index import LineIndex
from cs_text_editor.views._row_cache import RowCache


async def _noop_awaitable() -> bool:
    """paste_image_from_clipboard 装配槽默认值（未装配时返回 False）。"""
    return False


@dataclass
class EditorContext:
    """编辑器上下文：持有所有状态供工厂函数访问。

    使用普通 dataclass（非 frozen、非 slots）以支持装配槽动态赋值。
    每次渲染在 __init__.py 中整体重建，传入各工厂函数。
    """

    # ============ Props（组件参数）============
    document: Document
    # 行 → 当前行号（行号会漂移，身份不会）：渲染期只按 `line.uid` 建键，
    # 事件期用 `line_index.of(line)` 现查。见 utils/line_index.py。
    line_index: LineIndex
    # 行控件复用：props 全等的行复用同一个组件对象（见 views/_row_cache.py）
    line_rows: RowCache
    file_path: str | None
    on_new: Callable[[], None] | None
    on_open: Callable[[], None] | None
    on_open_folder: Callable[[], None] | None
    on_save: Callable[[], None] | None
    on_export: Callable[[], None] | None
    on_dirty_change: Callable[[bool], None] | None
    nav_ref: ui.Ref | None
    clipboard_ref: ui.Ref | None
    picker_ref: ui.Ref | None
    theme_mode: ui.ThemeMode
    on_toggle_theme: Callable[[], None] | None
    settings: dict[str, Any]
    on_open_settings: Callable[[], None] | None
    sidebar_open: bool
    on_toggle_sidebar: Callable[[], None] | None
    shortcut_mgr: Any
    show_toolbar: bool
    on_editor_focus: Callable[[], None] | None
    keyboard_autofocus: bool
    diff_marks: dict[int, str] | None
    diff_gaps: dict[int, list[float]] | None
    # 代码块行级 diff（纯文本文档专用）：整篇一个逻辑行，块级染色无法表达差异，
    # 故改由代码块按 `code.split("\n")` 的行号逐行着色（见 views/code_block）。
    code_diff_marks: dict[int, str] | None
    code_diff_gaps: dict[int, list[float]] | None
    # 行内字符级变更区间：{行号: [(起, 止), ...]}，叠加在行底色之上（见 views/code_block）
    code_diff_ranges: dict[int, list[tuple[int, int]]] | None
    diff_side: int
    on_scroll_change: Callable[[float, float, float], None] | None
    # 状态栏命令式上报：光标移动 / 内容变化（高频局部 UI，跳过 set_state 全量重建）
    on_cursor_move: Callable[[int, int], None] | None
    on_content_change: Callable[[], None] | None

    # ============ 派生设置 ============
    c: Any  # colors 对象
    content_max_width: int
    content_padding: int
    content_padding_top: int
    show_footer: bool
    body_font_size: int
    line_height: float
    # 段间距（settings.paragraph_spacing，以正文行高为 1 行的倍数）：加在
    # **段落块之间**的额外留白（默认 0.0 = 不加），口径见 utils/paragraph_spacing.py。
    paragraph_spacing: float
    word_wrap: bool
    content_width: float  # 段落自适应宽度（word_wrap 时取 viewport_w - padding，否则 inf）

    # ============ State 值（快照区，每次渲染更新）============
    cursor_li: int | None
    cursor_off: int
    nav_seq: int
    focus_seq: int
    wrap_sel_seq: int  # 软换行触发一次性的选区折叠序号（>0 时折叠 TextField 选区）
    cursor_line: int
    cursor_field_value: str
    raw_mode: bool
    raw_draft: str
    # 源码模式切换：进入时的一次性光标种子（整篇源码偏移；None = 无待定位）+
    # 退出序号（每次退出源码模式递增 → 宿主 effect 据此恢复光标 / 视图）
    raw_seed: int | None
    raw_exit_seq: int
    viewport_w: float
    outward_sel: tuple[int, int, int, int] | None
    flash_li: int
    table_focus_li: int | None
    math_focus_li: int | None
    # 多光标：每个副光标 (li, base, extent)，base==extent 无选区
    secondary_cursors: list[tuple[int, int, int]]
    # 多光标版本号：每次 _sync 递增，传给 LineView 强制 ft.memo 失效
    secondary_cursors_version: int
    # 图片选中态：(行身份 uid, 段下标) | None；跨图片互斥，点击正文 / 光标进入行时清除
    selected_image: tuple[int, int] | None
    # 提示卡折叠状态记录：{首行 uid: (记录时的 fold_default, collapsed)}（缺失=用默认）
    callout_flips: dict[int, tuple[bool, bool]]
    # 代码块"外部请求进入编辑态"：(目标行, 序号, 初始光标偏移) | None。
    # 方向键在代码块相邻行按到边界时由 _navigation 写入，LineView 透传给 code_block，
    # 组件按"序号变化即新请求"消费一次。
    code_enter_state: tuple[int, int, int] | None
    # 选区悬浮工具条重定位信号（滚动 / 位置需重算时递增）：值本身不参与计算，
    # 只用来触发一次重渲染，让 `selection_toolbar_props` 重算 (left, top)。
    selection_toolbar_tick: int
    # 语法补全弹层重定位信号（滚动时递增）：同 selection_toolbar_tick，
    # 触发一次重渲染让 `completion_popup_props` 重算 (left, top)。
    completion_tick: int

    # ============ Setters（稳定区，跨渲染身份不变）============
    set_cursor_li: Callable[[int | None], None]
    set_cursor_off: Callable[[int], None]
    set_nav_seq: Callable[[int], None]
    set_focus_seq: Callable[[int], None]
    set_wrap_sel_seq: Callable[[int], None]
    set_cursor_line: Callable[[int], None]
    set_cursor_field_value: Callable[[str], None]
    set_raw_mode: Callable[[bool], None]
    set_raw_draft: Callable[[str], None]
    set_raw_seed: Callable[[int | None], None]
    set_raw_exit_seq: Callable[[int], None]
    set_viewport_w: Callable[[float], None]
    set_flash_li: Callable[[int], None]
    set_table_focus_li: Callable[[int | None], None]
    set_math_focus_li: Callable[[int | None], None]
    set_secondary_cursors: Callable[[list[tuple[int, int, int]]], None]
    set_secondary_cursors_version: Callable[[int], None]
    set_selected_image: Callable[[tuple[int, int] | None], None]
    set_callout_flips: Callable[[dict[int, tuple[bool, bool]]], None]
    # 请求 li 行的代码块进入编辑态并把光标放在 off（方向键跨界进入）
    set_code_enter: Callable[[int, int], None]
    set_selection_toolbar_tick: Callable[[int], None]
    set_completion_tick: Callable[[int], None]

    # ============ Refs（稳定区，跨渲染身份不变）============
    cursor_field_ref: ui.Ref
    input_session_ref: ui.Ref
    cursor_ref: ui.Ref  # CursorState
    suppress_blur: ui.Ref  # bool
    list_view_ref: ui.Ref
    scroll_offset_ref: ui.Ref  # float
    viewport_h_ref: ui.Ref  # float
    max_scroll_ref: ui.Ref  # float
    viewport_w_ref: ui.Ref  # float
    line_heights_ref: ui.Ref  # dict[int, float]
    layout_cache_ref: ui.Ref  # LineLayoutCache | None
    offset_prefix_ref: ui.Ref  # list[float] | None
    preferred_col_ref: ui.Ref  # float | None
    selection_text_ref: ui.Ref  # str
    # 源码模式光标（整篇源码偏移 int | None）+ 切换前的视图锚点（见 _raw_mode._view_anchor）
    raw_caret_ref: ui.Ref
    raw_view_anchor_ref: ui.Ref
    history_ref: ui.Ref  # EditHistory
    restoring: ui.Ref  # bool
    undo_push_pending: ui.Ref  # bool
    outward_sel_ref: ui.Ref  # outward_sel 镜像
    # 选区悬浮工具条重算：上次重渲染的时间戳（time.monotonic，滚动时节流用）
    selection_toolbar_sync_ref: ui.Ref
    # 补全弹层当前是否显示（渲染期写入；滚动跟随据此决定要不要重算位置）
    completion_visible_ref: ui.Ref
    # 补全状态快照（最后一次可见的 CompletionState | None）：候选项按下时先失焦
    # 取消补全，click 回调仍能拿到要插入的那一项（见 _completion.completion_pick）
    completion_ref: ui.Ref
    # 被 Esc / 失焦关掉的触发点 (line_uid, CompletionContext) | None：同一触发点
    # 在内容变化前不再自动弹出（否则刷新 effect 会把弹层又弹回来）
    completion_dismissed_ref: ui.Ref
    # 光标输入框是否聚焦（ref，不触发重渲染）：真实失焦置 False，聚焦 / 输入置 True。
    # 补全刷新 effect 据此在失焦期间不重新弹出弹层（失焦后光标仍在语法内也不该弹）
    cursor_focused_ref: ui.Ref
    # 鼠标拖选进行中（pan_start → pan_end）：拖选期间浮条不弹出，松手才算选区完成
    outward_drag_ref: ui.Ref
    shift_pressed_ref: ui.Ref  # bool
    ctrl_pressed_ref: ui.Ref  # bool
    code_focus_ref: ui.Ref  # int | None
    code_edit_snapshot: ui.Ref  # EditorSnapshot | None
    code_edit_changed: ui.Ref  # bool
    table_focus_ref: ui.Ref  # int | None（镜像 table_focus_li）
    table_nav_ref: ui.Ref  # Callable | None
    math_focus_ref: ui.Ref  # int | None（镜像 math_focus_li）
    math_field_ref: ui.Ref  # ft.Control | None
    math_edit_snapshot: ui.Ref  # EditorSnapshot | None
    math_edit_changed: ui.Ref  # bool
    # 光标离开编辑器（cursor TextField 真实失焦）回调：触发即时自动保存等
    on_editor_blur: Callable[[], None] | None = None
    # 多光标：ref 镜像（IME 期间同步读取），alt 键状态 ref
    secondary_cursors_ref: ui.Ref = field(default=None)
    alt_pressed_ref: ui.Ref = field(default=None)
    # 粘贴进行中标志（拦截原生 TextField 单行粘贴的 on_change 干扰）
    # KeyDispatcher Ctrl+V 时置 True；_do_paste_check 完成后置 False。
    # handle_char_input 入口检测：True 时跳过（由 handle_paste 统一处理）。
    paste_in_progress_ref: ui.Ref = field(default=None)
    # float：上次同行移动脉冲时间戳（monotonic），_set_cursor 节流重建用
    cursor_pulse_ref: ui.Ref = field(default=None)
    # 上/下键自驱动重复任务标志（asyncio.Task | None），_key.py 长按导航用
    arrow_repeat_ref: ui.Ref = field(default=None)
    # 外部输入焦点域 ref（App 的 native_input_ref）：非 None 且持有 token 时表示
    # 键盘焦点在外部原生输入框（文档搜索框 / 侧边栏搜索框等）上——此时程序化
    # 光标移动不抢焦点（_focus），点击编辑区先释放该域再聚焦（_cursor）。
    native_input_ref: ui.Ref | None = None
    # 代码块编辑框光标/选区跟踪：(value, base_offset, extent_offset) | None，
    # on_code_selection 写入，供 KeyDispatcher 代码块边界方向键跳出判定
    code_caret_ref: ui.Ref = field(default=None)

    # ============ 装配槽（跨工厂调用，工厂装配后写入）============
    # 以下字段全部由 build_xxx 工厂返回的 {槽位名: 回调} 自动装配（见 __init__.py
    # 「工厂输出装配」区块）；契约由 tests/test_editor_wiring.py 静态守护。
    # 之前的 Props / 派生设置 / State 快照 / Setters / Refs 属于「构造期传入」，
    # 不参与同名自动装配。

    # 共享闭包
    mark_dirty: Callable[[], None] = field(default=lambda: None)
    set_outward_sel: Callable[[Any], None] = field(default=lambda v: None)
    # 行视图窗口化（大文件首屏优化）：请求「确保 0..li 行已构建」。
    # 幂等、只增不减（窗口上界单调外扩），窗口足够时立即返回。
    # 由 _scroll 组在滚动 / 跳转 / ensure_visible 时调用，实现按需物化视口附近的行；
    # 装配方式为手工（非工厂产物，同 mark_dirty），契约登记见 _WIRING_SLOTS。
    request_line_window: Callable[[int], None] = field(default=lambda li: None)

    # cursor 组
    cursor_base: Callable[..., int] = field(default=lambda *a: 0)
    set_cursor: Callable[..., None] = field(default=lambda *a: None)
    end_input_session: Callable[[], None] = field(default=lambda: None)
    on_tap_line: Callable[[int, int], None] = field(default=lambda *a: None)
    # 正文区空白点击：落在文档内容下方时光标置于文档末尾（参数为 TapEvent）
    on_tap_doc_end: Callable[[Any], None] = field(default=lambda *a: None)
    handle_char_input: Callable[[str], None] = field(default=lambda *a: None)
    handle_paste: Callable[..., None] = field(default=lambda *a: None)
    handle_paste_plain: Callable[..., None] = field(default=lambda *a: None)
    backspace_core: Callable[[], None] = field(default=lambda: None)
    delete_core: Callable[[], None] = field(default=lambda: None)
    on_submit: Callable[[str], None] = field(default=lambda *a: None)

    # history 组
    make_snapshot: Callable[..., Any] = field(default=lambda: None)
    push_history: Callable[[], None] = field(default=lambda: None)
    push_line_edit: Callable[[int, str], None] = field(default=lambda *a: None)
    maybe_push_history: Callable[[], None] = field(default=lambda: None)
    undo: Callable[[], None] = field(default=lambda: None)
    redo: Callable[[], None] = field(default=lambda: None)

    # navigation 组
    move_left: Callable[[], None] = field(default=lambda: None)
    move_right: Callable[[], None] = field(default=lambda: None)
    move_home: Callable[[], None] = field(default=lambda: None)
    move_end: Callable[[], None] = field(default=lambda: None)
    move_doc_start: Callable[[], None] = field(default=lambda: None)
    move_doc_end: Callable[[], None] = field(default=lambda: None)
    move_up: Callable[[], None] = field(default=lambda: None)
    move_down: Callable[[], None] = field(default=lambda: None)
    move_vline: Callable[[int, int], None] = field(default=lambda *a: None)
    page_up: Callable[[], None] = field(default=lambda: None)
    page_down: Callable[[], None] = field(default=lambda: None)
    jump_to: Callable[[int, int | None], None] = field(default=lambda *a: None)
    cursor_vline_info: Callable[..., Any] = field(default=lambda *a: None)
    get_line_visual_lines: Callable[..., Any] = field(default=lambda *a: None)
    link_tab_jump: Callable[[int], bool] = field(default=lambda *a: False)

    # scroll 组
    on_scroll: Callable[[Any], None] = field(default=lambda *a: None)
    get_scroll_state: Callable[[], tuple[float, float, float]] = field(
        default=lambda: (0.0, 0.0, 0.0)
    )
    get_top_line: Callable[[], int] = field(default=lambda: 0)
    scroll_to_offset: Callable[[float], None] = field(default=lambda *a: None)
    on_content_resize: Callable[[Any], None] = field(default=lambda *a: None)
    on_line_size_change: Callable[[int, float], None] = field(default=lambda *a: None)
    ensure_visible: Callable[..., None] = field(default=lambda *a: None)
    safe_scroll_to: Any = field(default=None)
    estimate_line_height: Callable[[int], float] = field(default=lambda *a: 0.0)
    estimate_line_offset: Callable[[int], float] = field(default=lambda *a: 0.0)
    hit_test_line_x: Callable[[int, float], int] = field(default=lambda *a: 0)
    get_layout_cache: Callable[..., Any] = field(default=lambda: None)
    hit_test_xy: Callable[..., Any] = field(default=lambda *a: None)
    page_vlines: Callable[[], int] = field(default=lambda: 0)
    scroll_by_page: Any = field(default=None)
    reset_line_heights: Callable[[], None] = field(default=lambda: None)
    get_cursor_row_col: Callable[[], tuple[int, int]] = field(default=lambda: (0, 0))
    build_highlight_map: Callable[[], dict[int, tuple[int, int]]] = field(default=lambda: {})

    # outward 组
    step_left: Callable[..., Any] = field(default=lambda *a: None)
    step_right: Callable[..., Any] = field(default=lambda *a: None)
    step_up: Callable[..., Any] = field(default=lambda *a: None)
    step_down: Callable[..., Any] = field(default=lambda *a: None)
    step_home: Callable[..., Any] = field(default=lambda *a: None)
    step_end: Callable[..., Any] = field(default=lambda *a: None)
    start_outward_from_point: Callable[..., None] = field(default=lambda *a: None)
    extend_outward: Callable[..., None] = field(default=lambda *a: None)
    extend_outward_step: Callable[..., None] = field(default=lambda *a: None)
    select_word_at: Callable[[int, int], None] = field(default=lambda *a: None)
    on_extend_outward: Callable[..., None] = field(default=lambda *a: None)
    on_pan_start_outward: Callable[..., None] = field(default=lambda *a: None)
    on_pan_end_outward: Callable[[], None] = field(default=lambda: None)
    delete_raw_range: Callable[..., None] = field(default=lambda *a: None)
    handle_outward_delete: Callable[[], None] = field(default=lambda: None)
    handle_outward_enter: Callable[[], None] = field(default=lambda: None)
    handle_outward_cut: Any = field(default=None)
    handle_outward_copy: Any = field(default=None)
    select_all: Callable[[], None] = field(default=lambda: None)
    clear_outward_sel: Callable[[], None] = field(default=lambda: None)

    # indent 组
    indent_or_outdent: Callable[[int], None] = field(default=lambda *a: None)
    indent_outward_lists: Callable[[int], bool] = field(default=lambda *a: False)
    new_line_after: Callable[[int], None] = field(default=lambda *a: None)

    # blocks 组
    set_block: Callable[..., None] = field(default=lambda *a: None)
    toggle_task: Callable[[int], None] = field(default=lambda *a: None)
    toggle_task_at_cursor: Callable[[], None] = field(default=lambda: None)
    format_task: Callable[[], None] = field(default=lambda: None)
    format_table: Callable[[], None] = field(default=lambda: None)
    format_document: Callable[[], None] = field(default=lambda: None)
    change_lang: Callable[[int, str], None] = field(default=lambda *a: None)
    insert_text: Callable[[str], None] = field(default=lambda *a: None)

    # inline_format 组
    apply_inline_format: Callable[[str], None] = field(default=lambda *a: None)
    insert_inline_at: Callable[[str, int, int], None] = field(default=lambda *a: None)
    apply_outward_wrap: Callable[[str], None] = field(default=lambda *a: None)
    handle_outward_type_char: Callable[[str], None] = field(default=lambda *a: None)

    # clipboard 组
    compute_markdown_from_text: Callable[[str], str] = field(default=lambda *a: "")
    handle_delete_selection: Callable[[str], None] = field(default=lambda *a: None)
    handle_cut: Any = field(default=None)
    cut_current_line: Any = field(default=None)
    copy_current_line: Any = field(default=None)
    apply_inline_format_to_selection: Callable[[str, str], None] = field(default=lambda *a: None)
    on_selection_area_change: Callable[[Any], None] = field(default=lambda *a: None)

    # selection toolbar 组（选区悬浮工具条）
    # run_selection_toolbar_action(key)：按钮点击分发（剪切 / 复制 / 粘贴 / 行内格式 fmt 名）
    # refresh_selection_toolbar(immediate=False)：触发浮条重算（滚动节流；手势结束立即）
    run_selection_toolbar_action: Callable[[str], None] = field(default=lambda key: None)
    refresh_selection_toolbar: Callable[..., None] = field(default=lambda immediate=False: None)

    # fence 组
    on_change_code: Callable[[int, str], None] = field(default=lambda *a: None)
    on_code_focus: Callable[[int], None] = field(default=lambda *a: None)
    on_code_blur: Callable[[int], None] = field(default=lambda *a: None)
    # 代码块编辑框光标/选区变化：记录 (value, base, extent) 到 code_caret_ref
    on_code_selection: Callable[..., None] = field(default=lambda *a: None)
    # 空代码块 Backspace 删除：返回 True 已处理（消费 Backspace），False 未处理
    handle_code_backspace: Callable[[int], bool] = field(default=lambda *a: False)
    # 代码块边界方向键跳出（↑/← 向上、↓/→ 向下）：返回 True 已处理，False 未处理
    handle_code_exit: Callable[[str], bool] = field(default=lambda *a: False)
    on_change_math: Callable[[int, str], None] = field(default=lambda *a: None)
    on_math_focus: Callable[[int], None] = field(default=lambda *a: None)
    on_math_blur: Callable[[int], None] = field(default=lambda *a: None)
    on_change_cell: Callable[[int, int, str], None] = field(default=lambda *a: None)
    on_table_op: Callable[[str, dict], None] = field(default=lambda *a: None)
    on_table_focus: Callable[[], None] = field(default=lambda: None)
    on_table_blur: Callable[[], None] = field(default=lambda: None)

    # raw_mode 组
    toggle_raw: Callable[[], None] = field(default=lambda: None)
    toggle_focus_mode: Callable[[], None] = field(default=lambda: None)
    on_blur: Callable[[], None] = field(default=lambda: None)
    on_cursor_focus: Callable[[], None] = field(default=lambda: None)
    suppress_blur_for_click: Callable[[], None] = field(default=lambda: None)
    on_raw_change: Callable[[str], None] = field(default=lambda *a: None)

    # focus 组（use_effect 回调）
    focus_cursor_field: Callable[[], None] = field(default=lambda: None)
    # 动作入口（EditorActions.focus_document）：先释放外部输入焦点域再聚焦编辑器
    take_document_focus: Callable[[], None] = field(default=lambda: None)
    focus_math_field: Callable[[], None] = field(default=lambda: None)

    # key 组
    on_key_down: Callable[[Any], None] = field(default=lambda *a: None)
    on_key_up: Callable[[Any], None] = field(default=lambda *a: None)
    on_key_repeat: Callable[[Any], None] = field(default=lambda *a: None)

    # replace 组（搜索面板触发，作用于当前文档；new_text 已完成反向引用展开）
    replace_match_in_doc: Callable = field(default=lambda *a: None)
    replace_all_in_doc: Callable = field(default=lambda *a: 0)

    # image 组（图片右键菜单 / 选择 / 编辑 / 预览 / 缩放 + Ctrl+V 图片粘贴）
    on_image_action: Callable[[str, int, int, str, str], None] = field(default=lambda *a: None)
    on_image_select: Callable[[int, int], None] = field(default=lambda *a: None)
    on_image_edit: Callable[[int, int], None] = field(default=lambda *a: None)
    on_image_zoom: Callable[[int, int], None] = field(default=lambda *a: None)
    on_image_resize: Callable[[int, int, int, int], None] = field(default=lambda *a: None)
    clear_image_selection: Callable[[], None] = field(default=lambda: None)

    # callout 组（提示卡标题点击切换展开 / 收起）
    on_callout_toggle: Callable[[int], None] = field(default=lambda *a: None)
    # async：True 已处理图片粘贴（调用方跳过文本粘贴），False 剪贴板无图片
    paste_image_from_clipboard: Callable[..., Awaitable[bool]] = field(default=_noop_awaitable)

    # ============ 多光标装配槽（build_multi_cursor 装配）============
    # add_secondary_cursor(li, off)：Alt+Click 切换副光标
    # add_column_cursors(target_li, target_off)：Alt+Shift+Click 列光标
    # clear_secondary_cursors()：清空所有副光标（Escape）
    # broadcast_char_input(removed_len, inserted)：主光标输入后同步到副光标
    # broadcast_backspace() / broadcast_delete()：删除键同步
    # broadcast_move_left() / broadcast_move_right()：左右移动同步
    # broadcast_extend_left() / broadcast_extend_right()：Shift+Left/Right 选区同步
    # broadcast_submit(value)：Enter 同步分行
    # has_secondary_cursors()：是否有多光标（用于路由判断）
    add_secondary_cursor: Callable[[int, int], None] = field(default=lambda *a: None)
    add_column_cursors: Callable[[int, int], None] = field(default=lambda *a: None)
    clear_secondary_cursors: Callable[[], None] = field(default=lambda: None)
    broadcast_char_input: Callable[[int, str], None] = field(default=lambda *a: None)
    broadcast_backspace: Callable[[], None] = field(default=lambda: None)
    broadcast_delete: Callable[[], None] = field(default=lambda: None)
    broadcast_move_left: Callable[[], None] = field(default=lambda: None)
    broadcast_move_right: Callable[[], None] = field(default=lambda: None)
    broadcast_extend_left: Callable[[], None] = field(default=lambda: None)
    broadcast_extend_right: Callable[[], None] = field(default=lambda: None)
    broadcast_submit: Callable[[str], None] = field(default=lambda *a: None)
    has_secondary_cursors: Callable[[], bool] = field(default=lambda: False)
    # remap_secondary_cursors(mapper)：批量行编辑后按 mapper(li, off)->new_off 平移副光标
    remap_secondary_cursors: Callable[[Any], None] = field(default=lambda *a: None)
    extend_selection_left: Callable[[], None] = field(default=lambda: None)
    extend_selection_right: Callable[[], None] = field(default=lambda: None)
    extend_selection_home: Callable[[], None] = field(default=lambda: None)
    extend_selection_end: Callable[[], None] = field(default=lambda: None)
    # 多光标剪贴板（Ctrl+C/X/V 同步选区操作）
    has_multi_cursor_selection: Callable[[], bool] = field(default=lambda: False)
    collect_multi_cursor_text: Callable[[], list[str] | None] = field(default=lambda: None)
    copy_multi_cursor_selection: Callable[[], Awaitable[None]] = field(default=lambda: None)
    cut_multi_cursor_selection: Callable[[], Awaitable[None]] = field(default=lambda: None)
    paste_to_multi_cursors: Callable[[str], None] = field(default=lambda *a: None)
    paste_to_multi_cursors_plain: Callable[[str], None] = field(default=lambda *a: None)

    # ============ 语法补全（[[笔记 / [[笔记#标题 / #标签）============
    # completion：组件持有的 CompletionState | None（由 __init__ 渲染期同步）
    completion: Any = field(default=None)
    set_completion: Callable[[Any], None] = field(default=lambda value: None)
    completion_move: Callable[[int], None] = field(default=lambda delta: None)
    completion_pick: Callable[[int], None] = field(default=lambda index: None)
    completion_accept: Callable[[], None] = field(default=lambda: None)
    completion_cancel: Callable[[], None] = field(default=lambda: None)
    # refresh_completion_position()：滚动时让弹层重算位置（节流，无弹层零开销）
    refresh_completion_position: Callable[..., None] = field(default=lambda: None)

    # ============ 文档内搜索（浮层）============
    # Props：search_hits = {li: [(s, e, is_current)]}（raw 偏移；is_current 单行至多一个），
    # 命中行进入行级渲染装饰（仅 bgcolor，不改排版/测量）；search_hits_version 在
    # 搜索数据变化时递增，兜底 LineView @ft.memo 失效。
    search_hits: dict[int, list] = field(default_factory=dict)
    search_hits_version: int = 0
    # scroll 组装配槽：搜索跳转（视口中部平滑滚动）
    reveal_match: Callable[[int, int | None], None] = field(default=lambda *a: None)

    @classmethod
    def wiring_slots(cls) -> frozenset[str]:
        """返回「同名自动装配」契约字段名集合（工厂返回 key 必须落在此集合内）。

        显式声明而非推导，是为了让契约可读、可被测试静态比对：新增槽位必须同时
        在这里登记并由某个 build_xxx 提供，否则 tests/test_editor_wiring.py 失败。
        """
        return _WIRING_SLOTS


# 装配槽契约：与上方「装配槽」区块字段一一对应（新增槽位必须同时登记到此处）。
_WIRING_SLOTS: frozenset[str] = frozenset(
    {
        "mark_dirty",
        "set_outward_sel",
        "request_line_window",
        # cursor 组
        "cursor_base",
        "set_cursor",
        "end_input_session",
        "on_tap_line",
        "on_tap_doc_end",
        "handle_char_input",
        "handle_paste",
        "handle_paste_plain",
        "backspace_core",
        "delete_core",
        "on_submit",
        # history 组
        "make_snapshot",
        "push_history",
        "push_line_edit",
        "maybe_push_history",
        "undo",
        "redo",
        # navigation 组
        "move_left",
        "move_right",
        "move_home",
        "move_end",
        "move_doc_start",
        "move_doc_end",
        "move_up",
        "move_down",
        "move_vline",
        "page_up",
        "page_down",
        "jump_to",
        "cursor_vline_info",
        "get_line_visual_lines",
        "link_tab_jump",
        # scroll 组
        "on_scroll",
        "get_scroll_state",
        "get_top_line",
        "scroll_to_offset",
        "on_content_resize",
        "on_line_size_change",
        "ensure_visible",
        "safe_scroll_to",
        "estimate_line_height",
        "estimate_line_offset",
        "hit_test_line_x",
        "get_layout_cache",
        "hit_test_xy",
        "page_vlines",
        "scroll_by_page",
        "reset_line_heights",
        "get_cursor_row_col",
        "build_highlight_map",
        "reveal_match",
        # outward 组
        "step_left",
        "step_right",
        "step_up",
        "step_down",
        "step_home",
        "step_end",
        "start_outward_from_point",
        "extend_outward",
        "extend_outward_step",
        "select_word_at",
        "on_extend_outward",
        "on_pan_start_outward",
        "on_pan_end_outward",
        "delete_raw_range",
        "handle_outward_delete",
        "handle_outward_cut",
        "handle_outward_copy",
        "handle_outward_enter",
        "select_all",
        "clear_outward_sel",
        # indent 组
        "indent_or_outdent",
        "indent_outward_lists",
        "new_line_after",
        # blocks 组
        "set_block",
        "toggle_task",
        "toggle_task_at_cursor",
        "format_task",
        "format_table",
        "format_document",
        "change_lang",
        "insert_text",
        # inline_format 组
        "apply_inline_format",
        "insert_inline_at",
        "apply_outward_wrap",
        "handle_outward_type_char",
        # clipboard 组
        "compute_markdown_from_text",
        "handle_delete_selection",
        "handle_cut",
        "cut_current_line",
        "copy_current_line",
        "apply_inline_format_to_selection",
        "on_selection_area_change",
        # fence 组
        "on_change_code",
        "on_code_focus",
        "on_code_blur",
        "on_code_selection",
        "handle_code_backspace",
        "handle_code_exit",
        "on_change_math",
        "on_math_focus",
        "on_math_blur",
        "on_change_cell",
        "on_table_op",
        "on_table_focus",
        "on_table_blur",
        # raw_mode 组
        "toggle_raw",
        "toggle_focus_mode",
        "on_blur",
        "on_cursor_focus",
        "suppress_blur_for_click",
        "on_raw_change",
        # focus 组
        "focus_cursor_field",
        "take_document_focus",
        "focus_math_field",
        # key 组
        "on_key_down",
        "on_key_up",
        "on_key_repeat",
        # replace 组
        "replace_match_in_doc",
        "replace_all_in_doc",
        # image 组
        "on_image_action",
        "paste_image_from_clipboard",
        "on_image_select",
        "on_image_edit",
        "on_image_zoom",
        "on_image_resize",
        "clear_image_selection",
        # callout 组
        "on_callout_toggle",
        # completion 组
        "completion_move",
        "completion_pick",
        "completion_accept",
        "completion_cancel",
        "refresh_completion_position",
        # selection toolbar 组
        "run_selection_toolbar_action",
        "refresh_selection_toolbar",
        # multi_cursor 组
        "add_secondary_cursor",
        "add_column_cursors",
        "clear_secondary_cursors",
        "broadcast_char_input",
        "broadcast_backspace",
        "broadcast_delete",
        "broadcast_move_left",
        "broadcast_move_right",
        "broadcast_extend_left",
        "broadcast_extend_right",
        "broadcast_submit",
        "has_secondary_cursors",
        "remap_secondary_cursors",
        "extend_selection_left",
        "extend_selection_right",
        "extend_selection_home",
        "extend_selection_end",
        "has_multi_cursor_selection",
        "collect_multi_cursor_text",
        "copy_multi_cursor_selection",
        "cut_multi_cursor_selection",
        "paste_to_multi_cursors",
        "paste_to_multi_cursors_plain",
    }
)
