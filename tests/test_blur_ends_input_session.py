"""失焦结束 IME 输入会话测试（修复：切回窗口/点回编辑区时异常选中刚编辑的内容）。

根因：编辑时 cursor TextField 的 value 是 IME 会话的镜像（last_value，如刚输入的
"abc"）。失焦（切到别的软件）后会话仍在，value 仍非空；焦点回来时（窗口激活自动
恢复焦点 / 点回编辑区触发聚焦 effect）Flutter 会把整段 value 选中 → 界面上“先
异常选中刚才编辑的内容”，而不是直接在点击处生成光标。

修复：真实失焦（on_blur，非 suppress）→ `end_input_session(rebuild=False)`：
只清 session / cursor_field_value（Flet diff 把 TextField 的 value 清空），
不递增 nav_seq（不重建 TextField → 不会被聚焦 effect 拉回焦点）。
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cs_text_editor.models.document import Document
from cs_text_editor.views.editor._raw_mode import build_raw_mode


class _Ref:
    def __init__(self, current=None):
        self.current = current


def _make_ctx(suppressed: bool = False):
    calls: list = []
    ctx = types.SimpleNamespace(
        document=Document(lines=[]),
        raw_draft="",
        raw_mode=False,
        selection_text_ref=_Ref(""),
        suppress_blur=_Ref(suppressed),
        cursor_focused_ref=_Ref(True),
        undo_push_pending=_Ref(False),
        on_editor_blur=lambda: calls.append("on_editor_blur"),
        on_editor_focus=lambda: calls.append("on_editor_focus"),
        end_input_session=lambda **kw: calls.append(("end_input_session", kw)),
        completion_cancel=lambda: calls.append("completion_cancel"),
        push_history=lambda: calls.append("push_history"),
        mark_dirty=lambda: calls.append("mark_dirty"),
        set_cursor_li=lambda li: calls.append(("set_cursor_li", li)),
        set_raw_draft=lambda v: calls.append(("set_raw_draft", v)),
        set_raw_mode=lambda v: calls.append(("set_raw_mode", v)),
    )
    return ctx, calls


def test_real_blur_ends_ime_input_session_without_rebuild():
    """真实失焦 → 结束输入会话（rebuild=False，不重建 TextField→不拉回焦点）。"""
    ctx, calls = _make_ctx()
    cb = build_raw_mode(ctx)
    cb["on_blur"]()
    assert ("end_input_session", {"rebuild": False}) in calls
    assert "on_editor_blur" in calls
    assert ctx.suppress_blur.current is False
    # 真实失焦：补全弹层让位 + 记下「未聚焦」（刷新 effect 不再把弹层弹回来）
    assert "completion_cancel" in calls
    assert ctx.cursor_focused_ref.current is False


def test_suppressed_blur_does_not_end_session():
    """编辑器内部点击（suppress_blur）触发的失焦不清会话（内部路径自行处理）。"""
    ctx, calls = _make_ctx(suppressed=True)
    cb = build_raw_mode(ctx)
    cb["on_blur"]()
    assert calls == []
    assert ctx.suppress_blur.current is False


def test_cursor_focus_notifies_editor_focus():
    ctx, calls = _make_ctx()
    ctx.cursor_focused_ref.current = False
    cb = build_raw_mode(ctx)
    cb["on_cursor_focus"]()
    assert calls == ["on_editor_focus"]
    assert ctx.cursor_focused_ref.current is True
