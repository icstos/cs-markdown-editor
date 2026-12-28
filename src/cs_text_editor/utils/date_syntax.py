"""行内日期 / 日期时间识别与底色开关配置（纯函数，不依赖项目内其它模块）。

识别两类常见格式：
- 日期：``2026-12-27``；
- 日期时间：``2026-12-27 14:58:42``（ISO 8601 的 ``T`` 分隔同样接受）。

输出是长度守恒的 ``(片段, 是否日期)`` 序列，供渲染层给日期叠加浅蓝底色：
- 纯装饰：只用于样式着色，不改变文本内容与长度（像素测量 / 光标偏移口径不变）；
- 月份 / 日期 / 时分秒做范围约束，数字边界避免命中长数字串（如 ``12026-12-27``）；
- 两类文本各有独立开关（``DateHighlightConfig``），默认开启。

对外接口：
- DATE_TIME_RE / iter_date_runs：识别与切分；
- DateHighlightConfig / DEFAULT_DATE_HIGHLIGHT：开关值对象与默认配置；
- DATE_HIGHLIGHT_SETTING_KEYS：字段名 → settings.json 键名映射（唯一真相）；
- date_highlight_from_settings / active_date_highlight / set_active_date_highlight：
  设置字典 → 配置、当前生效配置读写（与 parser.options 的扩展语法同一模式）；
- date_highlight_signature：配置 → 紧凑整数签名（渲染 memo 失效用）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

__all__ = [
    "DATE_HIGHLIGHT_SETTING_KEYS",
    "DATE_TIME_RE",
    "DEFAULT_DATE_HIGHLIGHT",
    "DateHighlightConfig",
    "active_date_highlight",
    "date_highlight_from_settings",
    "date_highlight_signature",
    "iter_date_runs",
    "set_active_date_highlight",
]


@dataclass(frozen=True, slots=True)
class DateHighlightConfig:
    """日期文本底色开关。

    Attributes:
        date: 是否给日期 ``2026-12-27`` 添加浅蓝底色。
        datetime: 是否给日期时间 ``2026-12-27 14:58:42`` 添加浅蓝底色。
    """

    date: bool = True
    datetime: bool = True


#: 字段名 → settings.json 键名（唯一真相；设置默认值 / 设置面板 / 测试共用）。
DATE_HIGHLIGHT_SETTING_KEYS: Final[dict[str, str]] = {
    "date": "date_highlight",
    "datetime": "datetime_highlight",
}

#: 默认配置：日期与日期时间底色均开启（与历史行为一致，老设置缺键不回退）。
DEFAULT_DATE_HIGHLIGHT: Final[DateHighlightConfig] = DateHighlightConfig()

_active_date_highlight: DateHighlightConfig = DEFAULT_DATE_HIGHLIGHT


def active_date_highlight() -> DateHighlightConfig:
    """返回当前生效的日期底色配置（默认两类都开启）。"""
    return _active_date_highlight


def set_active_date_highlight(config: DateHighlightConfig) -> None:
    """写入当前生效配置（渲染层每次按最新 settings 同步；幂等）。"""
    global _active_date_highlight
    if not isinstance(config, DateHighlightConfig):
        raise TypeError("config 必须是 DateHighlightConfig")
    _active_date_highlight = config


def date_highlight_from_settings(
    settings: Mapping[str, object] | None,
) -> DateHighlightConfig:
    """把 settings 字典映射为日期底色配置（缺键 / 非布尔值按默认开启处理）。"""
    source: Mapping[str, object] = settings or {}

    def flag(field: str) -> bool:
        raw = source.get(DATE_HIGHLIGHT_SETTING_KEYS[field])
        return raw if isinstance(raw, bool) else True

    return DateHighlightConfig(date=flag("date"), datetime=flag("datetime"))


def date_highlight_signature(config: DateHighlightConfig | None = None) -> int:
    """把配置编码为 2 位整数签名（1=日期，2=日期时间），供渲染 memo 失效。"""
    cfg = active_date_highlight() if config is None else config
    return int(cfg.date) | (int(cfg.datetime) << 1)


_DATE_PART = r"\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
_TIME_PART = r"(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d"
DATE_TIME_RE: re.Pattern[str] = re.compile(rf"(?<!\d){_DATE_PART}(?:[ T]{_TIME_PART})?(?!\d)")


def iter_date_runs(
    text: str, config: DateHighlightConfig | None = None
) -> list[tuple[str, bool]]:
    """把文本切为 ``(片段, 是否日期/日期时间)`` 序列（长度守恒，空串返回空列表）。

    config：底色开关；未启用的一类按普通文本处理（例如只开日期时，日期时间整体
    不高亮）。无 ``-`` 或两类都关闭时直接返回 ``[(text, False)]``（热路径零正则开销）。
    """
    if not text:
        return []
    cfg = DEFAULT_DATE_HIGHLIGHT if config is None else config
    if not (cfg.date or cfg.datetime) or "-" not in text:
        return [(text, False)]
    runs: list[tuple[str, bool]] = []
    pos = 0
    for match in DATE_TIME_RE.finditer(text):
        token = match.group(0)
        # 日期 10 字符；带时间多出 " HH:MM:SS" / "THH:MM:SS"
        is_datetime = len(token) > 10
        if not (cfg.datetime if is_datetime else cfg.date):
            continue
        if match.start() > pos:
            runs.append((text[pos : match.start()], False))
        runs.append((token, True))
        pos = match.end()
    if pos < len(text):
        runs.append((text[pos:], False))
    return runs or [(text, False)]
