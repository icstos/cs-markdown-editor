"""交互延迟 / 资源占用基线探针（进程内，不启 Flutter 前端）。

这是**纳入版本库的稳定探针**（AGENT「8. 性能预算与复算」引用的就是它）：
一次性排查脚本仍放 `.workbuddy/probe/`，本文件承担「同机前后对比」的长期职责，
因此不放像素数字断言——数字随机器变化，只用于看趋势与相对差。

量八个用户可感知的场景，全部走真实 App 组件树（tests/harness.RenderHarness）：

1. 启动首帧：渲染 App（首启示例文档）→ 组件体 + effect + 重渲染全部耗时
2. 切主题（Alt+T）：**一切配色都变**，最坏情况（全部行 / 大纲 / 菜单重建）
3. 开合侧边栏（Ctrl+Shift+B）：App 重渲染，但编辑器内容不变
4. 打开设置（Ctrl+,）：弹层挂载
5. 状态消息推送：轻量局部更新（observable → 只有状态栏重渲染）
6. **回车换行**：光标放在文档中部（下方行数最多，最坏情况）按一次 Enter，
   走真 `on_submit`——分行是最高频的"结构变化"，也是行号漂移最集中处
7. **切标签**：两个同规模标签来回切（App 重渲染 + 旧编辑器卸载 + 新编辑器挂载）
8. **打开文件**：`open_file_by_path` 走完「后台线程读盘 + 解析 → 挂标签 → 挂载编辑器」

用法::

    python tools/perf_probe.py            # 默认 0 / 300 / 3000 行
    python tools/perf_probe.py 10000      # 指定行数

输出列：首帧（渲染 + effect + 重渲染）、切主题（Alt+T）、开合侧边栏
（Ctrl+Shift+B）、打开设置（Ctrl+,）、状态消息推送、回车换行、切标签、打开文件，
单位 ms（3 次取最小）。「切标签」「打开文件」两列的口径见 `run()` 内注释：
文档规模决定编辑器是否走源码模式（>3000 行），窗口化文档的挂载成本只与首屏
窗口（`_WINDOW_INITIAL`）有关、与总行数无关。
"""

from __future__ import annotations

import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
assert (ROOT / "pyproject.toml").exists(), "请在仓库内运行（需要 ../pyproject.toml）"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import cs_markdown_editor.config.settings as cs  # noqa: E402

_SANDBOX = ROOT / "tests" / ".perf-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)

import cs_markdown_editor.app as app_mod  # noqa: E402
from tests.harness import RenderHarness, walk  # noqa: E402


def _md(lines: int) -> str:
    out = []
    for i in range(lines):
        if i % 9 == 0:
            out.append(f"## 标题 {i}")
        elif i % 5 == 0:
            out.append(f"- [ ] 待办事项 {i}：中文内容用于触发字体回退与折行")
        elif i % 7 == 0:
            out.append(f"普通段落第 {i} 行，带 **加粗** 与 `行内代码` 以及 [链接](https://example.com/{i})。")
        else:
            out.append(f"段落 {i}：这是一段普通的中文正文内容，用来撑起行高。")
    return "\n".join(out)


def _press(h: RenderHarness, key: str, **mods) -> None:
    handler = h.page.on_keyboard_event
    event = types.SimpleNamespace(key=key, ctrl=mods.get("ctrl", False),
                                  shift=mods.get("shift", False),
                                  alt=mods.get("alt", False), meta=False)
    h.interact(handler, event)


def _enter(h: RenderHarness) -> None:
    """在当前光标处按一次回车（真 `on_submit`，与用户按键同一条路径）。

    按 key 前缀 `cursor-field-line-` 认人：树里还有搜索框等别的单行输入框，
    按"第一个带 on_submit 的 TextField"取会拿到它们（实测：搜索框回车会跑一次
    全文检索，测出来的不是分行）。
    """
    from ui import ft

    field = next(
        n
        for n in walk(h.tree)
        if isinstance(n, ft.TextField)
        and n.on_submit is not None
        and str(getattr(n, "key", "")).startswith("cursor-field-line-")
    )
    h.interact(
        field.on_submit,
        types.SimpleNamespace(control=types.SimpleNamespace(value="")),
    )


def _measure(fn, n: int = 3) -> float:
    best = 1e9
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        best = min(best, (time.perf_counter() - t0) * 1000)
    return best


def run(lines: int) -> None:
    app_mod.SAMPLE_MD = _md(lines) if lines else ""
    sf = _SANDBOX / f"settings-{lines}.json"
    if sf.exists():
        sf.unlink()
    cs.SETTINGS_PATH = str(sf)

    h = RenderHarness()
    try:
        t0 = time.perf_counter()
        h.render(app_mod.App)
        boot = (time.perf_counter() - t0) * 1000
        print(f"{lines:>5} 行 | 首帧 {boot:8.1f} ms", end="")
        theme = _measure(lambda: _press(h, "T", alt=True), 3)
        print(f" | 切主题 {theme:7.1f} ms", end="")
        side = _measure(lambda: _press(h, "B", ctrl=True, shift=True), 3)
        print(f" | 侧栏 {side:7.1f} ms", end="")
        settings = _measure(lambda: _press(h, ",", ctrl=True), 2)
        print(f" | 设置 {settings:7.1f} ms", end="")
        # 状态消息：走 ctx 装配槽（轻量 App 重渲染）；老版本无 host ref 时跳过
        try:
            host = _host(h)
        except RuntimeError:
            print(" | 消息      n/a")
            return
        msg = _measure(lambda: h.interact(lambda: host.set_status_message("测试", "info")), 3)
        print(f" | 消息 {msg:7.1f} ms", end="")
        # 回车：光标放到文档中部的**普通段落**上（下方行数最多 = 最坏情况；
        # 段落才会真正“分割”，标题/列表在空段回车走的是“退出标记”的另一条分支）。
        #
        # 测量期间把 `asyncio.sleep` 压成 0：分行之后的「聚焦重试」（`_focus_cursor_field`
        # 在行未构建时 0.12+0.15+0.15s 退避重试）与「状态栏字数防抖」（`sleep(0.3)`）
        # 都是**异步等待**，不占主线程、也不是按键响应；混进来会把这一列固定抬高
        # 0.4~0.7s。本列只量“按键→模型变更→控件树提交”的同步代价。
        import asyncio

        from cs_markdown_editor.models.document import BlockType

        doc = getattr(host, "document", None)
        enter = float("nan")
        if doc is not None and getattr(doc, "lines", None):
            try:
                mid = len(doc.lines) // 2
                while (
                    mid < len(doc.lines)
                    and doc.lines[mid].block_type is not BlockType.PARAGRAPH
                ):
                    mid += 1
                h.interact(lambda: host.nav_ref.current.jump_to_line(mid, 0))
                _real_sleep = asyncio.sleep

                async def _no_sleep(*a, **k):
                    return await _real_sleep(0)

                asyncio.sleep = _no_sleep
                try:
                    enter = _measure(lambda: _enter(h), 3)
                finally:
                    asyncio.sleep = _real_sleep
            except Exception:  # 装配槽变化时不影响其它列
                enter = float("nan")
        print(f" | 回车 {enter:7.1f} ms", end="")
        # ---- 切标签 / 打开文件（文件打开与文件切换的速度基线）----
        # 切标签：追加两个同规模标签（直接挂解析好的文档，不经过读盘），来回切；
        #         每次切换 = App 重渲染 + 旧编辑器卸载 + 新编辑器挂载（首屏窗口）。
        # 打开文件：三个新文件各走一次 open_file_by_path（后台线程读盘 + 解析 →
        #         挂标签 → 挂载编辑器）；截获 page.run_task 的 future 等它跑完再
        #         pump 渲染队列——量的是用户感知的端到端耗时。
        sw = open_ms = float("nan")
        try:
            from cs_markdown_editor.parser import parse_markdown

            host = _host(h)
            for _ in range(2):
                h.interact(
                    lambda: _host(h).append_and_activate(
                        {
                            "document": parse_markdown(_md(lines)),
                            "file_path": None,
                            "dirty": False,
                            "group": 0,
                        }
                    )
                )
            n_tabs = len(_host(h).tabs)
            pair = (n_tabs - 2, n_tabs - 1)

            def _switch():
                # 总是切到「另一侧」：同一标签重复激活是 no-op，量不到真实切换
                cur = _host(h).active_index
                target_idx = pair[1] if cur == pair[0] else pair[0]
                h.interact(lambda: _host(h).select_tab(target_idx))

            sw = _measure(_switch, 3)

            targets = []
            for i in range(3):
                t = _SANDBOX / f"probe-open-{lines}-{i}.md"
                t.write_text(_md(lines), encoding="utf-8")
                targets.append(t)
            pending: list = []
            orig_run_task = h.page.run_task

            def _run_task(handler, *args, **kwargs):
                fut = orig_run_task(handler, *args, **kwargs)
                pending.append((getattr(handler, "__name__", ""), fut))
                return fut

            h.page.run_task = _run_task
            queue = list(targets)

            def _open():
                target_path = queue.pop(0)
                h.interact(lambda: _host(h).open_file_by_path(str(target_path)))
                for name, fut in list(pending):
                    if "open" in name:
                        fut.result(timeout=10)
                pending.clear()
                h.pump()

            open_ms = _measure(_open, 3)
        except Exception:  # 装配槽变化时不影响其它列
            pass
        print(f" | 切标签 {sw:7.1f} ms | 打开文件 {open_ms:7.1f} ms")
    finally:
        h.dispose()


def _host(h: RenderHarness):
    """从渲染树里取 AppContext（全局菜单组件的 host ref 持有它）。"""
    for node in h.find(lambda n: type(n).__name__ == "Component"):
        ref = node._state.last_kwargs.get("host")
        if ref is not None and getattr(ref, "current", None) is not None:
            return ref.current
    raise RuntimeError("未找到 AppContext（host ref）")


def main() -> None:
    for n in [int(a) for a in sys.argv[1:]] or [0, 300, 3000]:
        run(n)


if __name__ == "__main__":
    main()
