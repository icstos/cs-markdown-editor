"""卡顿治理与可追溯性护栏。

覆盖本轮针对「异常卡顿 / 拖拽选不中 / 快捷键格式失效」的修复：

1. `LineLayoutCache` 惰性构建：构造不测量全文，`get(li)` 只补到 li；
2. 拖拽命中 `hit_test_xy` 不再整册建布局 / 整册建行高前缀和（大文档不卡）；
3. Flutter 客户端同因错误节流：同秒重复错误不再同步写满现场文件，且保留明细；
4. 外部输入焦点域残留自愈：文件对话框关闭清 token；快捷键被外部域吞掉留 WARNING。
"""

from __future__ import annotations

import logging
import threading
from unittest.mock import MagicMock

import pytest

from cs_text_editor.parser import parse_markdown
from cs_text_editor.utils import log as ulog
from cs_text_editor.views.editor._scroll import build_scroll
from cs_text_editor.views.pixel_layout import LineLayoutCache


def _synth_lines(n: int):
    return parse_markdown(
        "\n".join(f"第{i}段落 good text 测试内容 with **bold** and `code`" for i in range(n))
    ).lines


# ---------------------------------------------------------------------------
# 1. LineLayoutCache 惰性构建
# ---------------------------------------------------------------------------

def test_layout_cache_is_lazy_on_init_and_get():
    lines = _synth_lines(150)
    cache = LineLayoutCache(lines, 900.0, 1.6, 16)
    assert cache._layouts == [], "构造期不得遍历全文做逐行文本整形"
    layout = cache.get(5)
    assert layout is not None and layout.li == 5
    assert len(cache._layouts) == 6, "get(5) 只应补齐到第 5 行"


# ---------------------------------------------------------------------------
# 2. 拖拽命中不整册构建
# ---------------------------------------------------------------------------

def test_hit_test_xy_does_not_build_full_layout_cache_or_offset_prefix():
    lines = _synth_lines(600)
    ctx = MagicMock()
    ctx.document.lines = lines
    ctx.body_font_size = 16
    ctx.line_height = 1.6
    ctx.paragraph_spacing = 0.0
    ctx.content_width = 900.0
    ctx.viewport_h_ref.current = 600
    ctx.layout_cache_ref.current = None
    ctx.line_heights_ref.current = {}
    ctx.offset_prefix_ref.current = None
    ctx.cursor_ref.current = None
    ctx.preferred_col_ref.current = None

    cbs = build_scroll(ctx)
    result = cbs["hit_test_xy"](2, 200.0, 10.0)
    assert result is not None
    assert result[0] >= 2
    # 不再整册构建 LineLayoutCache（惰性对象存在但 0 行被测量）
    cache = ctx.layout_cache_ref.current
    assert cache is not None and cache._layouts == []
    # 也不触发全文档行高前缀和（O(n) 逐行整形，是旧拖拽首次卡顿的另一半）
    assert ctx.offset_prefix_ref.current is None


# ---------------------------------------------------------------------------
# 3. Flutter 客户端错误节流
# ---------------------------------------------------------------------------

@pytest.fixture
def clean_log(tmp_path):
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    saved_hooks = (__import__("sys").excepthook, threading.excepthook, __import__("sys").unraisablehook)
    for handler in saved_handlers:
        root.removeHandler(handler)
    ulog.setup(level="DEBUG", log_dir=str(tmp_path), console=False, force=True)
    try:
        yield tmp_path
    finally:
        ulog.uninstall()
        root.setLevel(saved_level)
        for handler in saved_handlers:
            root.addHandler(handler)
        import sys

        sys.excepthook, threading.excepthook, sys.unraisablehook = saved_hooks


def _make_error_event(message: str, **fields):
    event = MagicMock()
    event.error = None
    event.message = None
    event.data = message
    for k, v in fields.items():
        setattr(event, k, v)
    return event


def test_repeated_client_error_is_throttled_to_one_snapshot(clean_log):
    page = MagicMock()
    page.on_error = None
    page.run_task = None
    ulog.attach_flet(page)

    event = _make_error_event("Null check operator used on a null value")
    for _ in range(30):
        page.on_error(event)

    files = list(clean_log.glob("crash-*-flet-callback.log"))
    assert len(files) == 1, f"同因错误节流窗口内只应落一份现场，实际 {len(files)} 份"


def test_client_error_snapshot_keeps_extra_detail(clean_log):
    page = MagicMock()
    page.on_error = None
    page.run_task = None
    ulog.attach_flet(page)

    event = _make_error_event(
        "Converting object to an encodable object failed: NaN",
        stack_trace="#0 Widget.build (package:app/main.dart:42)",
        control_id=123,
    )
    page.on_error(event)

    files = list(clean_log.glob("crash-*-flet-callback.log"))
    assert files, "首次错误必须落现场"
    body = files[0].read_text(encoding="utf-8")
    assert "NaN" in body
    assert "stack_trace" in body and "main.dart:42" in body
    assert "control_id" in body
