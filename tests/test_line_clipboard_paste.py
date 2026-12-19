"""整行复制 / 整行剪切后的「整行粘贴」测试（VSCode 式整行行为）。

需求：Ctrl+C（整行复制）、Ctrl+X（整行剪切）后粘贴，应把整行插到光标所在
整行之前，而不是粘贴在光标处把当前行劈开。

约定：整行复制 / 剪切写入剪贴板的内容是「行 raw + 末尾换行」；末尾换行是
整行剪贴板的标记（`split_line_clipboard` 判定）。`handle_paste` 检测到后把
整行插到光标所在行之前，光标留在原来那行（被新行推到下方）、列位置不变。
"""

import asyncio
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cs_markdown_editor.models.document import BlockType, Document
from cs_markdown_editor.views._editor_helpers import split_line_clipboard
from cs_markdown_editor.views.editor._clipboard import build_clipboard
from cs_markdown_editor.views.editor._cursor import build_cursor
from tests.test_paste import _make_ctx, _para_line

# ---------------- 整行剪贴板判定（纯函数） ----------------

def test_line_clipboard_detection():
    assert split_line_clipboard("abc\n") == ["abc"]
    assert split_line_clipboard("a\nb\n") == ["a", "b"]
    # 空行整行：只含换行
    assert split_line_clipboard("\n") == [""]
    # 不以换行结尾 → 不是整行剪贴板
    assert split_line_clipboard("abc") is None
    assert split_line_clipboard("a\nb") is None
    assert split_line_clipboard("") is None
    # Windows 剪贴板换行归一化
    assert split_line_clipboard("a\r\nb\r\n") == ["a", "b"]


# ---------------- 粘贴：整行剪贴板插到光标所在行之前 ----------------

def test_line_clipboard_paste_inserts_line_before_cursor_line():
    doc = Document(lines=[_para_line("first"), _para_line("hello world"), _para_line("last")])
    # 光标在 "hello world" 中间（列 5）
    ctx, calls = _make_ctx(doc, cursor_li=1, base=5, paste_active=True)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("## 新标题\n")

    # 整行插到光标所在行之前；当前行不被劈开
    assert [line.raw for line in doc.lines] == ["first", "## 新标题", "hello world", "last"]
    assert doc.lines[1].block_type == BlockType.HEADING
    # 光标留在原来的行上（被新行推到下方），列位置不变
    assert ("set_cursor_li", 2) in calls
    assert ("set_cursor_off", 5) in calls
    assert ctx.paste_in_progress_ref.current is False


def test_line_clipboard_multi_lines_insert_in_order_before_cursor_line():
    doc = Document(lines=[_para_line("A"), _para_line("B")])
    ctx, calls = _make_ctx(doc, cursor_li=1, base=0, paste_active=True)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("X\nY\n")

    assert [line.raw for line in doc.lines] == ["A", "X", "Y", "B"]
    assert ("set_cursor_li", 3) in calls
    assert ("set_cursor_off", 0) in calls


def test_line_clipboard_empty_line_insets_blank_line_before():
    doc = Document(lines=[_para_line("A"), _para_line("B")])
    ctx, calls = _make_ctx(doc, cursor_li=1, base=1, paste_active=True)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("\n")

    assert [line.raw for line in doc.lines] == ["A", "", "B"]
    assert ("set_cursor_li", 2) in calls


def test_normal_paste_without_trailing_newline_still_inserts_at_cursor():
    """回归护栏：不以换行结尾的普通文本仍在光标处插入（不触发整行粘贴）。"""
    doc = Document(lines=[_para_line("hello world")])
    ctx, _calls = _make_ctx(doc, cursor_li=0, base=5, paste_active=True)
    handle_paste = build_cursor(ctx)["handle_paste"]

    handle_paste("XY")

    assert [line.raw for line in doc.lines] == ["helloXY world"]


# ---------------- 整行复制 / 整行剪切写入剪贴板的口径 ----------------

class _FakeClipboard:
    def __init__(self):
        self.value = None

    async def set(self, text):
        self.value = text


class _FakeRef:
    def __init__(self, current=None):
        self.current = current


def _make_clipboard_ctx(document, cursor_li):
    calls = []
    clip = _FakeClipboard()

    def set_cursor(li, off=0, **kw):
        calls.append(("set_cursor", li, off))

    return types.SimpleNamespace(
        document=document,
        cursor_li=cursor_li,
        cursor_line=cursor_li,
        cursor_base=lambda raw_len=None: 0,
        clipboard_ref=_FakeRef(clip),
        outward_sel_ref=_FakeRef(None),
        selection_text_ref=_FakeRef(""),
        raw_mode=False,
        nav_seq=0,
        undo_push_pending=_FakeRef(False),
        push_history=lambda: calls.append("push_history"),
        mark_dirty=lambda: calls.append("mark_dirty"),
        set_cursor=set_cursor,
        set_cursor_li=lambda li: calls.append(("set_cursor_li", li)),
        set_cursor_line=lambda li: calls.append(("set_cursor_line", li)),
        set_nav_seq=lambda n: calls.append(("set_nav_seq", n)),
        set_outward_sel=lambda v: None,
        delete_raw_range=lambda *a: calls.append("delete_raw_range"),
        apply_inline_format=lambda *a: None,
        insert_inline_at=lambda *a: None,
    ), clip, calls


def test_copy_current_line_writes_raw_plus_newline():
    doc = Document(lines=[_para_line("A"), _para_line("## 标题"), _para_line("C")])
    ctx, clip, calls = _make_clipboard_ctx(doc, cursor_li=1)
    copy_current_line = build_clipboard(ctx)["copy_current_line"]

    asyncio.run(copy_current_line())

    # 「行 raw + 末尾换行」= 整行剪贴板标记
    assert clip.value == "## 标题\n"
    # 复制不改文档、不入历史
    assert [line.raw for line in doc.lines] == ["A", "## 标题", "C"]
    assert "push_history" not in calls


def test_cut_current_line_writes_raw_plus_newline_and_deletes_line():
    doc = Document(lines=[_para_line("A"), _para_line("B"), _para_line("C")])
    ctx, clip, calls = _make_clipboard_ctx(doc, cursor_li=1)
    cut_current_line = build_clipboard(ctx)["cut_current_line"]

    asyncio.run(cut_current_line())

    assert clip.value == "B\n"
    assert [line.raw for line in doc.lines] == ["A", "C"]
    assert "push_history" in calls

# ---------------- 快捷键路由：编辑态 Ctrl+C → 整行复制 ----------------

def test_edit_mode_ctrl_c_schedules_copy_current_line():
    from tests.test_key_bindings import evt, make_actions, make_dispatcher

    calls: list = []
    actions = make_actions(calls, cursor_li=1, cursor_off=2)

    async def _copy_line():
        calls.append("copy_current_line")

    actions.copy_current_line = _copy_line
    d, _app, fake_page = make_dispatcher(actions, [])
    d.handle(evt("c", ctrl=True))

    assert any(fn == d._do_copy_current_line for fn, _ in fake_page.tasks)
    assert actions.cut_current_line is not None  # 对照：cut 走原有任务
    # 浏览态 Ctrl+C 仍走 SelectionArea 路径（_do_copy），不调度整行复制
    actions_browse = make_actions([], cursor_li=None)

    async def _set_data():
        pass

    actions_browse.copy_current_line = _set_data
    d2, _app2, fake_page2 = make_dispatcher(actions_browse, [])
    d2.handle(evt("c", ctrl=True))
    assert any(fn == d2._do_copy for fn, _ in fake_page2.tasks)
    assert not any(fn == d2._do_copy_current_line for fn, _ in fake_page2.tasks)


# ---------------- App 级接线：EditorActions.copy_current_line + 整行粘贴 ----------------

def test_app_wiring_copy_current_line_and_paste_line(monkeypatch, tmp_path):
    import time

    import cs_markdown_editor.config.settings as cs
    from cs_markdown_editor.app import App
    from tests.harness import RenderHarness, walk

    monkeypatch.setattr(cs, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    doc_path = tmp_path / "doc.md"
    doc_path.write_text("first\n## 标题\nlast", encoding="utf-8")

    h = RenderHarness()
    try:
        h.render(App)
        for _ in range(5):
            time.sleep(0.05)
            h.pump()
        ctx = None
        for node in walk(h.tree):
            if type(node).__name__ == "Component":
                ref = node._state.last_kwargs.get("host")
                if ref is not None and getattr(ref, "current", None) is not None:
                    ctx = ref.current
                    break
        assert ctx is not None

        h.interact(lambda: ctx.open_file_by_path(str(doc_path)))
        for _ in range(10):
            time.sleep(0.05)
            h.pump()
        actions = ctx.nav_ref.current
        assert actions is not None
        assert actions.copy_current_line is not None, "EditorActions 未接线 copy_current_line"

        h.interact(lambda: actions.jump_to_line(1, 3))
        for _ in range(5):
            time.sleep(0.05)
            h.pump()
        actions = ctx.nav_ref.current  # 重渲染后是新的 EditorActions 快照
        assert actions.cursor_li == 1

        class _FakeClip:
            def __init__(self):
                self.value = None

            async def set(self, text):
                self.value = text

            async def get(self):
                return self.value

        clip = _FakeClip()
        ctx.clipboard_holder.current = clip
        asyncio.run(actions.copy_current_line())
        assert clip.value == "## 标题\n", "整行复制应把「行 raw + 换行」写入剪贴板"

        doc = ctx.cur_tab_fn()["document"]
        h.interact(lambda: actions.handle_paste(clip.value))
        for _ in range(5):
            time.sleep(0.05)
            h.pump()
        assert [line.raw for line in doc.lines] == ["first", "## 标题", "## 标题", "last"]
        assert ctx.nav_ref.current.cursor_li == 2
    finally:
        h.dispose()


def test_line_clipboard_paste_plain_also_inserts_whole_line_before():
    """Ctrl+Shift+V（纯文本粘贴）同样按整行粘贴：剥离语法后插到光标行之前。"""
    doc = Document(lines=[_para_line("A"), _para_line("B")])
    ctx, calls = _make_ctx(doc, cursor_li=1, base=1, paste_active=True)
    handle_paste_plain = build_cursor(ctx)["handle_paste_plain"]

    handle_paste_plain("## 标题\n")

    assert [line.raw for line in doc.lines] == ["A", "标题", "B"]
    assert ("set_cursor_li", 2) in calls
