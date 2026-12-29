"""键盘事件分发器：替代 main.py 的 on_key 闭包。

把 main.py 中 ~240 行的 _do_copy / _do_cut / _do_paste_check / _combo / _matches
/ on_key 整块抽成 KeyDispatcher 类。main.py 持有实例并绑定到 page.on_keyboard_event。

设计要点：
- 持有 actions_ref 引用（App 传 ``ActiveActionsRef(get_active_nav)``，每次按键
  现查焦点视口：对比标签 > 拆分左右 > 单编辑器）。编辑器每次渲染写入最新
  EditorActions，dispatcher 读 actions_ref.current 即最新值，无需 on_key_ref 中转层。
- actions.cursor_ref.current.base / .extent / .draft_len 实时读取光标位置
  （这些值在 on_selection_change 中直接修改，非 set_state 触发，不能用渲染期快照）。
- _combo 为模块级函数；matches 复用 services.shortcuts.matches。

焦点域路由（「焦点在哪，键位就作用在哪」，具名域定义见 views.native_scope）：
- 编辑区（光标 TextField / 源码框 / 代码块 / 公式 / 表格）→ 文档编辑、选区、
  导航、剪贴板快捷键全部生效；
- 文档内搜索 / 替换浮层（doc_search / doc_replace）→ Enter / Shift+Enter 跳匹配、
  Esc 关闭浮层，其余交输入框自身 + 窗口级快捷键；
- 侧边栏全局搜索 / 替换框（global_search / global_replace）→ Enter / Shift+Enter
  跳匹配、Esc 把焦点交还编辑器；
- 其余外部原生输入框（文件对话框、Git 提交框、文件树重命名 / 过滤框）→ 只放行
  不触碰文档的窗口级快捷键（Ctrl+S / Ctrl+Tab / Ctrl+F 等），其余交输入框；
- 拆分 / 对比：每次按键经 ActiveActionsRef 现查焦点视口，焦点刚切到另一侧、
  App 还没重渲染时键盘也已跟着走。

依赖项：
- models.BlockType（块类型判断）
- core.actions.EditorActions（编辑器动作集合类型注解）
- services.shortcuts.ShortcutManager / matches（快捷键匹配）
- views.native_scope（焦点域名 / 具名域判定）
"""

import asyncio
import contextlib
import logging
import sys
from collections.abc import Callable
from datetime import datetime

import ui

from cs_text_editor.core.actions import EditorActions
from cs_text_editor.models.document import BlockType
from cs_text_editor.services.clipboard import read_smart_paste_text
from cs_text_editor.services.shortcuts import ShortcutManager, matches, normalize
from cs_text_editor.views._combo import combo as key_combo
from cs_text_editor.views._combo import extract_printable_char
from cs_text_editor.views.native_scope import (
    DOC_SEARCH_DOMAINS,
    DOMAIN_FILE_RENAME,
    DOMAIN_GIT_COMMIT,
    GLOBAL_SEARCH_DOMAINS,
    focused_domain,
)

log = logging.getLogger(__name__)

# 上/下键长按重复的「物理键是否还按着」查询（Windows GetAsyncKeyState）。
# 为什么需要它：KeyUp 靠编辑器 KeyboardListener 送达，而光标每次上/下移动都会
# 重建透明 TextField（行身份/seq 进 key），重建→重新聚焦的窗口期里 Flutter 没有
# 焦点承载者，落进窗口的 KeyUp 会丢（拆分编辑器必现；单编辑器视速度偶发）。
# 丢了 KeyUp 的重复任务会一直把光标往上/下推直到文档边界，即「连按两下上键光标
# 持续往上走」。这里加一道物理键查询：键一松开就停，不依赖 KeyUp 是否送达。
_IS_WIN = sys.platform == "win32"
_VK_ARROW = {"arrowup": 0x26, "arrowdown": 0x28}


def _arrow_key_still_down(norm: str) -> bool | None:
    """物理上/下方向键是否仍被按着。非 Windows / 查询失败返回 None（未知）。"""
    if not _IS_WIN:
        return None
    vk = _VK_ARROW.get(norm)
    if vk is None:
        return None
    try:
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return None


# 不应触发"打字替换 outward 选区"的按键（修饰/导航/功能键等）


# 全局窗口级动作表：(ShortcutManager 动作 id, 默认键, 调用方式)
#   "cb"   —— app 回调为同步函数，直接调用
#   "task" —— app 回调为协程函数，交给 page.run_task 调度
#   "raw"  —— 作用于编辑器自身（Ctrl+/ 切换原文模式），回调名为 None
#
# 两条路径共用本表，避免「同一动作在正常输入域与外部输入域行为不一致」：
# - `_handle_global_shortcuts`：焦点在编辑器内时执行全部项
# - `_handle_foreign_only`：焦点在搜索框/对话框等原生输入框时只执行本表
#   （其余按键交原生输入框，见 tests/test_key_bindings.py）
# 新增全局动作只需在这里加一行；漏加会让该键在某一焦点域静默失效。
#
# 表内「默认键」只是兜底：实际匹配用 `_global_targets()` 取**浏览层 ∪ 编辑层 ∪ 默认**，
# 这样设置面板里对两层分别改键位都能生效（见 `_global_targets` 说明）。
_GLOBAL_ACTIONS: tuple[tuple[str, str, str], ...] = (
    ("close_tab", "ctrl+w", "cb"),
    ("reopen_closed_tab", "ctrl+shift+t", "cb"),
    ("next_tab", "ctrl+tab", "cb"),
    ("prev_tab", "ctrl+shift+tab", "cb"),
    ("open", "ctrl+o", "task"),
    ("open_folder", "ctrl+shift+o", "task"),
    ("save", "ctrl+s", "task"),
    ("save_as", "ctrl+shift+s", "task"),
    ("new", "ctrl+n", "cb"),
    # 侧边栏文件 / 文件夹焦点行原位重命名（VSCode 风格 F2）
    ("rename", "f2", "cb"),
    ("open_settings", "ctrl+comma", "cb"),
    ("toggle_word_wrap", "alt+z", "cb"),
    ("zoom_in", "ctrl+shift+=", "cb"),
    ("zoom_out", "ctrl+shift+-", "cb"),
    ("zoom_reset", "ctrl+shift+0", "cb"),
    ("toggle_split_editor", "ctrl+\\", "cb"),
    ("toggle_sidebar", "ctrl+shift+b", "cb"),
    ("toggle_theme", "alt+t", "cb"),
    ("focus_mode", "ctrl+shift+k", "cb"),
    ("toggle_raw", "ctrl+/", "raw"),
    ("focus_search", "ctrl+f", "cb"),
    ("doc_replace", "ctrl+h", "cb"),
    ("toggle_replace_bar", "ctrl+shift+h", "cb"),
    ("replace_current", "alt+enter", "cb"),
    ("replace_all", "ctrl+alt+enter", "cb"),
    # 源代码管理面板（VSCode workbench.view.scm 的 Ctrl+Shift+G）
    ("git_panel", "ctrl+shift+g", "cb"),
)


class ActiveActionsRef:
    """动态解析「当前焦点视口」EditorActions 的 ref 代理。

    拆分 / 对比模式下，键盘事件必须作用于焦点视口。旧实现由 App 在渲染期
    按 state 快照选好 ``nav_ref`` / ``nav_ref_split`` 再构造 KeyDispatcher，
    焦点切换（点击另一侧 / 代码块聚焦 / 标签切换）到下一次重渲染之间键盘
    仍落到旧视口。改为每次读取时经 App 的 ``get_active_nav()`` 现查，
    焦点在哪一侧键盘就作用在哪一侧（与跳转 / 状态栏同一口径）。
    """

    __slots__ = ("_resolver",)

    def __init__(self, resolver: Callable):
        self._resolver = resolver

    @property
    def current(self):
        nav = self._resolver()
        return nav.current if nav is not None else None


class KeyDispatcher:
    """键盘事件分发器：浏览态 / 编辑态两层快捷键 + 编辑态光标导航。

    main.py 每次渲染重建实例（ShortcutManager 是无状态读取器，重建无副作用）。
    page.on_keyboard_event = dispatcher.handle 直接绑定，无需 on_key_ref 中转。
    """

    # 原生编辑控件聚焦时需放行的纯导航键（无修饰键）
    _NATIVE_NAV_KEYS = frozenset(
        {
            "backspace",
            "delete",
            "enter",
            "tab",
            "home",
            "end",
            "pageup",
            "pagedown",
            "arrowleft",
            "arrowright",
            "arrowup",
            "arrowdown",
        }
    )
    # 原生编辑控件聚焦时需放行的剪贴板组合键
    _NATIVE_CLIPBOARD_COMBO = frozenset({"ctrl+c", "ctrl+x", "ctrl+v", "ctrl+a"})

    def __init__(
        self,
        shortcut_mgr: ShortcutManager,
        actions_ref: ui.Ref,  # ft.Ref[EditorActions | None]
        clipboard_ref: ui.Ref,
        page_ref: ui.Ref,
        paste_old_draft: ui.Ref,
        app_callbacks: dict[str, Callable[[], None]],
        # 期望键：save / new / open / toggle_sidebar / toggle_theme / open_settings
        capturing: tuple[str | None, str | None] = (None, None),
        on_capture: Callable[[str, str, str], None] | None = None,
        on_cancel_capture: Callable[[], None] | None = None,
        arrow_repeat_ref: ui.Ref | None = None,
        # 非编辑器原生输入框（侧边栏搜索/替换/过滤、文件对话框输入等）焦点域 ref。
        # current 非 None（token）表示键盘焦点在外部输入框：文档编辑/选区/导航/
        # 剪贴板快捷键一律不消费（交原生输入框），仅放行全局窗口级快捷键。
        native_input_ref: ui.Ref | None = None,
        # 文档内搜索浮层打开标志 ref（current=True 时由浮层输入框消费 Enter /
        # Shift+Enter / Esc，见 handle() 顶部浮层分支）
        doc_search_open_ref: ui.Ref | None = None,
    ):
        self._shortcut_mgr = shortcut_mgr
        self._actions_ref = actions_ref
        self._clipboard_ref = clipboard_ref
        self._page_ref = page_ref
        self._paste_old_draft = paste_old_draft
        self._app_callbacks = app_callbacks
        # 捕获模式：(layer, action_id) | (None, None)。非空时 handle 顶部拦截，
        # 把下一个组合键经 on_capture 写入配置并退出捕获，不走常规分发。
        self._capturing = capturing
        self._on_capture = on_capture
        self._on_cancel_capture = on_cancel_capture
        self._arrow_repeat_ref = arrow_repeat_ref
        self._native_input_ref = native_input_ref
        self._doc_search_open_ref = doc_search_open_ref
        # 全局动作目标缓存：快捷键表在 dispatcher 生命周期内不变（App 每次渲染
        # 重建 dispatcher），按 (name, default) 缓存归一化键位集合，避免每键
        # 重复复制 settings dict / normalize。
        self._global_targets_cache: dict[tuple[str, str], set[str]] = {}
        self._global_targets_cache_mgr = None

    # ---- 上/下键长按自驱动重复 ----
    _REPEAT_DELAY = 0.35
    _REPEAT_INTERVAL = 0.04

    def _start_arrow_repeat(self, norm: str) -> None:
        """上/下键 KeyDown 启动自驱动重复定时器。

        Flet 客户端 TextField 的 ignore_up_down_keys 对上/下键返回
        KeyEventResult.handled，Flutter 焦点链分发是叶子优先（leaf→root），
        TextField 先吞掉上/下键 → 编辑器 KeyboardListener 永远收不到上/下键事件。
        因此上/下键重复必须由页面级 KeyDispatcher 驱动（HardwareKeyboard 全局
        处理器，在焦点分发之前调用，能看到所有 KeyDown）。KeyUp 不被
        ignore_up_down_keys 拦截，仍通过 KeyboardListener 到达编辑器 _on_key_up。
        """
        if self._arrow_repeat_ref is None:
            return
        if norm not in ("arrowup", "arrowdown"):
            return
        if self._arrow_repeat_ref.current is not None:
            return
        actions = self._actions_ref.current
        if actions is None or getattr(actions, "cursor_li", None) is None:
            return
        if self._native_field_focused(actions):
            return

        async def _loop():
            stall = 0
            prev_pos: tuple | None = None
            # 只认「自己这一次」的重复任务：
            # KeyUp 把 ref 清空后，老任务在下一次醒来时必须退出；否则连按两下
            # 上键（第二次 KeyDown 落在第一次的延迟睡眠结束前）时，老任务醒来
            # 会看到 ref 已被新任务占用（非 None）→ 误以为按键仍按住，于是
            # 自己复活并继续把光标往上推（“连按两下上键光标持续往上走”的根因）。
            try:
                await asyncio.sleep(self._REPEAT_DELAY)
                while (
                    self._arrow_repeat_ref is not None
                    and self._arrow_repeat_ref.current is asyncio.current_task()
                ):
                    # 键已松开（物理查询）→ 立刻停：KeyUp 可能在 TextField 重建的
                    # 焦点空档里丢了，不能只靠它来叫停。
                    if _arrow_key_still_down(norm) is False:
                        break
                    actions = self._actions_ref.current
                    if actions is None or getattr(actions, "cursor_li", None) is None:
                        break
                    cs = actions.cursor_ref.current if actions.cursor_ref else None
                    cur = (actions.cursor_li, cs.base if cs is not None else None)
                    if prev_pos is not None and cur == prev_pos:
                        stall += 1
                        if stall >= 3:
                            break
                    else:
                        stall = 0
                    prev_pos = cur
                    shift = (
                        bool(actions.shift_pressed_ref.current)
                        if actions.shift_pressed_ref
                        else False
                    )
                    if shift:
                        handler = {
                            "arrowup": getattr(actions, "extend_outward_up", None),
                            "arrowdown": getattr(actions, "extend_outward_down", None),
                        }[norm]
                        if handler is not None:
                            handler()
                    else:
                        {"arrowup": actions.move_up, "arrowdown": actions.move_down}[norm]()
                    await asyncio.sleep(self._REPEAT_INTERVAL)
            finally:
                # 只清自己的槽：已被 KeyUp 清掉、或已被新任务接管的 ref 不能动
                # （否则会误杀掉用户刚发起的新一次长按重复）。
                if (
                    self._arrow_repeat_ref is not None
                    and self._arrow_repeat_ref.current is asyncio.current_task()
                ):
                    self._arrow_repeat_ref.current = None

        # 任务引用存入共享 ref（防 GC + 供 while 条件检查运行状态）
        self._arrow_repeat_ref.current = asyncio.create_task(_loop())

    def _stop_arrow_repeat(self) -> None:
        if self._arrow_repeat_ref is not None:
            task = self._arrow_repeat_ref.current
            self._arrow_repeat_ref.current = None
            # 一并取消任务（不依赖它下一次醒来后发现自己身份不符再退出）
            if isinstance(task, asyncio.Task) and not task.done():
                task.cancel()

    # ---- 共享工具 ----
    @staticmethod
    def _native_field_focused(actions: EditorActions | None) -> bool:
        """代码块编辑框 / 表格 TableView / 公式 TextField 的原生编辑控件是否聚焦。

        聚焦时文本编辑键与剪贴板组合交由原生控件处理，跳过全局导航/选区/剪贴板逻辑。
        """
        if actions is None:
            return False
        code_ref = getattr(actions, "code_focus_ref", None)
        if code_ref is not None and code_ref.current is not None:
            return True
        table_ref = getattr(actions, "table_focus_ref", None)
        if table_ref is not None and table_ref.current is not None:
            return True
        math_ref = getattr(actions, "math_focus_ref", None)
        return bool(math_ref is not None and math_ref.current is not None)

    def _foreign_input_focused(self) -> bool:
        """非编辑器原生输入框（侧边栏搜索/替换/过滤、文件对话框输入等）是否聚焦。

        由各输入框 on_focus/on_blur 经 views.native_scope.native_focus_hooks 写入
        native_input_ref（current=token 即聚焦）。聚焦时按键应作用在输入框自身
        （Ctrl+A 全选输入框文本等），不得再波及编辑器文档/光标/选区。
        """
        ref = self._native_input_ref
        return ref is not None and ref.current is not None

    @staticmethod
    def _begin_paste(actions: EditorActions | None) -> None:
        """Ctrl+V / Ctrl+Shift+V 粘贴前设置进行中标志，拦截原生 TextField 单行粘贴 on_change 干扰。

        单行 TextField（multiline=False）会把多行文本的 \\n 移除拼接成一行触发
        on_change → handle_char_input，与 _do_paste_check 的 handle_paste 形成
        重复插入 + 行拼接 Bug。此处置 paste_in_progress=True，handle_char_input
        入口检测到 True 则跳过，由 _do_paste_check 统一走 handle_paste 处理。

        Ctrl+Shift+V 在 Windows/Linux 上可能被 Flutter TextField 拦截为"粘贴并
        匹配样式"（粘贴纯文本），同样会触发 on_change 干扰，故一并设置。
        浏览态（cursor_li is None）原生 TextField 未聚焦也不会触发 on_change，
        但为防御性仍设置（开销可忽略）。
        """
        if actions is None:
            return
        ref = getattr(actions, "paste_in_progress_ref", None)
        if ref is not None:
            ref.current = True

    @staticmethod
    def _end_paste(actions: EditorActions | None) -> None:
        """粘贴结束（无论是否成功）重置 paste_in_progress 标志。

        handle_paste 内部插入完成后会自行重置（含重建 TextField 清空 Flutter 端
        value），此处 try/finally 兜底确保异常或提前 return 路径也能重置，
        避免 handle_char_input 永久被拦截。
        """
        if actions is None:
            return
        ref = getattr(actions, "paste_in_progress_ref", None)
        if ref is not None:
            ref.current = False

    # ---- 主入口 ----
    def _global_targets(self, name: str, default: str) -> set[str]:
        """全局动作的可匹配键位集合：**浏览层配置 ∪ 编辑层配置 ∪ 表内默认键**。

        为什么需要并集：全局窗口级动作的设计语义是「两层均生效」，但它们统一在
        **layer 判定之前**执行（这样浏览态与编辑态行为一致），而键位配置是**分层存储**的
        ——「设置 → 快捷键」面板对 scope=both 的动作会分别渲染浏览态 / 编辑态两行。
        若这里只读浏览层配置，用户在**编辑态那行**改的键位就会被静默忽略：
        面板显示新键位、按下去毫无反应（本类是历史遗留缺陷，已由本方法修正）。

        空串必须剔除：`matches("", "")` 为真，而纯修饰键事件（单按 Ctrl/Shift/Alt）
        的 combo 恰好是空串，保留空键位会让动作在每次按修饰键时误触发。

        取的是并集而非「编辑层优先」：两层都绑定时两个键都能用，宁可多响应也不静默失败。
        结果按 (name, default) 缓存（dispatcher 生命周期内 shortcuts 不变），
        返回值已 normalize，热路径直接做集合成员判断。
        """
        if self._global_targets_cache_mgr is not self._shortcut_mgr:
            self._global_targets_cache.clear()
            self._global_targets_cache_mgr = self._shortcut_mgr
        key = (name, default)
        cached = self._global_targets_cache.get(key)
        if cached is not None:
            return cached
        raw = {
            self._shortcut_mgr.shortcut("browse", name),
            self._shortcut_mgr.shortcut("edit", name),
            default,
        }
        targets = {normalize(t) for t in raw if t}
        self._global_targets_cache[key] = targets
        return targets

    def _run_global_action(self, name: str, style: str, cb: dict, actions) -> None:
        """执行一个全局窗口级动作（见 `_GLOBAL_ACTIONS`）。

        style 决定调用方式：
        - ``"cb"``：app 回调为同步函数，直接调用（未装配则忽略）
        - ``"task"``：app 回调为协程函数，交 ``page.run_task`` 调度
        - ``"raw"``：作用于编辑器本身（``Ctrl+/`` 切换原文模式）
        """
        if style == "raw":
            if actions is not None:
                actions.toggle_raw()
            return
        fn = cb.get(name)
        if fn is None:
            return
        if style == "task":
            self._run_on_page(fn)
        else:
            fn()

    def _run_on_page(self, coro_fn, *args) -> None:
        """在页面事件循环上调度协程函数；协程未装配或 page 尚未就绪时静默跳过。"""
        page = self._page_ref.current
        if coro_fn is not None and page is not None:
            page.run_task(coro_fn, *args)

    def _handle_multi_cursor_clipboard(self, combo: str, actions) -> bool:
        """多光标模式下的剪贴板快捷键：Ctrl+C/X/V 同步操作所有光标选区。

        副光标没有对应的原生 TextField，无法走原生剪贴板，因此必须在
        outward_sel / 原生控件路由之前拦截。

        Returns:
            ``True`` 表示已消费该按键（调用方直接返回）。
        """
        browse_sc = self._shortcut_mgr.raw_layer("browse")
        has_sel = (
            getattr(actions, "has_multi_cursor_selection", None) is not None
            and actions.has_multi_cursor_selection()
        )
        # Ctrl+C：有选区时复制所有选区文本
        if (
            matches(combo, browse_sc.get("copy", "ctrl+c"))
            and has_sel
            and actions.copy_multi_cursor_selection is not None
        ):
            self._run_on_page(actions.copy_multi_cursor_selection)
            return True
        # Ctrl+X：有选区时剪切所有选区，无选区时剪切各光标所在行（回退原生）
        if (
            matches(combo, browse_sc.get("cut", "ctrl+x"))
            and has_sel
            and actions.cut_multi_cursor_selection is not None
        ):
            self._run_on_page(actions.cut_multi_cursor_selection)
            return True
        # Ctrl+V：读取剪贴板后智能粘贴到所有光标
        if (
            matches(combo, browse_sc.get("paste", "ctrl+v"))
            and actions.paste_to_multi_cursors is not None
        ):
            self._paste_old_draft.current = ""
            self._begin_paste(actions)
            self._run_on_page(self._do_multi_cursor_paste)
            return True
        # Ctrl+Shift+V：纯文本粘贴到所有光标（剥离 Markdown 语法）
        if (
            matches(combo, browse_sc.get("paste_plain", "ctrl+shift+v"))
            and actions.paste_to_multi_cursors_plain is not None
        ):
            self._paste_old_draft.current = ""
            self._begin_paste(actions)
            self._run_on_page(self._do_multi_cursor_paste_plain)
            return True
        return False

    def _handle_global_shortcuts(self, combo: str, norm: str, actions, cb) -> bool:
        """两层均生效的全局快捷键链（文件 / 标签 / 视图 / 行内格式 / 搜索替换）。

        置于 layer 判定之前，确保浏览态与编辑态行为一致；行内格式一项必须早于
        浏览态全局键，否则鼠标选中文本后按 Ctrl+B 会被侧边栏切换等抢先消费。

        Returns:
            ``True`` 表示该按键已被消费（调用方直接返回）。
        """
        browse_sc = self._shortcut_mgr.raw_layer("browse")
        # 行内格式必须早于全局键：否则鼠标选中文本后按 Ctrl+B 会被侧边栏切换等抢先消费。
        inline_map = self._shortcut_mgr.inline_format_combos()
        if combo in inline_map:
            if actions is not None and not self._native_field_focused(actions):
                selection_fmt = getattr(actions, "apply_inline_format_to_selection", None)
                if actions.cursor_li is None and selection_fmt is not None:
                    selection_fmt(inline_map[combo], combo)
                else:
                    actions.apply_inline_format(inline_map[combo])
            return True

        # PageUp / PageDown：两层均生效（编辑态光标翻页跟随，浏览态纯滚动）；
        # 置于 layer 判定之前，确保浏览态也能响应。
        if norm in ("pageup", "pagedown") and actions is not None:
            (actions.page_up if norm == "pageup" else actions.page_down)()
            return True

        # Ctrl+A 全选（原生控件聚焦时放行交由原生处理）
        if matches(combo, browse_sc.get("select_all", "ctrl+a")):
            if (
                actions is not None
                and not self._native_field_focused(actions)
                and actions.select_all is not None
            ):
                actions.select_all()
            return True

        # Ctrl+F：装配了文档内搜索浮层时唤起浮层（聚焦其输入框），否则回退侧边栏搜索面板。
        # 该优先级必须在动作表之前判定，否则会被表内 focus_search 抢先命中。
        if matches(combo, browse_sc.get("focus_search", "ctrl+f")):
            fn = cb.get("doc_search_open") or cb.get("focus_search")
            if fn is not None:
                fn()
            return True

        # Ctrl+H：在当前文档的搜索浮层中展开替换栏（独立于侧边栏全局替换）。
        if matches(combo, browse_sc.get("doc_replace", "ctrl+h")):
            fn = cb.get("doc_replace") or cb.get("doc_search_replace") or cb.get("doc_search_open")
            if fn is not None:
                fn()
            return True

        # Ctrl+Shift+F：侧边栏文件夹全局搜索（App 侧 global_search 负责展开侧边栏
        # + 切搜索面板 + 开启文件夹范围 + 聚焦输入框）。该分支必须在动作表之前：
        # 否则会被表内 focus_search 抢先命中同一按键。
        if matches(combo, browse_sc.get("global_find", "ctrl+shift+f")):
            fn = cb.get("global_search")
            if fn is not None:
                fn()
            return True

        # Shift+Alt+F 全文格式化（两层均生效，代码块/表格聚焦时也作用于整篇文档）
        if matches(combo, browse_sc.get("format_markdown", "shift+alt+f")):
            if actions is not None:
                actions.format_document()
            return True

        # 其余全局窗口级动作：单一动作表驱动，与外部输入域路径共用（避免两处不一致）。
        # 键位匹配用 _global_targets（浏览层 ∪ 编辑层 ∪ 默认），使两层分别自定义都生效。
        norm_combo = normalize(combo)
        for name, default, style in _GLOBAL_ACTIONS:
            if norm_combo and norm_combo in self._global_targets(name, default):
                self._run_global_action(name, style, cb, actions)
                return True
        return False

    def _sync_modifier_keys(self, e, actions) -> None:
        """把页面级事件的修饰键状态同步到 editor 的 *_pressed_ref。

        editor 的 ``KeyboardListener`` 事件不可靠：``KeyDownEvent`` 没有 ctrl 字段，
        且 Shift/Alt 的 ``key`` 可能是 "Shift Left" / "Alt Right" 之类带后缀的名字，
        导致 ``key == "shift"`` 判定失败。页面级 ``KeyboardEvent`` 的
        ``e.shift`` / ``e.ctrl`` / ``e.alt`` 是 Flet 直接读 Flutter 修饰键状态，
        始终可靠，因此以它为准。

        ``alt_pressed_ref`` 供 ``RenderedLine._on_tap`` 分发 Alt+Click /
        Alt+Shift+Click 多光标操作；``ctrl_pressed_ref`` 供 ``on_key_down`` 的
        tab 分支判断 Ctrl+Tab（避免代码块/表格缩进与标签切换冲突）。
        """
        if actions is None:
            return
        if actions.shift_pressed_ref is not None:
            was_shift = bool(actions.shift_pressed_ref.current)
            actions.shift_pressed_ref.current = bool(e.shift)
            if was_shift and not e.shift:
                # Shift 松开 = 选区手势完成（Shift+方向键 / Shift+点击）：让选区
                # 悬浮工具条立即按完成态弹出（拖选期间 / 按住 Shift 期间它是隐藏的）
                refresh = getattr(actions, "refresh_selection_toolbar", None)
                if refresh is not None:
                    refresh()
        if getattr(actions, "ctrl_pressed_ref", None) is not None:
            actions.ctrl_pressed_ref.current = bool(e.ctrl)
        if getattr(actions, "alt_pressed_ref", None) is not None:
            actions.alt_pressed_ref.current = bool(e.alt)

    def handle(self, e) -> None:
        combo = key_combo(e)
        key = e.key or ""
        norm = key.replace(" ", "").lower()

        # 捕获模式：设置页"修改"按钮触发，捕获下一个组合键写入配置。
        # 优先级最高，拦截所有按键不走常规分发。
        if self._capturing != (None, None) and self._on_capture is not None:
            layer, action_id = self._capturing
            if not combo:
                # 纯修饰键（单按 Ctrl/Shift/Alt），等待完整组合
                return
            if norm == "escape":
                # Esc 取消捕获
                if self._on_cancel_capture is not None:
                    self._on_cancel_capture()
                return
            if norm == "backspace":
                # Backspace 清空绑定
                self._on_capture(layer, action_id, "")
                return
            # 捕获到组合键，写入并退出
            self._on_capture(layer, action_id, combo)
            return

        actions: EditorActions | None = self._actions_ref.current

        # 上/下键长按自驱动重复：非上/下键按下时停止（防 KeyUp 丢失后残留滚动）
        if norm not in ("arrowup", "arrowdown") and self._arrow_repeat_ref is not None:
            self._stop_arrow_repeat()

        self._sync_modifier_keys(e, actions)

        # Git 覆盖层（内嵌差异视图 / 分支管理面板）的 Escape 关闭：必须早于
        # 外来输入域门控与多光标分支。覆盖层是全窗口遮蔽式面板，此刻置顶的是
        # 它而非编辑器；分支面板内的「新建分支」输入框也挂在外来输入域，若走到
        # 下方门控会被原生输入框静默吞掉（面板关不掉）。回调返回 False 表示当前
        # 没有覆盖层打开，按键继续走常规分发。
        if norm == "escape" and not (e.ctrl or e.meta or e.alt or e.shift):
            _git_esc = self._app_callbacks.get("git_escape")
            if _git_esc is not None and _git_esc():
                return

        # 文档内搜索浮层键盘：浮层打开**且焦点在浮层的两个输入框之一**（具名域
        # doc_search / doc_replace）时，Enter=下一个匹配、Shift+Enter=上一个匹配、
        # Esc=关闭浮层（都不落入文档/其他快捷键）。
        # 必须按具名域判定而不是「任意外部输入框」：浮层开着但焦点在侧边栏搜索
        # 框 / 对话框里时，Enter / Esc 属于那个输入框，不能拿去跳浮层匹配。
        _ds_ref = self._doc_search_open_ref
        _ds_open = _ds_ref is not None and bool(_ds_ref.current)
        _domain = self._focused_domain()
        if _ds_open and _domain in DOC_SEARCH_DOMAINS:
            _cb = self._app_callbacks
            if norm == "escape" and not (e.ctrl or e.meta or e.alt):
                fn = _cb.get("doc_search_close")
                if fn is not None:
                    fn()
                return
            if norm == "enter" and not (e.ctrl or e.meta or e.alt):
                fn = _cb.get("doc_search_prev" if e.shift else "doc_search_next")
                if fn is not None:
                    fn()
                return
        # 多光标：Escape 清空所有副光标（优先于 toggle_sidebar / clear_outward_sel）
        # KeyDispatcher 早于 editor 的 KeyboardListener 执行，此处拦截避免
        # Escape 同时触发 clear_secondary_cursors + toggle_sidebar 的双重行为。
        if (
            norm == "escape"
            and actions is not None
            and getattr(actions, "has_secondary_cursors", None) is not None
            and actions.has_secondary_cursors()
        ):
            actions.clear_secondary_cursors()
            return

        # 焦点域门控：键盘焦点在非编辑器原生输入框（搜索/替换/过滤、文件对话框
        # 输入等）时，文档编辑/选区/导航/剪贴板快捷键一律不消费（return，交由
        # 原生输入框处理，例如搜索框内 Ctrl+A 只全选搜索框文本），仅放行不触碰
        # 文档内容的全局窗口级快捷键（保存/新建/开标签/切换侧边栏/主题等）。
        # 严格绑定「焦点在哪个区域，快捷键就作用在哪个区域」。
        if self._foreign_input_focused():
            self._handle_foreign_only(combo, norm, e, self._app_callbacks)
            return

        # 多光标剪贴板：Ctrl+C/X/V 在多光标模式 + 有选区时同步操作所有光标选区
        # （优先于原生 TextField 和 outward_sel 路由，副光标无 TextField 无法走原生）
        # 多光标剪贴板：Ctrl+C/X/V 在多光标模式 + 有选区时同步操作所有光标选区
        # （优先于原生 TextField 和 outward_sel 路由，副光标无 TextField 无法走原生）
        if (
            actions is not None
            and not (e.alt or e.meta)
            and getattr(actions, "has_secondary_cursors", None) is not None
            and actions.has_secondary_cursors()
            and self._handle_multi_cursor_clipboard(combo, actions)
        ):
            return

        # 代码块编辑框 / 表格 TableView 聚焦时：文本编辑键（无修饰键）与剪贴板
        # 组合交由原生控件处理（Tab 缩进、方向键移动、Backspace、Ctrl+C 复制等），
        # 跳过全局导航/选区/剪贴板逻辑避免冲突。全局快捷键（Ctrl+S/Z、Ctrl+Tab 切换
        # 等）不在跳过清单内，仍正常处理。表格的 Tab/Escape 由 editor.py 的 _on_key_down
        # 通过 table_nav_ref 路由到 TableView 单元格导航逻辑。
        if self._native_field_focused(actions):
            # Typora 式：空代码块聚焦时按 Backspace（无修饰键）→ 删除整个代码块。
            # 必须在 _NATIVE_NAV_KEYS 放行之前拦截：backspace 在放行清单内，否则会
            # 直接 return 交由原生编辑框处理（空内容时原生 Backspace 无效果）。
            # code_focus_ref.current 非 None 精确锁定代码块（表格/公式走各自 ref）。
            if (
                norm == "backspace"
                and not (e.ctrl or e.meta or e.alt)
                and getattr(actions, "handle_code_backspace", None) is not None
                and getattr(actions, "code_focus_ref", None) is not None
                and actions.code_focus_ref.current is not None
                and actions.handle_code_backspace(actions.code_focus_ref.current)
            ):
                return
            # 代码块边界方向键跳出（Typora 式）：光标在代码块第一行按 ↑ / 行首按
            # ← / 最后一行按 ↓ / 行尾按 → 时跳出到相邻行（无相邻行则创建新行）。
            # handle_code_exit 内部按 code_focus_ref + 实时光标位置判定边界并执行
            # 跳出；返回 True 消费按键，False（非边界 / 有选区 / 表格 / 公式聚焦）
            # 继续放行原生导航。修饰键组合（Ctrl/Alt/Shift+方向）不拦截，交原生。
            if (
                norm in ("arrowup", "arrowleft", "arrowdown", "arrowright")
                and not (e.ctrl or e.meta or e.alt)
                and not e.shift
                and getattr(actions, "handle_code_exit", None) is not None
                and actions.handle_code_exit(norm)
            ):
                return
            if not (e.ctrl or e.meta or e.alt) and norm in self._NATIVE_NAV_KEYS:
                return
            if combo in self._NATIVE_CLIPBOARD_COMBO:
                return

        # 向外选区激活时（active is None, outward_sel is not None）：
        # 优先路由 BackSpace/Delete/Ctrl+C/Ctrl+X/Ctrl+V/Escape/Shift+Arrow 到 outward handlers，
        # 绕过 layer 判定（此时 layer=browse 会误路由到 SelectionArea 删除分支）
        if actions is not None and actions.outward_sel is not None and not actions.raw_mode:
            browse_sc = self._shortcut_mgr.raw_layer("browse")
            # Ctrl+C：复制 outward_sel 选区文本（不删除）
            if matches(combo, browse_sc.get("copy", "ctrl+c")):
                self._run_on_page(actions.handle_outward_copy)
                return
            # Ctrl+V：先删除选区，再在删除点粘贴
            if matches(combo, browse_sc.get("paste", "ctrl+v")):
                actions.handle_outward_delete()
                self._paste_old_draft.current = ""
                self._begin_paste(actions)
                self._run_on_page(self._do_paste_check)
                return
            # Ctrl+Shift+V：先删除选区，再在删除点粘贴纯文本（剥离 Markdown）
            if matches(combo, browse_sc.get("paste_plain", "ctrl+shift+v")):
                actions.handle_outward_delete()
                self._paste_old_draft.current = ""
                self._begin_paste(actions)
                self._run_on_page(self._do_paste_plain_check)
                return
            # Tab / Shift+Tab：对选区范围内所有列表项统一缩进 / 降级
            if norm == "tab" and not (e.ctrl or e.meta or e.alt):
                if actions.indent_outward_lists is not None:
                    actions.indent_outward_lists(-1 if e.shift else 1)
                return
            if norm in ("backspace", "delete"):
                if actions.handle_outward_delete is not None:
                    actions.handle_outward_delete()
                return
            if matches(combo, browse_sc.get("cut", "ctrl+x")):
                self._run_on_page(actions.handle_outward_cut)
                return
            if norm == "escape":
                if actions.clear_outward_sel is not None:
                    actions.clear_outward_sel()
                return
            if e.shift:
                if norm == "arrowleft" and actions.extend_outward_left is not None:
                    actions.extend_outward_left()
                    return
                if norm == "arrowright" and actions.extend_outward_right is not None:
                    actions.extend_outward_right()
                    return
                if norm == "arrowup" and actions.extend_outward_up is not None:
                    actions.extend_outward_up()
                    self._start_arrow_repeat(norm)
                    return
                if norm == "arrowdown" and actions.extend_outward_down is not None:
                    actions.extend_outward_down()
                    self._start_arrow_repeat(norm)
                    return
                if norm == "home" and actions.extend_outward_home is not None:
                    actions.extend_outward_home()
                    return
                if norm == "end" and actions.extend_outward_end is not None:
                    actions.extend_outward_end()
                    return
            # 非 Shift 方向键/Home/End：取消选区（v1 不做光标落点激活，用户可点击重新激活）
            if norm in ("arrowleft", "arrowright", "arrowup", "arrowdown", "home", "end"):
                if actions.clear_outward_sel is not None:
                    actions.clear_outward_sel()
                return
            # Enter：删除选区后在删除点换行（Typora 式：选中→Enter 替换为换行）
            if norm == "enter" and actions.handle_outward_enter is not None:
                actions.handle_outward_enter()
                return
            # 可打印字符：打字替换 outward 选区（通用基础编辑行为，桌面端直觉）
            char = extract_printable_char(e)
            if char is not None and actions.handle_outward_type_char is not None:
                actions.handle_outward_type_char(char)
                return

        # 文档内搜索浮层打开、但焦点已回到编辑区：Esc 先关浮层（VSCode 直觉）。
        # 位置在向外选区 / 多光标 Esc 之后（那两者优先清选区 / 副光标），
        # 补全弹层激活时让位（Esc 先关补全，见 _handle_completion_keys）。
        if (
            _ds_open
            and norm == "escape"
            and not (e.ctrl or e.meta or e.alt or e.shift)
            and not getattr(actions, "completion_active", False)
        ):
            fn = self._app_callbacks.get("doc_search_close")
            if fn is not None:
                fn()
                return

        # 全局标签快捷键：Ctrl+W / Ctrl+Tab / Ctrl+Shift+Tab 在两层均生效，
        # 置于 layer 判定之前拦截，避免被 edit 层 tab 缩进逻辑吃掉。
        cb = self._app_callbacks
        if self._handle_global_shortcuts(combo, norm, actions, cb):
            return

        layer = "edit" if actions is not None and actions.cursor_li is not None else "browse"
        shortcuts = self._shortcut_mgr.raw_layer(layer)

        # 语法补全弹层打开时：↑/↓ 选项、Tab 确认、Esc 关闭（优先于常规导航与缩进）
        if (
            layer == "edit"
            and actions is not None
            and self._handle_completion_keys(actions, e, norm)
        ):
            return

        if layer == "edit" and actions is not None and self._handle_edit_nav(actions, e, norm):
            # 上/下键编辑态导航成功：启动长按自驱动重复（页面级，不依赖 KeyboardListener）
            if norm in ("arrowup", "arrowdown"):
                self._start_arrow_repeat(norm)
            return

        # 浏览态 Backspace：删除 SelectionArea 选区文本
        if (
            norm == "backspace"
            and actions is not None
            and actions.cursor_li is None
            and not actions.raw_mode
        ):
            plain = actions.selection_text_ref.current or ""
            if plain:
                actions.handle_delete_selection(plain)
                return

        page = self._page_ref.current
        if page is None:
            return
        self._handle_shortcuts(page, actions, combo, shortcuts, layer)

    # ---- 外部输入焦点域：仅放行全局窗口级快捷键（不触碰文档文本/光标/选区）----
    def _focused_domain(self) -> str | None:
        """当前外部输入框的具名域（未用具名 token 时返回 None）。

        ``views/native_scope.native_focus_hooks(ref, name)`` 在传入 name 时把
        ``ref.current`` 设为该字符串；未传 name 的输入框设的是匿名 object()，
        此处按非字符串过滤掉，只暴露具名域。
        """
        return focused_domain(self._native_input_ref)

    def _git_commit_combo(self, action_id: str, fallback: str) -> str:
        """提交动作的有效键位：设置里的自定义值优先，未设置时用 VSCode 默认。

        ``git_commit`` / ``git_commit_all`` 在 ACTION_REGISTRY 里**刻意不声明默认
        键位**（声明了就会把它们塞进 `_global_targets` 的并集，变成窗口级全局键，
        从搜索框 / 设置面板等其它焦点域抢走 Ctrl+Enter）。默认值只在此焦点域
        分支内兜底，用户一旦在设置面板改键，以自定义值为准。
        """
        configured = self._shortcut_mgr.shortcut(
            "browse", action_id
        ) or self._shortcut_mgr.shortcut("edit", action_id)
        return configured or fallback

    def _handle_git_commit_box(self, combo: str, cb: dict) -> bool:
        """提交框内的提交快捷键（VSCode：Ctrl+Enter 提交 / Ctrl+Shift+Enter 全提交）。

        走具名焦点域分支（`_handle_foreign_only` 开头、早于全局动作表）：
        Ctrl+Enter 是提交框专属键位，不能被全局窗口级动作抢占。
        """
        if self._focused_domain() != DOMAIN_GIT_COMMIT:
            return False
        if matches(combo, self._git_commit_combo("git_commit_all", "ctrl+shift+enter")):
            fn = cb.get("git_commit_all")
            if fn is not None:
                fn()
            return True
        if matches(combo, self._git_commit_combo("git_commit", "ctrl+enter")):
            fn = cb.get("git_commit")
            if fn is not None:
                fn()
            return True
        return False

    def _handle_foreign_only(self, combo: str, norm: str, e, cb: dict) -> None:
        """键盘焦点在非编辑器原生输入框时只放行全局窗口级快捷键。

        其余按键（含 Ctrl+A/C/V/X/Z、Ctrl+Z/Y、方向键/Home/End/Backspace/
        Delete、打字、Ctrl+0~6、行内格式等）一律不处理并 return——由聚焦的
        原生输入框自己消费（搜索框内 Ctrl+A 只全选搜索框文本；Ctrl+Z 只撤销
        输入框内编辑；方向键只移动输入框光标），不再误作用于编辑器文档。

        保留的窗口级快捷键与代码块/表格原生聚焦时的语义一致（全局文件/
        视图/导航不依赖文档选区）：新建/打开/保存/另存为/设置、切标签、
        软换行/缩放/拆分/侧边栏/主题、聚焦搜索、替换栏与替换动作。

        具名焦点域额外适配（同一份按键在不同输入框里语义不同）：
        - 全局搜索 / 替换框：Enter=下一个匹配、Shift+Enter=上一个匹配、
          Esc=交还焦点给编辑器（输入框本身仍消费文本编辑键）；
        - 文档内搜索 / 替换浮层：Enter/Esc 已在 handle() 顶部消费；
        - Git 提交框：Ctrl+Enter 提交（见 _handle_git_commit_box）。
        """
        browse_sc = self._shortcut_mgr.raw_layer("browse")
        domain = self._focused_domain()
        # Git 提交框内的提交快捷键：必须早于动作表（原因见 _handle_git_commit_box）
        if self._handle_git_commit_box(combo, cb):
            return
        # 侧边栏全局搜索 / 替换输入框：Enter 跳下一个匹配、Shift+Enter 上一个、
        # Esc 把焦点交还编辑器（不影响输入框里的文本编辑键）。
        if domain in GLOBAL_SEARCH_DOMAINS:
            if norm == "enter" and not (e.ctrl or e.meta or e.alt):
                fn = cb.get("search_prev" if e.shift else "search_next")
                if fn is not None:
                    fn()
                return
            if norm == "escape" and not (e.ctrl or e.meta or e.alt):
                fn = cb.get("return_to_editor")
                if fn is not None:
                    fn()
                return
        # 文件树行内重命名输入框：Esc 取消（不提交），其余按键交输入框 / 全局表。
        if domain == DOMAIN_FILE_RENAME and combo == "esc":
            fn = cb.get("file_rename_cancel")
            if fn is not None:
                fn()
            return
        # Ctrl+F / Ctrl+H / Ctrl+Shift+F 的浮层优先分支：必须早于动作表，否则会被表内
        # focus_search / doc_replace 抢先命中。浮层自身的输入框也在外来输入域内，
        # 因此这里必须与编辑器内路径保持同样的优先级。
        if matches(combo, browse_sc.get("focus_search", "ctrl+f")):
            fn = cb.get("doc_search_open") or cb.get("focus_search")
            if fn is not None:
                fn()
            return
        if matches(combo, browse_sc.get("doc_replace", "ctrl+h")):
            fn = cb.get("doc_replace") or cb.get("doc_search_replace") or cb.get("doc_search_open")
            if fn is not None:
                fn()
            return
        if matches(combo, browse_sc.get("global_find", "ctrl+shift+f")):
            fn = cb.get("global_search")
            if fn is not None:
                fn()
            return
        # 只执行全局窗口级动作表（不触碰文档文本/光标/选区），其余按键交原生输入框。
        # 与编辑器内路径共用 _global_targets，保证两层自定义键位在外部输入域同样生效。
        norm_combo = normalize(combo)
        for name, default, style in _GLOBAL_ACTIONS:
            if norm_combo and norm_combo in self._global_targets(name, default):
                self._run_global_action(name, style, cb, None)
                return
        # 行内格式快捷键落入外部输入域 = 用户感知的「Ctrl+B 没反应」。留痕：
        # 若是残留焦点域（弹层关闭未清）可据此定位；真在输入框内打字时也只是
        # 一条低频 WARNING（仅组合键命中行内格式时触发）。
        if "+" in combo and combo in self._shortcut_mgr.inline_format_combos():
            log.warning(
                "行内格式快捷键被外部输入域跳过：combo=%s 域=%s",
                combo,
                self._focused_domain() or "匿名输入框",
            )
        # 其余按键全部交原生输入框处理（此处不消费、不作用编辑器）

    # ---- 语法补全键盘（[[笔记 / [[笔记#标题 / #标签 弹层）----
    def _handle_completion_keys(self, actions: EditorActions, e, norm: str) -> bool:
        """补全弹层激活时的按键优先处理：↑/↓ 切换、Tab 确认、Esc 关闭。

        不拦截 Enter（避免与 TextField 提交换行冲突）：按 Enter 后行内容变化会由
        编辑器 effect 自动刷新并关闭弹层。带 Ctrl/Alt/Meta 的组合键不消费（全局快捷键照常）。
        """
        if not getattr(actions, "completion_active", False):
            return False
        if e.ctrl or e.alt or e.meta:
            return False
        if norm == "arrowdown":
            if actions.completion_move is not None:
                actions.completion_move(1)
            return True
        if norm == "arrowup":
            if actions.completion_move is not None:
                actions.completion_move(-1)
            return True
        if norm == "tab" and not e.shift:
            if actions.completion_accept is not None:
                actions.completion_accept()
            return True
        if norm == "escape":
            if actions.completion_cancel is not None:
                actions.completion_cancel()
            return True
        return False

    # ---- 编辑态光标导航（home/end/up/down/backspace/delete/tab/越界 arrow）----
    def _handle_edit_nav(self, actions: EditorActions, e, norm: str) -> bool:
        """处理编辑态纯导航键。返回 True 表示已消费，False 继续走快捷键分支。

        注：outward_sel 激活时 active is None → layer=browse → 本函数不被调用，
        outward_sel 相关键由 handle() 顶部拦截块处理。此处 Shift+Arrow 仅负责
        从编辑态起始 outward 选区（active is not None, outward_sel is None）。
        """
        if norm == "home":
            if e.shift and not e.ctrl:
                # 多光标模式：所有光标选区扩展到行首（主+副），不走 outward_sel 路径
                if (
                    getattr(actions, "has_secondary_cursors", None) is not None
                    and actions.has_secondary_cursors()
                    and getattr(actions, "extend_selection_home", None) is not None
                ):
                    actions.extend_selection_home()
                elif actions.extend_outward_home is not None:
                    actions.extend_outward_home()
            else:
                actions.move_doc_start() if e.ctrl else actions.move_home()
            return True
        if norm == "end":
            if e.shift and not e.ctrl:
                # 多光标模式：所有光标选区扩展到行尾（主+副），不走 outward_sel 路径
                if (
                    getattr(actions, "has_secondary_cursors", None) is not None
                    and actions.has_secondary_cursors()
                    and getattr(actions, "extend_selection_end", None) is not None
                ):
                    actions.extend_selection_end()
                elif actions.extend_outward_end is not None:
                    actions.extend_outward_end()
            else:
                actions.move_doc_end() if e.ctrl else actions.move_end()
            return True
        if norm == "arrowup":
            if e.shift and actions.extend_outward_up is not None:
                actions.extend_outward_up()
            else:
                actions.move_up()
            return True
        if norm == "arrowdown":
            if e.shift and actions.extend_outward_down is not None:
                actions.extend_outward_down()
            else:
                actions.move_down()
            return True
        if norm == "backspace":
            actions.backspace_core()
            return True
        if norm == "delete":
            actions.delete_core()
            return True
        if norm == "tab" and not e.ctrl:
            # Ctrl+Tab 已在 handle() 顶部拦截为标签切换，此处仅处理普通 Tab。
            # 代码块 Tab 由原生编辑框处理，此处跳过不拦截。
            # 表格 Tab 由 editor.py _on_key_down 通过 table_nav_ref 路由到
            # TableView 单元格导航（table_focus_ref 守卫已跳过此处，但用户从
            # 非编辑态按 Tab 时 active 可能指向 TABLE 行，此处拦截防止 indent）。
            active_bt = (
                getattr(actions.active_line, "block_type", None) if actions.active_line else None
            )
            if active_bt in (BlockType.CODE, BlockType.TABLE):
                return True
            # 链接段内 Tab/Shift+Tab 字段跳转（Typora 式 text↔url↔段尾），
            # 避免在 []() 内插入空格破坏语法；非链接段走默认缩进/插空格。
            if actions.link_tab_jump is not None and actions.link_tab_jump(-1 if e.shift else 1):
                return True
            if e.shift:
                if actions.indent_or_outdent:
                    actions.indent_or_outdent(-1)
                else:
                    actions.move_left()
            else:
                if actions.indent_or_outdent:
                    actions.indent_or_outdent(1)
                else:
                    actions.move_right()
            return True
        if norm == "arrowleft":
            if e.shift:
                # 多光标模式：扩展所有光标选区（主+副），不走 outward_sel 路径
                if (
                    getattr(actions, "has_secondary_cursors", None) is not None
                    and actions.has_secondary_cursors()
                    and getattr(actions, "extend_selection_left", None) is not None
                ):
                    actions.extend_selection_left()
                elif actions.extend_outward_left is not None:
                    actions.extend_outward_left()
            else:
                actions.move_left()
            return True
        if norm == "arrowright":
            if e.shift:
                # 多光标模式：扩展所有光标选区（主+副），不走 outward_sel 路径
                if (
                    getattr(actions, "has_secondary_cursors", None) is not None
                    and actions.has_secondary_cursors()
                    and getattr(actions, "extend_selection_right", None) is not None
                ):
                    actions.extend_selection_right()
                elif actions.extend_outward_right is not None:
                    actions.extend_outward_right()
            else:
                actions.move_right()
            return True
        return False

    # ---- 快捷键分发（浏览态 / 编辑态各自匹配）----
    def _handle_shortcuts(
        self,
        page: ui.Page,
        actions: EditorActions | None,
        combo: str,
        shortcuts: dict[str, str],
        layer: str,
    ) -> None:
        # Ctrl+0~6：切换当前行标题级别（0=普通段落，1~6=H1~H6），浏览/编辑两态均生效。
        # 代码块/表格聚焦时跳过（避免把代码块/表格行误转为标题），return 阻止后续判定。
        if combo in ("ctrl+0", "ctrl+1", "ctrl+2", "ctrl+3", "ctrl+4", "ctrl+5", "ctrl+6"):
            if actions is not None and not self._native_field_focused(actions):
                digit = int(combo[-1])
                if digit == 0:
                    actions.set_block(BlockType.PARAGRAPH)
                else:
                    actions.set_block(BlockType.HEADING, digit)
            return
        # Ctrl+Shift+M：将当前行切换为块级公式（浏览/编辑两态均生效）。
        # 公式 TextField 聚焦时跳过（避免编辑公式时误触发行级转换）。
        if matches(combo, shortcuts.get("format_math_block", "ctrl+shift+m")):
            if actions is not None and not self._native_field_focused(actions):
                actions.set_block(BlockType.MATH)
            return
        # Ctrl+Shift+L：当前行转为任务列表项（- [ ] content），浏览/编辑两态均生效，
        # 与 Ctrl+0~6 切换标题行为一致（浏览态用 cursor_line 兜底目标行）。
        # 代码块/表格聚焦时跳过（避免在原生控件内误触发行级转换）。
        if matches(combo, shortcuts.get("format_task", "ctrl+shift+l")):
            if actions is not None and not self._native_field_focused(actions):
                actions.format_task()
            return
        # Ctrl+T：当前行转为 2×2 表格（浏览/编辑两态均生效），与 format_math_block
        # 行为一致。代码块/表格聚焦时跳过（避免在原生控件内误触发行级转换）。
        if matches(combo, shortcuts.get("format_table", "ctrl+t")):
            if actions is not None and not self._native_field_focused(actions):
                actions.format_table()
            return
        # Ctrl+L：当前行转为无序列表（浏览/编辑两态均生效）。
        if matches(combo, shortcuts.get("format_list", "ctrl+l")):
            if actions is not None and not self._native_field_focused(actions):
                actions.set_block(BlockType.LIST_UO)
            return
        # Ctrl+Q：当前行转为引用块（浏览/编辑两态均生效）。
        if matches(combo, shortcuts.get("format_quote", "ctrl+q")):
            if actions is not None and not self._native_field_focused(actions):
                actions.set_block(BlockType.QUOTE)
            return
        # Ctrl+R：当前行转为代码块（浏览/编辑两态均生效；新块默认语法 Python）。
        # 代码块/表格聚焦时跳过（避免在原生控件内误触发行级转换）。
        if matches(combo, shortcuts.get("format_code_block", "ctrl+r")):
            if actions is not None and not self._native_field_focused(actions):
                actions.set_block(BlockType.CODE)
            return
        # Ctrl+Shift+U：当前行转为水平分割线（浏览/编辑两态均生效）。
        if matches(combo, shortcuts.get("format_hr", "ctrl+shift+u")):
            if actions is not None and not self._native_field_focused(actions):
                actions.set_block(BlockType.HR)
            return
        # Alt+C：切换当前任务列表项勾选状态，浏览/编辑两态均生效。
        # 非任务行静默忽略（toggle_task_at_cursor 内部守卫），无副作用。
        if matches(combo, shortcuts.get("toggle_task", "alt+c")):
            if actions is not None and not self._native_field_focused(actions):
                actions.toggle_task_at_cursor()
            return
        # Ctrl+;：插入当前日期（YYYY-MM-DD），浏览/编辑两态均生效。
        # 代码块/表格聚焦时跳过（交由原生 TextField）。
        if matches(combo, shortcuts.get("insert_date", "ctrl+;")):
            if actions is not None and not self._native_field_focused(actions):
                actions.insert_text(datetime.now().strftime("%Y-%m-%d"))
            return
        # Ctrl+Shift+;：插入当前日期时间（YYYY-MM-DD HH:mm:ss），浏览/编辑两态均生效。
        if matches(combo, shortcuts.get("insert_datetime", "ctrl+shift+;")):
            if actions is not None and not self._native_field_focused(actions):
                actions.insert_text(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            return
        # 行内格式快捷键：编辑态包裹选区或插入空语法。
        # 代码块/表格聚焦时跳过（交由原生 TextField）。浏览态无 active 时静默返回。
        # combo→fmt_name 从 ShortcutManager 动态读取（用户自定义键位生效）。
        inline_map = self._shortcut_mgr.inline_format_combos()
        if combo in inline_map:
            if actions is not None and not self._native_field_focused(actions):
                actions.apply_inline_format(inline_map[combo])
            return
        # save / save_as / new 等窗口级动作已在 `_handle_global_shortcuts` 的
        # 动作表消费（该方法先执行）。此处只保留分层语义确实不同的动作：
        # 撤销/重做（两层可分别改键）与剪贴板（浏览态走 SelectionArea）。
        if layer == "browse":
            if matches(combo, shortcuts.get("redo", "ctrl+y")) or matches(
                combo, shortcuts.get("redo_alt", "ctrl+shift+z")
            ):
                if actions is not None:
                    actions.redo()
            elif matches(combo, shortcuts.get("undo", "ctrl+z")):
                if actions is not None:
                    actions.undo()
            elif matches(combo, shortcuts.get("copy", "ctrl+c")):
                if actions is None or actions.cursor_li is None:
                    page.run_task(self._do_copy)
            elif matches(combo, shortcuts.get("cut", "ctrl+x")):
                if actions is None or actions.cursor_li is None:
                    page.run_task(self._do_cut)
            elif matches(combo, shortcuts.get("paste", "ctrl+v")):
                # 浏览态也触发：图片粘贴（paste_image_from_clipboard）在浏览/编辑
                # 两态均生效（浏览态插入到 cursor_line 行尾）；文本粘贴仅编辑态
                # （_do_paste_check 内部按 cursor_li 判断）
                if actions is not None:
                    self._paste_old_draft.current = ""
                    self._begin_paste(actions)
                    page.run_task(self._do_paste_check)
            elif (
                matches(combo, shortcuts.get("paste_plain", "ctrl+shift+v")) and actions is not None
            ):
                # 纯文本粘贴：仅编辑态（cursor_li is not None），不触发图片粘贴
                self._paste_old_draft.current = ""
                self._begin_paste(actions)
                page.run_task(self._do_paste_plain_check)
            return
        # edit 层（save/save_as 同理由动作表负责，见上）
        if matches(combo, shortcuts.get("undo", "ctrl+z")):
            if actions is not None:
                actions.undo()
        elif matches(combo, shortcuts.get("redo", "ctrl+y")) or matches(
            combo, shortcuts.get("redo_alt", "ctrl+shift+z")
        ):
            if actions is not None:
                actions.redo()
        elif matches(combo, shortcuts.get("copy", "ctrl+c")):
            if actions is None or actions.cursor_li is None:
                page.run_task(self._do_copy)
            elif actions.copy_current_line is not None:
                # 编辑态（无行内选区）：复制光标所在整行（VSCode 行为）
                page.run_task(self._do_copy_current_line)
        elif matches(combo, shortcuts.get("cut", "ctrl+x")):
            # 编辑态走 cut_current_line（剪切当前行），浏览态走 handle_cut（选区剪切）
            page.run_task(self._do_cut)
        elif matches(combo, shortcuts.get("paste", "ctrl+v")):
            # 图片粘贴优先于文本粘贴（_do_paste_check 内部按 cursor_li 判断
            # 走图片还是文本路径），编辑/浏览两态均触发
            if actions is not None:
                self._paste_old_draft.current = ""
                self._begin_paste(actions)
                page.run_task(self._do_paste_check)
        elif matches(combo, shortcuts.get("paste_plain", "ctrl+shift+v")) and actions is not None:
            # Ctrl+Shift+V：纯文本粘贴（剥离 Markdown 语法）
            # 非原生粘贴快捷键，Flutter TextField 不拦截 → 无双重插入风险
            self._paste_old_draft.current = ""
            self._begin_paste(actions)
            page.run_task(self._do_paste_plain_check)

    # ---- 剪贴板异步操作 ----
    async def _do_copy(self) -> None:
        """Ctrl+C：用 SelectionArea 选区文本计算 Markdown 覆盖剪贴板。

        用 selection_text_ref（on_change 上报的选区纯文本）而非 clipboard.get()
        读取：原生 SelectionArea 复制到剪贴板的时序不可靠（sleep 0.2s 仍可能读到
        空或旧值），且 selection_text_ref 与 BackSpace 删除选区共用同一数据源，
        行为一致更可靠。
        """
        await asyncio.sleep(0.05)
        actions = self._actions_ref.current
        if actions is None:
            return
        plain = actions.selection_text_ref.current or ""
        if not plain:
            return
        try:
            md = actions.compute_markdown_from_text(plain)
            if md and md != plain:
                clipboard = self._clipboard_ref.current
                if clipboard is not None:
                    await clipboard.set(md)
        except Exception:
            return

    async def _do_copy_current_line(self) -> None:
        """编辑态 Ctrl+C（无选区）：复制光标所在整行（VSCode 行为）。

        与 _do_copy 同样延迟 0.05s 再写剪贴板：让聚焦的透明 TextField 先完成自己
        的原生复制（其 value 为空/IME 镜像），避免我们写入的整行被它覆盖。
        写入内容是「行 raw + 末尾换行」，即整行剪贴板标记（见 handle_paste）。
        """
        await asyncio.sleep(0.05)
        actions = self._actions_ref.current
        if actions is None or actions.cursor_li is None:
            return
        if actions.copy_current_line is not None:
            with contextlib.suppress(RuntimeError):
                await actions.copy_current_line()

    async def _do_cut(self) -> None:
        """Ctrl+X：有选区时剪切选区；无选区时剪切当前行（VSCode 行为）。"""
        await asyncio.sleep(0.05)
        actions = self._actions_ref.current
        if actions is None:
            return
        # 编辑态（cursor_li is not None）：直接剪切当前行。
        # 编辑态下 SelectionArea 不工作，selection_text_ref 可能有残留旧值，
        # 不能据此判断有无选区——编辑态无行内选区，直接走 cut_current_line。
        if actions.cursor_li is not None:
            if actions.cut_current_line is not None:
                # 会话已销毁 / 控件未挂载时无法写入剪贴板；其余异常照常抛出
                with contextlib.suppress(RuntimeError):
                    await actions.cut_current_line()
            return
        # 浏览态：有 SelectionArea 选区文本时剪切选区
        plain = actions.selection_text_ref.current or ""
        if not plain:
            return
        try:
            await actions.handle_cut(plain)
        except Exception:
            return

    async def _do_paste_check(self) -> None:
        """Ctrl+V 后异步检查剪贴板：优先图片粘贴，否则智能文本粘贴。

        优先级（Typora 式）：
        1. paste_image_from_clipboard：剪贴板含图片/图片文件 → 落盘 ./assets/ 插入 ![](...)
           浏览/编辑两态均生效（浏览态插入到 cursor_line 行尾）
        2. 智能文本粘贴（仅编辑态）：
           a. 优先读取 HTML Format（Windows API），转换为 Markdown（保留链接/格式/换行）
           b. HTML 不存在或转换失败 → 回退纯文本（Flet clipboard.get()）
           统一走 handle_paste 拆分多行，原生 TextField 的 on_change 已被
           paste_in_progress 标志拦截，无重复插入风险
        """
        await asyncio.sleep(0.05)
        actions = self._actions_ref.current
        if actions is None:
            return
        try:
            # 1. 图片粘贴优先（浏览/编辑两态）
            if actions.paste_image_from_clipboard is not None:
                try:
                    handled = await actions.paste_image_from_clipboard()
                except Exception:
                    handled = False
                if handled:
                    return
            # 2. 文本粘贴仅编辑态
            if actions.cursor_li is None:
                return
            # 2a. 优先尝试 HTML Format 智能转换（Typora 式：保留链接/格式/换行）
            text = await self._get_smart_paste_text()
            if not text:
                return
            try:
                actions.handle_paste(text, self._paste_old_draft.current)
            except Exception:
                return
        finally:
            # 兜底重置 paste_in_progress（handle_paste 内部已重置，此处防御性）
            self._end_paste(actions)

    async def _get_smart_paste_text(self) -> str:
        """智能获取粘贴文本：优先 HTML→Markdown 转换，回退纯文本。

        口径本体在 `services.clipboard.read_smart_paste_text`（选区悬浮工具条的
        粘贴按钮共用同一入口，不在这里重写一份）。
        """
        return await read_smart_paste_text(self._clipboard_ref.current)

    async def _do_multi_cursor_paste(self) -> None:
        """多光标 Ctrl+V：读取剪贴板文本，智能粘贴到所有光标。

        VSCode 智能粘贴：剪贴板行数 == 光标数时逐行分配（第 i 行→第 i 个光标），
        否则全文插入到主光标并清除副光标（回退单光标粘贴）。
        图片粘贴优先于多光标文本粘贴。
        优先 HTML→Markdown 转换（保留链接/格式），回退纯文本。
        """
        await asyncio.sleep(0.05)
        actions = self._actions_ref.current
        if actions is None:
            return
        try:
            # 图片粘贴优先
            if actions.paste_image_from_clipboard is not None:
                try:
                    handled = await actions.paste_image_from_clipboard()
                except Exception:
                    handled = False
                if handled:
                    return
            text = await self._get_smart_paste_text()
            if not text:
                return
            try:
                actions.paste_to_multi_cursors(text)
            except Exception:
                return
        finally:
            self._end_paste(actions)

    async def _do_paste_plain_check(self) -> None:
        """Ctrl+Shift+V：纯文本粘贴（剥离 Markdown 语法后插入）。

        Typora 式 Ctrl+Shift+V：读取剪贴板 → strip_markdown 去除所有语法标记
        → handle_paste_plain 插入纯文本。

        与 _do_paste_check 的区别：
        - 不触发图片粘贴（纯文本模式，仅文本）
        - 不跳过单行文本（Ctrl+Shift+V 非原生粘贴快捷键，Flutter TextField
          不拦截 → 无双重插入风险，单行 Markdown 也能被剥离）
        - 仅编辑态生效（cursor_li is not None）
        """
        await asyncio.sleep(0.05)
        actions = self._actions_ref.current
        if actions is None:
            return
        try:
            # 纯文本粘贴仅编辑态（浏览态无光标位置）
            if actions.cursor_li is None:
                return
            clipboard = self._clipboard_ref.current
            if clipboard is None:
                return
            try:
                text = await clipboard.get()
            except Exception:
                return
            if not text:
                return
            try:
                actions.handle_paste_plain(text, self._paste_old_draft.current)
            except Exception:
                return
        finally:
            self._end_paste(actions)

    async def _do_multi_cursor_paste_plain(self) -> None:
        """多光标 Ctrl+Shift+V：纯文本粘贴到所有光标。

        先 strip_markdown 剥离语法，再走 paste_to_multi_cursors_plain 智能分配。
        不触发图片粘贴（纯文本模式）。
        """
        await asyncio.sleep(0.05)
        actions = self._actions_ref.current
        if actions is None:
            return
        try:
            clipboard = self._clipboard_ref.current
            if clipboard is None:
                return
            try:
                text = await clipboard.get()
            except Exception:
                return
            if not text:
                return
            try:
                actions.paste_to_multi_cursors_plain(text)
            except Exception:
                return
        finally:
            self._end_paste(actions)
