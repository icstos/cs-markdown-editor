"""交互延迟 / 资源占用基线探针（进程内，不启 Flutter 前端）。

这是**纳入版本库的稳定探针**（AGENT「8. 性能预算与复算」引用的就是它）：
一次性排查脚本仍放 `.workbuddy/probe/`，本文件承担「同机前后对比」的长期职责，
因此不放像素数字断言——数字随机器变化，只用于看趋势与相对差。

量五个用户可感知的场景，全部走真实 App 组件树（tests/harness.RenderHarness）：

1. 启动首帧：渲染 App（首启示例文档）→ 组件体 + effect + 重渲染全部耗时
2. 切主题（Alt+T）：**一切配色都变**，最坏情况（全部行 / 大纲 / 菜单重建）
3. 开合侧边栏（Ctrl+Shift+B）：App 重渲染，但编辑器内容不变
4. 打开设置（Ctrl+,）：弹层挂载
5. 状态消息推送：轻量 App 重渲染

用法::

    python tools/perf_probe.py            # 默认 0 / 300 / 3000 行
    python tools/perf_probe.py 10000      # 指定行数

输出列：首帧（渲染 + effect + 重渲染）、切主题（Alt+T）、开合侧边栏
（Ctrl+Shift+B）、打开设置（Ctrl+,）、状态消息推送，单位 ms（3 次取最小）。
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
from tests.harness import RenderHarness  # noqa: E402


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
        print(f" | 消息 {msg:7.1f} ms")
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
