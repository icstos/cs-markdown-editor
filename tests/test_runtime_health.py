"""运行时健康护栏：备份清理不占主线程、缓存有界、异常可定位。

这些测试保护的是 2026-12-10 两次 17 秒界面假死的修复，以及长期运行下
「越用越慢」的缓存膨胀。断言尽量落在行为与产物上；结构性断言（后台卸载）
用源码检查兜底，因为循环体是 build_backup_controller 的内部闭包。
"""

from __future__ import annotations

import datetime
import logging
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

from cs_markdown_editor.services import backup as bk
from cs_markdown_editor.services import shortcut
from cs_markdown_editor.utils import log as ulog
from cs_markdown_editor.utils import text_layout

ROOT = Path(__file__).resolve().parents[1]


def _settings(tmp_path: Path, **overrides) -> dict:
    settings = {
        "backup_dir": str(tmp_path / "backup"),
        "backup_enabled": True,
        "backup_retention_days": 30,
        "recover_untitled_days": 7,
    }
    settings.update(overrides)
    return settings


def _stale_day_dir(tmp_path: Path, days: int = 10) -> Path:
    day = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    path = tmp_path / "backup" / day
    path.mkdir(parents=True, exist_ok=True)
    return path


def _backup_file(day_dir: Path, name: str, metadata: dict, body: str = "正文") -> Path:
    path = day_dir / name
    path.write_text(
        bk.format_backup_header(metadata) + "\n\n" + body,
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# 备份清理：只读元数据头
# ---------------------------------------------------------------------------


def test_read_backup_header_matches_full_parse(tmp_path):
    """只读头部得到的元数据必须与全文解析完全一致。"""
    day_dir = _stale_day_dir(tmp_path)
    meta = {
        "timestamp": 1_700_000_000,
        "original_path": "/docs/中文 路径.md",
        "doc_id": "abc",
        "cursor_row": 3,
        "cursor_col": 5,
    }
    path = _backup_file(day_dir, "a.md.autosave", meta, "正文" * 1000)
    assert bk.read_backup_header(str(path)) == bk.parse_backup_file(str(path))[0]


def test_cleanup_never_reads_full_backup_body(monkeypatch, tmp_path):
    """过期清理若回退到 parse_backup_file（全文读），本测试立即杀红。

    这是 17 秒卡死的直接原因：4400 份 / 133MB 备份目录上的同步全文读取。
    """
    day_dir = _stale_day_dir(tmp_path)
    path = _backup_file(
        day_dir,
        "untitled.md.autosave",
        {"timestamp": 1_700_000_000, "original_path": ""},
        "x" * 200_000,
    )

    def _forbidden(*args, **kwargs):
        raise AssertionError("过期清理不应读取备份正文")

    monkeypatch.setattr(bk, "parse_backup_file", _forbidden)
    assert bk.cleanup_old_backups(_settings(tmp_path)) == 1
    assert not path.exists()


def test_read_backup_header_is_conservative_when_truncated(tmp_path):
    """超长元数据未被读完时返回 None（宁可留着，不误删用户备份）。"""
    day_dir = _stale_day_dir(tmp_path)
    path = day_dir / "long.md.autosave"
    path.write_text(
        bk.format_backup_header({"timestamp": 1, "original_path": "x" * (bk.HEADER_READ_LIMIT + 10)})
        + "\n\n正文",
        encoding="utf-8",
    )
    assert bk.read_backup_header(str(path)) is None
    assert path.exists()


def test_backup_loop_offloads_cleanup_from_event_loop():
    """定时清理必须走后台线程；同步执行会再次卡死主线程。"""
    source = (ROOT / "src/cs_markdown_editor/app/_backup_controller.py").read_text(encoding="utf-8")
    assert "await asyncio.to_thread(cleanup_old_backups, ctx.settings)" in source, (
        "定时清理必须卸载到后台线程"
    )
    assert 'with diagnostics.timed("备份 · 清理过期", inflight=False' in source, (
        "跨 await 的计时段不得占用 in-flight 槽，否则看门狗会指错操作"
    )


def test_backup_loop_offloads_full_backup_from_event_loop():
    """定时全量备份（所有标签 serialize + 写盘）也不得停在事件循环里。

    默认每 10 分钟一次，但大文档单轮可达数百毫秒——留在主线程就是周期性卡顿，
    且会与「用户此刻正在输入」撞车。与清理同理必须 `to_thread` + `inflight=False`。
    """
    source = (ROOT / "src/cs_markdown_editor/app/_backup_controller.py").read_text(encoding="utf-8")
    assert "await asyncio.to_thread(_backup_all_tabs)" in source, (
        "定时全量备份必须卸载到后台线程"
    )


def test_image_io_offloaded_from_event_loop():
    """远程图片的 urlopen 最长 10s，不得在事件循环线程直接执行。"""
    source = (ROOT / "src/cs_markdown_editor/views/editor/_image.py").read_text(encoding="utf-8")
    assert source.count("await asyncio.to_thread(_fetch_image_bytes") == 2
    assert "await asyncio.to_thread(_write)" in source


# ---------------------------------------------------------------------------
# 缓存有界
# ---------------------------------------------------------------------------


def test_shortcut_cache_is_bounded(monkeypatch, tmp_path):
    """浏览过多少 .lnk 就积累多少条的无界缓存必须被裁掉。"""
    lnk = tmp_path / "fake.lnk"
    lnk.write_bytes(b"")
    monkeypatch.setattr(shortcut, "_parse_lnk_bytes", lambda *_: None)
    monkeypatch.setattr(shortcut, "_ps_resolve", lambda _: str(tmp_path / "target.txt"))

    saved = dict(shortcut._cache)
    shortcut._cache.clear()
    try:
        for i in range(shortcut._SHORTCUT_CACHE_MAX + 20):
            p = tmp_path / f"f{i}.lnk"
            p.write_bytes(b"")
            shortcut.resolve_shortcut_target(str(p))
        assert len(shortcut._cache) == shortcut._SHORTCUT_CACHE_MAX
    finally:
        shortcut._cache.clear()
        shortcut._cache.update(saved)


def test_image_size_cache_is_bounded(monkeypatch):
    saved = dict(text_layout._img_size_cache)
    text_layout._img_size_cache.clear()
    monkeypatch.setattr(text_layout, "_read_image_size", lambda _src: (100, 80))
    try:
        for i in range(text_layout._IMG_SIZE_CACHE_MAX + 10):
            text_layout.image_fit_size(f"/virtual/{i}.png")
        assert len(text_layout._img_size_cache) == text_layout._IMG_SIZE_CACHE_MAX
    finally:
        text_layout._img_size_cache.clear()
        text_layout._img_size_cache.update(saved)


def test_char_width_cache_is_bounded(monkeypatch):
    saved = dict(text_layout._char_width_cache)
    text_layout._char_width_cache.clear()
    monkeypatch.setattr(text_layout, "_measure_uncached", lambda *_: 8.0)
    try:
        for i in range(text_layout._CHAR_WIDTH_CACHE_MAX + 10):
            text_layout.measure_text_width(chr(0x10000 + i), text_layout.FONT_MAIN, 16)
        assert len(text_layout._char_width_cache) <= text_layout._CHAR_WIDTH_CACHE_MAX
    finally:
        text_layout._char_width_cache.clear()
        text_layout._char_width_cache.update(saved)


# ---------------------------------------------------------------------------
# 异常可定位
# ---------------------------------------------------------------------------


def test_user_visible_failures_leave_a_log_record():
    """UI 只说「失败」不够：用户可见的失败必须同时留一条带堆栈的日志。"""
    checks = (
        ("src/cs_markdown_editor/app/_git_controller.py", 'log.warning("Git 操作失败 op=%s", op, exc_info=err)'),
        ("src/cs_markdown_editor/app/_file_dialogs.py", 'log.debug("复制路径到剪贴板失败 path=%s", path, exc_info=True)'),
        ("src/cs_markdown_editor/services/recovery.py", 'log.debug("写会话哨兵失败'),
        ("src/cs_markdown_editor/services/recovery.py", 'log.debug("会话哨兵读取/解析失败'),
        ("src/cs_markdown_editor/views/editor/_image.py", 'log.warning("图片另存为写盘失败'),
    )
    for rel, needle in checks:
        source = (ROOT / rel).read_text(encoding="utf-8")
        assert needle in source, f"{rel} 缺少日志埋点：{needle}"


def test_session_header_identifies_app_and_ui_versions():
    """会话头必须能回连到「哪个版本」，否则用户报的 bug 无从复现。"""
    text = ulog.session_header()
    for field in ("应用", "cs-ui", "flet", "Python", "会话"):
        assert field in text, f"会话头缺 {field}"
    assert "应用    : ?" not in text, "源码运行也应从 pyproject 读到应用版本"


def test_uninstall_restores_global_excepthooks(tmp_path):
    """拆除日志后不得留下指向已卸载模块的全局钩子。"""
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_hooks = (sys.excepthook, threading.excepthook, sys.unraisablehook)
    for handler in saved_handlers:
        root.removeHandler(handler)
    try:
        ulog.setup(level="DEBUG", log_dir=str(tmp_path), console=False, force=True)
        assert sys.excepthook is ulog._excepthook
        ulog.uninstall()
        assert sys.excepthook is saved_hooks[0]
        assert threading.excepthook is saved_hooks[1]
        assert sys.unraisablehook is saved_hooks[2]
    finally:
        ulog.uninstall()
        root.setLevel(logging.WARNING)
        for handler in saved_handlers:
            root.addHandler(handler)
        sys.excepthook, threading.excepthook, sys.unraisablehook = saved_hooks


def test_flet_callback_error_keeps_dart_message(tmp_path):
    """Flutter 侧错误没有 Python traceback，现场文件必须原样保留 Dart 消息。"""
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_hooks = (sys.excepthook, threading.excepthook, sys.unraisablehook)
    for handler in saved_handlers:
        root.removeHandler(handler)
    try:
        ulog.setup(level="DEBUG", log_dir=str(tmp_path), console=False, force=True)
        page = MagicMock()
        page.on_error = None
        page.run_task = None
        ulog.attach_flet(page)
        assert callable(page.on_error)

        event = MagicMock()
        event.error = None
        event.message = None
        event.data = "type 'X' is not a subtype of type 'Y'"
        page.on_error(event)

        files = list(tmp_path.glob("crash-*-flet-callback.log"))
        assert files, "Flet 回调异常必须落现场文件"
        body = files[0].read_text(encoding="utf-8")
        assert "is not a subtype" in body
        assert "线程栈" in body
    finally:
        ulog.uninstall()
        root.setLevel(logging.WARNING)
        for handler in saved_handlers:
            root.addHandler(handler)
        sys.excepthook, threading.excepthook, sys.unraisablehook = saved_hooks
