"""文件打开 / 文件切换 的速度护栏（行为断言，不看墙钟）。

背景：打开与切换的耗时几乎全部来自「一次 App 重渲染要重建多少控件」。
本文件把这条路径上的四处**结构性退化**钉成可断言的不变量——任何一处回到
旧写法，对应断言立即变红（不依赖机器快慢，可在 CI 复算）：

1. **切标签不重建全局菜单**（`views/global_menu.py`）
   菜单是 ~150 个控件的固定树，props 里放「当前文件路径」会让「A 文件 → B 文件」
   的每次切标签都判定 props 变化、整棵重建（实测 ~25ms/次）。props 只放
   「有没有文件」这个布尔量：文件→文件命中 memo，未命名 ↔ 文件翻转才重建。
2. **状态消息不进 App state**（`views/status_bar.StatusNotice`）
   「正在打开 / 已打开 / 已保存」走 observable 小对象，只有订阅它的 StatusBar
   重渲染；旧写法每条消息 = 一次 App 整树重渲染（打开文件要推两条）。
3. **侧边栏文件树行控件按 props 复用**（`views/sidebar.py` + `RowCache`）
   App 每次重渲染都会重跑 Sidebar；文件树行若每次重建（30 行 ≈ 600 控件、
   ~100ms，随文件数线性增长），切标签 / 推消息 / 弹对话框都要白付。缓存后
   只有「当前文件高亮」的旧行与新行重建，其余行是**同一个控件对象**。
4. **编辑器首屏窗口按需给**（`views/editor` 的 `_WINDOW_*` + 视口补窗）
   挂载成本 ∝ 首屏构造的行控件数（切标签 / 打开文件都要重新挂载编辑器）。
   首屏只建「常见窗口够用」的 `_WINDOW_INITIAL` 行；视口更高时由
   `on_content_resize` 拿到视口高度后把窗口补到覆盖视口（只增不减）。

另附「一次打开 = 一次渲染」「一次切换 = 一次渲染」的渲染计数断言。
"""

from __future__ import annotations

import os
import sys
import time
import types
from pathlib import Path

import pytest
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
import cs_markdown_editor.views.global_menu as gm
from cs_markdown_editor.app import App
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.views.editor import (
    _WINDOW_INITIAL,
    _WINDOW_MARGIN,
    MarkdownEditor,
)
from cs_markdown_editor.views.editor._scroll import viewport_window_rows
from cs_markdown_editor.views.status_bar import StatusNotice
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".switch-perf-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def _host(h: RenderHarness):
    """取最新 AppContext（GlobalMenu 的 host ref 由 App 每次渲染改写）。"""
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        ref = node._state.last_kwargs.get("host")
        if ref is not None and getattr(ref, "current", None) is not None:
            return ref.current
    raise AssertionError("渲染树里找不到 AppContext（host ref）")


def _menus(h: RenderHarness) -> list:
    return h.find(lambda n: isinstance(n, ft.MenuBar))


def _menu_item(h: RenderHarness, label: str):
    """按文字标签找菜单项。"""
    for node in walk(h.tree):
        if not isinstance(node, ft.MenuItemButton):
            continue
        texts = [
            getattr(c, "value", None)
            for c in getattr(getattr(node, "content", None), "controls", [])
        ]
        if label in texts:
            return node
    return None


def _tree_row(h: RenderHarness, path: str):
    """按 key 找文件树行（拖拽模式下每行最外层 GestureDetector 的 key）。"""
    key = f"tree-{path}"
    for node in walk(h.tree):
        if getattr(node, "key", None) == key:
            return node
    return None


class _AppHarness:
    """渲染真实 App + 渲染计数 + 沙箱设置。"""

    def __init__(self, monkeypatch, *, workspace: Path | None = None):
        sf = _SANDBOX / "settings.json"
        sf.unlink(missing_ok=True)
        monkeypatch.setattr(cs, "SETTINGS_PATH", str(sf))
        import cs_markdown_editor.app as app_mod

        self.mod = app_mod
        self._orig_build = app_mod.build_render
        self.renders = 0
        harness = self

        def counting_build_render(ctx):
            harness.renders += 1
            return harness._orig_build(ctx)

        monkeypatch.setattr(app_mod, "build_render", counting_build_render)
        monkeypatch.setattr(app_mod, "SAMPLE_MD", "")
        self.h = RenderHarness()
        self.h.render(App)
        # 等挂载期后台任务（git 探测 0.12s 去抖 / 文件树扫描）落地：它们回来会各自
        # 触发一次 App 重渲染（菜单 git_ready 变化等），不等就会与断言赛跑。
        self.settle()
        if workspace is not None:
            self.h.interact(
                lambda: _host(self.h).set_settings(
                    {
                        **_host(self.h).settings,
                        "workspace_folder": str(workspace),
                        "sidebar_open": True,
                        "sidebar_panel": "files",
                    }
                )
            )
            self.settle()

    def settle(self, rounds: int = 5, delay: float = 0.1) -> None:
        """等后台线程任务落地并排空渲染队列（睡-排空交替，覆盖 0.12s 去抖）。"""
        for _ in range(rounds):
            time.sleep(delay)
            self.h.pump()

    def open_tab(self, doc, file_path: str | None):
        self.h.interact(
            lambda: _host(self.h).append_and_activate(
                {"document": doc, "file_path": file_path, "dirty": False, "group": 0}
            )
        )

    def switch(self, index: int):
        self.h.interact(lambda: _host(self.h).select_tab(index))

    def close(self):
        self.h.dispose()


@pytest.fixture
def app(monkeypatch):
    a = _AppHarness(monkeypatch)
    try:
        yield a
    finally:
        a.close()


def _md(n: int) -> str:
    return "\n".join(f"段落 {i}：中文内容" for i in range(n))


# ---------------------------------------------------------------------------
# 1. 全局菜单：切标签不重建
# ---------------------------------------------------------------------------


def test_menu_is_reused_when_switching_between_two_files(app):
    """文件 A ↔ 文件 B 切换：菜单 props 不变（都是「有文件」）→ 整棵复用。"""
    a_doc, b_doc = parse_markdown("# A"), parse_markdown("# B")
    app.open_tab(a_doc, str(_SANDBOX / "a.md"))
    app.open_tab(b_doc, str(_SANDBOX / "b.md"))
    before = _menus(app.h)[0]
    app.switch(1)
    after = _menus(app.h)[0]
    assert after is before, "切标签重建了全局菜单（props 里又混进了路径这类每次变的数据）"


def test_menu_rebuilds_when_file_presence_flips(app):
    """未命名 ↔ 有文件：影响「查看当前文件历史」禁用态，必须重建。"""
    a_doc = parse_markdown("# A")
    app.open_tab(a_doc, str(_SANDBOX / "a.md"))
    before = _menus(app.h)[0]
    app.switch(0)  # 未命名空白标签
    after = _menus(app.h)[0]
    assert after is not before, "文件→未命名 翻转后菜单没重建（禁用态会停在旧值）"


def test_menu_has_file_prop_drives_disabled_state(monkeypatch):
    """`has_file` 只控制「查看当前文件历史」的禁用态：True 可用 / False 禁用。"""
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SANDBOX / "gm.json"))
    Path(cs.SETTINGS_PATH).unlink(missing_ok=True)

    def render(has_file: bool):
        host = types.SimpleNamespace(current=None)
        h = RenderHarness()
        try:
            h.render(
                gm.GlobalMenu,
                host=host,
                theme_mode=ft.ThemeMode.LIGHT,
                git_ready=True,
                has_file=has_file,
            )
            return _menu_item(h, "查看当前文件历史")
        finally:
            h.dispose()

    assert render(False).disabled is True
    assert render(True).disabled is False


# ---------------------------------------------------------------------------
# 2. 状态消息：observable 小对象，不触发 App 重渲染
# ---------------------------------------------------------------------------


def test_status_message_does_not_rerender_app(app):
    """推送 / 清空状态消息 → 0 次 App 重渲染；文案出现在状态栏里。"""
    app.renders = 0
    app.h.interact(lambda: _host(app.h).set_status_message("已打开 x.md", "success"))
    assert app.renders == 0, "状态消息又走 App state 了（每条消息 = 一次整树重渲染）"
    texts = [
        n.value for n in walk(app.h.tree)
        if isinstance(n, ft.Text) and isinstance(n.value, str)
    ]
    assert "已打开 x.md" in texts

    app.h.interact(lambda: _host(app.h).set_status_message(None))
    assert app.renders == 0
    texts = [
        n.value for n in walk(app.h.tree)
        if isinstance(n, ft.Text) and isinstance(n.value, str)
    ]
    assert "已打开 x.md" not in texts


def test_status_notice_seq_restarts_timer_and_guards_stale_clear():
    """同文案再次推送也 +1 seq（重启倒计时）；过期计时器不会清掉新消息。"""
    n = StatusNotice()
    n.show("已保存", "success")
    first = n.seq
    n.show("已保存", "success")
    assert n.seq == first + 1
    n.clear(seq=first)  # 旧计时器醒来：seq 已变 → 不清
    assert n.text == "已保存"
    n.clear(seq=n.seq)
    assert n.text == "" and n.kind == "info"


# ---------------------------------------------------------------------------
# 3. 侧边栏文件树：行控件按 props 复用
# ---------------------------------------------------------------------------


def _workspace_files(monkeypatch) -> tuple[Path, list[Path]]:
    ws = _SANDBOX / "ws"
    ws.mkdir(exist_ok=True)
    files = [ws / f"note-{i}.md" for i in range(6)]
    for i, f in enumerate(files):
        f.write_text(f"# note {i}", encoding="utf-8")
    return ws, files


def test_file_tree_rows_are_reused_across_tab_switch(monkeypatch):
    """切标签（同一文件夹的两个文件）→ 未变成当前文件的行是**同一个控件对象**。"""
    ws, files = _workspace_files(monkeypatch)
    a = _AppHarness(monkeypatch, workspace=ws)
    try:
        a.open_tab(parse_markdown(_md(5)), str(files[0]))
        a.open_tab(parse_markdown(_md(5)), str(files[1]))
        # 文件树异步扫描完成后才有行（bump 触发重扫 → 等扫描任务 + 渲染落地）
        a.h.interact(lambda: _host(a.h).bump_fs_version())
        a.settle()
        before = {str(f): _tree_row(a.h, str(f)) for f in files}
        assert all(before.values()), "文件树行没有渲染出来（异步扫描未完成？）"

        a.switch(1)  # 当前文件 note-0 → note-1
        after = {str(f): _tree_row(a.h, str(f)) for f in files}
        unchanged = [str(f) for f in files[2:]]
        for p in unchanged:
            assert after[p] is before[p], f"无关行被重建：{os.path.basename(p)}"
        # 新旧「当前文件」两行必须换新（高亮变了）
        assert after[str(files[0])] is not before[str(files[0])]
        assert after[str(files[1])] is not before[str(files[1])]
    finally:
        a.close()


def test_file_tree_rows_are_reused_across_status_message(monkeypatch):
    """推状态消息（App 不再重渲染）→ 文件树行一个都不重建。"""
    ws, files = _workspace_files(monkeypatch)
    a = _AppHarness(monkeypatch, workspace=ws)
    try:
        a.open_tab(parse_markdown(_md(5)), str(files[0]))
        a.h.interact(lambda: _host(a.h).bump_fs_version())
        a.settle()
        before = {str(f): _tree_row(a.h, str(f)) for f in files}
        assert all(before.values())
        a.h.interact(lambda: _host(a.h).set_status_message("已保存", "success"))
        after = {str(f): _tree_row(a.h, str(f)) for f in files}
        for f in files:
            assert after[str(f)] is before[str(f)]
    finally:
        a.close()


# ---------------------------------------------------------------------------
# 4. 编辑器首屏窗口：小首屏 + 视口补窗
# ---------------------------------------------------------------------------


def test_initial_window_is_small_and_covers_common_viewport():
    """首屏行数：足够覆盖常见窗口（默认字号），但不再是无脑的 160 行。"""
    assert 40 <= _WINDOW_INITIAL <= 96, "首屏窗口应在「常见窗口够用」的量级"
    # 默认字号 16 / 行高 1.6 → 每行 25.6px：首屏必须能盖住 1080p 窗口的编辑区（~1000px）
    assert _WINDOW_INITIAL * 16 * 1.6 >= 1080
    # 视口外还要留一档余量（首屏滚动不立刻触发扩窗）
    assert _WINDOW_MARGIN >= 16


def test_viewport_window_rows_is_conservative():
    """视口补窗行数用最小行高（字号×行高）作除数 → 一定是覆盖视口的保守上界。"""
    assert viewport_window_rows(0, 16, 1.6) == 0
    assert viewport_window_rows(800, 16, 1.6) == 32  # ceil(800 / 25.6)
    assert viewport_window_rows(1080, 16, 1.6) == 43  # ceil(1080 / 25.6)
    # 保守性：行数 × 最小行高 ≥ 视口高
    for h in (500, 800, 1080, 2160):
        assert viewport_window_rows(h, 16, 1.6) * 16 * 1.6 >= h


def _editor_with_lines(n: int):
    h = RenderHarness()
    doc = parse_markdown(_md(n))
    h.render(MarkdownEditor, document=doc, settings={"word_wrap": True})
    return h, doc


def _list_view(h) -> ft.ListView:
    return next(n for n in walk(h.tree) if isinstance(n, ft.ListView))


def _built_lines(lv: ft.ListView) -> int:
    return sum(
        1 for c in lv.controls if str(getattr(c, "key", "")).startswith(("line-", "table-"))
    )


def test_initial_window_builds_only_initial_rows():
    """1200 行文档：首屏只构建 `_WINDOW_INITIAL` 行（与总行数解耦）。"""
    h, _doc = _editor_with_lines(1200)
    try:
        lv = _list_view(h)
        assert _built_lines(lv) == _WINDOW_INITIAL
        assert lv.padding.bottom > 0
    finally:
        h.dispose()


def test_tall_viewport_extends_window_to_cover_it():
    """视口比首屏窗口高（4K / 小字号）：on_content_resize 把窗口补到覆盖视口。"""
    h, _doc = _editor_with_lines(1200)
    try:
        container = next(
            n for n in walk(h.tree)
            if isinstance(n, ft.Container) and isinstance(getattr(n, "content", None), ft.ListView)
        )
        assert container.on_size_change is not None
        viewport_h = 4000.0  # 远高于首屏 64 行能盖住的高度
        h.interact(
            container.on_size_change,
            types.SimpleNamespace(width=900.0, height=viewport_h),
        )
        built = _built_lines(_list_view(h))
        need = viewport_window_rows(viewport_h, 16, 1.6)
        assert built >= need, "视口底部会留出没构建的空白带"
        # 只增不减：上方仍是真实行（无 top 留白）
        assert _list_view(h).padding.top == 0
    finally:
        h.dispose()


def test_common_viewport_does_not_extend_window():
    """常见窗口高度（800px）：首屏窗口已覆盖 → 不触发扩窗（零额外重渲染）。"""
    h, _doc = _editor_with_lines(1200)
    try:
        container = next(
            n for n in walk(h.tree)
            if isinstance(n, ft.Container) and isinstance(getattr(n, "content", None), ft.ListView)
        )
        h.interact(
            container.on_size_change,
            types.SimpleNamespace(width=900.0, height=800.0),
        )
        assert _built_lines(_list_view(h)) == _WINDOW_INITIAL
    finally:
        h.dispose()


# ---------------------------------------------------------------------------
# 5. 渲染计数：一次切换 = 一次 App 渲染；一次打开 = 一次 App 渲染
# ---------------------------------------------------------------------------


def test_tab_switch_renders_app_once(app):
    """切标签：1 次 App 重渲染（状态更新批处理，不因消息 / 效果翻倍）。"""
    a_doc, b_doc = parse_markdown(_md(20)), parse_markdown(_md(20))
    app.open_tab(a_doc, str(_SANDBOX / "x.md"))
    app.open_tab(b_doc, str(_SANDBOX / "y.md"))
    app.renders = 0
    app.switch(1)
    assert app.renders == 1


def test_open_file_renders_app_once(monkeypatch):
    """打开文件（异步读盘 + 解析 + 挂标签）：1 次 App 重渲染。"""
    a = _AppHarness(monkeypatch)
    try:
        target = _SANDBOX / "opened.md"
        target.write_text(_md(30), encoding="utf-8")
        futs: list = []
        orig_run_task = a.h.page.run_task

        def run_task(handler, *args, **kwargs):
            fut = orig_run_task(handler, *args, **kwargs)
            futs.append((getattr(handler, "__name__", ""), fut))
            return fut

        a.h.page.run_task = run_task
        a.renders = 0
        a.h.interact(lambda: _host(a.h).open_file_by_path(str(target)))
        for name, fut in list(futs):
            if "open" in name:
                fut.result(timeout=10)
        futs.clear()
        a.h.pump()
        assert a.renders == 1, f"打开文件触发了 {a.renders} 次 App 渲染"
        assert any(t.get("file_path") == str(target) for t in _host(a.h).tabs)
    finally:
        a.close()
