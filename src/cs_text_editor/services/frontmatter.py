"""文档头文件（YAML frontmatter）的生成、识别、更新与预置值（纯函数，无项目内依赖）。

文档头是文件最上方由一对 `---` 围栏包围的键值区，固定 9 个字段（顺序即写出顺序）：

    类型 / 标签 / 系列 / 创建时间 / 更新时间 / 是否可评论 / 是否附带版权 / 短链接 / 摘要

字段口径（与设置面板、属性卡片共用，唯一来源）：
- `PRESET_FIELDS`（类型 / 标签 / 系列）：值为**多选**，选项来自设置
  `settings.frontmatter_presets`；文档里序列化为 YAML 行内数组 `[a, b]`，
  空值写 `key:`（无尾随空格，符合格式化器 `rstrip` 口径）。
- `TIME_FIELDS`（创建时间 / 更新时间）：本地时间文本
  `YYYY-MM-DD HH:MM:SS`，默认取文件创建/最后修改时间，属性卡里可直接改。
- `BOOL_FIELDS`（是否可评论 / 是否附带版权）：`是` / `否`。
- `TEXT_FIELDS`（短链接 / 摘要）：普通文本。

格式化动作的口径（`apply_header`）：
1. 更新时间统一规则：本次格式化有内容改动（`changed=True`）→ `now`（当前时间）；
   无内容改动 → `updated_at`（文件最后修改时间）。
2. **未存在头文件** → 在正文最前添加标准头文件（创建时间 = 文件创建时间，
   更新时间 = 上述目标值）；
3. **已存在头文件** → 只把 `更新时间` 改写为上述目标值（缺失则补在闭合围栏前），
   其它字段与顺序原样保留（目标值与现有值相同则不改动）。

折叠态摘要（`summary_segments` / `summary_text`）：属性卡收起时的一行内容，
只取 `类型 / 标签 / 系列 / 短链接`（`SUMMARY_FIELDS`）四个字段，按此顺序以
`SUMMARY_FIELD_SEP`（`" | "`）分隔；多选字段的多项以 `SUMMARY_VALUE_SEP`（`"，"`）
连接；空值字段整段省略。

对外接口：
- `HEADER_FIELDS` / `PRESET_FIELDS` / `TIME_FIELDS` / `BOOL_FIELDS` / `TEXT_FIELDS`
- `SUMMARY_FIELDS` / `SUMMARY_FIELD_SEP` / `SUMMARY_VALUE_SEP`
- `DEFAULT_PRESETS`
- `header_span(text)` / `has_header(text)`
- `build_header(created_at, updated_at, values=None)`
- `apply_header(text, *, created_at, updated_at, now, changed=False)`
- `parse_multi_value` / `format_multi_value`
- `parse_bool_value` / `format_bool_value`
- `format_timestamp` / `file_times`
- `summary_segments(pairs)` / `summary_text(pairs)`
- `normalize_presets` / `presets_from_settings`
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime

__all__ = [
    "BOOL_FIELDS",
    "DEFAULT_PRESETS",
    "HEADER_FIELDS",
    "MULTI_FIELDS",
    "PRESET_FIELDS",
    "SUMMARY_FIELDS",
    "SUMMARY_FIELD_SEP",
    "SUMMARY_VALUE_SEP",
    "TEXT_FIELDS",
    "TIME_FIELDS",
    "apply_header",
    "build_header",
    "file_times",
    "format_bool_value",
    "format_multi_value",
    "format_timestamp",
    "has_header",
    "header_span",
    "normalize_presets",
    "parse_bool_value",
    "parse_multi_value",
    "presets_from_settings",
    "summary_segments",
    "summary_text",
]

# ---- 固定字段（顺序即写出顺序）----
HEADER_FIELDS: tuple[str, ...] = (
    "类型",
    "标签",
    "系列",
    "创建时间",
    "更新时间",
    "是否可评论",
    "是否附带版权",
    "短链接",
    "摘要",
)
PRESET_FIELDS: tuple[str, ...] = ("类型", "标签", "系列")
MULTI_FIELDS: tuple[str, ...] = PRESET_FIELDS  # 语义别名：值为多选（MultiSelect）
TIME_FIELDS: tuple[str, ...] = ("创建时间", "更新时间")
BOOL_FIELDS: tuple[str, ...] = ("是否可评论", "是否附带版权")
TEXT_FIELDS: tuple[str, ...] = ("短链接", "摘要")

# 折叠态内容行的字段（按展示顺序）与分隔符：字段间 `" | "`，多项用 `"，"`。
SUMMARY_FIELDS: tuple[str, ...] = ("类型", "标签", "系列", "短链接")
SUMMARY_FIELD_SEP = " | "
SUMMARY_VALUE_SEP = "，"

# 三个多选字段的默认预置值（设置面板可增删改；空列表是合法配置，不会被默认值覆盖）
DEFAULT_PRESETS: dict[str, list[str]] = {
    "类型": ["笔记", "文章", "教程", "文档"],
    "标签": ["技术", "生活", "随笔", "读书"],
    "系列": ["通用", "专题", "连载"],
}

_FENCE_RE = re.compile(r"^---\s*$")
_UPDATED_RE = re.compile(r"^\s*更新时间\s*[:：]")
_MULTI_SPLIT_RE = re.compile(r"[,，、;；]\s*")
_TRUE_VALUES = frozenset({"是", "true", "yes", "y", "1", "on", "允许", "可"})
_FALSE_VALUES = frozenset({"否", "false", "no", "n", "0", "off", "不允许", "不可"})

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"


# ---------------------------------------------------------------------------
# 头文件定位
# ---------------------------------------------------------------------------

def header_span(text: str) -> tuple[int, int] | None:
    """定位文档头围栏的行区间 `(首行, 闭合行)`（闭区间）。无头文件返回 None。

    仅以文档首行 `---` 开头且能找到后续配对 `---` 才算头文件——与
    `parser.block` / `markdown_format._fence_flags` 的识别口径一致，
    避免把普通分隔线（HR）误当成头文件。
    """
    lines = text.split("\n")
    if not lines or not _FENCE_RE.match(lines[0]):
        return None
    for idx in range(1, len(lines)):
        if _FENCE_RE.match(lines[idx]):
            return 0, idx
    return None


def has_header(text: str) -> bool:
    """文本是否以合法头文件（两条配对 `---`）开头。"""
    return header_span(text) is not None


# ---------------------------------------------------------------------------
# 头文件构建与更新
# ---------------------------------------------------------------------------

def _header_line(key: str, value: str) -> str:
    """写出单行键值：空值写 `key:`（不写尾随空格，格式化器会 rstrip 掉）。"""
    value = value.strip()
    return f"{key}: {value}" if value else f"{key}:"


def build_header(
    created_at: str,
    updated_at: str,
    values: dict[str, str] | None = None,
) -> str:
    """构造标准头文件（不含末尾换行）。

    created_at / updated_at：创建时间与更新时间默认文本（如 `2026-12-17 18:59:32`）。
    values：可选的其它字段值（如属性卡已有的 类型/标签/摘要），缺省为空。
    """
    values = values or {}
    lines = ["---"]
    for key in HEADER_FIELDS:
        if key == "创建时间":
            val = created_at
        elif key == "更新时间":
            val = updated_at
        else:
            val = str(values.get(key, "") or "")
        lines.append(_header_line(key, val))
    lines.append("---")
    return "\n".join(lines)


def apply_header(
    text: str,
    *,
    created_at: str,
    updated_at: str,
    now: str,
    changed: bool = False,
) -> str:
    """按格式化口径添加/更新文档头，返回新文本。

    更新时间口径（统一规则）：
    - 本次格式化改动了内容（`changed=True`） → `更新时间 = now`（当前时间）；
    - 未改动内容 → `更新时间 = updated_at`（文件最后修改时间）。

    写法：
    - 无头文件：在最前添加标准头文件（`创建时间 = created_at`，
      `更新时间 = 上述目标值`），正文前导空行会被收敛。
    - 有头文件：只把 `更新时间` 改写为上述目标值（缺该行则在闭合围栏前补一行）；
      其它字段与顺序原样保留；目标值与现有值相同则原样返回。
    """
    target_updated = now if changed else updated_at
    span = header_span(text)
    if span is None:
        block = build_header(created_at, target_updated)
        body = text.lstrip("\n")
        return f"{block}\n{body}" if body else block

    start, end = span
    lines = text.split("\n")
    new_line = _header_line("更新时间", target_updated)
    for idx in range(start + 1, end):
        if _UPDATED_RE.match(lines[idx]):
            if lines[idx] == new_line:
                return text
            lines[idx] = new_line
            break
    else:
        lines.insert(end, new_line)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 多选 / 布尔 / 时间值的解析与序列化
# ---------------------------------------------------------------------------

def parse_multi_value(raw: str) -> list[str]:
    """解析多选字段值：支持 `[a, b]`、`【a、b】`、`a, b`、`a、b` 等写法。"""
    text = (raw or "").strip()
    if not text:
        return []
    if (text[0], text[-1]) in (("[", "]"), ("【", "】")):
        text = text[1:-1]
    values: list[str] = []
    for part in _MULTI_SPLIT_RE.split(text):
        item = part.strip().strip("'\"").strip()
        if item and item not in values:
            values.append(item)
    return values


def format_multi_value(values: list[str]) -> str:
    """序列化多选字段值为 YAML 行内数组 `[a, b]`；空列表写空串。"""
    cleaned: list[str] = []
    for item in values or ():
        text = str(item).strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return "[" + ", ".join(cleaned) + "]" if cleaned else ""


def summary_segments(pairs) -> list[tuple[str, str]]:
    """折叠态摘要的一段段 `(字段, 展示文本)`，用于属性卡收起时的一行内容。

    字段固定按 `SUMMARY_FIELDS`（类型 / 标签 / 系列 / 短链接）的顺序：
    - 多选字段（类型 / 标签 / 系列）把 `[a, b]` 等写法解析为多项，以 `"，"` 连接；
    - 空值字段整段省略（不在行里留空槽或孤立的分隔符）；
    - 其它字段（创建时间、是否可评论…）不进摘要。
    """
    values: dict[str, str] = {}
    for pair in pairs or ():
        if len(pair) < 2:
            continue
        key = str(pair[0]).strip()
        if key:
            values[key] = str(pair[1]).strip()
    out: list[tuple[str, str]] = []
    for field in SUMMARY_FIELDS:
        raw = values.get(field, "")
        text = (
            SUMMARY_VALUE_SEP.join(parse_multi_value(raw))
            if field in MULTI_FIELDS
            else raw
        )
        if text:
            out.append((field, text))
    return out


def summary_text(pairs) -> str:
    """折叠态内容行的纯文本形式：`类型：A，B | 标签：C | 短链接：D`（空字段省略）。"""
    return SUMMARY_FIELD_SEP.join(
        f"{field}：{text}" for field, text in summary_segments(pairs)
    )


def parse_bool_value(raw: str) -> bool:
    """解析布尔字段：`是/否`、`true/false`、`yes/no`、`1/0` 等均识别，空值视为否。"""
    return (raw or "").strip().lower() in _TRUE_VALUES


def format_bool_value(flag: bool) -> str:
    """序列化布尔字段为 `是` / `否`。"""
    return "是" if flag else "否"


def format_timestamp(ts: float) -> str:
    """时间戳 → 本地时间文本 `YYYY-MM-DD HH:MM:SS`。"""
    return datetime.fromtimestamp(ts).strftime(TIMESTAMP_FORMAT)


def file_times(path: str | None, *, now: float | None = None) -> tuple[str, str]:
    """取文件的 (创建时间, 最后修改时间) 文本；无路径或读取失败回退当前时间。

    Windows 上 `st_birthtime`（若有）或 `st_ctime` 即创建时间；POSIX 上优先
    `st_birthtime`（macOS），否则回退 `st_ctime`。`now` 仅用于测试注入。
    """
    fallback = time.time() if now is None else now
    created_ts = modified_ts = fallback
    if path:
        try:
            st = os.stat(path)
            birth = getattr(st, "st_birthtime", None)
            created_ts = birth if birth is not None else st.st_ctime
            modified_ts = st.st_mtime
        except OSError:
            pass
    return format_timestamp(created_ts), format_timestamp(modified_ts)


# ---------------------------------------------------------------------------
# 预置值（设置面板配置）
# ---------------------------------------------------------------------------

def normalize_presets(raw) -> dict[str, list[str]]:
    """归一化设置里的多选预置值，保证三个键齐全且值为去重后的非空字符串列表。

    - `raw` 不是 dict 或缺某个键：该键回退 `DEFAULT_PRESETS`（兼容老 settings.json）；
    - 某键是合法列表（含空列表）：清洗后保留——用户主动删空时不会回填默认值。
    """
    source = raw if isinstance(raw, dict) else {}
    out: dict[str, list[str]] = {}
    for key in PRESET_FIELDS:
        values = source.get(key)
        if not isinstance(values, list):
            out[key] = list(DEFAULT_PRESETS[key])
            continue
        cleaned: list[str] = []
        for item in values:
            if not isinstance(item, str):
                continue
            text = item.strip()
            if text and text not in cleaned:
                cleaned.append(text)
        out[key] = cleaned
    return out


def presets_from_settings(settings) -> dict[str, list[str]]:
    """从设置字典读取并归一化多选预置值（属性卡片与设置面板共用同一口径）。"""
    if not isinstance(settings, dict):
        return normalize_presets(None)
    return normalize_presets(settings.get("frontmatter_presets"))
