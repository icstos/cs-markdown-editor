"""行身份契约：**行号会漂移，身份不会**。

上一轮把"回车"从 154ms 压到 38ms（行号不再进大纲缓存键、行高估算按行对象记忆）。
本轮把同一条原则推到行控件本身，代价从「O(窗口) 行重建」降到「O(1) 行」。
本文件钉住三件事，它们互相独立，任何一条失守都会让回车重新变慢或点错行：

1. **行控件的 key 是行身份**（`line-{uid}`）而不是行号。若 key 跟行号走，
   上方插入一行会让下面每一行都被当成"新控件"重建——控件树、协议补丁、
   Flutter 侧的 element 全部重来。
2. **行控件按 props 复用**（`views/_row_cache.py`）：props 逐项相等就复用同一个
   组件对象，flet 的差分在原对象上直接短路。否则每一行都要重新构造 50 个 prop
   并迁移 hook 状态（实测 ~25ms/次，160 行窗口）。
3. **事件按当前行号回话**（`utils/line_index.py`）：回调里的行号一律在事件时刻
   现查，绝不使用渲染期捕获的值。否则复用省下的时间会变成"点击跳错行"。

第 1、2 条让"没变的行"不付出代价，第 3 条保证"复用"不等于"用旧值"。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ui import ft

import cs_markdown_editor.config.settings as cs
from cs_markdown_editor.models.document import BlockType, new_line
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views._row_cache import RowCache
from tests.harness import RenderHarness

_SANDBOX = Path(__file__).resolve().parent / ".line-identity-sandbox"


# ==================== 1. LineIndex（纯单元：无渲染） ====================


def _doc(md: str):
    doc = parse_markdown(md)
    index = LineIndex()
    index.reset(doc.lines)
    return doc, index


def test_line_index_follows_insertions_and_deletions():
    """上方插入 / 删除后，``of()`` 立刻给出新的行号（行对象没变，位置变了）。"""
    doc, index = _doc("一\n二\n三")
    a, b, c = doc.lines
    assert (index.of(a), index.of(b), index.of(c)) == (0, 1, 2)

    doc.lines.insert(0, new_line(raw="新"))
    assert (index.of(a), index.of(b), index.of(c)) == (1, 2, 3)

    del doc.lines[0]  # 删掉刚插入的那一行
    assert (index.of(a), index.of(b), index.of(c)) == (0, 1, 2)

    doc.lines.insert(1, new_line(raw="插入"))
    assert (index.of(a), index.of(b), index.of(c)) == (0, 2, 3)
    del doc.lines[2]  # 删掉 b 自己
    assert (index.of(a), index.of(c)) == (0, 2)
    assert index.of(b) is None, "被删掉的行必须查不到（不能报一个别处的行号）"


def test_line_index_handles_list_replacement_and_unknown_lines():
    """整表替换（撤销/重做会这样）后索引依旧正确；陌生行返回 None。"""
    doc, index = _doc("一\n二\n三")
    assert index.of(doc.lines[1]) == 1

    other = parse_markdown("四\n五\n六").lines
    index.reset(other)
    assert [index.of(ln) for ln in other] == [0, 1, 2]
    assert index.of(doc.lines[0]) is None, "换了文档，旧行不该命中新表"


def test_line_index_survives_line_move_without_length_change():
    """行数不变但行被挪动（整行替换 / 重排）时仍给出正确行号。"""
    doc, index = _doc("一\n二\n三")
    a = doc.lines[0]
    assert index.of(a) == 0
    doc.lines[0], doc.lines[2] = doc.lines[2], doc.lines[0]  # 交换
    assert index.of(a) == 2


# ==================== 2. RowCache（纯单元：无渲染） ====================


class _Probe:
    """假组件：只需可比较身份。"""

    def __init__(self, tag: str) -> None:
        self.tag = tag


def test_row_cache_reuses_only_when_every_prop_is_equal():
    cache = RowCache()
    made: list[_Probe] = []

    def make(tag: str):
        return lambda: made.append(_Probe(tag)) or made[-1]

    first = cache.get(1, {"a": 1, "b": "x"}, make("1"))
    cache.keep()
    again = cache.get(1, {"a": 1, "b": "x"}, make("1b"))
    assert again is first, "props 全等应复用同一个对象"

    changed = cache.get(1, {"a": 2, "b": "x"}, make("1c"))
    assert changed is not first, "任何一个 prop 变了都必须新建（宁可多建，不可停在旧值）"

    fewer = cache.get(1, {"a": 2}, make("1d"))
    assert fewer is not changed, "prop 集合变小同样是变化"


def test_row_cache_forgets_rows_that_did_not_render():
    """滚出窗口 / 被删除的行要在 keep() 时淘汰，缓存规模恒等于窗口行数。"""
    cache = RowCache()
    for i in range(3):
        cache.get(i, {"line": i}, lambda i=i: _Probe(str(i)))
    cache.keep()
    assert len(cache._prev) == 3

    cache.get(0, {"line": 0}, lambda: _Probe("0"))
    cache.get(9, {"line": 9}, lambda: _Probe("9"))
    cache.keep()
    assert sorted(cache._prev) == [0, 9]


# ==================== 2b. 行复用不吞掉「就地变更」 ====================


def test_in_place_line_mutation_still_refreshes_the_row():
    """行对象被**就地**改写（勾选任务框）时，行控件必须自己刷新。

    行复用只判"props 是否相等"，而就地改写不换行对象、raw 长度也可能不变，
    props 看起来一模一样。真正让这一行刷新的是它订阅了 `line` 这个
    `@ui.observable`（flet 会把 dirty 的组件重新渲染）——复用的是**对象**，
    不是"冻结的快照"。这条用例守的就是这个区别。
    """
    from cs_markdown_editor.views.line_view import LineView
    from tests.harness import walk

    doc = parse_markdown("- [ ] 待办事项")
    line = doc.lines[0]
    index = LineIndex(doc.lines)
    toggled: list[int] = []

    def on_toggle_task(li: int) -> None:
        toggled.append(li)
        line.checked = not line.checked
        line.raw = "- [x] 待办事项" if line.checked else "- [ ] 待办事项"
        line.notify()

    h = RenderHarness()
    try:
        h.render(
            lambda: LineView(
                line,
                index,
                content_width=800.0,
                on_toggle_task=on_toggle_task,
                theme_mode=ft.ThemeMode.LIGHT,
            )
        )
        box = next(n for n in walk(h.tree) if isinstance(n, ft.Checkbox))
        assert box.value is False
        h.interact(box.on_change, types.SimpleNamespace(control=box))
        after = next(n for n in walk(h.tree) if isinstance(n, ft.Checkbox))
        assert after.value is True, "就地改写后复选框没刷新（行复用在拿旧快照）"
        assert toggled == [0], f"回调拿到的行号不对：{toggled}"
    finally:
        h.dispose()


# ==================== 3. 真实 App：回车后的控件复用 ====================


_SAMPLE = "\n\n".join(
    f"## 标题 {i}" if i % 9 == 0 else f"段落 {i}：普通中文正文内容。" for i in range(800)
)


@pytest.fixture
def app_harness(monkeypatch):
    import asyncio

    _SANDBOX.mkdir(parents=True, exist_ok=True)
    settings_path = _SANDBOX / "settings.json"
    settings_path.unlink(missing_ok=True)
    monkeypatch.setattr(cs, "SETTINGS_PATH", str(settings_path))
    import cs_markdown_editor.app as app_mod

    monkeypatch.setattr(app_mod, "SAMPLE_MD", _SAMPLE)

    _orig_sleep = asyncio.sleep

    async def _no_sleep(_delay, *a, **k):
        return await _orig_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)

    h = RenderHarness()
    h.render(app_mod.App)
    ctx = _host_ctx(h)
    h.interact(lambda: ctx.nav_ref.current.jump_to_line(20, 3))
    try:
        yield h, ctx
    finally:
        h.dispose()


def _host_ctx(h):
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        if getattr(getattr(node, "fn", None), "__name__", "") == "GlobalMenu":
            return node._state.last_kwargs["host"].current
    raise AssertionError("渲染树里找不到 GlobalMenu")


def _rows(h) -> dict[int, tuple[int, object]]:
    """行身份 → (控件对象 id, 控件对象)：当前渲染树里的全部 LineView。"""
    out: dict[int, tuple[int, object]] = {}
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        if getattr(getattr(node, "fn", None), "__name__", "") != "LineView":
            continue
        line = node._state.last_kwargs["line"]
        out[line.uid] = (id(node), node)
    return out


def _focused_uid(h) -> int | None:
    """当前激活行（`is_current_line=True`）的行身份。"""
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        if getattr(getattr(node, "fn", None), "__name__", "") != "LineView":
            continue
        if node._state.last_kwargs.get("is_current_line"):
            return node._state.last_kwargs["line"].uid
    return None


def _line_at(h, uid: int) -> object | None:
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        if getattr(getattr(node, "fn", None), "__name__", "") != "LineView":
            continue
        if node._state.last_kwargs["line"].uid == uid:
            return node._state.last_kwargs["line"]
    return None


def _press_enter(h) -> None:
    from tests.harness import walk

    field = next(
        n for n in walk(h.tree) if isinstance(n, ft.TextField) and n.on_submit is not None
    )
    h.interact(field.on_submit, types.SimpleNamespace(control=types.SimpleNamespace(value="")))


def test_enter_reuses_every_row_below_the_insertion(app_harness):
    """回车只在光标处新增一行，插入点下方的行控件**对象**一个都不重建。

    改前：key 跟行号走 → 插入点下方 138 行全部按"新控件"重建（~700 条补丁）。
    改后：key = 行身份 + props 复用 → 下方行与上一版是同一个对象，补丁里只剩
    新增的那一行与当前行的高亮切换。
    """
    h, _ctx = app_harness
    before = _rows(h)
    focused = _focused_uid(h)
    assert focused is not None, "没有激活行（光标没进来？）"

    _press_enter(h)

    after = _rows(h)
    rebuilt = [uid for uid, (oid, _) in after.items() if uid in before and before[uid][0] != oid]
    new_rows = [uid for uid in after if uid not in before]

    assert len(new_rows) == 1, f"回车应当只新增一行（实际 {len(new_rows)}）"
    assert len(rebuilt) <= 2, f"回车重建了 {len(rebuilt)} 行（应只重建当前行）"
    assert focused in after, "光标所在行不该消失"


def test_enter_sends_only_a_handful_of_patches(app_harness):
    """协议层：一次回车下发的补丁条数是个位数（改前 ~700 条）。"""
    h, _ctx = app_harness
    h.session.sent.clear()
    _press_enter(h)

    ops = 0
    added = 0
    for msg in h.session.sent:
        body = getattr(msg, "body", None)
        patch = getattr(body, "patch", None)
        if patch is not None:
            wire = patch.to_message() if hasattr(patch, "to_message") else patch
            ops += max(0, len(wire) - 1)
        added += len(getattr(body, "added", None) or ())
    assert ops <= 20, f"一次回车下发 {ops} 条补丁（行控件复用失效了？）"
    assert added <= 3, f"一次回车新增 {added} 个控件（应只有新行）"


def test_clicks_report_the_row_current_line_number(app_harness):
    """复用不等于用旧值：插入一行后，点击下方行仍命中的是**那一行自己**。

    这是行号不进 prop 之后最大的风险点——回调若用渲染期捕获的行号，
    用户看到的就是"点击跳错行"，而且只在"上方插入过一行"时复现。
    这里用"点完之后谁变成激活行"来验收：端到端口径，不依赖回调内部实现。
    """
    from cs_markdown_editor.views._block_frame import line_key
    from tests._flet_internals import _context_page
    from tests.harness import walk

    h, ctx = app_harness

    def _tap(uid: int) -> None:
        """模拟点击该行任意位置：走块级容器的 on_click（padding 死区兜底路径）。"""
        lines = ctx.document.lines
        line = next(ln for ln in lines if ln.uid == uid)
        entry = [
            n
            for n in walk(h.tree)
            if getattr(n, "on_tap", None) is not None
            and getattr(getattr(n, "content", None), "key", None) == line_key(line)
        ]
        assert entry, "找不到块级容器点击入口"
        token = _context_page.set(h.page)
        try:
            entry[0].on_tap(None)
        finally:
            _context_page.reset(token)
        h.pump()  # 点击只入队，重渲染要排空调度队列才会落地

    target = ctx.document.lines[40]

    # 先在它上方插入一行（光标在 20 行）：目标行整体下移一位
    _press_enter(h)
    assert ctx.document.lines[41] is target, "插入点下方的行应当整体下移一位"
    assert ctx.document.lines[40] is not target

    # 再点它：若回调用的是渲染期捕获的旧行号（40），落到的是上面那一行，
    # 激活行就不会是 target —— 这条断言专抓这种"只在插入后复现"的错位。
    _tap(target.uid)
    assert _focused_uid(h) == target.uid, (
        "上方插入一行后点击目标行，激活的必须是它自己"
    )


def test_toc_entries_only_reach_the_toc_row(app_harness):
    """`[toc]` 条目只传给目录行：它是按行号列的清单，塞给每一行等于每次分行
    让整屏行的 memo 全部失效。"""
    h, _ctx = app_harness
    seen = {}
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        if getattr(getattr(node, "fn", None), "__name__", "") != "LineView":
            continue
        line = node._state.last_kwargs["line"]
        seen[line.block_type] = node._state.last_kwargs.get("toc_entries")
    assert seen, "渲染树里没有行控件"
    for block_type, entries in seen.items():
        if block_type == BlockType.TOC:
            continue
        assert entries is None, f"{block_type} 行不该拿到 toc_entries（会连带整屏失效）"


def test_row_keys_are_line_identity_not_position(app_harness):
    """行控件 key = `line-{行身份}`：插入一行只会多出一个 key，其余 key 不变。"""
    from cs_markdown_editor.views._block_frame import line_key

    h, ctx = app_harness
    before = {line_key(ln) for ln in ctx.document.lines[:160]}
    _press_enter(h)
    after = {line_key(ln) for ln in ctx.document.lines[:161]}

    assert len(after - before) == 1, "插入一行应只新增一个 key"
    assert before & after != after, "key 集合不该整体换代"
    assert all(line_key(ln).startswith("line-") for ln in ctx.document.lines[:5])
