"""窄窗口（半屏）适配护栏。

覆盖：
- 最小窗口尺寸必须低于常见屏幕的半屏宽度/高度（否则 Windows 分屏贴不上半屏）
- 状态栏在窄窗口切精简版（不再横向溢出），跨过阈值恢复完整版
- 设置面板 / 恢复面板的定宽盒子随窗口收窄，不再被半屏窗口裁掉两侧
"""

from pathlib import Path

import pytest
from ui import ft

import cs_text_editor.config.settings as cs
from cs_text_editor.app import App
from cs_text_editor.bootstrap import INITIAL_WINDOW_SIZE, MIN_WINDOW_SIZE
from cs_text_editor.views import recovery_dialog, settings_dialog
from cs_text_editor.views.status_bar import _is_compact_size
from tests.harness import RenderHarness, walk

# 设置文件隔离目录（受限环境下 pytest tmp_path 不可用，见 AGENT.md「标准验证流程」）
_SANDBOX = Path(__file__).resolve().parent / ".window-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)


# ---------------- 最小窗口尺寸 ----------------


def test_min_window_size_fits_common_half_screens():
    """2560×1600@200%（逻辑 1280×800）半屏 640×400；1920×1080@150% 半屏 640×360。"""
    min_w, min_h = MIN_WINDOW_SIZE
    assert 0 < min_w <= 640, f"最小宽度 {min_w} 大于半屏宽度 640，Windows 分屏会被卡住"
    assert 0 < min_h <= 360, f"最小高度 {min_h} 大于半屏高度 360"
    init_w, init_h = INITIAL_WINDOW_SIZE
    assert min_w < init_w and min_h < init_h, "最小尺寸必须小于初始尺寸"
    assert init_w == 1200 and init_h == 720, "初始窗口尺寸不应随最小尺寸调整而改变"


# ---------------- 状态栏窄屏精简版 ----------------


def test_compact_selector_treats_unknown_width_as_wide():
    """首帧前 / 无头渲染拿不到宽度（0/None）时保持完整版，不藏功能。"""
    assert _is_compact_size(ft.Size(0, 0)) is False
    assert _is_compact_size(ft.Size(None, None)) is False
    assert _is_compact_size(object()) is False


def test_compact_selector_boundary():
    assert _is_compact_size(ft.Size(500, 800)) is True
    assert _is_compact_size(ft.Size(719, 800)) is True
    assert _is_compact_size(ft.Size(720, 800)) is False
    assert _is_compact_size(ft.Size(1200, 720)) is False


@pytest.fixture
def app_harness(monkeypatch):
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(_SANDBOX / "settings.json"))
    h = RenderHarness()
    h.render(App)
    try:
        yield h
    finally:
        h.dispose()


def _resize(h: RenderHarness, width: int, height: int = 800) -> None:
    """模拟客户端上报 PageResizeEvent：驱动所有 use_page_size 监听者。"""
    listeners = list(vars(h.page).get("_resize_listeners", []))
    assert listeners, "状态栏未通过 use_page_size 订阅窗口尺寸"
    h.interact(lambda: [fn(ft.Size(width, height)) for fn in listeners])


def _texts(h: RenderHarness) -> list[str]:
    return [n.value for n in walk(h.tree) if isinstance(n, ft.Text) and isinstance(n.value, str)]


def test_status_bar_switches_to_compact_on_narrow_window(app_harness):
    h = app_harness
    # 初始（无头：宽度未知）走完整版
    assert "源码: 关" in _texts(h) and "换行: 开" in _texts(h)

    _resize(h, 640)
    texts = _texts(h)
    assert "源码: 关" not in texts and "换行: 开" not in texts, "窄窗口仍渲染完整版状态栏（会横向溢出）"
    assert "行 1  列 1" in texts, "精简状态栏必须保留行列位置"
    assert any("未命名" in t for t in texts), "精简状态栏必须保留文件名"

    _resize(h, 800)
    texts = _texts(h)
    assert "源码: 关" in texts and "换行: 开" in texts, "拉宽后应恢复完整版状态栏"


# ---------------- 弹层随窗口收窄 ----------------


def test_settings_dialog_box_clamps_to_window():
    assert settings_dialog._dialog_box_size(ft.Size(0, 0)) == (1040, 740)
    assert settings_dialog._dialog_box_size(ft.Size(1200, 800)) == (1040, 740)
    # 640×800 半屏：宽度收到窗口内（左右各留 16），高度仍按默认 740
    assert settings_dialog._dialog_box_size(ft.Size(640, 800)) == (608, 740)
    # 窗口再矮也留边距
    assert settings_dialog._dialog_box_size(ft.Size(640, 400)) == (608, 368)


def test_recovery_dialog_box_clamps_to_window():
    assert recovery_dialog._dialog_box_size(ft.Size(0, 0)) == (720, 560)
    assert recovery_dialog._dialog_box_size(ft.Size(1200, 800)) == (720, 560)
    assert recovery_dialog._dialog_box_size(ft.Size(640, 800)) == (608, 560)
    assert recovery_dialog._dialog_box_size(ft.Size(500, 400)) == (468, 368)
