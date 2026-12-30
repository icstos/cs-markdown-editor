"""外部文件系统变化监测测试（事件驱动 + 轮询回退）。

覆盖 views.sidebar：
- tree_signature：树内容 → 签名（文件增删/嵌套目录可区分、无变化签名稳定）
- poll_fs_changes：外部创建/删除文件触发 on_change、稳定后静默、
  基准预置（应用内重扫同步）不重复上报、should_stop 优雅退出

时序测试用极短 interval（0.05s）+ _wait_for 条件等待（5s 超时兜底），
避免固定 sleep 在慢机器上的 flake；async 协程用 asyncio.run 直接驱动
（与 test_open_folder 一致，不引入 pytest-asyncio）。
"""

import asyncio
import os
import time
import types

from cs_text_editor.services.file_tree import (
    poll_fs_changes,
    scan_files,
    tree_signature,
    watch_fs_changes,
)

# ---- tree_signature：签名与树内容一一对应 ----


def test_signature_stable_without_change(tmp_path):
    """无文件变化时两次扫描签名一致。"""
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    sig1 = tree_signature(scan_files(str(tmp_path)))
    sig2 = tree_signature(scan_files(str(tmp_path)))
    assert sig1 == sig2


def test_signature_distinguishes_create(tmp_path):
    """新增文件 → 签名变化。"""
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    sig1 = tree_signature(scan_files(str(tmp_path)))
    (tmp_path / "b.md").write_text("y", encoding="utf-8")
    sig2 = tree_signature(scan_files(str(tmp_path)))
    assert sig1 != sig2


def test_signature_distinguishes_delete(tmp_path):
    """删除文件 → 签名变化。"""
    a = tmp_path / "a.md"
    a.write_text("x", encoding="utf-8")
    (tmp_path / "b.md").write_text("y", encoding="utf-8")
    sig1 = tree_signature(scan_files(str(tmp_path)))
    a.unlink()
    sig2 = tree_signature(scan_files(str(tmp_path)))
    assert sig1 != sig2


def test_signature_covers_nested_dirs(tmp_path):
    """嵌套目录与其中文件均进入签名（目录相对路径累积）。"""
    d = tmp_path / "sub"
    d.mkdir()
    (d / "a.md").write_text("x", encoding="utf-8")
    sig = tree_signature(scan_files(str(tmp_path)))
    assert "/sub" in sig
    assert "a.md" in sig


def test_signature_distinguishes_rename(tmp_path):
    """重命名（= 删旧 + 建新）→ 签名变化。"""
    p = tmp_path / "old.md"
    p.write_text("x", encoding="utf-8")
    sig1 = tree_signature(scan_files(str(tmp_path)))
    os.rename(p, tmp_path / "new.md")
    sig2 = tree_signature(scan_files(str(tmp_path)))
    assert sig1 != sig2


# ---- poll_fs_changes：轮询协程行为 ----


async def _wait_for(cond, timeout: float = 5.0) -> bool:
    """条件等待：每 20ms 轮询一次 cond，超时返回 False（测试兜底）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        await asyncio.sleep(0.02)
    return False


async def _drive_poll(root, base, changes, stop, checks):
    """公共驱动：启动轮询任务 → 依次执行 checks（异步回调）→ 收尾退出。"""
    task = asyncio.create_task(
        poll_fs_changes(
            root,
            0.05,
            base,
            lambda: changes.append(1),
            lambda: stop["flag"],
        )
    )
    try:
        for check in checks:
            assert await check(), "条件等待超时"
    finally:
        stop["flag"] = True
        try:
            await asyncio.wait_for(task, timeout=2.0)
        except TimeoutError:
            task.cancel()


def test_poll_detects_external_create_and_delete(tmp_path):
    """外部创建 → 上报一次；外部删除 → 再上报；稳定后静默。"""
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    base = types.SimpleNamespace(current=None)
    changes: list[int] = []
    stop = {"flag": False}

    async def run():
        async def stable_no_change():
            # 基准初始化后观察 3 个周期以上，无变化不应上报
            if not await _wait_for(lambda: base.current is not None):
                return False
            await asyncio.sleep(0.2)
            return changes == []

        async def create_reported():
            (tmp_path / "new.md").write_text("n", encoding="utf-8")
            return await _wait_for(lambda: len(changes) == 1)

        async def delete_reported():
            (tmp_path / "new.md").unlink()
            return await _wait_for(lambda: len(changes) == 2)

        async def back_to_silent():
            await asyncio.sleep(0.2)
            return changes == [1, 1]

        await _drive_poll(
            str(tmp_path), base, changes, stop,
            [stable_no_change, create_reported, delete_reported, back_to_silent],
        )

    asyncio.run(run())


def test_poll_preset_base_silent(tmp_path):
    """基准已预置（应用内重扫同步场景）：内容未变时轮询静默。"""
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    base = types.SimpleNamespace(
        current=tree_signature(scan_files(str(tmp_path)))
    )
    changes: list[int] = []
    stop = {"flag": False}

    async def run():
        async def silent():
            await asyncio.sleep(0.25)
            return changes == []

        await _drive_poll(str(tmp_path), base, changes, stop, [silent])

    asyncio.run(run())


def test_poll_reports_after_preset_base_changes(tmp_path):
    """基准预置后外部仍变化 → 正常上报（预置不会漏报真实外部变更）。"""
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    base = types.SimpleNamespace(
        current=tree_signature(scan_files(str(tmp_path)))
    )
    changes: list[int] = []
    stop = {"flag": False}

    async def run():
        async def external_change_reported():
            (tmp_path / "ext.md").write_text("e", encoding="utf-8")
            return await _wait_for(lambda: len(changes) == 1)

        await _drive_poll(str(tmp_path), base, changes, stop, [external_change_reported])

    asyncio.run(run())


# ---- watch_fs_changes：事件驱动监测（watchdog 优先，不可用时回退轮询）----


def _drive_watch(root, base, changes, stop, checks, **kwargs):
    """公共驱动：启动事件监测任务 → 依次执行 checks → 收尾退出。"""
    async def run():
        task = asyncio.create_task(
            watch_fs_changes(
                root,
                base,
                lambda: changes.append(1),
                should_stop=lambda: stop["flag"],
                **kwargs,
            )
        )
        try:
            for check in checks:
                assert await check(), "条件等待超时"
        finally:
            stop["flag"] = True
            try:
                await asyncio.wait_for(task, timeout=6.0)
            except TimeoutError:
                task.cancel()
    asyncio.run(run())


def test_watch_detects_create_and_delete(tmp_path):
    """事件驱动：外部新建 / 删除 → 各上报一次；稳定后静默。"""
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    base = types.SimpleNamespace(current=None)
    changes: list[int] = []
    stop = {"flag": False}

    async def stable():
        # 基准初始化（事件监测在观察开始前建基准）后短暂观察，不应上报
        await asyncio.sleep(0.35)
        return base.current is not None and changes == []

    async def create_reported():
        (tmp_path / "new.md").write_text("n", encoding="utf-8")
        return await _wait_for(lambda: len(changes) == 1)

    async def delete_reported():
        (tmp_path / "new.md").unlink()
        return await _wait_for(lambda: len(changes) == 2)

    async def silent_after():
        await asyncio.sleep(0.4)
        return changes == [1, 1]

    _drive_watch(
        str(tmp_path), base, changes, stop,
        [stable, create_reported, delete_reported, silent_after],
    )


def test_watch_ignores_content_modification(tmp_path):
    """只改文件内容（树结构不变）→ 不触发重扫（保存自己的文件不该抖树）。"""
    target = tmp_path / "a.md"
    target.write_text("x", encoding="utf-8")
    base = types.SimpleNamespace(current=None)
    changes: list[int] = []
    stop = {"flag": False}

    async def modify_unreported():
        await asyncio.sleep(0.3)
        target.write_text("new content", encoding="utf-8")
        await asyncio.sleep(0.5)
        return changes == []

    _drive_watch(str(tmp_path), base, changes, stop, [modify_unreported])


def test_watch_reports_dot_entries_but_ignores_vendor_dirs(tmp_path):
    """`.` 开头的目录与普通目录同样纳入监测；node_modules 仍忽略（与 scan_files 同一规则）。"""
    (tmp_path / "node_modules").mkdir()
    (tmp_path / ".hidden").mkdir()
    base = types.SimpleNamespace(current=None)
    changes: list[int] = []
    stop = {"flag": False}

    async def hidden_reported():
        await asyncio.sleep(0.3)
        (tmp_path / ".hidden" / "y.md").write_text("1", encoding="utf-8")
        return await _wait_for(lambda: len(changes) == 1)

    async def vendor_unreported():
        (tmp_path / "node_modules" / "x.js").write_text("1", encoding="utf-8")
        await asyncio.sleep(0.5)
        return changes == [1]

    _drive_watch(str(tmp_path), base, changes, stop, [hidden_reported, vendor_unreported])


def test_watch_falls_back_to_poll_without_watchdog(tmp_path, monkeypatch):
    """watchdog 不可用 → 自动回退到轮询监控。"""
    import cs_text_editor.services.file_tree as ft

    monkeypatch.setattr(ft, "_watchdog_modules", lambda: None)
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    base = types.SimpleNamespace(current=None)
    changes: list[int] = []
    stop = {"flag": False}

    async def baseline_ready():
        # 轮询回退路径同样先建基准；基准未就绪就创建会被算进基准、看不到变化
        return await _wait_for(lambda: base.current is not None)

    async def create_reported():
        (tmp_path / "new.md").write_text("n", encoding="utf-8")
        return await _wait_for(lambda: len(changes) == 1)

    _drive_watch(
        str(tmp_path), base, changes, stop,
        [baseline_ready, create_reported], fallback_interval=0.05,
    )


def test_sidebar_uses_event_driven_watcher():
    """装配层护栏：侧边栏必须走事件驱动监测，不得退回固定间隔全树重扫。

    结构断言（装配是组件内部闭包，行为测试覆盖不到"用了哪个实现"）：
    `views/sidebar.py` 只允许调用 `watch_fs_changes`；直接调 `poll_fs_changes`
    等于把「空闲时每 2s 重扫整棵树」重新装回去。
    """
    from pathlib import Path

    src = Path(__file__).resolve().parent.parent / "src" / "cs_text_editor" / "views" / "sidebar.py"
    text = src.read_text(encoding="utf-8")
    assert "await watch_fs_changes(" in text, "侧边栏未接入事件驱动监测"
    assert "poll_fs_changes(" not in text, "侧边栏仍在直接轮询（事件驱动被绕过）"


def test_watch_reconcile_interval_is_not_fast_polling():
    """自愈重算必须远慢于事件延迟，否则等于把「2s 全树轮询」原样装回来。

    事件驱动的价值在「空闲零开销」，若保底重算仍按秒级跑，就只是换了个名字的轮询。
    """
    from cs_text_editor.services.file_tree import FS_RECONCILE_INTERVAL

    assert FS_RECONCILE_INTERVAL >= 30.0, (
        f"自愈间隔 {FS_RECONCILE_INTERVAL}s 太短（应 ≥30s，默认 60s）"
    )
