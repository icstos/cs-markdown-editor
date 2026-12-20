"""顶部多文档标签栏（cs-ui AdvancedTabs 适配）+ 关闭确认弹层。

标签栏本体（定宽标签、激活/悬停底色与主色底线、关闭 ×、新建 +、溢出滚动箭头
与滚轮、拖拽排序、右键菜单浮层）全部由 cs-ui 的 ``AdvancedTabs`` 提供
（``content_height=None`` → 只画标签栏）；本模块只做**项目级适配** —— 把应用
语义投影成组件语义，再把组件回调翻回应用的标签控制器：

| 应用（本文件） | 通用组件（cs-ui） |
|---|---|
| tab 字典（document / file_path / dirty / diff …） | ``TabItem``（key = ``_tid``，data = 原字典） |
| 显示名（普通标签文件名 / 对比标签「左 ⟷ 右」） | ``TabItem.title``（对比标签另加宽到 260） |
| 未保存修改 | 后缀橙色小圆点 + tooltip「（未保存）」（不借用语义是「未读」的 is_unread） |
| 右键菜单（文件操作 / 对比交换 / 关闭组） | ``menu_items``（``None`` 项 = 分隔线） |
| ``on_select / on_close / on_new / on_context_action / on_reorder`` | ``on_change / on_close / on_new_tab / menu_items / on_reorder`` |

**状态所有权：App 的 ``tabs`` 是唯一真相。** ``AdvancedTabs`` 内部也有自己的
items / active 状态，两边同时写就会错位，所以：
- ``on_close`` 恒返回 ``False``：组件不删内部项；关闭只走 App 的标签控制器
  （``request_close`` → 脏标签弹 ``ConfirmCloseDialog`` → ``do_close_many``）；
- App 每次重渲染后由 ``use_effect`` 把最新投影 ``set_tabs(items, selected_index)``
  回灌（投影签名没变就不调用）—— 组件状态因此永远等于 App 状态；
- 组件点击选中时先乐观改自己的 active 再调 ``on_change``，回调让 App 改状态，
  随后的回灌只是把同一个值再说一遍（幂等）。

回调新鲜度：``TabBar`` 每次 App 渲染都重建（props 里的回调是新闭包），而
``AdvancedTabs`` 实例经 ``use_memo(…, [])`` 只建一次 —— 所以实例上的回调一律经
``live`` ref 读**当前渲染**的闭包（本项目「稳定包装器 + ref」惯例）。

行高与大纲头部严格一致（``styles.TOPBAR_H``）：标签本体高 = ``TOPBAR_H``，
标签栏总高 = ``TOPBAR_H`` + 1px 底边线 —— cs-ui 的 ``tab_height`` 语义就是
「标签本体高，底边线外挂」，与大纲头部的「定高内容带 32 + 外挂 1px 线」同构，
两列顶栏连成同一条水平带（护栏：``tests/test_topbar_height.py``）。

配色：组件用的 ``SURFACE_CONTAINER_LOW / OUTLINE_VARIANT / ON_SURFACE_VARIANT /
SURFACE_CONTAINER_LOWEST`` 等主题角色由 ``styles.cs_color_scheme``（bootstrap 装进
``page.theme``）对到 app 调色板的同义档位 —— 标签栏的底色 / 边线 / 次要文字与
全应用同一套色，明暗随 ``page.theme_mode`` 由 Flutter 直接解析（无需 Python 重建）。
"""

import os
from collections.abc import Callable

import ui

from cs_markdown_editor.styles import (
    FONT_MAIN,
    TOPBAR_H,
    Elevation,
    Radius,
    Spacing,
    card_shadow,
    get_colors,
)

_DIRTY_COLOR = "#FF9F0A"  # 未保存修改标记色（亮暗通用警示橙）
_TAB_WIDTH = 180          # 普通标签固定宽度（超出文件名用省略号截断）
_TAB_WIDTH_DIFF = 260     # 对比标签宽度（需容纳「左 ⟷ 右」双文件名）
_DIRTY_DOT = 6            # 未保存小圆点直径


def _file_name(path: str | None) -> str:
    """文件名派生：无路径时回退「未命名.md」。"""
    return os.path.basename(path) if path else "未命名.md"


def _tab_title(tab: dict) -> str:
    """标签标题：对比标签「左 ⟷ 右」；其余 display_name（.lnk 链接名）或文件名。

    与 ``app._tab_helpers.tab_display_name`` 同一口径（views 不得反向 import
    app，故此处就地实现；``tests/test_tab_bar_advanced.py`` 交叉断言两者对同一批
    tab 字典给出同一结果，防止两处漂移）。
    """
    if tab.get("type") == "diff":
        left = os.path.basename(tab.get("left_path")) if tab.get("left_path") else "未命名"
        right = os.path.basename(tab.get("right_path")) if tab.get("right_path") else "未命名"
        return f"{left} ⟷ {right}"
    return tab.get("display_name") or _file_name(tab.get("file_path"))


def _tab_dirty(tab: dict) -> bool:
    """是否有未保存修改（对比标签任一侧脏即脏）。与 ``tab_is_dirty`` 同口径。"""
    if tab.get("type") == "diff":
        return bool(tab.get("left_dirty")) or bool(tab.get("right_dirty"))
    return bool(tab.get("dirty"))


def _tab_key(tab: dict, index: int) -> str:
    """标签在组件里的稳定 key：``_tid``（进程内唯一）；缺字段时退回位置。"""
    tid = tab.get("_tid")
    return str(tid) if tid is not None else f"tab-{index}"


def _dirty_dot() -> ui.Control:
    """未保存标记：标题后一颗橙色小圆点（不挤占标题宽度，比前缀星号更安静）。"""
    return ui.Container(
        width=_DIRTY_DOT,
        height=_DIRTY_DOT,
        border_radius=ui.BorderRadius.all(_DIRTY_DOT // 2),
        bgcolor=_DIRTY_COLOR,
        tooltip="未保存的修改",
    )


def _tab_item(tab: dict, index: int) -> ui.TabItem:
    """一个 app 标签 → ``TabItem``（标题 / 图标 / 宽度 / 未保存标记 / 业务载荷）。"""
    title = _tab_title(tab)
    dirty = _tab_dirty(tab)
    is_diff = tab.get("type") == "diff"
    return ui.TabItem(
        title=title,
        key=_tab_key(tab, index),
        icon=ui.Icons.COMPARE_ARROWS if is_diff else None,
        width=_TAB_WIDTH_DIFF if is_diff else None,
        tooltip=f"{title}（未保存）" if dirty else title,
        suffix=_dirty_dot() if dirty else None,
        data=tab,
    )


def _tab_menu_items(
    tab: dict,
    index: int,
    compare_source: str | None,
    on_action: Callable[[str, int], None],
) -> list:
    """标签右键菜单的条目（项目级）：文件操作 / 对比交换 / 关闭组。

    ``None`` 项是分隔线（cs-ui ``TabMenuItem`` 约定）。每个条目的点击把动作名经
    ``on_action(action, index)`` 上抛，与既有 ``app._file_dialogs.on_tab_context_action``
    的动作表一一对应；``index`` 是本 TabBar 显示列表里的下标（拆分下由调用方
    映射回全局索引）。对比标签没有 ``file_path``，只出「交换左右侧 + 关闭组」。
    """

    def entry(label: str, icon, action: str) -> ui.TabMenuItem:
        return ui.TabMenuItem(
            label, icon=icon, on_click=lambda a=action: on_action(a, index)
        )

    path = tab.get("file_path")
    items: list = []
    if path:
        items.append(entry("打开", ui.Icons.OPEN_IN_NEW, "open"))
        items.append(entry("选择以进行比较", ui.Icons.DIFFERENCE, "select_for_compare"))
        if compare_source and os.path.abspath(compare_source) != os.path.abspath(path):
            items.append(
                entry(
                    "与已选项目进行比较",
                    ui.Icons.COMPARE_ARROWS,
                    "compare_with_selected",
                )
            )
        items.append(None)
        items.append(entry("查看文件历史", ui.Icons.HISTORY, "git_history"))
        items.append(None)
        items.append(entry("新建文件", ui.Icons.NOTE_ADD, "new_file"))
        items.append(entry("新建文件夹", ui.Icons.CREATE_NEW_FOLDER, "new_folder"))
        items.append(None)
        items.append(entry("复制路径", ui.Icons.CONTENT_COPY, "copy_path"))
        items.append(entry("打开文件位置", ui.Icons.FOLDER_OPEN, "reveal"))
        items.append(None)
        items.append(entry("重命名", ui.Icons.DRIVE_FILE_RENAME_OUTLINE, "rename"))
        items.append(entry("创建副本", ui.Icons.FILE_COPY_OUTLINED, "duplicate"))
        items.append(entry("删除", ui.Icons.DELETE_OUTLINE, "delete"))
        items.append(None)
    if tab.get("type") == "diff":
        items.append(entry("交换左右侧", ui.Icons.SWAP_HORIZ, "swap_diff"))
        items.append(None)
    items.append(entry("关闭", ui.Icons.CLOSE, "close"))
    items.append(entry("关闭其他", ui.Icons.CANCEL, "close_others"))
    items.append(entry("关闭全部", ui.Icons.TAB, "close_all"))
    return items


@ui.component
def TabBar(
    tabs: list[dict],
    active_index: int,
    on_select: Callable[[int], None],
    on_close: Callable[[int], None],
    on_new: Callable[[], None],
    on_context_action: Callable[[str, int], None],
    compare_source: str | None = None,
    on_reorder: Callable[[list[str]], None] | None = None,
    drag_group: str | None = None,
    on_tab_drop: Callable[[str, int], None] | None = None,
):
    """顶部标签栏（cs-ui ``AdvancedTabs`` 的仅标签栏模式）。

    tabs: 每项是 app 的 tab 字典（普通编辑标签 ``{file_path, dirty, …}`` 或对比
        标签 ``{type: "diff", left_path, right_path, left_dirty, right_dirty}``）。
    active_index: 激活标签在本列表里的下标（拆分下 = 该组内下标）。
    on_select(i) / on_close(i) / on_context_action(action, i)：下标口径同上
        （动作名见 ``_tab_menu_items``）。
    on_new()：点「+」或双击标签栏空白 → 新建标签。
    on_reorder(keys)：拖拽排序后的新 key 顺序（key = 标签 ``_tid`` 字符串）；
        不给时拖拽不改变应用状态（下次回灌即恢复原序）。
    drag_group / on_tab_drop：拆分模式下左右两栏传同一个 drag_group，标签可
        跨栏拖放；on_tab_drop(key, index) 上抛（key = 被拖标签 _tid 字符串，
        index = 本栏显示列表里的插入下标）。
    """
    # ---- 投影（纯数据，每个 App 渲染重算一次，很便宜）----
    items = [_tab_item(t, i) for i, t in enumerate(tabs)]
    sig = tuple(
        (_tab_key(t, i), _tab_title(t), _tab_dirty(t), t.get("type") == "diff")
        for i, t in enumerate(tabs)
    )
    selected = active_index if 0 <= active_index < len(tabs) else 0

    # ---- 最新快照（组件实例只建一次，回调必须经 ref 读当前渲染的闭包）----
    live = ui.use_ref({})
    live.current = {
        "compare_source": compare_source,
        "on_select": on_select,
        "on_close": on_close,
        "on_new": on_new,
        "on_context_action": on_context_action,
        "on_reorder": on_reorder,
        "on_tab_drop": on_tab_drop,
    }

    def _build_view() -> ui.AdvancedTabs:
        def _menu(item: ui.TabItem, index: int):
            st = live.current
            return _tab_menu_items(
                item.data or {}, index, st["compare_source"], st["on_context_action"]
            )

        def _change(index: int) -> None:
            live.current["on_select"](index)

        def _close(_item, index: int) -> bool:
            # 恒 False：不删组件内部项 —— 关闭只走 App 状态（见模块 docstring）
            live.current["on_close"](index)
            return False

        def _new() -> None:
            live.current["on_new"]()

        def _reorder(keys: list[str]) -> None:
            cb = live.current["on_reorder"]
            if cb is not None:
                cb(list(keys))

        def _drop(key: str, index: int) -> None:
            cb = live.current["on_tab_drop"]
            if cb is not None:
                cb(key, index)

        return ui.AdvancedTabs(
            tabs=items,
            selected_index=selected,
            tab_width=_TAB_WIDTH,
            tab_height=TOPBAR_H,
            content_height=None,  # 只画标签栏；下方内容是应用自己的编辑器
            menu_items=_menu,
            on_change=_change,
            on_close=_close,
            on_new_tab=_new,
            on_reorder=_reorder,
            drag_group=drag_group,
            on_tab_drop=(
                _drop if drag_group is not None and on_tab_drop is not None else None
            ),
        )

    view = ui.use_memo(_build_view, [])

    # ---- 回灌：App 状态变了（签名 / 选中变了）才 set_tabs ----
    last_sync = ui.use_ref((sig, selected))

    def _sync_view() -> None:
        key = (sig, selected)
        if last_sync.current == key:
            return
        last_sync.current = key
        view.set_tabs(items, selected_index=selected)

    ui.use_effect(_sync_view, [sig, selected])

    return view.ui()


@ui.component
def ConfirmCloseDialog(
    visible: bool,
    file_name: str,
    theme_mode: ui.ThemeMode,
    on_save_and_close: Callable[[], None],
    on_close_without_save: Callable[[], None],
    on_cancel: Callable[[], None],
    save_label: str = "保存并关闭",
):
    """关闭脏标签确认弹层（Stack overlay 模式）。"""
    c = get_colors(theme_mode)
    is_dark = theme_mode == ui.ThemeMode.DARK

    def _text_btn(label: str, on_click: Callable, color: str) -> ui.Control:
        return ui.TextButton(
            label,
            on_click=lambda e: on_click(),
            style=ui.ButtonStyle(color=color),
        )

    return ui.Container(
        visible=visible,
        expand=True,
        bgcolor=ui.Colors.with_opacity(0.28, ui.Colors.BLACK),
        alignment=ui.Alignment.CENTER,
        content=ui.Container(
            width=440,
            bgcolor=c.toolbar_bg,
            border_radius=Radius.XL,
            padding=Spacing.XXXL,
            shadow=card_shadow(Elevation.DIALOG, is_dark),
            content=ui.Column(
                controls=[
                    ui.Row(
                        controls=[
                            ui.Icon(
                                ui.Icons.WARNING_AMBER_ROUNDED,
                                color=_DIRTY_COLOR,
                                size=24,
                            ),
                            ui.Text(
                                value="未保存的修改",
                                size=16,
                                weight=ui.FontWeight.W_600,
                                color=c.text,
                                font_family=FONT_MAIN,
                            ),
                        ],
                        spacing=Spacing.XL,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                    ui.Container(height=Spacing.SM),
                    ui.Text(
                        value=f"「{file_name}」包含未保存的修改，关闭前是否保存？",
                        size=13,
                        color=c.muted,
                        font_family=FONT_MAIN,
                    ),
                    ui.Container(height=Spacing.XXL),
                    ui.Row(
                        controls=[
                            ui.Container(expand=True),
                            _text_btn("取消", on_cancel, c.muted_strong),
                            _text_btn("不保存", on_close_without_save, c.muted_strong),
                            ui.ft.Button(
                                save_label,
                                on_click=lambda e: on_save_and_close(),
                                color=ui.Colors.WHITE,
                                bgcolor=c.link,
                            ),
                        ],
                        spacing=Spacing.LG,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=0,
                tight=True,
            ),
        ),
    )
