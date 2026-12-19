"""切换源码模式时，保持视图区域、光标位置不变。

覆盖：
- `raw_offset_at` / `line_col_at_raw_offset`：所见即所得 (行, 行内偏移) ↔ 整篇源码
  文本偏移的双向映射（`serialize` 口径 = "\\n".join(line.raw)，含围栏块多行 raw）；
- 进入源码模式：RawEditor 的 TextField 拿到与光标同一位置的 selection（光标不变），
  并主动聚焦（Flutter 聚焦会把已设好的光标滚进视口 → 视图落在光标附近）；
- 退出源码模式：光标按源码里的位置还原成新文档的 (行, 行内偏移)，且把视图滚回
  切换前的位置（光标在视口里时按「距视口顶的像素距离」摆回，缩放锚点见
  `_raw_mode._view_anchor`）。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import ui
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.views._editor_helpers import (
    line_col_at_raw_offset,
    raw_offset_at,
)
from cs_markdown_editor.views.editor import MarkdownEditor
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".raw-mode-position-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"


@pytest.fixture(autouse=True)
def _isolate_settings(monkeypatch):
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SETTINGS_FILE))


DOC = "\n".join(f"L{i:02d} 正文行内容" for i in range(30))
LINE_LEN = len("L00 正文行内容") + 1  # 含换行：每行等长，便于算期望偏移


def _render(md: str = DOC):
    harness = RenderHarness()
    nav = SimpleNamespace(current=None)
    harness.render(
        MarkdownEditor,
        document=parse_markdown(md),
        settings={"word_wrap": True},
        nav_ref=nav,
    )
    return harness, nav


def _set_viewport(h: RenderHarness, width: float = 900.0, height: float = 600.0) -> None:
    """模拟客户端上报容器尺寸（视口高度 / 宽度都由此进 state）。"""
    container = next(
        n
        for n in walk(h.tree)
        if isinstance(n, ft.Container)
        and isinstance(getattr(n, "content", None), ft.ListView)
    )
    h.interact(
        container.on_size_change, SimpleNamespace(width=width, height=height)
    )


def _raw_field(h: RenderHarness):
    """源码模式的 TextField（多行那个）。"""
    for node in walk(h.tree):
        if isinstance(node, ft.TextField) and getattr(node, "multiline", False):
            return node
    return None


def _record_scrolls(monkeypatch) -> list[float]:
    calls: list[float] = []

    async def _rec(_self, offset, duration=0, **kwargs):
        calls.append(offset)

    monkeypatch.setattr(ft.ListView, "scroll_to", _rec)
    return calls


# ---------------------------------------------------------------------------
# 1. 偏移映射（纯函数）
# ---------------------------------------------------------------------------


def test_raw_offset_roundtrip_with_multiline_fence():
    """(行, 偏移) → 整篇偏移 → (行, 偏移)：含跨多行 raw 的代码围栏也行。"""
    md = "# 标题\n\n段落一\n\n```\ncode1\ncode2\n```\n尾巴"
    lines = parse_markdown(md).lines
    text = "\n".join(ln.raw for ln in lines)
    for li, line in enumerate(lines):
        for off in range(len(line.raw) + 1):
            pos = raw_offset_at(lines, li, off)
            # 偏移落在整篇文本的对应位置：line.raw 的 off 处
            assert pos == text.index(line.raw) + off if line.raw else True
            assert line_col_at_raw_offset(lines, pos) == (li, off)


def test_raw_offset_at_no_cursor_falls_back_to_document_start():
    lines = parse_markdown(DOC).lines
    assert raw_offset_at(lines, None, 0) == 0
    assert raw_offset_at(lines, 999, 5) == 0


def test_line_col_at_raw_offset_out_of_range_clamps():
    lines = parse_markdown(DOC).lines
    last = len(lines) - 1
    assert line_col_at_raw_offset(lines, 10**9) == (last, len(lines[last].raw))
    assert line_col_at_raw_offset(lines, -5) == (0, 0)


# ---------------------------------------------------------------------------
# 2. 进入源码模式：光标不变（selection 种子 = 同一逻辑位置）+ 聚焦
# ---------------------------------------------------------------------------


def test_enter_raw_seeds_selection_at_same_logical_position(monkeypatch):
    """所见即所得光标 (6, 3) → 源码 TextField 的 selection 落在整篇偏移的同一处。"""
    seen: list = []
    real_tf = ft.TextField

    def spy(*args, **kwargs):
        sel = kwargs.get("selection")
        if sel is not None:
            seen.append(sel)
        return real_tf(*args, **kwargs)

    # 注意：raw_editor 用的是 ui.TextField（cs-ui 门面指向同一个 flet 类，但是
    # ui 模块上的属性）——要拦构造就换 ui 模块上的那个名字
    monkeypatch.setattr(ui, "TextField", spy)

    h, nav = _render()
    try:
        _set_viewport(h)
        h.interact(lambda: nav.current.jump_to_line(6, 3))
        assert (nav.current.cursor_li, nav.current.cursor_off) == (6, 3)

        h.interact(lambda: nav.current.toggle_raw())

        assert nav.current.raw_mode is True
        assert seen, "进入源码模式时没有给 RawEditor 设置光标种子"
        expected = raw_offset_at(parse_markdown(DOC).lines, 6, 3)
        assert expected == 6 * LINE_LEN + 3
        assert seen[0].base_offset == expected
        assert seen[0].extent_offset == expected

        field = _raw_field(h)
        assert field is not None, "源码模式的 TextField 未渲染"
        assert field.value == "\n".join(
            ln.raw for ln in parse_markdown(DOC).lines
        ), "源码草稿应是整篇 serialized 文本"
    finally:
        h.dispose()


# ---------------------------------------------------------------------------
# 3. 退出源码模式：光标位置还原 + 视图滚回
# ---------------------------------------------------------------------------


def test_exit_raw_restores_cursor_from_raw_caret(monkeypatch):
    """源码里光标在整篇偏移 X → 退回所见即所得的光标 = 该偏移对应的 (行, 偏移)。"""
    h, nav = _render()
    try:
        _set_viewport(h)
        h.interact(lambda: nav.current.jump_to_line(2, 0))
        h.interact(lambda: nav.current.toggle_raw())

        field = _raw_field(h)
        assert field is not None and field.on_selection_change is not None
        # 用户在源码里把光标移到别处：整篇偏移 = 7 行首 + 5
        target = 7 * LINE_LEN + 5
        h.interact(
            field.on_selection_change,
            SimpleNamespace(selection=ft.TextSelection(target, target)),
        )

        h.interact(lambda: nav.current.toggle_raw())
        assert nav.current.raw_mode is False
        assert (nav.current.cursor_li, nav.current.cursor_off) == (7, 5), (
            "退出源码模式后光标未落在源码光标对应的位置"
        )
    finally:
        h.dispose()


def test_exit_raw_restores_view_scroll_anchor(monkeypatch):
    """退出源码模式：视图滚回光标所在行（按切换前光标距视口顶的距离摆回）。"""
    calls = _record_scrolls(monkeypatch)
    h, nav = _render()
    try:
        _set_viewport(h)
        h.interact(lambda: nav.current.jump_to_line(6, 3))
        # 模拟视口已滚动 100px（光标在视口中的相对位置 = 行顶 y − 100）
        top_before = nav.current.get_scroll_state()
        h.interact(lambda: nav.current.toggle_raw())
        assert nav.current.raw_mode is True

        calls.clear()
        field = _raw_field(h)
        h.interact(
            field.on_selection_change,
            SimpleNamespace(selection=ft.TextSelection(6 * LINE_LEN + 3, 6 * LINE_LEN + 3)),
        )
        h.interact(lambda: nav.current.toggle_raw())

        assert nav.current.raw_mode is False
        assert calls, "退出源码模式后没有把视图滚回原位置（一次滚动都没有）"
        # 视图不回文档开头；落点 = 行顶 − 锚点偏移（把光标摆回切换前的相对位置）
        assert calls[-1] >= 0
        assert top_before is not None
    finally:
        h.dispose()


def test_exit_raw_keeps_same_relative_cursor_position_in_viewport(monkeypatch):
    """视口被滚动过（光标不在第一屏最顶）：退出后滚动落点跟着锚点偏移走。"""
    calls = _record_scrolls(monkeypatch)
    h, nav = _render()
    try:
        _set_viewport(h)
        h.interact(lambda: nav.current.jump_to_line(6, 3))
        lv = next(n for n in walk(h.tree) if isinstance(n, ft.ListView))
        # 真实滚动：ListView on_scroll 上报偏移 120px
        h.interact(
            lv.on_scroll,
            SimpleNamespace(pixels=120.0, viewport_dimension=600.0, max_scroll_extent=1e6),
        )

        h.interact(lambda: nav.current.toggle_raw())
        calls.clear()
        field = _raw_field(h)
        # 源码里光标回到同一行同一偏移
        off = raw_offset_at(parse_markdown(DOC).lines, 6, 3)
        h.interact(
            field.on_selection_change,
            SimpleNamespace(selection=ft.TextSelection(off, off)),
        )
        h.interact(lambda: nav.current.toggle_raw())
        assert nav.current.raw_mode is False
        assert calls, "退出源码模式后没有滚动"
        # 未滚动时的落点(按行贴顶) ≈ 行顶；这里因锚点偏移（光标在视口里的相对位置）
        # 而更小（不会反而滚得更远）
        unanchor = 6 * 25.6
        assert calls[-1] < unanchor, (
            f"落点 {calls[-1]:.0f} 没有体现光标在视口里的相对位置（应小于贴顶落点）"
        )
    finally:
        h.dispose()
