"""外部链接打开：统一走 flet 1.2 的 `UrlLauncher` 服务（系统默认浏览器）。

背景：当前 flet 已移除旧的 `page.launch_url(...)`，改由 `UrlLauncher` 服务承担
（`await launcher.launch_url(url)`）。全应用的「在浏览器中打开」——编辑器超链接
Ctrl+左键、设置「关于」页外链、帮助菜单——统一走这里，避免各自拼 flet API，也把
「无页面上下文 / 启动失败」的异常挡在点击链路之外（点击处理不因打开失败而中断）。

- 每个页面复用一个 `UrlLauncher` 实例：它是 Service，构造时自动注册进当前页面；
  每次点击都新建会在 page 的 ServiceRegistry 里多挂一份、多发一次补丁。
- `open_url` 只负责调度（`page.run_task`），不阻塞点击处理。
"""

from __future__ import annotations

import logging
import weakref

import ui

log = logging.getLogger(__name__)

_launcher = None
_launcher_page_ref: weakref.ReferenceType | None = None


def _new_launcher():
    """构造 UrlLauncher 服务（测试可替换为桩）。"""
    return ui.UrlLauncher()


def _launcher_for(page):
    """取该 page 的 UrlLauncher（没有 / 换了 page 则新建一个）。"""
    global _launcher, _launcher_page_ref
    same_page = False
    if _launcher_page_ref is not None:
        try:
            same_page = _launcher_page_ref() is page
        except Exception:
            same_page = False
    if _launcher is None or not same_page:
        _launcher = _new_launcher()
        try:
            _launcher_page_ref = weakref.ref(page)
        except TypeError:
            _launcher_page_ref = None
    return _launcher


async def _launch(launcher, target: str) -> None:
    """真正的打开动作（单独拆出便于测试直接 await）。"""
    try:
        await launcher.launch_url(target, web_only_window_name="_blank")
    except Exception:
        log.debug("在系统浏览器打开链接失败 url=%s", target, exc_info=True)


def open_url(url: str) -> bool:
    """在系统默认浏览器打开链接（异步调度，不阻塞）。返回是否已交给浏览器。

    空链接 / 拿不到当前页面 / 调度失败 → False（静默，不打断调用方的点击处理）。
    """
    target = (url or "").strip()
    if not target:
        return False
    try:
        page = ui.context.page
    except Exception:
        page = None
    if page is None:
        return False
    try:
        launcher = _launcher_for(page)
    except Exception:
        # Service 构造同样可能因 flet API 变更 / 当前无页面上下文而失败：
        # 与调度、launch_url 失败一样挡在点击链路之外，不让点击回调被带崩。
        log.debug("创建 UrlLauncher 失败 url=%s", target, exc_info=True)
        return False
    try:
        page.run_task(_launch, launcher, target)
    except Exception:
        log.debug("调度外链打开失败 url=%s", target, exc_info=True)
        return False
    return True
