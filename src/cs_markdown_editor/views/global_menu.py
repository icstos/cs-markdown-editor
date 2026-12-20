"""MarkText 风格全局菜单按钮（嵌入标签栏最左侧）。

标签栏最左侧仅显示一个菜单图标按钮（≡），点击后弹出包含
文件/编辑/段落/格式/视图/帮助六组的分级菜单，悬停某组展开二级菜单。
替代原有顶部工具栏区域（ToolArea）。

实现说明：
- Flet 的 PopupMenuButton.items 只接受 PopupMenuItem，而 PopupMenuItem 无子菜单
  属性（点击即关闭），无法实现六组嵌套子菜单。故采用 MenuBar + 单个
  SubmenuButton（菜单图标 content）实现等效的「一个按钮收纳六组」交互，
  视觉与 PopupMenuButton 一致，且支持完整嵌套子菜单。
- 所有功能 100% 复用原有回调（ctx 装配槽 + EditorActions via get_active_nav）
- 菜单项显示快捷键标签（右对齐灰色文本），点击后自动关闭（close_on_click=True）
- 打开最近文件子菜单：无记录时显示「暂无最近文件」并置灰
- 导出子菜单：HTML / Word / PDF 三格式（复用 Pandoc 导出能力）
- 帮助菜单：调用系统浏览器打开对应网页
"""

import os

import ui

from cs_markdown_editor.config import app_meta
from cs_markdown_editor.models.document import BlockType
from cs_markdown_editor.styles import FONT_MAIN, Radius, Spacing, get_colors

# 菜单字号（紧凑，与标签栏一致）
_MENU_FONT = 13
_MENU_SHORTCUT_FONT = 11
_MENU_ITEM_HEIGHT = 36
_MENU_ICON_SIZE = 18  # 顶层菜单图标字号（与标签栏图标一致）
# ≡ 触发按钮显式定宽 = 活动栏列宽（与 views/activity_bar._BAR_W=44 保持一致的
# 窄列常量）：MenuBar/SubmenuButton 若不显式定宽，会按 Material 最小交互宽度
# 展开（默认 ≥48px，宽于 44px 活动栏）——按钮比列宽 → 内容视觉偏右、右侧
# 溢出/被截断。显式定宽后 MenuBar 恰好等于列宽，再靠内容 alignment=CENTER
# 让 ≡ 图标在按钮内严格居中。
_MENU_TRIGGER_W = 44


def _menu_item(
    label: str,
    shortcut: str = "",
    on_click=None,
    disabled: bool = False,
    c=None,
) -> ui.MenuItemButton:
    """构造单个菜单项：左侧标签 + 右侧快捷键。"""
    controls = [
        ui.Text(
            value=label,
            size=_MENU_FONT,
            font_family=FONT_MAIN,
            color=c.text if not disabled else c.muted,
        ),
    ]
    if shortcut:
        controls.append(
            ui.Container(
                content=ui.Text(
                    value=shortcut,
                    size=_MENU_SHORTCUT_FONT,
                    font_family=FONT_MAIN,
                    color=c.muted,
                ),
                margin=ui.Margin.only(left=24),
            )
        )
    return ui.MenuItemButton(
        content=ui.Row(
            controls=controls,
            spacing=0,
            tight=True,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
        on_click=on_click if not disabled else None,
        disabled=disabled,
        close_on_click=True,
        height=_MENU_ITEM_HEIGHT,
    )


def _separator(c) -> ui.MenuItemButton:
    """菜单分隔线。"""
    return ui.MenuItemButton(
        content=ui.Divider(height=1, thickness=1, color=c.border),
        disabled=True,
        close_on_click=False,
        height=1,
    )


def _submenu(label: str, controls: list, c) -> ui.SubmenuButton:
    """构造一级子菜单按钮。"""
    return ui.SubmenuButton(
        content=ui.Text(
            value=label,
            size=_MENU_FONT,
            font_family=FONT_MAIN,
            color=c.text,
        ),
        controls=controls,
    )


def build_global_menu(ctx, theme_mode: ui.ThemeMode) -> ui.Control:
    """全局菜单（≡）适配器：把 AppContext 投影成 ``GlobalMenu`` 的 props。

    进 prop 的只有**会改变菜单内容**的数据：主题（配色）、最近文件（文件菜单
    条目）、Git 就绪与「当前是否有文件」（单个菜单项的禁用态）。全部业务回调
    改由 ``host`` 访问器在**点击瞬间**读取——菜单因此可以跨 App 重渲染复用整棵
    控件树（``@ui.memo`` props 不变即跳过），又不会踩「memo 把过期闭包一起缓存」
    的失效路径。

    为什么是「有没有文件」这个布尔量、而不是文件路径：路径只用于「查看当前文件
    历史」那一项是否可用，同一个非空路径与另一个非空路径在菜单里**长得逐像素
    一样**。传字符串等于让「A 文件 → B 文件」的每一次切标签都判定 props 变化，
    整棵约 150 控件的菜单随之重建（实测 ~25ms/次，切标签里最大的一笔应用侧开销）。
    传布尔量后，切标签命中 memo，只有「未命名 ↔ 有文件」翻转时才重建。

    性能动因：菜单是一棵约 150 个控件的固定树。原先挂在 App 渲染体里直接构造，
    App 每次重渲染（切主题 / 开合侧边栏 / 切标签 / 弹对话框 / 状态消息）都要整棵
    重建——实测 30+ms，占空文档首帧渲染的 15%。改为 memo 组件后该项成本只与
    「菜单内容是否真的变化」有关。
    """
    settings = ctx.settings or {}
    return GlobalMenu(
        host=ctx.host_ref,
        theme_mode=theme_mode,
        recent_files=tuple(settings.get("recent_files") or ()),
        git_ready=bool(getattr(ctx, "git_root", None)),
        has_file=bool(ctx.file_path),
    )


@ui.memo
@ui.component
def GlobalMenu(
    host: ui.Ref,
    theme_mode: ui.ThemeMode,
    recent_files: tuple[str, ...] = (),
    git_ready: bool = False,
    has_file: bool = False,
) -> ui.Control:
    """MarkText 风格全局菜单栏（≡ 收纳七组菜单）。

    ``host``：App 每次渲染同步写入的最新 ``AppContext``。props 只含数据，
    所有点击回调在触发瞬间经 ``host.current`` 取装配槽（理由见
    ``build_global_menu``）。``has_file``：当前标签是否有磁盘路径（只影响
    「查看当前文件历史」的禁用态，故用布尔量而不是路径字符串）。
    """
    c = get_colors(theme_mode)

    def _host():
        """最新 AppContext（本组件跨 App 重渲染存活，不能捕获渲染期快照）。"""
        return host.current

    # ---- 辅助：调用当前焦点视口的 EditorActions ----
    def _nav():
        """获取当前焦点视口的 EditorActions。"""
        ctx = _host()
        nav = ctx.get_active_nav() if ctx is not None else None
        if nav is not None and nav.current is not None:
            return nav.current
        return None

    def _do_editor(method_name: str, *args):
        """调用 EditorActions 上的同步方法（undo/redo/select_all/set_block 等）。"""
        n = _nav()
        if n is not None:
            fn = getattr(n, method_name, None)
            if fn is not None:
                fn(*args)

    def _run_async(coro_fn, *args):
        """异步执行协程（文件 IO 等）。"""
        ctx = _host()
        page = ctx.page_ref.current if ctx is not None else None
        if page is not None:
            page.run_task(coro_fn, *args)

    def _do_clipboard(method_name: str):
        """通过 KeyDispatcher 执行剪贴板操作（cut/copy/paste/paste_plain）。

        这些操作需要异步读取剪贴板 + 访问 selection_text_ref / paste_old_draft，
        直接调用 EditorActions.handle_paste 等方法缺少剪贴板文本。KeyDispatcher
        的 _do_cut / _do_copy / _do_paste_check / _do_paste_plain_check 封装了
        完整的剪贴板读取 + 选区判断 + 异步插入流程，100% 复用原有逻辑。
        """
        ctx = _host()
        if ctx is None:
            return
        d = ctx.dispatcher_ref.current if ctx.dispatcher_ref is not None else None
        page = ctx.page_ref.current
        if d is not None and page is not None:
            fn = getattr(d, method_name, None)
            if fn is not None:
                page.run_task(fn)

    def _app_call(name: str, *args):
        """生成「点击时调用 AppContext 装配槽 name(*args)」的处理器。

        参数支持传函数：调用时求值（如 ``lambda: _host().active_index``），
        避免捕获渲染期快照。
        """
        def _handler(_e):
            ctx = _host()
            if ctx is None:
                return
            fn = getattr(ctx, name, None)
            if fn is None:
                return
            fn(*(a() if callable(a) else a for a in args))

        return _handler

    # ============ 文件菜单 ============
    # 过滤已删除文件：只在菜单重渲染时（最近文件变化 / 切主题）各 stat 一次，
    # 不再随 App 每次重渲染重复探测磁盘。
    recent_existing = [p for p in recent_files if os.path.exists(p)]

    recent_controls = []
    if not recent_existing:
        recent_controls.append(
            _menu_item("暂无最近文件", disabled=True, c=c)
        )
    else:
        for p in recent_existing[:10]:
            name = os.path.basename(p)
            recent_controls.append(
                _menu_item(
                    name,
                    on_click=lambda e, path=p: _host().open_file_by_path(path),
                    c=c,
                )
            )

    export_controls = [
        _menu_item("HTML", on_click=lambda e: _run_async(_host().export_doc, "html"), c=c),
        _menu_item("Word", on_click=lambda e: _run_async(_host().export_doc, "docx"), c=c),
        _menu_item("PDF", on_click=lambda e: _run_async(_host().export_doc, "pdf"), c=c),
    ]

    file_controls = [
        _menu_item("新建标签页", "Ctrl+N", on_click=_app_call("new_doc"), c=c),
        _separator(c),
        _menu_item("打开文件", "Ctrl+O", on_click=lambda e: _run_async(_host().open_doc), c=c),
        _menu_item("打开文件夹", "Ctrl+Shift+O",
                   on_click=lambda e: _run_async(_host().open_folder), c=c),
        _submenu("打开最近", recent_controls, c),
        _separator(c),
        _menu_item("保存", "Ctrl+S", on_click=lambda e: _run_async(_host().save_doc), c=c),
        _menu_item("另存为...", "Ctrl+Shift+S",
                   on_click=lambda e: _run_async(_host().save_as_doc), c=c),
        _submenu("导出", export_controls, c),
        _menu_item("设置", "Ctrl+,", on_click=_app_call("open_settings"), c=c),
        # 关闭当前标签：索引在点击时取（active_index 随标签切换变化）
        _menu_item(
            "关闭", "Ctrl+W",
            on_click=_app_call("close_tab", lambda: _host().active_index),
            c=c,
        ),
        _menu_item("重新打开关闭的标签页", "Ctrl+Shift+T",
                   on_click=_app_call("reopen_closed_tab"), c=c),
    ]

    # ============ 编辑菜单 ============
    # 剪贴板操作通过 KeyDispatcher 的异步方法路由：_do_cut / _do_copy /
    # _do_paste_check / _do_paste_plain_check 封装了剪贴板读取 + 选区判断，
    # 与快捷键 Ctrl+X/C/V/Shift+V 完全复用同一流程。
    edit_controls = [
        _menu_item("撤销", "Ctrl+Z", on_click=lambda e: _do_editor("undo"), c=c),
        _menu_item("重做", "Ctrl+Shift+Z", on_click=lambda e: _do_editor("redo"), c=c),
        _separator(c),
        _menu_item("剪切", "Ctrl+X", on_click=lambda e: _do_clipboard("_do_cut"), c=c),
        _menu_item("复制", "Ctrl+C", on_click=lambda e: _do_clipboard("_do_copy"), c=c),
        _menu_item("复制为富文本", "Ctrl+Shift+C", disabled=True, c=c),
        _menu_item("粘贴", "Ctrl+V", on_click=lambda e: _do_clipboard("_do_paste_check"), c=c),
        _menu_item("粘贴为纯文本", "Ctrl+Shift+V", on_click=lambda e: _do_clipboard("_do_paste_plain_check"), c=c),
        _menu_item("删除行", "Ctrl+Shift+D", disabled=True, c=c),
        _separator(c),
        _menu_item("全选", "Ctrl+A", on_click=lambda e: _do_editor("select_all"), c=c),
        _menu_item("格式化文档", "Shift+Alt+F", on_click=lambda e: _do_editor("format_document"), c=c),
        _menu_item("查找", "Ctrl+F", on_click=_app_call("focus_search"), c=c),
        _menu_item("替换", "Ctrl+H", on_click=_app_call("toggle_replace_bar"), c=c),
        _menu_item("全局查找", "Ctrl+Shift+F", on_click=_app_call("focus_search"), c=c),
    ]

    # ============ 段落菜单 ============
    paragraph_controls = [
        _menu_item("标题 1", "Ctrl+1", on_click=lambda e: _do_editor("set_block", BlockType.HEADING, 1), c=c),
        _menu_item("标题 2", "Ctrl+2", on_click=lambda e: _do_editor("set_block", BlockType.HEADING, 2), c=c),
        _menu_item("标题 3", "Ctrl+3", on_click=lambda e: _do_editor("set_block", BlockType.HEADING, 3), c=c),
        _menu_item("标题 4", "Ctrl+4", on_click=lambda e: _do_editor("set_block", BlockType.HEADING, 4), c=c),
        _menu_item("标题 5", "Ctrl+5", on_click=lambda e: _do_editor("set_block", BlockType.HEADING, 5), c=c),
        _menu_item("标题 6", "Ctrl+6", on_click=lambda e: _do_editor("set_block", BlockType.HEADING, 6), c=c),
        _separator(c),
        _menu_item("表格", "Ctrl+T", on_click=lambda e: _do_editor("format_table"), c=c),
        _menu_item("代码块", "Ctrl+R", on_click=lambda e: _do_editor("set_block", BlockType.CODE), c=c),
        _menu_item("引用块", "Ctrl+Q", on_click=lambda e: _do_editor("set_block", BlockType.QUOTE), c=c),
        _menu_item("公式块", on_click=lambda e: _do_editor("set_block", BlockType.MATH), c=c),
        _separator(c),
        _menu_item("有序列表", on_click=lambda e: _do_editor("set_block", BlockType.LIST_O), c=c),
        _menu_item("无序列表", "Ctrl+L", on_click=lambda e: _do_editor("set_block", BlockType.LIST_UO), c=c),
        _menu_item("任务列表", "Ctrl+Shift+L", on_click=lambda e: _do_editor("format_task"), c=c),
        _separator(c),
        _menu_item("常规段落", "Ctrl+0", on_click=lambda e: _do_editor("set_block", BlockType.PARAGRAPH), c=c),
        _menu_item("水平分割线", "Ctrl+Shift+U", on_click=lambda e: _do_editor("set_block", BlockType.HR), c=c),
        _menu_item("元数据", "Alt+Ctrl+Y", disabled=True, c=c),
    ]

    # ============ 格式菜单 ============
    format_controls = [
        _menu_item("粗体", "Ctrl+B", on_click=lambda e: _do_editor("apply_inline_format", "bold"), c=c),
        _menu_item("斜体", "Ctrl+I", on_click=lambda e: _do_editor("apply_inline_format", "italic"), c=c),
        _menu_item("下划线", "Ctrl+U", disabled=True, c=c),
        _menu_item("高亮", "Ctrl+Shift+H", on_click=lambda e: _do_editor("apply_inline_format", "highlight"), c=c),
        _separator(c),
        _menu_item("行内代码", "Ctrl+`", on_click=lambda e: _do_editor("apply_inline_format", "code"), c=c),
        _menu_item("行内公式", "Ctrl+Shift+M", on_click=lambda e: _do_editor("apply_inline_format", "inline_math"), c=c),
        _menu_item("删除线", "Ctrl+D", on_click=lambda e: _do_editor("apply_inline_format", "strike"), c=c),
        _separator(c),
        _menu_item("超链接", "Ctrl+K", on_click=lambda e: _do_editor("apply_inline_format", "link"), c=c),
        _menu_item("图片", "Ctrl+Shift+I", disabled=True, c=c),
        _separator(c),
        _menu_item("清除格式", disabled=True, c=c),
    ]

    # ============ 视图菜单 ============
    view_controls = [
        _menu_item("源码模式", "Ctrl+/", on_click=lambda e: _do_editor("toggle_raw"), c=c),
        _menu_item("切换主题", "Alt+T", on_click=_app_call("toggle_theme"), c=c),
        _menu_item("切换侧边栏", "Ctrl+Shift+B", on_click=_app_call("toggle_sidebar"), c=c),
        _menu_item("切换大纲", "", on_click=_app_call("toggle_outline"), c=c),
        _menu_item("切换自动换行", "Alt+Z", on_click=_app_call("toggle_word_wrap"), c=c),
        _separator(c),
        _menu_item("放大", "Ctrl+Shift+=", on_click=_app_call("zoom_in"), c=c),
        _menu_item("缩小", "Ctrl+Shift+-", on_click=_app_call("zoom_out"), c=c),
        _menu_item("实际大小", "Ctrl+Shift+0", on_click=_app_call("zoom_reset"), c=c),
    ]

    # ============ Git（源代码管理）菜单 ============
    # 与 VS Code「源代码管理」菜单同构：入口/提交/同步/分支/历史/仓库六段。
    # 所有条目都走 ctx 上已装配的 git_* 槽位（控制器内部自行调度异步任务），
    # 因此这里保持同步调用即可，不需要 _run_async。
    _has_file = has_file

    def _git_panel(view: str) -> None:
        """打开 Git 面板并切到指定视图（入口与「查看历史」共用）。"""
        ctx = _host()
        if ctx is None:
            return
        ctx.git_open_panel()
        ctx.git_set_view(view)

    git_controls = [
        _menu_item("源代码管理", "Ctrl+Shift+G",
                   on_click=lambda e: _git_panel("changes"), c=c),
        _separator(c),
        _menu_item("提交暂存区", "Ctrl+Enter",
                   on_click=_app_call("git_commit", False), disabled=not git_ready, c=c),
        _menu_item("提交所有更改", "Ctrl+Shift+Enter",
                   on_click=_app_call("git_commit", True), disabled=not git_ready, c=c),
        _menu_item("撤销上次提交", "",
                   on_click=_app_call("git_undo_commit"), disabled=not git_ready, c=c),
        _separator(c),
        _menu_item("获取", "", on_click=_app_call("git_fetch"), disabled=not git_ready, c=c),
        _menu_item("拉取", "", on_click=_app_call("git_pull"), disabled=not git_ready, c=c),
        _menu_item("推送", "", on_click=_app_call("git_push"), disabled=not git_ready, c=c),
        _separator(c),
        _menu_item("分支管理...", "", on_click=_app_call("git_open_branch_dialog"), c=c),
        _separator(c),
        _menu_item("查看历史", "", on_click=lambda e: _git_panel("history"),
                   disabled=not git_ready, c=c),
        _menu_item("查看当前文件历史", "",
                   on_click=_app_call("git_open_file_history", lambda: _host().file_path),
                   disabled=not (git_ready and _has_file), c=c),
        _separator(c),
        _menu_item("初始化仓库", "", on_click=_app_call("git_init_repo"),
                   disabled=git_ready, c=c),
    ]

    # ============ 帮助菜单 ============
    def _open_url(e, url: str):
        """调用系统默认浏览器打开 URL。"""
        ctx = _host()
        page = ctx.page_ref.current if ctx is not None else None
        if page is not None:
            page.launch_url(url, web_popup_window_name=ui.UrlTarget.BLANK)

    # 外链统一来自 config/app_meta（设置「关于」页与这里共用同一来源，
    # 避免两处各写一份 URL 后悄悄漂移成不一致）。
    help_controls = [
        _menu_item("官方网站", on_click=lambda e: _open_url(e, app_meta.URL_OFFICIAL), c=c),
        _menu_item("更新日志", on_click=lambda e: _open_url(e, app_meta.URL_CHANGELOG), c=c),
        _menu_item("隐私条款", on_click=lambda e: _open_url(e, app_meta.URL_PRIVACY), c=c),
        _separator(c),
        _menu_item("反馈", on_click=lambda e: _open_url(e, app_meta.URL_FEEDBACK), c=c),
        _menu_item("鸣谢", on_click=lambda e: _open_url(e, app_meta.URL_CREDITS), c=c),
        _menu_item("关于", on_click=lambda e: _open_url(e, app_meta.URL_OFFICIAL), c=c),
    ]

    # ============ 组装 MenuBar：单个菜单图标按钮收纳七组 ============
    # 标签栏最左侧仅显示一个 ≡ 菜单图标，点击弹出文件/编辑/段落/格式/视图/Git/帮助
    # 七组分级菜单（悬停展开二级）。视觉等效 PopupMenuButton，且支持完整嵌套。
    return ui.ft.MenuBar(
        controls=[
            ui.SubmenuButton(
                width=_MENU_TRIGGER_W,
                content=ui.Icon(
                    ui.Icons.MENU,
                    size=_MENU_ICON_SIZE,
                    color=c.text,
                ),
                controls=[
                    _submenu("文件", file_controls, c),
                    _submenu("编辑", edit_controls, c),
                    _submenu("段落", paragraph_controls, c),
                    _submenu("格式", format_controls, c),
                    _submenu("视图", view_controls, c),
                    _submenu("Git", git_controls, c),
                    _submenu("帮助", help_controls, c),
                ],
                # 紧凑图标按钮：减小内边距，圆角与标签栏一致；内容 alignment 强制
                # CENTER——即使客户端把按钮撑到整宽，≡ 图标也在按钮内严格居中
                style=ui.ButtonStyle(
                    padding=Spacing.XS,
                    alignment=ui.Alignment.CENTER,
                    shape=ui.RoundedRectangleBorder(radius=Radius.SM),
                    bgcolor={
                        ui.ControlState.HOVERED: c.hover,
                        ui.ControlState.DEFAULT: ui.Colors.TRANSPARENT,
                    },
                ),
            ),
        ],
        style=ui.MenuStyle(
            bgcolor=c.toolbar_bg,
            shadow_color=ui.Colors.TRANSPARENT,
            elevation=0,
            # 紧凑：去掉菜单栏默认边距与最小尺寸，使按钮内容贴合图标居中
            padding=0,
            visual_density=ui.VisualDensity.COMPACT,
        ),
    )
