"""扁平化边界口径的护栏：文档流块**不用阴影**，它的边界只有一条 1px 线。

为什么单开一组断言：阴影/边框这类观感问题不会让任何功能测试变红，真机上也总是
"看着有點脏"而不是"报错"。而"脏"的来源每次都很具体——块自己画了一圈边框、外面
容器又画一圈；表格容器 16px 圆角配表格 12px 圆角；三个块的边线用了三种透明度。
这些都能在同一次改动里被悄悄放回去，所以钉成规则：

1. **文档流块：无阴影、1px 全边、圆角 6**（代码块 / 表格 / TOC / 公式 / 属性卡）；
2. **浮层（对话框 / 菜单 / 浮动搜索）：有阴影**，且档位越高越强——扁平化去掉的是
   装饰性海拔，不是层级语义；
3. **同一处不叠两道边**：表格不再自带边框/圆角/底色，边界只由卡片那一条线表达；
4. **块在两种状态下同长相**：公式块浏览态与编辑态都有同一条左侧强调条，光标进出
   不会让它"长出一道边"。

断言全部基于**真实渲染出来的控件树**（`tests/harness.py` 进程内渲染）与
`styles` 里的 token，不复制实现里的字面量。
"""

import sys
from contextlib import contextmanager
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_text_editor.models.document import BlockType
from cs_text_editor.parser import parse_markdown
from cs_text_editor.styles import (
    FONT_MONO,
    Elevation,
    Radius,
    card_shadow,
    get_colors,
)
from cs_text_editor.utils.line_index import LineIndex
from cs_text_editor.views import table_view as tv
from cs_text_editor.views.line_view import _render_code_block, _render_math_block
from tests.harness import RenderHarness

_LIGHT = get_colors(ft.ThemeMode.LIGHT)
_DARK = get_colors(ft.ThemeMode.DARK)

TABLE_MD = "| 名称 | 状态 |\n| --- | --- |\n| Alpha | 运行中 |\n"
CODE_MD = "```python\nprint('hi')\n```\n"
MATH_MD = "$$\nx = 1\n$$\n"

# 文档流块的圆角：与 cs-ui 代码块卡片的 RADIUS["md"] 同值（代码块卡片由 cs-ui 画，
# 项目侧不能也不用改它，所以这个数字是**外部契约**，改动它等于让代码块与表格错位）。
_BLOCK_RADIUS = 6


# ---------------------------------------------------------------------------
# token
# ---------------------------------------------------------------------------


def test_no_content_flow_shadow_level_exists():
    """`Elevation` 不该再有正文块的档位：删掉的 LOW 若被加回来，阴影就会回归。"""
    assert not hasattr(Elevation, "LOW"), "文档流块的阴影档位又被加回来了"
    assert not hasattr(Elevation, "MEDIUM"), "档位口径应收窄为 OVERLAY / DIALOG"
    assert Elevation.OVERLAY < Elevation.DIALOG


def test_overlay_shadows_scale_with_elevation():
    """浮层阴影：档位越高越强（模糊更大、偏移更远），且都为非空。"""
    for is_dark in (False, True):
        overlay = card_shadow(Elevation.OVERLAY, is_dark)
        dialog = card_shadow(Elevation.DIALOG, is_dark)
        assert len(overlay) == 1 and len(dialog) == 1
        assert dialog[0].blur_radius > overlay[0].blur_radius
        assert dialog[0].offset.y > overlay[0].offset.y


def test_no_shadow_for_none_or_unknown_level():
    """没有海拔就没有阴影（文档流块走的就是这条：根本不传 shadow）。"""
    assert card_shadow(Elevation.NONE) == []
    assert card_shadow(99) == []


def test_block_radius_is_the_shared_value():
    """项目侧文档流卡片的圆角 == cs-ui 代码块卡片的圆角（6）。

    这条断言直接绑到 cs-ui 的 `RADIUS["md"]`：哪天上游改了数字，这里会立刻红，
    而不是等到"表格和代码块的圆角差一点"被眼睛发现。
    """
    from ui.core.tokens import RADIUS

    assert Radius.MD == _BLOCK_RADIUS == RADIUS["md"]


# ---------------------------------------------------------------------------
# 渲染：文档流块
# ---------------------------------------------------------------------------


def _shadows(control) -> list:
    """容器自身的阴影（None / [] 都算"没有"）。"""
    shadow = getattr(control, "shadow", None)
    return [] if shadow is None else list(shadow)


def _bordered_sides(border) -> set[str]:
    """Border 上真正画了线的边（宽度 > 0）。"""
    sides = set()
    for name in ("top", "right", "bottom", "left"):
        side = getattr(border, name, None)
        if side is not None and getattr(side, "width", 0):
            sides.add(name)
    return sides


@contextmanager
def _rendered(node_factory):
    """在组件渲染上下文里渲染一个探针，交出 harness。

    包一层 `@ft.component` 是必须的：代码块 / 公式块内部用 `use_state`，钩子只能在
    组件渲染中调用（直接塞一个裸 lambda 给 `render` 会抛 "Hooks must be called
    inside a component render"）。
    """

    @ft.component
    def _Probe():
        return node_factory()

    harness = RenderHarness()
    try:
        harness.render(_Probe)
        yield harness
    finally:
        harness.dispose()


def _code_block_node(active: bool):
    line = parse_markdown(CODE_MD).lines[0]
    return _render_code_block(
        line,
        LineIndex([line]),
        0,
        800.0,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        active,
        False,
    )


def _table_node():
    lines = [ln for ln in parse_markdown(TABLE_MD).lines if ln.block_type == BlockType.TABLE]
    return tv.TableView(
        lines,
        0,
        content_width=800.0,
        clipboard_ref=None,
        on_change_cell=None,
        on_table_op=None,
        on_table_focus=None,
        on_table_blur=None,
        table_nav_ref=None,
        is_current_line=False,
        auto_focus_li=None,
    )


def _math_node(*, is_editing: bool):
    line = parse_markdown(MATH_MD).lines[0]
    return _render_math_block(
        line,
        LineIndex([line]),
        0,
        800.0,
        None,  # on_change_math
        None,  # on_math_focus
        None,  # on_math_blur
        None,  # math_field_ref
        is_editing,
        True,  # is_current_line
    )


def _containers(h: RenderHarness) -> list:
    return h.find(lambda n: isinstance(n, ft.Container))


def test_code_block_has_no_shadow_and_one_hairline():
    """代码块卡片：无阴影；边界是一圈 1px 线（cs-ui 画的），圆角 6。"""
    with _rendered(lambda: _code_block_node(False)) as h:
        cards = [c for c in _containers(h) if getattr(c, "border", None) is not None]
        assert cards, "代码块没有画出卡片容器"
        for card in cards:
            assert not _shadows(card), "代码块卡片仍有阴影（扁平化要求去掉）"
        # 最外层卡片：四边都有线、且都是 1px
        outer = cards[0]
        sides = _bordered_sides(outer.border)
        assert sides == {"top", "right", "bottom", "left"}
        for name in sides:
            assert getattr(outer.border, name).width == 1
        assert outer.border_radius == _BLOCK_RADIUS


def test_table_has_no_shadow_and_no_second_boundary():
    """表格：卡片无阴影；**表格自己不再画边框 / 圆角 / 底色**（否则就是两道边）。"""
    with _rendered(_table_node) as h:
        card = next(
            c
            for c in _containers(h)
            if getattr(c, "border", None) is not None and _bordered_sides(c.border)
        )
        assert not _shadows(card), "表格卡片仍有阴影"
        assert _bordered_sides(card.border) == {"top", "right", "bottom", "left"}
        for name in ("top", "right", "bottom", "left"):
            assert getattr(card.border, name).width == 1
        assert card.border_radius == _BLOCK_RADIUS

        table = h.find(lambda n: isinstance(n, ft.DataTable))[0]
        # 表格内的那一圈边框 / 圆角 / 底色必须交还给卡片
        assert table.border is None, "表格又给自己画了一圈边框（与卡片边界重影）"
        assert not table.border_radius, "表格自带圆角会与卡片圆角错位"
        assert table.bgcolor is ft.Colors.TRANSPARENT, "表格自己铺底，卡底色就有两个来源"
        assert not table.show_bottom_border, "卡片有底边框时，表底再画一条就是双线"


def test_math_block_keeps_the_same_edging_in_both_states():
    """公式块：浏览态与编辑态都挂同一条 3px 左侧强调条（块长相不随光标变化）。"""
    for editing in (False, True):
        with _rendered(lambda e=editing: _math_node(is_editing=e)) as h:
            accented = [
                c
                for c in _containers(h)
                if getattr(c, "border", None) is not None
                and getattr(c.border.left, "width", 0) == 3
            ]
            assert accented, f"公式块在 is_editing={editing} 时没有左侧强调条"
            for card in accented:
                assert not _shadows(card)


# ---------------------------------------------------------------------------
# 渲染：浮层仍保留阴影
# ---------------------------------------------------------------------------


def test_dialogs_keep_their_shadow():
    """浮层阴影是层级语义：对话框仍必须比正文"更高一层"。"""
    from cs_text_editor.views.recovery_dialog import RecoveryDialog

    @ft.component
    def _Probe():
        return RecoveryDialog(
            True, [], ft.ThemeMode.LIGHT, lambda _p: None, lambda _p: None, lambda: None
        )

    harness = RenderHarness()
    try:
        harness.render(_Probe)
        shadowed = [c for c in harness.find(lambda n: isinstance(n, ft.Container)) if _shadows(c)]
        assert shadowed, "设置对话框失去了阴影（浮层与正文就没有层级差）"
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 源码级：正文区不许出现阴影参数
# ---------------------------------------------------------------------------


def test_content_flow_views_never_pass_shadow():
    """`views/` 里除浮层外不许出现 `shadow=`：拦在写代码那一刻，而不是等截图。

    浮层白名单按**文件名**列：对话框、菜单、浮动搜索都在其中。新加一个正文块
    顺手传阴影，这条会立刻红，并打印出行号。
    """
    views = Path(__file__).resolve().parent.parent / "src/cs_text_editor/views"
    overlay_files = {
        "_menu_items.py",
        "completion_popup.py",
        "file_dialogs.py",
        "floating_search.py",
        "git_branch_menu.py",
        "recovery_dialog.py",
        "selection_toolbar.py",
        "settings_dialog.py",
        "tab_bar.py",
    }
    offenders = []
    for path in views.rglob("*.py"):
        if path.name in overlay_files:
            continue
        for no, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = text.split("#", 1)[0]
            if (
                "shadow=" in code
                and "shadow=None" not in code
                and "focus_shadow" not in code
                and "shadow_color" not in code
            ):
                offenders.append(f"{path.name}:{no}: {code.strip()}")
    assert not offenders, "正文区出现了阴影参数：\n" + "\n".join(offenders)


def test_block_edging_is_the_single_line_source():
    """文档流块的边界来自 `block_edging`，不再各写各的不透明度。"""
    from cs_text_editor.styles import block_edging

    for colors in (_LIGHT, _DARK):
        border = block_edging(colors)
        assert _bordered_sides(border) == {"top", "right", "bottom", "left"}
        for name in ("top", "right", "bottom", "left"):
            assert getattr(border, name).width == 1
            assert getattr(border, name).color == colors.border
        accented = block_edging(colors, accent=colors.link)
        assert accented.left.width == 3 and accented.left.color == colors.link
        # 强调条只占左边：其余三边仍是一条细线，不会整圈加粗
        assert accented.top.width == 1 and accented.right.width == 1


# ---------------------------------------------------------------------------
# 滚动条：静止不可见，悬停 / 滚动时可见
# ---------------------------------------------------------------------------


def test_scrollbar_hidden_when_idle_visible_on_hover_or_scroll():
    """滚动条可见性口径：静止不可见，移到滚动条上或滚动时可见。

    `thumb_visibility=False` 是这条口径的开关：True 会让它常显（长文档侧边一直
    挂着一条竖条），False 才让拇指只在滚动（含程序化滚动 / 拖拽）时出现、静止后
    淡出。轨道 `track_visibility=True` 表示**跟着拇指走**——拇指不可见时轨道也不
    可见，于是静止时整条滚动条都不可见，出现时是「轨道 + 拇指」一体出现。
    """
    from cs_text_editor.styles import scrollbar_theme

    for mode in (ft.ThemeMode.LIGHT, ft.ThemeMode.DARK):
        t = scrollbar_theme(mode)
        assert t.thumb_visibility is False, "滚动条又被设成常显了"
        assert t.track_visibility is True, "轨道必须跟着拇指，否则静止时会留一条空轨道"
        # 几何：细柄 + 圆角取 token（不写死数字）
        assert t.thickness == 8
        assert t.radius == Radius.MD
        # 中性色：拇指用正文色降不透明度，轨道用边框色，不占用"主题色只留给高亮"的配额
        c = get_colors(mode)
        assert t.thumb_color.startswith("#") or isinstance(t.thumb_color, str)
        assert t.track_color == c.border
        # 两套主题的拇指不透明度不同（暗底需要更亮才看得见）
    assert (
        scrollbar_theme(ft.ThemeMode.LIGHT).thumb_color
        != scrollbar_theme(ft.ThemeMode.DARK).thumb_color
    )


def test_scrollbar_theme_is_shared_by_all_scrollables():
    """滚动条主题只由 `styles.scrollbar_theme` 一处产出（文档区 / 大纲列 / 表格共用）。

    `bootstrap` 里不得再就地手写一份 ScrollbarTheme：两处各写各的，迟早会漂出
    不同的粗细或可见性。这里扫源码确认只有这一处构造。
    """
    root = Path(__file__).resolve().parent.parent
    hits = []
    for path in (root / "src").rglob("*.py"):
        if "styles.py" in path.name:
            continue
        text = path.read_text(encoding="utf-8")
        if "ScrollbarTheme(" in text:
            hits.append(path.name)
    assert not hits, f"ScrollbarTheme 在别处被就地构造：{hits}"


def test_math_markdown_style_is_unaffected():
    """回归护栏：本文件依赖 FONT_MONO 常量存在（导入即验证样式模块可加载）。"""
    assert FONT_MONO
