"""文档内替换（Ctrl+H 浮层替换行）端到端测试。

通过真实 App 渲染 + 浮层 props 驱动：搜索词 → 替换词 → 单次替换 / Alt+Enter /
全部替换 / 正则反向引用，断言文档行原文同步更新且撤销栈整笔回退。
"""

import json
from pathlib import Path

import pytest

import cs_text_editor.app as app_module
import cs_text_editor.config.settings as cs
from cs_text_editor.app import App
from tests._flet_internals import Component
from tests.harness import RenderHarness, walk
from tests.test_boot_smoke import press


def _overlay(h: RenderHarness) -> Component:
    return next(
        n
        for n in walk(h.tree)
        if isinstance(n, Component) and n.fn.__name__ == "FloatingSearch"
    )


def _document(h: RenderHarness):
    handler = h.page.on_keyboard_event
    ctx = next(
        c.cell_contents
        for c in handler.__closure__
        if type(c.cell_contents).__name__ == "AppContext"
    )
    return ctx.cur_tab["document"]


def _raw_lines(h: RenderHarness) -> list[str]:
    return [ln.raw for ln in _document(h).lines]


@pytest.fixture
def replace_harness(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"sample_shown": False, "sidebar_open": False}),
        encoding="utf-8",
    )
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(path))
    monkeypatch.setattr(app_module, "SAMPLE_MD", "alpha beta alpha\nsecond alpha")
    h = RenderHarness()
    h.render(App)
    try:
        yield h
    finally:
        h.dispose()


def test_replace_current_alt_enter_and_replace_all(replace_harness: RenderHarness) -> None:
    h = replace_harness
    press(h, "H", ctrl=True)
    overlay = _overlay(h)
    assert overlay.kwargs["replace_open"] is True

    h.interact(overlay.kwargs["set_query"], "alpha")
    overlay = _overlay(h)
    assert overlay.kwargs["total"] == 3

    h.interact(overlay.kwargs["set_replace_text"], "X")
    overlay = _overlay(h)
    assert overlay.kwargs["replace_text"] == "X"

    # 单次替换当前匹配：首行第一个 alpha → X，索引保持 → 指向下一个匹配
    h.interact(overlay.kwargs["on_replace_current"])
    assert _raw_lines(h) == ["X beta alpha", "second alpha"]
    overlay = _overlay(h)
    assert overlay.kwargs["total"] == 2
    assert overlay.kwargs["current_idx"] == 0

    # 替换行展开时 Alt+Enter 路由到文档内替换（不触碰侧边栏）
    press(h, "enter", alt=True)
    assert _raw_lines(h) == ["X beta X", "second alpha"]

    # 全部替换剩余匹配
    press(h, "enter", ctrl=True, alt=True)
    assert _raw_lines(h) == ["X beta X", "second X"]
    overlay = _overlay(h)
    assert overlay.kwargs["total"] == 0

    # 全部替换为单次撤销：Ctrl+Z 一次恢复整篇文档
    press(h, "Z", ctrl=True)
    assert _raw_lines(h) == ["X beta X", "second alpha"]


def test_replace_regex_backrefs_end_to_end(replace_harness: RenderHarness) -> None:
    h = replace_harness
    press(h, "H", ctrl=True)
    overlay = _overlay(h)
    h.interact(overlay.kwargs["set_query"], r"a(lpha)")
    h.interact(_overlay(h).kwargs["on_toggle_regex"], True)
    h.interact(_overlay(h).kwargs["set_replace_text"], "<$1>")
    h.interact(_overlay(h).kwargs["on_replace_all"])
    assert _raw_lines(h) == ["<lpha> beta <lpha>", "second <lpha>"]


def test_replace_does_nothing_without_matches(replace_harness: RenderHarness) -> None:
    h = replace_harness
    press(h, "H", ctrl=True)
    overlay = _overlay(h)
    h.interact(overlay.kwargs["set_replace_text"], "X")
    h.interact(_overlay(h).kwargs["on_replace_current"])
    h.interact(_overlay(h).kwargs["on_replace_all"])
    assert _raw_lines(h) == ["alpha beta alpha", "second alpha"]
