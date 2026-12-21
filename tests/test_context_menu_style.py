"""右键上下文菜单的视觉语言护栏：菜单项统一工厂 / 紧凑比例 / 危险项可辨。

背景：右键菜单此前各写各的 ``ui.PopupMenuItem``，落到 Flet 默认样式——48px 行高、
粗大图标、没有统一的字号与间距，菜单又高又散；标签右键菜单（cs-ui AdvancedTabs）
却是 32px 行高的紧凑桌面菜单，两套比例并存。本轮把菜单项收敛到
``views/_menu_items.py``（行高 32 / 图标 16 / 14 号字 / 8 间距 / 8px 分隔 /
危险动作红字红图标），本文件守护这两件事：

1. 工厂产出的菜单项比例正确（紧凑、字体走 cs-ui 配置、危险 / 禁用 / 勾选态可辨）；
2. 各面板的右键菜单真的走了工厂，且不允许再出现裸 ``ui.PopupMenuItem(...)``
   （源码级扫描，防止新菜单又退回默认样式）。
"""

from __future__ import annotations

import re
from pathlib import Path

import ui

from cs_markdown_editor.styles import FONT_MAIN, FONT_MAIN_FALLBACK
from cs_markdown_editor.views import _widgets
from cs_markdown_editor.views._menu_items import (
    ICON_GAP,
    ICON_SIZE,
    ITEM_CONTENT_WIDTH,
    ITEM_FONT_SIZE,
    ITEM_HEIGHT,
    ITEM_PAD_H,
    MENU_WIDTH,
    SEPARATOR_HEIGHT,
    SEPARATOR_INSET,
    clamp_menu_position,
    is_separator,
    item_label,
    menu_item,
    menu_panel,
    menu_separator,
)

ROOT = Path(__file__).resolve().parent.parent
VIEWS = ROOT / "src" / "cs_markdown_editor" / "views"


def _row_text(item) -> ui.Text:
    return item.content.controls[-1]


# ---------------------------------------------------------------------------
# 1. 工厂：紧凑桌面菜单比例
# ---------------------------------------------------------------------------


def test_menu_item_is_compact_desktop_row():
    """菜单项 = 32 行高 / 16 图标 / 14 号字 / 8 间距，字体走 cs-ui 配置。"""
    item = menu_item("打开", icon=ui.Icons.OPEN_IN_NEW, on_click=lambda e: None)

    assert item.height == ITEM_HEIGHT == 32
    assert item.padding == ui.Padding.symmetric(horizontal=ITEM_PAD_H, vertical=0)
    assert item.mouse_cursor == ui.MouseCursor.CLICK
    assert item.on_click is not None
    assert isinstance(item.content, ui.Row)
    assert item.content.spacing == ICON_GAP
    assert item.content.tight is True
    # 定宽行内容：整个菜单面板因此与标签右键菜单同宽（212），不随最长项忽宽忽窄
    assert ITEM_PAD_H == 8
    assert MENU_WIDTH == 212
    assert ITEM_CONTENT_WIDTH == MENU_WIDTH - 2 * 4 - 2 * ITEM_PAD_H == 188
    assert item.content.width == ITEM_CONTENT_WIDTH

    icon, text = item.content.controls
    assert isinstance(icon, ui.Icon)
    assert icon.size == ICON_SIZE == 16
    assert icon.color == ui.Colors.ON_SURFACE_VARIANT  # 图标比文字轻一档
    assert isinstance(text, ui.Text)
    assert text.value == "打开"
    assert item_label(item) == "打开"
    assert text.size == ITEM_FONT_SIZE == 14
    assert text.font_family == FONT_MAIN
    # cs-ui 字体配置 = 族名 + 回退链；不回退链中文会落到 Flutter 兜底字体
    assert text.font_family_fallback == FONT_MAIN_FALLBACK
    assert text.color == ui.Colors.ON_SURFACE
    assert text.max_lines == 1
    assert text.overflow == ui.TextOverflow.ELLIPSIS


def test_menu_item_danger_uses_error_color():
    """删除类动作：文字与图标同取错误色（一眼可辨）。"""
    item = menu_item("删除", icon=ui.Icons.DELETE_OUTLINE, danger=True)
    icon, text = item.content.controls
    assert text.color == ui.Colors.ERROR
    assert icon.color == ui.Colors.ERROR
    assert text.value == "删除"


def test_menu_item_disabled_is_greyed_and_not_clickable():
    """禁用项：退到禁用层、不绑点击、不显手型光标。"""
    item = menu_item(
        "撤销上一次提交",
        icon=ui.Icons.UNDO,
        disabled=True,
        on_click=lambda e: None,
    )
    assert item.disabled is True
    assert item.on_click is None
    assert item.mouse_cursor is None
    icon, text = item.content.controls
    assert text.color == ui.disabled_layer()
    assert icon.color == ui.disabled_layer()


def test_menu_item_checked_slot_keeps_text_left_edges_aligned():
    """选项类菜单：选中显主色对勾，未选中留等宽空位（同菜单文字左缘对齐）。"""
    on = menu_item("居中", checked=True)
    off = menu_item("左对齐", checked=False)

    for item in (on, off):
        # 勾选槽位占首列（尺寸恒为图标尺寸）→ 两行文字起点一致
        first = item.content.controls[0]
        if isinstance(first, ui.Icon):
            assert first.icon == ui.Icons.CHECK_ROUNDED
            assert first.color == ui.Colors.PRIMARY
            assert first.size == ICON_SIZE
        else:
            assert first.width == ICON_SIZE and first.height == ICON_SIZE

    assert isinstance(on.content.controls[0], ui.Icon)
    assert not isinstance(off.content.controls[0], ui.Icon)
    # 工厂不带 Material 的 checked 字段（那会让选中 / 未选中缩进不一致）
    assert on.checked is None and off.checked is None


def test_menu_separator_is_compact_hairline():
    """分隔线：8px 高（与标签菜单同档）、1px 发丝居中 + 左右 8px 缩进、不可点。

    不用 content=None（客户端会画固定 16px 的 PopupMenuDivider）。
    """
    sep = menu_separator()
    assert is_separator(sep)
    assert sep.height == SEPARATOR_HEIGHT == 8
    assert sep.disabled is True
    assert sep.on_click is None
    assert item_label(sep) == ""
    # 自绘发丝：外层定高 8、居中，内层 1px 线；左右各 8 缩进（与标签菜单 Divider 一致）
    outer = sep.content
    assert isinstance(outer, ui.Container)
    assert outer.height == SEPARATOR_HEIGHT
    assert outer.alignment == ui.Alignment.CENTER
    assert outer.padding == ui.Padding.symmetric(horizontal=SEPARATOR_INSET)
    line = outer.content
    assert isinstance(line, ui.Container)
    assert line.height == 1
    assert line.bgcolor == ui.Colors.OUTLINE_VARIANT


# ---------------------------------------------------------------------------
# 1b. 面板外观：原生弹出菜单主题与标签右键菜单同一套浮层语言
# ---------------------------------------------------------------------------


def test_popup_menu_theme_mirrors_tab_menu_panel():
    """原生右键菜单的面板主题 = 标签右键菜单那套浮层 token。

    标签菜单（cs-ui AdvancedTabs 自绘）：SURFACE_CONTAINER_LOWEST 底 + 1px
    OUTLINE_VARIANT 发丝边 + Radius.LG 圆角 + elevation 3 + 4px 内边距 + 行圆角
    Radius.MD。文件树 / 表格 / 图片等原生 ContextMenu 不给主题就落到 Material
    默认（灰底方角无描边）——两套菜单并排像两个软件。
    """
    from cs_markdown_editor.styles import MENU_PANEL_PAD, Radius, popup_menu_theme

    t = popup_menu_theme()
    assert t.color == ui.Colors.SURFACE_CONTAINER_LOWEST
    assert t.elevation == 3
    shape = t.shape
    assert isinstance(shape, ui.RoundedRectangleBorder)
    assert shape.radius == Radius.LG
    assert shape.side == ui.BorderSide(1, ui.Colors.OUTLINE_VARIANT)
    assert t.border_radius == Radius.MD
    # 面板内边距 4：与标签菜单 MENU_PAD 同档（图标距面板左缘 4 + 8 = 12）
    assert MENU_PANEL_PAD == 4
    assert t.menu_padding == ui.Padding.symmetric(
        vertical=MENU_PANEL_PAD, horizontal=MENU_PANEL_PAD
    )
    # 没自带样式的菜单文案与菜单项同字体 / 同号（14 号正文）
    style = t.label_text_style
    assert style.size == ITEM_FONT_SIZE
    assert style.color == ui.Colors.ON_SURFACE
    assert style.font_family == FONT_MAIN


def test_popup_menu_theme_is_wired_into_page_themes():
    """明暗两套 page 主题都装上 popup_menu_theme（否则原生右键菜单回到 Material 默认）。

    只由 `styles.popup_menu_theme` 一处产出：bootstrap 里不得就地手写 PopupMenuTheme。
    """
    root = Path(__file__).resolve().parent.parent
    hits = []
    for path in (root / "src").rglob("*.py"):
        if path.name == "styles.py":
            continue
        text = path.read_text(encoding="utf-8")
        if "PopupMenuTheme(" in text:
            hits.append(path.name)
    assert not hits, f"PopupMenuTheme 在别处被就地构造：{hits}"

    boot = (root / "src" / "cs_markdown_editor" / "bootstrap.py").read_text(encoding="utf-8")
    assert boot.count("popup_menu_theme=popup_menu_theme()") == 2, (
        "page.theme 与 page.dark_theme 都要装上 popup_menu_theme"
    )


# ---------------------------------------------------------------------------
# 2. 各面板的右键菜单真的走了工厂（不是只看工厂自己的单元测试）
# ---------------------------------------------------------------------------


def test_sidebar_file_menu_is_compact_and_marks_delete_danger():
    actions: list[tuple[str, str]] = []
    path = "C:/proj/a.md"
    items = _widgets.file_context_items(
        path, False, lambda action, p: actions.append((action, p))
    )
    rows = [i for i in items if not is_separator(i)]
    seps = [i for i in items if is_separator(i)]

    labels = [item_label(i) for i in rows]
    assert labels[0] == "打开" and labels[-1] == "删除", labels
    assert "新建文件" in labels and "重命名" in labels

    # 每一项都是工厂产出的紧凑行（行高 / 成员一致），且全部带图标
    assert all(i.height == ITEM_HEIGHT for i in rows)
    assert all(isinstance(i.content.controls[0], ui.Icon) for i in rows)
    assert all(i.content.controls[-1].size == ITEM_FONT_SIZE for i in rows)
    assert all(s.height == SEPARATOR_HEIGHT for s in seps)
    assert len(seps) >= 3, "文件菜单至少三处分隔（比较 / 新建 / 路径 / 重命名）"

    # 删除是危险项：红字；其余项不是
    assert _row_text(rows[-1]).color == ui.Colors.ERROR
    assert _row_text(rows[0]).color == ui.Colors.ON_SURFACE

    # 回调仍正常（菜单只是换了皮，动作不变）
    rows[0].on_click(None)
    assert actions == [("open", path)]


def test_sidebar_folder_menu_is_compact():
    """文件夹菜单：无「比较 / 创建副本」项，其余与文件菜单同一套紧凑样式。"""
    items = _widgets.file_context_items(
        "C:/proj/dir", True, lambda action, path: None
    )
    rows = [i for i in items if not is_separator(i)]
    labels = [item_label(i) for i in rows]
    assert "选择以进行比较" not in labels
    assert "创建副本" not in labels
    assert "重命名" in labels and "删除" in labels
    assert all(i.height == ITEM_HEIGHT for i in rows)


def test_blank_area_menu_is_compact():
    """工作区空白区右键菜单：同一工厂比例 + 紧凑分隔（纯条目工厂，按需构建）。"""
    items = _widgets.blank_context_items("C:/proj", lambda action, path: None)
    rows = [i for i in items if not is_separator(i)]
    labels = [item_label(i) for i in rows]
    assert labels == ["新建文件", "新建文件夹", "复制路径", "打开文件位置"], labels
    assert all(i.height == ITEM_HEIGHT for i in rows)
    assert all(isinstance(i.content.controls[0], ui.Icon) for i in rows)
    assert all(s.height == SEPARATOR_HEIGHT for s in items if is_separator(s))


def test_git_more_menu_is_compact():
    """Git 面板 ⋯ 菜单（PopupMenuButton）：同样走工厂比例。"""
    from cs_markdown_editor.views.git_panel import _more_menu

    actions = {
        "undo_commit": lambda: None,
        "refresh": lambda: None,
        "abort_operation": lambda: None,
        "init_repo": lambda: None,
    }
    btn = _more_menu({}, actions, None, lambda v: None)
    rows = [i for i in btn.items if not is_separator(i)]
    assert rows, "Git 更多菜单不应为空"
    assert all(i.height == ITEM_HEIGHT for i in rows)
    assert all(i.content.controls[-1].size == ITEM_FONT_SIZE for i in rows)
    # 无仓库时「撤销上一次提交」置灰（禁用层 + 不绑点击）
    undo = next(i for i in rows if item_label(i) == "撤销上一次提交")
    assert undo.disabled is True and undo.on_click is None


# ---------------------------------------------------------------------------
# 2b. 页面浮层面板（文件功能区，与 cs-ui 标签右键菜单同款版面）
# ---------------------------------------------------------------------------


def test_overlay_menu_panel_mirrors_tab_menu_metrics():
    """浮层面板 = 标签右键菜单同款卡片：212 宽 / 圆角 8 / 发丝边 / 轻阴影 / 4px 内边距。

    行高 32 / 分隔 8 与原生菜单共用同一批条目工厂（行高按条目实际高度累加）。
    """
    from cs_markdown_editor.styles import Radius

    items = [
        menu_item("打开", icon=ui.Icons.OPEN_IN_NEW, on_click=lambda e: None),
        menu_separator(),
        menu_item("删除", icon=ui.Icons.DELETE_OUTLINE, danger=True,
                  on_click=lambda e: None),
    ]
    panel, height = menu_panel(items)

    assert panel.width == MENU_WIDTH == 212
    assert panel.bgcolor == ui.Colors.SURFACE_CONTAINER_LOWEST
    assert panel.border_radius == Radius.LG
    assert panel.border == ui.Border.all(1, ui.Colors.OUTLINE_VARIANT)
    assert panel.padding == ui.Padding.symmetric(
        vertical=4, horizontal=4
    )
    assert isinstance(panel.shadow, ui.BoxShadow)
    assert panel.shadow.blur_radius == 6
    assert panel.shadow.offset == ui.Offset(0, 2)

    col = panel.content
    assert isinstance(col, ui.Column)
    assert col.spacing == 0 and col.tight is True
    rows = col.controls
    assert len(rows) == 3

    # 普通行：204 宽（面板 212 − 内边距 8）、32 行高、圆角 6、行内边距 8 + 内容 188
    row = rows[0]
    assert row.width == MENU_WIDTH - 2 * 4 == 204
    assert row.height == ITEM_HEIGHT
    assert row.border_radius == Radius.MD
    assert row.padding == ui.Padding.symmetric(horizontal=ITEM_PAD_H, vertical=0)
    assert row.ink is True
    assert row.on_click is not None
    assert row.content.width == ITEM_CONTENT_WIDTH == 188
    assert item_label(items[0]) == "打开"

    # 分隔线：8px 高、左右 8 缩进、1px 发丝
    sep = rows[1]
    assert sep.height == SEPARATOR_HEIGHT
    assert sep.width == 204
    assert sep.padding == ui.Padding.symmetric(horizontal=SEPARATOR_INSET)
    assert sep.content.height == 1
    assert sep.content.bgcolor == ui.Colors.OUTLINE_VARIANT
    assert sep.on_click is None

    # 总高 = 上下内边距 + 两行 32 + 一分隔 8
    assert height == 2 * 4 + 2 * ITEM_HEIGHT + SEPARATOR_HEIGHT


def test_overlay_menu_panel_on_pick_and_disabled():
    """浮层行点击经 on_pick(item, e) 统一上抛；禁用项不可点、无回弹。"""
    picked: list = []
    items = [
        menu_item("打开", icon=ui.Icons.OPEN_IN_NEW, on_click=lambda e: None),
        menu_item("撤销", icon=ui.Icons.UNDO, disabled=True, on_click=lambda e: None),
    ]
    panel, _height = menu_panel(items, on_pick=lambda item, e: picked.append(item_label(item)))
    rows = panel.content.controls
    evt = object()
    rows[0].on_click(evt)
    assert picked == ["打开"]
    assert rows[1].on_click is None
    assert rows[1].ink is False


def test_clamp_menu_position_pulls_back_within_margin():
    """菜单贴边放不下时向回缩，保留 8px 边距；页面尺寸未知时原样返回。"""
    # 右侧 / 下方都放不下 → 夹到 page - menu - margin
    assert clamp_menu_position(495, 595, 500, 600, 212, 360) == (280.0, 232.0)
    # 左 / 上越过边距 → 至少留 8px
    assert clamp_menu_position(1, 2, 800, 600, 212, 360) == (8.0, 8.0)
    # 空间足够 → 贴着指针
    assert clamp_menu_position(100, 120, 800, 600, 212, 360) == (100.0, 120.0)
    # 页面尺寸未知（首帧 0）→ 原样返回
    assert clamp_menu_position(50, 60, 0, 0, 212, 360) == (50.0, 60.0)


# ---------------------------------------------------------------------------
# 3. 源码级扫描：禁止绕过工厂再退回 Flet 默认菜单项
# ---------------------------------------------------------------------------

_ALLOWED_FILES = {VIEWS / "_menu_items.py"}
_RAW_ITEM_RE = re.compile(r"\b(?:ui|ft)\.PopupMenuItem\s*\(")


def test_no_raw_popup_menu_item_outside_factory():
    """除 ``_menu_items.py`` 外，views 下不得直接构造 ``ui.PopupMenuItem(...)``。

    直接构造 = 退回 Flet 默认 48px 行高 / 无统一字号 / 无危险色，菜单视觉又散了。
    新菜单请调 ``menu_item`` / ``menu_separator``。
    """
    offenders: list[str] = []
    for path in sorted(VIEWS.rglob("*.py")):
        if path in _ALLOWED_FILES:
            continue
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if _RAW_ITEM_RE.search(code):
                offenders.append(f"{path.relative_to(ROOT)}:{no}: {code.strip()}")
    assert not offenders, (
        "右键菜单项请统一走 views._menu_items.menu_item / menu_separator：\n"
        + "\n".join(offenders)
    )
