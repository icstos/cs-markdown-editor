"""底部状态栏：贯穿侧边栏 + 编辑区全宽。

从 main.py 的 _build_footer 抽出，封装为独立组件。显示侧边栏切换、脏标记、
文件名、光标行列、字数与字符数，以及自动保存 / 备份的轻量状态消息。

性能设计（组件内 state 隔离，仅本组件重渲染）：
- 光标位置 / 字数统计为 StatusBar 内部 use_state，由 App 经 status_ref 注入
  更新器 update_cursor / update_counts 调用 set_state。更新只触发 StatusBar
  本组件重渲染（~10 控件重建，微秒级），不波及 App / 编辑器，光标移动 / 打字
  不会重建编辑器控件树。
- 切标签 / 打开文件时 use_effect 按 document 身份重置 state，从新文档重算初值。
- 状态消息（"已打开 x.md" / "已保存" 等）走 ``StatusNotice``（``@ui.observable``
  小对象，与大纲的 OutlineFocus 同一模式）：App 只持有它、只写它的字段；
  本组件因把它当作 prop 而订阅它。推送 / 3 秒后自动清空都只重渲染本组件，
  不再触发 App 整树重渲染（打开文件要推两条消息，旧写法每次都是一次 App 渲染）。
- 其余低频控件（侧边栏切换、脏标记图标、文件名、换行/拆分/源码开关）随 props 声明式更新；
  其中源码开关状态由焦点编辑器经 status_ref.update_raw_mode 推送。

注：Flet 声明式模型渲染后控件被冻结（Frozen controls cannot be updated），
故不能再用 ref.value=…; ref.update() 命令式改属性，须走 set_state 触发重渲染。
"""

import asyncio
import contextlib
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass

import ui

import cs_text_editor.parser as parser
from cs_text_editor.models.document import BlockType, Document
from cs_text_editor.styles import FONT_MAIN, FONT_MONO, Radius, Spacing, get_colors, only_border

# 中英文词数统计正则：英文连续字母数字下划线算一词，中文每字算一词
_WORD_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")

# 状态消息类型 → 颜色映射
_STATUS_COLOR = {
    "info": None,    # 使用 c.muted
    "success": "#35C759",  # 绿色
    "warn": "#FF9F0A",     # 橙色
    "error": "#E5484D",    # 红色
}

# 状态消息显示时长（秒），超时后自动清空
_STATUS_TTL_SEC = 3.0

# 完整状态栏（文件名 + 状态消息 + Git 段 + 行列 + 换行/拆分/源码开关 + 四项计数）
# 内容总宽约 700px，窗口比它窄时会横向溢出。窗口宽度（逻辑像素）低于该阈值时
# 切换为精简版状态栏：只留编辑必需项，文件名省略号截断（状态消息临时顶替文件名）。
# 阈值取原最小窗口宽度 720：>=720 的窗口走完整版（与改版前行为一致）。
_STATUS_COMPACT_WIDTH = 720


def _is_compact_size(size) -> bool:
    """窗口尺寸 → 状态栏是否用精简版。

    宽/高为 0 或缺失（首帧前 / 无头测试）按「宽窗口」处理——宁可多显示几项，
    也不要在拿不到尺寸时误把功能藏起来。size_class 判定见 ui.use_page_size。
    """
    try:
        width = float(getattr(size, "width", 0) or 0)
    except (TypeError, ValueError):
        return False
    return 0 < width < _STATUS_COMPACT_WIDTH


def _file_name(path: str | None) -> str:
    return os.path.basename(path) if path else "未命名.md"


def _compute_counts(document: Document) -> tuple[int, int, int, int]:
    """从 document 计算 (word_count, char_count, para_count, reading_min)。

    供状态栏初值渲染与防抖异步任务复用。

    `para_count` 的单位随文档类型变：
    - Markdown：非空段落数 → 状态栏写「N 段」
    - 纯文本（整篇一个 CODE 行）：非空逻辑行数 → 状态栏写「N 行」。
      源码里数"段"没有意义，而按 `document.lines` 数出来恒为 0（整篇就一行），
      真机上一份 35 行的 .py 会显示"0 段"—— 读数本身是错的，不只是措辞问题。
    """
    md_text = parser.serialize(document)
    char_count = len(md_text)
    word_count = len(_WORD_RE.findall(md_text))
    if getattr(document, "plain", False):
        para_count = sum(1 for ln in md_text.split("\n") if ln.strip())
    else:
        para_count = sum(
            1 for ln in document.lines
            if ln.block_type == BlockType.PARAGRAPH and (ln.raw or "").strip()
        )
    reading_min = max(1, round(word_count / 300)) if word_count > 0 else 0
    return word_count, char_count, para_count, reading_min


log = logging.getLogger(__name__)


@ui.observable
@dataclass
class StatusNotice:
    """状态栏轻量消息的载体（单写者 App，单订阅者 StatusBar）。

    为什么不用 App state：状态消息每次推送（打开文件会推「正在打开」+「已打开」
    两条；3 秒后还要清空）都会重渲染它的持有者。放在 App state 里，每条消息
    都是一次 App 整树重渲染（含编辑器控件树 diff，300 行文档实测 10~25ms）——
    而变化的只是状态栏里那一个小文案。做成 observable 小对象后，只有把它当
    prop 传入的 StatusBar 订阅它：推送、自动清空都只重渲染状态栏。

    ``seq`` 每变更一次 +1：同一文案再次推送（连按两次保存）也能重启 3 秒倒计时；
    计时器睡醒时拿自己那份 seq 与当前值比对，过期计时器不会清掉后来的新消息。
    """

    text: str = ""
    kind: str = "info"
    seq: int = 0

    def show(self, text: str, kind: str = "info") -> None:
        """推送一条消息（同文案再次推送也算新消息：重启倒计时）。"""
        self.kind = kind
        self.text = text
        self.seq += 1

    def clear(self, seq: int | None = None) -> None:
        """清空消息。给``seq``时仅当仍是那一条才清（供倒计时器调用）。"""
        if seq is not None and seq != self.seq:
            return
        if not self.text:
            return
        self.text = ""
        self.kind = "info"
        self.seq += 1


@ui.component
def StatusBar(
    document: Document,
    file_path: str | None,
    dirty: bool,
    sidebar_open: bool,
    theme_mode: ui.ThemeMode,
    on_toggle_sidebar: Callable[[], None],
    display_name: str | None = None,
    word_wrap: bool = True,
    on_toggle_word_wrap: Callable[[], None] | None = None,
    split_editor: bool = False,
    on_toggle_split_editor: Callable[[], None] | None = None,
    on_toggle_raw: Callable[[], None] | None = None,
    outline_open: bool = True,
    on_toggle_outline: Callable[[], None] | None = None,
    status_ref: ui.Ref | None = None,
    notice: StatusNotice | None = None,
    # ---- Git 段（分支名 / 领先落后 / 待提交计数，对标 VSCode 状态栏）----
    git_branch: str | None = None,
    git_detached: bool = False,
    git_ahead: int = 0,
    git_behind: int = 0,
    git_pending: int = 0,
    git_op: str | None = None,
    on_click_branch: Callable[[], None] | None = None,
    on_click_git: Callable[[], None] | None = None,
):
    """底部状态栏。

    光标位置 / 字数统计 / 源码开关为本组件内部 use_state：App 经 status_ref 注入的
    更新器 update_cursor / update_counts / update_raw_mode 调用 set_state，仅触发
    本组件重渲染，不波及 App / 编辑器（避免光标移动触发编辑器控件树重建）。切标签时
    use_effect 按 document 身份重置，从新文档重算初值。

    notice：状态消息载体（StatusNotice，observable；App 经 set_status_message 写它）。
    kind ∈ info/success/warn/error，影响颜色。本组件读它的 text/kind/seq，因此自动
    订阅它：推送 / 显示 _STATUS_TTL_SEC 秒后的自动清空都只重渲染状态栏，不波及 App。

    Git 段（左簇，紧跟状态消息）：``⎇ main ↑2 ↓1 ●3``——分支名点击唤起分支面板；
    待提交计数点击展开 Git 面板；进行中的合并/变基以警示色显示操作名。
    """
    c = get_colors(theme_mode)
    # 窄窗口精简版开关：use_page_size 只在布尔结果变化（跨阈值）时触发本组件重绘，
    # 拖动窗口经过阈值不逐像素重绘。必须无条件调用（hook 顺序不能变）。
    compact = bool(ui.use_page_size(_is_compact_size))

    # 高频更新状态（仅本组件重渲染）：cursor_pos=(row,col)；counts 由后台线程
    # 计算后经 set_counts 送达（初始为 None → 渲染占位符，避免渲染线程做 O(全文)）。
    cursor_pos, set_cursor_pos = ui.use_state((1, 1))
    counts, set_counts = ui.use_state(None)
    # 源码模式开关状态：由焦点编辑器经 status_ref.update_raw_mode 推送
    raw_mode, set_raw_mode_state = ui.use_state(False)
    count_token_ref = ui.use_ref(0)

    # document 变化（切标签 / 打开文件）时重置高频状态，并把新文档的初值
    # 计算丢到后台线程。原实现在 Render 里同步调 _compute_counts（serialize +
    # 全文正则）：20k 行 52ms / 60k 行 158ms，打开/切换大文档时直接卡住事件循环
    # （用户体感：切文件「异常卡顿」）。token 防竞态：旧文档算完时若已切走则丢弃。
    def _reset_on_doc_change():
        set_cursor_pos((1, 1))
        set_counts(None)
        count_token_ref.current += 1
        my_token = count_token_ref.current
        page = ui.context.page
        if page is None:
            return

        async def _compute_initial_counts():
            try:
                result = await asyncio.to_thread(_compute_counts, document)
            except Exception:
                log.warning("字数统计初值计算失败（状态栏保持占位）", exc_info=True)
                return
            if count_token_ref.current != my_token:
                return
            # session 销毁防御（同 _update_counts）：卸载后丢弃结果
            with contextlib.suppress(RuntimeError):
                set_counts(result)

        try:
            page.run_task(_compute_initial_counts)
        except Exception:
            log.debug("字数统计初值任务未能提交（页面可能已销毁）", exc_info=True)

    ui.use_effect(_reset_on_doc_change, [id(document)])

    # 状态消息自动清空计时器：notice.seq 变化时启动 _STATUS_TTL_SEC 秒倒计时，
    # 睡醒后按自己那份 seq 清空（过期计时器不会清掉后来推送的新消息）。
    notice_text = notice.text if notice is not None else ""
    notice_kind = notice.kind if notice is not None else "info"
    notice_seq = notice.seq if notice is not None else 0

    def _auto_clear_status():
        if not notice_text or notice is None:
            return
        page = ui.context.page
        if page is None:
            return

        async def _delayed_clear():
            try:
                await asyncio.sleep(_STATUS_TTL_SEC)
                notice.clear(seq=notice_seq)
            except Exception:
                # 睡醒时页面可能已销毁（标签关闭 / 退出），状态清空失败无意义
                log.debug("状态消息自动清理失败（页面可能已销毁）", exc_info=True)

        try:
            page.run_task(_delayed_clear)
        except Exception:
            log.debug("状态自动清理任务未能提交", exc_info=True)

    # 依赖 seq（每次推送 +1）：同文案再次推送也重启计时，文案不变时不重启
    ui.use_effect(_auto_clear_status, [notice_seq])

    # 字数统计：后台线程尚未送达时显示占位符（不做同步全文扫描）
    if counts is None:
        word_count = char_count = para_count = reading_min = None
    else:
        word_count, char_count, para_count, reading_min = counts

    row, col = cursor_pos
    # .lnk 快捷方式打开时显示链接文件名（file_path 为目标路径）
    fname = display_name or _file_name(file_path)
    # 计数第三段的单位：Markdown 数「段」，源码视图数「行」（见 _compute_counts）
    count_unit = "行" if getattr(document, "plain", False) else "段"

    # ============ 更新器注册 ============
    # 注册进 status_ref.current 供 App 调用：update_cursor / update_counts /
    # update_raw_mode。更新器调 set_state（仅本组件重渲染）；前两者 async 以满足
    # App 侧 await 契约，update_raw_mode 同步（编辑器 effect 直接调用）。
    # render 期写入保证 status_ref 始终最新（同 tabs_ref.current = tabs 模式）。
    #
    # session 销毁防御：标签关闭 / 应用退出后，防抖中的 _do_count 协程（0.3s 后
    # 醒来）仍可能调用 update_counts/update_cursor，此时 set_state →
    # _schedule_update → page.session.schedule_update 抛 RuntimeError("destroyed
    # session")。组件卸载后的状态更新本就无意义，静默丢弃即可（与 _run_task_safe
    # 在调度前检查 session 的防御互补：这里覆盖协程执行中 session 销毁的窗口）。
    if status_ref is not None:
        async def _update_cursor(r: int, cc: int):
            with contextlib.suppress(RuntimeError):
                set_cursor_pos((r, cc))

        async def _update_counts(w: int, ch: int, pa: int, rm: int):
            with contextlib.suppress(RuntimeError):
                set_counts((w, ch, pa, rm))

        def _update_raw_mode(enabled: bool):
            with contextlib.suppress(RuntimeError):
                set_raw_mode_state(bool(enabled))

        status_ref.current = _StatusBarUpdaters(
            _update_cursor, _update_counts, _update_raw_mode
        )

    # 状态消息控件：仅消息非空时显示
    status_msg_text = notice_text
    status_msg_color = c.muted
    if status_msg_text:
        status_msg_color = _STATUS_COLOR.get(notice_kind) or c.muted

    status_widget = (
        ui.Container(
            content=ui.Text(
                value=status_msg_text,
                size=11,
                color=status_msg_color,
                font_family=FONT_MAIN,
                max_lines=1,
                overflow=ui.TextOverflow.ELLIPSIS,
            ),
            padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=Spacing.XS),
            border_radius=ui.BorderRadius.all(4),
            bgcolor=ui.Colors.with_opacity(0.06, status_msg_color),
            visible=bool(status_msg_text),
        )
        if status_msg_text
        else ui.Container(width=0, height=0)
    )

    def _compact_icon_btn(icon: str, tooltip: str, on_click, color: str) -> ui.Control:
        """紧凑图标按钮：固定 22px 触控区，替代 IconButton（默认 48px 最小尺寸
        会把状态栏撑高到 ~46px）。ink 水波反馈 + tooltip，桌面状态栏直觉。"""
        return ui.Container(
            width=22,
            height=22,
            border_radius=Radius.SM,
            alignment=ui.Alignment.CENTER,
            ink=True,
            tooltip=tooltip,
            on_click=lambda e: on_click() if on_click else None,
            content=ui.Icon(icon, size=14, color=color),
        )

    def _chip(
        content: ui.Control,
        tooltip: str,
        on_click: Callable[[], None] | None = None,
    ) -> ui.Control:
        """状态栏可点击小片（分支名 / 计数）：统一样式，避免各段各写一遍内边距。"""
        return ui.Container(
            content=content,
            tooltip=tooltip,
            ink=on_click is not None,
            on_click=(lambda e: on_click()) if on_click else None,
            padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=Spacing.XS),
            border_radius=ui.BorderRadius.all(4),
        )

    def _toggle_chip(
        label: str,
        active: bool,
        tooltip: str,
        on_click: Callable[[], None] | None,
    ) -> ui.Control:
        """右侧紧凑开关片（换行 / 拆分 / 源码）：统一字号、高亮与内边距。"""
        return ui.Container(
            content=ui.Text(
                value=label,
                size=11,
                color=c.link if active else c.muted,
                font_family=FONT_MAIN,
            ),
            on_click=(lambda e: on_click()) if on_click else None,
            ink=True,
            tooltip=tooltip,
            # 与相邻功能保持紧凑间距：左右内边距压到 XS（2px）
            padding=ui.Padding.symmetric(horizontal=Spacing.XS, vertical=Spacing.XS),
            border_radius=ui.BorderRadius.all(4),
        )

    # ============ Git 段 ============
    # 分支名（分离 HEAD 时提示）+ 领先/落后 + 待提交计数 + 进行中操作警示
    git_controls: list[ui.Control] = []
    if git_branch is not None or git_detached:
        branch_label = git_branch or "分离 HEAD"
        badge_children: list[ui.Control] = [
            ui.Icon(ui.Icons.ACCOUNT_TREE, size=12, color=c.muted),
            ui.Text(
                branch_label,
                size=11,
                color=c.muted,
                font_family=FONT_MAIN,
                max_lines=1,
                overflow=ui.TextOverflow.ELLIPSIS,
            ),
        ]
        counts_hint: list[str] = []
        if git_ahead:
            counts_hint.append(f"待推送 {git_ahead}")
            badge_children.append(
                ui.Text(f"↑{git_ahead}", size=11, color="#1A7F37", font_family=FONT_MONO)
            )
        if git_behind:
            counts_hint.append(f"待拉取 {git_behind}")
            badge_children.append(
                ui.Text(f"↓{git_behind}", size=11, color="#CF222E", font_family=FONT_MONO)
            )
        if git_pending:
            counts_hint.append(f"待提交 {git_pending}")
        tip = "切换分支 / 新建分支"
        if counts_hint:
            tip = f"{tip}\n" + " · ".join(counts_hint)
        git_controls.append(
            _chip(
                ui.Row(controls=badge_children, spacing=Spacing.XS, tight=True,
                       vertical_alignment=ui.CrossAxisAlignment.CENTER),
                tip,
                on_click_branch,
            )
        )
    if git_pending:
        git_controls.append(
            _chip(
                ui.Row(
                    controls=[
                        ui.Icon(ui.Icons.EDIT_NOTE, size=12, color="#B54708"),
                        ui.Text(str(git_pending), size=11, color="#B54708",
                                font_family=FONT_MONO),
                    ],
                    spacing=Spacing.XS,
                    tight=True,
                ),
                f"{git_pending} 项待提交更改（点击打开源代码管理面板）",
                on_click_git,
            )
        )
    if git_op:
        git_controls.append(
            _chip(
                ui.Row(
                    controls=[
                        ui.Icon(ui.Icons.WARNING_AMBER_ROUNDED, size=12, color="#FF9F0A"),
                        ui.Text(f"{git_op}中", size=11, color="#FF9F0A",
                                font_family=FONT_MAIN),
                    ],
                    spacing=Spacing.XS,
                    tight=True,
                ),
                "存在未完成的 Git 操作（合并/变基），请解决冲突或中止",
                on_click_git,
            )
        )
    git_widget: ui.Control = (
        ui.Row(
            controls=[ui.Container(width=Spacing.LG), *git_controls],
            spacing=0,
            tight=True,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        )
        if git_controls
        else ui.Container(width=0, height=0)
    )

    # ============ 窄窗口精简版 ============
    # 半屏等窄窗口下完整版会横向溢出：只保留侧边栏开关、脏标记、文件名（占满
    # 剩余宽度、省略号截断；有状态消息时临时顶替文件名显示，3 秒后恢复）、
    # 行列位置与大纲开关。换行/拆分/源码开关与计数仍可从菜单、快捷键查看。
    if compact:
        label = status_msg_text or fname
        label_color = status_msg_color if status_msg_text else c.muted
        return ui.Container(
            bgcolor=ui.Colors.with_opacity(0.03, c.text),
            border=only_border(top=ui.BorderSide(1, c.border)),
            padding=ui.Padding.symmetric(horizontal=Spacing.LG, vertical=Spacing.XS),
            content=ui.Row(
                controls=[
                    _compact_icon_btn(
                        ui.Icons.VIEW_SIDEBAR if not sidebar_open else ui.Icons.MENU_OPEN,
                        "切换侧边栏",
                        on_toggle_sidebar,
                        c.link if sidebar_open else c.muted,
                    ),
                    ui.Icon(
                        icon=ui.Icons.CIRCLE,
                        size=8,
                        color="#FF9F0A" if document.dirty else "#35C759",
                    ),
                    ui.Text(
                        value=label,
                        size=11,
                        color=label_color,
                        font_family=FONT_MAIN,
                        max_lines=1,
                        overflow=ui.TextOverflow.ELLIPSIS,
                        expand=True,
                    ),
                    ui.Text(
                        value=f"行 {row}  列 {col}",
                        size=11,
                        color=c.muted,
                        font_family=FONT_MAIN,
                    ),
                    _compact_icon_btn(
                        ui.Icons.FORMAT_LIST_BULLETED,
                        "切换大纲",
                        on_toggle_outline,
                        c.link if outline_open else c.muted,
                    ),
                ],
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
                spacing=Spacing.SM,
            ),
        )

    return ui.Container(
        bgcolor=ui.Colors.with_opacity(0.03, c.text),
        border=only_border(top=ui.BorderSide(1, c.border)),
        # 紧凑高度：垂直内边距压到最小，文字/图标缩小，保持界面紧凑
        padding=ui.Padding.symmetric(horizontal=Spacing.XL, vertical=Spacing.XS),
        content=ui.Row(
            controls=[
                _compact_icon_btn(
                    ui.Icons.VIEW_SIDEBAR if not sidebar_open else ui.Icons.MENU_OPEN,
                    "切换侧边栏",
                    on_toggle_sidebar,
                    c.link if sidebar_open else c.muted,
                ),
                ui.Icon(
                    icon=ui.Icons.CIRCLE,
                    size=8,
                    color="#FF9F0A" if document.dirty else "#35C759",
                ),
                ui.Text(
                    value=fname,
                    size=11,
                    color=c.muted,
                    font_family=FONT_MAIN,
                    max_lines=1,
                    overflow=ui.TextOverflow.ELLIPSIS,
                ),
                ui.Container(width=Spacing.LG),
                status_widget,
                git_widget,
                ui.Container(expand=True),
                # 右侧功能区：整体收紧为一簇（容器内 spacing=SM，去掉原本各处 8px
                # 的独立占位条），保持状态栏紧凑
                ui.Row(
                    controls=[
                        ui.Text(
                            value=f"行 {row}  列 {col}",
                            size=11,
                            color=c.muted,
                            font_family=FONT_MAIN,
                        ),
                        _toggle_chip(
                            "换行: 开" if word_wrap else "换行: 关",
                            word_wrap,
                            "自动换行 (Alt+Z)",
                            on_toggle_word_wrap,
                        ),
                        _toggle_chip(
                            "拆分: 开" if split_editor else "拆分: 关",
                            split_editor,
                            "向右拆分编辑器 (Ctrl+\\)",
                            on_toggle_split_editor,
                        ),
                        _toggle_chip(
                            "源码: 开" if raw_mode else "源码: 关",
                            raw_mode,
                            "切换源码模式 (Ctrl+/)",
                            on_toggle_raw,
                        ),
                        ui.Text(
                            value=f"{para_count} {count_unit}" if para_count is not None
                            else f"— {count_unit}",
                            size=11,
                            color=c.muted,
                            font_family=FONT_MAIN,
                        ),
                        ui.Text(
                            value=f"{word_count} 词" if word_count is not None else "— 词",
                            size=11,
                            color=c.muted,
                            font_family=FONT_MAIN,
                        ),
                        ui.Text(
                            value=f"{char_count} 字符" if char_count is not None else "— 字符",
                            size=11,
                            color=c.muted,
                            font_family=FONT_MAIN,
                        ),
                        ui.Text(
                            value=(
                                "阅读 — min" if reading_min is None
                                else f"阅读 {reading_min} min" if reading_min > 0
                                else "阅读 0 min"
                            ),
                            size=11,
                            color=c.muted,
                            font_family=FONT_MAIN,
                        ),
                        # 大纲开合入口（最右侧，与左侧「切换侧边栏」对称）：
                        # 参考侧边栏切换的交互直觉，收起/展开第四列大纲
                        _compact_icon_btn(
                            ui.Icons.FORMAT_LIST_BULLETED,
                            "切换大纲",
                            on_toggle_outline,
                            c.link if outline_open else c.muted,
                        ),
                    ],
                    spacing=Spacing.SM,
                    tight=True,
                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                ),
            ],
            vertical_alignment=ui.CrossAxisAlignment.CENTER, spacing=10,
        ),
    )


class _StatusBarUpdaters:
    """状态栏更新器容器，写入 status_ref.current 供 App 调用。

    update_cursor(row, col) / update_counts(word, char, para, reading) 均为
    async：调 set_state 触发仅本组件重渲染（不波及 App / 编辑器）。async 以
    满足 App 侧 await 契约。
    update_raw_mode(enabled)：同步（编辑器 raw 模式上报 effect 直接调用）。
    """

    __slots__ = ("update_counts", "update_cursor", "update_raw_mode")

    def __init__(self, update_cursor, update_counts, update_raw_mode):
        self.update_cursor = update_cursor
        self.update_counts = update_counts
        self.update_raw_mode = update_raw_mode
