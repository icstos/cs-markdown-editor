"""大纲「光标跟随」守卫：章节定位、高亮、复用预算、滚动跟随。

四层断言，从纯函数到真 App 端到端：

1. **章节定位**（`utils.toc.active_entry_index`）：纯函数、二分查。口径是「光标行
   之前（含）最近的一条标题」；光标在首条标题之前时它明确回答 None（那里不属于
   任何章节，强行高亮第一条是骗人）。
2. **高亮切换的重渲染预算**：跨章节只有旧/新两行真正重画，其余行控件**同一个
   对象**；同一章节内移动（逐字输入的高频路径）一行都不重建。
3. **滚动跟随的几何**（`views.toc.reveal_offset`）：定长行 → 纯算术。条目已在
   视口里就返回 None（不打扰手动浏览）。
4. **端到端**：真 App 里点大纲条目 → 编辑器跳转 → 光标上报 → 大纲高亮跟着换。
   这条同时钉住「信号只有一条通路」：大纲不自己追踪点击，它只认光标。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.utils.toc import active_entry_index, compute_toc
from cs_markdown_editor.views.outline_panel import OutlineFocus, OutlinePanel
from cs_markdown_editor.views.toc import _LIST_PAD, _ROW_H, reveal_offset
from tests.harness import RenderHarness, walk

# 标题在 0 / 4 / 8 / 12 / 16 行，中间隔一段正文（一行空行 + 一行文字）
OUTLINE_MD = "\n\n".join(f"# H{i}\n\n正文{i}" for i in range(5)) + "\n"
SAMPLE_MD = "# 一级\n\n正文\n\n## 二级\n\n更多正文\n\n### 三级\n"
_SANDBOX = Path(__file__).resolve().parent / ".outline-sandbox"


# ---------------------------------------------------------------------------
# 1. 章节定位（纯函数）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cursor_line", "expected"),
    [
        (0, 0),  # 光标停在第一条标题上 → 就是它
        (3, 0),  # 标题之间的正文 → 上面那条
        (4, 1),  # 刚好落在下一条标题行
        (8, 2),
        (100, 4),  # 越过最后一条 → 仍在最后一节
        (-1, None),  # 无光标
        (None, None),
    ],
)
def test_active_entry_index_maps_cursor_to_its_section(cursor_line, expected):
    entries = compute_toc(parse_markdown(OUTLINE_MD))
    assert active_entry_index(entries, cursor_line) == expected


def test_active_entry_index_is_none_before_the_first_heading():
    """首条标题之前的导语不属于任何章节：高亮第一条会指错地方。"""
    doc = parse_markdown("导语段落\n\n# 甲\n\n正文\n")
    entries = compute_toc(doc)
    assert [e[0] for e in entries] == [2]
    assert active_entry_index(entries, 0) is None
    assert active_entry_index(entries, 2) == 0


def test_active_entry_index_handles_empty_toc():
    assert active_entry_index([], 3) is None


def test_active_entry_index_agrees_with_a_linear_scan():
    """二分实现必须与「线性扫描」这一定义式实现在全行号上逐点一致（可复算）。"""
    doc = parse_markdown(OUTLINE_MD)
    entries = compute_toc(doc)
    for line in range(len(doc.lines) + 3):
        linear = None
        for i, (li, _lvl, _text) in enumerate(entries):
            if li <= line:
                linear = i
        assert active_entry_index(entries, line) == linear, f"line={line}"


# ---------------------------------------------------------------------------
# 2. 渲染：高亮与复用预算
# ---------------------------------------------------------------------------


def _rows(h: RenderHarness) -> dict[str, ft.Container]:
    return {
        node.key: node
        for node in walk(h.tree)
        if isinstance(node, ft.Container) and str(node.key or "").startswith("toc-")
    }


def _row_state(container: ft.Container) -> tuple[str, str, ft.FontWeight]:
    text = next(t for t in walk(container) if isinstance(t, ft.Text))
    return (str(container.bgcolor), text.color, text.weight)


def _panel(doc_md: str = OUTLINE_MD):
    """渲染右侧大纲列（带真 focus 对象），返回 (harness, focus, 视口高回调)。"""
    document = parse_markdown(doc_md)
    focus = OutlineFocus()

    @ft.component
    def _Root():
        return OutlinePanel(
            document=document,
            theme_mode=ft.ThemeMode.LIGHT,
            open=True,
            on_jump_to_line=lambda _li: None,
            focus=focus,
        )

    harness = RenderHarness()
    harness.render(_Root)
    body = next(
        node
        for node in walk(harness.tree)
        if isinstance(node, ft.Container) and node.on_size_change is not None
    )
    return harness, focus, body.on_size_change


def test_only_the_old_and_new_rows_are_rebuilt_on_section_change():
    """跨章节：只有旧/新当前行真的重建，其余行是**同一个控件对象**。"""
    harness, focus, _resize = _panel()
    try:
        harness.interact(setattr, focus, "line", 0)
        before = _rows(harness)
        harness.interact(setattr, focus, "line", 16)  # 跳到最后一节
        after = _rows(harness)
        assert set(before) == set(after)
        rebuilt = [k for k in before if before[k] is not after[k]]
        assert rebuilt == ["toc-0", "toc-16"], f"重建范围超出应更新的两行：{rebuilt}"
        assert "add" not in _row_state(after["toc-16"])[0].split(",")[0]
        assert _row_state(after["toc-16"])[0].startswith("#"), "新章节没有拿到高亮"
        assert _row_state(after["toc-0"])[0] == "None", "旧章节没有退回中性"
    finally:
        harness.dispose()


def test_moving_inside_one_section_rebuilds_nothing():
    """逐字输入 / 段落内移动：章节没变 → 一行都不重建（零重渲染）。"""
    harness, focus, _resize = _panel()
    try:
        harness.interact(setattr, focus, "line", 5)
        before = _rows(harness)
        for line in (5, 6, 7):
            harness.interact(setattr, focus, "line", line)
        after = _rows(harness)
        assert all(before[k] is after[k] for k in before), "同章节内移动触发了行重建"
    finally:
        harness.dispose()


def test_highlight_survives_unrelated_rerender():
    """高亮中的大纲行在无关重渲染（如切主题前）保持同一对象，不会闪回去。"""
    harness, focus, _resize = _panel()
    try:
        harness.interact(setattr, focus, "line", 8)
        before = _rows(harness)
        harness.pump()  # 排空 effect / 调度队列
        after = _rows(harness)
        assert all(before[k] is after[k] for k in before)
    finally:
        harness.dispose()


def test_empty_document_shows_hint_instead_of_rows():
    harness, focus, _resize = _panel("只有正文，没有标题\n")
    try:
        harness.interact(setattr, focus, "line", 0)
        assert _rows(harness) == {}
        assert any(
            isinstance(node, ft.Text) and node.value == "文档无标题"
            for node in walk(harness.tree)
        )
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 3. 滚动跟随的几何（纯函数）
# ---------------------------------------------------------------------------


def test_reveal_offset_is_none_when_the_row_is_visible():
    assert reveal_offset(0, offset=0, viewport=200) is None
    assert reveal_offset(3, offset=0, viewport=200) is None


def test_reveal_offset_scrolls_down_to_bring_a_row_back():
    """在视口下方 → 贴底（留一档呼吸位）。"""
    index = 10
    target = reveal_offset(index, offset=0, viewport=200)
    assert target == _LIST_PAD + index * _ROW_H + _ROW_H + _LIST_PAD - 200


def test_reveal_offset_scrolls_up_to_bring_a_row_back():
    """在视口上方 → 贴顶（留一档呼吸位），且不会给出负数偏移。"""
    assert reveal_offset(2, offset=500, viewport=200) == _LIST_PAD + 2 * _ROW_H - _LIST_PAD
    assert reveal_offset(0, offset=500, viewport=200) == 0.0


def test_panel_scrolls_only_when_the_active_row_leaves_the_viewport(monkeypatch):
    """端到端（面板级）：可见 → 不滚；滚出视口 → 按纯函数算出的偏移滚。"""
    calls: list[dict] = []

    async def _spy_scroll_to(self, offset=None, delta=None, scroll_key=None, duration=0, curve=None):
        # 夹具里控件不在真页面上（scroll_to 会拿不到 page.session），直接拦在方法层：
        # 断言的正是「面板让它滚多少 / 要不要滚」，客户端那一跳由真机验收。
        calls.append({"offset": offset, "duration": duration})

    monkeypatch.setattr(ft.ListView, "scroll_to", _spy_scroll_to)

    harness, focus, resize = _panel()
    try:
        harness.interact(resize, types.SimpleNamespace(width=240, height=60))

        # 第 0 节：行 0 在视口顶部 → 不动
        harness.interact(setattr, focus, "line", 0)
        assert calls == [], f"条目已可见却滚动了：{calls}"

        # 第 4 节（行 16）：远在视口下方 → 贴底
        harness.interact(setattr, focus, "line", 16)
        assert len(calls) == 1, f"当前章节滚出视口，滚动次数不对：{calls}"
        expected = reveal_offset(4, offset=0, viewport=60)
        assert calls[0]["offset"] == expected
        assert calls[0]["duration"] > 0, "跟随应是短动画，不是瞬移"

        # 再回到可见区 → 仍然不动（不回头拽用户）
        harness.interact(setattr, focus, "line", 8)
        assert len(calls) == 1, f"已可见的条目不该再触发滚动：{calls}"
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 4. 端到端：真 App 里「光标在哪 → 大纲高亮哪」
# ---------------------------------------------------------------------------


@pytest.fixture
def app_harness(monkeypatch):
    """渲染真实 App（固定示例文档），退出时释放后台事件循环。"""
    _SANDBOX.mkdir(parents=True, exist_ok=True)
    settings_path = _SANDBOX / "settings.json"
    if settings_path.exists():
        settings_path.unlink()
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(settings_path))
    import cs_markdown_editor.app as app_mod

    monkeypatch.setattr(app_mod, "SAMPLE_MD", SAMPLE_MD)

    h = RenderHarness()
    h.render(app_mod.App)
    try:
        yield h
    finally:
        h.dispose()


def _outline_focus(h: RenderHarness) -> OutlineFocus:
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        if getattr(getattr(node, "fn", None), "__name__", "") == "OutlinePanel":
            return node.kwargs["focus"]
    raise AssertionError("渲染树里找不到 OutlinePanel")


def _active_key(h: RenderHarness) -> str | None:
    for key, row in _rows(h).items():
        if row.bgcolor is not None:
            return key
    return None


def test_app_outline_highlight_follows_the_editor_cursor(app_harness):
    """点大纲条目 → 编辑器跳转 → 光标上报 → 高亮跟到那一条（同一通路）。"""
    h = app_harness
    assert _outline_focus(h).line == 0  # 初始光标在首行 → 第一节
    assert _active_key(h) == "toc-0"

    for target in ("toc-8", "toc-4"):
        h.interact(_rows(h)[target].on_click, None)
        assert _outline_focus(h).line == int(target.split("-")[1]), "光标没有上报到新行"
        assert _active_key(h) == target, f"高亮没有跟到 {target}"


def test_app_outline_ignores_cursor_moves_inside_one_section(app_harness):
    """同一章节内的光标移动不碰大纲（高频路径零重渲染）：行对象保持同一。"""
    h = app_harness
    before = _rows(h)
    h.interact(setattr, _outline_focus(h), "line", 2)  # 仍在 # 一级 这一节里
    after = _rows(h)
    assert all(before[k] is after[k] for k in before)
    assert _active_key(h) == "toc-0"


def test_app_outline_has_no_heading_when_cursor_is_above_the_first_one(monkeypatch):
    """导语在首条标题之前 → 大纲不高亮任何条目（而不是硬指第一条）。"""
    _SANDBOX.mkdir(parents=True, exist_ok=True)
    settings_path = _SANDBOX / "settings-nohdr.json"
    if settings_path.exists():
        settings_path.unlink()
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(settings_path))
    import cs_markdown_editor.app as app_mod

    monkeypatch.setattr(app_mod, "SAMPLE_MD", "导语\n\n# 甲\n\n正文\n")
    h = RenderHarness()
    h.render(app_mod.App)
    try:
        assert _outline_focus(h).line == 0
        assert _active_key(h) is None, "导语不属于任何章节，却高亮了第一条"
        # 光标进到标题那一行 → 高亮出现
        h.interact(setattr, _outline_focus(h), "line", 2)
        assert _active_key(h) == "toc-2"
    finally:
        h.dispose()
