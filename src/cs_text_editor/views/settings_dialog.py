"""设置面板：编辑 / 外观 / 行为 / 快捷键 / 关于 五个 tab。

结构（自外向内）：
- 遮罩层（半透明黑）→ 对话框（定宽定高、圆角、阴影、裁剪）
- 左列：侧栏导航（应用名 + 五个 tab + 底部「恢复默认」）
- 右列：**固定头部**（标题 / 说明 / 关闭按钮）+ 1px 分隔线 + **滚动内容区**

设计要点：
1. **关闭按钮固定**：头部与分隔线在滚动区**之外**，只有内容区滚动。
   历史版本把头部放进滚动 Column，滚动长列表（快捷键 tab 近百行）时
   关闭按钮会一起滚出视口，用户必须滚回顶部才能关窗。
2. **统一定高**：导航项 / 图标按钮一律用显式尺寸的 `Container(ink=True)`，
   不用 `ft.IconButton`（Material 固有高 40，`visual_density=COMPACT` 也只降到 32，
   压内边距无效）——与顶栏（`views/tab_bar.py`）/ 状态栏同一惯例。
3. **单层滚动**：所有 tab 的内容都由右列这一个滚动区承载。快捷键 tab 不再
   自带内层滚动（嵌套滚动条既难用又难对齐滚动位置）。
4. **快捷键「已修改」标记**：以 `services/shortcuts.ACTION_REGISTRY` 的
   `default` 为基准逐项比对，偏离默认的项打角标，并在分类标题上汇总条数；
   顶部提供「只看已修改」开关（组件内 `use_state`，不引入 App 级状态）。
5. **滑杆「恢复默认」**：所有滑杆设置项集中在 `_SLIDER_SPECS`（`SliderSpec`：
   键名 / 标签 / 范围 / 档位 / 单位 / 小数位），**默认值不另写**——取自
   `config.settings.DEFAULT_SETTINGS[key]`。行尾那个 24×24 图标按钮在当前值
   等于默认值时置灰不可点、改过后点亮，点一下写回默认值（与拖滑杆同一个
   `on_update` 出口）；悬停提示直接报出默认值。

数据来源：`services.shortcuts.ShortcutManager`（动作注册表 / 冲突检测）、
`config/app_meta`（关于页的版本与外链）、`config.settings.DEFAULT_SETTINGS`
（滑杆默认值 + 「恢复默认」目标）。
"""

import math
from collections.abc import Callable
from dataclasses import dataclass

import ui

from cs_text_editor.config import app_meta
from cs_text_editor.config.settings import DEFAULT_SETTINGS
from cs_text_editor.parser.options import EXTENSION_SETTING_KEYS
from cs_text_editor.services.frontmatter import PRESET_FIELDS, normalize_presets
from cs_text_editor.services.shortcuts import ShortcutManager, normalize
from cs_text_editor.styles import (
    Colors,
    Elevation,
    Radius,
    Spacing,
    card_shadow,
    get_colors,
)
from cs_text_editor.utils.date_syntax import DATE_HIGHLIGHT_SETTING_KEYS
from cs_text_editor.utils.paragraph_spacing import (
    MAX_PARAGRAPH_SPACING,
    MIN_PARAGRAPH_SPACING,
    PARAGRAPH_SPACING_SETTING_KEY,
    PARAGRAPH_SPACING_STEP,
)
from cs_text_editor.views.frontmatter_settings import PresetEditor

# ---- 语义色（与 views/status_bar.py 的状态色一致）----
_AMBER = "#E66A00"   # 已修改
_DANGER = "#E5484D"  # 已清空 / 冲突
_OK = "#35C759"      # 与默认一致

# 表单行：标签宽度与数值列宽度（固定，保证各行左右边缘对齐）
_LABEL_W = 108
_VALUE_W = 56

# 段间距滑杆的档位数：由取值范围 / 步长派生（改范围或步长时档位自动跟上，不会漂移）
_PARAGRAPH_SPACING_DIVISIONS = round(
    (MAX_PARAGRAPH_SPACING - MIN_PARAGRAPH_SPACING) / PARAGRAPH_SPACING_STEP
)

# 设置面板默认尺寸（逻辑像素）与靠窗时的最小留白：窗口小于默认尺寸（半屏等窄窗口）
# 时盒子收窄到窗口内，避免 1040 宽的固定盒被窗口裁掉两侧。
_DIALOG_W = 1040
_DIALOG_H = 740
_DIALOG_MARGIN = 16
_DIALOG_MIN_W = 320
_DIALOG_MIN_H = 240


def _dialog_box_size(size) -> tuple[int, int]:
    """设置面板盒子尺寸：常规 1040×740；窗口装不下时收缩到窗口内并留边距。

    窗口尺寸未知（0 / None：首帧前、无头渲染）时返回默认尺寸，行为与改版前一致。
    """
    try:
        win_w = float(getattr(size, "width", 0) or 0)
        win_h = float(getattr(size, "height", 0) or 0)
    except (TypeError, ValueError):
        win_w = win_h = 0.0
    box_w = (
        _DIALOG_W
        if win_w <= 0
        else int(min(_DIALOG_W, max(_DIALOG_MIN_W, win_w - 2 * _DIALOG_MARGIN)))
    )
    box_h = (
        _DIALOG_H
        if win_h <= 0
        else int(min(_DIALOG_H, max(_DIALOG_MIN_H, win_h - 2 * _DIALOG_MARGIN)))
    )
    return box_w, box_h


_SECTIONS = {
    "edit": ("编辑", "调整编辑区布局与写作行为。"),
    "appearance": ("外观", "控制主题、字体与视觉密度。"),
    "behavior": ("行为", "控制保存、专注与工具栏行为。"),
    "shortcuts": ("快捷键", "查看、自定义快捷键，支持导入导出方案。"),
    "about": ("关于", "版本信息、联系与支持渠道。"),
}

_TAB_ICONS = [
    ("edit", "编辑", ui.Icons.EDIT_OUTLINED),
    ("appearance", "外观", ui.Icons.PALETTE_OUTLINED),
    ("behavior", "行为", ui.Icons.TUNE),
    ("shortcuts", "快捷键", ui.Icons.KEYBOARD_OUTLINED),
    ("about", "关于", ui.Icons.INFO_OUTLINE),
]


def _all_border(width: float, color: str) -> ui.Border:
    """便捷构造四边相同 Border（项目 styles.only_border 仅支持单边）。"""
    side = ui.BorderSide(width, color)
    return ui.Border(top=side, right=side, bottom=side, left=side)


def _hairline(c, opacity: float = 1.0) -> ui.Container:
    """1px 分隔线（用 Container 而非 ft.Divider：Divider 自带高度与外边距，
    在紧凑布局里会多出几像素的不可控留白）。"""
    return ui.Container(
        height=1,
        bgcolor=ui.Colors.with_opacity(opacity, c.border),
    )


@ui.component
def SettingsDialog(
    open_state: bool,
    tab: str,
    settings: dict,
    theme_mode: ui.ThemeMode,
    shortcut_focus: tuple,
    shortcut_mgr: ShortcutManager,
    on_close: Callable[[], None],
    on_select_tab: Callable[[str], None],
    on_update: Callable[[str, object], None],
    on_reset_all: Callable[[], None],
    on_reset_shortcuts: Callable[[], None],
    on_import: Callable[[], None],
    on_export: Callable[[], None],
    capturing: tuple = (None, None),
    on_capture_click: Callable[[str, str], None] | None = None,
    on_cancel_capture_click: Callable[[], None] | None = None,
    on_open_recovery: Callable[[], None] | None = None,
    on_pick_backup_dir: Callable[[], None] | None = None,
    on_open_url: Callable[[str], None] | None = None,
    on_copy: Callable[[str], None] | None = None,
):
    """设置面板弹层。

    open_state: 是否显示；tab: 当前激活 tab；settings: 当前设置字典；
    shortcut_focus: (layer, action_id) 用于冲突定位高亮；shortcut_mgr: 快捷键管理器。
    on_update: 顶层设置项更新（key, value），由 main.py 的 update_setting 处理。
    快捷键更新直接通过 shortcut_mgr.update(layer, action, combo) 调用，内部回调 on_update。
    capturing: (layer, action_id) | (None, None)，快捷键捕获模式状态；
    on_capture_click / on_cancel_capture_click: 设置页"修改"/"取消"按钮回调。
    on_open_recovery: 打开恢复面板（扫描历史备份）；on_pick_backup_dir: 选择自定义备份目录。
    on_open_url / on_copy: 「关于」页的外链打开与复制（系统浏览器 / 剪贴板）。
    """
    c = get_colors(theme_mode)
    is_dark = theme_mode == ui.ThemeMode.DARK
    current_title, current_desc = _SECTIONS.get(tab, _SECTIONS["edit"])
    # 「只看已修改」为面板内部状态：不引入 App 级 state，切窗时随组件销毁复位
    only_modified, set_only_modified = ui.use_state(False)
    # 窄窗口自适应盒子尺寸：只在窗口尺寸变化时重绘（hook 必须早于下方早返回）
    box_w, box_h = ui.use_page_size(_dialog_box_size)

    # 关闭时直接返回空隐藏层：不构建面板子树（省掉整棵对话框控件树的构造），
    # 也避免隐藏的输入框留在控件树里干扰全局“当前可编辑输入框”的定位。
    if not open_state:
        return ui.Container(visible=False, expand=True)

    return ui.Container(
        visible=open_state,
        expand=True,
        bgcolor=ui.Colors.with_opacity(0.32, ui.Colors.BLACK),
        alignment=ui.Alignment.CENTER,
        content=ui.Container(
            width=box_w,
            height=box_h,
            bgcolor=c.surface,
            border_radius=Radius.XXXL,
            shadow=card_shadow(Elevation.DIALOG, is_dark),
            clip_behavior=ui.ClipBehavior.ANTI_ALIAS,
            content=ui.Row(
                spacing=0,
                controls=[
                    _sidebar(c, tab, on_select_tab, on_reset_all),
                    _hairline(c),
                    ui.Container(
                        expand=True,
                        content=ui.Column(
                            # expand 必须写：否则该 Column 按内容取高，
                            # 下面的滚动列拿不到有界高度 → 内容被卡片裁掉且**滚不动**
                            # （真机实测：滚轮打了 6 次内容区零位移）。父级 Row 的
                            # 交叉轴约束是"至多 740"，只有 expand 才会变成紧约束。
                            expand=True,
                            spacing=0,
                            controls=[
                                # 固定头部：不随内容滚动
                                _header(current_title, current_desc, c, on_close),
                                _hairline(c),
                                # 唯一滚动区
                                ui.Container(
                                    expand=True,
                                    padding=ui.Padding.only(
                                        left=Spacing.XXXL,
                                        right=Spacing.XXXL,
                                        top=Spacing.XXL,
                                        bottom=Spacing.XXXL,
                                    ),
                                    content=ui.Column(
                                        expand=True,
                                        spacing=0,
                                        scroll=ui.ScrollMode.AUTO,
                                        controls=[
                                            _panel(
                                                tab, settings, theme_mode, shortcut_focus,
                                                shortcut_mgr, on_update, on_reset_shortcuts,
                                                on_import, on_export,
                                                capturing, on_capture_click,
                                                on_cancel_capture_click,
                                                on_open_recovery, on_pick_backup_dir,
                                                only_modified, set_only_modified,
                                                on_open_url, on_copy,
                                            ),
                                        ],
                                    ),
                                ),
                            ],
                        ),
                    ),
                ],
            ),
        ),
    )


# ---------------------------------------------------------------------------
# 通用部件
# ---------------------------------------------------------------------------

def _icon_button(
    c, icon, on_click, *, tooltip: str = "", color: str | None = None,
    box: int = 28, icon_size: int = 16,
) -> ui.Control:
    """定尺寸图标按钮（不用 ft.IconButton：Material 固有高 40 不可压缩）。"""
    return ui.Container(
        width=box,
        height=box,
        border_radius=Radius.MD,
        alignment=ui.Alignment.CENTER,
        ink=True,
        tooltip=tooltip or None,
        on_click=lambda e: on_click() if on_click else None,
        content=ui.Icon(icon, size=icon_size, color=color or c.muted),
    )


def _card(c, *, title: str = "", desc: str = "", controls: list) -> ui.Control:
    """统一的分组卡片：细边框 + 圆角 + 可选标题。

    设置项按语义分组进卡片（而不是裸 Text + Divider 平铺），是「更精致」的主要
    来源——分组边界清晰、卡片间留白一致，扫读时能按块定位。
    """
    body: list[ui.Control] = []
    if title:
        head: list[ui.Control] = [
            ui.Text(title, size=13, weight=ui.FontWeight.W_600, color=c.text)
        ]
        if desc:
            head.append(ui.Text(desc, size=11, color=c.muted))
        body.append(ui.Column(controls=head, spacing=Spacing.XS))
        body.append(ui.Container(height=Spacing.MD))
    body.extend(controls)
    return ui.Container(
        padding=ui.Padding.all(Spacing.XXL),
        border_radius=Radius.XL,
        border=_all_border(1, c.border),
        content=ui.Column(controls=body, spacing=Spacing.XL),
    )


def _badge(c, text: str, color: str) -> ui.Control:
    """小圆角角标（「已修改」/「已清空」）。"""
    return ui.Container(
        padding=ui.Padding.symmetric(horizontal=Spacing.MD, vertical=1),
        border_radius=Radius.SM,
        bgcolor=ui.Colors.with_opacity(0.14, color),
        content=ui.Text(text, size=10, color=color, weight=ui.FontWeight.W_600),
    )


def _switch_row(c, label: str, value: bool, on_change, *, desc: str = "") -> ui.Control:
    """开关行：左侧标签（+ 说明），右侧开关。"""
    left: list[ui.Control] = [ui.Text(label, size=13, color=c.text)]
    if desc:
        left.append(ui.Text(desc, size=11, color=c.muted))
    return ui.Row(
        controls=[
            ui.Column(controls=left, spacing=Spacing.XS, expand=True),
            ui.ft.Switch(value=value, on_change=on_change),
        ],
        vertical_alignment=ui.CrossAxisAlignment.CENTER, spacing=10,
    )


def _as_number(value: object) -> float | None:
    """任意输入 → 有限浮点数；非数值 / 布尔 / NaN / 无穷返回 None（绝不抛）。

    settings.json 可被手改成任意内容（"1.6"、null、true…），读取端一律宽容。
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


@dataclass(frozen=True, slots=True)
class SliderSpec:
    """一个滑杆设置项的声明式描述：键名 / 标签 / 范围 / 档位 / 单位 / 小数位。

    **默认值不写在这里**：一律取自 `config.settings.DEFAULT_SETTINGS[key]`
    （唯一真相）——改默认值只需改 settings.py 一处，本表与「恢复默认」按钮
    自动跟上，不会出现第二份默认值漂移。

    decimals：0 = 整数设置项；>0 = 保留该位小数的浮点项。
    """

    key: str
    label: str
    minv: float
    maxv: float
    divisions: int
    suffix: str = ""
    decimals: int = 0

    @property
    def default(self) -> int | float:
        """该项的默认值（与滑杆同口径规范化后，可直接写回 settings）。"""
        return self.normalize(DEFAULT_SETTINGS.get(self.key))

    def normalize(self, value: object) -> int | float:
        """任意输入 → 合法设置值：钳到 [minv, maxv]、按 decimals 取整；非法值回退默认。"""
        number = _as_number(value)
        if number is None:
            number = _as_number(DEFAULT_SETTINGS.get(self.key))
        if number is None:
            number = self.minv
        return self._cast(min(max(number, self.minv), self.maxv))

    def text(self, value: object) -> str:
        """滑杆右侧的数值文案（按 decimals 定点格式化，不出现 1.6000000000000001）。"""
        number = self.normalize(value)
        shown = f"{float(number):.{self.decimals}f}" if self.decimals else f"{int(number)}"
        return f"{shown}{self.suffix}"

    def _cast(self, number: float) -> int | float:
        """规范化后的 Python 值：整数项 → int（写回 settings 不出现 1080.0）。"""
        return round(number, self.decimals) if self.decimals else round(number)


# 全部滑杆设置项的唯一清单（顺序即面板里的分组顺序）：
# 编辑（页面布局）→ 外观（字体与排版）→ 行为（自动保存 / 备份与恢复）。
# 范围 / 档位 / 单位只在这里写一份；默认值取自 DEFAULT_SETTINGS。
_SLIDER_SPECS: tuple[SliderSpec, ...] = (
    # 编辑 → 页面布局
    SliderSpec("content_max_width", "内容宽度", 680, 1200, 13, " px"),
    SliderSpec("content_padding", "左右边距", 12, 64, 13, " px"),
    SliderSpec("content_padding_top", "顶部边距", 8, 48, 10, " px"),
    # 外观 → 字体与排版
    SliderSpec("body_font_size", "正文大小", 14, 20, 6, " px"),
    SliderSpec("line_height", "行高", 1.2, 2.0, 8, "", 1),
    SliderSpec(
        PARAGRAPH_SPACING_SETTING_KEY,
        "段间距",
        MIN_PARAGRAPH_SPACING,
        MAX_PARAGRAPH_SPACING,
        _PARAGRAPH_SPACING_DIVISIONS,
        " 行",
        1,
    ),
    # 行为 → 自动保存 / 备份与恢复
    SliderSpec("auto_save_interval", "保存间隔", 1, 30, 29, " 分钟"),
    SliderSpec("backup_interval", "备份间隔", 5, 60, 55, " 分钟"),
    SliderSpec("backup_retention_days", "备份保留天数", 7, 90, 83, " 天"),
    SliderSpec("recover_untitled_days", "草稿保留天数", 1, 30, 29, " 天"),
)
_SLIDER_SPEC_BY_KEY: dict[str, SliderSpec] = {spec.key: spec for spec in _SLIDER_SPECS}

# 「恢复默认」按钮的定尺寸方宽（与 _LABEL_W / _VALUE_W 同一套对齐口径：
# 24 = 点击热区够大，又不把行高顶开——不用 ft.IconButton，它的固有高是 40）
_RESET_W = 24


def _slider_reset_button(
    c: Colors, *, enabled: bool, tooltip: str, on_click: Callable[[], None]
) -> ui.Control:
    """滑杆行的「恢复默认」小按钮（定尺寸 Container，与 `_icon_button` 同一惯例）。

    enabled=False（已是默认值）：置灰、不可点、无悬停反馈——但**不隐藏**：
    位置恒定，各行右缘对齐；值一改按钮立即点亮，不产生布局跳动。
    """
    return ui.Container(
        width=_RESET_W,
        height=_RESET_W,
        border_radius=Radius.MD,
        alignment=ui.Alignment.CENTER,
        ink=enabled,
        tooltip=tooltip,
        on_click=(lambda e: on_click()) if enabled else None,
        content=ui.Icon(
            ui.Icons.RESTART_ALT,
            size=14,
            color=c.muted if enabled else ui.Colors.with_opacity(0.25, c.muted),
        ),
    )


def _slider_row(
    c: Colors,
    spec: SliderSpec,
    value: int | float,
    on_change: Callable[[float], None],
    on_reset: Callable[[], None],
) -> ui.Control:
    """滑杆行：标签 / 滑杆 / 右对齐数值 / 恢复默认。

    数值列与按钮列定宽，各行左右边缘对齐（标签列 _LABEL_W、数值列 _VALUE_W）。
    「恢复默认」只在当前值与默认值不同时点亮；悬停提示直接写出默认值
    （“恢复默认 1080 px”），不用打开 settings.json 就知道会回到哪里。
    """
    is_default = value == spec.default
    default_text = spec.text(spec.default)
    return ui.Row(
        controls=[
            ui.Text(spec.label, width=_LABEL_W, size=13, color=c.text),
            ui.ft.Slider(
                min=spec.minv, max=spec.maxv, divisions=spec.divisions,
                value=value, expand=True,
                on_change=lambda e: on_change(e.control.value),
            ),
            ui.Row(
                spacing=Spacing.SM,
                vertical_alignment=ui.CrossAxisAlignment.CENTER,
                controls=[
                    ui.Text(
                        spec.text(value),
                        width=_VALUE_W,
                        size=12,
                        color=c.muted,
                        text_align=ui.TextAlign.RIGHT,
                    ),
                    _slider_reset_button(
                        c,
                        enabled=not is_default,
                        tooltip=(
                            f"默认 {default_text}" if is_default
                            else f"恢复默认 {default_text}"
                        ),
                        on_click=on_reset,
                    ),
                ],
            ),
        ],
        spacing=Spacing.LG,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )


def _slider_setting(
    c: Colors, settings: dict, key: str, on_update: Callable[[str, object], None]
) -> ui.Control:
    """渲染一行滑杆设置（声明式：键名 → 规格查表）。

    改值与「恢复默认」都只走 on_update(key, value) 这一个出口：
    - 拖动滑杆：on_update(key, 规范化后的值)
    - 点恢复默认：on_update(key, spec.default)（即 DEFAULT_SETTINGS 里的值）
    """
    spec = _SLIDER_SPEC_BY_KEY[key]
    return _slider_row(
        c,
        spec,
        spec.normalize(settings.get(key)),
        lambda v: on_update(key, spec.normalize(v)),
        lambda: on_update(key, spec.default),
    )


def _dropdown_row(
    c, label: str, value, options: list[str], on_select,
) -> ui.Control:
    """下拉行。

    注意：**不给 ft.Dropdown 设 height** —— 内部 InputDecorator 的高度是固定的，
    设 height 只会改外框而裁切内部文字（项目红线，见 AGENT.md 第 4 节）。
    """
    return ui.Row(
        controls=[
            ui.Text(label, width=_LABEL_W, size=13, color=c.text),
            ui.Dropdown(
                options=[ui.DropdownOption(key=o, text=o) for o in options],
                value=value, expand=True,
                on_select=lambda e: on_select(e.control.value),
            ),
        ],
        spacing=Spacing.LG,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )


def _value_row(c, label: str, control: ui.Control, *, desc: str = "") -> ui.Control:
    """只读/自定义控件行：定宽标签 + 右侧内容。"""
    left: list[ui.Control] = [ui.Text(label, size=13, color=c.text)]
    if desc:
        left.append(ui.Text(desc, size=11, color=c.muted))
    return ui.Row(
        controls=[
            ui.Column(controls=left, spacing=Spacing.XS, width=_LABEL_W),
            ui.Container(expand=True, content=control),
        ],
        spacing=Spacing.LG,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
    )


# ---------------------------------------------------------------------------
# 侧栏 / 头部
# ---------------------------------------------------------------------------

def _sidebar(c, tab: str, on_select_tab, on_reset_all) -> ui.Control:
    return ui.Container(
        width=232,
        bgcolor=ui.Colors.with_opacity(0.30, c.border),
        padding=ui.Padding.only(
            left=Spacing.XXL, right=Spacing.XXL,
            top=Spacing.XXL, bottom=Spacing.XL,
        ),
        content=ui.Column(
            expand=True,
            spacing=0,
            controls=[
                ui.Text(app_meta.APP_NAME, size=15, weight=ui.FontWeight.W_700,
                        color=c.text, max_lines=1, overflow=ui.TextOverflow.ELLIPSIS),
                ui.Text("设置中心", size=11, color=c.muted),
                ui.Container(height=Spacing.XXL),
                ui.Column(
                    spacing=Spacing.XS,
                    controls=[
                        _nav_item(t, label, icon, c, tab, on_select_tab)
                        for t, label, icon in _TAB_ICONS
                    ],
                ),
                ui.Container(expand=True),
                _hairline(c),
                ui.Container(height=Spacing.MD),
                ui.Container(
                    height=34,
                    border_radius=Radius.LG,
                    ink=True,
                    padding=ui.Padding.symmetric(horizontal=Spacing.XL),
                    on_click=lambda e: on_reset_all(),
                    content=ui.Row(
                        spacing=Spacing.XL,
                        vertical_alignment=ui.CrossAxisAlignment.CENTER,
                        controls=[
                            ui.Icon(ui.Icons.RESTART_ALT, size=15, color=c.muted),
                            ui.Text("恢复默认设置", size=12, color=c.muted),
                        ],
                    ),
                ),
            ],
        ),
    )


def _nav_item(t: str, label: str, icon: str, c, current_tab: str, on_select_tab) -> ui.Control:
    """侧栏导航项：整行可点（原实现把 TextButton 嵌在 Container 里，
    只有文字那一点可点，行内其余位置点不动）。"""
    active = current_tab == t
    return ui.Container(
        height=38,
        border_radius=Radius.LG,
        bgcolor=ui.Colors.with_opacity(0.14, c.link) if active else None,
        padding=ui.Padding.symmetric(horizontal=Spacing.XL),
        ink=True,
        on_click=lambda e: on_select_tab(t),
        content=ui.Row(
            spacing=Spacing.XL,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            controls=[
                ui.Icon(icon, size=17, color=c.link if active else c.muted),
                ui.Text(
                    label, size=13,
                    color=c.link if active else c.text,
                    weight=ui.FontWeight.W_600 if active else ui.FontWeight.W_400,
                ),
            ],
        ),
    )


def _header(title: str, desc: str, c, on_close) -> ui.Control:
    """固定头部：标题 / 说明在左，关闭按钮在右。位于滚动区之外。"""
    return ui.Container(
        padding=ui.Padding.only(
            left=Spacing.XXXL, right=Spacing.XXL,
            top=Spacing.XXL, bottom=Spacing.XXL,
        ),
        content=ui.Row(
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            controls=[
                ui.Column(
                    spacing=Spacing.XS,
                    expand=True,
                    controls=[
                        ui.Text(title, size=19, weight=ui.FontWeight.W_700, color=c.text),
                        ui.Text(desc, size=12, color=c.muted),
                    ],
                ),
                _icon_button(
                    c, ui.Icons.CLOSE, on_close, tooltip="关闭", box=32, icon_size=18,
                ),
            ], spacing=10,
        ),
    )


# ---------------------------------------------------------------------------
# 面板分发
# ---------------------------------------------------------------------------

def _panel(
    tab: str, settings: dict, theme_mode: ui.ThemeMode, shortcut_focus: tuple,
    shortcut_mgr: ShortcutManager, on_update, on_reset_shortcuts, on_import, on_export,
    capturing: tuple, on_capture_click, on_cancel_capture_click,
    on_open_recovery=None, on_pick_backup_dir=None,
    only_modified: bool = False, set_only_modified=None,
    on_open_url=None, on_copy=None,
) -> ui.Control:
    if tab == "edit":
        return _edit_panel(settings, theme_mode, on_update)
    if tab == "appearance":
        return _appearance_panel(settings, theme_mode, on_update)
    if tab == "behavior":
        return _behavior_panel(
            settings, theme_mode, on_update, on_open_recovery, on_pick_backup_dir
        )
    if tab == "shortcuts":
        return _shortcuts_panel(
            theme_mode, shortcut_focus, shortcut_mgr, capturing,
            on_capture_click, on_cancel_capture_click,
            on_reset_shortcuts, on_import, on_export,
            only_modified, set_only_modified,
        )
    return _about_panel(theme_mode, on_open_url, on_copy)


# ---------------------------------------------------------------------------
# 编辑 tab
# ---------------------------------------------------------------------------

def _extensions_card(
    c: Colors, settings: dict, on_update: Callable[[str, object], None]
) -> ui.Control:
    """扩展语法卡片：上标 / 下标 / 文本对齐 / 提示卡四个独立开关。

    设置键名统一取自 `parser.options.EXTENSION_SETTING_KEYS`（与解析器唯一同源）。
    说明文案用「源语法 → 渲染结果」的形式，一眼看懂开关效果。
    """
    sup_key = EXTENSION_SETTING_KEYS["superscript"]
    sub_key = EXTENSION_SETTING_KEYS["subscript"]
    align_key = EXTENSION_SETTING_KEYS["text_align"]
    callout_key = EXTENSION_SETTING_KEYS["callout"]
    return _card(
        c,
        title="扩展语法",
        desc="关闭后对应语法按原始文本显示与导出；文档源码不变。",
        controls=[
            _switch_row(
                c,
                "上标",
                bool(settings.get(sup_key, True)),
                lambda e, key=sup_key: on_update(key, bool(e.control.value)),
                desc="X^2^ 渲染为 X²",
            ),
            _switch_row(
                c,
                "下标",
                bool(settings.get(sub_key, True)),
                lambda e, key=sub_key: on_update(key, bool(e.control.value)),
                desc="H~2~O 渲染为 H₂O",
            ),
            _switch_row(
                c,
                "文本对齐",
                bool(settings.get(align_key, True)),
                lambda e, key=align_key: on_update(key, bool(e.control.value)),
                desc='<div align="center"> … </div> 渲染为居中对齐（另含左 / 右 / 两端对齐）',
            ),
            _switch_row(
                c,
                "提示卡",
                bool(settings.get(callout_key, True)),
                lambda e, key=callout_key: on_update(key, bool(e.control.value)),
                desc="> [!NOTE] 渲染为提示卡（五种类型 · 标题可自定义 · 可折叠）",
            ),
        ],
    )


def _date_highlight_card(
    c: Colors, settings: dict, on_update: Callable[[str, object], None]
) -> ui.Control:
    """日期底色卡片：日期与日期时间两个独立开关。

    设置键名取自 `utils.date_syntax.DATE_HIGHLIGHT_SETTING_KEYS`（与渲染层唯一同源）。
    两类底色仅作用于行内文本样式，不改变文档源码与排版宽度。
    """
    date_key = DATE_HIGHLIGHT_SETTING_KEYS["date"]
    datetime_key = DATE_HIGHLIGHT_SETTING_KEYS["datetime"]
    return _card(
        c,
        title="日期底色",
        desc="为日期类文本添加浅蓝底色，与常规文本轻度区分；关闭后按普通文本显示。",
        controls=[
            _switch_row(
                c,
                "日期",
                bool(settings.get(date_key, True)),
                lambda e, key=date_key: on_update(key, bool(e.control.value)),
                desc="2026-12-27 显示浅蓝底色",
            ),
            _switch_row(
                c,
                "日期时间",
                bool(settings.get(datetime_key, True)),
                lambda e, key=datetime_key: on_update(key, bool(e.control.value)),
                desc="2026-12-27 14:58:42 显示浅蓝底色",
            ),
        ],
    )


def _edit_panel(settings: dict, theme_mode: ui.ThemeMode, on_update) -> ui.Control:
    c = get_colors(theme_mode)
    presets = normalize_presets(settings.get("frontmatter_presets"))
    # 预置值编辑回调：把某一组的新列表写回整体映射（其余两组保持不变）
    preset_editors = [
        PresetEditor(
            label=key,
            values=presets[key],
            theme_mode=theme_mode,
            hint="头文件中多选",
            on_change=lambda vals, k=key: on_update("frontmatter_presets", {**presets, k: vals}),
        )
        for key in PRESET_FIELDS
    ]
    return ui.Column(
        spacing=Spacing.XXL,
        controls=[
            _card(
                c,
                title="页面布局",
                desc="控制正文书写区域的宽度与留白。",
                controls=[
                    _slider_setting(c, settings, "content_max_width", on_update),
                    _slider_setting(c, settings, "content_padding", on_update),
                    _slider_setting(c, settings, "content_padding_top", on_update),
                ],
            ),
            _card(
                c,
                title="界面元素",
                controls=[
                    _switch_row(
                        c, "显示底部状态栏", settings["show_footer"],
                        lambda e: on_update("show_footer", e.control.value),
                        desc="显示光标行列、字数与自动保存状态。",
                    ),
                ],
            ),
            _extensions_card(c, settings, on_update),
            _date_highlight_card(c, settings, on_update),
            _card(
                c,
                title="文档头文件",
                desc=(
                    "格式化文档（Shift+Alt+F）时自动维护头文件；"
                    "更新时间取当前时间（有内容改动）或文件最后修改时间。"
                ),
                controls=[
                    _switch_row(
                        c, "格式化时维护头文件",
                        settings.get("format_frontmatter", True),
                        lambda e: on_update("format_frontmatter", e.control.value),
                        desc="类型 / 标签 / 系列为多选，其余字段在属性卡中直接编辑。",
                    ),
                    _switch_row(
                        c, "元数据默认收起",
                        settings.get("frontmatter_collapsed", True),
                        lambda e: on_update("frontmatter_collapsed", e.control.value),
                        desc="收起时仅显示类型、标签、系列与短链接的一行紧凑摘要。",
                    ),
                    _hairline(c),
                    *preset_editors,
                ],
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 外观 tab
# ---------------------------------------------------------------------------

def _appearance_panel(settings: dict, theme_mode: ui.ThemeMode, on_update) -> ui.Control:
    c = get_colors(theme_mode)
    return ui.Column(
        spacing=Spacing.XXL,
        controls=[
            _card(
                c,
                title="字体与排版",
                desc=(
                    "行高控制段落内部的行距；"
                    "段间距控制段落与段落之间额外留出的空白（以正文行高为 1 行，0 = 不留）。"
                ),
                controls=[
                    _slider_setting(c, settings, "body_font_size", on_update),
                    _slider_setting(c, settings, "line_height", on_update),
                    _slider_setting(c, settings, PARAGRAPH_SPACING_SETTING_KEY, on_update),
                ],
            ),
            _card(
                c,
                title="代码主题",
                desc="分别指定亮色与暗色模式下的代码块高亮配色。",
                controls=[
                    _dropdown_row(c, "代码主题（暗）", settings["code_theme_dark"],
                                  ["ATOM_ONE_DARK", "GITHUB", "VS2015"],
                                  lambda v: on_update("code_theme_dark", v)),
                    _dropdown_row(c, "代码主题（亮）", settings["code_theme_light"],
                                  ["GITHUB", "ATOM_ONE_LIGHT", "VS2015"],
                                  lambda v: on_update("code_theme_light", v)),
                ],
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 行为 tab
# ---------------------------------------------------------------------------

def _behavior_panel(
    settings: dict,
    theme_mode: ui.ThemeMode,
    on_update,
    on_open_recovery=None,
    on_pick_backup_dir=None,
) -> ui.Control:
    c = get_colors(theme_mode)
    return ui.Column(
        spacing=Spacing.XXL,
        controls=[
            _card(
                c,
                title="编辑行为",
                controls=[
                    _switch_row(
                        c, "记住聚焦模式", settings["remember_focus_mode"],
                        lambda e: on_update("remember_focus_mode", e.control.value),
                    ),
                    _switch_row(
                        c, "显示工具栏", settings["show_toolbar"],
                        lambda e: on_update("show_toolbar", e.control.value),
                    ),
                    _switch_row(
                        c, "显示行号", settings["show_line_numbers"],
                        lambda e: on_update("show_line_numbers", e.control.value),
                    ),
                    _dropdown_row(c, "导出默认格式", settings["export_format"],
                                  ["html", "pdf", "md"],
                                  lambda v: on_update("export_format", v)),
                ],
            ),
            _card(
                c,
                title="会话恢复",
                controls=[
                    _switch_row(
                        c, "关闭时记住会话", settings.get("restore_session", True),
                        lambda e: on_update("restore_session", e.control.value),
                        desc=(
                            "下次启动恢复上次打开的文件夹、文件标签、拆分布局与视野中文档的滚动位置。"
                            "关闭开关会清除已记住的会话（含工作区文件夹）。"
                        ),
                    ),
                ],
            ),
            _card(
                c,
                title="自动保存",
                controls=[
                    _switch_row(
                        c, "启用自动保存", settings["auto_save"],
                        lambda e: on_update("auto_save", e.control.value),
                    ),
                    _slider_setting(c, settings, "auto_save_interval", on_update),
                    _switch_row(
                        c, "窗口失焦时立即保存", settings.get("auto_save_on_blur", True),
                        lambda e: on_update("auto_save_on_blur", e.control.value),
                    ),
                    _switch_row(
                        c, "切换/关闭文档时立即保存", settings.get("auto_save_on_switch", True),
                        lambda e: on_update("auto_save_on_switch", e.control.value),
                    ),
                ],
            ),
            _card(
                c,
                title="备份与恢复",
                controls=[
                    _switch_row(
                        c, "启用自动备份", settings.get("backup_enabled", True),
                        lambda e: on_update("backup_enabled", e.control.value),
                    ),
                    _slider_setting(c, settings, "backup_interval", on_update),
                    _slider_setting(c, settings, "backup_retention_days", on_update),
                    _slider_setting(c, settings, "recover_untitled_days", on_update),
                    _switch_row(
                        c, "检测外部修改", settings.get("detect_external_changes", True),
                        lambda e: on_update("detect_external_changes", e.control.value),
                        desc="文件被其它程序改动时提示重新载入。",
                    ),
                    _hairline(c),
                    _value_row(
                        c,
                        "备份目录",
                        ui.Row(
                            spacing=Spacing.SM,
                            vertical_alignment=ui.CrossAxisAlignment.CENTER,
                            controls=[
                                ui.Container(
                                    expand=True,
                                    padding=ui.Padding.symmetric(
                                        horizontal=Spacing.MD, vertical=Spacing.SM,
                                    ),
                                    border_radius=Radius.MD,
                                    bgcolor=ui.Colors.with_opacity(0.04, c.text),
                                    border=_all_border(1, c.border),
                                    content=ui.Text(
                                        value=settings.get("backup_dir") or "（平台默认路径）",
                                        size=12, color=c.muted, max_lines=1,
                                        overflow=ui.TextOverflow.ELLIPSIS,
                                    ),
                                ),
                                ui.TextButton(
                                    "选择目录",
                                    on_click=lambda e: (
                                        on_pick_backup_dir() if on_pick_backup_dir else None
                                    ),
                                ),
                            ],
                        ),
                    ),
                    _value_row(
                        c,
                        "历史备份",
                        ui.Row(
                            spacing=Spacing.SM,
                            controls=[
                                ui.TextButton(
                                    "恢复未保存的草稿",
                                    icon=ui.Icons.RESTORE_PAGE,
                                    on_click=lambda e: (
                                        on_open_recovery() if on_open_recovery else None
                                    ),
                                ),
                            ],
                        ),
                        desc="从历史备份中找回误删或未及时保存的内容。",
                    ),
                ],
            ),
        ],
    )


# ---------------------------------------------------------------------------
# 快捷键 tab
# ---------------------------------------------------------------------------

def _shortcut_diff(current: str, default: str) -> str:
    """判断当前键位相对默认的偏离程度，返回角标文案（空串 = 与默认一致）。

    比对前先 `normalize`（去空格、小写、键别名归一），否则 `ctrl+comma` 与
    `ctrl+,` 这类等价写法会被误判成「已修改」。
    """
    cur, dft = normalize(current), normalize(default)
    if cur == dft:
        return ""
    if not cur:
        return "已清空"
    if not dft:
        return "已自定义"
    return "已修改"


def _shortcuts_panel(
    theme_mode: ui.ThemeMode, shortcut_focus: tuple, shortcut_mgr: ShortcutManager,
    capturing: tuple, on_capture_click, on_cancel_capture_click,
    on_reset_shortcuts, on_import, on_export,
    only_modified: bool = False, set_only_modified=None,
) -> ui.Control:
    c = get_colors(theme_mode)
    rows, total, changed = _action_rows(
        shortcut_mgr, theme_mode, shortcut_focus, capturing,
        on_capture_click, on_cancel_capture_click, only_modified,
    )
    # 过滤后可能一行不剩：区分「本来就是全默认」与「有改动但被筛掉」
    empty_msg = "所有快捷键均为默认设置。" if changed == 0 else "没有符合条件的快捷键。"
    return ui.Column(
        spacing=Spacing.XXL,
        controls=[
            # 工具栏
            ui.Row(
                controls=[
                    ui.Column(
                        controls=[
                            ui.Text("快捷键管理", size=14, weight=ui.FontWeight.W_600,
                                    color=c.text),
                            ui.Text(
                                "点击「修改」后按下新组合键，立即生效。Esc 取消，Backspace 清空。",
                                size=12, color=c.muted,
                            ),
                        ],
                        spacing=Spacing.XS,
                        expand=True,
                    ),
                    ui.TextButton("导入方案", on_click=lambda e: on_import()),
                    ui.TextButton("导出方案", on_click=lambda e: on_export()),
                    ui.TextButton("恢复全部默认", on_click=lambda e: on_reset_shortcuts()),
                ],
                vertical_alignment=ui.CrossAxisAlignment.CENTER, spacing=10,
            ),
            # 改动概览 + 过滤开关
            _modified_summary(c, changed, total, only_modified, set_only_modified),
            # 冲突卡片
            ui.Row(
                controls=[
                    _conflict_card("浏览态", shortcut_mgr.conflict_summary("browse"), c),
                    _conflict_card("编辑态", shortcut_mgr.conflict_summary("edit"), c),
                ],
                spacing=Spacing.XL,
            ),
            _fixed_keys_hint(c),
            # 动作列表（单层滚动：由外层内容区承载，此处不再自带滚动）
            ui.Container(
                border_radius=Radius.XL,
                border=_all_border(1, c.border),
                padding=ui.Padding.all(Spacing.XL),
                content=ui.Column(
                    controls=rows or [
                        ui.Container(
                            padding=ui.Padding.all(Spacing.XXL),
                            alignment=ui.Alignment.CENTER,
                            content=ui.Text(empty_msg, size=12, color=c.muted),
                        )
                    ],
                    spacing=Spacing.SM,
                ),
            ),
        ],
    )


def _modified_summary(c, changed: int, total: int, only_modified: bool, set_only_modified) -> ui.Control:
    """改动概览条：左为统计，右为「只看已修改」开关。"""
    if changed:
        tone = _AMBER
        head = f"已调整 {changed} 项"
        tail = f"共 {total} 项，其余与默认一致。"
    else:
        tone = _OK
        head = "全部为默认键位"
        tail = f"共 {total} 项，未做任何修改。"
    return ui.Container(
        padding=ui.Padding.symmetric(horizontal=Spacing.XL, vertical=Spacing.LG),
        border_radius=Radius.LG,
        bgcolor=ui.Colors.with_opacity(0.08, tone),
        content=ui.Row(
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            controls=[
                ui.Icon(
                    ui.Icons.CHECK_CIRCLE_OUTLINE if not changed else ui.Icons.EDIT,
                    size=15, color=tone,
                ),
                ui.Container(width=Spacing.MD),
                ui.Text(head, size=12, weight=ui.FontWeight.W_600, color=tone),
                ui.Text(tail, size=11, color=c.muted),
                ui.Container(expand=True),
                ui.ft.Switch(
                    label="只看已修改",
                    label_position=ui.LabelPosition.LEFT,
                    label_text_style=ui.TextStyle(size=12, color=c.muted),
                    value=bool(only_modified),
                    disabled=not total,
                    on_change=(
                        (lambda e: set_only_modified(bool(e.control.value)))
                        if set_only_modified else None
                    ),
                ),
            ], spacing=10,
        ),
    )


def _fixed_keys_hint(c) -> ui.Control:
    """固定导航键说明（不可自定义）。"""
    return ui.Container(
        padding=ui.Padding.symmetric(horizontal=Spacing.XL, vertical=Spacing.LG),
        border_radius=Radius.LG,
        bgcolor=ui.Colors.with_opacity(0.06, c.muted),
        content=ui.Column(
            controls=[
                ui.Text("固定导航键（不可自定义）", size=11,
                        weight=ui.FontWeight.W_600, color=c.muted),
                ui.Text("Ctrl+0~6 切换标题级别（0=正文，1~6=H1~H6）",
                        size=11, color=c.muted),
                ui.Text("方向键 / Home / End / PageUp / PageDown 光标导航",
                        size=11, color=c.muted),
            ],
            spacing=Spacing.XS,
        ),
    )


def _conflict_card(label: str, summary: str | None, c) -> ui.Control:
    tone = _DANGER if summary else _OK
    return ui.Container(
        expand=True,
        padding=ui.Padding.symmetric(horizontal=Spacing.XL, vertical=Spacing.LG),
        border_radius=Radius.XL,
        bgcolor=ui.Colors.with_opacity(0.08, tone),
        content=ui.Column(
            controls=[
                ui.Row(
                    spacing=Spacing.MD,
                    controls=[
                        ui.Icon(
                            ui.Icons.ERROR_OUTLINE if summary else ui.Icons.CHECK_CIRCLE_OUTLINE,
                            size=14, color=tone,
                        ),
                        ui.Text(f"{label}快捷键", size=12,
                                weight=ui.FontWeight.W_700, color=tone),
                    ],
                ),
                ui.Text(summary or "无冲突", size=11, color=tone if summary else c.muted),
            ],
            spacing=Spacing.XS,
        ),
    )


def _action_rows(
    shortcut_mgr: ShortcutManager, theme_mode: ui.ThemeMode,
    shortcut_focus: tuple, capturing: tuple,
    on_capture_click, on_cancel_capture_click,
    only_modified: bool = False,
) -> tuple[list[ui.Control], int, int]:
    """构造动作行，返回 (控件列表, 总项数, 已修改项数)。

    按「层 → 分类」两级分组：层用大标题，分类用小标题并汇总该分类下的改动条数。
    分类顺序取自 `ACTION_REGISTRY` 的登记顺序（保序分组），不额外维护顺序表。
    """
    c = get_colors(theme_mode)
    focus_key = tuple(shortcut_focus or (None, None))
    rows: list[ui.Control] = []
    total = 0
    changed_total = 0

    for layer in shortcut_mgr.layers():
        layer_actions = shortcut_mgr.actions_for_layer(layer)
        cmap = shortcut_mgr.conflict_map(layer)

        # 先算各动作的当前/默认/角标，再按分类分组
        entries: list[tuple] = []
        for action in layer_actions:
            current = shortcut_mgr.shortcut(layer, action.id)
            default = action.default.get(layer, "")
            badge = _shortcut_diff(current, default)
            entries.append((action, current, default, badge))
            total += 1
            if badge:
                changed_total += 1

        visible = [e for e in entries if e[3]] if only_modified else entries
        if not visible:
            continue

        rows.append(
            ui.Container(
                padding=ui.Padding.only(top=Spacing.SM, bottom=Spacing.XS),
                content=ui.Row(
                    spacing=Spacing.MD,
                    controls=[
                        ui.Text("浏览态" if layer == "browse" else "编辑态",
                                size=13, weight=ui.FontWeight.W_700, color=c.text),
                        ui.Text(f"{len(visible)} 项", size=11, color=c.muted),
                    ],
                ),
            )
        )

        groups: dict[str, list[tuple]] = {}
        for entry in visible:
            groups.setdefault(entry[0].category, []).append(entry)

        for category, items in groups.items():
            cat_changed = sum(1 for e in items if e[3])
            head: list[ui.Control] = [
                ui.Text(category, size=11, weight=ui.FontWeight.W_600, color=c.muted),
                ui.Text(f"{len(items)} 项", size=10, color=c.muted),
            ]
            if cat_changed:
                head.append(_badge(c, f"{cat_changed} 项已调整", _AMBER))
            rows.append(
                ui.Container(
                    padding=ui.Padding.only(top=Spacing.XL, bottom=Spacing.XS),
                    content=ui.Row(spacing=Spacing.MD, controls=head),
                )
            )
            for action, current, default, badge in items:
                is_conflict = bool(current and current in cmap)
                rows.append(_action_row(
                    action, layer, current, default, badge, is_conflict,
                    (layer, action.id) == focus_key,
                    c, shortcut_mgr,
                    capturing, on_capture_click, on_cancel_capture_click,
                ))

    return rows, total, changed_total


def _format_combo_display(combo: str) -> str:
    """把 'ctrl+shift+s' 显示为 'Ctrl+Shift+S'，便于阅读。"""
    if not combo:
        return "未绑定"
    parts = []
    for part in combo.split("+"):
        if part in ("ctrl", "shift", "alt"):
            parts.append(part.capitalize())
        elif part == ",":
            parts.append(",")
        else:
            parts.append(part.upper())
    return "+".join(parts)


def _action_row(
    action, layer: str, current: str, default: str, badge: str, is_conflict: bool,
    is_focused: bool, c, shortcut_mgr: ShortcutManager,
    capturing: tuple, on_capture_click, on_cancel_capture_click,
) -> ui.Control:
    is_capturing = capturing == (layer, action.id)
    row_key = f"{layer}:{action.id}"

    # 左侧：动作名（+ 已修改角标）+ 说明
    name_row: list[ui.Control] = [
        ui.Text(action.label, size=13, weight=ui.FontWeight.W_600, color=c.text),
    ]
    if badge:
        name_row.append(_badge(c, badge, _DANGER if badge == "已清空" else _AMBER))
    left = ui.Column(
        controls=[
            ui.Row(spacing=Spacing.MD, controls=name_row),
            ui.Text(
                f"{action.category} · {action.description}"
                + (f" · 默认 {_format_combo_display(default)}" if badge and default else ""),
                size=11, color=c.muted,
            ),
        ],
        spacing=Spacing.XS,
        expand=True,
    )

    if is_capturing:
        # 捕获中：提示 + 取消按钮
        right = ui.Row(
            controls=[
                ui.Container(
                    padding=ui.Padding.symmetric(horizontal=Spacing.LG, vertical=Spacing.MD),
                    border_radius=Radius.MD,
                    bgcolor=ui.Colors.with_opacity(0.12, c.link),
                    content=ui.Text("按下新组合键…（Esc 取消，Backspace 清空）",
                                    size=11, color=c.link, weight=ui.FontWeight.W_600),
                ),
                ui.TextButton("取消", on_click=lambda e: on_cancel_capture_click()),
            ],
            spacing=Spacing.SM,
        )
        bgcolor = ui.Colors.with_opacity(0.08, c.link)
        border = _all_border(1, c.link)
    else:
        # 正常态：只读 kbd 标签 + 修改 + 恢复默认
        # 不回退显示默认键：否则「已清空」角标旁边写着 Ctrl+S，自相矛盾。
        # 默认键改在下方说明里以「默认 Ctrl+S」给出，语义不冲突。
        kbd_display = current or ""
        kbd_color = _DANGER if is_conflict else c.text
        kbd_border = _DANGER if is_conflict else c.border
        kbd_bg = (
            ui.Colors.with_opacity(0.10, _DANGER) if is_conflict
            else ui.Colors.with_opacity(0.04, c.text)
        )
        right = ui.Row(
            controls=[
                ui.Container(
                    width=160,
                    padding=ui.Padding.symmetric(horizontal=Spacing.MD, vertical=Spacing.SM),
                    border_radius=Radius.MD,
                    bgcolor=kbd_bg,
                    border=_all_border(1, kbd_border),
                    alignment=ui.Alignment.CENTER,
                    content=ui.Text(_format_combo_display(kbd_display),
                                    size=12, color=kbd_color),
                ),
                ui.TextButton(
                    "修改",
                    on_click=lambda e, lyr=layer, a=action.id: on_capture_click(lyr, a),
                ),
                ui.TextButton(
                    "恢复默认",
                    on_click=lambda e, lyr=layer, a=action.id: shortcut_mgr.reset(lyr, a),
                    disabled=(not default) or (not badge),
                ),
            ],
            spacing=Spacing.SM,
        )
        # 冲突定位高亮（update_setting 写入 shortcuts 后指向首个冲突项）
        bgcolor = ui.Colors.with_opacity(0.05, c.link) if is_focused else None
        border = _all_border(1, c.link) if is_focused else None

    return ui.Container(
        key=row_key,
        bgcolor=bgcolor,
        border=border,
        border_radius=Radius.XL,
        padding=ui.Padding.symmetric(horizontal=Spacing.LG, vertical=Spacing.MD),
        content=ui.Row(
            controls=[left, right],
            alignment=ui.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ui.CrossAxisAlignment.CENTER, spacing=10,
        ),
    )


# ---------------------------------------------------------------------------
# 关于 tab
# ---------------------------------------------------------------------------

def _about_row(
    c, icon, label: str, value: str, *, on_open=None, on_copy_value=None,
    tooltip: str = "",
) -> ui.Control:
    """关于页的信息行：图标 + 标题 + 值 + 右侧操作按钮。

    回调契约（两者都接收**本行的值**，不是零参）：
    - `on_open(value)`：用系统浏览器打开；邮箱行在这里把值转成 `mailto:`。
    - `on_copy_value(value)`：复制到剪贴板。
    两者都为 None 时该行不渲染对应按钮。
    """
    actions: list[ui.Control] = []
    if on_copy_value:
        actions.append(_icon_button(
            c, ui.Icons.CONTENT_COPY, lambda: on_copy_value(value),
            tooltip="复制", box=26, icon_size=14,
        ))
    if on_open:
        actions.append(_icon_button(
            c, ui.Icons.OPEN_IN_NEW, lambda: on_open(value),
            tooltip=tooltip or "在浏览器中打开", box=26, icon_size=15,
        ))
    return ui.Row(
        spacing=Spacing.LG,
        vertical_alignment=ui.CrossAxisAlignment.CENTER,
        controls=[
            ui.Container(
                width=28, height=28,
                border_radius=Radius.MD,
                alignment=ui.Alignment.CENTER,
                bgcolor=ui.Colors.with_opacity(0.08, c.text),
                content=ui.Icon(icon, size=15, color=c.muted),
            ),
            ui.Text(label, width=76, size=12, color=c.text),
            ui.Container(
                expand=True,
                content=ui.Text(value, size=12, color=c.muted, max_lines=1,
                                overflow=ui.TextOverflow.ELLIPSIS),
            ),
            *actions,
        ],
    )


def _about_panel(theme_mode: ui.ThemeMode, on_open_url=None, on_copy=None) -> ui.Control:
    """关于页：版本信息 + 联系邮箱 / 官方社群 / 用户手册 + 相关链接。

    外链与版本全部取自 `config/app_meta`（唯一来源），此处不写死任何 URL。
    """
    c = get_colors(theme_mode)
    version = app_meta.app_version()
    email = (app_meta.SUPPORT_EMAIL or "").strip()
    community = (app_meta.COMMUNITY_URL or "").strip()
    manual = (app_meta.USER_MANUAL_URL or "").strip()

    hero = ui.Container(
        padding=ui.Padding.all(Spacing.XXL),
        border_radius=Radius.XL,
        bgcolor=ui.Colors.with_opacity(0.06, c.link),
        content=ui.Row(
            spacing=Spacing.XXL,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
            controls=[
                ui.Container(
                    width=56, height=56,
                    border_radius=Radius.XXL,
                    alignment=ui.Alignment.CENTER,
                    bgcolor=ui.Colors.with_opacity(0.16, c.link),
                    content=ui.Icon(ui.Icons.ARTICLE_OUTLINED, size=28, color=c.link),
                ),
                ui.Column(
                    spacing=Spacing.XS,
                    expand=True,
                    controls=[
                        ui.Text(app_meta.APP_NAME, size=18,
                                weight=ui.FontWeight.W_700, color=c.text),
                        ui.Row(
                            spacing=Spacing.MD,
                            controls=[
                                _badge(c, f"v{version}", c.link),
                                ui.Text(app_meta.APP_TAGLINE, size=12, color=c.muted),
                            ],
                        ),
                    ],
                ),
            ],
        ),
    )

    version_rows: list[ui.Control] = [
        _about_row(c, ui.Icons.TAG, "版本", version,
                   on_copy_value=(lambda v: on_copy(v)) if on_copy else None,
                   tooltip="复制版本号"),
        _about_row(c, ui.Icons.MEMORY, "运行环境", app_meta.runtime_summary(),
                   on_copy_value=(lambda v: on_copy(v)) if on_copy else None,
                   tooltip="复制运行环境"),
        _about_row(c, ui.Icons.FINGERPRINT, "作者", app_meta.APP_AUTHOR),
        _about_row(c, ui.Icons.BALANCE, "开源许可", app_meta.APP_LICENSE),
    ]

    support_rows: list[ui.Control] = [
        _about_row(
            c, ui.Icons.MAIL_OUTLINE, "联系邮箱",
            email or "未配置",
            on_open=(lambda v: on_open_url(app_meta.mailto(v)))
            if (on_open_url and email) else None,
            on_copy_value=(lambda v: on_copy(v)) if (on_copy and email) else None,
            tooltip="用邮件客户端写信",
        ),
        _about_row(
            c, ui.Icons.GROUPS_OUTLINED, "官方社群",
            community or "未配置",
            on_open=(lambda v: on_open_url(v))
            if (on_open_url and community) else None,
            on_copy_value=(lambda v: on_copy(v)) if (on_copy and community) else None,
        ),
        _about_row(
            c, ui.Icons.MENU_BOOK_OUTLINED, "用户手册",
            manual or "未配置",
            on_open=(lambda v: on_open_url(v))
            if (on_open_url and manual) else None,
            on_copy_value=(lambda v: on_copy(v)) if (on_copy and manual) else None,
        ),
    ]

    link_rows: list[ui.Control] = [
        _about_row(
            c, getattr(ui.Icons, icon_name), title, url,
            on_open=(lambda v: on_open_url(v)) if on_open_url else None,
            on_copy_value=(lambda v: on_copy(v)) if on_copy else None,
        )
        for icon_name, title, url in app_meta.EXTRA_LINKS
    ]

    return ui.Column(
        spacing=Spacing.XXL,
        controls=[
            hero,
            _card(c, title="版本信息", controls=version_rows),
            _card(
                c,
                title="联系与支持",
                desc="遇到问题或想反馈建议，欢迎通过以下渠道联系。",
                controls=support_rows,
            ),
            _card(c, title="相关链接", controls=link_rows),
        ],
    )
