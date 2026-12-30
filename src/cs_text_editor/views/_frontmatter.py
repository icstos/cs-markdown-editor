"""YAML 前置元数据（frontmatter）的渲染与解析。

从 views/line_view.py 迁出：这是行渲染分支里最大的一块（原 612 行），
与其它行类型无关，且 `tests/test_frontmatter*.py` 已直接测试其中的纯函数。

对外接口：
- `render_frontmatter(...)`：Obsidian 风格可编辑属性卡片
- `parse_yaml_pairs` / `pairs_to_yaml`：纯函数（扁平 key: value 解析与回写）
- `drag_src_idx` / `reorder_pairs`：拖拽重排的属性行工具
"""

import re
from collections.abc import Callable

import ui

from cs_text_editor.models.document import Line
from cs_text_editor.services.clipboard import (
    copy_code_to_clipboard,
    copy_text_to_clipboard,
    paste_row_from_clipboard,
)
from cs_text_editor.services.frontmatter import (
    BOOL_FIELDS,
    MULTI_FIELDS,
    SUMMARY_FIELD_SEP,
    TIME_FIELDS,
    format_bool_value,
    format_multi_value,
    parse_bool_value,
    parse_multi_value,
    summary_segments,
    summary_text,
)
from cs_text_editor.styles import (
    FONT_MAIN,
    FONT_MAIN_FALLBACK,
    FONT_MONO,
    FONT_MONO_FALLBACK,
    Radius,
    Spacing,
    _current_colors,
    block_edging,
    only_border,
)
from cs_text_editor.utils.line_index import LineIndex
from cs_text_editor.views import _block_frame
from cs_text_editor.views._menu_items import menu_item, menu_separator

# 前置元数据属性行拖拽分组（避免与其他 Draggable 冲突）
_FM_DRAG_GROUP = "frontmatter-rows"

# cs-ui 字体配置 = 族名 + 回退链（FONT_*_FALLBACK 取自 ui.core.fonts）。
# 卡片里显式写了 font_family 的文本/输入框/样式一律成对带上回退链。
# 另：cs-ui 的等宽族（JetBrains Mono）**不含 CJK 字形**，中文会走系统回退（微软雅黑/
# 苹方），而不是 cs-ui 随包的普惠体——属性卡的键名/值大部分是中文，因此中文文本一律用
# cs-ui 正文字体族（FONT_MAIN），只有纯 ASCII 的结构化值（数字/布尔/英文数组）才用等宽。
_FACE_FALLBACK: dict[str, list[str]] = {
    FONT_MAIN: FONT_MAIN_FALLBACK,
    FONT_MONO: FONT_MONO_FALLBACK,
}


def _face(family: str) -> dict:
    """cs-ui 字体配置 → 文本控件 / TextStyle 关键字（font_family + fallback）。"""
    return {"font_family": family, "font_family_fallback": _FACE_FALLBACK.get(family)}


def _header_icon_button(
    icon: str, tooltip: str, color: str, on_click: Callable
) -> ui.Control:
    """头部图标按钮：定尺寸 Container（ft.IconButton 固有高 40，压缩无效）。"""
    return ui.Container(
        width=22,
        height=22,
        border_radius=Radius.SM,
        alignment=ui.Alignment.CENTER,
        ink=True,
        tooltip=tooltip,
        on_click=on_click,
        content=ui.Icon(icon, size=13, color=color),
    )


# 类型/标签/系列 多选下拉框宽度（属性值列内左对齐）
_PRESET_SELECT_WIDTH = 280


@ui.component
def _PresetMultiSelect(
    options: list[str],
    value: list[str],
    width: int,
    on_change: Callable[[list[str]], None],
) -> ui.Control:
    """属性卡里的多选下拉框（cs-ui MultiSelect），跨渲染保留展开态。

    MultiSelect 实例由 use_memo 缓存（否则每次渲染新建对象，选中一项就会
    收起面板，多选变成“点一次开一次”）。外部文档值变化（撤销/重做/对侧
    视图编辑）时，use_effect 把新值/新选项同步进实例并 notify。

    on_change 通过 ref 取最新回调：父级每次渲染都会新建闭包（其行索引会变），
    而缓存里的实例只持有首渲染时创建的转发函数。
    """
    # use_ref 对 callable 初值会调用一次（取其返回值）——用 lambda 包一层
    handler_ref = ui.use_ref(lambda: on_change)
    handler_ref.current = on_change

    def _emit(values: list[str]) -> None:
        handler_ref.current(values)

    ms = ui.use_memo(
        lambda: ui.MultiSelect(
            options=list(options),
            value=list(value),
            width=width,
            placeholder="未选择",
            panel_height=220,
            on_change=_emit,
        ),
        [],
    )

    def _sync() -> None:
        opts = list(options)
        vals = list(value)
        changed = False
        if ms.options != opts:
            ms.options = opts
            changed = True
        if ms.value != vals:
            ms.value = vals
            changed = True
        if changed:
            ms.notify()  # type: ignore[attr-defined]

    ui.use_effect(_sync, [tuple(options), tuple(value)])
    return ms.ui()

def render_frontmatter(
    line: Line,
    line_index: LineIndex,
    base: int,
    content_width: float | None,
    clipboard_ref: ui.Ref | None,
    on_change_code: Callable[[int, str], None] | None,
    on_code_focus: Callable[[int], None] | None,
    on_code_blur: Callable[[int], None] | None,
    code_field_ref: ui.Ref | None,
    is_current_line: bool,
    is_flash: bool = False,
    on_line_size_change: Callable[[float], None] | None = None,
    diff_mark: str | None = None,
    presets: dict[str, list[str]] | None = None,
    collapsed_by_default: bool = True,
    pad_extra: tuple[float, float] = (0.0, 0.0),
) -> ui.Control:
    """YAML 前置元数据渲染（Obsidian 风格可编辑属性表格）。

    渲染态：键值对表格化展示，键/值均为 TextField 可直接编辑。
    整体卡片式带浅色背景和左侧彩色边框，可折叠/展开。
    增删改：底部"+"新增行，每行右侧"×"删除行，键/值 TextField 实时编辑。

    交互：
    - 键/值 TextField 直接编辑 → 实时序列化为 YAML 写回文档
    - 底部"添加属性"按钮 → 新增空属性行
    - 每行"×"按钮 → 删除该行
    - 折叠按钮 → 切换折叠/展开（折叠时显示类型/标签/系列/短链接的一行紧凑摘要）
    - 复制按钮 → 复制原始 YAML 文本

    line_index：行 → 当前行号。所有写回文档 / 聚焦回调都在**事件时刻**现查
    （`_li()`）——前置元数据控件按行身份复用，行号会因上方插入一行而漂移。
    on_line_size_change：本行实测高度上报，签名 `(height)`（同上：行号不在控件里）。
    presets：类型 / 标签 / 系列 三个多选字段的预置选项（设置 frontmatter_presets）。
    collapsed_by_default：默认是否收起（设置 frontmatter_collapsed）；用户点折叠按钮
    后以手动选择为准，设置改变时清掉手动覆盖、所有卡片跟随新默认。
    """
    c = _current_colors()

    def _li() -> int:
        idx = line_index.of(line)
        return 0 if idx is None else idx


    content = line.segments[0].text if line.segments else ""
    page = ui.context.page
    is_dark = page is not None and page.theme_mode == ui.ThemeMode.DARK

    # 语义化数据类型颜色（科学区分 YAML 值类型，亮/暗主题各自适配）
    # 取色原则：每种类型一个固定色相，亮暗模式仅调整明度/饱和度
    if is_dark:
        _type_colors = {
            "bool": "#6BA0F5",  # 柔蓝（真/假：逻辑值）
            "number": "#65C292",  # 柔薄荷绿（数值）
            "date": "#DD9658",  # 柔琥珀橙（日期时间）
            "array": "#B08FD8",  # 柔丁香紫（列表/字典）
            "null": "#8B939E",  # 中性灰（空值）
            "string": "#E6EDF3",  # 主文本色（字符串）
        }
        _key_color = "#75A4F0"  # 柔雾蓝（键名 + 标题，突出属性标识）
    else:
        _type_colors = {
            "bool": "#1677FF",  # Ant Design 蓝（逻辑值）
            "number": "#0E7C66",  # 深青绿（数值）
            "date": "#B54708",  # 焦糖橙（日期时间）
            "array": "#6B5B95",  # 雅致紫（列表/字典）
            "null": "#8A919E",  # 中性灰（空值）
            "string": "#1F2329",  # 主文本色（字符串）
        }
        _key_color = "#1A4480"  # 深海军蓝（键名 + 标题，权威标识）

    # ---- 状态 ----
    copied, set_copied = ui.use_state(False)
    # 折叠态：None = 未手动切换（跟随设置默认 collapsed_by_default）；
    # 点折叠按钮后记下手动选择；设置项变化时清掉覆盖，所有卡片跟随新默认。
    collapsed_override, set_collapsed_override = ui.use_state(None)
    is_collapsed = (
        collapsed_by_default if collapsed_override is None else collapsed_override
    )

    def _sync_default_collapse() -> None:
        if collapsed_override is not None:
            set_collapsed_override(None)

    ui.use_effect(_sync_default_collapse, [collapsed_by_default])
    # 复制/剪切的行缓冲（内部粘贴源，跨渲染保留）
    copied_row, set_copied_row = ui.use_state(None)
    # 拖拽悬停目标行索引（-1=无），用于合法目标高亮
    drop_hover, set_drop_hover = ui.use_state(-1)

    # ---- 解析键值对 ----
    pairs = parse_yaml_pairs(content) if content else []

    # ---- 复制按钮 ----
    copy_btn = _header_icon_button(
        ui.Icons.CHECK if copied else ui.Icons.CONTENT_COPY,
        "已复制" if copied else "复制 YAML",
        ui.Colors.GREEN if copied else c.muted,
        lambda e, txt=content: (
            page.run_task(copy_code_to_clipboard, clipboard_ref, txt, set_copied)
            if page is not None and not copied
            else None
        ),
    )

    # ---- 折叠按钮 ----
    collapse_btn = _header_icon_button(
        ui.Icons.EXPAND_MORE if is_collapsed else ui.Icons.EXPAND_LESS,
        "展开" if is_collapsed else "折叠",
        c.muted,
        lambda e: set_collapsed_override(not is_collapsed),
    )

    # ---- 头部工具栏 ----
    header = ui.Row(
        controls=[
            ui.Icon(ui.Icons.DATA_OBJECT, size=14, color=_key_color),
            ui.Text(
                value="元数据",
                size=11,
                color=_key_color,
                weight=ui.FontWeight.W_600,
                **_face(FONT_MAIN),
            ),
            ui.Container(expand=True),
            ui.Container(
                content=ui.Text(
                    value=f"{len(pairs)} 项" if pairs else "空",
                    size=10,
                    color=c.muted,
                    **_face(FONT_MAIN),
                ),
                bgcolor=ui.Colors.with_opacity(0.06, c.text),
                padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=2),
                border_radius=Radius.SM,
            ),
            copy_btn,
            collapse_btn,
        ],
        spacing=Spacing.SM,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )

    # ---- 可编辑属性表格 ----
    _HANDLE_WIDTH = 22  # 拖拽把手列宽度
    _KEY_COL_WIDTH = 140  # 键列固定宽度
    _MORE_BTN_WIDTH = 30  # 行操作菜单（⋮）列宽度
    _DEL_BTN_WIDTH = 32  # 删除按钮列宽度

    # 编辑态键值对列表：本地 state 管理实时编辑，变化时序列化写回文档
    editing_pairs, set_editing_pairs = ui.use_state(
        [list(p) for p in pairs] if pairs else []
    )

    # 文档内容外部变更（撤销/重做/拆分视口对侧编辑/外部重载）时同步本地编辑态：
    # 否则撤销后表格仍显示修改前的旧内容，Ctrl+Z 看似失效。
    # 仅当文档内容与当前编辑态序列化不一致时才重置，避免打断正在输入的内容
    # （含键为空尚未写入文档的待定行），也不会与自身 _commit_pairs 写回产生回路。
    def _sync_editing_pairs() -> None:
        if content == pairs_to_yaml(editing_pairs):
            return
        set_editing_pairs([list(p) for p in pairs] if pairs else [])

    ui.use_effect(_sync_editing_pairs, [content])

    def _value_style(val: str) -> tuple[str, str]:
        """根据值内容推断 (color, font_family)。

        语义化数据类型着色：
        布尔值 → 蓝；数字 → 绿；日期 → 橙；列表/字典 → 紫；空 → 灰；字符串 → 主文本色。
        字体一律取自 cs-ui：含中文的值用正文字体族（普惠体），只有纯 ASCII 的结构化
        值（数字/布尔/英文数组）才用等宽族（JetBrains Mono 无 CJK 字形）。
        """
        if not val:
            return _type_colors["null"], FONT_MAIN
        # 字体按内容选：纯 ASCII 的结构化值才用等宽族；含中文一律正文字体族
        # （JetBrains Mono 无 CJK 字形，用它会回退到系统字体而非 cs-ui 普惠体）。
        ascii_font = FONT_MONO if val.isascii() else FONT_MAIN
        vl = val.lower()
        if vl in ("true", "false", "yes", "no", "null", "~", "none"):
            return _type_colors["bool"], ascii_font
        stripped = val.replace(".", "").replace("-", "")
        if stripped.isdigit():
            return _type_colors["number"], ascii_font
        if re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}", val):
            return _type_colors["date"], FONT_MAIN
        if val.startswith("[") or val.startswith("{"):
            return _type_colors["array"], ascii_font
        return _type_colors["string"], FONT_MAIN

    def _commit_pairs(new_pairs: list[list[str]]) -> None:
        """把编辑后的键值对序列化为 YAML 写回文档。

        跳过键为空的行（避免 YAML 语法错误）；过滤后全空则写空串。
        """
        yaml_text = pairs_to_yaml(new_pairs)
        if on_change_code is not None:
            on_change_code(_li(), yaml_text)

    def _on_key_change(idx: int, new_key: str) -> None:
        """键 TextField 输入变化：更新本地 state 并写回文档。"""
        new_pairs = [list(p) for p in editing_pairs]
        if idx < len(new_pairs):
            new_pairs[idx][0] = new_key
        else:
            new_pairs.append([new_key, ""])
        set_editing_pairs(new_pairs)
        _commit_pairs(new_pairs)

    def _on_value_change(idx: int, new_val: str) -> None:
        """值 TextField 输入变化：更新本地 state 并写回文档。"""
        new_pairs = [list(p) for p in editing_pairs]
        if idx < len(new_pairs):
            new_pairs[idx][1] = new_val
        else:
            new_pairs.append(["", new_val])
        set_editing_pairs(new_pairs)
        _commit_pairs(new_pairs)

    def _add_row() -> None:
        """新增空属性行。"""
        new_pairs = [list(p) for p in editing_pairs]
        new_pairs.append(["", ""])
        set_editing_pairs(new_pairs)
        # 不立即 commit：键为空的行不写入 YAML，等用户输入键后再写

    def _delete_row(idx: int) -> None:
        """删除指定属性行。"""
        new_pairs = [list(p) for p in editing_pairs]
        if 0 <= idx < len(new_pairs):
            new_pairs.pop(idx)
        set_editing_pairs(new_pairs)
        _commit_pairs(new_pairs)

    # ---- 行操作：复制 / 剪切 / 粘贴 / 删除（右键菜单 + ⋮ 按钮共用）----

    def _row_text(idx: int) -> str:
        """行序列化文本（"key: value"，用于系统剪贴板）。"""
        if not (0 <= idx < len(editing_pairs)):
            return ""
        p = editing_pairs[idx]
        return f"{p[0]}: {p[1]}" if p[0] else ""

    def _copy_row(idx: int) -> None:
        """复制行：写入内部缓冲区 + 系统剪贴板。"""
        if not (0 <= idx < len(editing_pairs)):
            return
        pair = editing_pairs[idx]
        set_copied_row((pair[0], pair[1]))
        if page is not None:
            page.run_task(copy_text_to_clipboard, clipboard_ref, _row_text(idx))

    def _cut_row(idx: int) -> None:
        """剪切行：复制 + 删除。"""
        _copy_row(idx)
        _delete_row(idx)

    def _paste_row(idx: int) -> None:
        """在 idx 行之后插入一行：优先内部缓冲区（本会话复制），否则读系统剪贴板。"""

        def _insert(k: str, v: str) -> None:
            new_pairs = [list(p) for p in editing_pairs]
            insert_at = min(idx + 1, len(new_pairs))
            new_pairs.insert(insert_at, [k, v])
            set_editing_pairs(new_pairs)
            _commit_pairs(new_pairs)

        if copied_row is not None:
            _insert(copied_row[0], copied_row[1])
            return
        if page is not None:
            page.run_task(paste_row_from_clipboard, clipboard_ref, _insert)

    def _row_menu_items(idx: int) -> list[ui.PopupMenuItem]:
        """行操作菜单项：剪切 / 复制 / 粘贴 / 删除（桌面端交互直觉）。"""
        return [
            menu_item(
                "剪切",
                icon=ui.Icons.CONTENT_CUT,
                on_click=lambda e, i=idx: _cut_row(i),
            ),
            menu_item(
                "复制",
                icon=ui.Icons.CONTENT_COPY,
                on_click=lambda e, i=idx: _copy_row(i),
            ),
            menu_item(
                "粘贴",
                icon=ui.Icons.CONTENT_PASTE,
                on_click=lambda e, i=idx: _paste_row(i),
            ),
            menu_separator(),
            menu_item(
                "删除",
                icon=ui.Icons.DELETE_OUTLINE,
                danger=True,
                on_click=lambda e, i=idx: _delete_row(i),
            ),
        ]

    # ---- 拖拽更换顺序 ----
    # 行索引挂在 Draggable.data 上（见模块级 drag_src_idx），事件时从 e.src 取回；
    # 不依赖 id() 注册表——重渲染后 e.src 可能指向旧对象，id 查找会落空。
    def _src_idx_of(e) -> int | None:
        return drag_src_idx(e, len(editing_pairs))

    def _on_will_accept(e, dst_idx: int) -> bool:
        """拖拽进入目标行：非自身时高亮（合法目标桌面直觉）。"""
        src_idx = _src_idx_of(e)
        ok = src_idx is not None and src_idx != dst_idx
        set_drop_hover(dst_idx if ok else -1)
        return True

    def _on_drag_leave(e, _dst_idx: int) -> None:
        set_drop_hover(-1)

    def _on_row_drop(e, dst_idx: int) -> None:
        """拖放：把源行移动到目标行位置，其余顺移。"""
        set_drop_hover(-1)
        src_idx = _src_idx_of(e)
        if src_idx is None or src_idx == dst_idx:
            return
        new_pairs = reorder_pairs(editing_pairs, src_idx, dst_idx)
        if new_pairs == editing_pairs:
            return
        set_editing_pairs(new_pairs)
        _commit_pairs(new_pairs)

    def _row_preview(idx: int) -> ui.Control:
        """拖拽时跟随指针的紧凑预览（key: value pill）。"""
        p = editing_pairs[idx] if 0 <= idx < len(editing_pairs) else ["", ""]
        return ui.Container(
            bgcolor=ui.Colors.with_opacity(0.96, c.surface),
            border=ui.Border.all(1, c.border),
            border_radius=Radius.SM,
            padding=ui.Padding.symmetric(horizontal=8, vertical=4),
            content=ui.Row(
                controls=[
                    ui.Icon(ui.Icons.DRAG_INDICATOR, size=12, color=c.muted),
                    ui.Text(
                        p[0] or "新属性",
                        size=base - 6,
                        color=_key_color,
                        weight=ui.FontWeight.W_500,
                        **_face(FONT_MAIN),
                    ),
                    ui.Text(": ", size=base - 6, color=c.muted, **_face(FONT_MAIN)),
                    ui.Text(
                        p[1],
                        size=base - 6,
                        color=c.text,
                        max_lines=1,
                        overflow=ui.TextOverflow.ELLIPSIS,
                        **_face(FONT_MAIN),
                    ),
                ],
                spacing=Spacing.XS,
                tight=True,
            ),
        )

    def _build_value_editor(idx: int, key_val: str, val_val: str) -> ui.Control:
        """按字段语义构造值编辑器（多选 / 布尔 / 通用文本）。"""
        if key_val in MULTI_FIELDS:
            preset_vals = list((presets or {}).get(key_val, []))
            selected = parse_multi_value(val_val)
            options = list(dict.fromkeys([*preset_vals, *selected]))
            if options:
                return ui.Container(
                    expand=True,
                    content=_PresetMultiSelect(
                        options=options,
                        value=selected,
                        width=_PRESET_SELECT_WIDTH,
                        on_change=lambda vals, i=idx: _on_value_change(
                            i, format_multi_value(vals)
                        ),
                    ),
                )
        if key_val in BOOL_FIELDS:
            return _build_bool_editor(idx, val_val)
        val_color, val_font = _value_style(val_val)
        return ui.TextField(
            value=val_val,
            text_size=base - 5,
            color=val_color,
            text_style=ui.TextStyle(**_face(val_font)),
            border=ui.NoInputBorder(),
            fill_color=ui.Colors.TRANSPARENT,
            dense=True,
            content_padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=1),
            hint_text="YYYY-MM-DD HH:MM:SS" if key_val in TIME_FIELDS else "值",
            hint_style=ui.TextStyle(
                size=base - 5,
                color=ui.Colors.with_opacity(0.35, c.muted),
                **_face(FONT_MAIN),
            ),
            on_change=lambda e, i=idx: _on_value_change(i, e.control.value or ""),
            on_focus=lambda e: (
                on_code_focus(_li()) if on_code_focus is not None else None
            ),
            on_blur=lambda e: (
                on_code_blur(_li()) if on_code_blur is not None else None
            ),
        )

    def _build_bool_editor(idx: int, val_val: str) -> ui.Control:
        """布尔字段编辑器：Switch 开关（空值/否 = 关，是 = 开；点动即写回 是/否）。"""
        return ui.Container(
            expand=True,
            padding=ui.Padding.only(left=Spacing.SM),
            content=ui.ft.Switch(
                value=parse_bool_value(val_val),
                on_change=lambda e, i=idx: _on_value_change(
                    i, format_bool_value(bool(e.control.value))
                ),
            ),
        )

    def _build_property_table() -> ui.Control:
        """构造 Obsidian 风格的可编辑属性表格。

        表头行（属性 | 值 | 操作）+ 数据行（TextField 键/值 + 删除按钮），
        底部新增行按钮。键列固定宽度，值列自适应。整体圆角裁剪。
        """
        # ---- 表头行：略深背景，与数据行明显分层（紧凑高度）----
        header_bg = ui.Colors.with_opacity(0.09 if is_dark else 0.06, c.text)
        header_row = ui.Container(
            content=ui.Row(
                controls=[
                    ui.Container(width=_HANDLE_WIDTH),  # 拖拽把手列占位
                    ui.Container(
                        content=ui.Text(
                            value="属性",
                            size=base - 7,
                            color=c.muted,
                            weight=ui.FontWeight.W_600,
                            **_face(FONT_MAIN),
                        ),
                        width=_KEY_COL_WIDTH,
                        padding=ui.Padding.only(left=Spacing.SM, right=Spacing.SM),
                    ),
                    ui.Text(
                        value="值",
                        size=base - 7,
                        color=c.muted,
                        weight=ui.FontWeight.W_600,
                        expand=True,
                        **_face(FONT_MAIN),
                    ),
                    ui.Container(width=_MORE_BTN_WIDTH + _DEL_BTN_WIDTH),  # 操作列占位
                ],
                spacing=0,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
            ),
            bgcolor=header_bg,
            padding=ui.Padding.symmetric(vertical=3),
        )

        # ---- 数据行：斑马纹增强可读性，拖拽悬停高亮合法目标 ----
        zebra_bg = ui.Colors.with_opacity(0.045 if is_dark else 0.03, c.text)
        hover_bg = ui.Colors.with_opacity(0.10 if is_dark else 0.08, c.link)
        data_rows: list[ui.Control] = [header_row]

        rows_data = editing_pairs if editing_pairs else []
        for idx, pair in enumerate(rows_data):
            key_val = pair[0] if len(pair) > 0 else ""
            val_val = pair[1] if len(pair) > 1 else ""
            row_bg = zebra_bg if idx % 2 == 1 else None

            # 键 TextField：品牌蓝色突出属性标识（cs-ui 正文字体族：键名多为中文，
            # 等宽族无 CJK 字形会回退到系统字体）
            key_field = ui.TextField(
                value=key_val,
                text_size=base - 6,
                color=_key_color,
                text_style=ui.TextStyle(
                    weight=ui.FontWeight.W_500, **_face(FONT_MAIN)
                ),
                border=ui.NoInputBorder(),
                fill_color=ui.Colors.TRANSPARENT,
                dense=True,
                content_padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=1),
                hint_text="键名",
                hint_style=ui.TextStyle(
                    size=base - 6,
                    color=ui.Colors.with_opacity(0.35, c.muted),
                    **_face(FONT_MAIN),
                ),
                on_change=lambda e, i=idx: _on_key_change(i, e.control.value or ""),
                on_focus=lambda e: (
                    on_code_focus(_li()) if on_code_focus is not None else None
                ),
                on_blur=lambda e: (
                    on_code_blur(_li()) if on_code_blur is not None else None
                ),
            )
            # 值编辑器：预置多选字段 → MultiSelect；布尔字段 → 是/否 分段；
            # 其余（时间/短链接/摘要/自定义键）→ 按类型着色的紧凑 TextField。
            val_field = _build_value_editor(idx, key_val, val_val)
            # 删除按钮：悬停时显红色警示
            del_btn = ui.IconButton(
                icon=ui.Icons.CLOSE,
                icon_size=13,
                tooltip="删除此行",
                padding=ui.Padding.all(2),
                style=ui.ButtonStyle(
                    shape=ui.RoundedRectangleBorder(radius=Radius.SM),
                    color={
                        ui.ControlState.HOVERED: "#E5484D",
                        ui.ControlState.DEFAULT: ui.Colors.with_opacity(0.4, c.muted),
                    },
                    bgcolor={
                        ui.ControlState.HOVERED: ui.Colors.with_opacity(
                            0.08, "#E5484D"
                        ),
                        ui.ControlState.DEFAULT: ui.Colors.TRANSPARENT,
                    },
                ),
                on_click=lambda e, i=idx: _delete_row(i),
            )
            # 行操作菜单按钮（⋮）：剪切/复制/粘贴/删除（始终可用，不受字段原生菜单影响）
            more_btn = ui.PopupMenuButton(
                icon=ui.Icons.MORE_VERT,
                icon_size=13,
                icon_color=ui.Colors.with_opacity(0.4, c.muted),
                items=_row_menu_items(idx),
                padding=ui.Padding.all(2),
            )
            # 拖拽把手：仅把手可拖起（避免与键/值字段内的文本选择拖拽冲突）
            handle = ui.Draggable(
                group=_FM_DRAG_GROUP,
                content=ui.Icon(
                    ui.Icons.DRAG_INDICATOR,
                    size=14,
                    color=ui.Colors.with_opacity(0.35, c.muted),
                ),
                content_when_dragging=ui.Icon(
                    ui.Icons.DRAG_INDICATOR,
                    size=14,
                    color=ui.Colors.with_opacity(0.15, c.muted),
                ),
                content_feedback=_row_preview(idx),
                data=idx,
            )

            # 行内容：把手 | 键 | 值 | ⋮ | ×（紧凑高度）
            row_inner = ui.Container(
                content=ui.Row(
                    controls=[
                        ui.Container(
                            content=handle,
                            width=_HANDLE_WIDTH,
                            alignment=ui.Alignment.CENTER,
                        ),
                        ui.Container(
                            content=key_field,
                            width=_KEY_COL_WIDTH,
                        ),
                        val_field,
                        ui.Container(
                            content=more_btn,
                            width=_MORE_BTN_WIDTH,
                            alignment=ui.Alignment.CENTER,
                        ),
                        ui.Container(
                            content=del_btn,
                            width=_DEL_BTN_WIDTH,
                            alignment=ui.Alignment.CENTER,
                        ),
                    ],
                    spacing=0,
                    vertical_alignment=ui.CrossAxisAlignment.CENTER,
                ),
                bgcolor=hover_bg if drop_hover == idx else row_bg,
                padding=ui.Padding.symmetric(vertical=0),
            )
            # 放置目标：整行可接收拖放（拖起只能从把手开始）
            row = ui.DragTarget(
                group=_FM_DRAG_GROUP,
                content=row_inner,
                on_will_accept=lambda e, i=idx: _on_will_accept(e, i),
                on_accept=lambda e, i=idx: _on_row_drop(e, i),
                on_leave=lambda e, i=idx: _on_drag_leave(e, i),
            )
            # 右键菜单：剪切 / 复制 / 粘贴 / 删除
            row = ui.ContextMenu(content=row, secondary_items=_row_menu_items(idx))
            data_rows.append(row)

        # ---- 新增行按钮：悬停高亮 ----
        add_row_btn = ui.Container(
            content=ui.Row(
                controls=[
                    ui.Icon(ui.Icons.ADD, size=14, color=_key_color),
                    ui.Text(
                        value="添加属性",
                        size=base - 6,
                        color=_key_color,
                        weight=ui.FontWeight.W_500,
                        **_face(FONT_MAIN),
                    ),
                ],
                spacing=Spacing.XS,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
            ),
            padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=Spacing.XS),
            ink=True,
            border_radius=Radius.SM,
            on_click=lambda e: _add_row(),
        )
        data_rows.append(add_row_btn)

        # ---- 表格容器：圆角裁剪 + 清晰边框 ----
        table_border = ui.Colors.with_opacity(0.14 if is_dark else 0.10, c.text)
        return ui.Container(
            content=ui.Column(
                controls=data_rows,
                spacing=0,
            ),
            border_radius=Radius.SM,
            border=only_border(
                top=ui.BorderSide(1, table_border),
                bottom=ui.BorderSide(1, table_border),
                left=ui.BorderSide(1, table_border),
                right=ui.BorderSide(1, table_border),
            ),
            clip_behavior=ui.ClipBehavior.HARD_EDGE,
        )

    # ---- 折叠态摘要：类型 / 标签 / 系列 / 短链接 ----
    # 字段间用 ` | ` 划分，多选字段的多项用 `，` 连接（服务层 summary_segments 口径）；
    # 空字段整段省略。收起时用这一行摘要直接替代头部（卡片只剩一行）。
    collapsed_preview: ui.Control | None = None
    if is_collapsed:
        summary_segs = summary_segments(pairs)
        summary_size = base - 6
        summary_line = summary_text(pairs)
        if summary_segs:
            summary_spans: list[ui.TextSpan] = []
            for i, (field, field_text) in enumerate(summary_segs):
                if i:
                    summary_spans.append(
                        ui.TextSpan(
                            SUMMARY_FIELD_SEP,
                            style=ui.TextStyle(
                                size=summary_size,
                                color=ui.Colors.with_opacity(0.35, c.muted),
                                **_face(FONT_MAIN),
                            ),
                        )
                    )
                summary_spans.append(
                    ui.TextSpan(
                        f"{field}：",
                        style=ui.TextStyle(
                            size=summary_size,
                            color=_key_color,
                            weight=ui.FontWeight.W_500,
                            **_face(FONT_MAIN),
                        ),
                    )
                )
                summary_spans.append(
                    ui.TextSpan(
                        field_text,
                        style=ui.TextStyle(
                            size=summary_size, color=c.text, **_face(FONT_MAIN)
                        ),
                    )
                )
            summary_content: ui.Control = ui.Text(
                spans=summary_spans,
                max_lines=1,
                overflow=ui.TextOverflow.ELLIPSIS,
                expand=True,
                **_face(FONT_MAIN),
            )
        else:
            summary_content = ui.Text(
                value="元数据 · 未填写",
                size=summary_size,
                color=ui.Colors.with_opacity(0.6, c.muted),
                max_lines=1,
                overflow=ui.TextOverflow.ELLIPSIS,
                expand=True,
                **_face(FONT_MAIN),
            )
        collapsed_preview = ui.Container(
            content=ui.Row(
                controls=[
                    summary_content,
                    ui.Icon(
                        ui.Icons.EXPAND_MORE,
                        size=12,
                        color=ui.Colors.with_opacity(0.45, c.muted),
                    ),
                ],
                spacing=Spacing.XS,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
            ),
            padding=ui.Padding.symmetric(horizontal=Spacing.MD, vertical=0),
            ink=True,
            border_radius=Radius.SM,
            tooltip=summary_line or None,
            on_click=lambda e: set_collapsed_override(False),
        )

    # ---- 主内容：收起时只有一行摘要（替代头部），展开时为头部 + 可编辑表格 ----
    if is_collapsed:
        main_content: ui.Control = collapsed_preview
    else:
        main_content = ui.Column(
            controls=[header, _build_property_table()],
            spacing=Spacing.XS,
        )

    # ---- 卡片容器（Obsidian 风格：左侧彩色边框 + 浅色背景）----
    # 左侧强调色：与键名/标题色一致（_key_color），整体配色统一。
    # 其余三边走 `block_edging` 的同一根 1px 线色（`Colors.border`）：改前用的是
    # `text` 的 8% 不透明度，与其他卡片的线不是同一个色，并排时深浅不一。
    accent = _key_color
    card_padding = (
        ui.Padding.symmetric(horizontal=Spacing.MD, vertical=Spacing.XS)
        if is_collapsed
        else ui.Padding.only(
            left=Spacing.MD, right=Spacing.MD, top=Spacing.XS, bottom=Spacing.SM
        )
    )
    content_ctrl = ui.Container(
        content=main_content,
        bgcolor=ui.Colors.with_opacity(0.5, c.code_block_bg),
        border_radius=Radius.MD,
        padding=card_padding,
        border=block_edging(c, accent=accent),
    )

    return _block_frame.wrap_block(
        content_ctrl,
        line,
        base,
        is_current_line=is_current_line,
        is_flash=is_flash,
        on_size_change=on_line_size_change,
        diff_mark=diff_mark,
        pad_extra=pad_extra,
    )


def parse_yaml_pairs(content: str) -> list[tuple[str, str]]:
    """简易 YAML 键值对解析（仅支持扁平 key: value 格式）。

    不引入 PyYAML 依赖，仅做行级拆分：每行以 "key: value" 形式存在。
    复杂结构（嵌套/列表/多行字符串）的行原样保留为键值对（key=原行，value=""）。
    """
    pairs: list[tuple[str, str]] = []
    for raw_line in content.split("\n"):
        if not raw_line.strip() or raw_line.strip().startswith("#"):
            continue
        idx = raw_line.find(":")
        if idx <= 0:
            continue
        key = raw_line[:idx].strip()
        val = raw_line[idx + 1 :].strip()
        pairs.append((key, val))
    return pairs


def pairs_to_yaml(pairs: list) -> str:
    """把键值对列表序列化为 YAML 文本（跳过键为空的行，两侧空白剥离）。

    与 _commit_pairs 写回文档的口径一致；供写回与“外部内容同步判定”共用，
    保证对比口径相同（编辑态含待定空键行时不会误判为外部变更）。
    """
    filtered = [(k.strip(), v.strip()) for k, v in pairs if k.strip()]
    return "\n".join(f"{k}: {v}" for k, v in filtered) if filtered else ""


def drag_src_idx(e, n_pairs: int) -> int | None:
    """从拖拽事件解析源行索引。

    行索引直接挂在 Draggable.data 上（替代 id 注册表）：组件重渲染后 e.src
    可能指向旧对象，id() 查注册表会落空；data 随控件迁移/重建保留，无论
    e.src 解析到新旧对象都能取回正确行索引。
    """
    src = getattr(e, "src", None)
    if src is None:
        return None
    idx = getattr(src, "data", None)
    if not isinstance(idx, int) or not (0 <= idx < n_pairs):
        return None
    return idx


def reorder_pairs(pairs: list, src_idx: int, dst_idx: int) -> list:
    """把 src_idx 行移动到 dst_idx 位置，其余顺移（返回新列表）。"""
    new_pairs = [list(p) for p in pairs]
    if not (0 <= src_idx < len(new_pairs) and 0 <= dst_idx < len(new_pairs)):
        return new_pairs
    item = new_pairs.pop(src_idx)
    new_pairs.insert(dst_idx, item)
    return new_pairs
