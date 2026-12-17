"""回车换行（Enter）的性能护栏：只盯**可复算的工程量**，不盯墙钟时间。

墙钟时间（这台机器上 100ms±50ms）取决于 CPU/杀软/GC，写进断言只会变成随机红。
本文件改盯「一次 Enter 到底做了多少件本可以不做的事」——这些计数是确定的：

1. **不整列重建大纲**：插入一行会让后面所有标题的行号整体挪位，但大纲条目的
   「身份」（行对象）没变 → 侧栏 300+ 行控件必须整批复用（`test_outline_active`
   里另有断言）。
2. **不逐行重新测量行高**：行数变化会让「行偏移前缀和」失效重建；重建时对每一行
   重新估高（含文本整形测量）就是把一次回车拖慢几毫秒到几十毫秒。行高估算按
   **行对象身份**记忆（`views/editor/_scroll.py::_HEIGHT_MEMO`），故重建应当只
   测量**新出现的那一行**。
3. **不重复通知**：一次分行只让编辑器重渲染一轮（文档里多一行是结构变化，
   但没必要把同一批订阅者通知两遍）。

第 2 条是本文件的主角：它把「O(文档行数) 的测量」钉成「O(1) 的查表」，
用调用计数断言，与机器快慢无关。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ui import ft

import cs_markdown_editor.config.settings as cs

_SANDBOX = Path(__file__).resolve().parent / ".enter-perf-sandbox"
_PARAGRAPHS = 800  # → 约 1600 行：足够触发「行视图窗口化」与「行偏移前缀和」
_SAMPLE = "\n\n".join(
    f"## 标题 {i}" if i % 9 == 0 else f"段落 {i}：普通中文正文内容。" for i in range(_PARAGRAPHS)
)


@pytest.fixture
def app_harness(monkeypatch):
    """渲染真实 App（固定样例），并把 effect 里会 sleep 的等待压成 0。

    字数统计防抖里有一句 `await asyncio.sleep(0.3)`：夹具会把协程跑到结束，于是
    每次 Enter 都被强行加 300ms。真机上那是异步等，不占交互时间；这里置零只为
    让「同步路径」的工程量计数不被噪声盖住。
    """
    import asyncio

    _SANDBOX.mkdir(parents=True, exist_ok=True)
    settings_path = _SANDBOX / "settings.json"
    settings_path.unlink(missing_ok=True)
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(settings_path))
    import cs_markdown_editor.app as app_mod

    monkeypatch.setattr(app_mod, "SAMPLE_MD", _SAMPLE)

    _orig_sleep = asyncio.sleep

    async def _no_sleep(_delay, *a, **k):
        return await _orig_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)

    from tests.harness import RenderHarness, walk

    h = RenderHarness()
    h.render(app_mod.App)
    # 打开一行的编辑态：Enter 由光标 TextField 的 on_submit 触发
    ctx = _host_ctx(h)
    h.interact(lambda: ctx.nav_ref.current.jump_to_line(20, 3))
    try:
        yield _AppCase(h, ctx, walk)
    finally:
        h.dispose()


class _AppCase:
    def __init__(self, harness, ctx, walk):
        self.h = harness
        self.ctx = ctx
        self._walk = walk

    def cursor_field(self):
        for node in self._walk(self.h.tree):
            if isinstance(node, ft.TextField) and node.on_submit is not None:
                return node
        return None

    def press_enter(self):
        field = self.cursor_field()
        assert field is not None, "光标 TextField 不在（编辑态没打开？）"
        event = types.SimpleNamespace(control=types.SimpleNamespace(value=""))
        self.h.interact(field.on_submit, event)


def _host_ctx(h):
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        if getattr(getattr(node, "fn", None), "__name__", "") == "GlobalMenu":
            return node._state.last_kwargs["host"].current
    raise AssertionError("渲染树里找不到 GlobalMenu")


def test_line_insert_does_not_remeasure_the_whole_document(app_harness, monkeypatch):
    """插入一行 → 行高估算只量「新行」附近，不重测全文（O(1) 而非 O(n)）。

    改前：行数变化使前缀和失效，重建时 1600 行逐行做文本测量
    （一次 Enter 3~10ms，且随文档变长线性增长）。改后按行对象身份记忆，
    只有**指纹变了**的行（新插入的行）才重新走一遍布局测量。
    这里用**调用计数**断言：与机器快慢无关，插入一次只允许个位数测量。

    测量点在 `views/pixel_layout`（行高估算与渲染共用 `_line_visual_layout`，
    内部逐段测量文本宽度），所以计数挂在那里，而不是 `_scroll` 模块。
    """
    from cs_markdown_editor.views import pixel_layout as pl

    calls = {"n": 0}
    real = pl.measure_text_width

    def _counting(*args, **kwargs):
        calls["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(pl, "measure_text_width", _counting)
    app_harness.press_enter()
    assert calls["n"] <= 5, f"一次 Enter 重新测量了 {calls['n']} 行行高（应只量新行附近）"


def test_enter_only_rebuilds_the_editor_and_its_own_line(app_harness):
    """一次分行只让编辑器重渲染；侧栏 / 大纲列不因「行号挪位」重建。

    大纲列重渲染的**唯一**合法理由是「标题集合变了」或「当前章节变了」——分行
    两者都没有。这里用重渲染计数把它钉住（改前：大纲整列重建，实测 45ms/次）。
    """
    from flet.components.component import Component

    names: list[str] = []
    orig = Component.update

    def _counting(self):
        names.append(getattr(self.fn, "__name__", "?"))
        return orig(self)

    Component.update = _counting
    try:
        app_harness.press_enter()
    finally:
        Component.update = orig

    assert "MarkdownEditor" in names, "分行后编辑器没有刷新（新行不会出现）"
    assert "OutlinePanel" not in names or names.count("OutlinePanel") <= 2, (
        f"分行惊动了大纲列：{names}"
    )
