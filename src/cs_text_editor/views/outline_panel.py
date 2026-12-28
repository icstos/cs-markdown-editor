"""大纲列（横向四列布局第四列）：VSCode / Obsidian 风格右侧信息面板。

顶部为三段式切换（大纲 / 反向链接 / 出链）：
- **大纲**：标题树 + 当前章节高亮（既有能力，光标跟随逻辑完全保留）；
- **反向链接**：谁引用了当前文档（来自知识库索引 Link / Embed 表，含嵌入）；
- **出链**：当前文档引用了谁（含别名 / 标题 / 区块 / 嵌入 / 未解析「待建」状态）。

标题派生用 utils.toc.compute_toc，「光标所在章节」用 utils.toc.active_entry_index，
标题树渲染用 views.toc.render_outline_panel；链接面板渲染用 views.link_panel。
收起/展开不内嵌按钮，改由底部状态栏最右侧提供切换入口（与「切换侧边栏」同款交互）；
收起时内容宽度为 0（HARD_EDGE 裁剪 + 200ms 动画）。头部高度锁定 styles.TOPBAR_H，
与标签行一致——两列顶栏连成同一条水平带。

**光标跟随（大纲页签的核心交互）**：编辑器经 App 的 `push_cursor_to_status` 上报
光标行，App 把它写进 `OutlineFocus.line`（`@ui.observable` 小对象）。本组件是
该对象唯一的订阅者，所以一次光标移动只会重渲染这**一列**：

    编辑器 effect ──(光标行)──► OutlineFocus.line（只在换章节时真正变值）
                                        │ 订阅
                                        ▼
                              OutlinePanel 重渲染
                                        │ active_index（整数）
                                        ▼
                       OutlineRow @ui.memo（其余行控件树整批复用）

为什么不用 App state：光标是最高频信号（每个字符、每次方向键都会上报）。走
App state 会让整棵树（编辑器 / 标签行 / 侧栏…）跟着重建；走 observable 则按
「谁读了谁重渲染」精确收缩到本列，且同章节内移动连这一列都不重渲染
（observable 值相等就不通知）。这是本项目「高频局部 UI 不进 set_state」的同一
条原则（状态栏光标同样如此）。

滚动跟随：视口高度 / 滚动偏移来自 `on_size_change` / `on_scroll`（写 ref，
不触发重渲染）；当前章节滚出视口时才 `scroll_to` 把它带回来，已经在视口里就
一根手指都别动——用户手动浏览大纲时不会被抢走位置。链接页签的数据经后台线程
读取（知识库查询 + 索引同步），切换页签 / 文件 / 保存（dirty 翻转）/ 文件系统
版本变化时刷新，token 防竞态。
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass

import ui

from cs_text_editor.models.document import Document, Line
from cs_text_editor.services.knowledge_service import LinkItem, get_knowledge_service
from cs_text_editor.styles import (
    FONT_MAIN,
    TOPBAR_H,
    Radius,
    Spacing,
    _current_colors,
    only_border,
)
from cs_text_editor.utils.toc import (
    active_node_index,
    compute_toc_nodes,
    line_indices,
    toc_heading_signature,
)
from cs_text_editor.views.link_panel import render_link_panel
from cs_text_editor.views.toc import _REVEAL_DURATION, render_outline_panel, reveal_offset

log = logging.getLogger(__name__)

_OUTLINE_W = 240  # 信息列固定宽度（可折叠）

#: 页签定义：(key, 标签, 图标)
_PANEL_TABS: tuple[tuple[str, str, str], ...] = (
    ("outline", "大纲", ui.Icons.FORMAT_LIST_BULLETED),
    ("backlinks", "反向链接", ui.Icons.LINK),
    ("outgoing", "出链", ui.Icons.ARROW_FORWARD),
)


@ui.observable
@dataclass
class OutlineFocus:
    """光标跟随信号：光标所在段落的行号（-1 = 无光标 / 未上报）。

    写入方只有一个（App 的光标上报路由），读取方也只有一个（OutlinePanel）。
    `@ui.observable` 保证「值变了才通知」：同一段落内逐字输入是零重渲染。
    """

    line: int = -1


@ui.component
def OutlinePanel(
    document: Document,
    theme_mode: ui.ThemeMode,
    open: bool,
    on_jump_to_line: Callable[[int], None],
    focus: OutlineFocus,
    # ---- 反链 / 出链面板（均可缺省：既有调用方只渲染大纲页签，行为不变）----
    file_path: str | None = None,
    vault_root: str | None = None,
    on_open_file_and_jump: Callable[[str, int, int | None], None] | None = None,
    fs_version: int = 0,
) -> ui.Control:
    """右侧信息列：大纲 / 反向链接 / 出链三页签；开合由底部状态栏最右侧按钮控制。"""
    c = _current_colors()

    # ---- 页签与链接面板状态（全部为稳定 hook：组件不条件调用 hook）----
    view, set_view = ui.use_state("outline")  # "outline" | "backlinks" | "outgoing"
    link_items, set_link_items = ui.use_state(())
    link_loading, set_link_loading = ui.use_state(False)
    link_token_ref = ui.use_ref(0)
    link_page_ref = ui.use_ref(None)
    link_view_ref = ui.use_ref("")
    link_page_ref.current = ui.context.page

    # 大纲条目的缓存签名 = 标题的 (级别, 原文) 序列，**不含行号**：换行 / 删行
    # 会把后面所有标题的行号改写，但大纲本身没变 → 签名不变 → 面板体不重建、
    # 334 行控件整批复用（这次重建实测 40~60ms，正好压在每次 Enter 的路径上）。
    _toc_sig = toc_heading_signature(document)
    toc_nodes = ui.use_memo(lambda: compute_toc_nodes(document), [_toc_sig])
    # 当前章节：光标行 → 条目下标。行号在**本次渲染时**由行对象现查，插入/删除行
    # 之后依然准确（条目本身带的是行对象，不是会漂移的行号）。
    active = active_node_index(toc_nodes, document, focus.line)

    # 行控件整批缓存：App 的任何重渲染（开合侧边栏 / 状态消息 / 弹对话框）都会
    # 以**新的** on_jump_to_line 闭包重新调用本组件，若按旧写法重建全部行，
    # 334 个标题实测 74ms（纯 Expander+Row+Text 的构造开销）。行本身只依赖
    # 标题数据、配色与「是否当前章节」，故按这三者缓存整批控件。
    #
    # 跳转回调不能跟着控件一起冻结：缓存行点击时经 ref 取**最新**回调
    # （同 App 层「稳定包装器 + ref」惯例），否则缓存的闭包会永久指向旧的
    # AppContext 快照。
    # 注意：use_ref(x) 把可调用对象当惰性初始化器（会立刻无参调用），
    # 所以回调必须"先建空 ref 再赋值"，不能写成 use_ref(on_jump_to_line)。
    jump_ref = ui.use_ref(None)
    jump_ref.current = on_jump_to_line
    # 行对象 → 行号的查表基准（点击时才用；每渲染同步成最新文档）
    _jump_doc_ref = ui.use_ref(None)
    _jump_doc_ref.current = document

    def _make_jump():
        def _jump(line: Line) -> None:
            """行对象 → 当前行号 → 跳转（行号在点击这一刻现查，故永不漂移）。"""
            fn = jump_ref.current
            if fn is None:
                return
            li = line_indices(_jump_doc_ref.current).get(id(line))
            if li is not None:
                fn(li)

        return _jump

    _jump = ui.use_memo(_make_jump, [])

    # ---- 滚动跟随的信号位（ref，不进 state：滚动/尺寸变化不该触发重渲染）----
    scroll_ref = ui.use_ref(lambda: {"offset": 0.0, "viewport": 0.0})
    list_ref = ui.use_ref(None)
    # 视口高度就绪序号：on_size_change 只在高度变化时递增 → 面板挂载/窗口缩放
    # 后再跑一次跟随（此时才第一次知道视口多高，光靠光标事件永远等不到）。
    viewport_seq, set_viewport_seq = ui.use_state(0)

    def _make_scroll_handler():
        def _on_scroll(e) -> None:
            st = scroll_ref.current
            st["offset"] = float(getattr(e, "pixels", 0.0) or 0.0)
            viewport = getattr(e, "viewport_dimension", None)
            if viewport:
                st["viewport"] = float(viewport)

        return _on_scroll

    # 身份稳定：ListView 被 use_memo 缓存，缓存的控件必须拿到同一份回调
    on_scroll = ui.use_memo(_make_scroll_handler, [])

    def _on_body_resize(e) -> None:
        """视口高度变化（>1px 才认）：记录 + 递增序号触发一次跟随。"""
        height = float(getattr(e, "height", 0.0) or 0.0)
        st = scroll_ref.current
        if height <= 0 or abs(height - st["viewport"]) <= 1:
            return
        st["viewport"] = height
        set_viewport_seq(lambda seq: seq + 1)  # 函数式更新：连点缩放也不会丢计数

    outline_body = ui.use_memo(
        lambda: render_outline_panel(
            toc_nodes,
            active,
            _jump,
            theme_mode,
            list_ref=list_ref,
            on_scroll=on_scroll,
        ),
        [_toc_sig, theme_mode, active],
    )

    async def _reveal():
        """当前章节完全滚出视口时把它带回来（还露着一截就不动）。"""
        st = scroll_ref.current
        if view != "outline" or active is None or st["viewport"] <= 0:
            return
        target = reveal_offset(active, offset=st["offset"], viewport=st["viewport"])
        outline_view = list_ref.current
        if target is None or outline_view is None:
            return
        st["offset"] = target  # 乐观更新：动画期间的 scroll 事件只用来校正
        with contextlib.suppress(Exception):  # 会话销毁 / 控件未挂载：静默跳过
            await outline_view.scroll_to(offset=target, duration=_REVEAL_DURATION)

    ui.use_effect(_reveal, [active, viewport_seq, view])

    # ---- 反向链接 / 出链：后台加载（切换页签 / 文件 / 保存 / 文件变化时刷新）----
    _doc_dirty = bool(getattr(document, "dirty", False)) if document is not None else False
    # 出链页签按当前编辑器正文实时解析（未保存编辑也即时反映）；其余页签用索引数据
    _outgoing_raw_sig = (
        tuple(line.raw for line in document.lines)
        if view == "outgoing" and document is not None
        else ()
    )

    def _load_links() -> None:
        if view == "outline" or not vault_root or not file_path:
            link_token_ref.current += 1
            set_link_items(())
            set_link_loading(False)
            return
        page = link_page_ref.current
        if page is None:
            return
        link_token_ref.current += 1
        my_token = link_token_ref.current
        if link_view_ref.current != view:
            # 切换页签先清空旧列表：避免「出链」页签短暂显示上一次的反向链接数据
            link_view_ref.current = view
            set_link_items(())
        set_link_loading(True)

        async def _do() -> None:
            service = await asyncio.to_thread(get_knowledge_service, vault_root)
            items: tuple[LinkItem, ...] = ()
            if service is not None:
                try:
                    if view == "outgoing" and _outgoing_raw_sig:
                        items = tuple(
                            await asyncio.to_thread(
                                service.outgoing_from_text,
                                file_path,
                                chr(10).join(_outgoing_raw_sig),
                            )
                        )
                    else:
                        items = tuple(await asyncio.to_thread(service.link_panel, view, file_path))
                except Exception:
                    log.warning("读取链接面板失败 view=%s file=%s", view, file_path, exc_info=True)
            if link_token_ref.current != my_token:
                return
            try:
                set_link_items(items)
                set_link_loading(False)
            except RuntimeError:
                # session 销毁防御：异步加载完成时组件可能已卸载
                pass

        page.run_task(_do)

    ui.use_effect(
        _load_links, [view, file_path, vault_root, fs_version, _doc_dirty, _outgoing_raw_sig]
    )

    # 链接项点击：打开来源 / 目标文件并跳转（反向链接跳到引用行，出链跳到目标文档）
    _open_link_ref = ui.use_ref(None)
    _open_link_ref.current = on_open_file_and_jump

    def _make_link_open():
        def _open(item: LinkItem) -> None:
            fn = _open_link_ref.current
            if fn is None or not item.open_path:
                return
            target_line = max(item.line - 1, 0) if item.kind == "backlink" else 0
            fn(item.open_path, target_line, None)

        return _open

    _open_link_item = ui.use_memo(_make_link_open, [])

    _link_hint: str | None = None
    if view != "outline" and (not vault_root or not file_path):
        _link_hint = (
            "打开文件夹后可查看反向链接" if view == "backlinks" else "打开文件夹后可查看出链"
        )

    def _build_links_body():
        if view == "outline":
            return ui.Container(height=0)
        return render_link_panel(
            link_items,
            view,
            link_loading,
            _open_link_item,
            theme_mode,
            hint=_link_hint,
        )

    links_body = ui.use_memo(
        _build_links_body,
        [view, link_items, link_loading, theme_mode, _link_hint],
    )

    # ---- 头部三段式页签（大纲 / 反向链接 / 出链）----
    def _select_view(key: str) -> None:
        set_view(key)

    def _make_header_tabs():
        tabs: list[ui.Control] = []
        for key, label, icon in _PANEL_TABS:
            is_active = view == key
            tabs.append(
                ui.Container(
                    key=f"outline-tab-{key}",
                    content=ui.Row(
                        controls=[
                            ui.Icon(
                                icon,
                                size=12,
                                color=c.text if is_active else c.muted,
                            ),
                            ui.Text(
                                label,
                                size=11,
                                color=c.text if is_active else c.muted,
                                font_family=FONT_MAIN,
                                weight=ui.FontWeight.W_600 if is_active else ui.FontWeight.W_500,
                            ),
                        ],
                        spacing=Spacing.XS,
                        tight=True,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                    ),
                    alignment=ui.Alignment.CENTER,
                    padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=Spacing.XS),
                    height=24,
                    expand=True,
                    bgcolor=c.surface if is_active else None,
                    border=ui.Border.all(1, c.border) if is_active else None,
                    border_radius=Radius.LG,
                    on_click=lambda e, k=key: _select_view(k),
                    ink=not is_active,
                    tooltip=f"切换到{label}",
                )
            )
        return ui.Row(
            controls=tabs,
            spacing=Spacing.XS,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            expand=True,
        )

    header_tabs = ui.use_memo(_make_header_tabs, [view, theme_mode])

    panel_body_content = outline_body if view == "outline" else links_body

    panel_body = ui.Column(
        controls=[
            # 头部：三段式页签（开合入口在状态栏最右侧，不再内嵌按钮）
            # 与标签行**同物理结构**：定高的内容带（height=TOPBAR_H）+ 外挂 1px 底边线。
            # 底边线必须留在定高盒之外：`Container(height=H, border=bottom 1px)` 的总高
            # **就是 H**（边线被算进 H 内，内容带只剩 H-1），而标签栏的边线是加在内容带
            # 之外的（33 vs 32）——两者会差 1px、底线不共线（真机实测过）。
            # 显式定高而非靠 padding 撑：高度是跨模块契约，不能依赖「单行 11px 文本恰好
            # 多高」这种隐式事实。详见 styles.TOPBAR_H 与 tests/test_topbar_height.py。
            ui.Container(
                border=only_border(bottom=ui.BorderSide(1, c.border)),
                content=ui.Container(
                    bgcolor=c.toolbar_bg,
                    height=TOPBAR_H,
                    alignment=ui.Alignment.CENTER,
                    padding=ui.Padding.symmetric(
                        horizontal=Spacing.MD,
                        vertical=0,
                    ),
                    content=header_tabs,
                ),
            ),
            ui.Container(
                expand=True,
                on_size_change=_on_body_resize,
                content=panel_body_content,
            ),
        ],
        spacing=0,
        expand=True,
    )

    return ui.Container(
        width=_OUTLINE_W if open else 0,
        animate=ui.Animation(200, ui.AnimationCurve.EASE_OUT),
        clip_behavior=ui.ClipBehavior.HARD_EDGE,
        bgcolor=c.surface,
        # 与侧边栏右缘对称：左侧 1px 细分割线，列边界清晰
        border=only_border(left=ui.BorderSide(1, c.border)),
        content=panel_body,
    )
