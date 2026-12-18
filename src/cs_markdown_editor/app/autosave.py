"""自动保存：间隔触发（Typora 风格）。

由 _backup_controller 启动定时器，每 auto_save_interval 分钟扫描全部
脏标签并写入原文件；窗口失焦/最小化时由控制器即时触发一次。

依赖项：
- app._tab_helpers（tab_is_dirty / tab_paths）
- ui（Ref 类型注解）

对外接口：
- autosave_enabled_for(settings, tab)：自动保存是否对该标签生效
- autosave_all_dirty(ctx)：异步调度所有脏标签的保存
- autosave_all_dirty_sync(ctx, indices)：同步保存脏标签（关闭/切换/退出
  等需要即时落盘的场景）
- autosave_on_switch_enabled(settings)：切换/关闭文档自动保存开关
- AutosaveContext：依赖注入容器
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import ui

from cs_markdown_editor.app._tab_helpers import Tab, tab_is_dirty, tab_paths

log = logging.getLogger(__name__)


def autosave_enabled_for(
    settings: dict[str, Any], tab: Tab | None, *, force: bool = False
) -> bool:
    """自动保存是否对该标签生效：需开启 auto_save 且标签有可写路径。

    对比标签任一侧有路径即生效；普通标签需有 file_path。
    force=True 时跳过 auto_save 开关检查（用于窗口失焦即时保存，
    该功能独立于定时自动保存开关）。
    """
    if not force and not settings.get("auto_save", False):
        return False
    if not tab:
        return False
    return bool(tab_paths(tab))


@dataclass(slots=True)
class AutosaveContext:
    """自动保存上下文：注入闭包依赖，避免调度协程捕获渲染期快照。

    - settings：当前设置（含 auto_save 开关与 auto_save_interval 间隔）
    - page_ref：ft.Ref，指向 page 对象（用于 run_task 调度协程）
    - tabs_ref：ft.Ref，指向最新 tabs 列表
    - save_doc_fn：异步保存回调，签名为 async (tab_index: int) -> bool
    - set_status_fn：状态栏消息推送 (msg, kind) -> None
    - save_doc_sync_fn：同步保存回调 (tab_index: int) -> bool，供
      autosave_all_dirty_sync 在关闭/切换/退出等需要即时落盘的场景调用
    """

    settings: dict[str, Any]
    page_ref: ui.Ref
    tabs_ref: ui.Ref
    save_doc_fn: Callable[[int], Any]
    set_status_fn: Callable[[str, str], None] | None = None
    save_doc_sync_fn: Callable[[int], Any] | None = None


def autosave_on_switch_enabled(settings: dict[str, Any]) -> bool:
    """切换/关闭文档自动保存是否开启：需 auto_save 主开关 + auto_save_on_switch。"""
    return bool(
        settings.get("auto_save", False)
        and settings.get("auto_save_on_switch", True)
    )


def _dirty_tab_indices(
    ctx: AutosaveContext,
    *,
    force: bool = False,
    indices: list[int] | tuple[int, ...] | range | None = None,
):
    """产出待保存标签下标：脏 + 可自动保存 + 共享 document 只取一个。

    同步/异步两条保存路径共用此筛选器，避免"去重规则"在两处漂移。
    `indices=None` 扫描全部标签，显式范围用于关闭/切换时只保存涉及的标签。
    """
    ts = ctx.tabs_ref.current or []
    if indices is None:
        indices = range(len(ts))
    seen_docs: set[int] = set()
    for i in indices:
        if not (0 <= i < len(ts)):
            continue
        tab = ts[i]
        if not (tab_is_dirty(tab) and autosave_enabled_for(ctx.settings, tab, force=force)):
            continue
        doc = tab.get("document")
        if tab.get("type") != "diff" and doc is not None:
            if id(doc) in seen_docs:
                continue
            seen_docs.add(id(doc))
        yield i


def autosave_all_dirty(ctx: AutosaveContext, *, force: bool = False) -> int:
    """扫描 tabs_ref，对所有脏且可自动保存的标签异步触发 save_doc。

    返回本次触发的标签数量（仅调度，不等待完成）。调度通过 page.run_task
    异步执行，避免阻塞调用方。save_doc 内部已实现原子写入 + 覆盖前备份 +
    写入失败兜底，此处仅负责筛选与调度。

    force=True 时跳过 auto_save 开关检查，并向 save_doc 透传 force=True
    跳过外部修改检测（用于窗口失焦即时保存：该场景需静默保存，不应弹
    确认对话框阻塞流程；外部修改检测留待用户主动保存时触发）。
    """
    page = ctx.page_ref.current
    if page is None:
        return 0
    if not force and not ctx.settings.get("auto_save", False):
        return 0
    triggered = 0
    for i in _dirty_tab_indices(ctx, force=force):
        # force=True 时透传给 save_doc，跳过外部修改检测的对话框
        page.run_task(ctx.save_doc_fn, i, force)
        triggered += 1
    if triggered and ctx.set_status_fn is not None:
        ctx.set_status_fn("已自动保存", "success")
    if triggered:
        log.debug("异步自动保存已调度 %d 个标签", triggered)
    return triggered


def autosave_all_dirty_sync(
    ctx: AutosaveContext,
    *,
    force: bool = False,
    indices: list[int] | tuple[int, ...] | range | None = None,
) -> int:
    """同步扫描并保存脏标签（关闭/切换/退出等需要即时落盘的场景）。

    与 autosave_all_dirty 的区别：同步阻塞执行（写盘完成后才返回），调用方
    可立即读取更新后的 dirty 标记继续流程——如关闭文档前先自动保存，保存成功
    的标签干净后直接关闭，无需弹确认框。

    indices 限制扫描范围（关闭/切换时只需保存涉及的标签）；None 扫描全部。
    force=True 时跳过 auto_save 开关检查（程序退出等场景）。
    实际写盘委托 ctx.save_doc_sync_fn（同步原子写入，无对话框）；未注入该
    回调时返回 0（防御性）。返回本次成功保存的标签数量。
    """
    if not force and not ctx.settings.get("auto_save", False):
        return 0
    if ctx.save_doc_sync_fn is None:
        return 0
    triggered = 0
    for i in _dirty_tab_indices(ctx, force=force, indices=indices):
        try:
            if ctx.save_doc_sync_fn(i, force=True):
                triggered += 1
        except Exception:
            # 单个标签失败不影响其余标签，但必须留痕（否则「退出没保存」无从查起）
            log.warning("同步自动保存标签失败 tab_index=%s（继续其余标签）", i, exc_info=True)
            continue
    return triggered
