"""左侧侧边栏：文件 / 大纲 / 搜索三面板。

- 文件面板：全类型文件树 + 搜索过滤（可点开的范围见 `utils.text_formats`：
  Markdown 走行结构编辑，.txt/.py 等纯文本按代码块渲染）。根目录优先级：
  settings.workspace_folder（显式「打开文件夹」锚定的工作区）>
  当前打开文件所在目录 > 最近文件列表（settings.recent_files）。
  工作区模式下打开子目录文件时文件树仍以工作区根排布，不随当前文件目录漂移；
  顶部显示文件夹标题带（文件夹名 + 关闭文件夹 / 新建文件 / 新建文件夹 /
  全部收起 / 定位到当前文件，见 _folder_header），并在树中高亮当前打开的文件。
- 文件树多选：Shift+点击从锚点连选、Ctrl+点击增删选区，拖起选中行批量移动。
- 大纲面板：从 document.lines 派生标题树，点击跳转到对应行。
- 搜索面板：4 选项（区分大小写/整个单词/正则/搜索文件夹）行级匹配，关键词高亮预览，
  点击跳转到精确 offset；跨文件搜索按文件分组（VSCode 风格）。

跳转通过 on_jump_to_line(li, off) 回调上抛（off=None 退化为行首），由 App 转发到
editor.nav_ref.jump_to_line。跨文件结果点击通过 on_open_file_and_jump(path, li, off)
上抛，App 用 pending_jump 机制处理"打开后跳转"时序。
大纲/搜索由 Sidebar 从 document.lines 自行派生（document 是 @ft.observable，实时刷新）。
"""

import asyncio
import contextlib
import logging
import os
from collections.abc import Callable, Sequence
from typing import Any

import ui

from cs_text_editor.models.document import Document
from cs_text_editor.services import shortcut
from cs_text_editor.services.file_io import read_text_auto, read_text_detailed
from cs_text_editor.services.file_ops import unique_new_name
from cs_text_editor.services.file_tree import (
    collect_text_paths,
    file_icon,
    file_row_icon_data,
    filter_tree,
    flatten_tree,
    scan_files,
    tree_signature,
    watch_fs_changes,
)
from cs_text_editor.services.knowledge_service import get_knowledge_service
from cs_text_editor.services.search import (
    MAX_CROSS_FILES,
    MAX_CROSS_TOTAL,
    MAX_FILE_SIZE,
    PREVIEW_RADIUS,
    build_query_regex,
    expand_replacement,
    find_match_at,
    flatten_cross_matches,
    flatten_matches,
    match_lines,
    replace_in_file_text,
    search_in_file,
    search_terms_in_file,
    split_search_terms,
)
from cs_text_editor.styles import (
    FONT_MAIN,
    FONT_MAIN_FALLBACK,
    FONT_MONO,
    TOPBAR_H,
    Colors,
    Radius,
    Spacing,
    _current_colors,
    only_border,
)
from cs_text_editor.utils import text_formats
from cs_text_editor.views import _line_helpers
from cs_text_editor.views._file_menu import FileContextMenuLayer, FileMenuState
from cs_text_editor.views._row_cache import RowCache
from cs_text_editor.views._tree_selection import (
    SelectionState,
    SelectMode,
    drag_payload_for,
    reconcile_selection,
    remap_moved_path,
    remove_paths,
    selection_for_click,
)
from cs_text_editor.views._widgets import (
    _compact_btn,
    _drag_feedback,
    _empty_hint,
    _list_item,
    _option_pill,
    _search_box,
    _wrap_blank_context_menu,
    _wrap_context_menu,
    _wrap_draggable,
    _wrap_drop_target,
    _wrap_row_gesture,
)
from cs_text_editor.views.native_scope import (
    DOMAIN_FILE_RENAME,
    DOMAIN_GLOBAL_REPLACE,
    DOMAIN_GLOBAL_SEARCH,
    DOMAIN_SIDEBAR_FILTER,
    clear_native_focus,
    native_focus_hooks,
)

log = logging.getLogger(__name__)

# 跨文件搜索性能保护：见 services.search 的 MAX_* 常量。

# 搜索结果预览的行文本缓存：normcase(abspath) → ((mtime_ns, size), [line, ...])
# 一个文件分组几十条结果都读同一文件，缓存避免重复整篇解码（见 _file_lines）。
_LINE_CACHE: dict[str, tuple[tuple[int, int], list[str]]] = {}

# ---- 文件树行几何与定位滚动（声明式常量，供 ListView / 纯函数 / 测试共用）----
# 行高定长（含上下内边距）：ListView.item_extent 据此精确算滚动范围与总高，
# 「定位到当前文件」按 行高 × 行下标 直接算出目标偏移（tree_reveal_offset）。
_TREE_ROW_H = 28
_TREE_LIST_PAD = Spacing.XS  # 文件树 ListView 上下内边距（与 offset 换算共用同一值）
_REVEAL_DURATION = 160  # 定位滚动动画时长（ms，与大纲跟随滚动一致）
_REVEAL_SETTLE_S = 0.05  # 展开 / 清过滤后等客户端应用新行树的间隔（秒）

# 工作区文件夹标题带按钮几何：24px 触控区 + 14px 图标，不撑高 32px 标题带。
_TITLE_BTN = 24
_TITLE_ICON = 14


def _click_with_path(handler: Callable[[str], None], path: str) -> Callable[[object], None]:
    """返回绑定 path 的点击回调；path 在工厂里显式绑定，循环内也不会晚绑定。"""

    def on_click(e) -> None:
        handler(path)

    return on_click


def _display_file_name(name: str) -> str:
    """文件树常态显示名：Markdown 文档隐藏扩展名（.md / .markdown），改名时显示全名。"""
    lower = name.lower()
    for ext in text_formats.MARKDOWN_EXTS:
        if lower.endswith(ext) and len(name) > len(ext):
            return name[: -len(ext)]
    return name


def _path_in_root(path: str | None, root_dir: str | None) -> bool:
    """path 是否位于 root_dir 目录树内（含 root_dir 自身）；跨盘符 / 根目录外返回 False。"""
    if not path or not root_dir:
        return False
    try:
        rel = os.path.relpath(path, root_dir)
    except ValueError:
        return False  # Windows 跨盘符 relpath 抛 ValueError
    return not (rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel))


def _ancestor_dirs_for(
    path: str | None, root_dir: str | None, *, include_self: bool = False
) -> frozenset[str]:
    """path 位于 root_dir 树内时返回其祖先目录链（自根逐级拼接，不含 root 自身）。

    默认用于文件路径（最后一段是文件名，不是目录）；``include_self=True`` 用于目录
    目标（行内新建的落点目录自身也要展开，新行才会出现在它下面）。已在根级（含根
    目录自身）或不在 root_dir 内时返回空集合。
    """
    if not path or not _path_in_root(path, root_dir) or not root_dir:
        return frozenset()
    rel = os.path.relpath(path, root_dir)
    if rel in (".", ""):
        return frozenset()
    parts = rel.split(os.sep)
    if not include_self:
        parts = parts[:-1]
    ancestors: set[str] = set()
    cur = root_dir
    for part in parts:
        cur = os.path.join(cur, part)
        ancestors.add(cur)
    return frozenset(ancestors)


def _flat_index_of(
    flat: Sequence[tuple[str, str, str | None, int]], path: str | None
) -> int | None:
    """扁平行列表中 path 对应的行下标（normcase(abspath) 比对）；不在树中返回 None。"""
    if not path:
        return None
    target = os.path.normcase(os.path.abspath(path))
    for i, (_kind, _name, ab, _depth) in enumerate(flat):
        if ab and os.path.normcase(os.path.abspath(ab)) == target:
            return i
    return None


def tree_reveal_offset(index: int, *, offset: float, viewport: float) -> float | None:
    """把文件树第 index 行带进视口所需的目标滚动偏移；该行仍露在视口内时返回 None。

    纯函数（行高定长 ``_TREE_ROW_H``，全程乘法无实测）：``offset`` 为当前滚动像素，
    ``viewport`` 为视口高度。判定口径与大纲跟随一致——只要目标行还露着一截就不动
    （避免「定位」把已在眼前的列表无谓地跳一下）；完全在视口上方 → 贴顶，完全在
    下方 → 贴底，两端各留 ``_TREE_LIST_PAD`` 呼吸位。视口高未知（<= 0，首帧尚未
    量到）时退化为滚到该行贴顶。
    """
    top = _TREE_LIST_PAD + index * _TREE_ROW_H
    bottom = top + _TREE_ROW_H
    if viewport <= 0:
        return float(max(0, top - _TREE_LIST_PAD))
    if top < offset + viewport and bottom > offset:
        return None  # 还露在视口里 → 不打扰
    target = top - _TREE_LIST_PAD if top < offset else bottom + _TREE_LIST_PAD - viewport
    return float(max(0, target))


def _title_action(
    icon: str,
    tooltip: str,
    on_click: Callable[[], None] | None,
    c: Colors,
    *,
    enabled: bool = True,
) -> ui.Control:
    """文件夹标题带动作按钮：24px 紧凑图标按钮（与搜索选项行同款）；不可用时置灰禁用。"""
    if enabled and on_click is not None:
        cb = on_click

        def _handle(_e: Any) -> None:
            cb()

        handler: Callable[[Any], None] | None = _handle
    else:
        handler = None
    return _compact_btn(
        icon,
        tooltip,
        handler,
        c,
        icon_size=_TITLE_ICON,
        box=_TITLE_BTN,
        disabled=handler is None,
    )


def _folder_header(
    root_label: str,
    c: Colors,
    *,
    on_close_folder: Callable[[], None] | None,
    on_new_file: Callable[[], None] | None,
    on_new_folder: Callable[[], None] | None,
    on_collapse_all: Callable[[], None] | None,
    on_reveal_current: Callable[[], None] | None,
    can_collapse_all: bool,
    can_reveal_current: bool,
) -> ui.Control:
    """工作区文件夹标题带（32px，与标签行 / 大纲头部同高同底色）：文件夹名 + 动作按钮组。

    布局：[📁 文件夹名（省略）]  [✕ 关闭文件夹] │ [新建文件][新建文件夹][全部收起][定位到当前文件]
    关闭按钮在左，其后 1px 发丝线分隔出对文件夹的四个动作（顺序固定，tooltip 即文案）；
    按钮统一 24px 紧凑图标按钮，不撑高标题带。条件不满足的动作禁用置灰：
    ``can_collapse_all``（无可收起的展开目录 / 无过滤词）、``can_reveal_current``
    （当前文件不在工作区内）。
    """
    actions = ui.Row(
        controls=[
            _title_action(ui.Icons.CLOSE, "关闭文件夹", on_close_folder, c),
            ui.Container(width=1, height=12, bgcolor=c.border),
            _title_action(ui.Icons.NOTE_ADD, "新建文件", on_new_file, c),
            _title_action(ui.Icons.CREATE_NEW_FOLDER, "新建文件夹", on_new_folder, c),
            _title_action(
                ui.Icons.UNFOLD_LESS,
                "全部收起",
                on_collapse_all,
                c,
                enabled=can_collapse_all,
            ),
            _title_action(
                ui.Icons.MY_LOCATION,
                "定位到当前文件",
                on_reveal_current,
                c,
                enabled=can_reveal_current,
            ),
        ],
        spacing=Spacing.XS,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
        tight=True,
    )
    row = ui.Row(
        controls=[
            ui.Icon(ui.Icons.FOLDER_OPEN, size=_TITLE_ICON, color=c.muted),
            ui.Text(
                root_label,
                size=11,
                color=c.muted,
                font_family=FONT_MAIN,
                weight=ui.FontWeight.W_600,
                max_lines=1,
                overflow=ui.TextOverflow.ELLIPSIS,
                expand=True,
                tooltip=root_label,
            ),
            actions,
        ],
        spacing=Spacing.SM,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )
    return ui.Container(
        border=only_border(bottom=ui.BorderSide(1, c.border)),
        content=ui.Container(
            height=TOPBAR_H,
            bgcolor=c.toolbar_bg,
            padding=ui.Padding.symmetric(horizontal=Spacing.LG, vertical=0),
            alignment=ui.Alignment.CENTER_LEFT,
            content=row,
        ),
    )


def _file_row(
    name: str,
    name_tooltip: str,
    icon_name: str,
    icon_color: str,
    is_active: bool,
    indent: int,
    c: Colors,
    on_click: Callable[[Any], None] | None,
    *,
    focused: bool = False,
    rename_field: ui.Control | None = None,
    selected: bool = False,
) -> ui.Container:
    """文件行：chevron 占位 + 图标 + 名称（或原位重命名输入框）。

    .lnk 一律 SHORTCUT 图标，与 .md 文档图标一眼可分；当前文档用 link 主题色提示。
    参数全部显式传入（不在循环里闭包捕获），同一行可安全构造两次（行本体 + 拖拽占位）。
    行高锁定 ``_TREE_ROW_H``：与 ListView.item_extent 同一口径，定位滚动可精确复算。
    """
    editing = rename_field is not None
    name_control: ui.Control = (
        rename_field
        if rename_field is not None
        else ui.Text(
            name,
            size=12,
            color=c.text,
            font_family=FONT_MAIN,
            weight=ui.FontWeight.W_600
            if (is_active or focused or selected)
            else ui.FontWeight.NORMAL,
            max_lines=1,
            overflow=ui.TextOverflow.ELLIPSIS,
            expand=True,
            tooltip=name_tooltip,
        )
    )
    return _list_item(
        ui.Row(
            controls=[
                ui.Container(width=14),  # chevron 占位，与文件夹行对齐
                ui.Icon(
                    icon_name,
                    size=13,
                    color=c.link if (is_active or focused) else icon_color,
                ),
                name_control,
            ],
            spacing=Spacing.MD,
        ),
        c,
        on_click=on_click,
        indent=indent,
        active=is_active,
        focused=focused,
        editing=editing,
        selected=selected,
        height=_TREE_ROW_H,
    )


def _dir_row(
    name: str,
    chevron_icon: str,
    folder_icon: str,
    indent: int,
    c: Colors,
    on_click: Callable[[Any], None] | None,
    *,
    focused: bool = False,
    rename_field: ui.Control | None = None,
    selected: bool = False,
) -> ui.Container:
    """文件夹行：chevron（▸折叠 / ▾展开）+ 动态 folder icon + 整行点击 toggle。"""
    editing = rename_field is not None
    name_control: ui.Control = (
        rename_field
        if rename_field is not None
        else ui.Text(
            name,
            size=12,
            color=c.text,
            font_family=FONT_MAIN,
            weight=ui.FontWeight.W_600,
            max_lines=1,
            overflow=ui.TextOverflow.ELLIPSIS,
            expand=True,
        )
    )
    icon_color = c.link if focused else c.muted
    return _list_item(
        ui.Row(
            controls=[
                ui.Icon(chevron_icon, size=14, color=icon_color),
                ui.Icon(folder_icon, size=13, color=icon_color),
                name_control,
            ],
            spacing=Spacing.MD,
        ),
        c,
        on_click=on_click,
        indent=indent,
        focused=focused,
        editing=editing,
        selected=selected,
        height=_TREE_ROW_H,
    )


def _inline_name_field(
    seed: str,
    c,
    native_ref: ui.Ref | None,
    on_change: Callable[[str], None] | None,
    on_commit: Callable[[str | None], None] | None,
    field_ref: ui.Ref | None = None,
) -> ui.Control:
    """文件名原位编辑框：预填原名并全选，回车 / 失焦提交，Esc 由分发器取消。

    不用受控 state 逐键回写（每次击键重渲染会重建 TextField 丢焦点）：输入文本只记
    入 ref，回调在提交时读取；只有进入 / 退出编辑才变更 state。

    field_ref：输入框引用。Flutter 的 ``autofocus`` 只在焦点域里没有别的焦点时
    才生效（编辑器光标常已持有焦点）→ 由 Sidebar 的 effect 经此 ref 主动
    ``focus()``，进入修改态时把键盘焦点放在输入框并激活编辑光标。
    """
    focus_h, _blur_h = native_focus_hooks(native_ref, DOMAIN_FILE_RENAME)

    def _on_change(e):
        if on_change is not None:
            on_change(e.control.value)

    def _on_submit(e):
        if on_commit is not None:
            on_commit(e.control.value)

    def _on_blur(e):
        # 不在此处清焦点域 token：由「当前重命名行」的提交 / 取消路径统一清（带路径
        # 校验），否则旧输入框卸载时的 blur 可能误清新输入框的 token / 误提交新目标。
        if on_commit is not None:
            on_commit(None)

    def _on_focus(e=None):
        if focus_h is not None:
            focus_h(e)

    return ui.TextField(
        value=seed,
        autofocus=True,
        # 进入即全选原名：直接输入新名而是不改地追加（资源管理器 / VSCode 直觉）
        selection=ui.TextSelection(0, len(seed)),
        dense=True,
        border=ui.NoInputBorder(),
        filled=False,
        bgcolor=ui.Colors.TRANSPARENT,
        content_padding=ui.Padding.symmetric(horizontal=0, vertical=0),
        text_size=12,
        text_style=ui.TextStyle(
            font_family=FONT_MAIN,
            font_family_fallback=FONT_MAIN_FALLBACK,
            size=12,
            color=c.text,
            weight=ui.FontWeight.W_500,
        ),
        cursor_color=c.link,
        selection_color=ui.Colors.with_opacity(0.28, c.link),
        on_change=_on_change,
        on_submit=_on_submit,
        on_blur=_on_blur,
        on_focus=_on_focus,
        ref=field_ref,
        expand=True,
    )


def _build_preview_spans(
    raw: str,
    matches: list[tuple[int, int]],
    c,
    radius: int = PREVIEW_RADIUS,
) -> ui.Text:
    """构造带高亮的预览文本：匹配段 bgcolor=search_match_bg。

    窗口以首个匹配为中心，前后各 radius 字符；截断处加 …。
    用 ft.Text(spans=...) 单控件支持行内自动换行与 max_lines 截断。
    """
    if not raw:
        return ui.Text("", size=11, font_family=FONT_MONO)
    if not matches:
        return ui.Text(
            raw[: radius * 2],
            size=11,
            color=c.text,
            font_family=FONT_MONO,
            max_lines=2,
            overflow=ui.TextOverflow.ELLIPSIS,
        )

    first_start = matches[0][0]
    win_start = max(0, first_start - radius)
    # 扩展 win_end 到包含首个匹配完整结尾
    win_end = min(len(raw), max(first_start + radius, matches[0][1]))
    prefix = "…" if win_start > 0 else ""
    suffix = "…" if win_end < len(raw) else ""

    spans: list[ui.TextSpan] = []
    if prefix:
        spans.append(
            ui.TextSpan(prefix, ui.TextStyle(size=11, color=c.muted, font_family=FONT_MONO))
        )

    pos = win_start
    base_style = ui.TextStyle(size=11, color=c.text, font_family=FONT_MONO)
    match_style = ui.TextStyle(
        size=11,
        color=c.search_match_fg,
        bgcolor=c.search_match_bg,
        font_family=FONT_MONO,
    )
    for s, e in matches:
        if e <= win_start or s >= win_end:
            continue
        ms, me = max(s, win_start), min(e, win_end)
        if ms > pos:
            spans.append(ui.TextSpan(raw[pos:ms], base_style))
        spans.append(ui.TextSpan(raw[ms:me], match_style))
        pos = me
    if pos < win_end:
        spans.append(ui.TextSpan(raw[pos:win_end], base_style))
    if suffix:
        spans.append(
            ui.TextSpan(suffix, ui.TextStyle(size=11, color=c.muted, font_family=FONT_MONO))
        )

    return ui.Text(spans=spans, max_lines=2, overflow=ui.TextOverflow.ELLIPSIS)


def _resolve_files_root(
    workspace_folder: str | None, file_path: str | None
) -> tuple[str | None, str | None, bool]:
    """计算文件面板根目录与展示标签。

    优先级：workspace_folder（显式「打开文件夹」锚定的工作区，须为现存目录）>
    当前文件所在目录 > None（最近文件列表）。

    返回 (root_dir, root_label, is_workspace)：
    - 工作区模式：root_label 为文件夹名，is_workspace=True
    - 文件目录模式：root_label=None，is_workspace=False
    - 无根：root_dir=None，is_workspace=False
    """
    if workspace_folder and os.path.isdir(workspace_folder):
        return workspace_folder, os.path.basename(workspace_folder) or workspace_folder, True
    if file_path:
        return os.path.dirname(file_path), None, False
    return None, None, False


def _render_files_panel(
    file_path: str | None,
    recent_files: list[str],
    root_dir: str | None,
    root_label: str | None,
    is_workspace: bool,
    flat: list[tuple[str, str, str | None, int]],
    file_filter: str,
    set_file_filter: Callable[[str], None],
    on_open_file: Callable[[str], None],
    on_file_context_action: Callable[[str, str], None],
    on_close_folder: Callable[[], None] | None,
    c: Colors,
    compare_source: str | None = None,
    expanded_dirs: frozenset[str] = frozenset(),
    on_toggle_dir: Callable[[str], None] | None = None,
    on_open_external: Callable[[str], None] | None = None,
    on_file_drop: Callable[[tuple[str, ...], str], None] | None = None,
    # 拖拽悬停高亮（状态驱动）：当前悬停目标文件夹路径 + setter
    highlight_dir: str | None = None,
    set_highlight_dir: Callable[[str | None], None] | None = None,
    # 多选（Shift 连选 / Ctrl 点选）：当前选区路径（可见行顺序）+ 选择模式回调
    selected_paths: Sequence[str] = (),
    on_select_item: Callable[[str, SelectMode], None] | None = None,
    # 外部输入焦点域 ref：文件过滤输入框 / 行内重命名输入框挂 on_focus/on_blur 跟踪
    native_ref: ui.Ref | None = None,
    # 行控件复用缓存（views._row_cache.RowCache，Sidebar 用 use_ref 持有）：
    # 行的渲染 props 与上一版全等 → 复用同一个控件对象（flet 差分短路）。
    row_cache: RowCache | None = None,
    # 行列共享的会话字典（Sidebar 持有、跨渲染身份不变）：
    # menu_state：行菜单 / 空白菜单的右键分流标志；
    # drag_registry：id(Draggable) → 拖拽载荷（路径元组）。
    # 必须跨渲染稳定：缓存下来的行控件闭包捕获的是这两个字典对象本身。
    menu_state: dict | None = None,
    drag_registry: dict[int, tuple[str, ...]] | None = None,
    # 文件 / 文件夹行的「焦点」与「原位重命名」态（F2 触发；见 Sidebar）
    focused_path: str | None = None,
    renaming_path: str | None = None,
    rename_seed: str = "",
    on_focus_item: Callable[[str | None], None] | None = None,
    on_rename_change: Callable[[str], None] | None = None,
    on_rename_commit: Callable[[str | None], None] | None = None,
    # 行内新建（新建文件 / 新建文件夹）：状态 + 输入回调（同重命名，不逐键回写 state）
    creating: dict | None = None,
    on_create_change: Callable[[str], None] | None = None,
    on_create_commit: Callable[[str | None], None] | None = None,
    # 行内输入框（重命名 / 新建共用）的控件引用：Sidebar 的 effect 据此主动聚焦
    inline_field_ref: ui.Ref | None = None,
    on_filter_focus: Callable[[], None] | None = None,
    # ---- 右键菜单（惰性构建 + 页面浮层，见 views._file_menu）----
    # on_row_menu_request(path, is_dir, e)：行右键 → Sidebar 写共享 FileMenuState。
    # on_blank_menu_request(e)：空白区右键 → 同上（空白区菜单条目）。
    on_row_menu_request: Callable[[str, bool, Any], None] | None = None,
    on_blank_menu_request: Callable[[Any], None] | None = None,
    # ---- 工作区文件夹标题带动作（文件夹名行：关闭右侧的新建文件/新建文件夹/全部收起/定位到当前文件）----
    on_new_file: Callable[[], None] | None = None,
    on_new_folder: Callable[[], None] | None = None,
    on_collapse_all: Callable[[], None] | None = None,
    on_reveal_current: Callable[[], None] | None = None,
    can_collapse_all: bool = False,
    can_reveal_current: bool = False,
    # ---- 文件树滚动跟踪（定位到当前文件用）：ListView 引用 + on_scroll / 容器 on_size_change ----
    list_ref: ui.Ref | None = None,
    on_tree_scroll: Callable[[Any], None] | None = None,
    on_tree_resize: Callable[[Any], None] | None = None,
) -> ui.Control:
    """文件面板：有根目录显示文件树+过滤；否则显示最近文件列表。

    文件树扫描与扁平化由 Sidebar 异步预计算后传入（flat），本函数仅负责
    渲染：根目录模式渲染搜索框 + ListView（虚拟化，仅构建可见行）；
    无根目录模式渲染最近文件 ListView。每个文件/文件夹项的右键由行上的
    GestureDetector 上报给 Sidebar（共享 FileMenuState + 页面浮层，见 _file_menu）；
    compare_source 非空时文件项显示「比较」。
    flat 为空且 root_dir 存在时显示「无匹配 / 无文件」或异步加载提示。

    VSCode 风格文件树：
    - 文件夹行：chevron（▸/▾）+ 动态 folder icon（折叠/展开）+ 整行点击 toggle
    - 文件行：file_row_icon_data 按扩展名映射图标（.md=DESCRIPTION 文档图标；
      .lnk=SHORTCUT 链接图标，与 .md 在形状上一眼可分）+ chevron 占位
    - 最近文件列表同样按扩展名区分图标（不再统一一个图标）
    - 点击分流：文本类（.md/.txt/.py …）→ 编辑器打开（按代码块渲染非 Markdown）；
      其余（图片/压缩包/可执行文件…）→ 系统默认程序打开（on_open_external）
    - active 高亮仅对文本文件生效（非文本不在编辑器打开，无需高亮）
    - 拖拽移动（on_file_drop 非空时启用）：文件/文件夹可拖到文件夹行或根空白区，
      合法目标行高亮，松手移动；拖起后原位半透明 + 指针跟随预览标签
    - 多选拖拽：点击把选区替换为当前行；Shift+点击从锚点连选到目标行（不打开/
      不展开），Ctrl+点击加入或移出选区；拖起选中的任一行即拖出整个选区
      （预览标签显示「N 个项目」），未选中的行仍只拖自己

    行控件复用（性能）：每行（文件 / 文件夹 / 最近文件）的控件经 ``row_cache``
    按「类型 + 绝对路径」缓存，props 逐项相等就复用上一版的同一个控件对象。
    App 每次重渲染（切标签 / 推状态消息 / 弹对话框 / 开合侧边栏）都会重跑本函数，
    若无缓存就要把整棵树的行全部重建（30 行 ≈ 600 个控件、实测 ~100ms，且随
    文件夹里文件数线性增长）；有了缓存，切标签真正变的只有「当前文件高亮」
    的旧行与新行两行。

    焦点与重命名：``focused_path`` 是当前聚焦行（获得焦点时描主题色细线）；
    ``renaming_path`` 是正在原位改名的行（名称控件换成预填且全选的输入框），
    输入过程中不逐键回写 state，仅通过 ``on_rename_change`` 记入 ref，
    回车 / 失焦由 ``on_rename_commit`` 提交，Esc 由分发器取消。
    ``creating`` 是行内新建的虚拟行（不落盘就显示在目标文件夹下）：名称同样
    换成预填全选的输入框，回车 / 失焦由 ``on_create_commit`` 生成创建。
    """

    def _cached(key: str, props: dict, make: Callable[[], ui.Control]) -> ui.Control:
        """按 props 复用行控件：props 逐项相等 → 返回上一版同一个对象。

        没有缓存（独立调用本函数的场景）时直接新建，行为与优化前逐字一致。
        判据是**整张 props 表**（与 flet @ui.memo 同语义）：新增会影响外观的输入
        时把它写进 props 即可，忘了写只会复用旧控件、不会让本函数的其它分支失真。
        """
        if row_cache is None:
            return make()
        return row_cache.get(key, props, make)

    # 路径比对统一 normcase(abspath)：Windows 上盘符 / 大小写差异也能命中聚焦行
    def _path_nc(path: str | None) -> str | None:
        return os.path.normcase(os.path.abspath(path)) if path else None

    focused_nc = _path_nc(focused_path)
    renaming_nc = _path_nc(renaming_path)
    selected_nc = frozenset(nc for p in selected_paths if (nc := _path_nc(p)) is not None)

    def _is_focused(path: str | None) -> bool:
        return focused_nc is not None and _path_nc(path) == focused_nc

    def _is_renaming(path: str | None) -> bool:
        return renaming_nc is not None and _path_nc(path) == renaming_nc

    def _is_selected(path: str | None) -> bool:
        nc = _path_nc(path)
        return nc is not None and nc in selected_nc

    def _click_mode() -> SelectMode:
        """点击当下修饰键 → 选择模式：Shift 连选优先于 Ctrl 点选。"""
        if _line_helpers.shift_held():
            return SelectMode.RANGE
        if _line_helpers.ctrl_held(None):
            return SelectMode.TOGGLE
        return SelectMode.REPLACE

    def _row_click(
        path: str | None, handler: Callable[[Any], None] | None
    ) -> Callable[[Any], None] | None:
        """点击行：按修饰键更新选区，普通点击保持原有打开 / 展开行为。

        Shift / Ctrl 点击只做多选，不打开文件、不展开文件夹（资源管理器 / VSCode
        直觉）；普通点击把选区替换为当前行，再执行原动作。焦点始终落到被点行。
        """
        if on_focus_item is None and on_select_item is None:
            return handler

        def _on_click(
            e: Any,
            _p: str | None = path,
            _h: Callable[[Any], None] | None = handler,
        ) -> None:
            # 多选只作用于工作区文件树；最近文件列表保持原有点击行为
            select_on = bool(root_dir) and on_select_item is not None and bool(_p)
            mode = _click_mode() if select_on else SelectMode.REPLACE
            if mode is not SelectMode.REPLACE and select_on and on_select_item and _p:
                if on_focus_item is not None:
                    on_focus_item(_p)
                on_select_item(_p, mode)
                return
            if select_on and on_select_item is not None and _p:
                on_select_item(_p, SelectMode.REPLACE)
            if on_focus_item is not None:
                on_focus_item(_p)
            if _h is not None:
                _h(e)

        return _on_click

    def _menu_request(path: str | None, is_dir: bool) -> Callable[[Any], None]:
        """行右键 → 请求弹菜单（只上报「哪一行 + 指针位置」，菜单控件由 Sidebar 共享一份）。"""

        def _on_menu(e):
            if on_row_menu_request is not None:
                on_row_menu_request(path or "", is_dir, e)

        return _on_menu

    def _name_field(path: str | None) -> ui.Control | None:
        """正在重命名的行：名称控件换成预填全选输入框；其余行为 None。

        输入框回调都携带「本字段对应行路径」：旧字段卸载延迟送达的事件若与新
        重命名目标无关则直接忽略。
        """
        if not _is_renaming(path):
            return None
        _p = path
        on_change = (
            (lambda v, _p=_p: on_rename_change(_p, v)) if on_rename_change is not None else None
        )
        on_commit = (
            (lambda v, _p=_p: on_rename_commit(_p, v)) if on_rename_commit is not None else None
        )
        return _inline_name_field(
            rename_seed, c, native_ref, on_change, on_commit, inline_field_ref
        )

    def _pending_row(indent: int) -> ui.Control:
        """行内新建的虚拟行：与普通行同构，只是名称换成输入框。

        不进右键菜单 / 拖拽（尚未落盘的文件没有右键对象）。
        """
        seed = (creating or {}).get("seed") or ""
        field = _inline_name_field(
            seed,
            c,
            native_ref,
            on_create_change,
            on_create_commit,
            inline_field_ref,
        )
        if (creating or {}).get("kind") == "folder":
            return _dir_row(
                name=seed,
                chevron_icon=ui.Icons.CHEVRON_RIGHT,
                folder_icon=ui.Icons.CREATE_NEW_FOLDER,
                indent=indent,
                c=c,
                on_click=None,
                rename_field=field,
            )
        return _file_row(
            name=seed,
            name_tooltip=seed,
            icon_name=ui.Icons.NOTE_ADD,
            icon_color=c.muted,
            is_active=False,
            indent=indent,
            c=c,
            on_click=None,
            rename_field=field,
        )

    # 无根目录：最近文件列表
    if not root_dir:
        existing = [p for p in recent_files if os.path.exists(p)]
        if not existing:
            return _empty_hint("暂无最近文件\n打开或保存一个文件后此处会显示", c)

        items = []
        for p in existing:
            # 按扩展名区分图标；.lnk 用 SHORTCUT，指向 .md 时 tooltip 显示目标路径
            icon_name, icon_color, tooltip = file_row_icon_data(os.path.basename(p), p, c)
            is_focused = _is_focused(p)
            is_renaming = _is_renaming(p)
            rename_field = _name_field(p)
            display_name = _display_file_name(os.path.basename(p))
            click = None if is_renaming else _row_click(p, lambda e, p=p: on_open_file(p))

            def _make_recent(
                p=p,
                icon_name=icon_name,
                icon_color=icon_color,
                tooltip=tooltip,
                is_focused=is_focused,
                rename_field=rename_field,
                click=click,
                display_name=display_name,
            ):
                editing = rename_field is not None
                name_control: ui.Control = (
                    rename_field
                    if rename_field is not None
                    else ui.Text(
                        display_name,
                        size=12,
                        color=c.text,
                        font_family=FONT_MAIN,
                        weight=ui.FontWeight.W_600 if is_focused else ui.FontWeight.NORMAL,
                        max_lines=1,
                        overflow=ui.TextOverflow.ELLIPSIS,
                        expand=True,
                        tooltip=tooltip,
                    )
                )
                return _wrap_context_menu(
                    _list_item(
                        ui.Row(
                            controls=[
                                ui.Icon(
                                    icon_name,
                                    size=14,
                                    color=c.link if is_focused else icon_color,
                                ),
                                name_control,
                            ],
                            spacing=Spacing.MD,
                        ),
                        c,
                        on_click=click,
                        focused=is_focused,
                        editing=editing,
                    ),
                    _menu_request(p, False),
                    key=f"recent-{p}",
                    on_focus=(
                        (lambda p=p: on_focus_item(p)) if on_focus_item is not None else None
                    ),
                )

            items.append(
                _cached(
                    f"recent:{p}",
                    {
                        "kind": "recent",
                        "path": p,
                        "name": os.path.basename(p),
                        "display": display_name,
                        "icon": icon_name,
                        "icon_color": icon_color,
                        "tooltip": tooltip,
                        "theme": c,
                        "compare": compare_source,
                        "focused": is_focused,
                        "renaming": is_renaming,
                        "rename_seed": rename_seed if is_renaming else "",
                    },
                    _make_recent,
                )
            )
        if row_cache is not None:
            row_cache.keep()
        return ui.Column(
            controls=[
                ui.Container(
                    padding=ui.Padding.symmetric(horizontal=Spacing.XL, vertical=Spacing.LG),
                    content=ui.Text(
                        "最近文件",
                        size=11,
                        color=c.muted,
                        font_family=FONT_MAIN,
                    ),
                ),
                ui.ListView(
                    controls=items,
                    spacing=0,
                    expand=True,
                    first_item_prototype=True,
                    padding=ui.Padding.symmetric(vertical=Spacing.XS),
                    clip_behavior=ui.ClipBehavior.HARD_EDGE,
                ),
            ],
            spacing=0,
            expand=True,
        )

    # 有根目录：搜索框 + 文件树
    # 当前打开文件绝对路径（用于高亮活动文件行）
    active_abs = os.path.abspath(file_path) if file_path else None

    # 内外层右键菜单协调状态：右键文件项时 inner_active=True，外层空白菜单据此跳过
    # 拖拽注册表：id(Draggable) → 路径（DragTarget 事件经 e.src 反查源路径）
    # 两者由 Sidebar 跨渲染持有（缓存下来的行控件闭包捕获的就是这两个字典对象）；
    # 独立调用本函数（无缓存）时每次新建，语义不变。
    if menu_state is None:
        menu_state = {"inner_active": False}
    if drag_registry is None:
        drag_registry = {}
    # 高亮 setter 兜底 no-op（独立调用本函数时无需真实 state）
    _set_hl: Callable[[str | None], None] = (
        set_highlight_dir if set_highlight_dir is not None else (lambda v: None)
    )
    can_drag = on_file_drop is not None

    # 行内新建的虚拟行插入点：目标目录行的紧后（根级 → 最前）；找不到目标目录
    # （目录被藏起 / 不在本树）时 pending_at 保持 -1，由 Sidebar 的收敛逻辑取消。
    pending_at = -1
    pending_indent = 0
    if creating and root_dir:
        tgt = os.path.abspath(creating.get("dir") or "")
        tgt_nc = os.path.normcase(tgt)
        root_nc = os.path.normcase(os.path.abspath(root_dir))
        if tgt_nc == root_nc:
            pending_at, pending_indent = 0, Spacing.XL
        else:
            for _i, (_k, _n, _ab, _d) in enumerate(flat):
                if _k == "dir" and _ab and os.path.normcase(os.path.abspath(_ab)) == tgt_nc:
                    # 插在该文件夹行的紧后 = 其子项层级（缩进 + 1 层）
                    pending_at = _i + 1
                    pending_indent = (_d + 1) * 14 + Spacing.XL
                    break

    def _pending_control() -> ui.Control:
        """行内新建虚拟行的缓存控件：seed / 缩进 / 主题不变 → 复用同一对象。"""
        st = creating or {}
        return _cached(
            f"pending:{st.get('token')}",
            {
                "kind": "pending",
                "create_kind": st.get("kind"),
                "dir": st.get("dir"),
                "seed": st.get("seed"),
                "indent": pending_indent,
                "theme": c,
            },
            lambda: _pending_row(pending_indent),
        )

    if not flat and pending_at < 0:
        # flat 为空可能是真无文件，也可能是异步扫描进行中（首帧）。
        # 有过滤词时提示无匹配，否则提示无文件（异步加载完成后 fs_version 变化会刷新）。
        body: ui.Control = _empty_hint(
            "无匹配文件" if file_filter.strip() else "该目录下无文件",
            c,
        )
    else:
        rows = []
        for _row_idx, (kind, name, abspath, depth) in enumerate(flat):
            if _row_idx == pending_at and creating:
                rows.append(_pending_control())
            indent = depth * 14 + Spacing.XL
            if kind == "file":
                # 快捷方式：解析指向的可编辑文本目标（有 mtime/size 缓存，仅 .lnk 读盘）。
                # 目标有效时按普通文本文件对待：文档图标+角标、点击进编辑器、
                # active 高亮匹配目标路径（打开目标后快捷方式行亮起）
                lnk_target = (
                    shortcut.resolve_text_target(abspath)
                    if abspath and shortcut.is_shortcut(name)
                    else None
                )
                # 能否进编辑器：与加载器同一判定（Markdown + 纯文本 + 源码），
                # 不在这里另立一套扩展名表
                is_openable = text_formats.is_supported_text_path(name) or lnk_target is not None
                is_active = (
                    is_openable
                    and active_abs is not None
                    and abspath is not None
                    and (
                        os.path.abspath(abspath) == active_abs
                        # normcase：目标路径大小写可能与实际文件不一致（解析来源）
                        or (
                            lnk_target is not None
                            and os.path.normcase(lnk_target) == os.path.normcase(active_abs)
                        )
                    )
                )
                # .lnk 一律 SHORTCUT 主图标（与 .md 的 DESCRIPTION 在形状上区分）；
                # 指向可编辑文本的快捷方式用 link 主题色提示「可在编辑器中打开」
                if shortcut.is_shortcut(name):
                    icon_name, icon_color = (
                        ui.Icons.SHORTCUT,
                        (c.link if lnk_target is not None else c.muted),
                    )
                else:
                    icon_name, icon_color = file_icon(name, c)
                # 快捷方式行 tooltip 显示目标路径（资源管理器「指向 …」直觉）
                name_tooltip = f"→ {lnk_target}" if lnk_target is not None else name
                # 常态隐藏 Markdown 后缀（.md/.markdown）；改名时输入框显示全名并全选
                display_name = _display_file_name(name)
                # 点击分流：文本类 / 指向文本的快捷方式 → 编辑器打开（open_file_by_path
                # 内部解析 .lnk）；图片/压缩包/可执行文件等 → 系统默认程序。
                # 正在原位重命名的行不响应行点击（避免抢走输入框的点击）。
                is_focused = _is_focused(abspath)
                is_renaming = _is_renaming(abspath)
                is_selected = _is_selected(abspath)
                rename_field = _name_field(abspath)
                _file_click: Callable | None = None
                if is_renaming:
                    _file_click = None
                else:
                    if is_openable:
                        _file_click = _click_with_path(on_open_file, abspath)
                    elif on_open_external is not None:
                        _file_click = _click_with_path(on_open_external, abspath)
                    _file_click = _row_click(abspath, _file_click)
                drag_enabled = can_drag and bool(abspath) and not is_renaming
                drag_payload = (
                    drag_payload_for(abspath, selected_paths) if drag_enabled and abspath else ()
                )

                row_args = {
                    "name": display_name,
                    "name_tooltip": name_tooltip,
                    "icon_name": icon_name,
                    "icon_color": icon_color,
                    "is_active": is_active,
                    "indent": indent,
                    "c": c,
                    "on_click": _file_click,
                    "focused": is_focused,
                    "rename_field": rename_field,
                    "selected": is_selected,
                }
                # 行控件的「外观输入表」：决定这一行长什么样、点了走哪条路。
                # 与上一版逐项相等 → _cached 复用上一版控件对象（flet 差分短路）；
                # 任何一项变了（当前文件高亮切换 / 图标色随主题变 / 出现比较源…）
                # 都会自动落到新建分支。回调不入表：它们来自稳定代理，身份恒定。
                _row_props = {
                    "kind": "file",
                    "name": name,
                    "display": display_name,
                    "abspath": abspath,
                    "indent": indent,
                    "is_active": is_active,
                    "openable": is_openable,
                    "icon": icon_name,
                    "icon_color": icon_color,
                    "tooltip": name_tooltip,
                    "theme": c,
                    "compare": compare_source,
                    "drag": drag_enabled,
                    "payload": drag_payload,
                    "selected": is_selected,
                    "focused": is_focused,
                    "renaming": is_renaming,
                    "rename_seed": rename_seed if is_renaming else "",
                }

                def _make_file_row(
                    row_args=row_args,
                    abspath=abspath,
                    name=name,
                    display_name=display_name,
                    icon_name=icon_name,
                    icon_color=icon_color,
                    drag_enabled=drag_enabled,
                    drag_payload=drag_payload,
                ) -> ui.Control:
                    _menu_req = _menu_request(abspath, False)
                    inner = _wrap_context_menu(
                        _file_row(**row_args),
                        _menu_req,
                        key=f"tree-{abspath}" if not drag_enabled else None,
                        menu_state=menu_state,
                        on_focus=(
                            (lambda p=abspath: on_focus_item(p))
                            if on_focus_item is not None and abspath
                            else None
                        ),
                    )
                    if drag_enabled and abspath:
                        # 拖拽模式：行包 Draggable（原位半透明占位 + 指针跟随预览），
                        # 再包「拒绝型」DragTarget（dst_dir=None：文件行不是合法放置
                        # 目标）——占位目标把命中挡在行内，防止穿透到外层根目录
                        # DragTarget 导致松手误移入工作区根目录（见 _wrap_drop_target）；
                        # 最外层再包「竞技场占位 GD」——右键行时以更深的识别器赢得
                        # 手势竞技场，阻止外层空白菜单 GD 误触发（见 _wrap_row_gesture）
                        return _wrap_row_gesture(
                            _wrap_drop_target(
                                _wrap_draggable(
                                    inner,
                                    ui.Container(opacity=0.35, content=_file_row(**row_args)),
                                    _drag_feedback(
                                        display_name,
                                        icon_name,
                                        icon_color,
                                        c,
                                        count=len(drag_payload),
                                    ),
                                    drag_registry,
                                    drag_payload,
                                ),
                                None,
                                drag_registry,
                                on_file_drop,
                                _set_hl,
                            ),
                            key=f"tree-{abspath}",
                            # 拖拽模式下 DragTarget 吞掉行内 GD 的右键 → 菜单请求挂这层
                            on_secondary=_menu_req,
                        )
                    return inner

                rows.append(_cached(f"file:{abspath}", _row_props, _make_file_row))
            else:
                # 文件夹行：chevron（▸折叠/▾展开）+ 动态 folder icon + 整行点击 toggle
                is_expanded = bool(abspath and abspath in expanded_dirs)
                chevron_icon = ui.Icons.EXPAND_MORE if is_expanded else ui.Icons.CHEVRON_RIGHT
                folder_icon = (
                    ui.Icons.FOLDER_OPEN_OUTLINED if is_expanded else ui.Icons.FOLDER_OUTLINED
                )
                is_focused = _is_focused(abspath)
                is_renaming = _is_renaming(abspath)
                is_selected = _is_selected(abspath)
                _dir_click: Callable | None = None
                if is_renaming:
                    _dir_click = None
                else:
                    if on_toggle_dir is not None:
                        _dir_click = _click_with_path(on_toggle_dir, abspath)
                    _dir_click = _row_click(abspath, _dir_click)
                # 拖拽悬停高亮（状态驱动）：构建期按 highlight_dir 计算背景，
                # 事件回调经 set_highlight_dir 触发重渲染刷新（控件冻结禁 update）
                _highlighted = bool(can_drag and abspath == highlight_dir)
                drag_enabled = can_drag and bool(abspath) and not is_renaming
                drag_payload = (
                    drag_payload_for(abspath, selected_paths) if drag_enabled and abspath else ()
                )

                dir_args = {
                    "name": name,
                    "chevron_icon": chevron_icon,
                    "folder_icon": folder_icon,
                    "indent": indent,
                    "c": c,
                    "on_click": _dir_click,
                    "focused": is_focused,
                    "rename_field": _name_field(abspath),
                    "selected": is_selected,
                }
                _dir_props = {
                    "kind": "dir",
                    "name": name,
                    "abspath": abspath,
                    "indent": indent,
                    "expanded": is_expanded,
                    "highlight": _highlighted,
                    "theme": c,
                    "drag": drag_enabled,
                    "payload": drag_payload,
                    "selected": is_selected,
                    "focused": is_focused,
                    "renaming": is_renaming,
                    "rename_seed": rename_seed if is_renaming else "",
                }

                def _make_dir_row(
                    dir_args=dir_args,
                    abspath=abspath,
                    name=name,
                    folder_icon=folder_icon,
                    highlighted=_highlighted,
                    drag_enabled=drag_enabled,
                    drag_payload=drag_payload,
                ) -> ui.Control:
                    dir_row = _dir_row(**dir_args)
                    if highlighted:
                        dir_row.bgcolor = ui.Colors.with_opacity(0.18, c.link)
                    _menu_req = _menu_request(abspath, True)
                    inner = _wrap_context_menu(
                        dir_row,
                        _menu_req,
                        key=f"tree-{abspath}" if not drag_enabled else None,
                        menu_state=menu_state,
                        on_focus=(
                            (lambda p=abspath: on_focus_item(p))
                            if on_focus_item is not None and abspath
                            else None
                        ),
                    )
                    if drag_enabled and abspath:
                        # 拖拽模式：行包 Draggable，再包 DragTarget（文件夹 = 放置目标），
                        # 最外层「竞技场占位 GD」同文件行（见 _wrap_row_gesture）
                        draggable = _wrap_draggable(
                            inner,
                            ui.Container(opacity=0.35, content=_dir_row(**dir_args)),
                            _drag_feedback(
                                name,
                                folder_icon,
                                c.muted,
                                c,
                                count=len(drag_payload),
                            ),
                            drag_registry,
                            drag_payload,
                        )
                        return _wrap_row_gesture(
                            _wrap_drop_target(
                                draggable,
                                abspath,
                                drag_registry,
                                on_file_drop,
                                _set_hl,
                            ),
                            key=f"tree-{abspath}",
                            # 拖拽模式下 DragTarget 吞掉行内 GD 的右键 → 菜单请求挂这层
                            on_secondary=_menu_req,
                        )
                    return inner

                rows.append(_cached(f"dir:{abspath}", _dir_props, _make_dir_row))
        if pending_at >= 0 and pending_at == len(flat) and creating:
            # 目标目录展开后其子项都在 flat 里 → 插在幂等位置（末尾）；
            # 同目录最后一个分支的尾部插入由循环内 pending_at 匹配接管
            rows.append(_pending_control())
        # 收尾：淘汰本轮没出现的行（被删除 / 折叠 / 被过滤掉的行）——
        # 缓存规模恒等于当前可见行数；同时清掉它们留在拖拽注册表里的旧条目
        # （id() 会被回收复用，旧条目指向的 Draggable 已不在树里）。
        if row_cache is not None:
            row_cache.keep()
        if can_drag:
            _live_paths = {ab for _k, _n, ab, _d in flat if ab}
            _live_payloads = {drag_payload_for(ab, selected_paths) for ab in _live_paths}
            for _did in [k for k, v in drag_registry.items() if v not in _live_payloads]:
                del drag_registry[_did]
        tree_list = ui.ListView(
            controls=rows,
            spacing=0,
            expand=True,
            # 定长行（_list_item(height=_TREE_ROW_H)）+ item_extent：滚动范围精确，
            # 「定位到当前文件」按 行高 × 下标 直接算偏移（tree_reveal_offset）。
            item_extent=_TREE_ROW_H,
            padding=ui.Padding.symmetric(vertical=_TREE_LIST_PAD),
            clip_behavior=ui.ClipBehavior.HARD_EDGE,
            on_scroll=on_tree_scroll,
            ref=list_ref,
        )
        # 视口尺寸跟踪（Container.on_size_change）：供定位滚动判断目标行是否已在视口内
        body = (
            ui.Container(expand=True, on_size_change=on_tree_resize, content=tree_list)
            if on_tree_resize is not None
            else tree_list
        )

    # 工作区模式：空白区域右键菜单（新建文件/文件夹、复制路径、打开文件位置）
    # 包裹顺序关键（实测 Flet/Flutter 行为）：DragTarget 会吞掉其子孙
    # GestureDetector 的右键 tap 识别器，故空白菜单 GD 必须在根 DragTarget
    # 外层（GD > DT > ListView）；行/空白分流靠手势竞技场（行占位 GD 更深
    # 先赢，见 _wrap_row_gesture），右键行弹行级菜单、右键空白弹空白菜单
    if root_dir:
        # 根区域拖放目标在内层：拖到列表空白区（行间/底部）= 移动到工作区根目录
        if can_drag:
            body = _wrap_drop_target(
                body,
                root_dir,
                drag_registry,
                on_file_drop,
                _set_hl,
                key="root-drop",
            )
        # 空白菜单 GD 最外层（自带 expand=True 撑满 Column）
        body = _wrap_blank_context_menu(body, on_blank_menu_request, menu_state)

    # 工作区模式：顶部文件夹标题带（文件夹名 + 关闭/新建文件/新建文件夹/全部收起/定位当前文件）
    header_controls: list[ui.Control] = []
    if is_workspace:
        header_controls.append(
            _folder_header(
                root_label or "",
                c,
                on_close_folder=on_close_folder,
                on_new_file=on_new_file,
                on_new_folder=on_new_folder,
                on_collapse_all=on_collapse_all,
                on_reveal_current=on_reveal_current,
                can_collapse_all=can_collapse_all,
                can_reveal_current=can_reveal_current,
            )
        )

    return ui.Column(
        controls=[
            *header_controls,
            ui.Container(
                padding=ui.Padding.symmetric(horizontal=Spacing.LG, vertical=Spacing.SM),
                content=_search_box(
                    file_filter,
                    set_file_filter,
                    "过滤文件…",
                    c,
                    native_ref=native_ref,
                    domain=DOMAIN_SIDEBAR_FILTER,
                    on_field_focus=on_filter_focus,
                ),
            ),
            body,
        ],
        spacing=0,
        expand=True,
    )


def _option_toggle_text(
    label: str,
    tooltip: str,
    active: bool,
    on_toggle: Callable[[bool], None],
    c,
) -> ui.Control:
    """文本切换按钮（Aa / ab / .*）：与浮动搜索条共用同一款 pill。"""
    return _option_pill(label, tooltip, active, on_toggle, c)


def _option_toggle_icon(
    icon: str,
    tooltip: str,
    active: bool,
    on_toggle: Callable[[bool], None],
    c,
) -> ui.Control:
    """图标切换按钮（文件夹范围），与文本 pill 同高同圆角。"""
    return _option_pill(
        "",
        tooltip,
        active,
        on_toggle,
        c,
        icon=icon,
    )


def _render_search_toolbar(
    opts: dict[str, bool],
    on_toggle: Callable[[str, bool], None],
    count_text: str,
    c,
    on_prev: Callable[[], None] | None = None,
    on_next: Callable[[], None] | None = None,
) -> ui.Control:
    """搜索选项工具栏：4 个切换按钮 + 右侧结果计数 + 上下翻导航。

    布局：[📁文件夹] [Aa大小写] [ab整词] [.*正则]  ----  [N 个结果] [↑] [↓]
    on_prev/on_next 非 None 时显示导航按钮（当前文档模式有匹配时）。
    """
    right_controls: list = [
        ui.Text(count_text, size=11, color=c.muted, font_family=FONT_MAIN),
    ]
    if on_prev is not None:
        right_controls.append(
            _compact_btn(
                ui.Icons.KEYBOARD_ARROW_UP,
                "上一个匹配 (Shift+Enter)",
                lambda e: on_prev(),
                c,
                icon_size=14,
                box=22,
                radius=Radius.SM,
            )
        )
    if on_next is not None:
        right_controls.append(
            _compact_btn(
                ui.Icons.KEYBOARD_ARROW_DOWN,
                "下一个匹配 (Enter)",
                lambda e: on_next(),
                c,
                icon_size=14,
                box=22,
                radius=Radius.SM,
            )
        )
    return ui.Container(
        padding=ui.Padding.symmetric(horizontal=Spacing.LG, vertical=Spacing.SM),
        content=ui.Row(
            controls=[
                _option_toggle_icon(
                    ui.Icons.FOLDER_OPEN,
                    "搜索整个文件夹",
                    opts["folder"],
                    lambda v: on_toggle("folder", v),
                    c,
                ),
                _option_toggle_text(
                    "Aa",
                    "区分大小写",
                    opts["case"],
                    lambda v: on_toggle("case", v),
                    c,
                ),
                _option_toggle_text(
                    "ab",
                    "查找整个单词",
                    opts["word"],
                    lambda v: on_toggle("word", v),
                    c,
                ),
                _option_toggle_text(
                    ".*",
                    "正则表达式",
                    opts["regex"],
                    lambda v: on_toggle("regex", v),
                    c,
                ),
                ui.Container(expand=True),
                *right_controls,
            ],
            spacing=Spacing.XS,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


def _render_replace_bar(
    replace_text: str,
    set_replace_text: Callable[[str], None],
    replace_expanded: bool,
    on_replace_current: Callable[[], None],
    on_replace_all: Callable[[], None],
    has_query: bool,
    c,
    native_ref: ui.Ref | None = None,
) -> ui.Control:
    """替换栏：折叠时 height=0；展开时替换输入 + 替换/全部替换按钮。

    VSCode 风格：替换栏在搜索框下方、选项工具栏上方，折叠时完全隐藏。
    has_query=False 时按钮禁用（无搜索词时无法替换）。
    native_ref：外部输入焦点域 ref（非 None 时挂 on_focus/on_blur 跟踪）。
    """
    if not replace_expanded:
        return ui.Container(height=0)
    return ui.Container(
        padding=ui.Padding.only(
            # 与搜索框左缘对齐：外壳左内边距 8 + chevron 20 + 行间距 4
            left=Spacing.LG + 20 + Spacing.SM,
            right=Spacing.LG,
            top=Spacing.SM,
            bottom=0,
        ),
        content=ui.Row(
            controls=[
                ui.Container(
                    expand=True,
                    content=_search_box(
                        replace_text,
                        lambda v: set_replace_text(v),
                        "替换为…",
                        c,
                        native_ref=native_ref,
                        domain=DOMAIN_GLOBAL_REPLACE,
                        icon=None,
                    ),
                ),
                _compact_btn(
                    ui.Icons.FIND_REPLACE,
                    "替换当前 (Alt+Enter)",
                    lambda e: on_replace_current(),
                    c,
                    disabled=not has_query,
                ),
                _compact_btn(
                    ui.Icons.AUTORENEW_OUTLINED,
                    "全部替换 (Ctrl+Alt+Enter)",
                    lambda e: on_replace_all(),
                    c,
                    disabled=not has_query,
                ),
            ],
            spacing=Spacing.SM,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
    )


def _render_search_panel(
    search_query: str,
    set_search_query: Callable[[str], None],
    search_opts: dict[str, bool],
    on_toggle_opt: Callable[[str, bool], None],
    search_results: list[tuple[int, list[tuple[int, int]]]],
    cross_results: list[tuple[str, str, list[tuple[int, list[tuple[int, int]]]]]],
    cross_loading: bool,
    regex_invalid: bool,
    document: Document,
    on_jump_to_line: Callable[[int, int | None], None],
    on_open_file_and_jump: Callable[[str, int, int | None], None],
    root_dir: str | None,
    c,
    # 替换相关参数
    replace_text: str = "",
    set_replace_text: Callable[[str], None] | None = None,
    replace_expanded: bool = False,
    on_set_replace_expanded: Callable[[bool], None] | None = None,
    on_replace_current: Callable[[], None] | None = None,
    on_replace_all: Callable[[], None] | None = None,
    current_match_idx: int = 0,
    total_matches: int = 0,
    on_prev_match: Callable[[], None] | None = None,
    on_next_match: Callable[[], None] | None = None,
    search_field_ref: ui.Ref | None = None,
    native_ref: ui.Ref | None = None,
) -> ui.Control:
    """搜索面板：搜索框（+折叠按钮）+ 替换栏 + 选项工具栏 + 结果列表。

    - search_opts：4 选项当前值（folder/case/word/regex）
    - search_results：当前文档结果 [(li, [(s,e),...]), ...]
    - cross_results：跨文件分组 [(path, name, [(li, [(s,e),...]), ...]), ...]
    - regex_invalid：正则编译失败时显示错误提示
    - replace_expanded：替换栏展开状态（VSCode 风格 Ctrl+Shift+H 切换）
    - current_match_idx/total_matches：当前匹配索引/总数（"X / Y" 显示）
    - native_ref：外部输入焦点域 ref（搜索/替换输入框挂 on_focus/on_blur 跟踪）
    """
    placeholder = "在文件夹中查找…" if search_opts["folder"] else "在当前文档中查找…"
    has_query = bool(search_query.strip())

    # 搜索框 + 左侧折叠 chevron（VSCode 风格）
    _chevron = ui.Icons.ARROW_DROP_DOWN if replace_expanded else ui.Icons.ARROW_RIGHT
    _on_toggle_replace = on_set_replace_expanded or (lambda v: None)
    search_row = ui.Row(
        controls=[
            _compact_btn(
                _chevron,
                "展开/收起替换栏 (Ctrl+Shift+H)",
                lambda e: _on_toggle_replace(not replace_expanded),
                c,
                icon_size=16,
                box=20,
                radius=Radius.SM,
            ),
            ui.Container(
                expand=True,
                content=_search_box(
                    search_query,
                    set_search_query,
                    placeholder,
                    c,
                    ref=search_field_ref,
                    native_ref=native_ref,
                    domain=DOMAIN_GLOBAL_SEARCH,
                ),
            ),
        ],
        spacing=Spacing.SM,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )

    # 头部：搜索框 + 替换栏 + 选项工具栏
    header = [
        ui.Container(
            # 搜索框与下方的选项行属于同一组：贴紧一点（bottom=0），
            # 与结果列表之间靠选项行自己的 padding 拉开留白。
            padding=ui.Padding.only(left=Spacing.LG, right=Spacing.LG, top=Spacing.SM, bottom=0),
            content=search_row,
        ),
        _render_replace_bar(
            replace_text,
            set_replace_text or (lambda v: None),
            replace_expanded,
            on_replace_current or (lambda: None),
            on_replace_all or (lambda: None),
            has_query,
            c,
            native_ref=native_ref,
        ),
        _render_search_toolbar(search_opts, on_toggle_opt, "", c),
    ]

    # 空查询
    if not search_query.strip():
        body: ui.Control = _empty_hint("输入关键词以搜索文档", c)
        return ui.Column(controls=[*header, body], spacing=0, expand=True)

    # 正则错误
    if regex_invalid:
        body = _empty_hint("正则表达式无效", c)
        return ui.Column(controls=[*header, body], spacing=0, expand=True)

    # 跨文件模式
    if search_opts["folder"]:
        if not root_dir:
            body = _empty_hint("打开文件夹后可跨文件搜索", c)
        elif cross_loading and not cross_results:
            body = _empty_hint("搜索中…", c)
        elif not cross_results:
            body = _empty_hint("无匹配结果", c)
        else:
            total = sum(len(hits) for _, _, hits in cross_results)
            items: list[ui.Control] = []
            for path, name, hits in cross_results:
                # 文件分组标题：文件名 + 匹配数
                items.append(_render_file_group_header(name, len(hits), c))
                for li, matches in hits:
                    raw = _read_file_line_raw(path, li)
                    items.append(
                        _render_search_result_item(
                            li,
                            raw,
                            matches,
                            document,
                            path,
                            on_jump_to_line,
                            on_open_file_and_jump,
                            c,
                        )
                    )
            body = ui.ListView(
                controls=items,
                spacing=0,
                expand=True,
                padding=ui.Padding.symmetric(vertical=Spacing.XS),
                clip_behavior=ui.ClipBehavior.HARD_EDGE,
            )
            header[-1] = _render_search_toolbar(
                search_opts,
                on_toggle_opt,
                f"{total} 个结果 / {len(cross_results)} 文件",
                c,
            )
        return ui.Column(controls=[*header, body], spacing=0, expand=True)

    # 当前文档模式
    if not search_results:
        header[-1] = _render_search_toolbar(search_opts, on_toggle_opt, "无匹配结果", c)
        body = _empty_hint("无匹配结果", c)
        return ui.Column(controls=[*header, body], spacing=0, expand=True)

    # 计数 + 导航：有匹配时显示 "X / Y" 和上下翻按钮
    _count_text = f"{current_match_idx + 1} / {total_matches}" if total_matches > 0 else ""
    header[-1] = _render_search_toolbar(
        search_opts,
        on_toggle_opt,
        _count_text,
        c,
        on_prev=on_prev_match,
        on_next=on_next_match,
    )

    items = [
        _render_search_result_item(
            li,
            None,
            matches,
            document,
            None,
            on_jump_to_line,
            on_open_file_and_jump,
            c,
        )
        for li, matches in search_results
    ]
    body = ui.ListView(
        controls=items,
        spacing=0,
        expand=True,
        padding=ui.Padding.symmetric(vertical=Spacing.XS),
        clip_behavior=ui.ClipBehavior.HARD_EDGE,
    )
    return ui.Column(controls=[*header, body], spacing=0, expand=True)


def _search_indexed_groups(
    root_dir: str,
    query_text: str,
    *,
    case_sensitive: bool = False,
    whole_word: bool = False,
) -> list[tuple[str, str, list]]:
    """知识库索引全局搜索 → 跨文件分组 ``[(open_path, 显示名, [(行下标, spans), ...])]``。

    FTS5 只在索引里找出命中的笔记（千级毫秒级）；行级详情只对命中文件做字面量定位，
    不再逐文件遍历整棵目录。快捷方式（.lnk）以目标文件内容参与检索，``open_path``
    即目标绝对路径（点击直接打开目标文档）。
    """
    service = get_knowledge_service(root_dir)
    if service is None:
        return []
    try:
        hits = service.search(query_text, limit=MAX_CROSS_FILES)
    except Exception:
        log.warning("知识库全局搜索失败 query=%r", query_text, exc_info=True)
        return []
    terms = split_search_terms(query_text)
    groups: list[tuple[str, str, list]] = []
    total = 0
    for hit in hits:
        if total >= MAX_CROSS_TOTAL:
            break
        lines = search_terms_in_file(
            hit.open_path,
            terms,
            case_sensitive=case_sensitive,
            whole_word=whole_word,
        )
        if not lines and hit.line is not None and not case_sensitive and not whole_word:
            # FTS 命中但字面词形不一致（如分词差异）：退化到最佳命中行（无高亮）
            lines = [(max(hit.line - 1, 0), [])]
        if not lines:
            continue
        lines = lines[: MAX_CROSS_TOTAL - total]
        if not lines:
            break
        groups.append((hit.open_path, hit.file_name, lines))
        total += len(lines)
    return groups


def _file_lines(path: str) -> list[str]:
    """按编码探测把整篇文本读成行列表（带 (mtime, size) 缓存）。

    搜索结果预览要按 **与搜索相同的解码方式** 取行文本：搜索走
    `search_in_file`（read_text_auto / gb18030 回退），预览若另用 utf-8 硬读，
    GBK 文件会解不出来，且高亮区间（按解码后文本算出来的 offset）会错位。
    一个文件分组可能有几十条结果，所以缓存整篇行列表：文件内容变化时
    (mtime, size) 签名失效，最多保留 32 个文件。
    """
    try:
        st = os.stat(path)
    except OSError:
        return []
    sig = (st.st_mtime_ns, st.st_size)
    key = os.path.normcase(os.path.abspath(path))
    cached = _LINE_CACHE.get(key)
    if cached is not None and cached[0] == sig:
        return cached[1]
    try:
        text, _eol = read_text_auto(path)
    except (OSError, ValueError):
        return []
    lines = text.split("\n")
    if len(_LINE_CACHE) >= 32:
        _LINE_CACHE.clear()
    _LINE_CACHE[key] = (sig, lines)
    return lines


def _read_file_line_raw(path: str, li: int) -> str:
    """读取跨文件结果行的 raw 文本（供预览高亮）。

    失败或越界时返回空串（预览退化为无高亮）。仅搜索结果预览时调用。
    """
    lines = _file_lines(path)
    return lines[li] if 0 <= li < len(lines) else ""


def _read_edit_text(path: str) -> tuple[str, str, str] | None:
    """跨文件替换的读入口：返回 (正文, 换行符, 编码)；失败 / 超大文件返回 None。

    必须同时拿到编码与换行符：读了 GBK 文件却按 UTF-8 写回会整篇乱码，读了
    CRLF 文件却按 \\n 写回会让 diff 全红。跨文件替换现在覆盖任意文本文件，
    这两个坑都变成了会真实发生的事。
    """
    try:
        if os.path.getsize(path) > MAX_FILE_SIZE:
            return None
        return read_text_detailed(path)
    except (OSError, ValueError):
        return None


def _write_edit_text(path: str, text: str, eol: str, encoding: str) -> bool:
    """跨文件替换的写出口：按原编码 + 原换行写回。失败返回 False。"""
    payload = text.replace("\n", eol) if eol and eol != "\n" else text
    try:
        with open(path, "w", encoding=encoding, newline="") as f:
            f.write(payload)
    except (OSError, UnicodeEncodeError):
        return False
    return True


def _render_file_group_header(name: str, hit_count: int, c) -> ui.Control:
    """跨文件分组标题：文件图标 + 文件名 + 匹配数。"""
    return ui.Container(
        padding=ui.Padding.only(
            left=Spacing.LG,
            top=Spacing.SM,
            bottom=Spacing.XS,
            right=Spacing.LG,
        ),
        content=ui.Row(
            controls=[
                ui.Icon(ui.Icons.INSERT_DRIVE_FILE_OUTLINED, size=12, color=c.muted),
                ui.Text(
                    name,
                    size=11,
                    color=c.text,
                    weight=ui.FontWeight.W_600,
                    font_family=FONT_MAIN,
                    max_lines=1,
                    overflow=ui.TextOverflow.ELLIPSIS,
                    expand=True,
                ),
                ui.Text(f"{hit_count}", size=10, color=c.muted, font_family=FONT_MONO),
            ],
            spacing=Spacing.SM,
        ),
    )


def _render_search_result_item(
    li: int,
    raw: str | None,
    matches: list[tuple[int, int]],
    document: Document,
    path: str | None,
    on_jump_to_line: Callable[[int, int | None], None],
    on_open_file_and_jump: Callable[[str, int, int | None], None],
    c,
) -> ui.Control:
    """单个搜索结果项：行号 + 高亮预览，点击跳转到首匹配 offset。

    raw=None 时从 document.lines[li].raw 读取（当前文档模式）；
    raw=str 时为跨文件模式预读的行文本。
    path=None 时点击调 on_jump_to_line（当前文档）；
    path=str 时调 on_open_file_and_jump（跨文件，App 处理 open+pending jump）。
    """
    if raw is None and document is not None and 0 <= li < len(document.lines):
        raw = document.lines[li].raw or ""
    first_off = matches[0][0] if matches else 0
    if path is None:

        def on_click(e, line_no=li, off=first_off):
            on_jump_to_line(line_no, off)

        key = f"search-{li}"
    else:

        def on_click(e, p=path, line_no=li, off=first_off):
            on_open_file_and_jump(p, line_no, off)

        key = f"cross-{path}-{li}"
    return _list_item(
        ui.Column(
            controls=[
                ui.Text(
                    value=f"行 {li + 1}",
                    size=10,
                    color=c.muted,
                    font_family=FONT_MAIN,
                ),
                _build_preview_spans(raw or "", matches, c),
            ],
            spacing=0,
        ),
        c,
        on_click=on_click,
        indent=Spacing.XL if path is None else Spacing.XL + 14,
        key=key,
    )


@ui.component
def Sidebar(
    document: Document,
    file_path: str | None,
    theme_mode: ui.ThemeMode,
    settings: dict,
    active_panel: str,
    on_open_file: Callable[[str], None],
    on_jump_to_line: Callable[[int, int | None], None],
    on_width_change: Callable[[int], None] | None = None,
    on_file_context_action: Callable[[str, str], None] | None = None,
    on_close_folder: Callable[[], None] | None = None,
    # 搜索增强：跨文件结果点击（open + pending jump）+ 选项持久化（复用 update_setting）
    on_open_file_and_jump: Callable[[str, int, int | None], None] | None = None,
    on_update_setting: Callable[[str, object], None] | None = None,
    compare_source: str | None = None,
    fs_version: int = 0,
    sidebar_open: bool = True,
    # 替换功能：当前文档内存替换 + 跨文件写盘 + 快捷键桥接
    on_replace_match_in_doc: Callable[[int, int, int, str], None] | None = None,
    on_replace_all_in_doc: Callable[[list], int] | None = None,
    on_bump_fs_version: Callable[[], None] | None = None,
    replace_actions_ref: ui.Ref | None = None,
    # VSCode 风格文件树：非 md 文件用系统默认程序打开（资源管理器双击直觉）
    on_open_external: Callable[[str], None] | None = None,
    # VSCode 风格文件树拖拽：一个或多个文件/文件夹移动到目标文件夹
    # (srcs, dst_dir) -> 成功移动的 (旧路径, 新路径) 列表（供选区收敛）
    on_file_drop: (
        Callable[[tuple[str, ...], str], tuple[tuple[str, str], ...] | None] | None
    ) = None,
    # Ctrl+F 聚焦搜索框：App 递增序号，此处 use_effect 聚焦搜索输入框
    search_focus_seq: int = 0,
    # 外部输入焦点域 ref：搜索/替换/过滤输入框聚焦时置 token，KeyDispatcher
    # 据此不再把文档编辑快捷键（Ctrl+A 等）误作用到编辑器
    native_input_ref: ui.Ref | None = None,
    # 搜索框导航桥接：渲染期写入 {next, prev}，App 的 sidebar_search_next /
    # sidebar_search_prev 经此路由（KeyDispatcher 在搜索框内拦截 Enter）。
    search_actions_ref: ui.Ref | None = None,
    # 点击搜索结果后把键盘焦点交还编辑器（App 的 return_to_editor）。
    on_return_to_editor: Callable[[], None] | None = None,
    # 源代码管理面板：由 App 用 views/git_panel.GitPanel 构造后传入
    # （面板需要 App 持有的仓库状态，且与差异视图 / 状态栏共享同一份数据，
    # 故不在 Sidebar 内部构造）。None 时该面板不可用。
    git_panel: ui.Control | None = None,
    # 文件/文件夹重命名提交：(path, new_name) -> new_path | None（成功返回新路径）
    on_rename_item: Callable[[str, str], str | None] | None = None,
    # 行内新建提交：(dir_path, kind, name) -> new_path | None（成功返回新路径）
    on_create_item: Callable[[str, str, str], str | None] | None = None,
    # 供 KeyDispatcher / App 稳定闭包桥接：Sidebar 渲染期写入
    # {request_rename, rename_focused, request_create, cancel_rename, clear_focus}
    file_actions_ref: ui.Ref | None = None,
):
    """左侧管理面板（横向四列布局第二列）：文件 / 搜索面板由功能栏（第一列）切换，右侧可拖拽调宽。

    文件面板根目录优先级：settings.workspace_folder（显式「打开文件夹」锚定的
    工作区）> 当前文件所在目录 > None（最近文件列表）。工作区模式下打开子目录
    文件时文件树仍以工作区根排布。

    性能设计（组件树拆分 + 派生数据 memoize + 长列表虚拟化）：
    - 大纲 / 搜索结果按行内容签名 use_memo 缓存，文档编辑未触及相关行时不重算；
    - 文件树异步扫描（asyncio.to_thread 移出 UI 线程），scan_token 防竞态，
      fs_version 由 App 在文件增删改后递增驱动重扫；
    - 过滤 / 扁平化按 (file_tree, file_filter) / (filtered, root_dir) memoize；
    - 文件树 / 大纲 / 搜索 / 最近文件四处长列表全部用 ListView 虚拟化 + 唯一 key；
    - 拖拽手柄 / 顶部 Tab 用 use_memo 提取为静态控件（仅主题 / 面板变化重建），
      回调经 _cb_ref 读取最新值，避免闭包过期。

    on_file_context_action(action, path)：文件/文件夹右键菜单回调。
    on_close_folder()：关闭工作区文件夹（清空 workspace_folder，回退到当前文件目录）。
    fs_version：文件系统版本号，App 在文件增删改后递增以触发文件树重扫。
    """
    c = _current_colors()

    # 宽度：内部 state（拖拽时实时更新），ref 同步避免 stale 闭包
    _INIT_W = settings.get("sidebar_width", 256)
    width, set_width = ui.use_state(_INIT_W)
    width_ref = ui.use_ref(_INIT_W)
    width_ref.current = width

    # 拖拽中标志：控制外层 Container animate（拖拽时 None 即时跟随，否则 200ms 动画）
    dragging, set_dragging = ui.use_state(False)

    # 搜索输入框引用（Ctrl+F 聚焦）：App 的 focus_search 递增 search_focus_seq，
    # 本组件渲染后 effect 检测到序号变化且搜索面板可见时聚焦输入框。
    search_field_ref = ui.use_ref(None)

    async def _focus_search_field():
        if active_panel != "search":
            return
        field = search_field_ref.current
        if field is not None:
            with contextlib.suppress(Exception):
                await field.focus()

    ui.use_effect(_focus_search_field, [search_focus_seq, active_panel])

    # 面板切换时清残留焦点域：旧面板的输入框被卸载，Flet 不保证补发 on_blur，
    # 不清 token 的话后续 Backspace / Ctrl+B 等编辑器快捷键会被外部域门控吞掉。
    # 只在「真的换了面板」时清（首次挂载不清），避开 Ctrl+Shift+F 同 tick 内
    # 「切面板 + 聚焦搜索框」的竞争：聚焦是异步的，token 会在 on_focus 里重新置上。
    _last_panel_ref = ui.use_ref(active_panel)

    def _release_on_panel_switch():
        if _last_panel_ref.current == active_panel:
            return
        _last_panel_ref.current = active_panel
        clear_native_focus(native_input_ref)

    ui.use_effect(_release_on_panel_switch, [active_panel])

    # 外部 settings → 内部 width state 同步：
    # use_state 初始值仅首次挂载生效，reset_settings / 外部改 settings 后需 effect
    # 主动同步。拖拽结束 pan_end→update_setting→_ext_w 变化时 width_ref 已等于 _ext_w，
    # effect 跳过避免冗余更新；reset_settings 时 _ext_w≠width_ref.current 触发同步。
    _ext_w = settings.get("sidebar_width", 256)

    def _sync_from_settings():
        if width_ref.current != _ext_w:
            width_ref.current = _ext_w
            set_width(_ext_w)

    ui.use_effect(_sync_from_settings, [_ext_w])

    _MIN_W, _MAX_W = 180, 600

    # 内部状态：文件过滤与文档搜索词
    file_filter, set_file_filter = ui.use_state("")
    search_query, set_search_query = ui.use_state("")
    # 拖拽悬停高亮：当前悬停的放置目标文件夹路径（None = 无高亮）。
    # 冻结控件禁止命令式 update，高亮必须走 set_state 重渲染
    drop_hover_dir, set_drop_hover_dir = ui.use_state(None)
    # 替换状态：替换文本、当前匹配索引、替换后跳转索引
    replace_text, set_replace_text = ui.use_state("")
    current_match_idx, set_current_match_idx = ui.use_state(0)
    pending_jump_idx, set_pending_jump_idx = ui.use_state(-1)  # -1 = 无待跳转
    # 文件树「焦点行」（F2 的作用对象）与行内重命名状态：
    # focused_path 是最近点击的文件 / 文件夹行；renaming_path 正在原位改名。
    # 焦点 / 重命名只在 files 面板生效；输入过程不逐键写 state（见 _inline_name_field）。
    focused_path, set_focused_path = ui.use_state(None)
    renaming_path, set_renaming_path = ui.use_state(None)
    rename_seed, set_rename_seed = ui.use_state("")
    # 行内新建（新建文件 / 新建文件夹）：None 或
    # {"dir": 目标目录, "kind": "file"|"folder", "seed": 默认名, "token": 序号}
    # 输入过程不逐键写 state（同重命名）；回车 / 失焦才落盘创建。
    creating, set_creating = ui.use_state(None)
    # 文件树多选（Shift 连选 / Ctrl 点选）：纯数据状态，路径按可见行顺序保存；
    # 拖拽载荷由选区派生（选中行拖出整个选区，未选中行只拖自己）
    selection, set_selection = ui.use_state(SelectionState())
    selection_ref = ui.use_ref(SelectionState())
    selection_ref.current = selection
    focused_path_ref = ui.use_ref(None)
    renaming_active_ref = ui.use_ref(None)
    rename_draft_ref = ui.use_ref("")
    creating_ref = ui.use_ref(None)
    create_draft_ref = ui.use_ref("")
    create_token_ref = ui.use_ref(0)
    focused_path_ref.current = focused_path
    creating_ref.current = creating

    # ---- 文件功能区右键菜单：observable 状态 + 页面浮层（参考标签右键，极速响应）----
    # 菜单状态放在 @ui.observable 的 FileMenuState 里（不放 use_state）：
    # 右键只通知唯一订阅者 FileContextMenuLayer 重渲染并绘制浮层（~1ms），
    # Sidebar 本体 / 文件树 / 编辑器都不跟着重建——与标签右键（observable →
    # 只重渲染标签组件）同一条快路径。菜单条目不预建：只在浮层组件渲染时按需现构。
    file_menu_ref = ui.use_ref(None)
    if file_menu_ref.current is None:
        file_menu_ref.current = FileMenuState()
    file_menu: FileMenuState = file_menu_ref.current

    def _request_row_menu(path: str, is_dir: bool, e: Any) -> None:
        """行右键：把「哪一行 + 指针位置」写进共享状态（浮层下一帧直接画出）。"""
        file_menu.open_row(path or "", bool(is_dir), getattr(e, "global_position", None))

    def _request_blank_menu(e: Any) -> None:
        """空白区右键：把根目录 + 指针位置写进共享状态。"""
        file_menu.open_blank(root_dir or "", getattr(e, "global_position", None))

    # 行内输入框引用（重命名 / 行内新建共用）：进入修改态后由 effect 主动聚焦。
    # autofocus 不够用——Flutter 的 autofocus 只在焦点域里没有其他焦点时才生效，
    # 而编辑器光标 TextField 往往仍持有焦点 → 输入框拿不到光标（需显式 focus()）。
    inline_field_ref = ui.use_ref(None)

    async def _focus_inline_field():
        if renaming_path is None and creating is None:
            return
        field = inline_field_ref.current
        if field is None:
            return
        with contextlib.suppress(Exception):
            await field.focus()
        # 客户端在下一帧才应用新控件树：重建 / 焦点交接可能把这次 focus 冲掉
        # （同 editor 换行后补焦的时序）→ 稍后再确认一次，仅当仍处于修改态
        # 且输入框未换人时补焦（避免误聚焦已退出会话的旧输入框）。
        await asyncio.sleep(0.08)
        if (
            renaming_active_ref.current is None and creating_ref.current is None
        ) or inline_field_ref.current is not field:
            return
        with contextlib.suppress(Exception):
            await field.focus()

    ui.use_effect(_focus_inline_field, [renaming_path, creating])

    def _set_focus(path: str | None) -> None:
        """设置焦点行：ref 先同步（同一事件内后续回调可立即读到），再写 state。

        焦点落到某行时清掉其他原生输入框的焦点域 token（例如刚在过滤框里打过字，
        鼠标再点行：逻辑焦点已不在输入框，F2 应重命名该行）。
        """
        if (
            path is not None
            and native_input_ref is not None
            and getattr(native_input_ref, "current", None)
            not in (
                None,
                DOMAIN_FILE_RENAME,
            )
        ):
            native_input_ref.current = None
        if focused_path_ref.current == path:
            return
        focused_path_ref.current = path
        set_focused_path(path)

    def _clear_rename_token() -> None:
        """退出重命名时清掉本输入框的焦点域 token（防卸载后焦点域残留）。"""
        if (
            native_input_ref is not None
            and getattr(native_input_ref, "current", None) == DOMAIN_FILE_RENAME
        ):
            native_input_ref.current = None

    def _focus_item(path: str | None) -> None:
        """行点击 / 过滤框聚焦时切换焦点；正在改名或新建就先提交再离开（点击其他行
        或过滤框即提交，符合资源管理器 / VSCode 直觉）。"""
        if creating_ref.current is not None:
            _commit_inline_create()
        active = renaming_active_ref.current
        if path != active:
            if active is not None:
                _commit_inline_rename()
            _set_focus(path)

    def _on_create_change(value: str) -> None:
        """行内新建输入变更：只记入 ref（不写 state，避免逐键重渲染丢焦点）。"""
        if creating_ref.current is None:
            return
        create_draft_ref.current = value or ""

    def _cancel_inline_create() -> None:
        """退出行内新建（Esc / 面板隐藏）：不生成任何文件。"""
        if creating_ref.current is None:
            return
        creating_ref.current = None
        _clear_rename_token()
        set_creating(None)

    def _commit_inline_create(value: str | None = None) -> None:
        """回车 / 失焦提交新建：空名视为取消，其余落盘创建并聚焦新行。

        与重命名同样先退出编辑态再调回调（回调内部可能打开新文件 / 刷新树）。
        """
        state = creating_ref.current
        if state is None:
            return
        if value is not None:
            create_draft_ref.current = value
        draft = (create_draft_ref.current or "").strip()
        creating_ref.current = None
        _clear_rename_token()
        set_creating(None)
        if not draft:
            return
        new_path = None
        if on_create_item is not None:
            new_path = on_create_item(state["dir"], state["kind"], draft)
        if new_path:
            _set_focus(new_path)

    def _on_rename_change(path: str | None, value: str) -> None:
        """行内输入变更：只记入 ref（不写 state，避免逐键重渲染丢焦点）。"""
        if not _path_is_same(path, renaming_active_ref.current):
            return
        rename_draft_ref.current = value or ""

    def _cancel_inline_rename() -> None:
        if renaming_active_ref.current is None:
            return
        renaming_active_ref.current = None
        _clear_rename_token()
        set_renaming_path(None)

    def _cancel_inline_edit() -> None:
        """Esc 取消：退出正在进行的重命名或新建（都不落盘）。"""
        _cancel_inline_rename()
        _cancel_inline_create()

    def _commit_inline_rename(path: str | None = None, value: str | None = None) -> None:
        """回车 / 失焦提交：空名或未改名视为取消，其余调 on_rename_item。

        path 非空时校验它仍是当前正在重命名的行（过滤旧输入框的延迟 blur）。
        """
        active = renaming_active_ref.current
        if active is None:
            return
        if path is not None and not _path_is_same(path, active):
            return
        if value is not None:
            rename_draft_ref.current = value
        draft = (rename_draft_ref.current or "").strip()
        old_name = os.path.basename(active)
        renaming_active_ref.current = None
        _clear_rename_token()
        set_renaming_path(None)
        if not draft or draft == old_name:
            return
        new_path = None
        if on_rename_item is not None:
            new_path = on_rename_item(active, draft)
        if new_path:
            _set_focus(new_path)

    def _commit_inline_edit() -> None:
        """提交进行中的行内新建 / 重命名（整树动作前先落盘，避免输入被折叠吞掉）。"""
        if creating_ref.current is not None:
            _commit_inline_create()
        if renaming_active_ref.current is not None:
            _commit_inline_rename()

    # 派生数据
    recent_files = settings.get("recent_files", [])
    workspace_folder = settings.get("workspace_folder")
    root_dir, root_label, is_workspace = _resolve_files_root(workspace_folder, file_path)

    # ---- 回调稳定化：供 use_memo 提取的静态控件读取最新回调（避免闭包过期）----
    _cb_ref = ui.use_ref({})
    _cb_ref.current = {
        "on_width_change": on_width_change,
    }

    # ---- 搜索选项：从 settings 读取（持久化），切换时调 on_update_setting ----
    _search_folder = settings.get("search_folder", False)
    _case_sensitive = settings.get("search_case_sensitive", False)
    _whole_word = settings.get("search_whole_word", False)
    _regex = settings.get("search_regex", False)
    _search_opts = {
        "folder": _search_folder,
        "case": _case_sensitive,
        "word": _whole_word,
        "regex": _regex,
    }
    # 选项 key → settings 字段名映射
    _OPT_KEYS = {
        "folder": "search_folder",
        "case": "search_case_sensitive",
        "word": "search_whole_word",
        "regex": "search_regex",
    }

    def _on_toggle_search_opt(key: str, value: bool):
        if on_update_setting is not None:
            on_update_setting(_OPT_KEYS.get(key, f"search_{key}"), value)

    # ---- 搜索 pattern：use_memo 缓存（4 选项 + 查询词变化才重编译）----
    # pattern 为 None 可能是空查询（正常）或无效正则（regex_invalid 提示）。
    pattern = ui.use_memo(
        lambda: build_query_regex(search_query, _case_sensitive, _whole_word, _regex),
        [search_query, _case_sensitive, _whole_word, _regex],
    )
    regex_invalid = bool(search_query.strip()) and pattern is None

    # ---- 当前文档搜索：use_memo 按 pattern + 行内容签名缓存 ----
    # 行签名 tuple of raw（指针复制 O(n)，远轻于每次重跑匹配）；pattern 已聚合 4 选项+查询词。
    _lines_sig = tuple(ln.raw for ln in document.lines) if document is not None else ()
    search_results = ui.use_memo(
        lambda: match_lines(document, pattern),
        [pattern, _lines_sig],
    )

    # ---- 跨文件搜索：异步 + cross_token 防竞态 ----
    # 异步 IO 不能用 use_memo（纯函数约束），用 use_state + use_effect。
    # effect 依赖 [pattern, _search_folder, root_dir, fs_version]：选项/查询词变 → pattern
    # 变 → 重扫；文件夹范围切换 / 文件增删改 → 重扫。
    cross_results, set_cross_results = ui.use_state(())
    cross_loading, set_cross_loading = ui.use_state(False)
    cross_token_ref = ui.use_ref(0)
    # page_ref 与文件树扫描共用（跨文件搜索在前声明，文件树复用）
    page_ref = ui.use_ref(None)
    page_ref.current = ui.context.page

    def _search_cross_files():
        if not _search_folder or pattern is None or not root_dir:
            set_cross_results(())
            set_cross_loading(False)
            return
        page = page_ref.current
        if page is None:
            return
        cross_token_ref.current += 1
        my_token = cross_token_ref.current
        set_cross_loading(True)
        query_text = search_query.strip()
        use_index = not _regex

        async def _do_indexed():
            """知识库索引全局搜索：后台线程查 FTS5 → 仅对命中文件做行级定位与高亮。"""
            groups = await asyncio.to_thread(
                _search_indexed_groups,
                root_dir,
                query_text,
                case_sensitive=_case_sensitive,
                whole_word=_whole_word,
            )
            if cross_token_ref.current != my_token:
                return
            # session 销毁防御：异步搜索完成时 session 可能已销毁（标签关闭/退出）
            try:
                set_cross_results(tuple(groups))
                set_cross_loading(False)
            except RuntimeError:
                pass

        async def _do_scan():
            """正则模式回退：FTS5 不能执行正则，沿用原有逐文件扫描（功能不破坏）。"""
            tree = await asyncio.to_thread(scan_files, root_dir)
            if cross_token_ref.current != my_token:
                return
            files = collect_text_paths(tree)[:MAX_CROSS_FILES]
            groups: list[tuple[str, str, list]] = []
            total = 0
            for fpath in files:
                if total >= MAX_CROSS_TOTAL:
                    break
                if cross_token_ref.current != my_token:
                    return
                hits = await asyncio.to_thread(search_in_file, fpath, pattern)
                if hits:
                    groups.append((fpath, os.path.basename(fpath), hits))
                    total += len(hits)
            if cross_token_ref.current != my_token:
                return
            try:
                set_cross_results(tuple(groups))
                set_cross_loading(False)
            except RuntimeError:
                pass

        page.run_task(_do_indexed if use_index else _do_scan)

    ui.use_effect(_search_cross_files, [pattern, _search_folder, root_dir, fs_version])

    # ---- 替换栏展开状态（从 settings 读取，持久化）----
    _replace_expanded = settings.get("search_replace_expanded", False)
    # 跨文件替换防竞态 token
    replace_token_ref = ui.use_ref(0)

    def _on_set_replace_expanded(v: bool):
        if on_update_setting is not None:
            on_update_setting("search_replace_expanded", v)

    # ---- 当前匹配扁平化 + 索引修正 ----
    flat_matches = flatten_matches(search_results)
    total_matches = len(flat_matches)

    # search_results 变化时修正 current_match_idx（越界则回退）
    def _clamp_match_idx():
        if total_matches == 0:
            if current_match_idx != 0:
                set_current_match_idx(0)
        elif current_match_idx >= total_matches:
            set_current_match_idx(total_matches - 1)

    ui.use_effect(_clamp_match_idx, [total_matches])

    # ---- 替换后跳转：search_results 变化 + pending_jump_idx >= 0 时跳到下一个匹配 ----
    # 替换使 line.raw 变 → _lines_sig 变 → search_results use_memo 重算（少一条匹配）
    # → effect 取 flat_matches[idx]（自然成为下一个匹配）→ on_jump_to_line。
    def _do_jump_after_replace():
        if pending_jump_idx < 0:
            return
        # 清除 pending（无论是否找到匹配，避免重复跳转）
        set_pending_jump_idx(-1)
        if not flat_matches:
            return
        idx = min(pending_jump_idx, len(flat_matches) - 1)
        if idx < 0:
            idx = 0
        set_current_match_idx(idx)
        li, s, _e = flat_matches[idx]
        on_jump_to_line(li, s)

    ui.use_effect(_do_jump_after_replace, [search_results, pending_jump_idx])

    # ---- 替换回调 ----
    def _expand_for_match(li: int, s: int, e: int) -> str:
        """对当前文档的单个匹配展开反向引用。"""
        if document is None or not (0 <= li < len(document.lines)):
            return replace_text
        raw = document.lines[li].raw or ""
        if _regex and pattern is not None:
            m = find_match_at(pattern, raw, s, e)
            if m is not None:
                return expand_replacement(m, replace_text, True)
        return replace_text

    def _on_replace_current():
        if not search_query.strip() or pattern is None:
            return
        if _search_folder:
            _do_replace_current_cross()
            return
        # 当前文档模式
        if not flat_matches:
            return
        idx = min(current_match_idx, len(flat_matches) - 1)
        if idx < 0:
            idx = 0
        li, s, e = flat_matches[idx]
        new_text = _expand_for_match(li, s, e)
        if on_replace_match_in_doc is not None:
            on_replace_match_in_doc(li, s, e, new_text)
        # 替换后跳到下一个匹配：document 变 → search_results 重算 → effect 跳转
        set_pending_jump_idx(idx)

    def _on_replace_all():
        if not search_query.strip() or pattern is None:
            return
        if _search_folder:
            _do_replace_all_cross()
            return
        # 当前文档模式：构建 replacements 列表（含已展开 new_text）
        if not search_results:
            return
        replacements: list[tuple[int, list[tuple[int, int, str]]]] = []
        for li, matches in search_results:
            if document is None or not (0 <= li < len(document.lines)):
                continue
            raw = document.lines[li].raw or ""
            spans_with_text: list[tuple[int, int, str]] = []
            for s, e in matches:
                if _regex and pattern is not None:
                    m = find_match_at(pattern, raw, s, e)
                    nt = expand_replacement(m, replace_text, True) if m else replace_text
                else:
                    nt = replace_text
                spans_with_text.append((s, e, nt))
            if spans_with_text:
                replacements.append((li, spans_with_text))
        if replacements and on_replace_all_in_doc is not None:
            on_replace_all_in_doc(replacements)
            set_current_match_idx(0)

    def _on_prev_match():
        if not flat_matches:
            return
        idx = (current_match_idx - 1) % len(flat_matches)
        set_current_match_idx(idx)
        li, s, _e = flat_matches[idx]
        on_jump_to_line(li, s)

    def _on_next_match():
        if not flat_matches:
            return
        idx = (current_match_idx + 1) % len(flat_matches)
        set_current_match_idx(idx)
        li, s, _e = flat_matches[idx]
        on_jump_to_line(li, s)

    # 搜索框内 Enter / Shift+Enter（KeyDispatcher 经 App 的 sidebar_search_ref 路由）：
    # 焦点留在搜索框，连续 Enter 逐条跳转（不抢焦点）；跨文件模式没有「当前匹配
    # 索引」，两个入口都置 None（Enter 在输入框里无动作）。
    if search_actions_ref is not None:
        search_actions_ref.current = {
            "next": None if _search_folder else _on_next_match,
            "prev": None if _search_folder else _on_prev_match,
        }

    def _click_jump(li: int, off: int | None) -> None:
        """点击搜索结果：先跳转，再把键盘焦点交还编辑器。

        与搜索框内 Enter 的区别：鼠标点击是「我要去那里编辑」，焦点必须落到
        编辑区（否则键入会继续打进搜索框）；Enter 导航是「再找下一个」，
        焦点留在搜索框。
        """
        on_jump_to_line(li, off)
        if on_return_to_editor is not None:
            on_return_to_editor()

    # ---- 跨文件替换 ----
    def _do_replace_current_cross():
        """跨文件替换当前匹配：当前文件走内存，其他文件读→改→写→打开跳转。"""
        flat_cross = flatten_cross_matches(cross_results)
        if not flat_cross:
            return
        idx = min(current_match_idx, len(flat_cross) - 1)
        if idx < 0:
            idx = 0
        path, li, s, e = flat_cross[idx]
        if path == file_path:
            # 当前文档走内存替换
            new_text = _expand_for_match(li, s, e)
            if on_replace_match_in_doc is not None:
                on_replace_match_in_doc(li, s, e, new_text)
            set_pending_jump_idx(idx)
        else:
            # 其他文件：读→改→写→打开跳转
            page = page_ref.current
            if page is None:
                return
            replace_token_ref.current += 1
            my_token = replace_token_ref.current

            async def _do():
                loaded = _read_edit_text(path)
                if loaded is None:
                    return
                text, eol, encoding = loaded
                if replace_token_ref.current != my_token:
                    return
                lines = text.split("\n")
                if li >= len(lines):
                    return
                raw = lines[li]
                m = None
                if pattern is not None:
                    m = find_match_at(pattern, raw, s, e)
                if _regex and m is not None:
                    new_text = expand_replacement(m, replace_text, True)
                else:
                    new_text = replace_text
                new_raw = raw[:s] + new_text + raw[e:]
                lines[li] = new_raw
                if replace_token_ref.current != my_token:
                    return
                if not _write_edit_text(path, "\n".join(lines), eol, encoding):
                    return
                # 写盘后打开文件并跳转到替换位置之后
                new_off = s + len(new_text)
                if on_open_file_and_jump is not None:
                    on_open_file_and_jump(path, li, new_off)
                if on_bump_fs_version is not None:
                    on_bump_fs_version()

            page.run_task(_do)

    def _do_replace_all_cross():
        """跨文件全部替换：逐文件读→改→写，当前文件走内存。"""
        if not cross_results:
            return
        page = page_ref.current
        if page is None:
            return
        replace_token_ref.current += 1
        my_token = replace_token_ref.current

        # 当前文档的 replacements（走内存）
        current_replacements: list[tuple[int, list[tuple[int, int, str]]]] = []
        other_files: list[tuple[str, list[tuple[int, list[tuple[int, int]]]]]] = []

        for path, _name, hits in cross_results:
            if path == file_path:
                for li, matches in hits:
                    if document is None or not (0 <= li < len(document.lines)):
                        continue
                    raw = document.lines[li].raw or ""
                    spans_with_text: list[tuple[int, int, str]] = []
                    for s, e in matches:
                        if _regex and pattern is not None:
                            m = find_match_at(pattern, raw, s, e)
                            nt = expand_replacement(m, replace_text, True) if m else replace_text
                        else:
                            nt = replace_text
                        spans_with_text.append((s, e, nt))
                    if spans_with_text:
                        current_replacements.append((li, spans_with_text))
            else:
                other_files.append((path, hits))

        async def _do():
            # 当前文档走内存替换
            if current_replacements and on_replace_all_in_doc is not None:
                on_replace_all_in_doc(current_replacements)
            # 其他文件逐个读→改→写（按各文件自身的编码与换行写回）
            for fpath, _hits in other_files:
                if replace_token_ref.current != my_token:
                    return
                loaded = _read_edit_text(fpath)
                if loaded is None:
                    continue
                text, eol, encoding = loaded
                if replace_token_ref.current != my_token:
                    return
                new_text, count = replace_in_file_text(text, pattern, replace_text, _regex)
                if count == 0:
                    continue
                if not _write_edit_text(fpath, new_text, eol, encoding):
                    continue
            # 刷新文件系统版本（触发跨文件搜索重扫）
            if on_bump_fs_version is not None:
                with contextlib.suppress(RuntimeError):
                    on_bump_fs_version()
            # session 销毁防御：异步替换完成时 session 可能已销毁
            with contextlib.suppress(RuntimeError):
                set_current_match_idx(0)

        page.run_task(_do)

    # ---- 注册替换回调到 replace_actions_ref（供 KeyDispatcher 桥接）----
    if replace_actions_ref is not None:
        replace_actions_ref.current = {
            "replace_current": _on_replace_current,
            "replace_all": _on_replace_all,
        }

    # ---- 文件树：异步扫描 + scan_token 防竞态 ----
    # use_effect 依赖 [root_dir, fs_version]：根目录切换 / 文件增删改后重扫 /
    # 外部变化轮询上报后重扫。asyncio.to_thread 把同步磁盘扫描移出 UI 线程；
    # scan_token 丢弃过期结果。
    file_tree, set_file_tree = ui.use_state(())
    scan_token_ref = ui.use_ref(0)
    # 外部变化轮询 watcher 状态：基准签名（str 可弱引用，list/tuple 不行）+ 任务句柄。
    # 声明在 _scan_fs 前：重扫成功后同步基准，应用内变更不会被轮询重复上报。
    watch_base = ui.use_ref(None)
    watch_task_ref = ui.use_ref(None)

    def _scan_fs():
        if not root_dir or not os.path.isdir(root_dir):
            set_file_tree(())
            return
        page = page_ref.current
        if page is None:
            return
        scan_token_ref.current += 1
        my_token = scan_token_ref.current

        async def _do_scan():
            tree = await asyncio.to_thread(scan_files, root_dir)
            # 过期任务（已切目录 / 又有新变更），丢弃避免覆盖最新树
            if scan_token_ref.current != my_token:
                return
            # session 销毁防御：标签关闭 / 应用退出后，异步扫描完成时 session 可能
            # 已销毁，set_file_tree → schedule_update 抛 RuntimeError。静默丢弃
            # 卸载后的状态更新（与 status_bar._update_counts 同模式）。
            try:
                set_file_tree(tuple(tree))
                # watcher 基准同步：应用内操作引发的这次重扫即最新事实，
                # 轮询以此为基准，不再对同一变更重复 bump。
                watch_base.current = tree_signature(tree)
            except RuntimeError:
                pass

        page.run_task(_do_scan)

    ui.use_effect(_scan_fs, [root_dir, fs_version])

    # ---- 外部文件系统变化监测（事件驱动，watchdog 不可用时回退轮询）----
    # 外部程序创建/删除/重命名文件 → 树签名变化 → on_bump_fs_version 走既有
    # fs_version 重扫链路（文件树/跨文件搜索同步刷新）。事件驱动意味着空闲时
    # 不占 CPU/IO，变化毫秒级上报（原轮询 2s 一次全树扫描 + 最坏 2s 延迟）。
    # root_dir 变化时 cleanup 取消旧任务并重置基准，effect 重启监测新目录；
    # 组件卸载时同样取消，无任务（含 watchdog 监听线程）残留。
    def _watch_fs():
        if on_bump_fs_version is None:
            return  # 无变更上报通道（如独立预览场景），不启动监测
        if not root_dir or not os.path.isdir(root_dir):
            return
        page = page_ref.current
        if page is None:
            return
        my_root = root_dir  # 锚定本次监测目录（root 切换后旧任务由 cleanup 取消）
        bump = on_bump_fs_version

        async def _run():
            await watch_fs_changes(my_root, watch_base, bump)

        watch_task_ref.current = page.run_task(_run)

    def _stop_watch_fs():
        t = watch_task_ref.current
        if t is not None:
            t.cancel()
            watch_task_ref.current = None
        watch_base.current = None  # 目录切换/卸载：基准失效，重启时重新初始化

    ui.use_effect(_watch_fs, [root_dir], cleanup=_stop_watch_fs)

    # ---- 文件夹展开/折叠状态（VSCode 风格动态扁平化）----
    # frozenset 不可变，== 比较内容触发更新；存目录绝对路径（与 flatten_tree 的
    # dir_path 拼接方式一致）。默认空集合 = 根级直接子项可见、子目录折叠。
    expanded_dirs, set_expanded_dirs = ui.use_state(frozenset())
    # ref 持最新值供 toggle / reveal 闭包读取（避免 stale 闭包丢失用户已展开的目录）
    expanded_dirs_ref = ui.use_ref(frozenset())
    expanded_dirs_ref.current = expanded_dirs
    # 「定位到当前文件」滚动序号：点击时 +1 → effect 在本次渲染（已含新展开/清过滤的 flat）
    # 之后把当前文件行滚入视口
    reveal_seq, set_reveal_seq = ui.use_state(0)

    # 文件树视口跟踪（ref，不进 state：滚动/尺寸变化不触发重渲染）：
    # 「定位到当前文件」据此判断目标行是否已在视口内（在就一动不动）。
    tree_list_ref = ui.use_ref(None)
    tree_scroll_ref = ui.use_ref(lambda: {"offset": 0.0, "viewport": 0.0})

    def _on_tree_scroll(e: Any) -> None:
        """文件树滚动：只记滚动偏移与视口高（ref，不触发重渲染）。"""
        st = tree_scroll_ref.current
        st["offset"] = float(getattr(e, "pixels", 0.0) or 0.0)
        vp = getattr(e, "viewport_dimension", None)
        if vp:
            st["viewport"] = float(vp)

    def _on_tree_resize(e: Any) -> None:
        """文件树容器尺寸变化：记录视口高（首帧量到之前视口高为 0，按贴顶处理）。"""
        h = float(getattr(e, "height", 0.0) or 0.0)
        if h > 0:
            tree_scroll_ref.current["viewport"] = h

    def _toggle_dir(dir_path: str) -> None:
        """切换目录展开/折叠（整行点击 chevron 或文件夹区域均触发）。"""
        current = set(expanded_dirs_ref.current)
        if dir_path in current:
            current.discard(dir_path)
        else:
            current.add(dir_path)
        set_expanded_dirs(frozenset(current))

    # root_dir 切换时重置展开状态（切换工作区/文件夹后旧的展开路径无意义）
    ui.use_effect(lambda: set_expanded_dirs(frozenset()), [root_dir])

    # reveal：当前文件变化时自动展开其祖先目录链（VSCode "Reveal in Explorer" 行为）
    # 让用户切标签打开深层文件时文件树自动定位到该文件所在目录。
    def _reveal_current_file() -> None:
        ancestors = _ancestor_dirs_for(file_path, root_dir)
        if not ancestors:
            return  # 根级直接子项 / 不在工作区内：无需展开
        current = expanded_dirs_ref.current
        if ancestors <= current:
            return  # 祖先已全部展开，无需更新
        expanded_dirs_ref.current = frozenset(current | ancestors)
        set_expanded_dirs(expanded_dirs_ref.current)

    ui.use_effect(_reveal_current_file, [file_path, root_dir])

    # ---- 文件树过滤 + 扁平化：use_memo 缓存（仅文件树 / 过滤词 / 展开状态变化才重算）----
    filtered = ui.use_memo(
        lambda: filter_tree(list(file_tree), file_filter),
        [file_tree, file_filter],
    )
    _has_filter = bool(file_filter.strip())
    flat = ui.use_memo(
        lambda: (
            flatten_tree(
                filtered,
                root_dir=root_dir,
                expanded=expanded_dirs,
                force_expand=_has_filter,
            )
            if root_dir
            else []
        ),
        [filtered, root_dir, expanded_dirs, _has_filter],
    )

    # 标题带按钮可用性：无展开目录且无过滤词时无处可收；当前文件不在工作区时无处可定。
    _can_collapse_all = bool(expanded_dirs) or _has_filter
    _can_reveal_current = bool(
        file_path and _path_in_root(file_path, root_dir) and os.path.exists(file_path)
    )

    # 「定位到当前文件」滚动落地：reveal_seq 变 → 本渲染的 flat 已含目标行 → 等客户端应用
    # 新行树（展开 / 清过滤）后把当前文件行滚入视口；行仍露在视口内则不动。
    async def _scroll_to_revealed_row() -> None:
        if reveal_seq <= 0 or active_panel != "files":
            return
        view = tree_list_ref.current
        idx = _flat_index_of(flat, file_path)
        if view is None or idx is None:
            return
        st = tree_scroll_ref.current
        target = tree_reveal_offset(idx, offset=st["offset"], viewport=st["viewport"])
        if target is None:
            return
        await asyncio.sleep(_REVEAL_SETTLE_S)
        st = tree_scroll_ref.current
        target = tree_reveal_offset(idx, offset=st["offset"], viewport=st["viewport"])
        if target is None:
            return
        with contextlib.suppress(Exception):  # 会话销毁 / 控件未挂载：静默跳过
            await view.scroll_to(offset=target, duration=_REVEAL_DURATION)

    ui.use_effect(_scroll_to_revealed_row, [reveal_seq])

    # ---- 文件树焦点 / 原位重命名（F2）----
    def _is_visible_path(path: str | None) -> bool:
        """该路径当前是否在文件面板可见行里（树模式查 flat，无根查最近文件）。"""
        if not path:
            return False
        target = os.path.normcase(os.path.abspath(path))
        if root_dir:
            return any(
                ab and os.path.normcase(os.path.abspath(ab)) == target for _k, _n, ab, _d in flat
            )
        return any(
            os.path.normcase(os.path.abspath(p)) == target
            for p in recent_files
            if os.path.exists(p)
        )

    def _path_is_same(a: str | None, b: str | None) -> bool:
        if not a or not b:
            return False
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))

    # ---- 文件树多选：可见行顺序的选区（纯函数推导 + 状态收敛）----
    # 选区只允许包含当前可见行：折叠 / 过滤 / 删除后自动剪除，拖拽载荷永远可复算。
    _visible_tree_paths: tuple[str, ...] = tuple(ab for _k, _n, ab, _d in flat if ab)
    effective_selection: SelectionState = ui.use_memo(
        lambda: reconcile_selection(selection, _visible_tree_paths),
        [selection, flat],
    )

    def _handle_select_item(path: str, mode: SelectMode) -> None:
        """行点击（带选择模式）：按纯函数推导新选区并写回状态。"""
        if not path or active_panel != "files" or not root_dir:
            return
        current = selection_ref.current
        nxt = selection_for_click(
            current,
            mode=mode,
            target=path,
            visible=_visible_tree_paths,
        )
        if nxt == current:
            return
        selection_ref.current = nxt
        set_selection(nxt)

    def _reconcile_selection() -> None:
        """面板不可见 / 无根时清空选区；其余情况把状态收敛到当前可见行。"""
        if not sidebar_open or active_panel != "files" or not root_dir:
            nxt = SelectionState()
        else:
            nxt = effective_selection
        if nxt == selection_ref.current:
            return
        selection_ref.current = nxt
        set_selection(nxt)

    ui.use_effect(
        _reconcile_selection,
        [effective_selection, active_panel, sidebar_open, root_dir],
    )

    def _handle_file_drop(payload: tuple[str, ...], dst_dir: str) -> None:
        """拖放落点：调 App 批量移动，并把成功移动的项移出选区、同步焦点路径。"""
        if on_file_drop is None:
            return
        result = on_file_drop(payload, dst_dir)
        moved = tuple(result) if result else ()
        if not moved:
            return
        current = selection_ref.current
        remaining = remove_paths(current, [src for src, _dst in moved])
        nxt = reconcile_selection(remaining, _visible_tree_paths)
        if nxt != current:
            selection_ref.current = nxt
            set_selection(nxt)
        focused = focused_path_ref.current
        if focused:
            remapped = remap_moved_path(focused, moved)
            if remapped and not _path_is_same(remapped, focused):
                _set_focus(remapped)

    def _request_rename_path(path: str | None = None) -> bool:
        """让指定行（缺省 = 当前焦点行）进入原位重命名；不可重命名时返回 False。"""
        target = path or focused_path_ref.current
        if not target or not sidebar_open or active_panel != "files":
            return False
        active = renaming_active_ref.current
        if active is not None:
            if _path_is_same(active, target):
                # 已在改这一行：视为已处理（保持输入态，不触发调用方回退弹窗）
                return True
            _commit_inline_rename()  # 先提交上一个，再改目标行
        # 键盘焦点在别的原生输入框（搜索 / 对话框等）时不得误触：仅允许无焦点域
        # 或本重命名输入框自身的 token。
        if native_input_ref is not None and getattr(native_input_ref, "current", None) not in (
            None,
            DOMAIN_FILE_RENAME,
        ):
            return False
        if not _is_visible_path(target) or not os.path.exists(target):
            return False
        _set_focus(target)
        seed = os.path.basename(target)
        renaming_active_ref.current = target
        rename_draft_ref.current = seed
        set_rename_seed(seed)
        set_renaming_path(target)
        return True

    def _rename_focused() -> bool:
        """F2：让当前焦点行进入原位重命名；成功（或已在改该行）返回 True。"""
        return _request_rename_path(None)

    def _dir_is_visible(dir_path: str | None) -> bool:
        """目录当前是否在文件树里有行（根目录自身视为可见）。"""
        if not dir_path or not root_dir:
            return False
        tgt = os.path.normcase(os.path.abspath(dir_path))
        if tgt == os.path.normcase(os.path.abspath(root_dir)):
            return True
        return any(
            k == "dir" and ab and os.path.normcase(os.path.abspath(ab)) == tgt
            for k, _n, ab, _d in flat
        )

    def _request_create(kind: str, hint_dir: str | None = None, use_focus: bool = True) -> bool:
        """进入行内新建（不弹对话框）：按焦点定位目标文件夹，输入框预填默认名。

        位置优先级（“根据焦点在相应文件夹下创建”）：
        - 焦点在文件夹行 → 该文件夹内；
        - 焦点在文件行 → 该文件所在目录；
        - 无焦点 → 调用方给的 hint_dir（右键菜单的路径 / 工作区根目录）。
        默认名取不冲突的唯一值（新建文件.md / 新建文件夹），输入框进入修改态、
        回车落盘创建（见 _commit_inline_create）。

        不可行时返回 False（面板不可见 / 无工作区 / 目标目录不在树内），
        由调用方回退到输入对话框。
        """
        if kind not in ("file", "folder"):
            return False
        if not sidebar_open or active_panel != "files" or not root_dir:
            return False
        # 已有行内会话（改名 / 新建）先提交，再开新的（一个时刻只有一支输入框）
        if renaming_active_ref.current is not None:
            _commit_inline_rename()
        if creating_ref.current is not None:
            _commit_inline_create()
        focused = focused_path_ref.current if use_focus else None
        target: str | None = None
        if focused and os.path.exists(focused):
            target = focused if os.path.isdir(focused) else os.path.dirname(focused)
        if not target:
            target = hint_dir or root_dir
        if not target or not os.path.isdir(target):
            return False
        if not _path_in_root(target, root_dir):
            return False  # 不在工作区树内（跳盘符 / 根目录外）
        target = os.path.abspath(target)
        # 展开目标目录自身及其祖先链，确保新行出现
        ancestors = _ancestor_dirs_for(target, root_dir, include_self=True)
        current = expanded_dirs_ref.current
        if ancestors and not ancestors <= current:
            expanded_dirs_ref.current = frozenset(current | ancestors)
            set_expanded_dirs(expanded_dirs_ref.current)
        if file_filter.strip():
            set_file_filter("")  # 过滤会藏起目标目录 → 清空保证新行可见
        seed = unique_new_name(target, kind)
        create_token_ref.current += 1
        state = {
            "dir": target,
            "kind": kind,
            "seed": seed,
            "token": create_token_ref.current,
        }
        creating_ref.current = state
        create_draft_ref.current = seed
        set_creating(state)
        return True

    def _request_header_create(kind: str) -> None:
        """标题带「新建文件 / 新建文件夹」：行内新建（按焦点定位，无焦点落根目录）。

        与右键菜单的新建走同一入口（``_request_create``）；没有行内落盘通道（独立
        预览场景）或行内新建不可行时回退到右键菜单同入口（App 会再补齐回退）。
        """
        if on_create_item is not None and _request_create(kind, root_dir):
            return
        if on_file_context_action is not None and root_dir:
            on_file_context_action("new_file" if kind == "file" else "new_folder", root_dir)

    def _collapse_all_dirs() -> None:
        """标题带「全部收起」：提交行内编辑 → 清过滤（过滤态强制全展开）→ 清空展开集合。"""
        _commit_inline_edit()
        if file_filter.strip():
            set_file_filter("")
        if expanded_dirs_ref.current:
            expanded_dirs_ref.current = frozenset()
            set_expanded_dirs(frozenset())
        focused = focused_path_ref.current
        if focused is not None and _ancestor_dirs_for(focused, root_dir):
            _set_focus(None)  # 嵌套行随收起一并隐藏：清掉幽灵焦点

    def _reveal_current_file_row() -> None:
        """标题带「定位到当前文件」：展开祖先链 → 清过滤 → 聚焦该行 → 序号 +1（触发滚动）。

        当前文件不在工作区（跳到别的目录打开 / 无路径新文档）时不动作，
        对应按钮同样置灰为不可点（见 ``_can_reveal_current``）。
        """
        target = file_path
        if not target or active_panel != "files" or not root_dir:
            return
        if not _path_in_root(target, root_dir) or not os.path.exists(target):
            return
        _commit_inline_edit()
        ancestors = _ancestor_dirs_for(target, root_dir)
        current = expanded_dirs_ref.current
        if not ancestors <= current:
            expanded_dirs_ref.current = frozenset(current | ancestors)
            set_expanded_dirs(expanded_dirs_ref.current)
        if file_filter.strip():
            set_file_filter("")
        _set_focus(target)
        set_reveal_seq(lambda n: n + 1)

    def _clear_focus() -> None:
        if renaming_active_ref.current is not None:
            _commit_inline_rename()
        if creating_ref.current is not None:
            _commit_inline_create()
        _set_focus(None)

    if file_actions_ref is not None:
        file_actions_ref.current = {
            "request_rename": _request_rename_path,
            "rename_focused": _rename_focused,
            "request_create": _request_create,
            "cancel_rename": _cancel_inline_edit,
            "clear_focus": _clear_focus,
        }

    def _reconcile_file_focus() -> None:
        """面板不可见 / 重命名行被隐藏时收敛焦点与重命名态（状态一致性）。"""
        if active_panel != "files" or not sidebar_open:
            _cancel_inline_rename()
            _cancel_inline_create()
            _set_focus(None)
            return
        p = renaming_active_ref.current
        if p is not None and not _is_visible_path(p):
            _cancel_inline_rename()
        st = creating_ref.current
        if st is not None and not _dir_is_visible(st["dir"]):
            _cancel_inline_create()

    ui.use_effect(_reconcile_file_focus, [flat, root_dir, active_panel, sidebar_open])

    # ---- 拖拽调宽手柄：use_memo 提取（仅主题变化重建）----
    def _on_pan_start(e: ui.DragStartEvent):
        set_dragging(True)
        # 标记侧边栏拖拽中：编辑器 _on_content_resize 据此跳过 set_viewport_w，
        # 避免开启换行时拖拽过程每帧触发全量软换行重算（文本整形 测量）导致卡顿。
        # 用 page 属性传递标志，免去跨组件 props 链路改动。
        page = ui.context.page
        if page is not None:
            page.sidebar_dragging = True

    def _on_pan_update(e: ui.DragUpdateEvent):
        new_w = int(max(_MIN_W, min(_MAX_W, width_ref.current + e.local_delta.x)))
        if new_w != width_ref.current:
            width_ref.current = new_w
            set_width(new_w)

    def _on_pan_end(e):
        set_dragging(False)
        page = ui.context.page
        if page is not None:
            page.sidebar_dragging = False
        cb = _cb_ref.current.get("on_width_change")
        if cb is not None:
            cb(width_ref.current)

    drag_handle = ui.use_memo(
        lambda: ui.GestureDetector(
            mouse_cursor=ui.MouseCursor.RESIZE_COLUMN,
            on_pan_start=_on_pan_start,
            on_pan_update=_on_pan_update,
            on_pan_end=_on_pan_end,
            content=ui.Container(
                width=3,
                bgcolor=ui.Colors.with_opacity(0.15, c.text),
                expand=True,
            ),
        ),
        [theme_mode],
    )

    # ---- 文件面板：行控件复用（RowCache）+ 稳定回调代理 + 会话字典 ----
    # 为什么：App 每次重渲染（切标签 / 推状态消息 / 弹对话框 / 开合侧边栏 / 改设置）
    # 都会重跑本组件。若每次都重建文件树的全部行控件（30 行 ≈ 600 个控件、实测
    # ~100ms，且随文件夹里文件数线性增长），任何一次 App 状态变化都要白付这笔钱。
    # 这里把三样东西提到「跨渲染稳定」（同 views/_row_cache 与 App 层稳定包装器惯例）：
    #   1) row_cache：行 props 全等 → 复用上一版控件对象（flet 差分在原对象上短路）；
    #   2) 回调代理：缓存控件里的 on_click / 右键菜单闭包必须捕获「身份恒定、调用
    #      时取最新实现」的函数——否则复用的行会调到上一版渲染的旧闭包；
    #   3) menu_state / drag_registry：行控件闭包与空白菜单 / 拖放目标共享的
    #      会话字典，必须跨渲染是同一个对象（否则缓存的行的右键分流 / 拖拽反查失效）。
    _panel_cb_ref = ui.use_ref({})
    _panel_cb_ref.current = {
        "set_file_filter": set_file_filter,
        "on_open_file": on_open_file,
        "on_file_context_action": on_file_context_action,
        "on_close_folder": on_close_folder,
        "on_toggle_dir": _toggle_dir,
        "on_open_external": on_open_external,
        "on_file_drop": _handle_file_drop,
        "set_highlight_dir": set_drop_hover_dir,
        "on_select_item": _handle_select_item,
        "on_focus_item": _focus_item,
        "on_rename_change": _on_rename_change,
        "on_rename_commit": _commit_inline_rename,
        "on_create_change": _on_create_change,
        "on_create_commit": _commit_inline_create,
        "on_filter_focus": _clear_focus,
        "on_row_menu_request": _request_row_menu,
        "on_blank_menu_request": _request_blank_menu,
        # 工作区文件夹标题带动作（关闭按钮右侧）：新建文件 / 新建文件夹 / 全部收起 / 定位到当前文件
        "on_new_file": lambda: _request_header_create("file"),
        "on_new_folder": lambda: _request_header_create("folder"),
        "on_collapse_all": _collapse_all_dirs,
        "on_reveal_current": _reveal_current_file_row,
    }
    _PANEL_CB_KEYS = (
        "set_file_filter",
        "on_open_file",
        "on_file_context_action",
        "on_close_folder",
        "on_toggle_dir",
        "on_open_external",
        "on_file_drop",
        "set_highlight_dir",
        "on_select_item",
        "on_focus_item",
        "on_rename_change",
        "on_rename_commit",
        "on_create_change",
        "on_create_commit",
        "on_filter_focus",
        "on_row_menu_request",
        "on_blank_menu_request",
        "on_new_file",
        "on_new_folder",
        "on_collapse_all",
        "on_reveal_current",
    )

    def _make_panel_cbs():
        def _proxy(key: str):
            def _call(*args, **kwargs):
                cb = _panel_cb_ref.current.get(key)
                if cb is not None:
                    return cb(*args, **kwargs)

            return _call

        return {k: _proxy(k) for k in _PANEL_CB_KEYS}

    _panel_cbs = ui.use_memo(_make_panel_cbs, [])
    _file_rows_cache = ui.use_ref(RowCache())
    _panel_session_ref = ui.use_ref(None)
    if _panel_session_ref.current is None:
        _panel_session_ref.current = {
            "menu_state": {"inner_active": False},
            "drag_registry": {},
        }
    _panel_session = _panel_session_ref.current

    # ---- 面板选择 ----
    if active_panel == "files":
        panel: ui.Control = _render_files_panel(
            file_path,
            recent_files,
            root_dir,
            root_label,
            is_workspace,
            flat,
            file_filter,
            _panel_cbs["set_file_filter"],
            _panel_cbs["on_open_file"],
            _panel_cbs["on_file_context_action"],
            _panel_cbs["on_close_folder"],
            c,
            compare_source=compare_source,
            expanded_dirs=expanded_dirs,
            on_toggle_dir=_panel_cbs["on_toggle_dir"],
            on_open_external=_panel_cbs["on_open_external"],
            # on_file_drop 为 None 时「拖拽模式」整体关闭（见 _render_files_panel
            # 的 can_drag）——保持原语义，不让代理把 None 变成可调用对象
            on_file_drop=(_panel_cbs["on_file_drop"] if on_file_drop is not None else None),
            highlight_dir=drop_hover_dir,
            set_highlight_dir=_panel_cbs["set_highlight_dir"],
            selected_paths=effective_selection.paths,
            on_select_item=_panel_cbs["on_select_item"],
            native_ref=native_input_ref,
            row_cache=_file_rows_cache.current,
            menu_state=_panel_session["menu_state"],
            drag_registry=_panel_session["drag_registry"],
            focused_path=focused_path,
            renaming_path=renaming_path,
            rename_seed=rename_seed,
            on_focus_item=_panel_cbs["on_focus_item"],
            on_rename_change=_panel_cbs["on_rename_change"],
            on_rename_commit=_panel_cbs["on_rename_commit"],
            creating=creating,
            on_create_change=_panel_cbs["on_create_change"],
            on_create_commit=_panel_cbs["on_create_commit"],
            inline_field_ref=inline_field_ref,
            on_filter_focus=_panel_cbs["on_filter_focus"],
            on_row_menu_request=_panel_cbs["on_row_menu_request"],
            on_blank_menu_request=_panel_cbs["on_blank_menu_request"],
            on_new_file=_panel_cbs["on_new_file"],
            on_new_folder=_panel_cbs["on_new_folder"],
            on_collapse_all=_panel_cbs["on_collapse_all"],
            on_reveal_current=_panel_cbs["on_reveal_current"],
            can_collapse_all=_can_collapse_all,
            can_reveal_current=_can_reveal_current,
            list_ref=tree_list_ref,
            on_tree_scroll=_on_tree_scroll,
            on_tree_resize=_on_tree_resize,
        )
    elif active_panel == "git" and git_panel is not None:
        # 源代码管理：控件树由 App 构造（状态与差异视图 / 状态栏共享），
        # Sidebar 只负责把它放进第二列并保持宽度动画 / 裁剪语义一致。
        panel = git_panel
    else:  # search
        # 跨文件点击回调：未提供时用 no-op 避免崩溃
        _open_and_jump = (
            on_open_file_and_jump
            if on_open_file_and_jump is not None
            else (lambda path, li, off: on_open_file(path) if on_open_file else None)
        )
        panel = _render_search_panel(
            search_query,
            set_search_query,
            _search_opts,
            _on_toggle_search_opt,
            search_results,
            cross_results,
            cross_loading,
            regex_invalid,
            document,
            _click_jump,
            _open_and_jump,
            root_dir,
            c,
            # 替换相关参数
            replace_text=replace_text,
            set_replace_text=set_replace_text,
            replace_expanded=_replace_expanded,
            on_set_replace_expanded=_on_set_replace_expanded,
            on_replace_current=_on_replace_current,
            on_replace_all=_on_replace_all,
            current_match_idx=current_match_idx,
            total_matches=total_matches if not _search_folder else 0,
            on_prev_match=_on_prev_match if not _search_folder else None,
            on_next_match=_on_next_match if not _search_folder else None,
            search_field_ref=search_field_ref,
            native_ref=native_input_ref,
        )

    # 外层 Container 统一控制宽度 / 动画 / 裁剪（原 sidebar_container 逻辑内移）：
    # - width 与内部 width state 同源，拖拽时 set_width 即时驱动外层，无 clip 裁剪
    # - dragging 时 animate=None 即时跟随，否则 200ms 动画（展开/折叠平滑过渡）
    # - 内容 Container 用 expand=True 撑满减去 drag_handle(6px) 的空间，零溢出
    # - STRETCH 让 drag_handle 竖向填满，全高可抓
    # 文件功能区右键菜单浮层（零尺寸组件，只是挂载页面浮层的 hook；视觉面板在
    # page.overlay 上）：菜单状态变化只重渲染这一小块组件，Sidebar 本体不重建。
    file_menu_layer = FileContextMenuLayer(
        menu=file_menu,
        root_dir=root_dir or "",
        compare_source=compare_source,
        on_action=(
            _panel_cbs["on_file_context_action"] if on_file_context_action is not None else None
        ),
        enabled=bool(active_panel == "files" and sidebar_open),
        inner_state=_panel_session["menu_state"],
    )

    return ui.Container(
        width=width if sidebar_open else 0,
        animate=None if dragging else ui.Animation(200, ui.AnimationCurve.EASE_OUT),
        clip_behavior=ui.ClipBehavior.HARD_EDGE,
        content=ui.Row(
            controls=[
                ui.Container(
                    expand=True,
                    bgcolor=c.surface,
                    content=ui.Column(
                        controls=[panel, file_menu_layer],
                        spacing=0,
                        expand=True,
                    ),
                ),
                drag_handle,
            ],
            spacing=0,
            vertical_alignment=ui.CrossAxisAlignment.STRETCH,
        ),
    )
