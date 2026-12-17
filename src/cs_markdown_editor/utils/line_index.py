"""行 → 当前行号（身份是行对象，位置在事件时刻现查）。

## 为什么需要这个模块

行号会**漂移**：在光标处按一次回车，插入点之后每一行的行号都 +1。
于是任何「把行号当身份」的地方（控件 `key`、`@ui.memo` 的 prop、缓存键）
都会在一次分行里整体失效——160 行窗口逐行重建，一次回车 ~100ms。

反过来说：**行对象是身份，行号只是它在某一刻的坐标**。渲染期把行对象当身份
（`key=f"line-{line.uid}"`），事件期用本模块把行对象翻译成**当时的**行号，
于是「上方插入一行」不再惊动下面的任何一行。

## 用法

```python
# 渲染期：按身份建键，不把行号写进 prop
LineView(line=line, line_index=ctx.line_index, ...)

# 事件期：现查（在事件处理里调用，而不是渲染期算好塞进闭包）
def _li() -> int:
    idx = line_index.of(line)
    return 0 if idx is None else idx
on_tap(_li(), raw_off)
```

## 正确性

`of()` 要么给出**此刻**真正的下标，要么给 `None`（这一行已不在文档里）。

**缓存的失效判据是「自校验」而不是「调用方记得重置」**：编辑器每帧只需
`reset(lines)` 把最新行表交进来（O(1)）；一旦行数或列表对象变了就标记作废，
下一次查询重建 `uid → 下标` 表（1 千行 ~0.1ms），之后回到 O(1)。
之所以不要求 30 多个编辑操作各自 ``invalidate()``：那种写法一定会漏一处，
而漏一处就是「点了跳错行」这种没人能复现的缺陷。

行数没变、列表对象也没变却查不到（整行替换 / 重排：编辑器里只有前者）时，
退回一次线性扫描并顺手修正该条缓存——正确性兜底，代价落在个别行上。

## 稳定性

`LineIndex` 实例由编辑器用 `use_ref` 持有，跨渲染身份不变——所以它可以安全地
作为 `@ui.memo` 组件的 prop（浅比较按身份命中，不会波及任何行）。
"""

from __future__ import annotations

from collections.abc import Sequence

from cs_markdown_editor.models.document import Line


class LineIndex:
    """行对象 → 当前行号。见模块 docstring。"""

    __slots__ = ("_lines", "_map", "_stamp")

    def __init__(self, lines: Sequence[Line] = ()) -> None:
        self._lines: Sequence[Line] = lines
        self._map: dict[int, int] = {}
        # 建表时行表的「身份 + 长度」：(id, len)。变了就说明索引整体作废。
        self._stamp: tuple[int, int] | None = None

    def reset(self, lines: Sequence[Line]) -> None:
        """编辑器每帧调用：交进最新行表。O(1)，真正重建推迟到下次查询。"""
        self._lines = lines

    def _reindex(self) -> None:
        lines = self._lines
        self._map = {ln.uid: k for k, ln in enumerate(lines)}
        self._stamp = (id(lines), len(lines))

    def of(self, line: Line | None) -> int | None:
        """这一行**现在**在第几行（不在文档里则 None）。"""
        if line is None:
            return None
        lines = self._lines
        if self._stamp != (id(lines), len(lines)):
            self._reindex()
        i = self._map.get(line.uid)
        if i is not None and i < len(lines) and lines[i] is line:
            return i
        # 结构没变却对不上（整行替换 / 重排）：扫描兜底并修正这一条
        for k, ln in enumerate(lines):
            if ln is line:
                self._map[line.uid] = k
                return k
        return None
