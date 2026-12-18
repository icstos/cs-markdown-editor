"""顶栏行高一致性（标签行 ↔ 大纲头部）。

诉求：「标签行高度与大纲顶部高度保持一致，使整体视觉效果更协调」——两列顶栏要连成
**同一条水平带**。真机实测（PrintWindow 整窗抓屏 + 逐列行程编码，dpr=1.5）早期改前：

    标签行   内容 66/1.5 = 44 + 底边线 1px  →  底边线落在第 67 物理行
    大纲头部 内容 48/1.5 = 32 + 底边线 1px  →  底边线落在第 49 物理行
    ⇒ 两条底边线相差 18 物理 px（12 逻辑 px），顶栏在编辑区与大纲列交界处出现台阶

成因：标签行高度由**最高子项**决定，而关闭 / 新建按钮原用 `ft.IconButton`——Material
的最小点击区给它 40px 固有高（`visual_density=COMPACT` 也只降到 32），把标签行顶到
40 + 上下 padding 2×2 = 44；压内边距完全无效。

现在标签栏本体改由 cs-ui 的 ``AdvancedTabs`` 提供（``tab_height=TOPBAR_H``、
``content_height=None`` 仅标签栏）。行高同源的约定变成三条、仍由本文件锁定：

1. **高度同源**：标签本体高 == ``styles.TOPBAR_H``（``AdvancedTabs.tab_height``
   传的就是它：每个标签面 + 定位槽高度都是 TOPBAR_H）；标签栏总高 = TOPBAR_H + 1px
   底边线（cs-ui 的「底边线外挂在标签高度之外」——``_strip_height = tab_height + 1``）。
2. **无 Material 固有尺寸控件**：标签栏内不得出现 ``IconButton`` / ``Dropdown``
   （cs-ui 组件同样只用定尺寸 ``Container(ink=True)``）；这些墨迹按钮不高过 TOPBAR_H。
3. **底边线共线**：标签栏总高（TOPBAR_H + 1）== 大纲头部总高（定高内容带 TOPBAR_H +
   外挂底边线 1px）⇒ 两条底线在同一条水平带上。
"""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ui import ft

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.styles import TOPBAR_H, get_colors
from cs_markdown_editor.views.outline_panel import OutlineFocus, OutlinePanel
from cs_markdown_editor.views.tab_bar import TabBar
from tests.harness import RenderHarness

C = get_colors(ft.ThemeMode.LIGHT)
#: 对比标签宽度（views/tab_bar._TAB_WIDTH_DIFF）：加宽以容纳「左 ⟷ 右」双文件名
_DIFF_TAB_WIDTH = 260
TABS = [
    {"file_path": r"C:\docs\a.md", "dirty": False},
    {"file_path": r"C:\docs\b.md", "dirty": True},
]
OUTLINE_MD = "# 一级标题\n\n正文\n\n## 二级标题\n\n更多正文\n"


def _noop(*_a, **_k) -> None:
    return None


def _is_container(node) -> bool:
    return isinstance(node, ft.Container)


@contextmanager
def _tab_bar(tabs: list[dict] | None = None) -> Iterator[RenderHarness]:
    @ft.component
    def _Probe():
        return TabBar(
            tabs=tabs if tabs is not None else TABS,
            active_index=0,
            on_select=_noop,
            on_close=_noop,
            on_new=_noop,
            on_context_action=_noop,
        )

    harness = RenderHarness()
    try:
        harness.render(_Probe)
        yield harness
    finally:
        harness.dispose()


@contextmanager
def _outline() -> Iterator[RenderHarness]:
    document = parse_markdown(OUTLINE_MD)

    @ft.component
    def _Probe():
        return OutlinePanel(
            document=document,
            theme_mode=ft.ThemeMode.LIGHT,
            open=True,
            on_jump_to_line=_noop,
            focus=OutlineFocus(),
        )

    harness = RenderHarness()
    try:
        harness.render(_Probe)
        yield harness
    finally:
        harness.dispose()


def _strip(h: RenderHarness) -> ft.Container:
    """标签栏本体：子树里唯一「高 = TOPBAR_H + 1px 底边线」的容器。"""
    bars = [
        n for n in h.find(_is_container) if getattr(n, "height", None) == TOPBAR_H + 1
    ]
    assert len(bars) == 1, f"标签栏（定高 TOPBAR_H + 1）应唯一，实际 {len(bars)}"
    return bars[0]


def _faces(h: RenderHarness) -> list[ft.Container]:
    """每个标签的「脸」：定高 TOPBAR_H 且带悬停回调的容器（cs-ui 的 _face）。"""
    return [
        n
        for n in h.find(_is_container)
        if getattr(n, "height", None) == TOPBAR_H
        and getattr(n, "on_hover", None) is not None
    ]


def _tab_slots(h: RenderHarness) -> list[ft.Container]:
    """标签在 Stack 里的定位槽（left 已显式给出）：宽度 = 该标签的固定宽。"""
    return [
        n
        for n in h.find(_is_container)
        if getattr(n, "height", None) == TOPBAR_H
        and getattr(n, "left", None) is not None
    ]


def _outline_band(h: RenderHarness) -> ft.Container:
    """大纲头部的内容带：定高 TOPBAR_H 且底色为 toolbar_bg 的 Container。"""
    bands = [
        n
        for n in h.find(_is_container)
        if getattr(n, "height", None) == TOPBAR_H and n.bgcolor == C.toolbar_bg
    ]
    assert len(bands) == 1, f"大纲头部内容带应唯一，实际 {len(bands)}"
    return bands[0]


def _outline_frame(h: RenderHarness) -> ft.Container:
    """包住内容带、只负责底边线的那层（不带高度）。"""
    band = _outline_band(h)
    frames = [n for n in h.find(_is_container) if n.content is band]
    assert len(frames) == 1, f"大纲头部外框应唯一，实际 {len(frames)}"
    return frames[0]


def _bottom_line_width(node: ft.Container) -> float:
    bottom = getattr(node.border, "bottom", None)
    return getattr(bottom, "width", 0) or 0


def _pad_top(node: ft.Container) -> float:
    return getattr(node.padding, "top", 0) or 0


def _pad_bottom(node: ft.Container) -> float:
    return getattr(node.padding, "bottom", 0) or 0


# ---------------------------------------------------------------------------
# 标签行
# ---------------------------------------------------------------------------


def test_tab_row_height_is_locked_to_token():
    """标签本体高 = TOPBAR_H（每个标签面与定位槽都是它）；栏总高 = TOPBAR_H + 1px 线。"""
    with _tab_bar() as h:
        strip = _strip(h)
        assert strip.height == TOPBAR_H + 1, (
            f"标签栏总高应为 TOPBAR_H({TOPBAR_H}) + 1px 底边线，实际 {strip.height}"
        )
        faces = _faces(h)
        assert len(faces) == len(TABS), f"标签面数量不符：{len(faces)}"
        assert all(f.height == TOPBAR_H for f in faces), [f.height for f in faces]
        slots = _tab_slots(h)
        assert len(slots) == len(TABS)
        assert all(s.height == TOPBAR_H for s in slots)
        over = [
            n.height
            for n in h.find(_is_container)
            if n is not strip
            and getattr(n, "height", None) is not None
            and n.height > TOPBAR_H
        ]
        assert not over, f"除标签栏本体外出现高过 TOPBAR_H({TOPBAR_H}) 的容器：{over}"


def test_tab_row_has_no_material_min_tap_target_controls():
    """标签行内不得出现 IconButton / Dropdown。

    真机实测高度：IconButton 40（`visual_density=COMPACT` 也只降到 32）、Dropdown 48。
    它们会把标签行顶破 TOPBAR_H，且**无法靠内边距压下去**，只能整体换掉。
    cs-ui ``AdvancedTabs`` 的关闭 × / 新建 + / 箭头同样用定尺寸 ``Container(ink=True)``。
    """
    with _tab_bar() as h:
        offenders = [
            type(n).__name__
            for n in h.find(lambda n: isinstance(n, (ft.IconButton, ft.Dropdown)))
        ]
        assert not offenders, f"标签行出现 Material 固有高控件：{offenders}"


def test_tab_row_compact_buttons_stay_within_cap():
    """墨迹按钮（每个标签的关闭 × + 新建 +）不高过 TOPBAR_H，且都有提示与回调。"""
    with _tab_bar() as h:
        inks = [
            n
            for n in h.find(_is_container)
            if getattr(n, "ink", False) and getattr(n, "height", None) is not None
        ]
        # 每个标签一个关闭 × + 一个「+」新建按钮
        assert len(inks) == len(TABS) + 1, f"墨迹按钮数不符（{len(inks)}）"
        for node in inks:
            assert node.height <= TOPBAR_H, (
                f"墨迹按钮高 {node.height} > TOPBAR_H({TOPBAR_H})，会被标签容器裁切"
            )
            assert node.on_click is not None, "图标按钮没有单击回调"
            assert node.tooltip, "图标按钮缺少 tooltip（悬停无提示）"


# ---------------------------------------------------------------------------
# 大纲头部
# ---------------------------------------------------------------------------


def test_outline_band_height_is_locked_to_token():
    """大纲头部内容带显式定高 TOPBAR_H（不靠 padding 撑出的隐式高度）。"""
    with _outline() as h:
        assert _outline_band(h).height == TOPBAR_H


def test_outline_band_content_stays_centered():
    """头部内容在固定高度内居中（否则 11px 文本会贴顶，视觉失去对称）。"""
    with _outline() as h:
        band = _outline_band(h)
        assert band.alignment == ft.Alignment.CENTER
        row = band.content
        assert isinstance(row, ft.Row)
        assert row.vertical_alignment == ft.CrossAxisAlignment.CENTER


def test_outline_bottom_line_lives_outside_the_fixed_height_band():
    """底边线必须在定高内容带**之外**。

    `Container(height=H, border=bottom 1px)` 的总高**就是 H**——边线被算进 H 内，
    内容带只剩 H-1。大纲头部把边线外挂在帧容器上（内容带恒为 TOPBAR_H）。
    标签栏走的是同一条约定（cs-ui 的 tab_height 是标签本体高，底边线外挂在栏高里）。
    """
    with _outline() as h:
        frame = _outline_frame(h)
        assert frame.border is not None, "大纲头部外框没有边框"
        assert _bottom_line_width(frame) == 1
        assert frame.height is None, "外框不应定高（定高会把边线算进去）"
        assert frame.bgcolor is None, "外框只负责边线，底色应在内容带上"


# ---------------------------------------------------------------------------
# 两列底线共线（本文件的核心不变式）
# ---------------------------------------------------------------------------


def _total_height(band_h: float, frame: ft.Container) -> float:
    """顶栏总高 = 内容带高 + 外框上下 padding + 底边线宽。"""
    return band_h + _pad_top(frame) + _pad_bottom(frame) + _bottom_line_width(frame)


def test_both_top_bars_add_no_vertical_padding():
    """两个顶栏的上下 padding 都为 0——总高必须全部来自 TOPBAR_H + 底边线。

    否则「内容高相同」推不出「总高相同」，底线也就不再共线。
    """
    with _tab_bar() as ht, _outline() as ho:
        for name, node in (
            ("标签栏", _strip(ht)),
            ("大纲头部", _outline_frame(ho)),
        ):
            assert _pad_top(node) == 0 and _pad_bottom(node) == 0, (
                f"{name} 的上下 padding 应为 0，"
                f"实际 top={_pad_top(node)} bottom={_pad_bottom(node)}"
            )


def test_both_top_bars_share_the_same_bottom_line():
    """标签栏总高 == 大纲头部总高：TOPBAR_H + 底边线 1px。

    两者相等即两条底线共线，顶栏连成同一条水平带（本文件存在的理由）。
    """
    with _tab_bar() as ht, _outline() as ho:
        strip = _strip(ht)
        frame = _outline_frame(ho)
        assert _bottom_line_width(strip) == _bottom_line_width(frame) == 1, (
            "两个顶栏的底边线宽不同："
            f"标签栏 {_bottom_line_width(strip)} / 大纲 {_bottom_line_width(frame)}"
        )
        # 标签栏：底边线外挂在标签本体高度之外 → 总高 = TOPBAR_H + 1
        assert strip.height == TOPBAR_H + _bottom_line_width(strip)
        # 大纲头部：定高内容带 + 外挂底边线
        out_total = _total_height(_outline_band(ho).height, frame)
        assert strip.height == out_total, (
            f"顶栏总高不一致：标签栏 {strip.height} vs 大纲 {out_total}"
        )


def test_diff_tab_bar_keeps_the_same_height():
    """对比标签（双文件名、更宽）也必须落在同一行高上。

    对比标签走的是同一条标签容器代码路径，但宽度与图标不同（TabItem.width 加宽到
    260），容易被后续改动分化。
    """
    diff_tabs = [
        {"type": "diff", "left_path": r"C:\docs\a.md", "right_path": r"C:\docs\b.md"},
    ]
    with _tab_bar(diff_tabs) as h:
        assert _strip(h).height == TOPBAR_H + 1, "对比标签行高漂移"
        faces = _faces(h)
        assert [f.height for f in faces] == [TOPBAR_H] * len(diff_tabs)
        assert [s.width for s in _tab_slots(h)] == [_DIFF_TAB_WIDTH], (
            f"对比标签宽度应加宽到 {_DIFF_TAB_WIDTH}：{[s.width for s in _tab_slots(h)]}"
        )
