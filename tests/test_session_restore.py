"""会话恢复（关闭时记住会话，再次启动恢复）的护栏测试。

覆盖四层：

1. `services.session.build_snapshot`：只记有路径的普通编辑标签；滚动位置只挂在该组
   激活标签上；未命名草稿与对比标签不进快照；激活被跳过时回落该组首个可恢复标签。
2. `normalize` / `load_snapshot` / `save_snapshot` / `clear_snapshot`：版本或结构
   非法 → 忽略；读写往返一致；损坏文件不抛错；清除生效。
3. `restore_plan`：装载文件（与普通打开同一 `load_document` 口径）、跳过失效条目、
   激活位置重映射、滚动行号按装载后行数钳制；右组全失效 → 不拆分的降级；左组全
   失效而右组仍在 → 收归左组（单编辑器）。
4. `app._session_controller`：`plan_startup_session` 生成初始状态（标签/拆分/激活/
   滚动锚点）；`save_session` 采集运行时 ref 状态落盘（设置关闭不写盘）；
   `clear_session` 删快照；设置面板关闭「记住会话」开关 → 清快照 + 清工作区文件夹。

外加 App 级集成：带快照启动时初始 state 确为恢复结果（标签分属左右组、拆分态、
激活、滚动锚点），并且 tags 走 `new_tab` 工厂（带 `_tid`）。
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.app import App
from cs_markdown_editor.app._render import _anchor_line
from cs_markdown_editor.app._session_controller import (
    STARTUP_SESSION_LEFT,
    STARTUP_SESSION_RIGHT,
    StartupSession,
    build_session_controller,
    plan_startup_session,
)
from cs_markdown_editor.app._settings_controller import build_settings_controller
from cs_markdown_editor.services.session import (
    SESSION_VERSION,
    RestorePlan,
    build_snapshot,
    clear_snapshot,
    load_snapshot,
    normalize,
    restore_plan,
    save_snapshot,
)
from tests.harness import RenderHarness, walk


@pytest.fixture
def sandbox_settings(monkeypatch, tmp_path):
    """把 settings.json / session.json 一起隔离到 tmp 目录（二者同目录派生）。"""
    target = tmp_path / "settings.json"
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(target))
    return tmp_path


def _md_lines(n: int) -> str:
    return "\n".join(f"L{i:02d} 正文" for i in range(n))


def _write(path: Path, text: str) -> str:
    path.write_text(text, encoding="utf-8")
    return str(path)


def _snapshot(left=(), right=(), split=False, active_pane=0):
    """手工构造一份规整快照（left/right 为 (path, scroll_top) 序列）。"""

    def _entries(items):
        return {
            "tabs": [
                {"path": p, "display_name": None, "scroll_top": s} for p, s in items
            ],
            "active": 0,
        }

    left_e = _entries(left)
    right_e = _entries(right)
    if left_e["tabs"]:
        left_e["active"] = 0
    else:
        left_e["active"] = -1
    if right_e["tabs"]:
        right_e["active"] = 0
    else:
        right_e["active"] = -1
    return {
        "version": SESSION_VERSION,
        "saved_at": "2026-12-20T11:41:54",
        "split": split,
        "active_pane": active_pane,
        "left": left_e,
        "right": right_e,
    }


# ---------------------------------------------------------------------------
# 1. build_snapshot
# ---------------------------------------------------------------------------


def test_build_snapshot_records_path_tabs_and_active_scroll_only():
    tabs = [
        {"group": 0, "file_path": "a.md"},
        {"group": 0, "file_path": "b.md"},
        {"group": 0, "file_path": None, "dirty": True},      # 未命名草稿 → 跳过
        {"group": 0, "type": "diff", "left_path": "x", "right_path": "y"},  # 对比 → 跳过
        {"group": 1, "file_path": "c.md"},
        {"group": 1, "file_path": "d.md", "display_name": "别名.md"},
    ]

    snap = build_snapshot(
        tabs,
        active_index_left=1,       # b.md
        active_index_right=5,      # d.md（带 display_name）
        split=True,
        active_pane=1,
        scroll_left=4,
        scroll_right=9,
        saved_at="2026-12-20T11:41:54",
    )

    assert snap["version"] == SESSION_VERSION
    assert snap["saved_at"] == "2026-12-20T11:41:54"
    assert snap["split"] is True and snap["active_pane"] == 1
    assert [r["path"] for r in snap["left"]["tabs"]] == ["a.md", "b.md"]
    assert snap["left"]["active"] == 1
    # 滚动位置只挂在激活标签（a.md 非激活 → None）
    assert [r["scroll_top"] for r in snap["left"]["tabs"]] == [None, 4]
    assert [r["path"] for r in snap["right"]["tabs"]] == ["c.md", "d.md"]
    assert snap["right"]["active"] == 1
    assert [r["scroll_top"] for r in snap["right"]["tabs"]] == [None, 9]
    assert snap["right"]["tabs"][1]["display_name"] == "别名.md"


def test_build_snapshot_active_on_skipped_tab_falls_back_to_first_restorable():
    tabs = [
        {"group": 0, "file_path": None, "dirty": True},  # 激活项是未命名草稿（被跳过）
        {"group": 0, "file_path": "a.md"},
    ]
    snap = build_snapshot(tabs, active_index_left=0, active_index_right=0,
                          split=False, active_pane=0, scroll_left=30)
    assert snap["left"]["active"] == 0
    assert snap["split"] is False
    assert snap["right"]["tabs"] == [] and snap["right"]["active"] == -1
    # 激活项被跳过 → 滚动位置无处可挂（不误挂到 a.md 上）
    assert snap["left"]["tabs"][0]["scroll_top"] is None


def test_build_snapshot_without_split_ignores_right_group():
    tabs = [
        {"group": 0, "file_path": "a.md"},
        {"group": 1, "file_path": "c.md"},  # 防御：单编辑器态不应有右组
    ]
    snap = build_snapshot(tabs, active_index_left=0, active_index_right=1,
                          split=False, active_pane=0, scroll_right=8)
    assert snap["split"] is False
    assert snap["right"]["tabs"] == []
    assert snap["active_pane"] == 0


# ---------------------------------------------------------------------------
# 2. normalize / 读写
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw", [
    None, [], "x", {},
    {"version": 999, "left": {"tabs": [], "active": 0}},
    {"version": SESSION_VERSION, "left": "bad", "right": {"tabs": [], "active": 0}},
    {"version": SESSION_VERSION, "left": {"tabs": []}, "right": {"tabs": []}},  # 空快照
])
def test_normalize_rejects_invalid(raw):
    assert normalize(raw) is None


def test_normalize_clamps_active_and_drops_invalid_records():
    raw = {
        "version": SESSION_VERSION,
        "split": False,
        "left": {
            "tabs": [
                {"path": "a.md", "scroll_top": 3},
                {"path": ""},                 # 无路径 → 丢
                {"path": "a.md"},             # 组内重复 → 丢
                {"path": "b.md", "scroll_top": -1},
            ],
            "active": 99,
        },
        "right": {"tabs": [{"path": "c.md"}], "active": 0},  # split=False → 右组被清
    }
    snap = normalize(raw)
    assert snap is not None
    assert [r["path"] for r in snap["left"]["tabs"]] == ["a.md", "b.md"]
    assert snap["left"]["active"] == 1  # 钳制到最后一个
    assert snap["left"]["tabs"][1]["scroll_top"] is None
    assert snap["split"] is False and snap["right"]["tabs"] == []


def test_save_load_clear_roundtrip(sandbox_settings):
    snap = _snapshot(left=[("a.md", 3)], right=[("c.md", 1)], split=True, active_pane=1)
    assert save_snapshot(snap) is True
    path = sandbox_settings / "session.json"
    assert path.is_file()
    loaded = load_snapshot()
    assert loaded == normalize(snap)
    clear_snapshot()
    assert not path.exists()
    assert load_snapshot() is None
    clear_snapshot()  # 再清一次（不存在）不抛错


def test_load_snapshot_corrupt_file_returns_none(sandbox_settings):
    (sandbox_settings / "session.json").write_text("{not json", encoding="utf-8")
    assert load_snapshot() is None


# ---------------------------------------------------------------------------
# 3. restore_plan
# ---------------------------------------------------------------------------


def test_restore_plan_loads_documents_and_maps_active(sandbox_settings, tmp_path):
    a = _write(tmp_path / "a.md", "# A\n\n" + _md_lines(20))
    b = _write(tmp_path / "b.md", _md_lines(30))
    c = _write(tmp_path / "c.md", _md_lines(15))
    snap = normalize({
        "version": SESSION_VERSION,
        "saved_at": "s",
        "split": True,
        "active_pane": 1,
        "left": {"tabs": [
            {"path": a, "display_name": None, "scroll_top": None},
            {"path": b, "display_name": None, "scroll_top": 6},
        ], "active": 1},
        "right": {"tabs": [
            {"path": c, "display_name": "别名.md", "scroll_top": 1},
        ], "active": 0},
    })

    plan = restore_plan(snap)
    assert isinstance(plan, RestorePlan)
    assert plan.split is True and plan.active_pane == 1
    assert [t.path for t in plan.left] == [a, b]
    assert [t.path for t in plan.right] == [c]
    assert plan.active_left == 1 and plan.active_right == 0
    assert plan.scroll_left == 6 and plan.scroll_right == 1
    assert plan.left[0].scroll_top is None  # 非激活标签不携带滚动位置
    # 文档按普通打开同一装载口径（load_document）：.md → Markdown 行结构
    assert [ln.raw for ln in plan.left[0].document.lines][:3] == ["# A", "", "L00 正文"]
    assert plan.right[0].display_name == "别名.md"


def test_restore_plan_plain_text_document_has_no_scroll_anchor(sandbox_settings, tmp_path):
    """纯文本文档整篇是一个代码块行：行号口径没有滚动锚点（钳制后为 None）。"""
    txt = _write(tmp_path / "note.txt", "print('hi')\nprint('bye')\n")
    snap = normalize({
        "version": SESSION_VERSION,
        "split": False,
        "left": {"tabs": [{"path": txt, "scroll_top": 5}], "active": 0},
        "right": {"tabs": [], "active": -1},
    })
    plan = restore_plan(snap)
    assert plan is not None
    assert getattr(plan.left[0].document, "plain", False) is True
    assert plan.scroll_left is None


def test_restore_plan_skips_missing_and_remaps_active(sandbox_settings, tmp_path):
    a = _write(tmp_path / "a.md", _md_lines(10))
    gone = str(tmp_path / "gone.md")
    bad_png = _write(tmp_path / "pic.png", "not really png")
    snap = normalize({
        "version": SESSION_VERSION,
        "split": True,
        "active_pane": 0,
        "left": {"tabs": [
            {"path": gone, "scroll_top": 5},
            {"path": a, "scroll_top": None},
        ], "active": 0},   # 激活项（gone）已失效 → 回落首个可恢复标签
        "right": {"tabs": [
            {"path": bad_png, "scroll_top": 2},  # 非可编辑文本类型 → 跳过
        ], "active": 0},
    })

    plan = restore_plan(snap)
    assert plan is not None
    assert [t.path for t in plan.left] == [a]
    assert plan.active_left == 0
    # 激活项被跳过 → 滚动位置不沾到其它标签
    assert plan.scroll_left is None
    # 右组全失效 → 拆分不再成立（降级为单编辑器）
    assert plan.right == ()
    assert plan.split is False and plan.active_pane == 0
    assert plan.scroll_right is None


def test_restore_plan_collapses_to_left_when_left_all_invalid(sandbox_settings, tmp_path):
    c = _write(tmp_path / "c.md", _md_lines(8))
    snap = normalize({
        "version": SESSION_VERSION,
        "split": True,
        "active_pane": 1,
        "left": {"tabs": [{"path": str(tmp_path / "gone.md")}], "active": 0},
        "right": {"tabs": [{"path": c, "scroll_top": 3}], "active": 0},
    })
    plan = restore_plan(snap)
    assert plan is not None
    assert [t.path for t in plan.left] == [c]
    assert plan.right == ()
    assert plan.split is False
    assert plan.active_pane == 0
    assert plan.scroll_left == 3
    assert plan.scroll_right is None


def test_restore_plan_clamps_scroll_to_document_length(sandbox_settings, tmp_path):
    short = _write(tmp_path / "short.md", _md_lines(3))
    snap = normalize({
        "version": SESSION_VERSION,
        "split": False,
        "left": {"tabs": [{"path": short, "scroll_top": 999}], "active": 0},
        "right": {"tabs": [], "active": -1},
    })
    plan = restore_plan(snap)
    assert plan is not None
    assert plan.scroll_left == 2  # len(lines)-1 = 2


def test_restore_plan_returns_none_when_everything_invalid(sandbox_settings, tmp_path):
    snap = normalize({
        "version": SESSION_VERSION,
        "split": False,
        "left": {"tabs": [{"path": str(tmp_path / "gone.md")}], "active": 0},
        "right": {"tabs": [], "active": -1},
    })
    assert restore_plan(snap) is None


# ---------------------------------------------------------------------------
# 4. 控制器：启动计划 / 采集保存 / 清除 / 设置开关
# ---------------------------------------------------------------------------


def test_plan_startup_session_builds_initial_state(sandbox_settings, tmp_path):
    a = _write(tmp_path / "a.md", _md_lines(12))
    c = _write(tmp_path / "c.md", _md_lines(15))
    snap = normalize({
        "version": SESSION_VERSION,
        "saved_at": "s",
        "split": True,
        "active_pane": 1,
        "left": {"tabs": [{"path": a, "scroll_top": 4}], "active": 0},
        "right": {"tabs": [{"path": c, "scroll_top": 7}], "active": 0},
    })
    assert save_snapshot(snap) is True

    startup = plan_startup_session({"restore_session": True})
    assert isinstance(startup, StartupSession) and startup.restored is True
    assert [t["file_path"] for t in startup.tabs] == [a, c]
    assert [t["group"] for t in startup.tabs] == [0, 1]
    assert all("_tid" in t for t in startup.tabs)  # 走 new_tab 工厂
    assert startup.split_editor is True and startup.active_pane == 1
    assert startup.active_index_left == 0 and startup.active_index_right == 1
    assert startup.active_index == 1  # 焦点在右组 → 全局激活 = 右组激活
    assert startup.scroll_anchors == ((STARTUP_SESSION_LEFT, 4), (STARTUP_SESSION_RIGHT, 7))
    assert startup.right_session_seed == STARTUP_SESSION_RIGHT
    # 锚点按组会话号取值：左视口（0）拿 4，右视口（1）拿 7
    assert _anchor_line(startup.scroll_anchors, 0) == 4
    assert _anchor_line(startup.scroll_anchors, 1) == 7


def test_plan_startup_session_skips_when_setting_off_or_no_snapshot(sandbox_settings, tmp_path):
    a = _write(tmp_path / "a.md", _md_lines(5))
    save_snapshot(normalize({
        "version": SESSION_VERSION, "split": False,
        "left": {"tabs": [{"path": a, "scroll_top": 2}], "active": 0},
        "right": {"tabs": [], "active": -1},
    }))
    off = plan_startup_session({"restore_session": False})
    assert off == StartupSession() and off.restored is False and off.tabs == ()

    clear_snapshot()
    empty = plan_startup_session({"restore_session": True})
    assert empty == StartupSession()


def _fake_ctx(*, split=False, scroll_left=12, scroll_right=3, restore_session=True,
              tabs=None):
    """最小化 AppContext 替身：只带会话控制器读取的 8 个槽位。"""
    tabs = tabs if tabs is not None else [
        {"group": 0, "file_path": "a.md"},
        {"group": 0, "file_path": "b.md"},
        {"group": 1, "file_path": "c.md"},
        {"group": 1, "file_path": "d.md"},
    ]
    left_nav = SimpleNamespace(get_top_line=lambda: scroll_left)
    right_nav = SimpleNamespace(get_top_line=lambda: scroll_right)
    return SimpleNamespace(
        settings_ref=SimpleNamespace(current={"restore_session": restore_session}),
        tabs_ref=SimpleNamespace(current=tabs),
        active_index_left_ref=SimpleNamespace(current=1),
        active_index_right_ref=SimpleNamespace(current=3),
        active_pane_ref=SimpleNamespace(current=1 if split else 0),
        split_editor_ref=SimpleNamespace(current=split),
        nav_ref=SimpleNamespace(current=left_nav),
        nav_ref_split=SimpleNamespace(current=right_nav),
    )


def test_save_session_captures_runtime_refs_to_disk(sandbox_settings):
    cbs = build_session_controller(_fake_ctx(split=True, scroll_left=12, scroll_right=3))
    assert cbs["save_session"]() is True

    snap = load_snapshot()
    assert snap is not None
    assert snap["split"] is True and snap["active_pane"] == 1
    assert [r["path"] for r in snap["left"]["tabs"]] == ["a.md", "b.md"]
    assert snap["left"]["active"] == 1 and snap["left"]["tabs"][1]["scroll_top"] == 12
    assert [r["path"] for r in snap["right"]["tabs"]] == ["c.md", "d.md"]
    assert snap["right"]["active"] == 1 and snap["right"]["tabs"][1]["scroll_top"] == 3

    assert cbs["clear_session"]() is None
    assert not (sandbox_settings / "session.json").exists()


def test_save_session_respects_disabled_setting(sandbox_settings):
    cbs = build_session_controller(_fake_ctx(split=False, restore_session=False))
    assert cbs["save_session"]() is False
    assert not (sandbox_settings / "session.json").exists()


def test_save_session_single_editor_only_records_left_scroll(sandbox_settings):
    tabs = [{"group": 0, "file_path": "a.md"}, {"group": 0, "file_path": "b.md"}]
    cbs = build_session_controller(
        _fake_ctx(split=False, scroll_left=8, tabs=tabs)
    )
    assert cbs["save_session"]() is True
    snap = load_snapshot()
    assert snap["split"] is False and snap["right"]["tabs"] == []
    assert snap["left"]["active"] == 1
    assert snap["left"]["tabs"][0]["scroll_top"] is None
    assert snap["left"]["tabs"][1]["scroll_top"] == 8


def test_disable_restore_session_clears_snapshot_and_workspace(sandbox_settings, monkeypatch):
    # 准备：有快照 + 已打开工作区文件夹
    a = _write(sandbox_settings / "a.md", _md_lines(3))
    save_snapshot(normalize({
        "version": SESSION_VERSION, "split": False,
        "left": {"tabs": [{"path": a, "scroll_top": 1}], "active": 0},
        "right": {"tabs": [], "active": -1},
    }))
    stored: list[dict] = []
    ctx = SimpleNamespace(
        settings_ref=SimpleNamespace(current={
            "restore_session": True,
            "workspace_folder": str(sandbox_settings),
            "shortcuts": {},
        }),
        settings={},
        set_settings=lambda new: stored.append(new),
        apply_content_layout=lambda: None,
        # 会话控制器其余读取槽位（clear_session 用真实的控制器产物）
        tabs_ref=SimpleNamespace(current=[]),
        active_index_left_ref=SimpleNamespace(current=0),
        active_index_right_ref=SimpleNamespace(current=0),
        active_pane_ref=SimpleNamespace(current=0),
        split_editor_ref=SimpleNamespace(current=False),
        nav_ref=SimpleNamespace(current=None),
        nav_ref_split=SimpleNamespace(current=None),
        shortcut_mgr=SimpleNamespace(first_conflict_target=lambda: (None, None)),
        set_shortcut_focus=lambda *a: None,
    )
    ctx.clear_session = build_session_controller(ctx)["clear_session"]
    cbs = build_settings_controller(ctx)
    cbs["update_setting"]("restore_session", False)

    assert stored and stored[-1]["restore_session"] is False
    assert stored[-1]["workspace_folder"] is None   # 忘掉工作区文件夹 → 真正干净启动
    assert not (sandbox_settings / "session.json").exists()
    assert json.loads((sandbox_settings / "settings.json").read_text(encoding="utf-8"))[
        "restore_session"
    ] is False


def test_enabling_restore_session_keeps_workspace_and_snapshot(sandbox_settings, tmp_path):
    save_snapshot(_snapshot(left=[("a.md", 1)]))
    stored: list[dict] = []
    cleared: list[bool] = []
    ctx = SimpleNamespace(
        settings_ref=SimpleNamespace(current={
            "restore_session": False,
            "workspace_folder": str(tmp_path),
            "shortcuts": {},
        }),
        settings={},
        set_settings=lambda new: stored.append(new),
        apply_content_layout=lambda: None,
        clear_session=lambda: cleared.append(True),
        shortcut_mgr=SimpleNamespace(first_conflict_target=lambda: (None, None)),
        set_shortcut_focus=lambda *a: None,
    )
    build_settings_controller(ctx)["update_setting"]("restore_session", True)
    assert stored[-1]["restore_session"] is True
    assert stored[-1]["workspace_folder"] == str(tmp_path)
    assert cleared == []
    assert (sandbox_settings / "session.json").exists()


# ---------------------------------------------------------------------------
# 5. App 集成：带快照启动 → 初始 state 就是恢复结果
# ---------------------------------------------------------------------------


def _app_ctx(h: RenderHarness):
    handler = h.page.on_keyboard_event
    return next(
        c.cell_contents for c in handler.__closure__
        if type(c.cell_contents).__name__ == "AppContext"
    )


def test_app_startup_restores_tabs_split_and_scroll(sandbox_settings, tmp_path):
    a = _write(tmp_path / "a.md", _md_lines(20))
    b = _write(tmp_path / "b.md", _md_lines(20))
    c = _write(tmp_path / "c.md", _md_lines(20))
    (sandbox_settings / "settings.json").write_text(json.dumps({
        "sample_shown": True,
        "restore_session": True,
        "workspace_folder": str(tmp_path),
    }, ensure_ascii=False), encoding="utf-8")
    snap = normalize({
        "version": SESSION_VERSION,
        "saved_at": "s",
        "split": True,
        "active_pane": 1,
        "left": {"tabs": [
            {"path": a, "scroll_top": None},
            {"path": b, "scroll_top": 6},
        ], "active": 1},
        "right": {"tabs": [{"path": c, "scroll_top": 9}], "active": 0},
    })
    save_snapshot(snap)

    h = RenderHarness()
    try:
        h.render(App)
        ctx = _app_ctx(h)
        assert [t["file_path"] for t in ctx.tabs] == [a, b, c]
        assert [t["group"] for t in ctx.tabs] == [0, 0, 1]
        assert all("_tid" in t for t in ctx.tabs)
        assert ctx.split_editor is True
        assert ctx.active_pane == 1
        assert ctx.active_index == 2          # 右组激活 c（全局索引）
        assert ctx.active_index_left == 1     # 左组激活 b
        assert ctx.active_index_right == 2    # 右组激活 c
        # 滚动锚点：左组会话 0 → 行 6；右组初始会话 1 → 行 9
        assert ctx.split_scroll == ((0, 6), (1, 9))
        assert ctx.session_left == 0 and ctx.session_right == 1
        assert _anchor_line(ctx.split_scroll, ctx.session_left) == 6
        assert _anchor_line(ctx.split_scroll, ctx.session_right) == 9
    finally:
        h.dispose()


def test_app_startup_restores_single_editor_tabs_and_scroll(sandbox_settings, tmp_path):
    a = _write(tmp_path / "a.md", _md_lines(12))
    b = _write(tmp_path / "b.md", _md_lines(20))
    (sandbox_settings / "settings.json").write_text(json.dumps({
        "sample_shown": True,
        "restore_session": True,
    }), encoding="utf-8")
    save_snapshot(normalize({
        "version": SESSION_VERSION,
        "saved_at": "s",
        "split": False,
        "active_pane": 0,
        "left": {"tabs": [
            {"path": a, "display_name": None, "scroll_top": None},
            {"path": b, "display_name": None, "scroll_top": 5},
        ], "active": 1},
        "right": {"tabs": [], "active": -1},
    }))
    h = RenderHarness()
    try:
        h.render(App)
        ctx = _app_ctx(h)
        assert [t["file_path"] for t in ctx.tabs] == [a, b]
        assert all(t["group"] == 0 for t in ctx.tabs)
        assert ctx.active_index == 1 and ctx.active_index_left == 1
        assert ctx.split_editor is False and ctx.active_pane == 0
        # 单编辑器只取左组（会话 0）的锚点；非激活标签不带滚动行号
        assert ctx.split_scroll == ((0, 5),)
        assert _anchor_line(ctx.split_scroll, ctx.session_left) == 5
    finally:
        h.dispose()


def test_app_startup_without_session_or_with_setting_off_starts_clean(sandbox_settings):
    (sandbox_settings / "settings.json").write_text(json.dumps({
        "sample_shown": True,
        "restore_session": True,
    }), encoding="utf-8")
    h = RenderHarness()
    try:
        h.render(App)
        ctx = _app_ctx(h)
        assert len(ctx.tabs) == 1
        assert ctx.tabs[0]["file_path"] is None
        assert ctx.split_editor is False
        assert ctx.split_scroll is None
    finally:
        h.dispose()


def test_app_startup_ignores_session_when_setting_off(sandbox_settings, tmp_path):
    a = _write(tmp_path / "a.md", _md_lines(5))
    (sandbox_settings / "settings.json").write_text(json.dumps({
        "sample_shown": True,
        "restore_session": False,
    }), encoding="utf-8")
    save_snapshot(normalize({
        "version": SESSION_VERSION, "split": False,
        "left": {"tabs": [{"path": a, "scroll_top": 2}], "active": 0},
        "right": {"tabs": [], "active": -1},
    }))
    h = RenderHarness()
    try:
        h.render(App)
        ctx = _app_ctx(h)
        assert len(ctx.tabs) == 1 and ctx.tabs[0]["file_path"] is None
        assert ctx.split_scroll is None
        assert ctx.tabs[0]["document"].lines[0].raw != "L00 正文"
    finally:
        h.dispose()


def test_default_setting_enables_restore_session(sandbox_settings):
    """新设置项默认开启，老 settings.json 由深合并补齐。"""
    assert cs.DEFAULT_SETTINGS["restore_session"] is True
    (sandbox_settings / "settings.json").write_text(
        json.dumps({"sample_shown": True}), encoding="utf-8"
    )
    loaded = cs.load_settings()
    assert loaded["restore_session"] is True


def test_session_path_lives_next_to_settings(sandbox_settings):
    """会话文件与 settings.json 同目录（隔离设置路径即隔离会话文件）。"""
    assert cs.session_path() == str(sandbox_settings / "session.json")
    assert Path(cs.session_path()).parent == Path(cs.SETTINGS_PATH).parent


def test_behavior_settings_tab_renders_restore_session_switch(sandbox_settings):
    """设置面板「行为」页提供会话恢复开关（默认开启 → 开关为 True）。"""
    from ui import ft

    from cs_markdown_editor.services.shortcuts import ShortcutManager
    from cs_markdown_editor.views import settings_dialog as sd

    settings = dict(cs.DEFAULT_SETTINGS)
    mgr = ShortcutManager(settings, lambda k, v: None)
    h = RenderHarness()
    try:
        tree = h.render(lambda: sd.SettingsDialog(
            open_state=True, tab="behavior", settings=settings,
            theme_mode=ft.ThemeMode.LIGHT, shortcut_focus=(None, None),
            shortcut_mgr=mgr, on_close=lambda: None, on_select_tab=lambda t: None,
            on_update=lambda k, v: None, on_reset_all=lambda: None,
            on_reset_shortcuts=lambda: None, on_import=lambda: None,
            on_export=lambda: None,
        ))
        texts = [n.value for n in walk(tree) if isinstance(n, ft.Text)]
        assert "会话恢复" in texts, "「行为」页缺少会话恢复卡片"
        assert "关闭时记住会话" in texts, "缺少记住会话开关"
        assert True in [n.value for n in walk(tree) if isinstance(n, ft.Switch)]
    finally:
        h.dispose()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])