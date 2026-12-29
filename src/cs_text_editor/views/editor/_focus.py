"""聚焦工厂（从 views/editor.py 闭包抽取）。

闭包组：_focus_cursor_field / _take_document_focus / _focus_math_field

跨组依赖（通过 ctx 装配槽，调用时读取）：
- cursor_li / cursor_field_ref（cursor 组共享 state/ref）
- math_focus_li / math_field_ref（math 组共享 state/ref）
- ensure_visible / line_heights_ref（scroll 组）：ListView 懒构建下视口外行
  未挂载，需滚动使其可见后重试聚焦
- native_input_ref（App 的外部输入焦点域 ref）：非空且持 token 时，键盘焦点
  在文档搜索框 / 侧边栏搜索框 / 对话框上

焦点域闸门（两种聚焦请求，语义不同）：
- `_focus_cursor_field`（effect 驱动：cursor_li / nav_seq / focus_seq / 换行变化）：
  「光标变了顺手聚焦」。外部输入框持焦时直接 return——否则在文档搜索框里按
  Enter 跳下一个匹配后，焦点被抢回编辑器，后续输入 / Backspace 会打进文档
  （看起来就是“搜索时编辑异常”）。
- `_take_document_focus`（动作入口 EditorActions.focus_document）：
  「明确把焦点交给编辑器」——先 release_foreign_focus 收回焦点域再聚焦。
  搜索框 Esc / 点击搜索结果 / 大纲点击都走这条。

ListView 懒构建下的聚焦策略：
- build_controls_on_demand=True 时视口外的行未挂载到 Flutter 侧，cursor
  TextField 控件对象虽在渲染期已创建（cursor_field_ref.current 非 None），
  但 focus() 对未挂载控件静默无效。
- _focus_cursor_field 用「延迟重试」：先即时聚焦，未命中（行未构建）则等待
  外部滚动（nav/tap/jump_to 已调 ensure_visible/safe_scroll_to）构建目标行；
  仍未命中时主动调 ensure_visible（覆盖 undo/redo 无滚动场景）再重试。
  用 line_heights 缓存是否有实测高度判断行是否已构建。
- ensure_visible 仅在光标不可见时滚动，对已可见行（jump_to 已滚到顶部）空操作，
  避免与外部 to_top 滚动冲突。

依赖项：
- asyncio（重试间隔 sleep）
- contextlib（suppress 异常静默）
"""

import asyncio
import contextlib

from cs_text_editor.views.editor._contracts import FocusEnv
from cs_text_editor.views.native_scope import foreign_focus_active, release_foreign_focus


def build_focus(ctx: FocusEnv):
    """构造聚焦闭包组。

    返回 dict[str, Callable]：
    focus_cursor_field / focus_math_field
    """

    async def _focus_cursor_field():
        if ctx.cursor_li is None:
            return
        # 键盘焦点在外部输入框（文档搜索框 / 侧边栏搜索框 / 对话框）上时，程序化
        # 光标移动（文档搜索 Enter 跳下一个匹配、大纲 / 搜索结果跳转等）**不抢
        # 焦点**：否则焦点被拉回编辑器，后续输入 / Backspace 会打进文档而不是
        # 搜索框，Backspace 也可能落在空的 IME 镜像框里看起来毫无反应。
        # 用户点击编辑区时由 _cursor._on_tap_line 先释放外部焦点域，不在此列。
        if foreign_focus_active(ctx.native_input_ref):
            return
        # 即时聚焦（行已挂载时直接生效）
        await _try_focus()
        if _line_built():
            return
        # 行未构建：先等待外部滚动（nav/tap/jump_to 的 ensure_visible/safe_scroll_to）
        # 完成构建，再重试。避免与外部 to_top 滚动并发冲突。
        await asyncio.sleep(0.12)
        await _try_focus()
        if _line_built():
            return
        # 仍未构建：undo/redo 等无外部滚动场景，主动滚动使其可见后重试
        if ctx.ensure_visible is not None:
            with contextlib.suppress(Exception):
                ctx.ensure_visible(ctx.cursor_li)
            await asyncio.sleep(0.15)
            await _try_focus()
            if _line_built():
                return
            # 最后一次重试（长行两步滚动可能需更久）
            with contextlib.suppress(Exception):
                ctx.ensure_visible(ctx.cursor_li)
            await asyncio.sleep(0.15)
            await _try_focus()

    async def _take_document_focus():
        """动作入口（EditorActions.focus_document）：先收回外部焦点域再聚焦。

        与 effect 驱动的 `_focus_cursor_field` 区别：后者是「光标变了顺手聚焦」，
        外部输入框（文档搜索框 / 侧边栏搜索框）持焦时必须让位，否则在搜索框里
        按 Enter 跳匹配后焦点被抢回编辑器；本函数是「明确要求把焦点交给编辑器」
        （搜索框 Esc / 点击搜索结果 / 命令式请求），先把焦点域收回再聚焦。
        """
        release_foreign_focus(ctx.native_input_ref)
        await _focus_cursor_field()

    async def _try_focus():
        field = ctx.cursor_field_ref.current
        if field is not None:
            with contextlib.suppress(Exception):
                await field.focus()

    def _line_built() -> bool:
        """目标行是否已构建（line_heights 缓存有实测高度 > 0）。"""
        li = ctx.cursor_li
        if li is None:
            return False
        cache = ctx.line_heights_ref.current
        return cache.get(li, 0.0) > 0

    async def _focus_math_field():
        if ctx.math_focus_li is not None and ctx.math_field_ref.current is not None:
            with contextlib.suppress(Exception):
                await ctx.math_field_ref.current.focus()

    return {
        "focus_cursor_field": _focus_cursor_field,
        "take_document_focus": _take_document_focus,
        "focus_math_field": _focus_math_field,
    }
