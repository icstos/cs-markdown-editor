"""右侧大纲列的标题树渲染（VSCode / Obsidian 风格）。

标题条目结构：[(line, level, text), ...]（行**对象**口径，见 utils.toc.compute_toc_nodes），
「光标在哪个段落」由 utils.toc.active_node_index 回答（行号现查 + 二分，O(n+m) 一次）。

为什么用行对象而不是行号：插入/删除一行会让后面所有标题的行号整体挪位。若条目
里带着行号，那一次「换行」就会让大纲**每一行**的 props 都变（实测整列重建
40~60ms/次）。行对象是稳定的 → 条目没变，行控件整批 `@ui.memo` 命中；
跳转在**点击那一刻**才把行对象换成当前行号（一次 O(n) 查表，人眼不可察）。

本模块只用两个信号表达两件事，二者不重叠——

1. **层级 = 缩进 + 字号 + 字重**，不用颜色。所有条目文字同色（正文色 `c.text`），
   级别只体现在左侧缩进（每级 14px）、字号（`styles.outline_heading_size`，
   13.5→11 等差 -0.5）与字重（`styles.outline_heading_weight`，编辑区字重降一档）。
   三者**同向递减**：越高越靠左、越大、越粗，扫一眼不必记映射表。侧栏是导航栏，
   扫读靠位置与大小/粗细，层级不该占一种颜色。
2. **「现在在这一节」= 主题色高亮那一行**。光标落在哪个段落，就高亮它**所属
   章节**的条目（= 光标行之前最近的一条标题）；字体色转 `c.link` + 12% 主题色底。
   底色与文件树「当前文件」是同一套皮肤（`views/_widgets._list_item` 的 active），
   于是「列表里的当前项」全站只有一个长相。

性能契约（`tests/test_outline_active.py` 钉住三条）：

- 行是 `@ui.memo` 组件：光标在同一章节内移动 → 条目属性一个都不变 → 控件树
  **整批复用**；跨章节才重建，且只有旧/新两行真正重画。
- 行高定长 `_ROW_H`：ListView 用 `item_extent` 告诉 Flutter 精确尺寸（滚动范围
  不必估算），滚动跟随因此可用等差偏移直接算（`reveal_offset`，无实测高度）。
- 高亮只依赖「章节下标」这一个整数：认得的是章节，不是像素、不是行号本身。
"""

from collections.abc import Callable

import ui

from cs_markdown_editor.models.document import Line
from cs_markdown_editor.styles import (
    FONT_MAIN,
    Spacing,
    get_colors,
    outline_heading_size,
    outline_heading_weight,
)
from cs_markdown_editor.views._widgets import _empty_hint, _list_item

_INDENT_STEP = 14  # 每级缩进（逻辑 px）
_ROW_H = 28  # 行高（含内边距）：定长行 → ListView item_extent 精确 + 跟随滚动可算
_LIST_PAD = Spacing.XS  # ListView 上下内边距（间隙，也是跟随滚动的呼吸位）
_REVEAL_DURATION = 160  # 跟随滚动动画时长（ms）：短到不拖沓，长到看得见去向


@ui.memo
@ui.component
def OutlineRow(
    line: Line,
    level: int,
    text: str,
    active: bool,
    theme_mode: ui.ThemeMode,
    on_jump: Callable[[Line], None],
) -> ui.Control:
    """单条大纲行：缩进 + 标题，当前章节主题色高亮，点击跳转到对应行。

    props 全是**数据**（标题行**对象** / 级别 / 文本 / 是否当前章节 / 主题），回调经
    `on_jump` 传入且身份稳定（面板用 use_memo 建一次）——于是 `@ui.memo` 的
    浅比较恒定命中：光标在同一章节内移动、或正文插入/删除行（行号整体挪位）
    时，300+ 行的控件树一个都不重建；跳转目标在点击时由面板用行对象现查行号。

    主题是显式的失效 prop：切主题时 line/text 都不变，memo 会命中并跳过函数体，
    `get_colors` 就不会被重新调用（行停在旧配色）。与 `views/line_view.py`
    的 `theme_mode` prop 同一手法。
    """
    c = get_colors(theme_mode)
    return _list_item(
        ui.Row(
            controls=[
                ui.Text(
                    value=text,
                    # 字号随级别递减（13.5→11），与字重、缩进同向
                    size=outline_heading_size(level),
                    # 当前章节：文字转主题色（"文字同步高亮"）；其余统一正文色
                    color=c.link if active else c.text,
                    font_family=FONT_MAIN,
                    weight=outline_heading_weight(level),
                    max_lines=1,
                    overflow=ui.TextOverflow.ELLIPSIS,
                    expand=True,
                    tooltip=text,  # 长标题省略后可回看全文
                ),
            ],
            spacing=0,
            vertical_alignment=ui.CrossAxisAlignment.CENTER,
        ),
        c,
        on_click=lambda e, ln=line: on_jump(ln),
        # 缩进通道：每级 14px，另加一档内缩让高亮底不至于贴死条目文字
        indent=(level - 1) * _INDENT_STEP + Spacing.MD,
        active=active,
        # key 按行对象身份：行号会让 key 随插入/删除整体漂移，key 就不再是「身份」
        key=f"toc-{id(line)}",
        height=_ROW_H,
    )


def reveal_offset(index: int, *, offset: float, viewport: float) -> float | None:
    """把第 `index` 行带回视口所需的目标滚动偏移；只要它还露在视口里就返回 None。

    纯函数（行高定长，故全程是乘法不是实测）：`offset` 为当前滚动像素，`viewport`
    为视口高度。判定口径是「**完全滚出视口**才动」——只要还露着一截就不动，
    否则连续滚动编辑器时大纲会一直微跳（贴着边缘那几 px 反复触发）。
    条目在视口上方 → 贴顶；在下方 → 贴底；两端各留一档 `_LIST_PAD` 呼吸位，
    避免条目紧贴面板边缘。
    """
    top = _LIST_PAD + index * _ROW_H
    bottom = top + _ROW_H
    if top < offset + viewport and bottom > offset:
        return None  # 还露在视口里 → 不打扰（手动浏览大纲时也不会被拽走）
    target = top - _LIST_PAD if top < offset else bottom + _LIST_PAD - viewport
    return max(0.0, target)


def render_outline_panel(
    toc_nodes: list[tuple[Line, int, str]],
    active_index: int | None,
    on_jump_to_line: Callable[[Line], None],
    theme_mode: ui.ThemeMode,
    *,
    list_ref: ui.Ref | None = None,
    on_scroll: Callable | None = None,
) -> ui.Control:
    """大纲面板：标题按级别缩进；`active_index` 那一条高亮当前章节。

    同级别条目左对齐到同一缩进位置（(lvl-1)*14 + Spacing.MD）；`item_extent`
    声明定长行（Flutter 不必逐行实测即可算准滚动范围与总高），`list_ref` /
    `on_scroll` 供面板做滚动跟随（见 views/outline_panel.py 的 `_reveal`）。
    `toc_nodes` 是**行对象**口径（`utils.toc.compute_toc_nodes`）：条目身份稳定，
    正文插入/删除行不会让整列控件重建。
    """
    if not toc_nodes:
        return _empty_hint("文档无标题", get_colors(theme_mode))
    return ui.ListView(
        ref=list_ref,
        controls=[
            OutlineRow(
                line=line,
                level=lvl,
                text=text,
                active=(i == active_index),
                theme_mode=theme_mode,
                on_jump=on_jump_to_line,
            )
            for i, (line, lvl, text) in enumerate(toc_nodes)
        ],
        spacing=0,
        item_extent=_ROW_H,
        on_scroll=on_scroll,
        expand=True,
        padding=ui.Padding.symmetric(horizontal=Spacing.SM, vertical=_LIST_PAD),
        clip_behavior=ui.ClipBehavior.HARD_EDGE,
    )
