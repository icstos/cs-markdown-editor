"""非编辑器原生输入框的焦点跟踪（快捷键「焦点域」门控）。

KeyDispatcher 依据「当前键盘焦点属于谁」决定快捷键作用域：
- 编辑器自己的输入面（光标 TextField / 原文 TextField / 代码块 / 表格等岛屿）
  → 编辑器域，文档编辑 / 选区 / 导航 / 剪贴板快捷键正常生效；
- 其余任何原生输入框（文档内搜索/替换浮层、侧边栏全局搜索/替换/过滤框、
  文件操作对话框输入、Git 面板提交框等）→ 外部输入域，文档层快捷键一律不消费、
  交原生输入框自己处理。典型场景：焦点在搜索框时按 Ctrl+A 应只全选搜索框文本，
  不再误全选 / 误改编辑器文档。

实现：每个外部输入框创建时调用 :func:`native_focus_hooks` 生成一对
on_focus / on_blur 闭包（每个输入框独立 token）：
- on_focus：shared_ref.current = token（进入外部输入域），并记下本次聚焦的
  控件（供 :func:`release_foreign_focus` 在「编辑器抢回焦点」时主动 blur）；
- on_blur：仅当 shared_ref.current 是本输入框的 token 时才清空——防止
  A→B 焦点切换时「B.on_focus 先于 A.on_blur」的竞态把 B 误清空。

**具名域（domain）**：传 ``name`` 时 token 用该字符串而不是匿名 ``object()``，
让 KeyDispatcher 能进一步分辨「焦点在哪个输入框里」：
- :data:`DOMAIN_DOC_SEARCH` / :data:`DOMAIN_DOC_REPLACE`：文档内搜索 / 替换浮层
  （Enter/Shift+Enter 下一个/上一个、Esc 关闭、Alt+Enter 替换当前…）；
- :data:`DOMAIN_GLOBAL_SEARCH` / :data:`DOMAIN_GLOBAL_REPLACE`：侧边栏全局搜索 /
  替换输入框（Enter/Shift+Enter 跳转匹配、Esc 交还焦点给编辑器）；
- :data:`DOMAIN_GIT_COMMIT`：Git 提交框（Ctrl+Enter 提交）；
- :data:`DOMAIN_FILE_RENAME`：文件树行内重命名（Esc 取消）。
匿名 token 仍是 ``object()``，历史调用点行为不变。

**焦点交还（编辑器抢回焦点）**：编辑器在任何点击 / 聚焦入口都会调用
:func:`release_foreign_focus`（由 App 的 on_editor_focus 链路触发）：
清空外部 token 并让最后聚焦的原生输入框失焦——不能只依赖 on_blur，
Flet 里控件被隐藏 / 卸载 / 重建时 on_blur 可能不补发，残留 token 会让
后续 Backspace / Ctrl+Z 等编辑器快捷键被外部域门控静默吞掉。
"""

import contextlib
from collections.abc import Callable

import ui

#: 文档内搜索输入框（Ctrl+F 浮层搜索词）
DOMAIN_DOC_SEARCH = "doc_search"
#: 文档内替换输入框（Ctrl+H 浮层替换词）
DOMAIN_DOC_REPLACE = "doc_replace"
#: 文档内搜索 / 替换浮层的两个输入框（同属一个焦点语义族）
DOC_SEARCH_DOMAINS = frozenset({DOMAIN_DOC_SEARCH, DOMAIN_DOC_REPLACE})

#: 侧边栏全局搜索输入框（Ctrl+Shift+F）
DOMAIN_GLOBAL_SEARCH = "global_search"
#: 侧边栏全局替换输入框（Ctrl+Shift+H 展开）
DOMAIN_GLOBAL_REPLACE = "global_replace"
#: 侧边栏全局搜索 / 替换输入框（同属一个焦点语义族）
GLOBAL_SEARCH_DOMAINS = frozenset({DOMAIN_GLOBAL_SEARCH, DOMAIN_GLOBAL_REPLACE})
#: 侧边栏文件树过滤输入框
DOMAIN_SIDEBAR_FILTER = "sidebar_filter"

#: Git 面板提交框的焦点域名（KeyDispatcher 据此放行 Ctrl+Enter 提交）
DOMAIN_GIT_COMMIT = "git_commit"

#: 文件树行内重命名输入框的焦点域名（KeyDispatcher 据此把 Esc 路由为「取消重命名」）
DOMAIN_FILE_RENAME = "file_rename"

#: 每个焦点域 ref 最近一次聚焦的原生控件（id(ref) → control）。
#: 只用于 release_foreign_focus 主动 blur；不用 ref 属性保存是因为测试替身
#: Ref 可能带 __slots__（不允许动态属性）。
_LAST_FOCUSED: dict[int, object] = {}


def focused_domain(ref) -> str | None:
    """当前外部输入焦点域的具名域名；匿名 token / 无焦点返回 None。"""
    token = getattr(ref, "current", None) if ref is not None else None
    return token if isinstance(token, str) else None


def foreign_focus_active(ref) -> bool:
    """键盘焦点是否在外部（非编辑器）原生输入框上。"""
    return ref is not None and getattr(ref, "current", None) is not None


def release_foreign_focus(ref) -> None:
    """显式释放外部输入焦点域：清 token，并让最后聚焦的原生输入框失焦。

    编辑器抢回焦点（点击编辑区 / 编辑器 TextField 聚焦 / 弹层关闭）时调用：
    - 清 token 让 KeyDispatcher 立即回到编辑器域（Backspace / 快捷键不再被吞）；
    - 主动 ``blur()`` 最后聚焦的输入框：Flutter 里点击 GestureDetector 不会
      自动让 TextField 失焦，不 blur 的话后续打字仍会落进搜索框。
    """
    if ref is None:
        return
    ref.current = None
    ctrl = _LAST_FOCUSED.pop(id(ref), None)
    if ctrl is None:
        return
    blur = getattr(ctrl, "blur", None)
    if blur is None:
        return
    try:
        page = ui.context.page
    except Exception:
        page = None
    if page is None:
        return
    with contextlib.suppress(Exception):
        page.run_task(blur)


def clear_native_focus(ref) -> None:
    """显式清空外部输入焦点域 token（弹层 / 对话框关闭时调用）。

    Flet 里控件被卸载 / visible=False 时不一定补发 on_blur；若只依赖 on_blur，
    重命名输入框 / 文件对话框 / 搜索浮层关闭后 token 会残留 → 后续 Ctrl+B 等
    行内格式快捷键被「外部输入域门控」静默吞掉（用户看到快捷键失效）。
    同时让最后聚焦的控件失焦，避免键盘输入继续落进已关闭的输入框。
    """
    release_foreign_focus(ref)


def native_focus_hooks(
    ref, name: str | None = None
) -> tuple[Callable | None, Callable | None]:
    """为单个原生输入框生成 (on_focus, on_blur) 焦点跟踪闭包。

    ref 为 None（该输入框未接入焦点域跟踪）时返回 (None, None)。
    token 每输入框独立：on_blur 仅当 ref.current 仍指向本输入框 token 才清空。
    name 非空时 token 为具名字符串（供 KeyDispatcher 分辨具体输入框）；
    注意同一具名域的两个输入框必须用不同 name（如搜索 / 替换分开），
    否则 A→B 切换时 A 的 on_blur 会把 B 的 token 误清掉。
    """
    if ref is None:
        return None, None

    token: object = name if name else object()

    def _on_focus(e=None):
        ctrl = getattr(e, "control", None)
        if ctrl is not None:
            _LAST_FOCUSED[id(ref)] = ctrl
        ref.current = token

    def _on_blur(_e=None):
        if ref.current is token:
            ref.current = None
            _LAST_FOCUSED.pop(id(ref), None)

    return _on_focus, _on_blur
