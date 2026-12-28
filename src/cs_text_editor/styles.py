"""共享样式常量与段→TextStyle 映射。

职责：
- 主题配色（亮/暗两套 Colors、get_colors / _current_colors）
- 块级排版（block_text_size / block_weight / list_color_level）
- 段样式映射（segment_style / prefix_style / mono_text_style）
- 通用 Border 工具（only_border）

依赖项：models（BlockType / SegType / Segment）、ui（字体族取自 cs-ui）。
对外接口：见每条 def 与模块顶层常量 FONT_MAIN / FONT_MONO / FONT_BOLD。

文本测量与图片尺寸相关功能已迁移至 utils/text_layout.py；
本模块仅保留样式与配色职责，避免职责重叠。
"""

from dataclasses import dataclass, field

import ui

from cs_text_editor.models.document import (
    BlockType,
    Segment,
    SegType,
)

# 字体族：名字取自 cs-ui（`ui.core.fonts`），本应用不携带、不登记任何字体文件。
# - FONT_MAIN：随包正文族（阿里巴巴普惠体 3.0）。粗体不用手写族名——cs-ui 装了
#   "按字重选族"钩子，weight ≥ 600 自动落到同族 Bold 字面（Flutter 不合成粗体）。
# - FONT_MONO：随包等宽族（JetBrains Mono）。代码块 / 行内代码 / 公式 / 行号用它；
#   其中中文缺字按 cs-ui 等宽回退链优先落到随包普惠体（Regular / Bold）。
#
# 两者都只是"别名"，不是本项目的配置：换字体只改 cs-ui 一处，全应用跟着变。
# FONT_BOLD 是同族的真 Bold 字面（85 Bold）——渲染层由 cs-ui 的字重钩子自动
# 切过去，测量层（pixel_layout）也得跟着用，否则粗体行会比测量宽 ~2%。
FONT_MAIN = ui.BODY_FAMILY
FONT_MONO = ui.monospace_family()
FONT_BOLD = ui.family_for_weight(ui.FontWeight.BOLD, FONT_MAIN)
# 回退链（与族名成对）：cs-ui 的字体配置 = 族名 + 平台回退链。等宽族（JetBrains Mono）
# 不含 CJK 字形，显式写了 font_family 的控件必须同时带上对应回退链，中文才会按
# cs-ui 配置优先落到随包普惠体（Regular / Bold），再落到系统字体兜底。
FONT_MAIN_FALLBACK = ui.body_font_fallback()
FONT_MONO_FALLBACK = ui.monospace_font_fallback()

# 顶栏行高（逻辑像素）：标签行与大纲头部共用同一高度，使两列顶栏连成**同一条水平带**
# ——底边线重合、下方内容区（编辑区 / 大纲列表）顶部齐平。
# 32 即大纲头部的内容固有高（上下 padding LG×2 + 单行 11px 文本），与本项目
# 「紧凑面板头」的既有尺度一致（对照 views/code_block.py 的 _HEADER_H=22、
# views/status_bar.py 的 22）。
# 真机实测（PrintWindow 逐列行程编码）：改前标签行 66/1.5=44、大纲头部 48/1.5=32，
# 两条底边线相差 12px，顶栏出现可见台阶。
# ⚠ 改动本值必须同时保证两处内容不被裁切：标签栏本体是 cs-ui 的
# ``AdvancedTabs``（views/tab_bar.py 适配），本值作为它的 ``tab_height``（标签
# 本体高；栏总高 = 本值 + 1px 底边线）。cs-ui 的按钮同样用定尺寸
# ``Container(ink=True)``、宽度按标签高度收（**不能换回 ft.IconButton**——Material
# 的最小点击区会把它撑到 40px 固有高，直接顶破本值）。tests/test_topbar_height.py
# 守护该不变式（标签面高 == TOPBAR_H、栏总高 == TOPBAR_H + 1、底线与大纲共线）。
TOPBAR_H = 32


# ---------------------------------------------------------------------------
# 主题配色：亮/暗两套，科学、有序、清爽、科技、专业
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Colors:
    """主题颜色集合。"""

    bg: str
    surface: str
    text: str
    muted: str
    link: str
    code_bg: str  # 行内代码背景
    code_fg: str  # 行内代码文字
    strike: str
    math_fg: str
    math_bg: str
    quote_fg: str
    quote_bar: str
    quote_bg: str  # 引用块兜底背景色（无 heading_colors 时；正常按级别色衍生）
    code_block_bg: str
    code_block_fg: str
    hover: str
    active_bg: str  # 正在编辑的段淡黄底
    toolbar_bg: str
    border: str
    date_bg: str  # 日期 / 日期时间行内背景（浅蓝，与常规文本轻度区分）
    # 输入框填充底（侧边栏搜索 / 替换 / 过滤框）：比 surface 略深一档，
    # 让"可输入"这块在自己的面板里立起来；不能直接用 bg —— 亮色下 #FAFBFC
    # 与侧栏的 #FFFFFF 几乎同色，输入框会显得"虚"，只剩一圈淡边框。
    input_bg: str = "#F2F4F7"
    # 次级按钮文字色：比 muted 深一档，在弹层/工具栏底上达到 WCAG AA（≥4.5:1）
    # ——muted 用于提示性小字，直接当按钮标签时亮色主题对比度只有 ~2.9，看不清
    muted_strong: str = "#5C6573"
    highlight_bg: str = "#FBF2A8"  # ==高亮== 背景（Typora 式柔和荧光笔黄）
    supsub_fg: str = "#5C6573"  # 上下标文字色（亮色下达到 WCAG AA，小字号也看得清）
    # 提示卡（GitHub callout）配色：类型 → 强调色（图标 / 标题 / 左强调条）与卡片底色
    callout_accent: dict[str, str] = field(default_factory=dict)
    callout_bg: dict[str, str] = field(default_factory=dict)
    # 搜索匹配段高亮（区别于 ==高亮== 语法，独立 token 便于单独调色）
    search_match_bg: str = "#FFE082"  # 搜索匹配段背景（亮黄）
    search_match_fg: str = "#1F2329"  # 搜索匹配段文字
    # 文档内搜索浮层：当前跳转定位的激活匹配背景（橙黄，比普通匹配更深/更饱和）
    search_active_bg: str = "#FFB300"  # 搜索当前激活匹配背景（橙黄）
    heading_colors: dict[int, str] = field(default_factory=dict)
    # diff 对比配色（GitHub 风格绿增红删）
    diff_add_bg: str = "#e6ffed"  # 新增行背景
    diff_del_bg: str = "#ffeef0"  # 删除行背景
    diff_gap_add_bg: str = "#f0fff4"  # 新增侧间隙背景（更浅）
    diff_gap_del_bg: str = "#fff5f5"  # 删除侧间隙背景（更浅）
    # Git 变更标记色：键为变更类型字符串（services.git.models.ChangeKind 的值：
    # added / modified / deleted / renamed / copied / type_changed / untracked /
    # ignored / conflicted）。取色口统一为 styles.git_status_color()，禁止各处
    # 另写一套色值——否则侧边栏 Git 面板、状态栏角标、diff 头部三处会逐渐漂移。
    git: dict[str, str] = field(default_factory=dict)


# 亮色：浅色商务科技配色，简洁专业，适配白天办公场景
# - bg 采用极浅冷调米白（FAFBFC），降低纯白刺眼感，长时间阅读更舒适
# - surface 纯白保留，与 bg 形成微妙层次，强化"卡片浮起"语义
# - 标题色采用商务科技色阶：海军蓝→亮蓝→深青→雅紫→焦糖橙→石板灰
#   每级色相相邻但有明显明度差，层级递进清晰，规避高饱和彩虹色
# - 边框/引用条统一偏冷中性灰，视觉干净克制
_LIGHT = Colors(
    bg="#FAFBFC",           # 极浅冷调米白，缓解纯白刺眼
    surface="#FFFFFF",       # 纯白表面，与 bg 微妙分层
    text="#1F2329",          # 深炭黑，高对比锐利
    muted="#8A919E",         # 中性灰，弱化辅助信息
    link="#1677FF",          # Ant Design 蓝，专业商务
    code_bg="#F2F3F5",       # 浅灰底，行内代码
    code_fg="#C7254E",       # 经典红，代码字符
    strike="#8A919E",
    math_fg="#C41E7A",       # 深紫红，公式
    math_bg="#FAF0F5",       # 浅紫粉底
    quote_fg="#595959",
    quote_bar="#DDE0E6",     # 偏冷中性灰，去黄感
    quote_bg="#EEF4FC",      # 极浅蓝底（引用整块背景）
    callout_accent={
        "note": "#0969DA",        # 蓝 · 提示关注
        "tip": "#1A7F37",         # 绿 · 有帮助的建议
        "important": "#8250DF",   # 紫 · 关键必读
        "warning": "#D97706",     # 橙 · 警告风险
        "caution": "#CF222E",     # 红 · 负面后果
    },
    callout_bg={
        "note": "#EAF2FE",
        "tip": "#E8F5EC",
        "important": "#F2ECFD",
        "warning": "#FFF4E2",
        "caution": "#FDECEC",
    },
    code_block_bg="#F6F8FA", # GitHub 风格浅灰
    code_block_fg="#1F2329",
    hover="#F0F7FF",         # 浅蓝 hover
    active_bg="#FFFBEA",     # 淡黄激活态
    toolbar_bg="#F1F3F7",    # 工具栏底，与 bg 明显分层
    border="#E5E8ED",        # 偏冷边框灰
    date_bg="#E8F2FE",       # 日期 / 日期时间浅蓝底（柔和但可辨，不抢正文）
    search_active_bg="#FFB300",  # 激活匹配：饱和橙黄（普通匹配 #FFE082 之上更醒目）
    heading_colors={
        1: "#1A4480",  # 深海军蓝 - 最高层级，权威
        2: "#2C7BE5",  # 亮蓝 - 主结构
        3: "#0E7C66",  # 深青绿 - 章节分隔
        4: "#6B5B95",  # 雅致紫 - 子小节
        5: "#B54708",  # 焦糖橙 - 次级
        6: "#5C6573",  # 石板灰 - 最低级
    },
    # Git 变更标记色：沿用本主题既有色阶（绿=新增、橙=修改、红=删除/冲突、
    # 紫=重命名、灰=忽略），与 heading_colors 同一套色相语言。
    git={
        "added": "#1A7F37",       # 新增（GitHub 绿）
        "modified": "#B54708",    # 已修改（焦糖橙，同 H5）
        "deleted": "#CF222E",     # 已删除（GitHub 红）
        "renamed": "#8250DF",     # 已重命名（雅致紫）
        "copied": "#0E7C66",      # 已复制（深青绿）
        "type_changed": "#6B5B95",  # 类型变更
        "untracked": "#1A7F37",   # 未跟踪（同绿，语义为「待加入」）
        "ignored": "#8A919E",     # 已忽略（弱化）
        "conflicted": "#CF222E",  # 冲突（红，需人工介入）
    },
)

# 暗色：暗色护眼科技配色，降低蓝光与饱和度
# - bg 由 GitHub #0D1117 (B=23 最高) 调整为 #14161A (R=G=B 平衡)，
#   降低蓝色通道占比，减少蓝光刺激；色温偏中性暖，长时间阅读更护眼
# - 标题色统一降饱和（原高饱和亮色 → 柔粉/雾感色），保留色相区分层级，
#   但去掉刺眼感，符合"护眼 + 科技 + 简洁专业"诉求
# - 行内代码/公式/链接等强调色同步降饱和，避免暗背景下高饱和闪烁
# - 边框/引用条/工具栏底统一中性偏暖灰，避免冷蓝漂移
_DARK = Colors(
    bg="#14161A",            # 中性偏暖深色，降蓝光
    surface="#1A1D22",       # 表面色，与 bg 分层
    text="#E6EDF3",          # 高对比浅文本
    muted="#8B939E",         # 略亮中性灰，弱化信息更易辨识
    link="#6BA0F5",          # 柔化蓝，降低饱和度
    code_bg="#1F242B",       # 行内代码底
    code_fg="#E88989",       # 柔粉红，替代高饱和珊瑚红
    strike="#8B939E",
    math_fg="#E891B5",       # 柔粉，替代高饱和粉
    math_bg="#281D24",       # 偏暖暗紫底
    quote_fg="#B0B8C1",
    quote_bar="#353B43",     # 偏暖中性灰
    quote_bg="#1D2733",      # 暗蓝灰底（引用整块背景）
    callout_accent={
        "note": "#58A6FF",
        "tip": "#3FB950",
        "important": "#BC8CFF",
        "warning": "#D29922",
        "caution": "#F85149",
    },
    callout_bg={
        "note": "#13243A",
        "tip": "#14291F",
        "important": "#241B33",
        "warning": "#2E2115",
        "caution": "#321A1C",
    },
    code_block_bg="#1A1D22", # 代码块底，与 surface 一致
    code_block_fg="#E6EDF3",
    hover="#1F242B",         # 偏暖 hover
    active_bg="#3A2F1A",     # 暗琥珀激活态
    toolbar_bg="#1A1D22",    # 工具栏底
    border="#2F353D",        # 偏暖边框
    date_bg="#1B2A3E",       # 日期 / 日期时间暗蓝底（暗底上低亮度浅蓝，柔和不刺眼）
    input_bg="#22262E",      # 输入框填充底（略亮于 surface，暗底上才看得出）
    muted_strong="#B0B8C1",  # 次级按钮文字（暗底上比 muted 略亮，对比度充足）
    search_active_bg="#A67B12",  # 激活匹配：暗底上的琥珀橙黄（比普通匹配 #5D4E1A 醒目）
    highlight_bg="#5D4E1A",  # 暗琥珀高亮（Typora 式，与 search_match_bg 一致更鲜明）
    search_match_bg="#5D4E1A",  # 暗琥珀搜索匹配
    search_match_fg="#E6EDF3",
    supsub_fg="#B0B8C1",
    diff_add_bg="#1a2e22",   # 暗色新增行背景
    diff_del_bg="#2e1a1d",   # 暗色删除行背景
    diff_gap_add_bg="#16201a",  # 暗色新增侧间隙
    diff_gap_del_bg="#1f1618",   # 暗色删除侧间隙
    heading_colors={
        1: "#75A4F0",  # 柔雾蓝 - 最高层级
        2: "#65C292",  # 柔薄荷绿
        3: "#4FB8C9",  # 柔青蓝
        4: "#B08FD8",  # 柔丁香紫
        5: "#DD9658",  # 柔琥珀橙
        6: "#C78787",  # 柔珊瑚红
    },
    # Git 变更标记色（暗色）：与整体主题同一套降饱和策略，避免暗底闪烁
    git={
        "added": "#8FBF7F",       # 柔绿
        "modified": "#D9A05B",    # 柔琥珀
        "deleted": "#D98C8C",     # 柔珊瑚
        "renamed": "#C08BD8",     # 柔紫
        "copied": "#4FB8C9",      # 柔青
        "type_changed": "#B08FD8",  # 柔丁香
        "untracked": "#8FBF7F",
        "ignored": "#8B939E",
        "conflicted": "#D98C8C",
    },
)


def get_colors(mode: ui.ThemeMode | str | None) -> Colors:
    """根据主题模式返回颜色集合。"""
    if mode == ui.ThemeMode.DARK:
        return _DARK
    return _LIGHT


def callout_accent_color(kind: str, c: Colors | None = None) -> str:
    """提示卡类型 → 强调色（图标 / 标题 / 左侧边条）；未知类型回退链接色。"""
    colors = _current_colors() if c is None else c
    return colors.callout_accent.get(kind, colors.link)


def callout_bg_color(kind: str, c: Colors | None = None) -> str:
    """提示卡类型 → 卡片底色；未知类型回退引用底色。"""
    colors = _current_colors() if c is None else c
    return colors.callout_bg.get(kind, colors.quote_bg)


def cs_color_scheme(mode: ui.ThemeMode | str | None) -> ui.ColorScheme:
    """把 app 调色板映射成 flet ``ColorScheme`` 的角色表（cs-ui 组件共用）。

    为什要这张表：本应用有一套手调配色（``Colors``）；而 cs-ui 的组件
    （``AdvancedTabs`` 等）只写**主题角色** —— ``SURFACE_CONTAINER_LOW``（工具栏
    底）、``OUTLINE_VARIANT``（细边线）、``ON_SURFACE_VARIANT``（次要文字）、
    ``SURFACE_CONTAINER_LOWEST``（浮层底）、``PRIMARY / ON_SURFACE / SURFACE``
    ——由 Flutter 按 ``ColorScheme`` 解析。只填 surface / on_surface / primary 时
    其余角色会落回 Material 的默认基色（偏紫的浅底、偏灰紫的描边），与本应用的
    冷灰调性打架；把它们对到 ``Colors`` 里语义相同的那一档，cs-ui 组件不必知道
    颜色、照旧写角色名，换主题 / 调配色也仍只改 ``styles`` 一处。
    """
    c = get_colors(mode)
    return ui.ColorScheme(
        surface=c.bg,
        on_surface=c.text,
        on_surface_variant=c.muted,
        outline_variant=c.border,
        primary=c.link,
        on_primary=ui.Colors.WHITE,
        surface_container_low=c.toolbar_bg,
        surface_container_lowest=c.surface,
    )


def _current_colors() -> Colors:
    """读取当前 page.theme_mode 取色；非渲染上下文回退亮色。"""
    try:
        page = ui.context.page
        if page is not None:
            return get_colors(page.theme_mode)
    except Exception:
        pass
    return _LIGHT


def block_text_size(block_type: BlockType, level: int = 0, base_size: int = 16) -> int:
    """块级正文基础字号。

    标题字号递进 30→24→20→18→16→15：每级 -2~-6px，H6 略小于正文（16）
    以"小一号+加粗"区分；正文 16，代码 14（紧凑可读）。

    base_size：正文字号基准（默认 16）。Typora 式缩放时传入缩放后的 body_font_size，
    所有字号按比例联动（标题/代码/正文均基于 base_size 等比缩放）。
    """
    _ratio = base_size / 16.0
    if block_type == BlockType.HEADING:
        return max(8, round({1: 30, 2: 24, 3: 20, 4: 18, 5: 16, 6: 15}.get(level, 16) * _ratio))
    if block_type == BlockType.CODE:
        return max(8, round(14 * _ratio))
    return base_size


# 字重递进：W_800→W_700→W_700→W_600→W_600→W_500
# 相邻级别差异 ≥100，避免 H4/H5/H6 同字重导致层级模糊
_HEADING_WEIGHTS: dict[int, ui.FontWeight] = {
    1: ui.FontWeight.W_800,
    2: ui.FontWeight.W_700,
    3: ui.FontWeight.W_700,
    4: ui.FontWeight.W_600,
    5: ui.FontWeight.W_600,
    6: ui.FontWeight.W_500,
}


def block_weight(block_type: BlockType, level: int = 0) -> ui.FontWeight:
    if block_type == BlockType.HEADING:
        return _HEADING_WEIGHTS.get(level, ui.FontWeight.NORMAL)
    return ui.FontWeight.NORMAL


# 大纲条目的**字重**递进：把上面的编辑区字重整体降一档（800→700…500→400）。
# 不是另起一套粗细，而是同一套层级在另一档字号下的换算——编辑区标题是 30→15px，
# 大纲条目只有 11~13.5px，照搬 W_800 会糊成一团。降档后「大纲里的粗细顺序」与
# 「正文里的粗细顺序」逐级一致，相邻级别仍差 ≥100（不产生同重级别）。
# tests/test_outline_color.py 守护这条对应关系。
_OUTLINE_HEADING_WEIGHTS: dict[int, ui.FontWeight] = {
    1: ui.FontWeight.W_700,
    2: ui.FontWeight.W_600,
    3: ui.FontWeight.W_600,
    4: ui.FontWeight.W_500,
    5: ui.FontWeight.W_500,
    6: ui.FontWeight.W_400,
}

# 大纲条目的**字号**阶梯：13.5 → 11，等差 -0.5（六级共 2.5px 跨度）。
# 为什么不照搬编辑区那套 30→15：那是按「正文 16px」设计的，等比缩到 12px 一档后
# H5/H6 只剩 7px，读不动。侧栏是 240px 宽的导航栏，字号能在 3px 内做出六级可辨的
# 落差就足够——其余层级差由字重（上表，逐级 -100）与缩进（每级 14px）承担，三者
# 同向递减，所以「粗 + 大 + 淡」永远指向更高的级别，不需要记映射表。
# 下限 11px：正文色的中文在 1.5 倍缩放下约 16.5 物理像素，再小就开始糊。
_OUTLINE_HEADING_SIZES: dict[int, float] = {
    1: 13.5,
    2: 13.0,
    3: 12.5,
    4: 12.0,
    5: 11.5,
    6: 11.0,
}


def outline_heading_weight(level: int) -> ui.FontWeight:
    """大纲条目字重（侧栏大纲 / 文档内 [toc] 卡片共用）。"""
    return _OUTLINE_HEADING_WEIGHTS.get(level, ui.FontWeight.NORMAL)


def outline_heading_size(level: int) -> float:
    """大纲条目字号（侧栏大纲专用；文档内 [toc] 卡片按卡片自身字号体系缩放）。

    与 `outline_heading_weight` 同向递减：级别越高越大越粗。越界回退 11px（最小档），
    保证「算错级别」只会得到最弱的一条，而不是突然变成 0 号字。
    """
    return _OUTLINE_HEADING_SIZES.get(level, 11.0)


def heading_text_color(level: int, c: Colors | None = None) -> str:
    """标题文字色：编辑区正文、侧栏大纲、文档内 [toc] 卡片**共用的唯一取色口**。

    三处标题文字都从这里取色，因此「大纲里的这一条」与「正文里的那行标题」
    颜色天然一致——对应关系由同源保证，不靠各自维护一张对照表；亮/暗主题的
    六级色阶由 `Colors.heading_colors` 提供，切主题时三处一起变
    （tests/test_outline_color.py 直接对比「大纲取到的色」与「编辑区渲染出的色」）。

    c：当前主题配色。渲染函数已持有 `_current_colors()` 时显式传入，避免重复取色。
    """
    colors = c if c is not None else _current_colors()
    return colors.heading_colors.get(level, colors.text)


def list_color_level(indent: int) -> int:
    """列表缩进（空格数）→ 1..6 色阶，与 heading_colors 共用。"""
    return min(max(indent // 2 + 1, 1), 6)


# ---------------------------------------------------------------------------
# 引用层级配色：与标题色阶（H1..H6）一一对应
# ---------------------------------------------------------------------------
# 设计口径：
# - 引用级别 1..6 ↔ 标题级别 H1..H6，强调条颜色与标题文字色**同源同值**
#   （直接调 `heading_text_color` 背后同一份 `Colors.heading_colors`），因此
#   “三级引用用三级标题色”是同源对应关系，而非另维护的第二套色表；
# - 超过 6 级（格式器允许的上限即 6，解析器可能遇到更深的输入）钳制到 6，
#   颜色继续复用最末级标题色，不循环也不报错；
# - 底色由对应级别强调色低透明度派生：同色相、轻微提亮/压暗底，逐级可辨，
#   与标题同色系但不会抢正文对比度。
QUOTE_MAX_LEVEL: int = 6
QUOTE_BAR_WIDTH: int = 3  # 引用左侧强调条宽度（与 block_edging 强调条同粗）
QUOTE_BG_ALPHA: float = 0.10  # 引用块底色不透明度（强调色同色相柔和铺底）


def quote_level(level: int) -> int:
    """引用层级归一化到 1..6（与标题六级色阶对齐；0/负数→1，7+→6）。"""
    return min(max(level, 1), QUOTE_MAX_LEVEL)


def quote_level_color(level: int, c: Colors | None = None) -> str:
    """引用层级强调色：返回与标题同级别的文字色（唯一取色口）。

    level=1..6 与 ``heading_text_color(level, c)`` 逐字相等；传入当前主题配色
    可避免重复取色。主题缺失 heading_colors 时回退 ``c.quote_bar``。
    """
    colors = c if c is not None else _current_colors()
    lvl = quote_level(level)
    return colors.heading_colors.get(lvl, colors.quote_bar)


def quote_bg_color(level: int, c: Colors | None = None) -> str:
    """引用层级底色：由同级别强调色按低透明度派生（同色相、逐级可辨）。

    无 heading_colors 时回退 ``c.quote_bg``；否则返回带 alpha 的强调色，
    由容器自身叠在背景/当前行高亮之上，不额外写死一套浅蓝色值。
    """
    colors = c if c is not None else _current_colors()
    if not colors.heading_colors:
        return colors.quote_bg
    return ui.Colors.with_opacity(QUOTE_BG_ALPHA, quote_level_color(level, colors))


# ---------------------------------------------------------------------------
# 分隔线（HR）配色：浅色、克制的“内容级”横线
# ---------------------------------------------------------------------------
# 设计口径（与整体线条体系协调）：
# - 与 `Colors.border` 同属中性灰语言、同为 1px 发丝线，但比块边界略清晰一档；
#   视觉层次为 「块边界(border) < 分隔线(HR) < 正文(text)」，分隔线不抢正文与标题；
# - 不取标题色：横线是结构分隔，不是层级语义，避免与 H1 争夺视觉重心；
# - 以 `muted` 按低不透明度派生，亮/暗主题随配色自动合成浅灰线：
#   亮色 ≈ #DCDFE2（白底上比 border #E5E8ED 深一档），
#   暗色 ≈ #383C42（深底上比 border #2F353D 亮一档），明暗对比量级一致。
HR_ALPHA: float = 0.30  # 分隔线横线不透明度（muted 中性灰派生）


def hr_color(c: Colors | None = None) -> str:
    """分隔线（HR）横线颜色：中性灰低透明度派生，保持浅色且随主题同步。

    c：当前主题配色。渲染函数已持有 `_current_colors()` 时显式传入，避免重复取色。
    """
    colors = c if c is not None else _current_colors()
    return ui.Colors.with_opacity(HR_ALPHA, colors.muted)


def git_status_color(kind: object, c: Colors | None = None) -> str:
    """Git 变更类型的标记色：侧边栏面板 / 状态栏角标 / diff 头部**共用的唯一取色口**。

    kind 接受 ``services.git.models.ChangeKind``（StrEnum，其 ``str()`` 即值）或
    任意字符串；未收录的类别回退 ``muted``。三处都从这里取色，因此同一文件在
    面板里的字母色与 diff 头部的统计色天然一致，切主题时一起变。
    """
    colors = c if c is not None else _current_colors()
    return colors.git.get(str(kind), colors.muted)


def sup_sub_font_size(base_size: int) -> int:
    """上下标字号：比正文小 4 号且不低于 10 号（渲染与测量共用的唯一口径）。"""
    return max(base_size - 4, 10)


def inline_mono_font_size(base_size: int) -> int:
    """行内等宽段（行内代码 / 行内公式）字号：比正文小 1 号且不低于 12。

    渲染（`segment_style`）与光标测量（`pixel_layout._seg_font_metrics`）共用本函数，
    避免两处各自 clamp 出不同字号导致光标偏移与点击命中失准。
    """
    return max(base_size - 1, 12)


def segment_style(seg: Segment, base_size: int = 16) -> ui.TextStyle:
    """把段类型映射为 TextStyle（渲染态）。

    支持组合格式：seg.marks 记录作用于整段的所有包裹器（如 (EMPHASIS, STRONG)
    对应 ***加粗斜体***），按 marks 累加效果。单一类型沿用原样式。
    """
    c = _current_colors()
    t = seg.seg_type

    # 原子类型（不参与组合）
    if t == SegType.INLINE_MATH:
        return ui.TextStyle(
            size=inline_mono_font_size(base_size),
            color=c.math_fg,
            bgcolor=c.math_bg,
            font_family=FONT_MONO,
            font_family_fallback=ui.monospace_font_fallback(),
            italic=True,
        )
    if t == SegType.CODESPAN:
        return ui.TextStyle(
            size=inline_mono_font_size(base_size),
            color=c.code_fg,
            bgcolor=c.code_bg,
            font_family=FONT_MONO,
            font_family_fallback=ui.monospace_font_fallback(),
        )
    if t == SegType.LINK:
        return ui.TextStyle(
            size=base_size, color=c.link, decoration=ui.TextDecoration.UNDERLINE
        )
    if t == SegType.IMAGE:
        return ui.TextStyle(size=base_size, color=c.link, italic=True)
    if t == SegType.ALIGN_DIV:
        # 块级文本对齐容器标签行（<div align="…"> / </div>）：弱化显示，仍是可编辑正文行
        return ui.TextStyle(size=base_size, color=c.muted, font_family=FONT_MAIN)

    # 包裹器类型：单一沿用原样式，组合按 marks 累加
    marks = seg.marks
    if not marks or len(marks) == 1:
        single = marks[0] if marks else t
        if single == SegType.STRONG:
            return ui.TextStyle(size=base_size, weight=ui.FontWeight.BOLD, color=c.text)
        if single == SegType.EMPHASIS:
            return ui.TextStyle(size=base_size, italic=True, color=c.text)
        if single == SegType.STRIKE:
            return ui.TextStyle(
                size=base_size,
                color=c.strike,
                decoration=ui.TextDecoration.LINE_THROUGH,
            )
        if single == SegType.HIGHLIGHT:
            return ui.TextStyle(size=base_size, color=c.text, bgcolor=c.highlight_bg)
        if single in (SegType.SUPERSCRIPT, SegType.SUBSCRIPT):
            return ui.TextStyle(size=sup_sub_font_size(base_size), color=c.supsub_fg)
        # TEXT / 其它
        return ui.TextStyle(size=base_size, color=c.text)

    # 组合格式：累加各 mark 效果
    weight = ui.FontWeight.NORMAL
    italic = False
    decoration = ui.TextDecoration.NONE
    color = c.text
    bgcolor = None
    size = base_size
    for m in marks:
        if m == SegType.STRONG:
            weight = ui.FontWeight.BOLD
        elif m == SegType.EMPHASIS:
            italic = True
        elif m == SegType.STRIKE:
            decoration = ui.TextDecoration.LINE_THROUGH
            color = c.strike
        elif m == SegType.HIGHLIGHT:
            bgcolor = c.highlight_bg
        elif m in (SegType.SUPERSCRIPT, SegType.SUBSCRIPT):
            size = sup_sub_font_size(base_size)
    kwargs: dict = {"size": size, "weight": weight, "color": color}
    if italic:
        kwargs["italic"] = True
    if decoration != ui.TextDecoration.NONE:
        kwargs["decoration"] = decoration
    if bgcolor is not None:
        kwargs["bgcolor"] = bgcolor
    return ui.TextStyle(**kwargs)


def prefix_style(seg: Segment, base_size: int = 16) -> ui.TextStyle:
    """块级前缀段（# - >）的样式：弱化显示。"""
    return ui.TextStyle(
        size=base_size, color=_current_colors().muted, weight=ui.FontWeight.BOLD
    )


def mono_text_style(
    *,
    color: str | None = None,
    size: int | None = None,
    weight: ui.FontWeight | str | int | None = None,
    italic: bool | None = None,
    height: float | None = None,
    bgcolor: str | None = None,
) -> ui.TextStyle:
    """等宽族文本样式：`font_family` 与中文回退链成对下发（cs-ui 字体配置）。

    JetBrains Mono 不含 CJK 字形，中文靠 `font_family_fallback` 逐字回退：
    只写族名不写回退链时，中文会落到 Flutter 默认回退（系统字体），与整页普惠体
    风格不一致。这里统一按字重选回退面——常规 `[普惠体 Regular, 普惠体 Bold, …]`，
    加粗 `[普惠体 Bold, 普惠体 Regular, …]`，系统等宽与中文字体仍在链尾兜底。

    未传的参数保持 None（「未指定」）：控件从主题继承该维度（例如 TextField
    继承 `text_field_theme.text_style` 的行高 / 字距），不在这里替它拍值。

    Args:
        color: 文字颜色。
        size: 字号；`None` 由控件（如 `TextField.text_size`）或主题决定。
        weight: 字重；≥ 600 时中文回退面优先随包 Bold。
        italic: 是否斜体。
        height: 行高倍数（字号倍数）。
        bgcolor: 背景色。

    Returns:
        已配对 `font_family` / `font_family_fallback` 的 `ui.TextStyle`。
    """
    return ui.TextStyle(
        color=color,
        size=size,
        weight=weight,
        italic=italic,
        height=height,
        bgcolor=bgcolor,
        font_family=FONT_MONO,
        font_family_fallback=ui.monospace_font_fallback(weight),
    )


_NO_BORDER = ui.BorderSide.none()


def only_border(
    *,
    top: ui.BorderSide | None = None,
    bottom: ui.BorderSide | None = None,
    left: ui.BorderSide | None = None,
    right: ui.BorderSide | None = None,
) -> ui.Border:
    """便捷构造单边 Border。"""
    return ui.Border(
        top=top or _NO_BORDER,
        right=right or _NO_BORDER,
        bottom=bottom or _NO_BORDER,
        left=left or _NO_BORDER,
    )


# ---------------------------------------------------------------------------
# Design Token：间距 / 圆角 / 海拔 / 阴影的统一来源
# ---------------------------------------------------------------------------
# 设计原则：
# - 4px 基准网格，2px 半步长用于紧凑控件
# - 圆角递进 4-6-8-12-16-18，嵌套时外层 = 内层 + padding
# - 海拔用 BoxShadow 表达（不用 Container.elevation，Material 风格过重）
# - 亮/暗主题共享 token，颜色差异由 Colors 处理
# 符合「科学、有序、清爽、科技、专业」的视觉偏好。


class Spacing:
    """间距 token（4px 基准网格）。"""

    XS = 2  # 紧凑控件内间距（toolbar 按钮 padding、TOC 列表 spacing）
    SM = 4  # 标准控件内间距（图标按钮 padding）
    MD = 6  # 中等间距（Row spacing、紧凑容器 padding）
    LG = 8  # 标准垂直间距（块级容器 vertical padding）
    XL = 12  # 标准水平间距（块级容器 horizontal padding、引用缩进）
    XXL = 16  # 大间距（对话框 padding、TOC 缩进）
    XXXL = 24  # 超大间距（对话框外 padding、章节间距）


class Radius:
    """圆角 token（4-6-8-12-16-18 递进，嵌套时外层 = 内层 + padding）。

    扁平化后分工明确：**文档流卡片一律 MD(6)**（与 cs-ui 代码块卡片的 `RADIUS["md"]`
    同值，所以代码块 / 表格 / TOC / 公式排在一起时圆角完全一致）；LG 以上只给
    交互态与浮层——交互元素越圆越「可点」，内容容器越圆越「软」，两者不该混用。
    """

    SM = 4  # 小圆角（行内代码、行内公式）
    MD = 6  # **文档流卡片**（代码块 / 表格 / TOC / 公式 / 属性卡）与其中的小容器
    LG = 8  # 大圆角（按钮、当前行高亮、侧边栏列表项、卡片外圈的当前行描边环）
    XL = 12  # 超大圆角（设置面板卡片、标签页）
    XXL = 16  # 容器圆角（抽屉式面板；正文区不用）
    XXXL = 18  # 对话框圆角


class Elevation:
    """**浮层**海拔（BoxShadow 预设）。

    扁平化口径：文档流里的块（代码块 / 表格 / TOC / 公式 / 属性卡）一律**不用阴影**，
    只用「1px 描边 + 底色差」定界（见 `block_edging`）。理由不是审美偏好，而是语义：
    阴影在阅读界面上意味着「这块浮在纸面之上」，而文档流里的块与正文同在一张纸上——
    阴影一上，块的边界就变成两层（模糊的影 + 硬的线），既不干净也不科学。

    阴影只留给**真的浮在内容之上**的东西：那里阴影是层级语义（谁盖住谁），
    不是装饰。所以本枚举只有两档，且都不出现在正文区。
    """

    NONE = 0
    OVERLAY = 2  # 紧贴触发器的浮层：下拉菜单 / 浮动搜索条 / 标签溢出层
    DIALOG = 8  # 模态对话框：把整页压暗的强层次


# 海拔 → (offset_y, 亮色不透明度, 亮色模糊半径, 暗色不透明度, 暗色模糊半径)。
# 声明式的表，而不是 if 级联：加一档就是加一行，档位之间的强弱关系一眼可比。
_SHADOW_PRESETS: dict[int, tuple[int, float, int, float, int]] = {
    Elevation.OVERLAY: (2, 0.10, 10, 0.40, 12),
    Elevation.DIALOG: (8, 0.18, 20, 0.50, 24),
}


def card_shadow(
    elevation: int = Elevation.OVERLAY, is_dark: bool = False
) -> list[ui.BoxShadow]:
    """按浮层海拔返回阴影列表（`Elevation.NONE` 或未知档位 → 空列表）。

    亮色：低 opacity（0.10）淡黑阴影，只在浮层边缘勾一道即可
    暗色：高 opacity（0.40）深黑阴影，暗背景下需更强对比才可见
    """
    preset = _SHADOW_PRESETS.get(elevation)
    if preset is None:
        return []
    dy, light_opacity, light_blur, dark_opacity, dark_blur = preset
    return [
        ui.BoxShadow(
            spread_radius=0,
            blur_radius=dark_blur if is_dark else light_blur,
            color=ui.Colors.with_opacity(
                dark_opacity if is_dark else light_opacity, ui.Colors.BLACK
            ),
            offset=ui.Offset(0, dy),
        )
    ]


def block_edging(c: Colors, accent: str | None = None) -> ui.Border:
    """**文档流块的唯一边界**：1px 细线（可选左侧 3px 强调条）。

    全库同一条线（`Colors.border`）、同一粗细（1px），于是「块的边界」只有一副
    长相：换主题时线色跟着走，不需要每个块各调一次透明度（旧写法里 0.08 / 0.10 /
    实色各有其是，凑在一起就是深浅不一的三道边）。

    `accent` 给了就画成左侧强调条（引用 / 公式 / 属性卡这类「带色彩的块」用）。
    块内部的分隔线（表格网格、卡片头部细分隔线）属于内容纹理，不在此列。
    """
    hairline = ui.BorderSide(1, c.border)
    return ui.Border(
        top=hairline,
        right=hairline,
        bottom=hairline,
        left=ui.BorderSide(3, accent) if accent else hairline,
    )


# 弹出菜单面板内边距（与 cs-ui 标签右键菜单 MENU_PAD = 4 同档）：
# 菜单项再各自留 8px 行内边距 → 图标距面板左缘 12px，与标签菜单逐像素一致。
MENU_PANEL_PAD = 4


def popup_menu_theme() -> ui.PopupMenuTheme:
    """原生弹出菜单（右键 `ContextMenu` / `PopupMenuButton`）主题：与标签右键菜单同一套浮层语言。

    为何要在主题里给：标签右键菜单是 cs-ui `AdvancedTabs` 自绘的浮层卡片
    （`SURFACE_CONTAINER_LOWEST` 底 + 1px `OUTLINE_VARIANT` 发丝边 + `Radius.LG` 圆角 +
    轻阴影 + 4px 内边距 + 32px 行高），而文件树 / 表格 / 图片 / Git 「⋯」等右键菜单是
    Flet 原生 `ContextMenu`（Flutter `PopupMenu`）。不设 `popup_menu_theme` 时它们落到
    Material 默认值：一块 `#F2F2F2` 灰底、方角、无描边、8px 内边距、16px 分隔——
    和标签菜单并排就像两个软件。这里把标签菜单那套版面 token 写进主题，原生菜单
    一次对齐（各菜单条目本身仍由 `views/_menu_items.py` 工厂构造，两边同一套行高 /
    图标 / 字号）。

    各字段与 cs-ui `core.theme.build_theme` 的 `popup_menu_theme` 同口径（同底 / 同边 /
    同圆角 / 同海拔），只是颜色走本应用的 `cs_color_scheme`。颜色全部是**角色色**
    （SURFACE_CONTAINER_LOWEST / OUTLINE_VARIANT / ON_SURFACE…），由 Flutter 按当前
    ColorScheme 运行时解析 —— 明暗两套主题共用这一份即可，不必按 mode 分叉。
    """
    return ui.PopupMenuTheme(
        # 近白浮层底（SURFACE_CONTAINER_LOWEST → 应用 palette.surface）：与标签菜单面板同色
        color=ui.Colors.SURFACE_CONTAINER_LOWEST,
        shadow_color=ui.Colors.SHADOW,
        elevation=3,
        # 面板：Radius.LG 圆角 + 1px 发丝描边（边界靠色阶与描边读出来，不靠厚重投影）
        shape=ui.RoundedRectangleBorder(
            radius=Radius.LG,
            side=ui.BorderSide(1, ui.Colors.OUTLINE_VARIANT),
        ),
        # 菜单项圆角比面板收一档：悬停高亮不会顶到面板圆角（Radius.MD = 6）
        border_radius=Radius.MD,
        # 内边距 4（标签菜单 MENU_PAD）：图标距面板左缘 = 4 + 8 = 12，与标签菜单逐像素一致
        menu_padding=ui.Padding.symmetric(vertical=MENU_PANEL_PAD, horizontal=MENU_PANEL_PAD),
        # 没自带样式的菜单标签文案：与菜单项同字体 / 同号（14 号 正文档）
        label_text_style=ui.TextStyle(
            size=ui.FONT_SIZE["body"],
            color=ui.Colors.ON_SURFACE,
            font_family=FONT_MAIN,
            font_family_fallback=FONT_MAIN_FALLBACK,
        ),
    )


def scrollbar_theme(mode: ui.ThemeMode) -> ui.ScrollbarTheme:
    """滚动条主题（文档区 / 大纲列 / 表格内共用，单一来源）。

    可见性口径：**静止时不可见，滚动或移到滚动条上时可见**。
    - `thumb_visibility=False`：拇指只在滚动（含程序化滚动 / 拖拽）时出现，静止后
      淡出——不是常显（常显会让长文档的侧边一直挂着一条竖条，喧宾夺主）；
    - `track_visibility=True`：轨道**跟着拇指走**，拇指不可见时轨道也不可见，
      于是「静止时整条滚动条都不可见」，出现时是「轨道 + 拇指」一体出现；
    - 几何：8px 细柄、圆角 4（`Radius.MD`），中性色（拇指用 `Colors.text` 降不透明度，
      轨道用 `Colors.border`），不占用「主题色只留给高亮」的配额。
    """
    c = get_colors(mode)
    return ui.ScrollbarTheme(
        thickness=8,
        radius=Radius.MD,
        thumb_visibility=False,
        track_visibility=True,
        thumb_color=ui.Colors.with_opacity(
            0.30 if mode == ui.ThemeMode.LIGHT else 0.45, c.text
        ),
        track_color=c.border,
    )


def focus_ring(color: str, is_dark: bool = False) -> list[ui.BoxShadow]:
    """输入框聚焦时的外扩描边（focus ring）。

    实现委托给 cs-ui 公共令牌 ``ui.focus_ring``：用 `spread_radius` 的**实心**
    外扩而不是模糊光晕，浅色底上不会糊成一团灰，与 1px 边框同色系、层次清楚。
    暗色底需要更高的不透明度才看得见。这里只保留「返回列表 + 明暗档位」这层
    项目内的调用约定，几何与取色只有 cs-ui 一个事实源。
    """
    return [ui.focus_ring(color, opacity=0.45 if is_dark else 0.18)]
