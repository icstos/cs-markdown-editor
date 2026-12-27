"""Markdown 扩展语法开关：声明式配置模型 + 当前生效配置。

依赖项：标准库 ``collections.abc`` / ``dataclasses`` / ``typing``（零第三方依赖）。

对外接口：
- MarkdownExtensions：扩展语法开关（不可变值对象，逐项可查、可复算）
- DEFAULT_EXTENSIONS：默认配置（上标 / 下标 / 文本对齐均开启）
- EXTENSION_SETTING_KEYS：字段名 → settings.json 键名映射（唯一真相）
- extensions_from_settings(settings) -> MarkdownExtensions：设置字典 → 配置
- active_extensions() -> MarkdownExtensions：当前生效配置
- set_active_extensions(extensions) -> None：应用层同步设置后写入生效配置
- extensions_signature(extensions) -> int：配置 → 紧凑整数签名（渲染失效用）

设计要点：
- **显式优先**：parser 各入口都接受 ``extensions`` 参数；传入时为纯函数
  （同一输入 + 同一配置恒产出同一语法树/HTML，可缓存、可单测、可复算）。
  省略时读取 ``active_extensions()``，这是应用层从 settings 同步的当前配置，
  让编辑 / 重解析这类高频路径不必层层透传配置。
- **声明式映射**：设置键与字段只在 ``EXTENSION_SETTING_KEYS`` 声明一次，
  settings / 设置面板 / 测试都从这里取，避免三处各写一份键名漂移。
- **关闭语义**：解析器不识别对应语法 → 原文按字面文本保留（编辑器显示与
  HTML 导出都是原始字符），行源码 ``raw`` 与序列化结果始终不变。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

#: 字段名 → settings.json 键名（唯一真相；新增扩展语法只改这一张表）。
EXTENSION_SETTING_KEYS: Final[dict[str, str]] = {
    "superscript": "markdown_superscript",
    "subscript": "markdown_subscript",
    "text_align": "markdown_text_align",
    "image_size": "markdown_image_size",
}


@dataclass(frozen=True, slots=True)
class MarkdownExtensions:
    """Markdown 扩展语法开关。

    Attributes:
        superscript: 是否解析上标 ``X^2^``。
        subscript: 是否解析下标 ``H~2~O``。
        text_align: 是否解析块级文本对齐容器 ``::: center ... :::``（left/center/right/justify）。
        image_size: 是否解析图片大小语法 ``![描述|200x100](地址)``（含只指定宽 / 高）。
    """

    superscript: bool = True
    subscript: bool = True
    text_align: bool = True
    image_size: bool = True


#: 默认扩展语法配置：全部开启（与历史行为一致，老设置缺键不回退）。
DEFAULT_EXTENSIONS: Final[MarkdownExtensions] = MarkdownExtensions()

_active_extensions: MarkdownExtensions = DEFAULT_EXTENSIONS


def active_extensions() -> MarkdownExtensions:
    """返回当前生效的扩展语法配置（默认全部开启）。"""
    return _active_extensions


def set_active_extensions(extensions: MarkdownExtensions) -> None:
    """写入当前生效配置（应用层每次渲染按最新 settings 同步；幂等）。"""
    global _active_extensions
    if not isinstance(extensions, MarkdownExtensions):
        raise TypeError("extensions 必须是 MarkdownExtensions")
    _active_extensions = extensions


def extensions_from_settings(settings: Mapping[str, object] | None) -> MarkdownExtensions:
    """把 settings 字典映射为扩展语法配置。

    缺键 / 非布尔值按默认开启处理（兼容老 settings.json 与手写损坏值）。
    """
    source: Mapping[str, object] = settings or {}

    def flag(field_name: str) -> bool:
        raw = source.get(EXTENSION_SETTING_KEYS[field_name])
        return raw if isinstance(raw, bool) else True

    return MarkdownExtensions(
        superscript=flag("superscript"),
        subscript=flag("subscript"),
        text_align=flag("text_align"),
        image_size=flag("image_size"),
    )


def extensions_signature(extensions: MarkdownExtensions | None = None) -> int:
    """把配置编码为 4 位整数签名（1=上标，2=下标，4=文本对齐，8=图片大小）。

    供渲染层（``LineView.extensions_sig`` / ``TableView.extensions_sig``）做
    memo 失效触发：切换开关时即使行 ``raw`` 与段数不变，也能让缓存的行视图
    重新取色 / 渲染。文本对齐还会改变行的水平布局，图片大小会改变图片显示
    尺寸，同样靠该签名让行视图 / 行高缓存失效。
    """
    ext = active_extensions() if extensions is None else extensions
    return (
        int(ext.superscript)
        | (int(ext.subscript) << 1)
        | (int(ext.text_align) << 2)
        | (int(ext.image_size) << 3)
    )