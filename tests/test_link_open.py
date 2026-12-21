"""超链接「Ctrl+左键打开浏览器 · 普通左键仍是编辑光标」交互与打开链路测试。

背景：
1. flet 1.2 已移除 `page.launch_url(...)`，旧实现一执行就 AttributeError —— 链接
   根本打不开；现统一走 `services.url_ops`（`UrlLauncher` 服务 + 系统默认浏览器）。
2. 打开与否的判定不再挂在链接 span 的 on_click 上（表格单元格曾「单击即打开」），
   而是统一在点击入口按 Ctrl 是否按下来分流：Ctrl+左键 → 打开浏览器；普通左键 →
   编辑光标（定位 / 进编辑）。
3. Ctrl 判定优先问操作系统物理键（Windows GetAsyncKeyState）：不走
   `page.on_keyboard_event` 的 ref，避免 KeyUp 丢失 / 拆分非焦点侧未同步导致的误判。

本文件守护：
- Ctrl+左键点链接段 → 打开链接且不移动光标；普通左键 → 不打开、照常定位光标；
- 物理键为 False 时，即便 ref 残留 True 也不得打开（防「普通左键误开浏览器」）；
- open_url 走 UrlLauncher 服务且只构造一次（按页复用）、无页面上下文时静默返回 False；
- 源码不得回退到旧的 page.launch_url / web_popup_window_name；
- 表格单元格内的链接：Ctrl+左键打开、普通左键进入该格编辑。
"""

from __future__ import annotations

import sys
import time
import types
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.services import url_ops
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views import _line_helpers, rendered_line
from cs_markdown_editor.views._line_helpers import _open_link_if_ctrl, ctrl_held
from cs_markdown_editor.views.pixel_layout import _line_raw_offsets_x
from tests.harness import RenderHarness, invoke, walk

MD = "前文 [链接文字](https://example.com/a) 后文"
URL = "https://example.com/a"
ROOT = Path(__file__).resolve().parent.parent


class _Ref:
    """最小 Ref 桩。"""

    def __init__(self, current: bool = False) -> None:
        self.current = current


def _line():
    doc = parse_markdown(MD)
    return doc.lines[0]


def _link_text_raw_off(line) -> int:
    """「链接文字」中间一个字符的 raw 偏移（落在 LINK 段内）。"""
    return line.raw.index("链接文字") + 1


# ---------------------------------------------------------------------------
# 1. Ctrl 判定（_line_helpers）
# ---------------------------------------------------------------------------


def test_ctrl_held_prefers_physical_key_over_ref(monkeypatch):
    """物理键查询有结果时以它为准（不信任可能过期的 ref）。"""
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: True)
    assert ctrl_held(_Ref(False)) is True
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: False)
    assert ctrl_held(_Ref(True)) is False  # ref 残留 True 也不能误开


def test_ctrl_held_falls_back_to_ref_when_unknown(monkeypatch):
    """物理键查询不可用（非 Windows）→ 回退 KeyDispatcher 维护的 ref。"""
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: None)
    assert ctrl_held(_Ref(True)) is True
    assert ctrl_held(_Ref(False)) is False
    assert ctrl_held(None) is False


# ---------------------------------------------------------------------------
# 2. Ctrl+左键点链接 → 打开且不定位光标；普通左键 → 定位光标且不打开
# ---------------------------------------------------------------------------


def test_ctrl_click_link_opens_url(monkeypatch):
    line = _line()
    opened: list[str] = []
    monkeypatch.setattr(url_ops, "open_url", lambda u: opened.append(u) or True)
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: True)

    consumed = _open_link_if_ctrl(None, line, _link_text_raw_off(line), None)

    assert consumed is True, "Ctrl+左键点链接应消费点击（不再定位光标）"
    assert opened == [URL]


def test_plain_click_link_does_not_open(monkeypatch):
    line = _line()
    opened: list[str] = []
    monkeypatch.setattr(url_ops, "open_url", lambda u: opened.append(u) or True)
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: False)

    assert _open_link_if_ctrl(None, line, _link_text_raw_off(line), None) is False
    assert opened == [], "普通左键点击不得打开浏览器（应继续定位编辑光标）"


def test_stale_ctrl_ref_does_not_hijack_plain_click(monkeypatch):
    """ref 残留 True（KeyUp 丢失场景）时，普通左键点链接也不得打开。"""
    line = _line()
    opened: list[str] = []
    monkeypatch.setattr(url_ops, "open_url", lambda u: opened.append(u) or True)
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: False)

    assert _open_link_if_ctrl(None, line, _link_text_raw_off(line), _Ref(True)) is False
    assert opened == []


def test_ctrl_click_outside_link_does_not_open(monkeypatch):
    line = _line()
    opened: list[str] = []
    monkeypatch.setattr(url_ops, "open_url", lambda u: opened.append(u) or True)
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: True)

    assert _open_link_if_ctrl(None, line, 0, None) is False  # 落在「前文」TEXT 段
    assert opened == []


def test_rendered_line_ctrl_tap_opens_and_does_not_move_cursor(monkeypatch):
    """真实 RenderedLine 的 GestureDetector.on_tap：Ctrl+左键打开链接、不定位光标。"""
    doc = parse_markdown(MD)
    line = doc.lines[0]
    index = LineIndex()
    index.reset(doc.lines)
    opened: list[str] = []
    taps: list[tuple[int, int]] = []
    monkeypatch.setattr(url_ops, "open_url", lambda u: opened.append(u) or True)
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: True)

    gd = rendered_line.RenderedLine(
        line,
        index,
        base_size=16,
        content_width=800.0,
        # 故意传 ref=False：物理键为 True 时仍应打开（拆分非焦点侧 / ref 未同步场景）
        ctrl_pressed_ref=_Ref(False),
        on_tap=lambda li, off: taps.append((li, off)),
    )
    assert isinstance(gd, ft.GestureDetector)

    offsets = _line_raw_offsets_x(line, 16, None)
    x = offsets[_link_text_raw_off(line)] + 1.0
    gd.on_tap(types.SimpleNamespace(local_position=ft.Offset(x, 0.0)))

    assert opened == [URL]
    assert taps == [], "Ctrl+左键点链接不应再定位光标"


def test_rendered_line_plain_tap_moves_cursor_and_does_not_open(monkeypatch):
    """普通左键点击链接文字：走正常的 on_tap 定位光标（落在链接段内），不打开。"""
    doc = parse_markdown(MD)
    line = doc.lines[0]
    index = LineIndex()
    index.reset(doc.lines)
    opened: list[str] = []
    taps: list[tuple[int, int]] = []
    monkeypatch.setattr(url_ops, "open_url", lambda u: opened.append(u) or True)
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: False)

    gd = rendered_line.RenderedLine(
        line,
        index,
        base_size=16,
        content_width=800.0,
        ctrl_pressed_ref=_Ref(False),
        on_tap=lambda li, off: taps.append((li, off)),
    )
    offsets = _line_raw_offsets_x(line, 16, None)
    x = offsets[_link_text_raw_off(line)] + 1.0
    gd.on_tap(types.SimpleNamespace(local_position=ft.Offset(x, 0.0)))

    assert opened == []
    assert len(taps) == 1 and taps[0][0] == 0
    off = taps[0][1]
    assert 0 <= off <= len(line.raw), "点击应命中合法 raw 偏移"
    link_segs = [seg for seg in line.segments if seg.raw == line.raw[line.raw.index("["):line.raw.index(")") + 1]]
    assert link_segs, "解析结果里应有 LINK 段"
    seg_start = line.raw.index(link_segs[0].raw)
    seg_end = seg_start + len(link_segs[0].raw)
    assert seg_start <= off <= seg_end, f"普通左键点链接文字应把光标落在链接段内: off={off}"


# ---------------------------------------------------------------------------
# 3. open_url：flet 1.2 UrlLauncher 服务（替代已移除的 page.launch_url）
# ---------------------------------------------------------------------------


def _wait_until(pred, timeout: float = 2.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return
        time.sleep(0.01)


def test_open_url_dispatches_to_url_launcher_and_reuses_one_service(monkeypatch):
    calls: list[tuple[str, dict]] = []
    made: list[int] = []

    class _FakeLauncher:
        async def launch_url(self, url, **kwargs):
            calls.append((url, kwargs))

    def _factory():
        made.append(1)
        return _FakeLauncher()

    monkeypatch.setattr(url_ops, "_new_launcher", _factory)
    monkeypatch.setattr(url_ops, "_launcher", None)
    monkeypatch.setattr(url_ops, "_launcher_page_ref", None)

    h = RenderHarness()
    try:
        assert h.interact(url_ops.open_url, URL) is True
        assert h.interact(url_ops.open_url, URL) is True
        _wait_until(lambda: len(calls) >= 2)
    finally:
        h.dispose()

    assert calls == [
        (URL, {"web_only_window_name": "_blank"}),
        (URL, {"web_only_window_name": "_blank"}),
    ]
    assert len(made) == 1, "同一个页面必须复用同一个 UrlLauncher 服务"


def test_open_url_without_page_context_returns_false(monkeypatch):
    monkeypatch.setattr(url_ops, "_launcher", None)
    monkeypatch.setattr(url_ops, "_launcher_page_ref", None)
    assert url_ops.open_url(URL) is False


def test_open_url_blank_returns_false():
    assert url_ops.open_url("") is False
    assert url_ops.open_url("   ") is False


def test_open_url_launcher_construction_failure_is_swallowed(monkeypatch):
    """UrlLauncher 构造失败（flet API 变化 / 服务不可用）也不得冒泡到点击链路。"""

    def _broken_factory():
        raise AttributeError("UrlLauncher missing")

    monkeypatch.setattr(url_ops, "_new_launcher", _broken_factory)
    monkeypatch.setattr(url_ops, "_launcher", None)
    monkeypatch.setattr(url_ops, "_launcher_page_ref", None)

    h = RenderHarness()
    try:
        assert h.interact(url_ops.open_url, URL) is False
    finally:
        h.dispose()
    assert url_ops._launcher is None


def test_open_url_launch_failure_is_swallowed(monkeypatch):
    """launch_url 抛错不得冒泡到点击处理（点击链路保持无感）。"""
    calls: list[str] = []

    class _BrokenLauncher:
        async def launch_url(self, url, **kwargs):
            calls.append(url)
            raise RuntimeError("boom")

    monkeypatch.setattr(url_ops, "_new_launcher", lambda: _BrokenLauncher())
    monkeypatch.setattr(url_ops, "_launcher", None)
    monkeypatch.setattr(url_ops, "_launcher_page_ref", None)

    h = RenderHarness()
    try:
        assert h.interact(url_ops.open_url, URL) is True
        _wait_until(lambda: calls)
    finally:
        h.dispose()
    assert calls == [URL]


# ---------------------------------------------------------------------------
# 4. 源码护栏：旧 API 不得回归
# ---------------------------------------------------------------------------


def test_no_legacy_page_launch_url_in_src():
    offenders: list[str] = []
    for path in (ROOT / "src").rglob("*.py"):
        if path.name == "url_ops.py":  # 仅注释里提到旧 API 背景
            continue
        text = path.read_text(encoding="utf-8")
        for needle in ("page.launch_url", "web_popup_window_name"):
            if needle in text:
                offenders.append(f"{path.name}: {needle}")
    assert not offenders, f"仍在用 flet 1.2 已移除的旧打开方式: {offenders}"


# ---------------------------------------------------------------------------
# 5. 表格单元格链接：Ctrl+左键打开 / 普通左键进编辑
# ---------------------------------------------------------------------------

TABLE_MD = (
    "| 名称 | 说明 |\n"
    "| --- | --- |\n"
    "| [官网](https://example.com) | 示例 |\n"
)


def _first_cell_body(h: RenderHarness):
    """首个数据行 × 首列单元格容器里的内容（读态是 Text，编辑态是 TextField）。"""
    tables = [n for n in walk(h.tree) if isinstance(n, ft.DataTable)]
    assert tables, "未渲染出 DataTable"
    node = tables[0].rows[0].cells[0].content
    for _ in range(4):
        if isinstance(node, ft.Container):
            return node.content
        node = getattr(node, "content", None)
    return node


def _link_span_in_first_cell(h: RenderHarness) -> ft.TextSpan:
    node = _first_cell_body(h)
    assert isinstance(node, ft.Text), "未找到单元格文本"
    spans = [s for s in (node.spans or []) if getattr(s, "on_click", None) is not None]
    assert spans, "单元格链接文字应绑 Ctrl 感知点击回调"
    return spans[0]


def _render_link_table(h: RenderHarness) -> None:
    from cs_markdown_editor.models.document import BlockType
    from cs_markdown_editor.views import table_view as tv

    lines = [
        ln for ln in parse_markdown(TABLE_MD).lines if ln.block_type == BlockType.TABLE
    ]

    @ft.component
    def _Probe():
        return tv.TableView(lines, 0, content_width=800.0)

    h.render(_Probe)


def test_table_link_ctrl_click_opens_url(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(url_ops, "open_url", lambda u: opened.append(u) or True)
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: True)

    h = RenderHarness()
    try:
        _render_link_table(h)
        span = _link_span_in_first_cell(h)
        h.interact(invoke, span.on_click, None)
    finally:
        h.dispose()
    assert opened == ["https://example.com"]


def test_table_link_plain_click_enters_edit(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(url_ops, "open_url", lambda u: opened.append(u) or True)
    monkeypatch.setattr(_line_helpers, "_ctrl_key_down", lambda: False)

    h = RenderHarness()
    try:
        _render_link_table(h)
        assert isinstance(_first_cell_body(h), ft.Text), "点击前不应是编辑态"
        span = _link_span_in_first_cell(h)
        h.interact(invoke, span.on_click, None)
        assert isinstance(
            _first_cell_body(h), ft.TextField
        ), "普通左键点击链接文字应进入该单元格编辑（编辑光标）"
    finally:
        h.dispose()
    assert opened == [], "普通左键点击链接文字不得打开浏览器"


# ---------------------------------------------------------------------------
# 6. Ctrl 状态全应用共享（拆分 / 对比两侧编辑器共读同一只 ref）
# ---------------------------------------------------------------------------


def test_editor_accepts_shared_ctrl_ref():
    """MarkdownEditor 接受 App 传入的共享 ctrl ref 并原样交给 EditorActions。"""
    from types import SimpleNamespace

    from cs_markdown_editor.views.editor import MarkdownEditor

    h = RenderHarness()
    nav = SimpleNamespace(current=None)
    shared = _Ref(False)
    try:
        h.render(
            MarkdownEditor,
            document=parse_markdown("前文 [链接](https://example.com) 后文"),
            settings={"word_wrap": True},
            nav_ref=nav,
            ctrl_pressed_ref=shared,
        )
        assert nav.current is not None
        assert nav.current.ctrl_pressed_ref is shared, (
            "编辑器应把 App 传入的共享 ctrl ref 交给 EditorActions（拆分/对比两侧共读）"
        )
    finally:
        h.dispose()


def test_editor_without_shared_ref_still_has_local_ctrl_ref():
    """不传 ctrl_pressed_ref（单元测试 / 旧调用）→ 局部 ref 兜底，不影响其它功能。"""
    from types import SimpleNamespace

    from cs_markdown_editor.views.editor import MarkdownEditor

    h = RenderHarness()
    nav = SimpleNamespace(current=None)
    try:
        h.render(
            MarkdownEditor,
            document=parse_markdown("hi"),
            settings={"word_wrap": True},
            nav_ref=nav,
        )
        assert nav.current is not None
        ref = nav.current.ctrl_pressed_ref
        assert ref is not None and ref.current is False
    finally:
        h.dispose()


def test_render_passes_shared_ctrl_ref_to_editor_commons():
    """单编辑器 / 拆分 / 对比的公共 props 都注入共享 ctrl ref（少一处就有一侧读不到）。"""
    src = (ROOT / "src" / "cs_markdown_editor" / "app" / "_render.py").read_text(
        encoding="utf-8"
    )
    assert src.count('"ctrl_pressed_ref": ctx.ctrl_pressed_ref') == 2
