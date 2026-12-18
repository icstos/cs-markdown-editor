"""右键上下文菜单的视觉语言护栏：菜单项统一工厂 / 紧凑比例 / 危险项可辨。

背景：右键菜单此前各写各的 ``ui.PopupMenuItem``，落到 Flet 默认样式——48px 行高、
粗大图标、没有统一的字号与间距，菜单又高又散；标签右键菜单（cs-ui AdvancedTabs）
却是 32px 行高的紧凑桌面菜单，两套比例并存。本轮把菜单项收敛到
``views/_menu_items.py``（行高 32 / 图标 16 / 14 号字 / 8 间距 / 9px 分隔 /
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
    ITEM_FONT_SIZE,
    ITEM_HEIGHT,
    ITEM_PAD_H,
    SEPARATOR_HEIGHT,
    item_label,
    menu_item,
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


def test_menu_separator_is_compact_and_contentless():
    """分隔线：content=None（客户端画 PopupMenuDivider），9px 紧凑高度。"""
    sep = menu_separator()
    assert sep.content is None
    assert sep.height == SEPARATOR_HEIGHT == 9
    assert sep.on_click is None
    assert item_label(sep) == ""


# ---------------------------------------------------------------------------
# 2. 各面板的右键菜单真的走了工厂（不是只看工厂自己的单元测试）
# ---------------------------------------------------------------------------


def test_sidebar_file_menu_is_compact_and_marks_delete_danger():
    actions: list[tuple[str, str]] = []
    path = "C:/proj/a.md"
    menu = _widgets._wrap_context_menu(
        ui.Container(), path, False, lambda action, p: actions.append((action, p))
    )
    items = menu.secondary_items
    rows = [i for i in items if i.content is not None]
    seps = [i for i in items if i.content is None]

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
    menu = _widgets._wrap_context_menu(
        ui.Container(), "C:/proj/dir", True, lambda action, path: None
    )
    rows = [i for i in menu.secondary_items if i.content is not None]
    labels = [item_label(i) for i in rows]
    assert "选择以进行比较" not in labels
    assert "创建副本" not in labels
    assert "重命名" in labels and "删除" in labels
    assert all(i.height == ITEM_HEIGHT for i in rows)


def test_blank_area_menu_is_compact():
    """工作区空白区右键菜单：同一工厂比例 + 紧凑分隔。"""
    holder = _widgets._wrap_blank_context_menu(
        ui.Container(), "C:/proj", lambda action, path: None, None, {}
    )[1]
    items = holder.items
    rows = [i for i in items if i.content is not None]
    labels = [item_label(i) for i in rows]
    assert labels == ["新建文件", "新建文件夹", "复制路径", "打开文件位置"], labels
    assert all(i.height == ITEM_HEIGHT for i in rows)
    assert all(isinstance(i.content.controls[0], ui.Icon) for i in rows)
    assert all(s.height == SEPARATOR_HEIGHT for s in items if s.content is None)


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
    rows = [i for i in btn.items if i.content is not None]
    assert rows, "Git 更多菜单不应为空"
    assert all(i.height == ITEM_HEIGHT for i in rows)
    assert all(i.content.controls[-1].size == ITEM_FONT_SIZE for i in rows)
    # 无仓库时「撤销上一次提交」置灰（禁用层 + 不绑点击）
    undo = next(i for i in rows if item_label(i) == "撤销上一次提交")
    assert undo.disabled is True and undo.on_click is None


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
