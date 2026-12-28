"""行内日期 / 日期时间识别（纯函数，不依赖项目内其它模块）。

识别两类常见格式：
- 日期：``2026-12-27``；
- 日期时间：``2026-12-27 14:58:42``（ISO 8601 的 ``T`` 分隔同样接受）。

输出是长度守恒的 ``(片段, 是否日期)`` 序列，供渲染层给日期叠加浅蓝底色：
- 纯装饰：只用于样式着色，不改变文本内容与长度（像素测量 / 光标偏移口径不变）；
- 月份 / 日期 / 时分秒做范围约束，数字边界避免命中长数字串（如 ``12026-12-27``）。
"""

from __future__ import annotations

import re

__all__ = ["DATE_TIME_RE", "iter_date_runs"]

_DATE_PART = r"\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
_TIME_PART = r"(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d"
DATE_TIME_RE: re.Pattern[str] = re.compile(rf"(?<!\d){_DATE_PART}(?:[ T]{_TIME_PART})?(?!\d)")


def iter_date_runs(text: str) -> list[tuple[str, bool]]:
    """把文本切为 ``(片段, 是否日期/日期时间)`` 序列（长度守恒，空串返回空列表）。

    无 ``-`` 的文本直接返回 ``[(text, False)]``（热路径零正则开销）。
    """
    if not text:
        return []
    if "-" not in text:
        return [(text, False)]
    runs: list[tuple[str, bool]] = []
    pos = 0
    for match in DATE_TIME_RE.finditer(text):
        if match.start() > pos:
            runs.append((text[pos : match.start()], False))
        runs.append((match.group(0), True))
        pos = match.end()
    if pos < len(text):
        runs.append((text[pos:], False))
    return runs or [(text, False)]
