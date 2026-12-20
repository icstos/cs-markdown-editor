"""源码模式（RawEditor）字体：等宽英文字体 + cs-ui 中文回退链（普惠体 Regular / Bold）。

守两条不变量：

1. **族名与回退链成对**：源码编辑框写 ``font_family=JetBrains Mono`` 时必须同时带
   ``font_family_fallback``（cs-ui 等宽回退链）。只写族名时中文落到 Flutter 默认
   回退（系统字体），与整页普惠体风格不一致；
2. **中文优先随包普惠体**：回退链前两位是 ``BODY_FAMILY`` / ``BOLD_FAMILY``——
   常规文本先落普惠体 Regular，加粗文本先落普惠体 Bold（回退链按字重排序）。

另验证共享样式工厂 ``styles.mono_text_style`` 的成对语义（后续任何等宽文本样式
都从这里取，避免再手写 TextStyle 漏掉回退链）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import ui
from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.app import App
from cs_markdown_editor.styles import mono_text_style
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".raw-editor-fonts-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)
_SETTINGS_FILE = _SANDBOX / "settings.json"


@pytest.fixture(autouse=True)
def _isolate_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """设置读写落在沙箱文件，不碰项目 settings.json。"""
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SETTINGS_FILE))


def _raw_toggle(h: RenderHarness) -> ft.Control:
    """状态栏「源码」开关（带「源码: 关/开」文本的可点击项）。"""
    for button in h.buttons():
        for node in walk(button):
            if (
                isinstance(node, ft.Text)
                and isinstance(node.value, str)
                and node.value.startswith("源码")
            ):
                return button
    raise AssertionError("没找到状态栏「源码」开关")


def _raw_field(h: RenderHarness) -> ft.TextField:
    """源码模式下的多行 TextField（RawEditor 本体）。"""
    for node in walk(h.tree):
        if isinstance(node, ft.TextField) and getattr(node, "multiline", False):
            return node
    raise AssertionError("进入源码模式后未找到 RawEditor 的 TextField")


def test_raw_editor_uses_mono_family_with_cjk_fallback():
    """源码模式编辑框：JetBrains Mono + cs-ui 等宽回退链（中文先落随包普惠体）。"""
    _SETTINGS_FILE.unlink(missing_ok=True)
    h = RenderHarness()
    h.render(App)
    try:
        h.interact(lambda: _raw_toggle(h).on_click(None))
        style = _raw_field(h).text_style

        assert style.font_family == ui.monospace_family(), (
            f"源码模式英文字体应为随包等宽族：{style.font_family}"
        )
        expected = ui.monospace_font_fallback(style.weight)
        assert style.font_family_fallback == expected, (
            f"源码模式缺 cs-ui 等宽回退链：{style.font_family_fallback}"
        )
        assert style.font_family_fallback[:2] == [
            ui.BODY_FAMILY,
            ui.family_for_weight(ui.FontWeight.BOLD),
        ], f"源码模式中文回退应先落随包普惠体 Regular / Bold：{style.font_family_fallback[:2]}"
        assert style.font_family_fallback != ui.body_font_fallback(), (
            "回退链用了正文链（先系统字体），中文不会优先落到随包普惠体"
        )
    finally:
        h.dispose()


def test_mono_text_style_prefers_bundled_cjk_face_by_weight():
    """共享等宽样式工厂：常规 / 加粗各自把普惠体 Regular / Bold 排在回退链最前。"""
    regular = mono_text_style(color="#111111")
    bold = mono_text_style(color="#111111", weight=ui.FontWeight.BOLD)

    assert regular.font_family == ui.monospace_family()
    assert bold.font_family == ui.monospace_family()
    assert regular.font_family_fallback[:2] == [ui.BODY_FAMILY, ui.BOLD_FAMILY]
    assert bold.font_family_fallback[:2] == [ui.BOLD_FAMILY, ui.BODY_FAMILY]
    # 未指定的维度保持 None（继承主题），不在工厂里替控件拍值
    assert regular.size is None and regular.height is None and regular.italic is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
