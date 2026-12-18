"""文档头文件 UI 测试：属性卡的类型/标签/系列多选与布尔开关，以及设置面板配置。

覆盖：
1. 属性卡（views/_frontmatter）：已知字段渲染语义控件——类型/标签/系列走
   cs-ui MultiSelect（空值显示「未选择」、已选值显示为 Chip 文本），
   布尔字段显示 Switch 开关且切换可写回 YAML；未知字段仍为通用文本编辑。
2. 设置面板（编辑 tab）：「文档头文件」卡片包含开关与三组预置值编辑器；
   新增 / 修改 / 删除分别把完整映射写回 `frontmatter_presets`；
   开关写回 `format_frontmatter` / `frontmatter_collapsed`。
3. 配置开关默认开启，且预置值在设置与属性卡之间共用同一归一化口径。
4. 折叠态：默认收起（设置 `frontmatter_collapsed`）时无编辑控件，只一行紧凑摘要
   （类型 / 标签 / 系列 / 短链接，字段间 ` | `，多项 `，`），头部图标按钮为紧凑定尺寸 Container；
   手动切换、默认值变更跟随、卡片内间距收紧均有断言。
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui import ft

from cs_markdown_editor.config.settings import DEFAULT_SETTINGS
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.services.frontmatter import DEFAULT_PRESETS
from cs_markdown_editor.services.shortcuts import ShortcutManager
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views.line_view import LineView
from cs_markdown_editor.views.settings_dialog import SettingsDialog
from tests.harness import RenderHarness, invoke, walk

_HEADER_MD = (
    "---\n"
    "类型:\n"
    "标签: [技术]\n"
    "系列: [通用]\n"
    "创建时间: 2026-01-01 00:00:00\n"
    "更新时间: 2026-02-02 00:00:00\n"
    "是否可评论: 是\n"
    "是否附带版权: 否\n"
    "短链接:\n"
    "摘要:\n"
    "---\n"
    "正文"
)

_PRESETS = {
    "类型": ["笔记", "文章"],
    "标签": ["技术", "生活"],
    "系列": ["通用", "专题"],
}

_RICH_HEADER_MD = (
    "---\n"
    "类型: [笔记, 教程]\n"
    "标签: [技术, 生活]\n"
    "系列: [通用, 专题]\n"
    "创建时间: 2026-01-01 00:00:00\n"
    "更新时间: 2026-02-02 00:00:00\n"
    "是否可评论: 是\n"
    "是否附带版权: 否\n"
    "短链接: https://example.com/a\n"
    "摘要: 一段摘要\n"
    "---\n"
    "正文"
)


def _frontmatter_line(md: str = _HEADER_MD):
    doc = parse_markdown(md)
    index = LineIndex()
    index.reset(doc.lines)
    return doc.lines[0], index


def _render_frontmatter(presets=_PRESETS, calls=None):
    line, index = _frontmatter_line()
    calls = calls if calls is not None else []
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                line,
                index,
                content_width=800.0,
                theme_mode=ft.ThemeMode.LIGHT,
                on_change_code=lambda li, text: calls.append((li, text)),
                frontmatter_presets=presets,
                frontmatter_collapsed=False,
            )
        )
        return harness, tree, calls
    except Exception:
        harness.dispose()
        raise


def _render_md(md: str, *, collapsed: bool = True):
    """渲染指定文档的属性卡：collapsed=True 使用设置默认值（默认收起）。"""
    line, index = _frontmatter_line(md)
    harness = RenderHarness()
    try:
        tree = harness.render(
            lambda: LineView(
                line,
                index,
                content_width=800.0,
                theme_mode=ft.ThemeMode.LIGHT,
                on_change_code=lambda li, text: None,
                frontmatter_presets=_PRESETS,
                frontmatter_collapsed=collapsed,
            )
        )
        return harness, tree
    except Exception:
        harness.dispose()
        raise


def _span_texts(root) -> list[str]:
    """含 TextSpan 的文本拼接结果（折叠摘要行）。"""
    return [
        "".join(sp.text or "" for sp in node.spans)
        for node in walk(root)
        if isinstance(node, ft.Text) and node.spans
    ]


def _editable_fields(root) -> list:
    return [
        n for n in walk(root)
        if isinstance(n, (ft.TextField, ft.Switch))
    ]


def _texts(root) -> list[str]:
    return [n.value for n in walk(root) if isinstance(n, ft.Text) and isinstance(n.value, str)]


# ---------------------------------------------------------------------------
# 1. 属性卡语义控件
# ---------------------------------------------------------------------------

def test_preset_fields_render_multiselect_with_presets():
    harness, tree, _ = _render_frontmatter()
    try:
        texts = _texts(tree)
        # 类型为空 → MultiSelect 占位文本；标签/系列已选值以 Chip 文本显示
        assert "未选择" in texts
        assert "技术" in texts
        assert "通用" in texts
        # 预置但未选中的选项不在折叠态里展开（不占正文文字）
        assert "生活" not in texts
    finally:
        harness.dispose()


def test_preset_fields_keep_selected_values_not_in_presets():
    """文档里已有、但设置里已删除的值仍需显示（可移除，不被吞掉）。"""
    harness, tree, _ = _render_frontmatter(presets={"类型": [], "标签": [], "系列": []})
    try:
        texts = _texts(tree)
        assert "技术" in texts
        assert "通用" in texts
    finally:
        harness.dispose()


def test_without_presets_falls_back_to_text_field_for_preset_fields():
    """无预置且值为空时回退文本编辑（否则用户没有任何输入入口）。"""
    harness, tree, _ = _render_frontmatter(presets=None)
    try:
        texts = _texts(tree)
        assert "未选择" not in texts
        fields = [n for n in walk(tree) if isinstance(n, ft.TextField)]
        assert any(f.hint_text == "值" for f in fields)
    finally:
        harness.dispose()


def test_bool_fields_render_switches_and_toggle_writes_back():
    calls: list = []
    harness, tree, _ = _render_frontmatter(calls=calls)
    try:
        switches = [n for n in walk(tree) if isinstance(n, ft.Switch)]
        assert len(switches) == 2, f"布尔字段应各有一个 Switch，实际 {len(switches)}"
        assert [n.value for n in switches] == [True, False]
        assert "是" not in _texts(tree) and "否" not in _texts(tree)

        # 是否可评论：开 → 关
        harness.interact(
            invoke, switches[0].on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
        )
        assert calls, "切换布尔 Switch 未写回文档"
        yaml_text = calls[-1][1]
        assert "是否可评论: 否" in yaml_text
        assert "是否附带版权: 否" in yaml_text

        # 是否附带版权：关 → 开
        switches2 = [n for n in walk(harness.render_tree()) if isinstance(n, ft.Switch)]
        harness.interact(
            invoke, switches2[1].on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=True)),
        )
        yaml_text2 = calls[-1][1]
        assert "是否附带版权: 是" in yaml_text2
    finally:
        harness.dispose()


def _multiselects(harness) -> list:
    """渲染树里属性卡「多选下拉框」实例（顺序：类型 / 标签 / 系列）。"""
    out = []
    for node in harness.find(
        lambda n: type(n).__name__ == "Component"
        and getattr(getattr(n, "fn", None), "__name__", "") == "_PresetMultiSelect"
    ):
        for hook in node._state.hooks:
            value = getattr(hook, "value", None)
            if type(value).__name__ == "MultiSelect":
                out.append(value)
    return out


def test_multiselect_selection_writes_back_and_stays_open():
    """类型多选选中两项 → YAML 行内数组写回；面板保持展开、选择累积。"""
    calls: list = []
    line, index = _frontmatter_line()
    harness = RenderHarness()
    try:
        harness.render(
            lambda: LineView(
                line,
                index,
                content_width=800.0,
                theme_mode=ft.ThemeMode.LIGHT,
                on_change_code=lambda li, text: calls.append((li, text)),
                frontmatter_presets=_PRESETS,
                frontmatter_collapsed=False,
            )
        )
        selects = _multiselects(harness)
        assert len(selects) == 3
        ms = selects[0]
        assert ms.value == [] and ms.options == _PRESETS["类型"]

        harness.interact(lambda: ms.open())
        assert _multiselects(harness)[0].is_open is True

        harness.interact(lambda: ms.select("笔记", True))
        assert calls[-1][1].split("\n")[0] == "类型: [笔记]"
        assert _multiselects(harness)[0].is_open is True, "选中一项后面板不应收起"

        harness.interact(lambda: _multiselects(harness)[0].select("文章", True))
        assert calls[-1][1].split("\n")[0] == "类型: [笔记, 文章]"
        assert _multiselects(harness)[0].value == ["笔记", "文章"]
    finally:
        harness.dispose()


def test_time_fields_hint_and_value_visible():
    harness, tree, _ = _render_frontmatter()
    try:
        values = [n.value for n in walk(tree) if isinstance(n, ft.TextField)]
        assert "2026-01-01 00:00:00" in values
        assert "2026-02-02 00:00:00" in values
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 2. 设置面板
# ---------------------------------------------------------------------------

def _settings() -> dict:
    out: dict = {}
    for key, value in DEFAULT_SETTINGS.items():
        if isinstance(value, dict):
            out[key] = {ik: (list(iv) if isinstance(iv, list) else iv) for ik, iv in value.items()}
        else:
            out[key] = value
    return out


def _render_settings(settings: dict, calls: list):
    mgr = ShortcutManager(settings, lambda k, v: calls.append((k, v)))
    harness = RenderHarness()
    tree = harness.render(
        lambda: SettingsDialog(
            open_state=True,
            tab="edit",
            settings=settings,
            theme_mode=ft.ThemeMode.LIGHT,
            shortcut_focus=(None, None),
            shortcut_mgr=mgr,
            on_close=lambda: None,
            on_select_tab=lambda t: None,
            on_update=lambda k, v: calls.append((k, v)),
            on_reset_all=lambda: None,
            on_reset_shortcuts=lambda: None,
            on_import=lambda: None,
            on_export=lambda: None,
            capturing=(None, None),
        )
    )
    return harness, tree


def test_settings_edit_tab_shows_frontmatter_card_and_presets():
    settings = _settings()
    calls: list = []
    harness, tree = _render_settings(settings, calls)
    try:
        texts = _texts(tree)
        assert "文档头文件" in texts
        assert "格式化时维护头文件" in texts
        assert "元数据默认收起" in texts
        for key in ("类型", "标签", "系列"):
            assert key in texts
        for value in DEFAULT_PRESETS["类型"]:
            assert value in texts
        # 三组预置输入框
        for key in ("类型", "标签", "系列"):
            hints = [
                n.hint_text for n in walk(tree)
                if isinstance(n, ft.TextField) and n.hint_text == f"输入新的{key}…"
            ]
            assert len(hints) == 1, f"{key} 缺少新增输入框"
    finally:
        harness.dispose()


def test_settings_toggle_updates_format_frontmatter():
    settings = _settings()
    calls: list = []
    harness, tree = _render_settings(settings, calls)
    try:
        # 找到「格式化时维护头文件」所在的最小行（外层行也包含同文案与开关，取最小）
        candidate_rows = []
        for n in walk(tree):
            if not isinstance(n, ft.Row):
                continue
            vals = [x.value for x in walk(n) if isinstance(x, ft.Text)]
            if "格式化时维护头文件" in vals and any(
                isinstance(x, ft.Switch) for x in walk(n)
            ):
                candidate_rows.append(n)
        assert candidate_rows, "未找到「格式化时维护头文件」开关行"
        row = min(candidate_rows, key=lambda n: len(list(walk(n))))
        target = next(x for x in walk(row) if isinstance(x, ft.Switch))
        assert target.value is True
        harness.interact(
            invoke, target.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
        )
        assert ("format_frontmatter", False) in calls
    finally:
        harness.dispose()


def _type_add_field(tree):
    for n in walk(tree):
        if isinstance(n, ft.TextField) and n.hint_text == "输入新的类型…":
            return n
    return None


def _add_button_for_type(tree):
    # 添加按钮顺序与 PresetEditor 顺序一致：第 0 个为类型
    buttons = [
        n for n in walk(tree)
        if isinstance(n, ft.TextButton) and n.content == "添加"
    ]
    return buttons[0] if buttons else None


def test_settings_add_preset_value():
    settings = _settings()
    calls: list = []
    harness, tree = _render_settings(settings, calls)
    try:
        field = _type_add_field(tree)
        assert field is not None
        harness.interact(
            invoke, field.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value="复盘")),
        )
        btn = _add_button_for_type(harness.render_tree())
        assert btn is not None and btn.disabled is False
        harness.interact(invoke, btn.on_click, types.SimpleNamespace())
        preset_calls = [v for k, v in calls if k == "frontmatter_presets"]
        assert preset_calls, "新增预置值未写回 frontmatter_presets"
        updated = preset_calls[-1]
        assert updated["类型"] == [*DEFAULT_PRESETS["类型"], "复盘"]
        assert updated["标签"] == DEFAULT_PRESETS["标签"]
        assert updated["系列"] == DEFAULT_PRESETS["系列"]
    finally:
        harness.dispose()


def test_settings_edit_preset_value():
    settings = _settings()
    calls: list = []
    harness, tree = _render_settings(settings, calls)
    try:
        edit_btn = next(
            n for n in walk(tree) if getattr(n, "tooltip", None) == "修改"
        )
        harness.interact(invoke, edit_btn.on_click, types.SimpleNamespace())
        field = next(
            n for n in walk(harness.render_tree())
            if isinstance(n, ft.TextField) and n.value == DEFAULT_PRESETS["类型"][0]
        )
        harness.interact(
            invoke, field.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value="日记")),
        )
        confirm = next(
            n for n in walk(harness.render_tree()) if getattr(n, "tooltip", None) == "确认"
        )
        harness.interact(invoke, confirm.on_click, types.SimpleNamespace())
        preset_calls = [v for k, v in calls if k == "frontmatter_presets"]
        assert preset_calls
        assert preset_calls[-1]["类型"][0] == "日记"
    finally:
        harness.dispose()


def test_settings_delete_preset_value():
    settings = _settings()
    calls: list = []
    harness, tree = _render_settings(settings, calls)
    try:
        delete_btn = next(
            n for n in walk(tree) if getattr(n, "tooltip", None) == "删除"
        )
        harness.interact(invoke, delete_btn.on_click, types.SimpleNamespace())
        preset_calls = [v for k, v in calls if k == "frontmatter_presets"]
        assert preset_calls
        assert preset_calls[-1]["类型"] == DEFAULT_PRESETS["类型"][1:]
    finally:
        harness.dispose()


def test_settings_toggle_frontmatter_collapsed_write_setting():
    settings = _settings()
    assert settings["frontmatter_collapsed"] is True
    calls: list = []
    harness, tree = _render_settings(settings, calls)
    try:
        # 与「格式化时维护头文件」同：找包含该文案与 Switch 的最小行
        rows = [
            n for n in walk(tree)
            if isinstance(n, ft.Row)
            and "元数据默认收起" in _texts(n)
            and any(isinstance(x, ft.Switch) for x in walk(n))
        ]
        assert rows, "未找到「元数据默认收起」开关行"
        row = min(rows, key=lambda n: len(list(walk(n))))
        sw = next(x for x in walk(row) if isinstance(x, ft.Switch))
        assert sw.value is True
        harness.interact(
            invoke, sw.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=False)),
        )
        assert ("frontmatter_collapsed", False) in calls
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 4. 折叠态：默认收起 + 一行紧凑摘要
# ---------------------------------------------------------------------------


def test_frontmatter_collapsed_by_default_with_compact_summary():
    """默认（setting 默认开启）收起：无编辑控件、无头部，只一行摘要。

    内容行按「类型 / 标签 / 系列 / 短链接」顺序以 ` | ` 分隔，多项用 `，` 连接；
    摘要字段（不在四字段内）不进摘要。收起时这行直接替代「{} 元数据」头部。
    """
    harness, tree = _render_md(_RICH_HEADER_MD)
    try:
        texts = _texts(tree)
        assert "元数据" not in texts and "YAML 前置元数据" not in texts
        assert not any(getattr(n, "tooltip", None) in ("展开", "折叠") for n in walk(tree))
        assert not _editable_fields(tree), "收起态不应渲染可编辑控件"
        assert not _multiselects(harness), "收起态不应渲染 MultiSelect"
        assert _span_texts(tree) == [
            "类型：笔记，教程 | 标签：技术，生活 | 系列：通用，专题 | 短链接：https://example.com/a"
        ]
        # 收起态整张卡片只有一行：卡片外框内容不是头部+正文的 Column，而是单行 Row
        card = _card_container(tree)
        assert not isinstance(card.content, ft.Column)
        row = card.content.content
        assert isinstance(row, ft.Row)
        assert all(not isinstance(c, ft.Column) for c in row.controls)
    finally:
        harness.dispose()


def test_collapsed_summary_omits_empty_fields():
    """空字段整段省略（不留空槽 / 孤立分隔符）；默认文档里类型与短链接为空。"""
    harness, tree = _render_md(_HEADER_MD)
    try:
        assert _span_texts(tree) == ["标签：技术 | 系列：通用"]
    finally:
        harness.dispose()


def test_collapsed_summary_placeholder_when_no_summary_fields():
    md = (
        "---\n"
        "创建时间: 2026-01-01 00:00:00\n"
        "更新时间: 2026-02-02 00:00:00\n"
        "---\n"
        "正文"
    )
    harness, tree = _render_md(md)
    try:
        assert "元数据 · 未填写" in _texts(tree)
        assert not _span_texts(tree)
    finally:
        harness.dispose()


def test_collapsed_line_click_expands_and_expanded_icon_collapses():
    harness, tree = _render_md(_RICH_HEADER_MD)
    try:
        # 收起态没有头部按钮；点击摘要行展开
        summary_box = next(
            n for n in walk(tree)
            if isinstance(n, ft.Container) and n.tooltip
            and str(n.tooltip).startswith("类型：笔记")
        )
        harness.interact(invoke, summary_box.on_click, types.SimpleNamespace())
        expanded = harness.render_tree()
        assert _editable_fields(expanded)
        assert "元数据" in _texts(expanded)
        # 展开态头部折叠按钮：紧凑定尺寸 Container（非 ft.IconButton），22×22
        collapse = next(
            n for n in walk(expanded) if getattr(n, "tooltip", None) == "折叠"
        )
        assert isinstance(collapse, ft.Container) and (collapse.width, collapse.height) == (22, 22)
        harness.interact(invoke, collapse.on_click, types.SimpleNamespace())
        collapsed_again = harness.render_tree()
        assert not _editable_fields(collapsed_again)
        assert not any(getattr(n, "tooltip", None) == "折叠" for n in walk(collapsed_again))
    finally:
        harness.dispose()


def test_frontmatter_expanded_when_default_collapsed_disabled():
    harness, tree = _render_md(_RICH_HEADER_MD, collapsed=False)
    try:
        assert _editable_fields(tree)
        assert "元数据" in _texts(tree)
        assert "YAML 前置元数据" not in _texts(tree)
        assert any(getattr(n, "tooltip", None) == "折叠" for n in walk(tree))
    finally:
        harness.dispose()


def _card_container(tree):
    """属性卡卡片外框 Container（1px 主题边线 + Radius.MD 圆角）。"""
    from cs_markdown_editor.styles import Radius

    return next(
        n for n in walk(tree)
        if isinstance(n, ft.Container)
        and n.border is not None
        and n.border_radius == Radius.MD
    )


def test_collapsed_card_is_more_compact_than_expanded():
    """收起态只剩一行（无头部 Column），上下内边距比展开态更小。"""
    h1, collapsed_tree = _render_md(_RICH_HEADER_MD)
    h2, expanded_tree = _render_md(_RICH_HEADER_MD, collapsed=False)
    try:
        card_c = _card_container(collapsed_tree)
        card_e = _card_container(expanded_tree)
        assert not isinstance(card_c.content, ft.Column)
        assert isinstance(card_c.content.content, ft.Row)
        assert isinstance(card_e.content, ft.Column)
        assert card_c.padding.top + card_c.padding.bottom < (
            card_e.padding.top + card_e.padding.bottom
        )
    finally:
        h1.dispose()
        h2.dispose()


def test_changed_default_prop_reapplies_and_clears_manual_override():
    """手动展开后再改「默认收起」设置：清掉手动覆盖，卡片跟随新默认。"""
    line, index = _frontmatter_line(_RICH_HEADER_MD)

    @ft.component
    def _Host():
        default_collapsed, set_default = ft.use_state(True)
        return ft.Column(
            controls=[
                LineView(
                    line,
                    index,
                    content_width=800.0,
                    theme_mode=ft.ThemeMode.LIGHT,
                    on_change_code=lambda li, text: None,
                    frontmatter_presets=_PRESETS,
                    frontmatter_collapsed=default_collapsed,
                ),
                ft.Button(
                    "toggle-default",
                    on_click=lambda: set_default(not default_collapsed),
                ),
            ]
        )

    harness = RenderHarness()
    try:
        harness.render(_Host)
        assert not _editable_fields(harness.render_tree())

        # 用户手动展开（覆盖默认）：点收起态摘要行
        summary_box = next(
            n for n in walk(harness.render_tree())
            if isinstance(n, ft.Container) and n.tooltip
            and str(n.tooltip).startswith("类型：笔记")
        )
        harness.interact(invoke, summary_box.on_click, types.SimpleNamespace())
        assert _editable_fields(harness.render_tree())

        def _toggle_host() -> None:
            btn = next(
                n for n in walk(harness.render_tree())
                if isinstance(n, ft.Button) and getattr(n, "content", None) == "toggle-default"
            )
            harness.interact(invoke, btn.on_click, types.SimpleNamespace())

        # 默认改为展开：跟随默认（仍展开）
        _toggle_host()
        assert _editable_fields(harness.render_tree())
        # 默认改回收起：手动覆盖已清，卡片应重新收起
        _toggle_host()
        assert not _editable_fields(harness.render_tree())
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 5. 字体：完全采用 cs-ui 的字体配置（族名 + 回退链）
# ---------------------------------------------------------------------------


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def test_frontmatter_uses_cs_ui_font_config_everywhere():
    """属性卡里每一处字体声明都与 cs-ui 的字体配置一致。

    cs-ui 的字体配置是「族名 + 平台回退链」两部分（ui.body_font_fallback /
    ui.monospace_font_fallback），且等宽族（JetBrains Mono）**不含 CJK 字形**：
    中文必须落到 cs-ui 正文族（普惠体），不能靠等宽族回退到系统字体（微软雅黑）。
    本用例把属性卡的文本 / 输入框文本样式 / 占位样式 / 表格标题 / 折叠摘要逐项比对。
    """
    import ui

    body = ui.BODY_FAMILY
    bold = ui.family_for_weight(ui.FontWeight.BOLD)
    mono = ui.monospace_family()
    body_fb = ui.body_font_fallback()
    mono_fb = ui.monospace_font_fallback()
    expected_fb = {body: body_fb, bold: body_fb, mono: mono_fb}
    body_side = {body, bold}

    # 额外加两个自定义键：数值（纯 ASCII，等宽分支）+ 中文数组（不得用等宽族）
    line, index = _frontmatter_line()
    doc_text = _HEADER_MD.replace("---\n正文", "计数: 42\n别名: [技术, 生活]\n---\n正文")
    line = parse_markdown(doc_text).lines[0]
    harness = RenderHarness()
    cjk_fields = 0
    try:
        tree = harness.render(
            lambda: LineView(
                line,
                index,
                content_width=800.0,
                theme_mode=ft.ThemeMode.LIGHT,
                on_change_code=lambda li, text: None,
                frontmatter_presets=_PRESETS,
                frontmatter_collapsed=False,
            )
        )
        checked = 0
        for node in walk(tree):
            if isinstance(node, ft.Text):
                for span in getattr(node, "spans", None) or ():
                    st = getattr(span, "style", None)
                    if st is None or not st.font_family:
                        continue
                    checked += 1
                    assert st.font_family in expected_fb, f"非 cs-ui 字体族：{st.font_family}"
                    assert st.font_family_fallback == expected_fb[st.font_family], (
                        f"富文本片段 {span.text!r} 缺 cs-ui 回退链"
                    )
                    if _has_cjk(span.text or ""):
                        cjk_fields += 1
                        assert st.font_family in body_side, (
                            f"含中文的片段 {span.text!r} 用了等宽族（无 CJK 字形）"
                        )
                family = getattr(node, "font_family", None)
                if family is None:  # 未显式指定：由 cs-ui 主题默认字体接管
                    continue
                checked += 1
                assert family in expected_fb, f"非 cs-ui 字体族：{family}"
                assert node.font_family_fallback == expected_fb[family], (
                    f"文本 {node.value!r} 缺 cs-ui 回退链：{node.font_family_fallback}"
                )
                if isinstance(node.value, str) and _has_cjk(node.value):
                    cjk_fields += 1
                    assert family in body_side, (
                        f"含中文的文本 {node.value!r} 用了等宽族（无 CJK 字形）：{family}"
                    )
            elif isinstance(node, ft.TextField):
                for style in (node.text_style, node.hint_style):
                    if style is None:
                        continue
                    checked += 1
                    assert style.font_family in expected_fb, style.font_family
                    assert style.font_family_fallback == expected_fb[style.font_family], (
                        f"输入框 {node.value!r} 的样式缺 cs-ui 回退链"
                    )
                value = node.value if isinstance(node.value, str) else ""
                if _has_cjk(value):
                    ts = node.text_style
                    assert ts is not None and ts.font_family in body_side, (
                        f"中文输入内容 {value!r} 用了等宽族（无 CJK 字形）"
                    )
                    cjk_fields += 1
                if node.hint_text and _has_cjk(node.hint_text):
                    hs = node.hint_style
                    assert hs is not None and hs.font_family in body_side, (
                        f"中文占位 {node.hint_text!r} 用了等宽族"
                    )
                    cjk_fields += 1
        assert checked >= 15, f"只检查到 {checked} 处字体声明（属性卡应有更多）"
        assert cjk_fields >= 9, f"含中文的字体声明只有 {cjk_fields} 处（键名/标签应全部覆盖）"
        # 纯 ASCII 的数值字段仍走等宽族（结构化数据）+ cs-ui 等宽回退链
        numeric_field = next(
            n for n in walk(tree)
            if isinstance(n, ft.TextField) and n.value == "42"
        )
        assert numeric_field.text_style.font_family == mono
        # 中文数组不得走等宽族
        cjk_array = next(
            n for n in walk(tree)
            if isinstance(n, ft.TextField) and n.value == "[技术, 生活]"
        )
        assert cjk_array.text_style.font_family in body_side
        # 折叠态摘要同样采用 cs-ui 字体配置（含中文→正文字体族）
        collapse = next(
            n for n in walk(tree) if getattr(n, "tooltip", None) == "折叠"
        )
        harness.interact(invoke, collapse.on_click, types.SimpleNamespace())
        collapsed_tree = harness.render_tree()
        span_styles = 0
        for node in walk(collapsed_tree):
            if isinstance(node, ft.Text):
                for span in node.spans or ():
                    st = span.style
                    if st is None or not st.font_family:
                        continue
                    span_styles += 1
                    assert st.font_family in expected_fb
                    assert st.font_family_fallback == expected_fb[st.font_family]
                    if _has_cjk(span.text or ""):
                        assert st.font_family in body_side, (
                            f"折叠摘要片段 {span.text!r} 用了等宽族"
                        )
                if getattr(node, "font_family", None):
                    assert node.font_family_fallback == expected_fb[node.font_family]
                    if isinstance(node.value, str) and _has_cjk(node.value):
                        assert node.font_family in body_side
        assert span_styles >= 5, f"折叠摘要的富文本片段未覆盖完整字体配置（{span_styles}）"
    finally:
        harness.dispose()


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-v"])
