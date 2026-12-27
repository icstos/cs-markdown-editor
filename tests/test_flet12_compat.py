"""flet 1.2.1 / cs-ui 1.2.1 适配护栏：不让已移除的旧 API 与弃用属性悄悄回流。

三组断言：

1. **依赖下限**：`pyproject.toml` 声明 `cs-ui>=1.2.1,<1.3`，与 cs-ui 的
   `ui.version.FLET_MIN`（flet 1.2.1 正式版基线）对齐；
2. **键盘事件键名**：flet 1.2 的 `KeyboardEvent.key` 是 `ft.KeyboardKey` 枚举
   （成员与自己的字符串值相等）。项目组合键规范化必须枚举与字符串两条输入
   都得到同一结果（cs-ui 的 CodeEditor 已直接按枚举比对，旧测试用的全小写
   `"escape"` / `"tab"` 不是真实事件形态）；
3. **输入框边框 API**：flet 1.2 弃用了 `TextField.border_radius` /
   `border_color` / `border_width` / `focused_border_*` 与
   `InputBorder.OUTLINE` 旧成员（1.3.0 删除）。边框只能走
   `border=OutlineInputBorder(...)`。源码级 AST 扫描在写代码那一刻拦住回流。
"""

from __future__ import annotations

import ast
import types
from pathlib import Path

import pytest
from ui import ft

from cs_markdown_editor.views._combo import combo, extract_printable_char

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "cs_markdown_editor"

#: flet 1.2 起弃用（1.3.0 删除）的 FormFieldControl 边框字段。
_DEPRECATED_BORDER_KWARGS = frozenset(
    {
        "border_radius",
        "border_color",
        "border_width",
        "focused_border_color",
        "focused_border_width",
    }
)
#: flet 1.2 起弃用的 InputBorder 旧枚举成员（改由 OutlineInputBorder 等类表达）。
_LEGACY_INPUT_BORDER_MEMBERS = (
    "InputBorder.OUTLINE",
    "InputBorder.UNDERLINE",
    "InputBorder.NONE",
)


def test_pyproject_pins_cs_ui_v1_2_0():
    """依赖声明使用 cs-ui 1.2.1 正式下限（不再是 1.2.1.dev0）。"""
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"cs-ui>=1.2.1,<1.3"' in pyproject
    assert "1.2.1.dev0" not in pyproject


def _key_event(key: object, **mods: bool) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        key=key,
        ctrl=mods.get("ctrl", False),
        shift=mods.get("shift", False),
        alt=mods.get("alt", False),
        meta=mods.get("meta", False),
    )


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (ft.KeyboardKey.ESCAPE, "esc"),
        (ft.KeyboardKey.TAB, "tab"),
        (ft.KeyboardKey.ARROW_LEFT, "left"),
        (ft.KeyboardKey.ENTER, "enter"),
    ],
)
def test_combo_accepts_keyboard_key_enum(key: ft.KeyboardKey, expected: str):
    """组合键规范化同时接受 KeyboardKey 枚举（真实事件）与旧字符串形态。"""
    assert combo(_key_event(key)) == expected
    assert combo(_key_event(str(key))) == expected


def test_combo_modifiers_with_enum_key():
    """Ctrl + 字母枚举键归一为 ctrl+<小写>。"""
    assert combo(_key_event(ft.KeyboardKey.A, ctrl=True)) == "ctrl+a"


def test_extract_printable_char_accepts_keyboard_key_enum():
    """可打印字符提取对枚举键同样成立（字母按 Shift 决定大小写，空格 → 空格）。"""
    assert extract_printable_char(_key_event(ft.KeyboardKey.A)) == "a"
    assert extract_printable_char(_key_event(ft.KeyboardKey.A, shift=True)) == "A"
    assert extract_printable_char(_key_event(ft.KeyboardKey.SPACE)) == " "
    assert extract_printable_char(_key_event(ft.KeyboardKey.ESCAPE)) is None


def _legacy_border_offenders() -> list[str]:
    """扫描源码，返回仍在使用弃用输入框边框写法的位置。"""
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for member in _LEGACY_INPUT_BORDER_MEMBERS:
            if member in text:
                offenders.append(f"{path.relative_to(SRC)}: {member}")
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key in node.keys:
                    if (
                        isinstance(key, ast.Constant)
                        and isinstance(key.value, str)
                        and key.value in _DEPRECATED_BORDER_KWARGS
                    ):
                        offenders.append(
                            f"{path.relative_to(SRC)}:{node.lineno}: dict key {key.value!r}"
                        )
                continue
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else (func.id if isinstance(func, ast.Name) else "")
            )
            if name not in ("TextField", "Dropdown"):
                continue
            for kw in node.keywords:
                if kw.arg in _DEPRECATED_BORDER_KWARGS:
                    offenders.append(
                        f"{path.relative_to(SRC)}:{node.lineno}: {name}(..., {kw.arg}=...)"
                    )
    return offenders


def test_no_deprecated_input_border_api_in_source():
    """输入框边框统一走 border=OutlineInputBorder(...)，不得再用弃用字段 / 旧枚举。"""
    offenders = _legacy_border_offenders()
    assert not offenders, "仍在用 flet 1.2 弃用的输入框边框 API：\n" + "\n".join(
        offenders
    )
