"""滚动范围（滚动条长度）稳定性的回归护栏。

用户反馈「滚动条在文档中异常抖动、不跟手」。根因不是滚动逻辑本身，而是**滚动范围
（`maxScrollExtent`，滚动条长度的唯一来源）在滚动过程中被反复重算**：

1. 窗口化下，未构建区的高度用**估算值**写进 ListView 的 padding。估算一旦偏大，
   滚动条就偏长；行被实测后模型总高回落，滚动条长度跟着缩水 —— 实测一次翻页里
   max 从 84537 掉到 49578（-25%），拇指跟着跳。
2. 估算的偏差来源是**用 `line.raw`（含 `**`、反引号等不渲染的标记）的宽度**去数
   视觉行，宽度被系统性高估，每行被算成多一个视觉行（29.6 → 55.2），1600 行文档
   总高高估 73%。
3. 代码块估算用了正文行高（1.6）而不是渲染端的行高常量（1.5），每块高估 ~10px。
4. 表格整组高度没有算准（TableView 不上报尺寸），每张表偏小 ~24px。
5. Flutter 的 `maxScrollExtent` 本身是外推值（已布局项平均高 × 剩余项数），随视口
   移动而变 —— 用 `cache_extent` 覆盖整个已构建窗口后，外推项数归零，范围只剩
   「内容总高」这一个事实。

本文件把**不变量**钉住（不依赖墙钟、不依赖真机布局）：

- 文本行估算 == 渲染层同一算法的视觉行数，且**与行内标记无关**；
- 代码块估算使用 cs-ui 的行高常量（不是正文行高）；
- 表格组内每行同值、组高 == 渲染端常量公式；
- **滚动范围只由内容决定**：窗口大小变化时 `留白 + 已构建总高` 恒等于文档总高，
  文档总高两次计算逐位相同（窗口不影响滚动条长度）；
- 渲染出的 ListView：`cache_extent` 覆盖整个已构建窗口，且 padding 与前缀和自洽。
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from ui import ft
from ui.input.code import _HEADER_H, LINE_HEIGHT

import cs_text_editor.config.settings as cs
from cs_text_editor.models.document import BlockType
from cs_text_editor.parser import parse_markdown
from cs_text_editor.styles import block_text_size
from cs_text_editor.views.editor import _WINDOW_ACTIVATE, MarkdownEditor
from cs_text_editor.views.editor._render import line_padding, window_extent
from cs_text_editor.views.editor._scroll import _HEIGHT_MEMO, _ISLAND_HEIGHT_MEMO, build_scroll
from cs_text_editor.views.pixel_layout import _line_visual_layout
from cs_text_editor.views.table_view import _DATA_ROW_H, _HEAD_ROW_H, _TB_H
from tests.harness import RenderHarness, walk

_SANDBOX = Path(__file__).resolve().parent / ".scroll-extent-sandbox"
_SANDBOX.mkdir(parents=True, exist_ok=True)

BODY = 16
LINE_H = 1.6
CONTENT_W = 900.0


@pytest.fixture(autouse=True)
def _clear_height_memo():
    """行高估算 memo 是模块级缓存：跨用例必须清空，否则上一个用例的估算值串进来。"""
    _HEIGHT_MEMO.clear()
    _ISLAND_HEIGHT_MEMO.clear()
    yield
    _HEIGHT_MEMO.clear()
    _ISLAND_HEIGHT_MEMO.clear()


def _ctx(
    doc,
    *,
    content_width=CONTENT_W,
    line_height=LINE_H,
    paragraph_spacing=0.0,
    heights=None,
    body_font_size=BODY,
):
    """构造 `build_scroll` 需要的最小 ctx（照 tests/test_code_block_selection.py 的手法）。

    闭包组要**装回 ctx**（真代码里 `setattr(ctx, slot, fn)`）：`line_padding` /
    `window_extent` 读的是 `ctx.estimate_line_offset`，不装上去这两个函数没法用。
    """
    ctx = MagicMock()
    ctx.document = doc
    ctx.body_font_size = body_font_size
    ctx.line_height = line_height
    ctx.paragraph_spacing = paragraph_spacing
    ctx.content_width = content_width
    ctx.viewport_h_ref.current = 600.0
    ctx.layout_cache_ref.current = None
    ctx.line_heights_ref.current = dict(heights or {})
    ctx.offset_prefix_ref.current = None
    for slot, fn in build_scroll(ctx).items():
        setattr(ctx, slot, fn)
    return ctx


def _estimate(doc, li, **kw):
    return build_scroll(_ctx(doc, **kw))["estimate_line_height"](li)


# ---------------------------------------------------------------------------
# 1. 文本行：估算 == 渲染口径，且与行内标记无关
# ---------------------------------------------------------------------------


def test_text_row_estimate_equals_render_layout():
    """文本行估算必须等于渲染层同一算法的视觉行数（软换行变量高度）。"""
    doc = parse_markdown("段落一：普通中文正文。\n\n## 标题\n")
    for li in range(len(doc.lines)):
        line = doc.lines[li]
        base = block_text_size(line.block_type, line.level, BODY)
        est = _estimate(doc, li)
        vlines = _line_visual_layout(line, base, CONTENT_W)
        assert est == pytest.approx(len(vlines) * base * LINE_H + 4), li


def test_text_row_estimate_ignores_inline_markers():
    """估算看的是**渲染后的文本**，不是 raw 源码：`**加粗**` / 反引号不占宽。

    旧写法拿 `line.raw` 的宽度估，标记被算进宽度 → 每行多算一个视觉行。
    这里刻意造一行「渲染文本刚好不换行、raw 源码刚好换行」的用例（用测量函数
    反查长度，保证区分度不随字体度量变化而失效）：旧写法会算出 2 个视觉行，
    正确写法必须算出 1 个，且与去掉标记的同一行逐位相同。
    """
    from cs_text_editor.styles import FONT_MAIN
    from cs_text_editor.utils.text_layout import measure_text_width
    from cs_text_editor.views.pixel_layout import _compute_wrap_width

    wrap = _compute_wrap_width(CONTENT_W, 0.0)  # 段落 left_pad = 0
    markers = "**加粗** 与 `代码`"
    plain = "加粗 与 代码"

    n = 1
    while n < 200:
        body = "段落 " + "中" * n
        w_plain = measure_text_width(body + " " + plain, FONT_MAIN, BODY)
        w_raw = measure_text_width(body + " " + markers, FONT_MAIN, BODY)
        if w_plain < wrap <= w_raw:
            break
        n += 1
    else:
        pytest.skip("没能构造出跨换行阈值的用例（字体度量变化）")

    with_markers = parse_markdown(body + " " + markers + "\n")
    without = parse_markdown(body + " " + plain + "\n")
    assert with_markers.lines[0].raw != without.lines[0].raw  # 源码确实不同

    a = _estimate(with_markers, 0)
    b = _estimate(without, 0)
    assert a == pytest.approx(b), f"估算随行内标记变化：{a} vs {b}"
    # 渲染口径是 1 个视觉行；旧写法在这里会算成 2 个
    assert a == pytest.approx(BODY * LINE_H + 4)


def test_long_text_row_wraps_in_estimate():
    """超长行必须按渲染口径折行（估算高度随视觉行数增长），而不是恒为单行。"""
    short = parse_markdown("短行。\n")
    long_text = "长" * 200
    long = parse_markdown(long_text + "\n")
    assert _estimate(short, 0) < _estimate(long, 0)
    # 与渲染口径一致：视觉行数 > 1
    base = block_text_size(long.lines[0].block_type, 0, BODY)
    assert len(_line_visual_layout(long.lines[0], base, CONTENT_W)) > 1


# ---------------------------------------------------------------------------
# 2. 代码块：用渲染端的行高常量
# ---------------------------------------------------------------------------


def test_code_block_estimate_uses_render_line_height():
    """代码块估算用 cs-ui 的行高常量（1.5），不是正文 line_height（1.6）。

    用错常量会让每块高估 ~10px，滚动条长度随代码块被实测而逐块回落。
    """
    doc = parse_markdown("```python\ndef f(x):\n    return x * 2\n```\n")
    line = doc.lines[0]
    assert line.block_type == BlockType.CODE
    base = block_text_size(line.block_type, line.level, BODY)
    code_lines = line.segments[0].text.count("\n") + 1

    est = _estimate(doc, 0)
    assert est == pytest.approx(_HEADER_H + code_lines * base * LINE_HEIGHT + 12)
    # 防回归：旧公式（正文行高 1.6 + 硬编码 28/12）必须比新估算大
    old = 28 + code_lines * 14 * LINE_H + 12
    assert est < old, "代码块估算又退回了正文行高"


def test_code_block_estimate_scales_with_font_size():
    """缩放（body_font_size 变化）时代码块估算跟着字号走，而不是写死 14。"""
    doc = parse_markdown("```\nprint(1)\n```\n")
    small = _estimate(doc, 0, body_font_size=12)
    large = _estimate(doc, 0, body_font_size=20)
    assert large > small


# ---------------------------------------------------------------------------
# 3. 表格：整组高度算准，组内每行同值
# ---------------------------------------------------------------------------


def test_table_group_estimate_is_uniform_and_sums_to_group_height():
    """表格整组高度 = 工具栏 + 表头行 + 数据行 × 行高 + 容器纵向内边距。

    TableView 不上报尺寸，模型必须自己算准；组内每行取同一值，前缀和在组内
    与组外才都对得上（只从本行向后数会让组内最后一行拿到整组高度）。
    """
    md = "| 名称 | 状态 |\n| --- | --- |\n| Alpha | 运行中 |\n| Beta | 已停止 |\n"
    doc = parse_markdown(md)
    table_lines = [i for i, ln in enumerate(doc.lines) if ln.block_type == BlockType.TABLE]
    assert len(table_lines) == 4, table_lines

    values = [_estimate(doc, li) for li in table_lines]
    assert all(v == pytest.approx(values[0]) for v in values), "组内每行必须同值"
    group_h = _TB_H + _HEAD_ROW_H + 2 * _DATA_ROW_H + 4
    assert sum(values) == pytest.approx(group_h)
    # 每行高度必须明显大于「占位单行高」，否则整组会被算矮
    assert values[0] > BODY * LINE_H


def test_table_estimate_grows_with_data_rows():
    """数据行越多，整组越高（估算随内容走，不是常数）。"""
    two = parse_markdown("| a | b |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n")
    three = parse_markdown("| a | b |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n| 5 | 6 |\n")
    assert sum(
        _estimate(two, li) for li, ln in enumerate(two.lines) if ln.block_type == BlockType.TABLE
    ) < sum(
        _estimate(three, li)
        for li, ln in enumerate(three.lines)
        if ln.block_type == BlockType.TABLE
    )


# ---------------------------------------------------------------------------
# 4. 滚动范围只由内容决定（核心不变量）
# ---------------------------------------------------------------------------


def test_scroll_extent_does_not_depend_on_window():
    """窗口大小变化时，「留白 + 已构建总高」恒等于文档总高，且总高逐位不变。

    这是「滚动条长度不随物化而变」的直接表达：窗口只是"建了多少行"的参数，
    滚动范围必须只由内容决定。
    """
    md = "\n".join(
        [
            "# 标题",
            "段落一：普通中文正文内容，用来撑起行高。",
            "```python\nprint(1)\n```",
            "| 名称 | 状态 |\n| --- | --- |\n| Alpha | 运行中 |\n",
            "段落二：另一段普通中文正文内容，行内带 **加粗**。",
            "$$\nE = mc^2\n$$",
        ]
        # 文档要够长才会触发窗口化（_WINDOW_ACTIVATE = 200），且要含各类块
        + [f"段落 {i}：第 {i} 段普通中文正文，用来把文档撑到窗口化阈值以上。" for i in range(300)]
    )
    doc = parse_markdown(md)
    n = len(doc.lines)
    assert n > _WINDOW_ACTIVATE, "文档要够长才会触发窗口化"

    ctx = _ctx(doc)
    cbs = build_scroll(ctx)
    total_small = cbs["estimate_line_offset"](n)

    small_win = (0, 3)
    top, bottom = line_padding(ctx, small_win)
    built_small = window_extent(ctx, small_win)
    assert top + built_small + bottom == pytest.approx(total_small)

    full_win = (0, n)
    top2, bottom2 = line_padding(ctx, full_win)
    built_full = window_extent(ctx, full_win)
    assert top2 + built_full + bottom2 == pytest.approx(total_small)
    assert built_full == pytest.approx(total_small)
    assert bottom2 == pytest.approx(0.0)

    # 窗口外扩不改变总高：这是滚动条长度稳定的根
    assert cbs["estimate_line_offset"](n) == pytest.approx(total_small)


def test_window_extent_matches_prefix_sum():
    """`window_extent` 与前缀和同尺：窗口总高 == 末行偏移 - 首行偏移。"""
    doc = parse_markdown("\n".join([f"段落 {i}：内容 {i}。" for i in range(300)]))
    ctx = _ctx(doc)
    cbs = build_scroll(ctx)
    win = (10, 120)
    assert window_extent(ctx, win) == pytest.approx(
        cbs["estimate_line_offset"](120) - cbs["estimate_line_offset"](10)
    )


# ---------------------------------------------------------------------------
# 5. 渲染层：ListView 的 cache_extent 与 padding 自洽
# ---------------------------------------------------------------------------


def _render_windowed(md: str, monkeypatch):
    """渲染一个触发窗口化的编辑器，并截获它自己那份行偏移前缀和。"""
    import cs_text_editor.views.editor._scroll as scroll_mod

    holder: dict = {}
    orig = scroll_mod._build_offset_prefix

    def spy(heights):
        prefix = orig(heights)
        holder["prefix"] = prefix
        return prefix

    monkeypatch.setattr(scroll_mod, "_build_offset_prefix", spy)

    cs.SETTINGS_PATH = str(_SANDBOX / "settings.json")
    Path(cs.SETTINGS_PATH).unlink(missing_ok=True)
    harness = RenderHarness()
    doc = parse_markdown(md)
    harness.render(
        MarkdownEditor,
        document=doc,
        settings={"word_wrap": True},
    )
    lv = next(n for n in walk(harness.tree) if isinstance(n, ft.ListView))
    return harness, doc, lv, holder


def test_list_view_cache_extent_covers_built_window(monkeypatch):
    """ListView 的 `cache_extent` 必须覆盖整个已构建窗口。

    不覆盖时 Flutter 用「已布局项平均高 × 剩余项数」外推 maxScrollExtent，
    范围随视口移动而变（滚动条抖动的第二个来源）。覆盖后外推项数归零，
    范围 = 已布局项总高 + 留白 = 内容总高。
    """
    md = "\n".join([f"段落 {i}：这是第 {i} 段普通中文正文内容，用来撑起行高。" for i in range(400)])
    harness, doc, lv, holder = _render_windowed(md, monkeypatch)
    try:
        prefix = holder["prefix"]
        n = len(doc.lines)
        built = len(lv.controls)
        # 窗口 = 已构建的行数（表格会合并，这里文档没有表格）
        win = (0, built)
        extent = window_extent_from_prefix(prefix, win)

        assert lv.cache_extent is not None and lv.cache_extent > 0
        # cache_extent 是「视口前后各留的缓存区」，覆盖整个窗口要求 2×cache_extent ≥ 窗口高
        assert lv.cache_extent * 2 >= extent - 1e-6, (
            f"cache_extent={lv.cache_extent} 覆盖不了窗口高 {extent}"
        )
        # padding 与前缀和自洽：留白 + 窗口高 == 文档总高
        pad_top = lv.padding.top if lv.padding else 0.0
        pad_bottom = lv.padding.bottom if lv.padding else 0.0
        assert pad_top + extent + pad_bottom == pytest.approx(prefix[n], abs=1e-6)
    finally:
        harness.dispose()


def window_extent_from_prefix(prefix, win):
    """由前缀和算窗口总高（与 `window_extent` 同口径）。"""
    lo, hi = win
    return prefix[hi] - prefix[lo]


def test_small_doc_list_view_cache_extent_covers_content(monkeypatch):
    """不窗口化的小文档同样要覆盖：范围同样不能靠外推。"""
    md = "\n".join([f"段落 {i}：内容 {i}。" for i in range(60)])
    harness, doc, lv, holder = _render_windowed(md, monkeypatch)
    try:
        prefix = holder["prefix"]
        n = len(doc.lines)
        assert lv.cache_extent is not None
        assert lv.cache_extent * 2 >= prefix[n] - 1e-6
    finally:
        harness.dispose()


# ---------------------------------------------------------------------------
# 7. 目录（TOC）卡片：实测高度的「记忆」不在 reset_line_heights 里丢失
# ---------------------------------------------------------------------------


def test_toc_measured_height_survives_line_heights_reset():
    """实测过的 TOC 卡片高度在 `reset_line_heights` 之后仍是估算依据。

    回归：候选弹层位置 = content_padding_top + 行偏移 - 滚动，行偏移来自
    `estimate_line_offset`（依赖 `line_heights_ref`）。`reset_line_heights`
    （换行宽度 / 行数变化时触发）会把整张实测缓存清空，而 Flutter 只在尺寸
    **变化**时才发 on_size_change —— TOC 卡片的尺寸只由内容决定，清空后再也
    不会收到上报，估算退回「单行占位高」，它下方所有行的坐标都少算整个目录高度。
    """
    doc = parse_markdown("[toc]\n\n## 章节一\n\n## 章节二\n\n段落\n")
    ctx = _ctx(doc)
    cbs = build_scroll(ctx)
    toc_li = 0
    # 实测上报：目录卡片比单行占位高得多
    cbs["on_line_size_change"](toc_li, 260.0)
    assert cbs["estimate_line_height"](toc_li) == pytest.approx(260.0)

    cbs["reset_line_heights"]()  # 视口宽度 / 行数变化 → 清空行高缓存
    assert cbs["estimate_line_height"](toc_li) == pytest.approx(260.0)
    # 下方行偏移要把这 260 算进去
    assert cbs["estimate_line_offset"](toc_li + 1) == pytest.approx(260.0)


def test_toc_height_key_tracks_entry_count():
    """TOC 的实测高度按（条目数, 字号）记忆：标题增删后签名失效，不沿用旧值。"""
    doc = parse_markdown("[toc]\n\n## 只有一节\n")
    ctx = _ctx(doc)
    cbs = build_scroll(ctx)
    cbs["on_line_size_change"](0, 120.0)
    assert cbs["estimate_line_height"](0) == pytest.approx(120.0)

    # 新增一个标题：TOC 条目数变了（渲染高度也会变），旧实测不再适用
    doc.lines.extend(parse_markdown("## 新的一节\n").lines)
    cbs["reset_line_heights"]()
    placeholder = BODY * LINE_H + 4
    assert cbs["estimate_line_height"](0) != pytest.approx(120.0)
    assert cbs["estimate_line_height"](0) == pytest.approx(placeholder)
