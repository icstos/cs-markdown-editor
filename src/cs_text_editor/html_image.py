"""HTML 图片语法（纯标准库、无项目内依赖）：``<img src="…" alt="…" width="…" height="…">``。

图片源码有两种合法形态：
- 原生 Markdown：``![描述](地址)``
- HTML 标准标签：``<img src="地址" alt="描述" width="300" height="200">``

当用户在编辑器里拖拽调整图片尺寸时，图片源码从 Markdown 形态改写为 HTML
形态并写入 ``width`` / ``height`` 属性；此后该图片一直保持 HTML 形态。

规则：
- 仅识别单个完整的 ``<img …>`` 开始标签（允许自闭合 ``/>``）；
- 必须有非空 ``src``；``alt`` 缺省为空串；``width`` / ``height`` 只接受正整数；
- 属性值支持双引号 / 单引号 / 无引号，HTML 字符引用在解析时还原；
- 本模块是 HTML 图片解析、格式化与显示尺寸换算的**唯一真相**：编辑器解析
  （Segment 的 ``url`` / ``text`` / ``image_width`` / ``image_height``）、
  显示拆分、HTML 导出、pandoc 导出预处理、图片显示尺寸计算共用同一组纯函数。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Final

#: 默认图片最大边长（像素）：未指定尺寸时大图等比例缩放到该边长。
DEFAULT_IMAGE_MAX_SIZE: Final = 500

_TAG_RE: Final = re.compile(r"^<img\b(?P<attrs>[^>]*)>$", re.IGNORECASE | re.DOTALL)
_ATTR_RE: Final = re.compile(
    r"""(?P<name>[A-Za-z_:][A-Za-z0-9_.:-]*)
        (?:\s*=\s*(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\s"'=<>`]+)))?
    """,
    re.VERBOSE,
)
_ALT_ATTR_RE: Final = re.compile(
    r"""(?P<prefix>\balt\s*=\s*)(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)')""",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class HtmlImageSpec:
    """HTML ``<img>`` 标签解析结果（width / height 为 None 表示未指定）。"""

    src: str
    alt: str = ""
    width: int | None = None
    height: int | None = None


def _parse_positive_int(value: str | None) -> int | None:
    """把尺寸属性值解析为正整数；非法 / 非正返回 None。"""
    if value is None:
        return None
    text = value.strip()
    if not text.isdigit():
        return None
    number = int(text)
    return number if number > 0 else None


def parse_html_image(raw: str) -> HtmlImageSpec | None:
    """解析单个完整 ``<img …>`` 标签。

    Returns:
        ``HtmlImageSpec``；不是合法 img 标签或缺少 src 时返回 None。
    """
    if not raw:
        return None
    match = _TAG_RE.match(raw.strip())
    if match is None:
        return None
    attrs_text = match.group("attrs").strip()
    if attrs_text.endswith("/"):
        attrs_text = attrs_text[:-1].rstrip()
    attrs: dict[str, str] = {}
    for attr in _ATTR_RE.finditer(attrs_text):
        name = attr.group("name").lower()
        value = attr.group("double")
        if value is None:
            value = attr.group("single")
        if value is None:
            value = attr.group("bare")
        if value is None:
            continue
        attrs.setdefault(name, html.unescape(value))
    src = attrs.get("src", "").strip()
    if not src:
        return None
    return HtmlImageSpec(
        src=src,
        alt=attrs.get("alt", ""),
        width=_parse_positive_int(attrs.get("width")),
        height=_parse_positive_int(attrs.get("height")),
    )


def format_html_image(
    src: str,
    alt: str = "",
    width: int | None = None,
    height: int | None = None,
) -> str:
    """按标准格式生成 ``<img src="…" alt="…" width="…" height="…">``。

    属性顺序固定为 src / alt / width / height；宽高缺省或非正时省略该属性。
    """
    attrs = [f'src="{html.escape(src, quote=True)}"', f'alt="{html.escape(alt, quote=True)}"']
    width_value = width if width and width > 0 else None
    height_value = height if height and height > 0 else None
    if width_value is not None:
        attrs.append(f'width="{width_value}"')
    if height_value is not None:
        attrs.append(f'height="{height_value}"')
    return f"<img {' '.join(attrs)}>"


def split_html_image_display(raw: str) -> list[tuple[str, bool]] | None:
    """把 HTML 图片标签拆成 ``[(text, is_marker), …]``（长度之和恒等于 raw）。

    仅当 ``alt`` 属性值可原样作为内容片段（不含字符引用）时拆分；否则返回
    None，由调用方退回整段标记，保证 raw 每个字符恰好落入一个 piece。
    """
    match = _ALT_ATTR_RE.search(raw)
    if match is None:
        return None
    alt_raw = match.group("double")
    if alt_raw is None:
        alt_raw = match.group("single") or ""
    if "&" in alt_raw or not alt_raw:
        return None
    value_start = match.start("double") if match.group("double") is not None else match.start("single")
    value_end = match.end("double") if match.group("double") is not None else match.end("single")
    pieces: list[tuple[str, bool]] = []
    if value_start > 0:
        pieces.append((raw[:value_start], True))
    pieces.append((raw[value_start:value_end], False))
    if value_end < len(raw):
        pieces.append((raw[value_end:], True))
    return pieces


def compute_image_display_size(
    natural: tuple[int, int] | None,
    width: int | None = None,
    height: int | None = None,
    *,
    max_size: int = DEFAULT_IMAGE_MAX_SIZE,
) -> tuple[int | None, int | None]:
    """计算图片在界面中的显示尺寸 ``(width, height)``。

    - 同时指定宽高：使用指定宽高（HTML width / height 的精确盒模型）；
    - 只指定宽 / 高：按原图宽高比推算另一边（原图未知时另一边返回 None）；
    - 都未指定：沿用默认规则——大图等比例缩放到最大边 ``max_size``，小图保持
      原尺寸，读取失败返回 ``(None, None)``。
    """
    explicit_w = width if width and width > 0 else None
    explicit_h = height if height and height > 0 else None
    if explicit_w is not None and explicit_h is not None:
        return explicit_w, explicit_h
    if natural is not None:
        natural_w, natural_h = natural
        if natural_w > 0 and natural_h > 0:
            if explicit_w is not None:
                return explicit_w, max(1, round(explicit_w * natural_h / natural_w))
            if explicit_h is not None:
                return max(1, round(explicit_h * natural_w / natural_h)), explicit_h
    if explicit_w is not None or explicit_h is not None:
        return explicit_w, explicit_h
    if natural is None:
        return None, None
    natural_w, natural_h = natural
    if natural_w <= 0 or natural_h <= 0:
        return None, None
    if natural_w <= max_size and natural_h <= max_size:
        return natural_w, natural_h
    if natural_w >= natural_h:
        ratio = max_size / natural_w
        return max_size, round(natural_h * ratio)
    ratio = max_size / natural_h
    return round(natural_w * ratio), max_size


__all__ = [
    "DEFAULT_IMAGE_MAX_SIZE",
    "HtmlImageSpec",
    "compute_image_display_size",
    "format_html_image",
    "parse_html_image",
    "split_html_image_display",
]
