"""块级容器包裹：缩进 / 引用边框 / 当前行高亮 / 跳转脉冲 / diff 背景。

从 views/line_view.py 迁出。多个行渲染分支（普通文本行、代码块、公式块、
YAML 前置元数据）都要包同一层块级容器，而前置元数据已拆到独立模块，因此把
它下沉到本模块以避免 `line_view` ↔ `_frontmatter` 的导入环。

`base` 为必填位置参数：它是段落左侧基准内边距，所有调用点都必须显式传入。
"""

from collections.abc import Callable

import ui

from cs_text_editor.callout import callout_outer_padding
from cs_text_editor.models.document import BlockType, Line
from cs_text_editor.styles import (
    QUOTE_BAR_WIDTH,
    Colors,
    Radius,
    Spacing,
    _current_colors,
    only_border,
    quote_bg_color,
    quote_level,
    quote_level_color,
)
from cs_text_editor.utils.segment_helpers import list_indent_px

LINE_KEY_PREFIX = "line-"


def line_key(line: Line) -> str:
    """行控件的 key：按**行身份**（`line.uid`），不按行号。

    行号会在上方插入一行时整体漂移：key 跟着行号走，一次回车就会让插入点下方
    每一行都被当成"新控件"重建（实测 138 行重建、~700 条协议补丁）。
    装配层（`views/editor/_render.py`）与块级容器（`wrap_block`）共用本函数，
    保证"行"在控件树里的身份只有一处定义。
    """
    return f"{LINE_KEY_PREFIX}{line.uid}"


def is_line_key(key: object) -> bool:
    """这个控件 key 是不是"行"键（行装配层 / 块级容器共用同一前缀）。"""
    return isinstance(key, str) and key.startswith(LINE_KEY_PREFIX)


def _quote_wrappers(content: ui.Control, line: Line, c: Colors) -> ui.Control:
    """为引用行逐层包裹左侧强调条，并给最外层铺同级别色相底色。

    级别映射：外层 = 1 级（H1 色），向内逐层递减到本行实际层级（H(lvl) 色）；
    因此 `> >` 两级引用的外层边条为 H1 色、内层为 H2 色，与标题色阶一一对应。
    底色只挂最外层（本行深度 lvl 的同色相低透明色），多层叠加不会越叠越深；
    非引用行原样返回。
    """
    if line.block_type != BlockType.QUOTE:
        return content
    lvl = quote_level(line.level or 1)
    bgcolor = quote_bg_color(lvl, c)
    for level in range(lvl, 0, -1):
        # range 从内向外递减：先包最深 lvl 层，最后包外层 1 级。
        is_outermost = level == 1
        kwargs: dict[str, object] = {}
        if is_outermost:
            kwargs["bgcolor"] = bgcolor
        content = ui.Container(
            content=content,
            padding=ui.Padding.only(left=Spacing.XL),
            border=only_border(left=ui.BorderSide(QUOTE_BAR_WIDTH, quote_level_color(level, c))),
            **kwargs,
        )
    return content


def wrap_block(
    content: ui.Control,
    line: Line,
    base: int,
    on_click: Callable[[ui.TapEvent], None] | None = None,
    is_current_line: bool = False,
    is_flash: bool = False,
    on_size_change: Callable[[float], None] | None = None,
    diff_mark: str | None = None,
    pad_v: int | None = None,
    highlight_current: bool = True,
    gutter: ui.Control | None = None,
    gutter_width: float = 0.0,
    callout_collapsed: bool = False,
    pad_extra: tuple[float, float] = (0.0, 0.0),
) -> ui.Control:
    """包一层块级容器：缩进、引用边框、当前行高亮、跳转脉冲高亮、diff 背景着色。

    on_click：挂到最外层的点击回调（padding 死区兜底）。
        **不再直接挂到 Container 上**：flet 的 `Container` 只要绑了 `on_click` /
        `on_tap_down`，`ink=False` 时就会包一层 `MouseRegion(cursor: click)`
        （`ink=True` 走 `InkWell`，同样是 click），而 `Container` 没有
        `mouse_cursor` 参数可覆盖 —— 编辑区会整片变成"链接小手"。故改由外层
        `GestureDetector` 承载点击并显式钉成文本选择光标。
    on_size_change：行实际渲染高度上报回调（签名 `(height)`）。只回传高度、
        **不回传行号**：行号会漂移，而控件树是"按身份复用"的——把行号塞进这里，
        上方插入一行后所有行都得重建一次才能报出新行号。需要行号的一方
        （editor._scroll.on_line_size_change）自己用 `line_index.of(line)` 现查。
        仅最外层 Container 绑定，避免内层引用/激活态包裹容器重复触发。
    is_flash：跳转目标行脉冲高亮（淡蓝底，animate 300ms 淡入/淡出）。
        与 is_current_line 可叠加：flash 更强且 1.2s 消失，current 持续。
    diff_mark：diff 对比行标记。"added"=绿底，"removed"=红底，"modified"=浅绿底。
        作为最底层背景，与 flash/current 叠加时 diff 色在底，高亮在上。
    pad_v：显式指定上下内边距，None = 按块类型默认（HR 用 Spacing.LG，其余
        Spacing.XS）。源码视图（整篇一个代码块）传 0：那层留白是为段落之间
        的呼吸位准备的，铺满编辑区的代码不需要，留着就是内容区顶部的悬空。
    highlight_current：是否绘制"当前行"整块底色。源码视图传 False —— 它整篇
        就是同一个逻辑行，光标在里面走动时 `is_current_line` 恒为真，整块会被
        罩上一层选中底色（与"当前行"语义完全对不上：当前行是本行，不是整篇）。
    gutter / gutter_width：块级文本对齐容器的左侧「对齐槽」——`gutter` 是槽内容
        （`views._align_div.render_align_gutter` 产出的对齐图标或空占位），
        槽宽固定 `gutter_width` px，位于引用强调条之外的块最左缘。槽宽与
        `pixel_layout._block_padding` 的 left_pad 同源（`segment_helpers.align_gutter`），
        保证换行 / 命中 / 光标 X 与渲染一致。不传（None）时布局与原先逐字相同。
    pad_extra：段间距额外留白 `(上, 下)`（px，来自
        `utils.paragraph_spacing.block_padding_extra`）：叠在块级内边距之上。
        与 `pixel_layout._block_padding` + 同一函数的口径成对使用，
        否则渲染高度与命中 / 滚动估算会分家。默认 `(0.0, 0.0)` = 不加（与改前一致）。
    """
    if pad_v is None:
        # HR 行 padding 8+8（与 pixel_layout._block_padding HR 分支一致，保证光标 Y 对齐）
        pad_v = Spacing.LG if line.block_type == BlockType.HR else Spacing.XS
    c = _current_colors()
    pad_left = 0
    pad_top = pad_bottom = pad_v
    pad_extra_top, pad_extra_bottom = pad_extra

    # diff 背景着色：作为最底层背景包裹（在 flash/current 之前）
    if diff_mark:
        diff_bg = {
            "added": c.diff_add_bg,
            "removed": c.diff_del_bg,
            "modified": c.diff_add_bg,
        }.get(diff_mark)
        if diff_bg:
            content = ui.Container(
                content=content,
                bgcolor=diff_bg,
                border_radius=Radius.LG,
            )

    if is_flash:
        # 跳转脉冲高亮：淡蓝底，animate 使 flash_li 清回 -1 时 bgcolor 平滑淡出
        content = ui.Container(
            content=content,
            bgcolor=ui.Colors.with_opacity(0.18, c.link),
            border_radius=Radius.LG,
            animate=ui.Animation(300, ui.AnimationCurve.EASE_OUT),
        )

    if is_current_line and highlight_current:
        # 当前行高亮：仅淡色背景，无蓝色竖条（保持界面简洁专业）
        # 左侧不再加 border 竖条，避免视觉噪声；与跳转脉冲高亮风格统一
        content = ui.Container(
            content=content,
            bgcolor=ui.Colors.with_opacity(0.22, c.active_bg),
            border_radius=Radius.LG,
        )

    if getattr(line, "callout_role", ""):
        # 提示卡：替换引用条样式，卡片底色由 render 层提供（顶部 / 底部
        # 透明间距与卡片内部内边距同测量口径 `callout_total_padding`）。
        # 正文行可能是普通段落或嵌套的标题 / 列表：列表缩进由卡片内边距承担
        # （`wrap_callout_content` 与 `pixel_layout._block_padding` 同源）。
        from cs_text_editor.views import _callout as _callout_views

        content = _callout_views.wrap_callout_content(
            content, line, collapsed=callout_collapsed
        )
        pad_top, pad_bottom = callout_outer_padding(line)
    elif line.block_type in (BlockType.LIST_UO, BlockType.LIST_O):
        pad_left = int(list_indent_px(line))
    elif line.block_type == BlockType.QUOTE:
        content = _quote_wrappers(content, line, c)

    # 块级文本对齐容器的左侧对齐槽：槽列固定宽 + 内容列自适应剩余宽度。
    # 放在引用强调条之外（块最左缘）、当前行高亮之类包裹之内侧层之下。
    if gutter is not None and gutter_width > 0:
        content = ui.Row(
            controls=[
                ui.Container(content=gutter, width=gutter_width),
                ui.Container(content=content, expand=True),
            ],
            spacing=0,
            vertical_alignment=ui.CrossAxisAlignment.START,
            width=float("inf"),
        )

    kwargs: dict = {
        "key": line_key(line),
        "content": content,
        "padding": ui.Padding.only(
            left=pad_left,
            top=pad_top + pad_extra_top,
            bottom=pad_bottom + pad_extra_bottom,
        ),
        "margin": ui.Margin.all(0),
        "ink": False,
    }
    if on_size_change is not None:
        kwargs["on_size_change"] = lambda e: on_size_change(e.height)
    block = ui.Container(**kwargs)
    if on_click is None:
        return block
    # 点击入口走 GestureDetector 而非 Container.on_click：后者在 flet 侧会强制
    # MouseRegion(cursor: click)（Container 无 mouse_cursor 可覆盖），编辑区整片
    # 变"链接小手"。GestureDetector 支持 mouse_cursor，显式钉成文本选择光标。
    return ui.GestureDetector(
        content=block,
        on_tap=on_click,
        mouse_cursor=ui.MouseCursor.TEXT,
    )
