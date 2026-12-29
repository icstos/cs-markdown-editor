r"""拆分编辑器与对比焦点视口控制器（从 main.py 闭包抽取）。

闭包组：toggle_split_editor / set_active_pane / set_diff_active_pane

跨组依赖（通过 ctx 装配槽，调用时读取）：
- tab_management 组：append_and_activate（拆分时右侧追加空白标签）
- 共享：group_indices / is_blank_untitled / tab_group（纯函数，直接导入）

设计要点：
- 拆分编辑组（VSCode 风格 Ctrl+\）：左右两组各自独立标签列表（tab.group
  0=左 / 1=右），可打开不同文件；标签行与编辑区同步分左右。
- 开启：右组打开当前文件的副本（共享同一 document），焦点切到右组
  （VSCode「向右拆分」聚焦新组）。**滚动位置继承**：切换拆分会让两个视口一起
  重建，故两侧都初始停在源视口顶部那一行（`get_top_line` → `set_split_scroll`
  带会话号下发），不回到文档首行。
- 关闭：右组空白标签直接丢弃；非空白标签合并回左组（不丢数据），左组
  激活与编辑器状态不变，焦点回左组。单编辑器同样会被重建，故收起时也继承
  左视口的浏览位置。
- 对比标签与拆分互斥：对比标签激活时禁用拆分切换。
- set_active_pane / set_diff_active_pane 同值不重渲染，并同步写 ref，
  使键盘事件路由（_get_active_nav）立即读到最新焦点视口。

依赖项：
- parser（空白文档）
- app._tab_helpers（is_blank_untitled / tab_group）
"""

import cs_text_editor.parser as parser
from cs_text_editor.app._contracts import SplitEnv
from cs_text_editor.app._tab_helpers import is_blank_untitled, tab_group


def build_split_editor(ctx: SplitEnv):
    """构造拆分编辑器与对比焦点视口控制器闭包组。

    返回 dict[str, Callable]：
    toggle_split_editor / set_active_pane / set_diff_active_pane
    """
    # 捕获原始 state setter：装配后 ctx.set_active_pane / set_diff_active_pane
    # 会被本控制器返回值覆盖（ctx 装配槽与 state setter 同名）。若闭包运行时
    # 再读 ctx.set_active_pane 会递归调用自身（RecursionError）。ctx 每次渲染
    # 重建、构造时槽位仍为原始 setter，构造期捕获即安全且稳定。
    _set_active_pane_state = ctx.set_active_pane
    _set_diff_pane_state = ctx.set_diff_active_pane

    def _focus_pane(pane: int):
        if ctx.active_pane_ref.current != pane:
            _set_active_pane_state(pane)
            ctx.active_pane_ref.current = pane

    def _read_top_line(pane: int) -> int | None:
        """读「pane 号视口顶部可见行号」＝用户此刻在该窗格浏览到的位置。

        视口 0 用 `nav_ref`（单编辑器与拆分左视口共用），视口 1 用
        `nav_ref_split`。取不到（nav 未就绪 / 编辑器尚未上报滚动状态）时返回
        None，该窗格按默认行为停在首行。
        """
        nav = ctx.nav_ref_split.current if pane == 1 else ctx.nav_ref.current
        reader = getattr(nav, "get_top_line", None) if nav is not None else None
        if reader is None:
            return None
        try:
            return int(reader())
        except (AttributeError, RuntimeError, TypeError):
            return None

    def _anchor_pairs(line: int | None) -> tuple[tuple[int, int], ...] | None:
        """把「浏览行号」打包成按会话过期的滚动锚点。

        形如 `((session_left, line), (session_right, line))`：每个视口只认自己
        那一组的会话号，组内换标签（递增该组 session）即自动失效——新标签不该
        被上一个标签的浏览位置拽走，也不需要"消费后清除"的额外生命周期。

        为什么**两侧都要**：切换拆分会让两个视口一起重建（单编辑器树下
        `body → Container → 编辑器`，拆分树下 `body → Row → Container → 编辑器`，
        Flutter 不复用元素），只给右视口下发锚点的话，用户正在读的那一侧（左）
        照样跳回文档首行。
        """
        if line is None:
            return None
        return (
            (ctx.session_left_ref.current, line),
            (ctx.session_right_ref.current, line),
        )

    def _split_on():
        r"""开启拆分：右组打开当前文件副本，与源共享同一 Document 对象。

        VSCode「向右拆分」直觉：拆分即复制当前编辑上下文到右侧。两侧绑定
        同一 document（@ft.observable）——任一侧编辑实时同步到另一侧；
        光标/撤销历史是编辑器内部状态，仍各自独立，**滚动位置则继承**（见下）。
        源标签的 dirty / mtime 一并带入副本。无有效源标签（防御）时右组空白标签。

        滚动位置继承：两个视口初始都滚到源视口顶部那行（`set_split_scroll`
        记下带会话号的锚点，由渲染层下发给对应视口），而不是停在文档首行。
        """
        ctx.set_split_editor(True)
        # ref 立即跟上：键盘路由（get_active_nav）按 ref 现查焦点视口，
        # 不能等下一次重渲染才认得「已拆分」。
        ctx.split_editor_ref.current = True
        # 锚点必须在 append_and_activate 之前取——它会 bump session_right，而锚点
        # 要配的是"新右组会话"的编辑器。拆分关闭时 active_pane 恒为 0（对 pane 1
        # 调 set_active_pane 的路径全部带 split_editor 守卫），故这里就是左视口。
        anchor_line = _read_top_line(ctx.active_pane_ref.current)
        ts = ctx.tabs_ref.current
        gi = (ctx.active_index_right_ref if ctx.active_pane_ref.current == 1
              else ctx.active_index_left_ref).current
        src = ts[gi] if 0 <= gi < len(ts) else None
        if src is not None and src.get("type") != "diff" and src.get("document") is not None:
            ctx.append_and_activate({
                "document": src["document"],  # 共享同一对象 → 左右实时同步
                "file_path": src.get("file_path"),
                "dirty": bool(src.get("dirty")),
                "_last_known_mtime": src.get("_last_known_mtime"),
                "group": 1,
            })
        else:
            ctx.append_and_activate({
                "document": parser.parse_markdown(""),
                "file_path": None,
                "dirty": False,
                "group": 1,
            })
        _focus_pane(1)
        ctx.set_split_scroll(_anchor_pairs(anchor_line))

    def _split_off():
        """关闭拆分：右组空白丢弃、非空白合并回左组，焦点回左组。

        单编辑器同样会重建（控件树路径变化），故也继承左视口的浏览位置；
        左组激活标签对象不变（合并只改右组标签的 group 字段 / 丢弃右组
        空白），左编辑器 key 不变 → 光标不重置。
        """
        # 存活下来的是左组激活标签（右组标签只并入列表，不改左组激活），
        # 所以收起后单编辑器该停的位置＝左视口当前的浏览处。
        anchor_line = _read_top_line(0)
        old_tabs = list(ctx.tabs_ref.current)
        old_left = ctx.active_index_left_ref.current
        left_tab = old_tabs[old_left] if 0 <= old_left < len(old_tabs) else None
        new_tabs = []
        for t in old_tabs:
            if tab_group(t) != 1:
                new_tabs.append(t)
            elif not is_blank_untitled(t):
                new_tabs.append({**t, "group": 0})  # 保留用户数据，并入左组
            # 右组空白未命名标签：直接丢弃
        if not new_tabs:  # 防御：左组也为空（正常流程不可达）
            new_tabs = [{
                "document": parser.parse_markdown(""), "file_path": None,
                "dirty": False, "group": 0,
            }]
            left_tab = new_tabs[0]
        # 按对象身份重新定位左组激活（丢弃右组空白可能使索引漂移）
        new_left = 0
        if left_tab is not None:
            for j, t in enumerate(new_tabs):
                if t is left_tab:
                    new_left = j
                    break
        ctx.set_tabs(new_tabs)
        ctx.tabs_ref.current = new_tabs
        ctx.active_index_left_ref.current = new_left
        ctx.set_active_index_left(new_left)
        ctx.active_index_right_ref.current = 0
        ctx.set_active_index_right(0)
        ctx.set_split_editor(False)
        ctx.split_editor_ref.current = False
        _focus_pane(0)
        ctx.set_active_index(new_left)
        ctx.active_index_ref.current = new_left
        # 左组激活未变 → 不 bump session_left；右编辑器随拆分关闭卸载
        ctx.set_session(ctx.session + 1)
        # 单编辑器即将重建 → 把左视口的浏览位置交给它（否则收起拆分也会跳回首行）
        ctx.set_split_scroll(_anchor_pairs(anchor_line))

    def toggle_split_editor():
        r"""向右拆分编辑器（VSCode 风格 Ctrl+\）：切换左右独立标签组。"""
        # 对比标签下禁用拆分切换：两者互斥，避免对比标签内意外进入拆分
        if ctx.is_diff_tab_ref.current:
            return
        if ctx.split_editor:
            _split_off()
        else:
            _split_on()

    def _sync_active_index(pane: int):
        """让 active_index 跟上焦点侧组的激活标签（维护全局不变式）。

        焦点切到另一侧时，该组已有一个激活标签（active_index_left/right）；
        但 active_index 仍停在上一次激活的标签上。Ctrl+W / Ctrl+S / 关闭
        当前标签等以 active_index_ref 为「当前标签」的逻辑都会错位到旧侧，
        故焦点切换时同步过去（校验索引落在当前标签列表内，防异常状态）。
        """
        ts = ctx.tabs_ref.current
        gi = (ctx.active_index_right_ref if pane == 1
              else ctx.active_index_left_ref).current
        if not (0 <= gi < len(ts)):
            return
        if ctx.active_index_ref.current != gi:
            ctx.set_active_index(gi)
            ctx.active_index_ref.current = gi

    def set_active_pane(pane: int):
        """切换焦点视口（点击/光标聚焦触发）。同值不重渲染。

        同时把 active_index 同步为焦点侧组的激活标签——「聚焦/光标所在」
        才是主编辑器，关闭等逻辑必须作用于它而非上一次激活的标签。
        """
        if ctx.active_pane_ref.current != pane:
            _set_active_pane_state(pane)
            ctx.active_pane_ref.current = pane
            _sync_active_index(pane)

    def set_diff_active_pane(pane: int):
        """切换对比模式焦点视口（0=左, 1=右）。同值不重渲染。"""
        if ctx.diff_active_pane_ref.current != pane:
            _set_diff_pane_state(pane)
            ctx.diff_active_pane_ref.current = pane

    return {
        "toggle_split_editor": toggle_split_editor,
        "set_active_pane": set_active_pane,
        "set_diff_active_pane": set_diff_active_pane,
    }
