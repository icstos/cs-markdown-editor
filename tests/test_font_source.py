"""字体单一来源守护：字体文件与字体族只来自 cs-ui。

这一组用例守的是**架构约束**而不是某个渲染结果：

- 项目内不得再出现字体文件、字体文件路径、page.fonts 赋值、具体字体族名
  （它们曾经散落在 `assets/fonts`、`bootstrap`、`styles`、`text_layout` 四处，
  换一次字体要改四个地方，漏一处就是"界面一半用新字体"的半张脸效果）；
- 渲染侧（`ui.apply_fonts` 登记的清单）与测量侧（`text_layout.FONT_FILES`）
  必须指向同一批随包字体——否则测量与渲染分家，光标随字符数累积偏移。

换字体时的正确做法：只改 cs-ui（`ui/core/fonts.py`），这里一行都不用动。
"""

from __future__ import annotations

import ast
from pathlib import Path

import ui

from cs_markdown_editor._paths import assets_dir, project_root
from cs_markdown_editor.config.settings import DEFAULT_SETTINGS
from cs_markdown_editor.utils import text_layout

_SRC = project_root() / "src"

#: 源码里不该再出现的字体"配置痕迹"。只列**代码级**标识，不列注释里的中文说明。
_BANNED = (
    "assets/fonts",
    "page.fonts =",
    "NotoSansMonoCJKsc",
    "AlibabaPuHuiTi",
    ".otf",
)


def _iter_sources():
    return sorted(_SRC.rglob("*.py"))


def test_source_tree_has_no_font_file_configuration():
    """源码里不得出现字体文件路径 / 注册表赋值 / 具体字体文件名字。"""
    offenders = []
    for path in _iter_sources():
        text = path.read_text(encoding="utf-8")
        for token in _BANNED:
            if token in text:
                offenders.append(f"{path.relative_to(project_root())}: {token}")
    assert not offenders, "字体配置应只在 cs-ui 里维护，项目内不应出现：\n" + "\n".join(
        offenders
    )


def test_project_ships_no_font_files():
    """项目不随包分发字体文件（字体在 cs-ui 包内）。

    `assets/fonts/` 只可能是**运行时生成物**：Web 端启动前由 `ui.stage_fonts`
    把随包字体铺进来（已 gitignore）。所以这里允许它存在，但要求内容只能是
    cs-ui 那几个随包文件——出现别的字体就是“又把字体塞回项目里了”。
    """
    bundled = {Path(p).name for p in ui.font_sources().values()}
    fonts_dir = assets_dir() / "fonts"
    if fonts_dir.exists():
        extra = {p.name for p in fonts_dir.iterdir()} - bundled
        assert not extra, f"{fonts_dir} 里有非 cs-ui 的字体文件：{sorted(extra)}"

    stray = [
        str(p.relative_to(project_root()))
        for root in (_SRC, project_root() / "assets")
        for p in root.rglob("*")
        if p.suffix.lower() in (".otf", ".ttf") and fonts_dir not in p.parents
    ]
    assert not stray, f"源码/资源目录不应有字体文件：{stray}"


def test_apply_fonts_registers_cs_ui_bundled_fonts():
    """启动时的字体登记完全由 cs-ui 提供（正文字体族 + Bold 字面 + 等宽族）。

    `ui.apply_fonts(page)` 是渲染侧唯一的字体入口：登记 `page.fonts`、装
    「按字重选族」钩子、返回正文字体族。这里用一个鸭子类型页面验证它真的
    登记了随包字体——登记不上时 Flutter 会静默退回系统字体，界面看起来"还行"，
    但测量与渲染的宽度就对不上了。
    """

    class _Page:
        def __init__(self) -> None:
            self.fonts: dict[str, str] = {}
            self.web = False

    page = _Page()
    family = ui.apply_fonts(page)

    assert family == ui.BODY_FAMILY
    assert set(page.fonts) == set(ui.font_sources()), "登记的字体清单应与 cs-ui 同源"
    for name in (ui.BODY_FAMILY, ui.BOLD_FAMILY, ui.MONO_FAMILY):
        assert name in page.fonts, f"{name} 未登记，粗体/等宽会退回系统字体"
    assert ui.font_sources() == text_layout.FONT_FILES


def test_weights_switch_to_the_bold_face():
    """字重 ≥ 600 的文字必须落到真 Bold 字面（Flutter 不会合成粗体）。"""
    assert ui.family_for_weight(ui.FontWeight.BOLD, ui.BODY_FAMILY) == ui.BOLD_FAMILY
    assert ui.family_for_weight(ui.FontWeight.W_400, ui.BODY_FAMILY) == ui.BODY_FAMILY
    # 显式换过字体族的调用方不受框架干预
    assert ui.family_for_weight(ui.FontWeight.BOLD, ui.MONO_FAMILY) == ui.MONO_FAMILY


def test_settings_carry_no_font_choice():
    """设置项里不再有字体选择：字体由框架统一提供，不给用户一个无效开关。"""
    assert "font_family" not in DEFAULT_SETTINGS

    dialog_src = (_SRC / "cs_markdown_editor" / "views" / "settings_dialog.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(dialog_src)
    labels = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert "字体" not in labels, "设置面板不应再有「字体」下拉（它对排版没有任何作用）"


def test_measured_font_files_exist():
    """测量侧用到的字体文件必须真实存在（打包漏带时当场红，而不是静默 0 宽）。"""
    for family in (text_layout.FONT_MAIN, text_layout.FONT_MONO):
        path = Path(text_layout.FONT_FILES[family])
        assert path.is_file(), f"{family} 的字体文件不存在：{path}"
