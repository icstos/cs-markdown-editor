"""焦点路由与脏状态上报控制器（从 main.py 闭包抽取）。

闭包组：get_active_nav / apply_content_layout / jump_to_line /
on_dirty_change / on_dirty_change_pane

跨组依赖（通过 ctx 装配槽，调用时读取）：
- split_editor 组：无（get_active_nav 直接读 ref，不调用 set_*）
- tab_management 组：update_active（on_dirty_change 更新标签 dirty）

设计要点：
- get_active_nav 统一获取当前焦点视口的 nav_ref，优先级：对比标签 >
  split_editor > 单编辑器。键盘事件、跳转、状态栏光标位置都通过此函数
  路由，避免散落的分支判断。
- on_dirty_change 仅普通编辑标签走此回调；对比标签两侧各自走
  on_diff_dirty_change。仅状态变化时写 dirty，避免每键重渲染。

依赖项：
- 无外部依赖（仅读写 ctx 装配槽）
"""

from cs_text_editor.app._contracts import FocusRouterEnv


def build_focus_router(ctx: FocusRouterEnv):
    """构造焦点路由与脏状态上报控制器闭包组。

    返回 dict[str, Callable]：
    get_active_nav / apply_content_layout / jump_to_line / on_dirty_change
    """

    def get_active_nav():
        """统一获取当前焦点视口的 nav_ref。

        优先级：对比标签 > split_editor > 单编辑器。键盘事件、跳转、状态栏
        光标位置都通过此函数路由，避免散落的分支判断。
        """
        if ctx.is_diff_tab_ref.current:
            return ctx.diff_nav_right if ctx.diff_active_pane_ref.current == 1 else ctx.diff_nav_left
        # split_editor 读 ref（而非渲染期快照）：按键分发器每次按键都会调本函数，
        # 拆分刚开启 / 关闭、App 尚未重渲染的窗口里也能读到最新状态。
        if ctx.split_editor_ref.current and ctx.active_pane_ref.current == 1:
            return ctx.nav_ref_split
        return ctx.nav_ref

    def apply_content_layout():
        page = ctx.page_ref.current
        if page is None:
            return
        page.update()

    def jump_to_line(li: int, off: int | None = None):
        # 跳转到当前焦点视口（diff / 拆分 / 单编辑器统一路由）
        # off=None：只定位行（大纲 / [toc] 等只要行号的调用方）；
        # off=int：跳到精确 raw 偏移（侧边栏搜索结果点击关键词位置）
        active_nav = get_active_nav()
        actions = active_nav.current
        if actions is not None:
            actions.jump_to_line(li, off)

    def on_dirty_change_pane(pane: int, d: bool):
        """按视口上报脏状态：更新 pane 侧组激活标签的 dirty（拆分下精确路由）。

        pane: 0=左组, 1=右组。仅状态变化时写，避免每键重渲染。
        仅普通编辑标签走此回调；对比标签两侧各自走 on_diff_dirty_change。
        同文件实时同步：共享同一 document 的其他标签（如另一组副本）一并
        更新 dirty——内容已互相同步，脏标记也必须一致，否则保存/关闭确认
        会误判另一侧为干净。
        """
        if ctx.is_diff_tab_ref.current:
            return
        ts = ctx.tabs_ref.current
        gi = (ctx.active_index_right_ref if pane == 1
              else ctx.active_index_left_ref).current
        if not (0 <= gi < len(ts)):
            return
        if ts[gi].get("dirty") != d:
            ctx.update_tab(gi, dirty=d)
        doc = ts[gi].get("document")
        if doc is not None:
            for j, t in enumerate(ts):
                if j != gi and t.get("document") is doc and t.get("dirty") != d:
                    ctx.update_tab(j, dirty=d)
    def on_dirty_change(d: bool):
        """单编辑器（非拆分）脏状态上报：路由到焦点侧组（等价 pane=active_pane）。"""
        on_dirty_change_pane(
            1 if (ctx.split_editor_ref.current and ctx.active_pane_ref.current == 1) else 0, d
        )

    return {
        "get_active_nav": get_active_nav,
        "apply_content_layout": apply_content_layout,
        "jump_to_line": jump_to_line,
        "on_dirty_change": on_dirty_change,
        "on_dirty_change_pane": on_dirty_change_pane,
    }
