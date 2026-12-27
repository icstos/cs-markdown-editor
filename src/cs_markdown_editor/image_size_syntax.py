"""图片大小扩展语法（纯标准库、无项目内依赖）：``![描述|宽x高](地址)``。

语法（写在图片描述区域（alt）末尾的尺寸控制单元）::

    ![图片大小使用示例|200x100](./images/xx.png)   # 宽 200、高 100
    ![只指定宽度|200x_](./images/xx.png)           # 宽 200，高度按原图比例自动变化
    ![只指定高度|_x100](./images/xx.png)           # 高 100，宽度按原图比例自动变化

规则：
- 尺寸控制单元形如 ``|宽度x高度``，位于 alt 文本末尾（最后一个未转义的 ``|`` 之后）；
- 宽度 / 高度写正整数；用 ``_`` 表示该项不定，由原图宽高比自动推算；
- 两边都写 ``_``（``|_x_``）或数字不是正整数时不算尺寸语法，整段按普通描述文本处理；
- 开关关闭时解析器不识别该语法：``|宽x高`` 留在描述文本里，图片按默认尺寸显示。

设计要点：
- 本模块是尺寸语法解析与尺寸计算的**唯一真相**：编辑器解析（Segment 的
  ``image_width`` / ``image_height`` 字段）、显示拆分、HTML 导出、pandoc 导出
  预处理、图片显示尺寸计算都调用这里的同一组纯函数，保证各端口径一致。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

#: 默认图片最大边长（像素）：未指定尺寸时大图等比例缩放到该边长。
DEFAULT_IMAGE_MAX_SIZE: Final = 500

#: alt 末尾的尺寸控制单元：``|宽x高``，宽 / 高为 ``_``（不定）或正整数。
_SIZE_SUFFIX_RE: Final = re.compile(
    r"^(?P<alt>.*?)(?<!\\)\|(?P<w>[0-9]+|_)x(?P<h>[0-9]+|_)$", re.DOTALL
)


@dataclass(frozen=True, slots=True)
class ImageSizeSpec:
    """图片尺寸控制单元（宽度 / 高度为 None 表示按原图比例自动推算）。"""

    width: int | None = None
    height: int | None = None


def parse_image_size_suffix(alt: str) -> tuple[str, ImageSizeSpec | None]:
    """拆分图片 alt 末尾的尺寸控制单元。

    Returns:
        ``(描述文本, 尺寸单元)``；无法识别为合法尺寸语法时返回 ``(alt, None)``
        （原始描述保持不变，按未指定尺寸处理）。
    """
    if not alt:
        return alt, None
    match = _SIZE_SUFFIX_RE.match(alt)
    if match is None:
        return alt, None
    width_token = match.group("w")
    height_token = match.group("h")
    if width_token == "_" and height_token == "_":
        return alt, None
    width = None if width_token == "_" else int(width_token)
    height = None if height_token == "_" else int(height_token)
    if (width is not None and width <= 0) or (height is not None and height <= 0):
        return alt, None
    return match.group("alt"), ImageSizeSpec(width=width, height=height)


def format_image_size_suffix(width: int | None, height: int | None) -> str:
    """把宽度 / 高度格式化为尺寸控制单元（如 ``|200x100`` / ``|200x_``）。

    宽高均为 None / 0 时返回空串（表示没有尺寸控制单元）。
    """
    width_value = width if width and width > 0 else None
    height_value = height if height and height > 0 else None
    if width_value is None and height_value is None:
        return ""
    w_text = "_" if width_value is None else str(width_value)
    h_text = "_" if height_value is None else str(height_value)
    return f"|{w_text}x{h_text}"


def compute_image_display_size(
    natural: tuple[int, int] | None,
    spec: ImageSizeSpec | None,
    *,
    max_size: int = DEFAULT_IMAGE_MAX_SIZE,
) -> tuple[int | None, int | None]:
    """计算图片在界面中的显示尺寸 ``(width, height)``。

    - 未指定尺寸（``spec`` 为 None）：沿用默认规则——大图等比例缩放到最大边
      ``max_size``，小图保持原尺寸，读取失败返回 ``(None, None)``；
    - 同时指定宽高：以指定宽高为**显示范围**（包围盒），按原图宽高比等比缩放到刚好装入其中——
      宽高比例与原图一致时即精确为该宽高；比例不一致时不拉伸变形、也不留出空余的
      大面积空白（渲染区域 = 图片可视区域）；
    - 只指定宽度 / 高度：按原图宽高比推算另一边（原图尺寸未知时另一边返回 None，
      交给控件按自身比例布局）。
    """
    if spec is not None and (spec.width is not None or spec.height is not None):
        if spec.width is not None and spec.height is not None:
            if natural is not None:
                natural_w, natural_h = natural
                if natural_w > 0 and natural_h > 0:
                    scale = min(spec.width / natural_w, spec.height / natural_h)
                    return (
                        max(1, round(natural_w * scale)),
                        max(1, round(natural_h * scale)),
                    )
            return spec.width, spec.height
        if natural is not None:
            natural_w, natural_h = natural
            if natural_w > 0 and natural_h > 0:
                if spec.width is not None:
                    return spec.width, max(1, round(spec.width * natural_h / natural_w))
                assert spec.height is not None
                return max(1, round(spec.height * natural_w / natural_h)), spec.height
        return spec.width, spec.height
    if natural is None:
        return None, None
    width, height = natural
    if width <= 0 or height <= 0:
        return None, None
    if width <= max_size and height <= max_size:
        return width, height
    if width >= height:
        ratio = max_size / width
        return max_size, round(height * ratio)
    ratio = max_size / height
    return round(width * ratio), max_size


__all__ = [
    "DEFAULT_IMAGE_MAX_SIZE",
    "ImageSizeSpec",
    "compute_image_display_size",
    "format_image_size_suffix",
    "parse_image_size_suffix",
]