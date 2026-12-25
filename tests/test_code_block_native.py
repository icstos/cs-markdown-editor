"""原生代码块（views/code_block.py）测试：软换行开关 / 高亮分词 / 编辑态切换。

背景：代码块原用 flet-code-editor，但上游 `CodeField.wrap` 是未实现的空属性，
"开启换行时代码块内也折行"无法达成，故改为 Flet 原生双态实现。本文件锁定三条
不变量，防止后续再退化：

1. **分词不变式**：`highlight_lines` 的行数恒等于原文行数、逐行拼接恒等于原文
   （行号、逻辑行坐标、边界方向键跳出全部依赖它）；
2. **换行开关生效**：`word_wrap` 真正改变浏览态布局（折行 vs 横向滚动），
   这正是本次改造的原始诉求；
3. **契约未变**：点击进入编辑态后是原生多行 `TextField`，四个围栏回调
   （on_change / on_focus / on_blur / on_selection_change）的参数形态不变，
   因此 views/editor/_fence.py 与 key_bindings 的路由无需改动；
4. **编辑态与浏览态同宽同折行**：编辑态用 `Stack` 把浏览态那个高亮层垫在下面、
   上面叠文字透明的编辑框，两层共用容器约束与字体度量（含显式 letter_spacing），
   故折行点与光标逐字对齐，且编辑时语法高亮持续可见。锁定这条是因为真机上出现
   过"编辑态行宽异常"：`KeyboardListener` 只把自己撑开、传给内容的是松约束，
   多行 TextField 因此缩到内在宽度（实测 300px vs 应有的 728px）。
5. **头部行高紧凑**：头部行高恒为 `_HEADER_H`，故头部内不得出现 Material 固有
   尺寸控件（IconButton 40 / Dropdown 48）——它们是"顶部行过高"的唯一成因，
   比内边距的影响大一个量级。锁定时同时守住"每个子项都显式声明了高度"，
   因为头部高度是硬锁的，超高子项会被静默裁切。
6. **块几何（横 + 纵）**：卡片容器不留水平内边距、下边也不留 → 行号色带贴齐块的
   左右边框与下边框，上端贴住头部细分隔线（即"通高"），细分隔线两端也对齐到边框；
   留白下移到内容自身（工具栏在 header 的容器上、代码列右缘在行容器 / 编辑框的
   `content_padding` 上、文本的纵向留白靠 1.5 倍行盒的 leading），故编辑态与浏览态
   的文本区仍同 x 同宽。

第 7 节「点击定位」另锁两条真机时序（都是先有真机探针实测、再写进测试的）：
- **坐标只在 `on_tap_down` 上**：`Container.on_click` 的声明是 `ControlEventHandler`，
  收到的是不带 `local_position` 的 `ControlEvent`（真机实测 `local=None`）。
  故位置与动作分两个 handler：`on_tap_down` → 记位置快照，`on_click` → 用快照定位。
- **光标要在聚焦之后下发**：挂载当次带的 `selection` 会被 Flutter 的聚焦动作重置到
  文末（真机实测：下发 `14`、客户端回报 `38`）。故 `_settle_edit_focus()` 复现
  "聚焦触发第二次渲染、光标在那一次补发"的时序。
"""

import sys
import types
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from ui import ft
from ui.input.code import (
    CODE_SYNTAX_LIGHT,
    DEFAULT,
    clear_highlight_cache,
    highlight_lines,
)

# flet 自己就是用它把 Dart 侧上报的属性写回服务端控件的（见 `Session.apply_patch`）。
from tests._flet_internals import patch_dataclass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cs_markdown_editor.models.document import BlockType
from cs_markdown_editor.parser import parse_markdown
from cs_markdown_editor.styles import FONT_MONO, Spacing, get_colors
from cs_markdown_editor.utils.line_index import LineIndex
from cs_markdown_editor.views import _block_frame
from cs_markdown_editor.views import code_block as blk
from cs_markdown_editor.views import line_view as lv
from tests.harness import RenderHarness, walk

# 含空行、缩进、字符串，覆盖"空行行盒高度"与多类语义色
RAW_CODE = "import os\n\ndef main():\n    print('hi')\n"
RAW_LINES = RAW_CODE.split("\n")  # 服务层原文行数（含末尾空行）
FENCE = f"```python\n{RAW_CODE}```"
# 围栏正文由解析器剥掉末尾换行（与 line.segments[0].text 完全一致），
# 浏览态 / 编辑态的行数以解析结果为准
PARSED_CODE = parse_markdown(FENCE).lines[0].segments[0].text
LOGICAL_LINES = PARSED_CODE.split("\n")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "cs_markdown_editor"
# 夹具给代码块的内容宽度（渲染参数）。点击定位的折行宽度必须由它减去实测内边距推出，
# 故提为常量：改这里就等于改夹具的画布宽度。
_CONTENT_WIDTH = 800.0


def _ref(value=None):
    ref = ft.Ref()
    ref.current = value
    return ref


def _noop(*_a, **_k):
    return None


class _Recorder:
    """记录围栏回调的调用参数（验证契约未变）。"""

    def __init__(self):
        self.calls: list[tuple] = []

    def __call__(self, *args):
        self.calls.append(args)


def _code_line(raw: str = FENCE):
    """用真实解析器产出一行 CODE 围栏（保证 segments / lang 与线上一致）。"""
    doc = parse_markdown(raw)
    assert doc.lines, f"解析结果为空：{raw!r}"
    line = doc.lines[0]
    assert line.block_type == BlockType.CODE, f"未解析为代码块：{line.block_type}"
    return line


@contextmanager
def _rendered(
    *,
    word_wrap: bool = True,
    active: bool = False,
    change=None,
    focus=None,
    blur=None,
    selection=None,
    change_lang=None,
    raw: str = FENCE,
    enter_seq: int = 0,
    enter_off: int | None = None,
    consumed=None,
    on_line=None,
):
    """在组件渲染上下文内渲染代码块（`ft.use_state` / `use_effect` 需要宿主）。

    `on_line`：把**被渲染的那个 `Line` 对象**交给调用方。需要"像编辑器那样改写文档"
    的用例（写回输入、模拟撤销/外部改写）必须拿到同一个对象——自己再解析一次得到的是
    另一份副本，组件读的是被渲染的那份，改副本等于什么都没做。
    """
    line = _code_line(raw)
    if on_line is not None:
        on_line(line)

    @ft.component
    def _Probe():
        return ft.Container(
            content=lv._render_code_block(
                line,
                _line_index(line),
                16,
                _CONTENT_WIDTH,
                _ref(None),
                change or _noop,
                focus or _noop,
                blur or _noop,
                change_lang or _noop,
                selection or _noop,
                _ref(None),
                active,
                False,
                None,
                diff_mark=None,
                word_wrap=word_wrap,
                enter_seq=enter_seq,
                enter_off=enter_off,
                on_enter_consumed=consumed,
            ),
            key="probe",
        )

    harness = RenderHarness()
    try:
        harness.render(_Probe)
        yield harness
    finally:
        harness.dispose()


def _code_text(h: RenderHarness) -> ft.Text | None:
    """浏览态代码文本控件（第一个带 spans 的 Text；行号 / 计数 Text 无 spans）。"""
    for node in h.find(lambda n: isinstance(n, ft.Text)):
        if getattr(node, "spans", None):
            return node
    return None


def _gutter_numbers(h: RenderHarness) -> list[str]:
    """行号列文本（纯数字内容）。"""
    out = []
    for node in h.find(lambda n: isinstance(n, ft.Text)):
        value = getattr(node, "value", None)
        if isinstance(value, str) and value.isdigit():
            out.append(value)
    return out


def _gutter_cell(h: RenderHarness) -> ft.Container:
    """行号单元格：内容为纯数字文本的 `Container`（行号 / 行数标签靠这条判据区分）。"""
    cells = [
        n
        for n in h.find(lambda n: isinstance(n, ft.Container))
        if isinstance(n.content, ft.Text) and str(n.content.value or "").isdigit()
    ]
    assert cells, "未找到行号单元格"
    return cells[0]


def _gutter_row(h: RenderHarness) -> ft.Container:
    """承载行号的**行容器**（content 是 Row，且首项正是行号单元格）。

    横向几何都挂在这一层与卡片容器上：行号色带的左缘 = 行容器的左内边距之后，
    代码列的右缘 = 行容器的右内边距之前。故"色带是否贴边"必须连它一起断言。
    """
    cell = _gutter_cell(h)
    for node in h.find(lambda n: isinstance(n, ft.Container)):
        row = node.content
        if isinstance(row, ft.Row) and row.controls and row.controls[0] is cell:
            return node
    raise AssertionError("未找到承载行号的行容器")


def _pane(h: RenderHarness) -> ft.Container:
    """承载正文列的那一层容器（本文档里的"代码窗格"）：细分隔线画在它的上边。

    判据取"content 是 Column 且行容器就在其中"，而不是"border 只画了上边"：
    `only_border` 会把没画的那三边填成 `BorderSide.none()`，那种判据得比到
    `.width` 才成立，读起来反而绕。
    """
    row = _gutter_row(h)
    for node in h.find(lambda n: isinstance(n, ft.Container)):
        col = node.content
        if isinstance(col, ft.Column) and any(
            c is row
            or (isinstance(c, ft.Stack) and row in (c.controls or ()))
            for c in col.controls
        ):
            return node
    raise AssertionError("未找到承载正文列的窗格容器")


def _card(h: RenderHarness) -> ft.Container:
    """代码块卡片容器：块底色 + 圆角 + 四周细边框的那一层（content 是 Column）。

    判据取"content 是 Column 且带 bgcolor"：正文列（Column）本身不是 Container、
    折叠态摘要（Row）与卡片里的各层容器都不满足；块级包裹层（wrap_block）的
    content 是卡片自身，也不满足。
    """
    cards = [
        n
        for n in h.find(lambda n: isinstance(n, ft.Container))
        if isinstance(getattr(n, "content", None), ft.Column)
        and getattr(n, "bgcolor", None) is not None
    ]
    assert cards, "未找到代码块卡片容器"
    return cards[0]


def _edit_fields(h: RenderHarness) -> list[ft.TextField]:
    return h.find(lambda n: isinstance(n, ft.TextField))


def _line_index(line):
    """这一行所在文档的「行 → 行号」索引（渲染层事件回调靠它现查行号）。"""
    index = LineIndex([line])
    return index


def _block_click_entry(h: RenderHarness):
    """块级点击入口：wrap_block 外层的 GestureDetector（on_tap）。

    点击入口已从 `Container.on_click` 迁到 `GestureDetector.on_tap`（Container 绑
    on_click 会被 flet 强制成链接小手光标，且没有 mouse_cursor 可覆盖）；`key` 仍
    留在被包裹的 Container 上，故按 content.key 定位。

    key 口径 = `views._block_frame.line_key(line)`（行身份，不是行号）：只有一个
    代码块时它就是那唯一一条 `line-*`。
    """
    return list(
        h.find(
            lambda n: getattr(n, "on_tap", None) is not None
            and _block_frame.is_line_key(
                getattr(getattr(n, "content", None), "key", None)
            )
        )
    )


def _enter_edit(h: RenderHarness) -> ft.TextField:
    """点击块级容器（wrap_block 的点击入口）进入编辑态，返回原生编辑框。

    真机上"进入编辑态"必然紧跟一次编辑框取得焦点（`_focus_edit_field` effect），
    这里一并复现：`_on_edit_focus` 会触发第二次渲染，**待下发的光标在那一次才补上**
    （挂载当次会被 Flutter 的聚焦动作覆盖，见 `_settle_edit_focus`）。因此返回的是
    重渲染后的编辑框对象。
    """
    entry = _block_click_entry(h)
    assert entry, "未找到块级容器点击入口（block frame GestureDetector.on_tap）"
    h.interact(entry[0].on_tap, None)
    fields = _edit_fields(h)
    assert fields, "进入编辑态后未生成原生 TextField"
    _settle_edit_focus(h)
    return _edit_fields(h)[0]


# ==================== 1. 分词不变式 ====================


def test_highlight_row_count_and_text_invariant():
    """行数恒等于原文行数，且逐行拼接恒等于原文（行号 / 行坐标依赖此不变式）。"""
    for lang in ("python", "javascript", "text", "no-such-lang", "", "md"):
        rows = highlight_lines(RAW_CODE, lang)
        assert len(rows) == len(RAW_LINES), f"{lang}: 行数不符"
        assert [
            "".join(t for t, _ in row) for row in rows
        ] == RAW_LINES, f"{lang}: 文本被改写"


def test_highlight_empty_code_is_single_empty_row():
    """空代码块恰有一行（与 `"".split("\\n")` 一致）。"""
    assert highlight_lines("", "python") == ((),)
    assert len(highlight_lines("", "")) == 1


def test_highlight_unknown_lang_falls_back_to_plain():
    """未知语言回退纯文本：只有默认类别，但行数与内容不变。"""
    rows = highlight_lines(RAW_CODE, "definitely-not-a-language")
    assert all(kind == DEFAULT for row in rows for _, kind in row)
    assert len(rows) == len(RAW_LINES)


def test_highlight_plain_langs_skip_tokenizing():
    """text/txt/plaintext 等视为纯文本，不做分词（无需 Pygments）。"""
    clear_highlight_cache()
    rows = highlight_lines(RAW_CODE, "plaintext")
    assert all(kind == DEFAULT for row in rows for _, kind in row)


def test_highlight_cache_returns_same_object():
    """同一 (语言, 代码) 命中缓存：文档反复重渲染不重复分词。"""
    clear_highlight_cache()
    first = highlight_lines(RAW_CODE, "python")
    assert highlight_lines(RAW_CODE, "python") is first


# ==================== 2. 软换行开关与块几何（横 + 纵） ====================


def test_word_wrap_on_uses_expanding_text_and_no_hscroll():
    """开启换行：代码文本 expand 占满行号右侧、允许折行，且无横向滚动容器。"""
    with _rendered(word_wrap=True) as h:
        text = _code_text(h)
        assert text is not None, "浏览态未渲染代码文本"
        assert text.expand is True, "开启换行时文本应 expand 撑满可用宽度"
        assert not text.no_wrap, "开启换行时不应设置 no_wrap"
        scroll_rows = [
            n
            for n in h.find(lambda n: isinstance(n, ft.Row))
            if getattr(n, "scroll", None) == ft.ScrollMode.AUTO
        ]
        assert not scroll_rows, "开启换行时不应出现横向滚动容器"


def test_word_wrap_off_uses_no_wrap_and_hscroll():
    """关闭换行：文本 no_wrap 单行不折，外层横向滚动。"""
    with _rendered(word_wrap=False) as h:
        text = _code_text(h)
        assert text is not None, "浏览态未渲染代码文本"
        assert text.no_wrap is True, "关闭换行时应设 no_wrap"
        assert not text.expand, "关闭换行时不应 expand（父级宽度无界）"
        scroll_rows = [
            n
            for n in h.find(lambda n: isinstance(n, ft.Row))
            if getattr(n, "scroll", None) == ft.ScrollMode.AUTO
        ]
        assert scroll_rows, "关闭换行时应出现横向滚动容器"


def test_gutter_numbers_cover_every_logical_line():
    """行号列覆盖全部逻辑行（含空行），编号从 1 连续递增。"""
    with _rendered() as h:
        assert _gutter_numbers(h) == [str(i) for i in range(1, len(LOGICAL_LINES) + 1)]


def test_gutter_band_is_flush_with_block_frame():
    """行号色带**贴齐块边框**：卡片容器不留水平内边距，行容器不留左内边距。

    原先卡片容器左右各留一个 `Spacing.MD`，行号色带被推开 6px —— 真机上是"行号左侧
    还有一条与代码块同色的空隙"，既浪费横向空间，也让"行号列 + 装订线"不像一条贴边的
    导轨。现在水平内边距下移到各内容自身（工具栏在 header 上、代码列右缘在行容器与
    编辑框上），色带与头部细分隔线因此两端都对齐到块边框。

    这里逐层断言，是因为"贴边"由两层相乘决定：任一层的左内边距非 0，色带就又被推离。
    """
    with _rendered() as h:
        card = _card(h)
        pad = card.padding
        assert not (pad.left or 0), f"卡片容器仍有左内边距 {pad.left}：行号色带被推离边框"
        assert not (pad.right or 0), f"卡片容器仍有右内边距 {pad.right}：会与行内边距叠加"
        row = _gutter_row(h)
        assert not (row.padding.left or 0), "行容器左内边距会再次把行号色带推离块边框"
        # 右缘的留白仍归行容器（代码列不与边框贴死），与编辑态的 content_padding.right 对齐
        assert row.padding.right == Spacing.MD, "代码列右缘的行内边距丢了"


def test_gutter_stretches_with_cjk_line_box():
    """含中文的代码行行盒更高：行号槽底板随行高铺满，底部不留缺口。

    底板在每行外包的 Stack 里用 `top=0 / bottom=0` 贴边定位（不写死 height）；行
    `Row` 必须保持 `START` —— 外层 Column 高度没有上界，`STRETCH` 会把跨轴约束
    变成无穷大，Flutter 布局出现 NaN，回调序列化失败且代码块整块不可见。
    """
    raw = "```python\n# 中文注释\nprint('你好')\n```"
    with _rendered(raw=raw) as h:
        row = _gutter_row(h)
        assert row.content.vertical_alignment == ft.CrossAxisAlignment.START, (
            "行 Row 只能 START 顶对齐；STRETCH 在无界 Column 下会产生 NaN"
        )
        stacks = [
            n
            for n in h.find(lambda n: isinstance(n, ft.Stack))
            if row in (n.controls or ())
        ]
        assert stacks, "含行号槽的行必须包在 Stack 里（底板才能上下贴边随行高铺满）"
        band = next(
            (
                c
                for c in stacks[0].controls
                if isinstance(c, ft.Container)
                and c.width == _gutter_cell_w(h)
                and c.top == 0
                and c.bottom == 0
            ),
            None,
        )
        assert band is not None, (
            "未找到行号槽底板（left=0 / top=0 / bottom=0 / width=行号列宽）"
        )
        assert band.left == 0, "底板必须贴住行左缘（才与块边框对齐）"
        assert band.height is None, "底板不得写死高度：中文行更高时底部会露出缺口"
        assert band.border is not None and band.border.right.width > 0, (
            "底板缺右侧竖分隔线"
        )


def test_toolbar_keeps_its_own_inset_after_padding_moved_in():
    """卡片不留水平内边距后，工具栏的左右缩进改由自身承担（否则图标贴到边框上）。"""
    with _rendered() as h:
        holders = [
            n
            for n in h.find(lambda n: isinstance(n, ft.Container))
            if isinstance(n.content, ft.Row)
            and getattr(n.content, "height", None) == blk._HEADER_H
        ]
        assert holders, f"定高 {blk._HEADER_H} 的工具栏未被容器承载，水平内边距无处安放"
        assert holders[0].padding.left == Spacing.MD
        assert holders[0].padding.right == Spacing.MD


def test_code_pane_is_flush_with_divider_and_bottom_frame():
    """行号色带**通高**：上端贴住细分隔线、下端贴住块下边框，两头都不悬空。

    这是横向贴边在纵轴上的同类缺陷：窗格原先上下各留一个 `Spacing.SM`，真机上就是
    "灰色行号条上下各悬空一截" —— 上缺口 8 物理 px（分隔线切开的），下缺口 16 物理
    px（窗格的那 4px 与卡片自己的 `Spacing.SM` 叠出来的）。修法与横向一致：把留白
    从容器下移到内容自身，而这里的内容**自带留白** —— 行盒是「字号 × 1.5」，字形只
    占约 1em，上下各有约 0.25em 的 leading，故窗格内边距可以直接归零。

    下缺口由两层相乘（窗格 + 卡片），任一非 0 色带就悬空，故必须一并断言；
    上边距则**不能**归零 —— 工具栏是 22px 定高的图标行，顶到上边框会显得局促。
    """
    with _rendered() as h:
        pane = _pane(h)
        assert not (pane.padding.top or 0), (
            f"窗格仍有上内边距 {pane.padding.top}：色带顶端与细分隔线之间留着缺口"
        )
        assert not (pane.padding.bottom or 0), (
            f"窗格仍有下内边距 {pane.padding.bottom}：色带下端悬空"
        )
        card = _card(h)
        assert not (card.padding.bottom or 0), (
            "卡片下内边距会让色带离开块下边框（下缺口由这两层相乘）"
        )
        assert card.padding.top == Spacing.XS, "工具栏的上呼吸位被拿掉了"


def test_empty_line_keeps_line_box():
    """空行也必须有文字片段（空格占位），否则行盒塌陷导致行号逐行错位。"""
    with _rendered() as h:
        texts = [
            n
            for n in h.find(lambda n: isinstance(n, ft.Text))
            if getattr(n, "spans", None)
        ]
        assert len(texts) == len(LOGICAL_LINES), "每个逻辑行都应有独立文本控件"
        # 第 2 个逻辑行为空
        empty_row_text = texts[1]
        assert "".join(s.text for s in empty_row_text.spans) == " "


def test_syntax_spans_use_theme_colors():
    """语法高亮确实上色：关键字 / 字符串命中 cs-ui 内置语义色板。"""
    with _rendered() as h:
        # 每个逻辑行是独立 Text，需聚合全部行才覆盖到字符串所在的那一行
        colors = [
            span.style.color
            for node in h.find(lambda n: isinstance(n, ft.Text))
            for span in (getattr(node, "spans", None) or [])
            if span.style is not None
        ]
        assert CODE_SYNTAX_LIGHT["kw"] in colors, "关键字未按主题色上色"
        assert CODE_SYNTAX_LIGHT["str"] in colors, "字符串未按主题色上色"
        assert len(set(colors)) >= 3, "语义色种类过少，疑似整体回退为单色"


# ==================== 3. 编辑态与回调契约 ====================


def test_click_enters_edit_mode_with_native_multiline_field():
    """点击代码块 → 生成原生多行 TextField（替代 CodeEditor），并保留高亮层。"""
    with _rendered() as h:
        assert _code_text(h) is not None, "初始应为浏览态"
        field = _enter_edit(h)
        assert field.multiline is True
        assert field.value == PARSED_CODE
        assert field.min_lines == len(LOGICAL_LINES)
        # 编辑态的高亮层仍应在：字符由它呈现，编辑框只留光标与选区
        assert _code_text(h) is not None, "编辑态丢失了底层高亮层"


def test_edit_change_forwards_to_on_change_code():
    """编辑框输入 → on_change_code(line_idx, value) 契约不变。"""
    rec = _Recorder()
    with _rendered(change=rec) as h:
        field = _enter_edit(h)
        h.interact(
            field.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value="x = 1")),
        )
    assert rec.calls == [(0, "x = 1")]


def test_focus_and_blur_forward_to_on_code_focus_blur():
    """聚焦 / 失焦回调形态不变，失焦后回到浏览态。"""
    focus_rec, blur_rec = _Recorder(), _Recorder()
    with _rendered(focus=focus_rec, blur=blur_rec) as h:
        field = _enter_edit(h)
        # `_enter_edit` 已复现"进入编辑态 → 编辑框取得焦点"的真实时序
        assert focus_rec.calls == [(0,)], "进入编辑态应转发一次 on_code_focus"
        h.interact(field.on_blur, None)
        assert blur_rec.calls == [(0,)]
        assert _code_text(h) is not None, "失焦后应回到高亮浏览态"
        assert not _edit_fields(h), "失焦后编辑框应被卸载"


def test_selection_change_forwards_event_to_on_code_selection():
    """选区变化回调把原始事件透传给 on_code_selection（边界跳出依赖它）。"""
    rec = _Recorder()
    event = types.SimpleNamespace(
        control=types.SimpleNamespace(value=RAW_CODE),
        selection=types.SimpleNamespace(base_offset=3, extent_offset=3),
    )
    with _rendered(selection=rec) as h:
        field = _enter_edit(h)
        h.interact(field.on_selection_change, event)
    assert rec.calls == [(0, event)]


def test_edit_field_ref_is_assigned():
    """code_field_ref 契约保留（历史上有外部持有者，聚焦另有组件内 ref）。"""
    shared = _ref(None)
    line = _code_line()

    @ft.component
    def _Probe():
        return ft.Container(
            content=lv._render_code_block(
                line, _line_index(line), 16, 800.0, _ref(None),
                _noop, _noop, _noop, _noop, _noop, shared,
                False, False, None,
                diff_mark=None, word_wrap=True,
            ),
            key="probe",
        )

    harness = RenderHarness()
    try:
        harness.render(_Probe)
        entry = _block_click_entry(harness)
        assert entry, "未找到块级容器点击入口（block frame GestureDetector.on_tap）"
        harness.interact(entry[0].on_tap, None)
        assert shared.current is not None, "code_field_ref 未被赋值为编辑框"
        assert isinstance(shared.current, ft.TextField)
    finally:
        harness.dispose()


# ==================== 4. 依赖清理 ====================


def test_flet_code_editor_dependency_removed():
    """flet-code-editor 与 pygments 都归零：分词依赖由 cs-ui 单一声明。"""
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "flet-code-editor" not in pyproject, "依赖清单仍残留 flet-code-editor"
    assert "pygments" not in pyproject, "pygments 应由 cs-ui 声明，项目不该重复"

    for rel in ("views/code_block.py", "views/line_view.py", "views/editor/_render.py"):
        src = (SRC / rel).read_text(encoding="utf-8")
        assert "import flet_code_editor" not in src, f"{rel} 仍导入 flet_code_editor"


# ==================== 5. Tab / Shift+Tab 缩进 ====================
#
# 原生多行 TextField 不会插入制表符：Flutter 把 Tab 当焦点遍历键，Flet 没有
# Focus / Shortcuts 控件、TextField 也没有 on_key_down。真机探针实测：编辑级
# KeyboardListener 能收到 Tab，但回调返回 True 拦不住遍历（KEYDOWN Tab 与 BLUR 同帧）。
# 故缩进由组件自行写入，并把这随后的失焦当遍历副作用处理——本组测试锁定该行为。


def _key_event(key: str | ft.KeyboardKey) -> types.SimpleNamespace:
    return types.SimpleNamespace(key=key)


def _keyboard_listeners(h: RenderHarness) -> list[ft.KeyboardListener]:
    return h.find(lambda n: isinstance(n, ft.KeyboardListener))


def _edit_listener(h: RenderHarness) -> ft.KeyboardListener:
    """编辑态的按键监听器（包住整个正文，焦点在代码块内才触发）。

    注意它包的是**整个叠加层**而不是编辑框：`KeyboardListener` 会把内容撑开但不
    向内容传递紧宽度，直接包编辑框会让多行 TextField 缩到内在宽度（行宽异常根因）。
    """
    listeners = _keyboard_listeners(h)
    assert listeners, "编辑态未挂载 KeyboardListener，Tab 收不到"
    return listeners[0]


def _overlay(h: RenderHarness) -> ft.Stack:
    """编辑态叠加容器：底层高亮层 + 顶层透明编辑层。"""
    stacks = h.find(lambda n: isinstance(n, ft.Stack))
    assert stacks, "编辑态未使用 Stack 叠加高亮层与编辑层"
    return stacks[0]


def _gutter_cell_w(h: RenderHarness) -> float:
    """行号列宽（从渲染出的行号单元格反推，避免在测试里复制宽度公式）。"""
    return _gutter_cell(h).width


def _caret(h: RenderHarness, field: ft.TextField, base: int, extent: int) -> None:
    """驱动一次选区变化（真实使用时由点击 / 方向键触发）。"""
    h.interact(
        field.on_selection_change,
        types.SimpleNamespace(
            control=types.SimpleNamespace(value=field.value),
            selection=types.SimpleNamespace(base_offset=base, extent_offset=extent),
        ),
    )


def _press(h: RenderHarness, listener: ft.KeyboardListener, key: str) -> None:
    h.interact(lambda: listener.on_key_down(_key_event(key)))


def test_edit_body_overlays_field_on_highlight_layer():
    """编辑态 = Stack[高亮层, 编辑层]，且监听器包住整个正文而非编辑框。

    `KeyboardListener` 只把自己撑开、不向内容传递紧宽度：若直接包住编辑框，
    多行 TextField 会缩到内在宽度（真机实测 300px vs 应有的 728px）→ 折行提前、
    块高多出两行，即"编辑态行宽异常"。故它必须在最外层。
    """
    with _rendered() as h:
        field = _enter_edit(h)
        stack = _overlay(h)
        assert isinstance(stack.controls[0], ft.Column), "Stack 底层应是高亮正文列"
        assert field not in stack.controls, "编辑框应在 Stack 的第二层里"
        listener = _edit_listener(h)
        assert listener.content is stack, "监听器应包住整个叠加层"
        assert listener.content is not field, "监听器不能直接包住编辑框（会收窄宽度）"


def test_edit_field_receives_tight_width_from_flex_parent():
    """换行模式下编辑框由 flex 容器赋予**紧宽度**，不得缩到内在宽度。

    这条直接对应"编辑态行宽异常"：宽度塌缩时编辑框只有 300px、浏览态代码列有 728px，
    折行点因此完全对不上。修复手段是让编辑框挂在 `Container(expand=True)` 下
    （无界约束下才允许退化为固定宽度）。
    """
    with _rendered(word_wrap=True) as h:
        field = _enter_edit(h)
        assert field.width is None, "换行模式不应给编辑框固定宽度，应由 flex 撑满"
        holders = [
            n
            for n in h.find(lambda n: isinstance(n, ft.Container))
            if n.expand and n.content is field
        ]
        assert holders, "编辑框未被 expand 容器承载，宽度会塌缩到内在宽度"


def test_edit_field_is_transparent_and_matches_highlight_metrics():
    """编辑框文字透明，且字体度量与高亮层逐项一致（字距尤甚）。

    任一项不一致都会让光标相对底层可见文字漂移；字距差异按 0.25px/字形线性累积，
    长行尤其明显（两层都必须**显式**指定，因为 `TextStyle.letter_spacing` 默认 None
    走继承，继承链不确定）。
    """
    with _rendered() as h:
        field = _enter_edit(h)
        style = field.text_style
        assert style.color == ft.Colors.TRANSPARENT, "编辑框文字应透明"
        assert style.letter_spacing is not None, "字距必须显式指定"

        ref = _code_text(h).spans[0].style
        assert style.font_family == ref.font_family == FONT_MONO
        assert style.size == ref.size, "字号不一致 → 行高与折行点漂移"
        assert style.height == ref.height, "行高倍数不一致 → 光标纵向漂移"
        assert style.letter_spacing == ref.letter_spacing, "字距不一致 → 光标横向漂移"


def test_edit_field_declares_non_forcing_strut():
    """编辑框必须显式带"不强制行高"的 strut —— 这是光标纵向漂移的根因修复。

    `TextField` 不指定 strut 时，Flutter 会自造一个 `force_strut_height=True` 的 strut，
    把每行高度钉死为 `size × height`（16×1.5=24px）；而浏览层 `ft.Text` 无 strut，
    行盒取"该行所有 run 的自然行高最大值"。两者仅在纯 ASCII 下相等——
    行内一旦出现需要字体回退的字形（中文注释、emoji），`ft.Text` 行盒变成 25px、
    编辑框仍是 24px，于是**每经过一个中文/emoji 行，可见文字相对光标下移 1px**，
    越往下越明显，即用户报的"越往后面的行光标越往上偏"。

    `force_strut_height=False` 让 strut 只保证下限，编辑框行盒退化为与 `ft.Text`
    相同的自然最大值，两层逐行严格相等。此测试锁死这一约束，防止被"顺手简化"掉。
    """
    with _rendered() as h:
        field = _enter_edit(h)
        strut = field.strut_style
        assert strut is not None, "编辑框缺 strut_style → Flutter 自造强制 strut，中文/emoji 行光标上飘"
        assert strut.force_strut_height is False, "strut 必须不强制行高，否则回退字形的行盒被压扁"
        assert strut.font_family == FONT_MONO, "strut 字体族应与正文一致"
        assert strut.height == blk._CODE_LINE_HEIGHT, "strut 行高倍数应与正文一致"


def test_edit_strut_helper_shape():
    """`_edit_strut` 是编辑框 strut 的唯一来源，字段须与正文样式同源同值。"""
    strut = blk._edit_strut(16)
    assert isinstance(strut, ft.StrutStyle)
    assert strut.font_family == FONT_MONO
    assert strut.size == 16
    assert strut.height == blk._CODE_LINE_HEIGHT
    assert strut.force_strut_height is False

    ref = blk._span_style(ft.Colors.WHITE, 16)
    assert strut.font_family == ref.font_family
    assert strut.size == ref.size
    assert strut.height == ref.height


def test_edit_field_text_area_aligns_with_highlight_column():
    """编辑框文本区与浏览态代码列**同 x 同宽** —— 两层折行点一致的前提。

    两层是各自独立构造的：浏览态的左缘来自"行号列宽 + Row spacing"、右缘来自行容器的
    右内边距；编辑态两侧都由编辑框自己的 `content_padding` 一次给出。卡片容器**不留
    水平内边距**（行号色带要贴块边框，见 `test_gutter_band_is_flush_with_block_frame`），
    故这些留白只能落在上面两处；任一层少给一段，两层的可用宽度就差一个 `Spacing.MD`，
    折行点随之提前/推后——真机探针实测两侧文本区同为 728px 时折行点才完全一致。

    断言的是**两层的对齐关系本身**（而不是"右侧必须是 0"这类单侧实现细节）：
    任一层改了内边距而没同步另一层，本条立即变红。
    """
    with _rendered() as h:
        field = _enter_edit(h)
        pad = field.content_padding
        row = _gutter_row(h)
        gutter = _gutter_cell_w(h)

        # 左缘：浏览态 = 行号列宽 + Row spacing；编辑态 = 编辑框的左内边距
        assert row.content.spacing == Spacing.MD, "行号与代码之间的间距已变，两层左缘不再同 x"
        expected_left = gutter + row.content.spacing
        assert pad.left == expected_left, (
            f"编辑框左内边距 {pad.left} ≠ 浏览态代码列左缘 {expected_left}"
        )

        # 右缘：浏览态 = 行容器右内边距；编辑态 = 编辑框右内边距
        assert pad.right == (row.padding.right or 0), (
            f"两层右缘留白不一致（编辑态 {pad.right} vs 浏览态 {row.padding.right}）"
            "→ 可用宽度差一个间距，折行点对不上"
        )


def test_word_wrap_off_edit_shares_scroll_with_highlight():
    """关闭换行：高亮层与编辑层共用同一个横向滚动容器（滚动位置天然同步）。"""
    with _rendered(word_wrap=False) as h:
        field = _enter_edit(h)
        stack = _overlay(h)
        scroll_rows = [
            n
            for n in h.find(lambda n: isinstance(n, ft.Row))
            if getattr(n, "scroll", None) == ft.ScrollMode.AUTO
        ]
        assert scroll_rows, "关闭换行时编辑态应有横向滚动容器"
        assert any(stack in (r.controls or []) for r in scroll_rows), (
            "叠加层应直接放进滚动容器，两层才能同步滚动"
        )
        assert field.width is not None, "无界约束下必须给编辑框固定宽度（flex 不可用）"


def test_tab_inserts_indent_and_forwards_to_on_change_code():
    """Tab 在光标处插入 4 空格，并经 on_change_code 回写文档（与手打输入同一路径）。

    编辑框文本以文档为唯一真相：缩进经 on_change_code 写入文档 → 重渲染用文档文本
    重建编辑框（key 稳定，不重挂载）。这里断言的是这条链路的前半段。
    """
    rec = _Recorder()
    with _rendered(change=rec) as h:
        field = _enter_edit(h)
        pos = PARSED_CODE.index("def main()")
        _caret(h, field, pos, pos)
        _press(h, _edit_listener(h), "Tab")

        expected = PARSED_CODE[:pos] + "    " + PARSED_CODE[pos:]
        assert rec.calls == [(0, expected)], "缩进未回写文档"
        assert _edit_fields(h), "缩进后不应掉出编辑态"


def test_tab_keeps_caret_after_inserted_indent():
    """缩进后的光标经渲染参数下发到编辑框（否则 Flutter 会把它甩到文末）。

    光标不能在 effect 里回写：渲染后的控件是冻结的，改属性会抛
    "Frozen controls cannot be updated."，故必须作为构造参数给出。
    """
    with _rendered() as h:
        field = _enter_edit(h)
        pos = PARSED_CODE.index("print")
        _caret(h, field, pos, pos)
        _press(h, _edit_listener(h), "Tab")

        updated = _edit_fields(h)[0]
        assert updated.selection is not None, "缩进后未下发光标位置"
        assert updated.selection.base_offset == pos + 4
        assert updated.selection.extent_offset == pos + 4


def test_repeated_tab_indents_progressively():
    """连按 Tab 逐级插入缩进：光标快照随缩进推进（不会被上一次的位置钉住）。

    顺带锁定"待下发光标只用一次"：若第一次的光标一直挂在渲染参数上，第二次 Tab
    会重新插入到同一列而不是往后推进。
    """
    with _rendered() as h:
        field = _enter_edit(h)
        pos = PARSED_CODE.index("print")
        _caret(h, field, pos, pos)
        _press(h, _edit_listener(h), "Tab")
        assert _edit_fields(h)[0].selection.base_offset == pos + 4
        _press(h, _edit_listener(h), "Tab")
        assert _edit_fields(h)[0].selection.base_offset == pos + 8


def test_shift_tab_outdents_current_line():
    """Shift+Tab 删掉当前行的缩进。"""
    rec = _Recorder()
    with _rendered(change=rec) as h:
        field = _enter_edit(h)
        # "    print('hi')" 行内光标在 print 之后
        pos = PARSED_CODE.index("print")
        _caret(h, field, pos, pos)
        # Shift 自身按键先到达（KeyDownEvent 不带修饰键，只能靠跟踪）
        _press(h, _edit_listener(h), "Shift")
        _press(h, _edit_listener(h), "Tab")

        expected = PARSED_CODE[: pos - 4] + PARSED_CODE[pos:]
        assert rec.calls == [(0, expected)]
        assert _edit_fields(h)[0].selection.base_offset == pos - 4


def test_shift_tab_without_indent_makes_no_change():
    """行首无缩进时 Shift+Tab 是空变换：不回写文档（否则产生空撤销条目），
    但仍要保持编辑态（Tab 的焦点遍历照样发生，必须把焦点收回）。"""
    rec = _Recorder()
    blur_rec = _Recorder()
    with _rendered(change=rec, blur=blur_rec) as h:
        field = _enter_edit(h)
        _caret(h, field, 0, 0)
        _press(h, _edit_listener(h), "Shift")
        _press(h, _edit_listener(h), "Tab")
        assert rec.calls == []
        assert _edit_fields(h), "空变换的 Shift+Tab 不该把用户踢出代码块"
    assert blur_rec.calls == []


def test_ctrl_tab_does_not_indent():
    """Ctrl+Tab 是全局标签切换，不能在代码块内插入缩进。"""
    rec = _Recorder()
    with _rendered(change=rec) as h:
        field = _enter_edit(h)
        _caret(h, field, 3, 3)
        _press(h, _edit_listener(h), "Control")
        _press(h, _edit_listener(h), "Tab")
    assert rec.calls == [], "Ctrl+Tab 被误当缩进"


def test_tab_induced_blur_keeps_edit_mode():
    """Tab 引发的失焦是 Flutter 焦点遍历的副作用：不掉出编辑态、不清理围栏聚焦态。

    真机上失焦与按键同帧到达（在重渲染 / 焦点回收之前），故这里把两个回调放在
    同一次交互里顺序触发，复现该时序。
    """
    blur_rec = _Recorder()
    with _rendered(blur=blur_rec) as h:
        field = _enter_edit(h)
        listener = _edit_listener(h)
        pos = PARSED_CODE.index("def main()")
        _caret(h, field, pos, pos)

        def _tab_then_blur() -> None:
            listener.on_key_down(_key_event("Tab"))
            edit_field.on_blur(None)

        edit_field = _edit_fields(h)[0]
        h.interact(_tab_then_blur)

        assert blur_rec.calls == [], "把遍历副作用当成了真实失焦（会清掉撤销会话）"
        assert _edit_fields(h), "Tab 后被踢出了编辑态"
        assert _code_text(h) is not None, "编辑态应保留底层高亮层"


def test_real_blur_still_exits_edit_mode():
    """非 Tab 引起的失焦仍正常退出编辑态（抑制只作用于紧接着 Tab 的那一次）。"""
    blur_rec = _Recorder()
    with _rendered(blur=blur_rec) as h:
        field = _enter_edit(h)
        h.interact(field.on_blur, None)
    assert blur_rec.calls == [(0,)]
    assert _code_text(h) is not None
    assert not _edit_fields(h)


# ==================== 6. 头部工具栏紧凑性 ====================


def _subtree(root) -> Iterator:
    """头部子树遍历：在 harness.walk 之上补 `items`。

    `harness.walk` 只顺着 controls / content / actions / title 下钻，而语言菜单的
    `PopupMenuItem` 只存在于 `PopupMenuButton.items` 里，不补这一步就遍历不到。
    """
    for node in walk(root):
        yield node
        items = getattr(node, "items", None)
        if isinstance(items, (list, tuple)):
            for item in items:
                if isinstance(item, ft.BaseControl):
                    yield from _subtree(item)


def _header(h: RenderHarness) -> ft.Row:
    """头部工具栏：按高度常量定位（不猜控件顺序）。"""
    rows = [
        n
        for n in h.find(lambda n: isinstance(n, ft.Row))
        if getattr(n, "height", None) == blk._HEADER_H
    ]
    assert rows, f"未找到定高为 {blk._HEADER_H} 的头部工具栏"
    return rows[0]


def _lang_button(h: RenderHarness) -> ft.PopupMenuButton:
    btns = h.find(lambda n: isinstance(n, ft.PopupMenuButton))
    assert btns, "头部未挂载语言选择器"
    return btns[0]


def _lang_item_text(item: ft.PopupMenuItem) -> str:
    """语言菜单项里的展示名：cs-ui 用自绘 Row（勾选槽 + Text）而非 Material checked。"""
    texts = [
        str(getattr(n, "value", "") or "")
        for n in walk(getattr(item, "content", None))
        if isinstance(n, ft.Text)
    ]
    return texts[0] if texts else ""


def _lang_item_checked(item: ft.PopupMenuItem) -> bool:
    """该语言菜单项是否当前选中（固定勾选槽里有 CHECK 图标即选中）。"""
    return any(
        isinstance(n, ft.Icon) and n.icon == ft.Icons.CHECK_ROUNDED
        for n in walk(getattr(item, "content", None))
    )


def _header_icon_btns(h: RenderHarness) -> list[ft.Container]:
    """头部紧凑图标按钮：定见方 + ink 水波 + 单个 Icon。"""
    return [
        n
        for n in _subtree(_header(h))
        if isinstance(n, ft.Container)
        and n.ink
        and n.width == blk._HEADER_H
        and n.height == blk._HEADER_H
    ]


def test_header_row_height_is_locked_to_compact_token():
    """头部行高被显式锁定。

    行高由**最高子项**决定，不锁就会被 Material 的固有尺寸顶回去——这正是
    "顶部行过高"的成因，跟内边距无关（真机探针：压内边距后行高纹丝不动）。
    """
    with _rendered() as h:
        assert _header(h).height == blk._HEADER_H, "头部行高未锁定在紧凑高度"


def test_header_has_no_material_min_tap_target_controls():
    """头部不得出现 IconButton / Dropdown（含菜单项内容里的）。

    真机实测高度：IconButton 40（`visual_density=COMPACT` 也只降到 32）、
    Dropdown **恒为 48** —— 即使 `dense=True` / `text_size=12` / 内边距归零。
    且 Dropdown 用 `height=` 强压会**裁切其文字**（压到 24 时文字溢出到下一行标签上），
    所以它只能整体换掉，不能压。这条守住"换掉"的结论。
    """
    with _rendered() as h:
        for node in _subtree(_header(h)):
            assert not isinstance(
                node, (ft.IconButton, ft.Dropdown)
            ), f"头部出现 {type(node).__name__}：其固有高度会顶大行高"


def test_header_children_declare_explicit_height_within_cap():
    """每个定高子项都不超过 `_HEADER_H`。

    头部行高是**硬锁**的，超过该值的子项会被静默裁切（视觉损坏、无报错）。
    这条守住"硬锁不会切到东西"这一前提，也就守住了上一条的替换是安全的。
    """
    with _rendered() as h:
        sized = [
            n
            for n in _subtree(_header(h))
            if isinstance(n, (ft.Container, ft.PopupMenuButton))
            and getattr(n, "height", None) is not None
        ]
        assert len(sized) >= 3, f"头部定高子项过少（{len(sized)}），结构可能已变"
        for node in sized:
            assert node.height <= blk._HEADER_H, (
                f"{type(node).__name__} 高 {node.height} > {blk._HEADER_H}，"
                "会被头部硬锁裁切"
            )


def test_header_icon_buttons_are_compact_and_clickable():
    """折叠 / 折行 / 复制用固定尺寸 Container（项目紧凑按钮惯例），不是 IconButton。"""
    with _rendered() as h:
        btns = _header_icon_btns(h)
        tooltips = [n.tooltip for n in btns]
        assert tooltips == ["折叠", "取消自动折行", "复制代码"], (
            f"头部图标按钮不符：{tooltips}"
        )
        for node in btns:
            assert node.on_click is not None, "图标按钮没有单击回调"
        assert len(h.find(lambda n: isinstance(n, ft.IconButton))) == 0


def test_header_shows_line_count_and_no_decoration_icon():
    """头部信息构成：折叠 / 语言 / 行数 / 复制；无装饰性冗余图标。"""
    with _rendered() as h:
        header = _header(h)
        texts = [
            getattr(n, "value", None)
            for n in _subtree(header)
            if isinstance(n, ft.Text)
        ]
        assert f"{len(LOGICAL_LINES)} 行" in texts, f"缺少行数标签：{texts}"
        assert any(isinstance(n, ft.PopupMenuButton) for n in _subtree(header))
        assert not any(
            isinstance(n, ft.Icon) and n.icon == ft.Icons.DATA_OBJECT
            for n in _subtree(header)
        ), "装饰性图标应已移除以保持头部紧凑"


def test_language_trigger_shows_display_name_not_fence_key():
    """语言标签显示展示名（Python），而不是围栏里的标识（python）。"""
    with _rendered() as h:
        texts = [
            getattr(n, "value", None)
            for n in _subtree(_lang_button(h).content)
            if isinstance(n, ft.Text)
        ]
        assert "Python" in texts, f"语言标签未显示展示名：{texts}"
        assert "python" not in texts, "语言标签显示了围栏标识而非展示名"


def test_language_menu_lists_common_langs_and_checks_current():
    """菜单覆盖常用语言、项高已压缩、且恰好勾选当前语言。"""
    with _rendered() as h:
        items = _lang_button(h).items
        assert len(items) == len(blk._COMMON_LANGS), "语言菜单项数与常用清单不符"
        checked = [i for i in items if _lang_item_checked(i)]
        assert len(checked) == 1, "应当只有当前语言被勾选"
        assert _lang_item_text(checked[0]) == "Python"
        assert all(i.height < 48 for i in items), "菜单项未压缩（默认 48，26 项会很长）"


def test_language_menu_click_forwards_key_to_on_change_lang():
    """选中菜单项 → on_change_lang(line_idx, 标识)，契约与旧 Dropdown 一致。"""
    rec = _Recorder()
    with _rendered(change_lang=rec) as h:
        items = _lang_button(h).items
        go = [i for i in items if _lang_item_text(i) == "Go"]
        assert go, "语言菜单里没有 Go 选项"
        h.interact(go[0].on_click, None)
    assert rec.calls == [(0, "go")], f"选语言回传不符契约：{rec.calls}"


def test_language_menu_appends_unknown_current_lang():
    """围栏写了清单外的标识（如 py3）时：末位追加并勾选，用户能看到当前状态。"""
    with _rendered(raw="```py3\n" + RAW_CODE + "```") as h:
        items = _lang_button(h).items
        assert len(items) == len(blk._COMMON_LANGS) + 1, "未追加清单外的当前语言"
        last = items[-1]
        assert _lang_item_checked(last) is True, "清单外的当前语言未被勾选"
        assert _lang_item_text(last) == "py3"


def test_lang_display_maps_known_and_passes_unknown_through():
    """展示名映射：空标识 → Plain text，未知标识原样回显（别名不等于无语言）。"""
    assert blk._lang_display("") == "Plain text"
    assert blk._lang_display("python") == "Python"
    assert blk._lang_display("cpp") == "C++"
    assert blk._lang_display("py3") == "py3"


def test_lang_entries_appends_unknown_current_only():
    """`_lang_entries`：常用清单打底，仅在必要时追加当前语言，不改动原清单。"""
    assert blk._lang_entries("python") == blk._COMMON_LANGS
    assert blk._lang_entries("") == blk._COMMON_LANGS
    entries = blk._lang_entries("py3")
    assert entries[:-1] == blk._COMMON_LANGS
    assert entries[-1] == ("py3", "py3")


def test_collapse_button_switches_to_preview():
    """折叠按钮切到首行预览：正文（高亮层 / 编辑框）卸载。

    顺带锁定折叠态的横向与下方缩进：预览是一张嵌在块里的圆角卡片（自带底色 +
    圆角），缩进靠 **margin** 自己留——卡片容器已不留水平内边距、下边也不留
    （折叠态不是代码窗格，见 `test_gutter_band_is_flush_with_block_frame` 与
    `test_code_pane_is_flush_with_divider_and_bottom_frame`），漏掉就会与框架线
    叠成双层边。
    """
    with _rendered() as h:
        collapse = [n for n in _header_icon_btns(h) if n.tooltip == "折叠"]
        assert collapse, "未找到折叠按钮"
        h.interact(collapse[0].on_click, None)
        assert _code_text(h) is None, "折叠后仍渲染了正文高亮层"
        assert not _edit_fields(h), "折叠后不应有编辑框"
        inset = [
            n
            for n in h.find(lambda n: isinstance(n, ft.Container))
            if n.margin is not None
            and (n.margin.left or 0) == Spacing.MD
            and (n.margin.right or 0) == Spacing.MD
        ]
        assert inset, "折叠态摘要未自带水平缩进 → 会贴到块边框（框架线叠双层边）"
        assert inset[0].margin.bottom == Spacing.SM, (
            "折叠态摘要未留下边距 → 圆角卡片压到块下边框上（卡片下内边距已归零）"
        )


# ==================== 7. 点击定位（光标落在点击处，而非代码块末尾） ====================
#
# 缺陷背景：点击任意位置进入编辑态时，编辑框以 `selection=None` 新建，Flutter 给
# 新建且将获焦的 TextField 的默认选区是**文末** —— 表现为"点哪都跳到代码块最后
# 一行"。修复方式是把点击坐标映射成字符偏移，随渲染参数下发为 `selection`。
#
# 映射分两级：行（由每行的点击容器精确给出）→ 行内（y 定视觉行、x 定列）。


def _row_click_containers(h: RenderHarness) -> list[ft.Container]:
    """逻辑行级点击容器：`Container` 且 content 是 `Row`。

    浏览态每个逻辑行外面套一层（承载点击定位）；块级容器（wrap_block 的 on_click）
    的 content 是 Column，因此不会被这个判据误收。
    """
    return [
        n
        for n in h.find(lambda n: isinstance(n, ft.Container))
        if getattr(n, "on_click", None) is not None
        and isinstance(getattr(n, "content", None), ft.Row)
    ]


def _row_start_offsets() -> list[int]:
    """每个逻辑行在代码全文中的起始偏移（逐行累加 len+1 个换行符）。"""
    out, acc = [], 0
    for text in LOGICAL_LINES:
        out.append(acc)
        acc += len(text) + 1
    return out


def _tap_row(h: RenderHarness, row_idx: int, x: float, y: float) -> None:
    """在指定逻辑行上模拟一次**真实点击**（x 从**行左缘**起算，含行号列）。

    真机的事件序列是「`on_tap_down`（`TapEvent`，**带坐标**）→ `on_click`
    （`ControlEvent`，**不带坐标**）」，这里逐字复现：坐标只喂给 tap_down，
    on_click 只给一个无坐标事件。这正是原缺陷的形状——`ft.Container.on_click`
    的声明是 `ControlEventHandler`，真机实测 `local=None`；位置若只能从 on_click
    取，映射永远拿不到输入，光标就被 Flutter 甩到文末。
    """
    rows = _row_click_containers(h)
    assert len(rows) == len(LOGICAL_LINES), (
        f"行级点击容器数应为逻辑行数 {len(LOGICAL_LINES)}，实际 {len(rows)}"
    )
    row = rows[row_idx]
    tap_down = getattr(row, "on_tap_down", None)
    assert tap_down is not None, "行容器必须绑定 on_tap_down —— 坐标只在该事件上"
    h.interact(tap_down, types.SimpleNamespace(local_position=ft.Offset(x, y)))
    # ControlEvent 的等价物：只有 name/control，没有 local_position
    h.interact(row.on_click, types.SimpleNamespace(name="click"))


def _settle_edit_focus(h: RenderHarness) -> None:
    """模拟编辑框取得焦点，促成**第二次**渲染（光标在那一次才被下发）。

    挂载当次不能下发 selection：新建的编辑框在本帧末尾才拿到焦点，Flutter 取得焦点
    时会把光标重置到文末，挂载时带的 selection 会被覆盖（真机实测：TTF 收到
    `selection=14`，客户端却回报 `base=38`）。故真实时序是
    「挂载（selection=None）→ on_focus → 重渲染（带 selection）」，这里复现第二步。
    """
    fields = _edit_fields(h)
    assert fields, "未进入编辑态"
    handler = getattr(fields[0], "on_focus", None)
    assert handler is not None, "编辑框未绑定 on_focus"
    h.interact(handler, types.SimpleNamespace(control=fields[0]))


def _caret_offset_after_tap(h: RenderHarness, row_idx: int, x: float, y: float) -> int:
    """点击某行、等编辑框聚焦后，编辑框收到的光标偏移。"""
    _tap_row(h, row_idx, x, y)
    _settle_edit_focus(h)
    fields = _edit_fields(h)
    assert fields, "点击代码行后未进入编辑态"
    sel = fields[0].selection
    assert sel is not None, (
        "点击后未下发光标位置 —— 会退化为 Flutter 默认的文末（原缺陷）"
    )
    return int(sel.base_offset)


def _text_x(h: RenderHarness, text_px: float) -> float:
    """代码文本内的 x 换算成行容器坐标（加上行号列宽与 Row 间距）。"""
    return _gutter_cell_w(h) + Spacing.MD + text_px


def test_click_places_caret_on_clicked_row_not_block_end():
    """回归守护：点击中间行 → 光标落在**该行**，而不是代码块末尾。

    这是本次修复的核心：原实现在任何位置点击都把光标甩到文末（点第 3 行也跳到
    最后一行），用户无法用鼠标定位到想改的那一行。
    """
    starts = _row_start_offsets()
    with _rendered() as h:
        off = _caret_offset_after_tap(h, 2, _text_x(h, 0.0), 0.0)
    assert off == starts[2], f"光标未落在第 3 行起点：{off} != {starts[2]}"
    assert off != len(PARSED_CODE), "光标落到了代码块末尾（原缺陷未修复）"


def test_click_on_every_row_start_lands_on_that_row():
    """逐行点击行首：每一行都精确命中（含空行）。"""
    starts = _row_start_offsets()
    for row_idx, expected in enumerate(starts):
        with _rendered() as h:
            off = _caret_offset_after_tap(h, row_idx, _text_x(h, 0.0), 0.0)
        assert off == expected, f"第 {row_idx + 1} 行行首应得 {expected}，实得 {off}"


def test_click_on_gutter_falls_to_row_start():
    """点行号列（x 在代码文本左缘之外）→ 落在该行行首。"""
    starts = _row_start_offsets()
    with _rendered() as h:
        off = _caret_offset_after_tap(h, 3, 0.0, 0.0)
    assert off == starts[3], f"点行号列应落在行首 {starts[3]}，实得 {off}"


def test_click_x_uses_midpoint_snap():
    """列命中用中点吸附：点在字符左半 → 落在它之前，右半 → 落在它之后。

    字宽 = 0.6em + 字距补偿 0.25（FONT_MONO 即 cs-ui 随包 JetBrains Mono，
    拉丁 advance 实测恒为 0.6em；与 `ui.mono_advance_em()` 的取值同源）。
    """
    adv = 16 * 0.6 + 0.25
    with _rendered() as h:
        left_half = _caret_offset_after_tap(h, 0, _text_x(h, adv * 2 + adv * 0.25), 0.0)
    with _rendered() as h:
        right_half = _caret_offset_after_tap(h, 0, _text_x(h, adv * 2 + adv * 0.75), 0.0)
    assert left_half == 2, f"点在 3 号字左半应落在其前（偏移 2），实得 {left_half}"
    assert right_half == 3, f"点在 3 号字右半应落在其后（偏移 3），实得 {right_half}"


def test_click_past_line_end_clamps_to_that_line_end():
    """x 超出该行右端 → 落在**该行**末尾，不是代码块末尾（关键区分）。"""
    with _rendered() as h:
        off = _caret_offset_after_tap(h, 0, _text_x(h, 9999.0), 0.0)
    assert off == len(LOGICAL_LINES[0]), f"应落在第 1 行末尾，实得 {off}"


def test_click_without_local_position_degrades_to_plain_enter_edit():
    """事件缺 `local_position`（非真机来源）→ 只进入编辑态，不猜位置。

    这条同时守住既有调用约定：块级容器与测试都用 `on_click(None)` 进入编辑态。
    """
    with _rendered() as h:
        _tap_row_eventless(h)
        assert _edit_fields(h), "无坐标事件也应能进入编辑态"


def _tap_row_eventless(h: RenderHarness) -> None:
    """以 `None` 事件触发行级点击（模拟无坐标来源）。"""
    rows = _row_click_containers(h)
    h.interact(rows[0].on_click, None)


# 一行 300 个字符：在夹具宽度（800）下必然折成多条视觉行，折行点对宽度敏感
LONG_FENCE = "```python\n" + "x" * 300 + "\n```"


def test_click_wrap_width_matches_rendered_insets():
    """点击定位用的折行宽度必须与**渲染出来的内边距**同源。

    `text_area_w` 是渲染期的局部量：算错一个 `Spacing.MD`，任何控件都不会长得不一样，
    只有"点在有折行的行上、光标落错列"才会暴露（那要真机才能看见）。故这里把它钉死：
    用渲染树里**实测**的内边距（卡片左右内边距 / 行号列宽 / Row spacing / 行容器右内边距）
    反推出文本区宽度，喂给同一套映射，再与真实点击下发的偏移比对——两者必须落到同一字符。

    换行开关、卡片内边距、行容器内边距任一处改动而没同步 `text_area_w`，本条即红。
    """
    with _rendered(raw=LONG_FENCE) as h:
        card = _card(h)
        row = _gutter_row(h)
        layout_w = (
            _CONTENT_WIDTH
            - (card.padding.left or 0)
            - (card.padding.right or 0)
            - _gutter_cell_w(h)
            - row.content.spacing
            - (row.padding.right or 0)
        )
        code = parse_markdown(LONG_FENCE).lines[0].segments[0].text
        # 落在**折行后的第二视觉行**上：偏移量由折行宽度决定
        y = 16 * blk._CODE_LINE_HEIGHT + 1.0
        expected = blk._caret_offset_in_code(code, 0, 0.0, y, 16, layout_w)
        assert expected > 0, "该文档在夹具宽度下没有折行，测不到折行宽度"

        # 逐字复现真机序列：on_tap_down 带坐标 → on_click 不带坐标
        # （不用 `_tap_row`：它按默认文档的逻辑行数做断言，本文档只有 1 行）
        rows = _row_click_containers(h)
        assert len(rows) == 1, f"本文档应只有 1 条逻辑行，实得 {len(rows)}"
        h.interact(
            rows[0].on_tap_down,
            types.SimpleNamespace(local_position=ft.Offset(_text_x(h, 0.0), y)),
        )
        h.interact(rows[0].on_click, types.SimpleNamespace(name="click"))
        _settle_edit_focus(h)
        fields = _edit_fields(h)
        assert fields and fields[0].selection is not None, "点击后未下发光标位置"
        off = int(fields[0].selection.base_offset)
        assert off == expected, (
            f"点击定位的折行宽度与渲染内边距不同源：实得 {off}，"
            f"按实测内边距应得 {expected}（文本区宽 {layout_w}）"
        )


# ---------- 纯函数：_caret_offset_in_code ----------


def test_caret_offset_pure_function_maps_row_and_column():
    """纯函数映射：行起点 + 行内列，逐行累加换行符。"""
    code = "abc\ndef\n\nxyz"
    # 行首：x 在文本左缘之外一律落到该行首
    assert blk._caret_offset_in_code(code, 0, -5.0, 0.0, 16, float("inf")) == 0
    assert blk._caret_offset_in_code(code, 1, -5.0, 0.0, 16, float("inf")) == 4
    assert blk._caret_offset_in_code(code, 2, -5.0, 0.0, 16, float("inf")) == 8
    assert blk._caret_offset_in_code(code, 3, -5.0, 0.0, 16, float("inf")) == 9
    # 空行只有偏移 0（浏览态用空格 span 撑行盒，没有可落字的列）
    assert blk._caret_offset_in_code(code, 2, 500.0, 0.0, 16, float("inf")) == 8


def test_caret_offset_pure_function_out_of_range_row_is_clamped():
    """行号越界钳制到首/末行（点击事件与重渲染之间文档可能已变短）。"""
    code = "abc\ndef"
    assert blk._caret_offset_in_code(code, -3, -5.0, 0.0, 16, float("inf")) == 0
    assert blk._caret_offset_in_code(code, 99, -5.0, 0.0, 16, float("inf")) == 4


def test_caret_offset_never_exceeds_code_length():
    """任何坐标下返回的偏移都在 [0, len(code)] 内（可直接用于 TextSelection）。"""
    code = "abc\ndefgh\nij"
    for row in range(3):
        for x in (-50.0, 0.0, 5.0, 500.0):
            for y in (-10.0, 0.0, 24.0, 500.0):
                off = blk._caret_offset_in_code(code, row, x, y, 16, float("inf"))
                assert 0 <= off <= len(code), f"越界：row={row} x={x} y={y} -> {off}"


def test_caret_offset_wrapped_row_second_visual_line_is_later_in_row():
    """折行的行：点第 2 个视觉行应落在该行内更靠后的位置（同一 x 下）。

    折行行不套用"每行一个视觉行"，故 y 必须参与映射；这里只断言"更靠后"这一
    不依赖具体断点位置的相对性质，避免把折行算法的实现细节写进测试。
    """
    row_text = "word " * 60
    code = row_text.rstrip()
    line_h = blk._code_line_h(16)
    # 可用宽度取小值，确保该行折行
    first = blk._caret_offset_in_code(code, 0, 0.0, 0.0, 16, 200.0)
    second = blk._caret_offset_in_code(code, 0, 0.0, line_h + 1.0, 16, 200.0)
    assert first == 0
    assert second > first, "第 2 个视觉行应落在该行内更靠后处"
    assert second < len(code), "不应越过该行末尾"


def test_caret_offset_wrapped_row_last_visual_line_reaches_row_end():
    """折行的行：点最后一个视觉行，x 超出右端 → 落在该行末尾。"""
    row_text = "word " * 60
    code = row_text.rstrip()
    line_h = blk._code_line_h(16)
    last_y = line_h * 20  # 远超该行视觉行数 → 钳制到最后一行的 y 区间
    off = blk._caret_offset_in_code(code, 0, 9999.0, last_y, 16, 200.0)
    assert off == len(code), f"应钳到该行末尾，实得 {off}"


def test_caret_offset_line_height_matches_render_contract():
    """行高换算 = round(字号 × 1.5)，与浏览态行盒 / 编辑态 strut 同源。"""
    assert blk._code_line_h(16) == round(16 * blk._CODE_LINE_HEIGHT) == 24
    assert blk._code_line_h(12) == 18


def test_click_row_containers_cover_every_logical_line():
    """每个逻辑行都有独立的点击容器 —— 行定位靠它精确给出，不能少也不能多。"""
    with _rendered() as h:
        assert len(_row_click_containers(h)) == len(LOGICAL_LINES)


def test_click_position_survives_word_wrap_off():
    """关闭换行：每行仍是单视觉行，列映射不依赖行高。"""
    with _rendered(word_wrap=False) as h:
        off = _caret_offset_after_tap(h, 2, _text_x(h, 0.0), 0.0)
    assert off == _row_start_offsets()[2]


# ---------- 两段式：位置取 on_tap_down、动作取 on_click、光标在聚焦后下发 ----------


def test_click_carries_position_through_tap_down_then_click():
    """整条真机链路：tap_down 记位置 → on_click 用位置 → 聚焦后下发光标。

    回归守护本次缺陷的**根因链**（任一环断掉都会退化成"点哪都到文末"）：
    1. `Container.on_click` 收到的是无坐标的 `ControlEvent`（真机实测 `local=None`），
       位置只能由 `on_tap_down`（`TapEvent`）提供；
    2. 挂载当次下发的 selection 会被 Flutter 的聚焦动作覆盖，必须等聚焦后重发一次。
    """
    starts = _row_start_offsets()
    assert starts[1] != len(PARSED_CODE), "取样行不该是代码块末行，否则断不出缺陷"
    with _rendered() as h:
        rows = _row_click_containers(h)
        # 只喂坐标给 tap_down（真实事件就是这么来的）
        h.interact(
            rows[1].on_tap_down,
            types.SimpleNamespace(local_position=ft.Offset(_text_x(h, 0.0), 3.0)),
        )
        h.interact(rows[1].on_click, types.SimpleNamespace(name="click"))
        # ① 挂载当次：不下发光标（下发也会被聚焦覆盖）
        assert _edit_fields(h)[0].selection is None, "挂载当次不应下发 selection"
        # ② 聚焦后：光标补发到点击处（第 2 行行首）
        _settle_edit_focus(h)
        sel = _edit_fields(h)[0].selection
    assert sel is not None, "聚焦后仍未下发光标"
    assert int(sel.base_offset) == starts[1], f"应落第 2 行行首 {starts[1]}，实得 {sel}"


def test_tap_down_alone_does_not_enter_edit():
    """只按下（`on_tap_down`）不进编辑态：在代码块上拖动滚动文档不应误入编辑。

    这是"位置与动作分成两个 handler"的直接收益——`on_tap_down` 在按下瞬间就触发，
    被判定为拖动时也会触发；若在那里直接进编辑态，拖动滚动就会误入编辑。
    进编辑态必须交给 `on_click`（抬起且未被取消）。
    """
    with _rendered() as h:
        rows = _row_click_containers(h)
        tap_down = rows[0].on_tap_down
        h.interact(tap_down, types.SimpleNamespace(local_position=ft.Offset(40.0, 5.0)))
        assert not _edit_fields(h), "仅 tap_down 就进了编辑态（拖动会误入编辑）"


def test_caret_is_dispatched_only_after_focus():
    """两段式下发：挂载时 `selection is None`，聚焦重渲染后才等于映射结果。"""
    starts = _row_start_offsets()
    with _rendered() as h:
        _tap_row(h, 1, _text_x(h, 0.0), 0.0)
        assert _edit_fields(h)[0].selection is None, "挂载当次不应下发 selection"
        _settle_edit_focus(h)
        sel = _edit_fields(h)[0].selection
    assert sel is not None, "聚焦后仍未下发光标（缺陷未修复）"
    assert int(sel.base_offset) == starts[1], f"应落第 2 行行首 {starts[1]}，实得 {sel}"


def test_stale_tap_position_is_not_reused_by_another_row():
    """快照只对**同一行**生效：行号不符时退化为"只进编辑态"，绝不猜位置。

    这样即使某次 `on_tap_down`（例如按下后转为拖动、tap 被取消）留下的快照过期，
    也不会被后续另一行的 `on_click` 误用成"光标跳到别处"。
    """
    with _rendered() as h:
        rows = _row_click_containers(h)
        # 先在第 3 行留下一个快照（模拟"按下后拖动、tap 被取消"）
        h.interact(rows[2].on_tap_down,
                   types.SimpleNamespace(local_position=ft.Offset(40.0, 1.0)))
        # 随后第 1 行的 on_click 到来（没有自己的 tap_down）→ 不得复用第 3 行的位置
        h.interact(rows[0].on_click, types.SimpleNamespace(name="click"))
        assert _edit_fields(h), "无可用坐标也应能进入编辑态"
        assert _edit_fields(h)[0].selection is None, "过期快照被误用为光标位置"



# ==================== 8. 桌面编辑器交互强化 ====================
#
# 本节锁三件"只有真机能问出答案"的事（都先有探针实测，再写成测试）：
#
# a. **行号不参与选区**：行号是 `ft.Text`，外层 `SelectionArea` 会把子树里所有
#    `RenderParagraph` 纳入选区，`selectable=False` 并不能退出选区（项目里正文/公式
#    早就在用 `selectable=False`，它们照样能被拖选）。真机探针把 6 种渲染方式并列
#    放进同一个 SelectionArea 做真实拖选、再读 `on_change` 的纯文本，只有
#    `selectable=True` 系列与 canvas 文本不出现在选区文本里。
#
# b. **Esc 退出编辑态**：原生多行 `TextField` 不吞非编辑类按键（Tab 能被组件内嵌的
#    `KeyboardListener` 收到即为证），Esc 因此可以在组件内处理，不必新增全局动作，
#    也不必把 `is_editing` 暴露给外部。
#
# c. **外部进入请求**（方向键从代码块外进入）：`enter_seq` 是"只增序号"，组件按
#    "变了才消费"判定，消费后无需回写清理，也不会被父层无关的重渲染重复触发。


def _gutter_texts(h: RenderHarness) -> list[ft.Text]:
    """行号列文本控件（纯数字内容的 Text，按渲染顺序）。"""
    return [
        n
        for n in h.find(lambda n: isinstance(n, ft.Text))
        if isinstance(n.value, str) and n.value.isdigit()
    ]


def test_gutter_numbers_opt_out_of_outer_selection_area():
    """行号必须 `selectable=True`，否则跨行拖选会连带把行号复制走。

    锁的是"唯一开关"本身：一旦有人把行号改回普通 `ft.Text`（或改成
    `selectable=False` 这种看着像"不可选"、实际仍会被选区带走的写法），
    跨行复制代码就会重新混入 1/2/3。
    """
    with _rendered() as h:
        nums = _gutter_texts(h)
    assert nums, "未找到行号文本"
    for t in nums:
        assert t.selectable is True, (
            f"行号 {t.value!r} 未启用 selectable —— 外层 SelectionArea 会把它一起选走"
        )
        assert t.enable_interactive_selection is False, (
            f"行号 {t.value!r} 仍允许交互选择（应只「摘出去」，不该自己产生选区）"
        )


def test_gutter_column_has_separator_border():
    """行号列与代码之间有一条竖分隔线（装订线）。"""
    with _rendered() as h:
        borders = [
            n.border
            for n in h.find(lambda n: isinstance(n, ft.Container))
            if getattr(n, "border", None) is not None
        ]
    assert any(getattr(b, "right", None) is not None for b in borders), (
        "未找到行号列的右分隔线"
    )


def test_escape_key_exits_edit_mode():
    """编辑态按 Esc → 回到高亮浏览态，并转发 on_code_blur（撤销会话收束）。"""
    blur_rec = _Recorder()
    with _rendered(blur=blur_rec) as h:
        _enter_edit(h)
        assert _edit_fields(h), "前置条件：应已进入编辑态"
        _press(h, _edit_listener(h), ft.KeyboardKey.ESCAPE)
        assert not _edit_fields(h), "Esc 未退出编辑态"
        assert _code_text(h) is not None, "Esc 后应回到高亮浏览态"
    assert blur_rec.calls == [(0,)], f"Esc 退出应转发 on_code_blur，实得 {blur_rec.calls}"


def test_escape_key_does_not_touch_document():
    """Esc 只切状态、不改文档（不得顺带触发 on_change_code）。"""
    change_rec = _Recorder()
    with _rendered(change=change_rec) as h:
        _enter_edit(h)
        _press(h, _edit_listener(h), ft.KeyboardKey.ESCAPE)
    assert change_rec.calls == [], f"Esc 不应改写文档，实得 {change_rec.calls}"


def test_enter_request_enters_edit_mode():
    """外部进入请求（方向键跨界）→ 组件切到编辑态。"""
    with _rendered(enter_seq=1, enter_off=0) as h:
        assert _edit_fields(h), "enter_seq 请求未进入编辑态"


def test_enter_request_without_seq_does_not_enter_edit():
    """`enter_seq=0`（无请求）绝不进编辑态——否则文档一渲染代码块就自己被打开。"""
    with _rendered(enter_seq=0, enter_off=0) as h:
        assert not _edit_fields(h), "无请求却进入了编辑态"


def test_enter_request_places_caret_at_requested_offset():
    """请求携带的初始偏移经"聚焦后补发"落到编辑框（↓=0、↑=len(code)）。"""
    with _rendered(enter_seq=1, enter_off=5) as h:
        assert _edit_fields(h), "前置条件：应已进入编辑态"
        _settle_edit_focus(h)
        sel = _edit_fields(h)[0].selection
    assert sel is not None, "进入编辑态后未下发光标"
    assert int(sel.base_offset) == 5, f"光标应落 5，实得 {sel.base_offset}"


def test_enter_request_reports_consumption_to_owner():
    """兑现请求后必须回报请求方一次（父层据此作废那条一次性待办）。

    这是"请求只被消费一次"的真正机制：effect 只在 `enter_seq` 变化时重跑，所以
    "同序号重渲染"根本不会二次消费——**会重复消费的是重建后重新挂载**，而组件
    重建时自己的任何标记都一并重生，只有持有请求的父层能拦住它。因此组件唯一的
    责任就是"兑现即回报"。
    """
    consumed = _Recorder()
    with _rendered(enter_seq=1, enter_off=0, consumed=consumed) as h:
        assert _edit_fields(h), "前置条件：应已进入编辑态"
    assert consumed.calls == [(0,)], f"兑现后应回报一次 (行号)，实得 {consumed.calls}"


def test_enter_request_without_seq_reports_nothing():
    """无请求（enter_seq=0）→ 不得回报，否则父层会白白清掉别人的待办。"""
    consumed = _Recorder()
    with _rendered(enter_seq=0, enter_off=0, consumed=consumed):
        pass
    assert consumed.calls == [], f"无请求却回报了 {consumed.calls}"


def test_rebuilt_row_without_pending_request_stays_in_browse_mode():
    """**幽灵进入态**回归测试：请求被父层作废后，本行被重建不得再进编辑态。

    缺陷路径（真机可达）：编辑器按 `window` 只物化视口附近的行 → 请求若不作废，
    目标行永久带非 0 序号 → 该行滚出窗口被卸载、再滚回来重建时，挂载期 effect 会
    拿同一个旧序号再消费一次，代码块自己跳进编辑态并抢走焦点。

    这里分两步复刻：① 请求被兑现并回报（父层于是把状态清成 None）；
    ② 该行组件**重新挂载**（新的 state/ref，等价于滚回窗口重建），此时父层下发
    `enter_seq=0` → 必须停在浏览态。
    """
    consumed = _Recorder()
    with _rendered(enter_seq=1, enter_off=0, consumed=consumed) as h:
        assert _edit_fields(h), "前置条件：应已进入编辑态"
        assert consumed.calls, "前置条件：应已回报兑现"
        _press(h, _edit_listener(h), ft.KeyboardKey.ESCAPE)

    # ② 重建（等价于滚回渲染窗口）：父层已作废请求 → 下发 0
    with _rendered(enter_seq=0, enter_off=None) as h2:
        assert not _edit_fields(h2), "重建后自己跳进了编辑态（幽灵进入）"


def test_enter_request_is_not_reconsumed_by_unrelated_rerenders():
    """请求已兑现后，与本请求无关的重渲染（折叠 → 展开）不得再拽进编辑态。

    注意这条**不足以**证明"只消费一次"——它成立是因为 effect 的依赖（`enter_seq`）
    没变就不会重跑，而不是因为组件做了去重。真正守护"只消费一次"的机制见
    `test_enter_request_reports_consumption_to_owner` 与
    `test_rebuilt_row_without_pending_request_stays_in_browse_mode`。保留它是因为
    它锁住的是**用户可见行为**：Esc 退出后再点折叠/展开，不该被弹回编辑态。
    """
    with _rendered(enter_seq=1, enter_off=0) as h:
        assert _edit_fields(h), "前置条件：应已进入编辑态"
        _press(h, _edit_listener(h), ft.KeyboardKey.ESCAPE)
        assert not _edit_fields(h), "前置条件：Esc 应已退出编辑态"
        # 两次与请求无关的重渲染（折叠 → 展开）：序号未变 → 不得重新进入
        h.interact(
            next(n for n in _header_icon_btns(h) if n.tooltip == "折叠").on_click, None
        )
        h.interact(
            next(n for n in _header_icon_btns(h) if n.tooltip == "展开").on_click, None
        )
        assert not _edit_fields(h), "无关重渲染把用户重新拽进了编辑态"


def test_gutter_highlights_caret_line_in_edit_mode():
    """编辑态里光标所在逻辑行的行号提亮成强调色，其余行号保持暗色。"""
    light = get_colors(ft.ThemeMode.LIGHT)
    target = 2
    with _rendered() as h:
        field = _enter_edit(h)
        off = _row_start_offsets()[target]
        _caret(h, field, off, off)
        nums = _gutter_texts(h)
        assert len(nums) == len(LOGICAL_LINES)
        assert nums[target].color == light.link, "光标所在行号未提亮"
        others = [n for i, n in enumerate(nums) if i != target]
        assert all(n.color != light.link for n in others), "非当前行的行号不该提亮"


def test_gutter_highlight_absent_in_browse_mode():
    """浏览态没有"当前行"概念，所有行号都是暗色。"""
    light = get_colors(ft.ThemeMode.LIGHT)
    with _rendered() as h:
        nums = _gutter_texts(h)
    assert all(n.color != light.link for n in nums), "浏览态不应有提亮的行号"


# ==================== 9. 编辑框文本"谁写的"（回灌缺陷） ====================
#
# 真机缺陷：**在代码块里连打回车，光标会异常跳到代码块末端**（用户报告）。
# 真机探针复现（连打 6 次回车、光标在正文中段）：前 3 个回车落在光标处，第 4 个落到
# 代码块末尾，之后输入的字符也跟着落在末尾 —— 那几次回车同时丢失。
#
# 机制有三层，缺一层就写不对（详见 views/code_block.py 模块 docstring「第四个约束」）：
#   1. flet 的补丁是**差分**出来的：本次渲染的控件对象 vs 上一次渲染的控件对象。
#   2. 客户端上报的 `UPDATE_CONTROL_PROPS` 会被 `Session.apply_patch` →
#      `patch_dataclass` **直接写回上一次渲染的那个控件对象**（绕过 frozen 检查，其
#      docstring 原话是 applying patches that originate "from Dart"）。于是"上一次
#      渲染的编辑框"里躺着的是**客户端手里的文本**，可能比文档还新。
#   3. 重渲染时把文档文本当 `value` 发下去 = 命令客户端改成这样；慢速输入时它恰好
#      等于客户端手里的文本（差分不出补丁，看不出来），连打回车时文档落后于客户端，
#      这一下就把客户端抢跑的内容覆盖回去、光标甩到末尾。
#
# 规则（`_build_edit_body` 的 `field_value`）：文档文本 == 我们最后确知客户端手里有的
# 文本（`client_text_ref`）⇒ 这段是客户端自己敲的 ⇒ **沿用上一次渲染那个编辑框对象的
# `value`**（差分结果为空，客户端不受打扰）；不等 ⇒ 文档被我方改写（Tab 缩进 / 撤销 /
# 外部改写）⇒ 下发文档文本。
# 本节锁两个方向，缺一不可：`value` 既不能回灌（A/C），也不能永远冻住（B/D）。


def _value_pushes(h: RenderHarness) -> list[str]:
    """上一次排空调度以来，**下发到客户端的 `value` 文本**（协议层，非渲染参数）。

    补丁条目形如 `[Operation, <路径节点号>, "<属性>", <值>]`——路径被编码进共享路径表
    （`ObjectPatch.to_message` 的 `encode_path`），故第二个元素不是控件 id。这里只要
    把 `属性 == "value"` 且值为 str 的条目挑出来：编辑框被回灌时，文档文本正是以这种
    形式发出去的。

    为什么必须看协议层：组件内部能看到的只是"我这轮打算传什么"，而**属性相同就不产生
    补丁**——真正打扰客户端的是补丁，不是参数。只断言参数会漏掉本缺陷。
    """
    out: list[str] = []
    for message in h.session.sent:
        body = getattr(message, "body", None)
        stack = list(getattr(body, "patch", None) or [])
        while stack:
            item = stack.pop()
            if isinstance(item, (list, tuple)):
                if (
                    len(item) == 4
                    and isinstance(item[1], int)
                    and isinstance(item[2], str)
                ):
                    if item[2] == "value" and isinstance(item[3], str):
                        out.append(item[3])
                    continue
                stack.extend(item)
            elif isinstance(item, dict):
                stack.extend(item.values())
    return out


def _client_wrote_back(h: RenderHarness, text: str) -> None:
    """复现"客户端上报的文本落到上一次渲染的编辑框对象上"。

    真机上这一步由 `Session.apply_patch` → `patch_dataclass` 完成，且**绕过 frozen 检查**
    （Dart 来的补丁不需要 dirty-tracking）。夹具没有前端，故直接用 flet 自己的
    `patch_dataclass` 调一遍——而不是手工改属性，免得测试模拟的行为与框架不一致。
    """
    field = _edit_fields(h)[0]
    patch_dataclass(field, {"value": text})


def _doc_editor(line) -> Callable[[int, str], None]:
    """返回一个"像 `_fence.on_change_code` 那样把文本写回文档"的回调。

    必须写进**被渲染的那个 Line**（`on_line` 交出来的），因此用闭包持有。
    """

    def _write(_li: int, value: str) -> None:
        line.segments[0].text = value
        line.segments[0].raw = value

    return _write


def _edit_doc(h: RenderHarness) -> str:
    """当前编辑框所在的代码文本（以编辑框自己的 value 为准，即客户端手里那份）。"""
    fields = _edit_fields(h)
    assert fields, "未进入编辑态"
    return fields[0].value


def test_client_typed_text_is_not_echoed_back():
    """客户端自己敲的文本不得回灌到编辑框（回灌会把光标甩到代码块末尾）。

    复现真机链路的关键一步：客户端上报的文本会落到**上一次渲染的那个编辑框对象**上
    （真机由 `Session.apply_patch` → `patch_dataclass` 完成，夹具用 flet 同一个函数
    复现，见 `_client_wrote_back`）。此后任何一次**与文本无关**的重渲染都不得把文档
    文本推给客户端——此刻文档正落后于客户端，一推就把它抢跑输入的内容覆盖回去。
    真机上连打回车正是这条路径：光标跨逻辑行 → 行号高亮更新 → 重渲染。
    """
    holder: list = []
    with _rendered(change=lambda li, v: _doc_editor(holder[0])(li, v), on_line=holder.append) as h:
        field = _enter_edit(h)
        v0 = field.value
        ahead = v0 + "\n\n"  # 客户端本地连打两个回车（还没写回文档）
        _client_wrote_back(h, ahead)

        del h.session.sent[:]  # 从这里开始只看协议层
        # **两次**跨逻辑行的重渲染（真机上连打回车就是一串这样的重渲染）。要两次是因为
        # "本轮冻结、下一轮却把过期文档推回去"这类漂移只在第二次才显形。
        _caret(h, _edit_fields(h)[0], v0.index("\n") + 1, v0.index("\n") + 1)
        _caret(h, _edit_fields(h)[0], 0, 0)

        pushes = _value_pushes(h)
        assert v0 not in pushes, (
            "文档文本被回灌给了客户端 —— 真机上这一下会把客户端已经输入的内容覆盖回去、"
            f"光标甩到代码块末尾（本次下发过 {pushes!r}）"
        )


def test_client_ahead_of_document_keeps_its_own_text():
    """客户端跑在文档前面时，编辑框被喂的是**客户端手里那份**，而不是文档文本。

    上一个用例锁"不许推"，这里锁"喂什么"：都推不出去的前提下，若把 `value` 传成别的
    东西（例如 None），差分照样会生成补丁、把客户端刚敲的字符抹掉——防回灌必须落在
    "沿用客户端手里的文本"上，而不是"随便冻一个值"。
    """
    holder: list = []
    with _rendered(change=lambda li, v: _doc_editor(holder[0])(li, v), on_line=holder.append) as h:
        field = _enter_edit(h)
        v0 = field.value
        ahead = v0 + "\n\n"
        _client_wrote_back(h, ahead)

        _caret(h, _edit_fields(h)[0], v0.index("\n") + 1, v0.index("\n") + 1)

        assert _edit_doc(h) == ahead, (
            "重渲染后编辑框拿到的不是客户端手里的文本，客户端刚敲的回车会被覆盖"
            f"（实得 {_edit_doc(h)!r}，应为 {ahead!r}）"
        )
        assert _edit_fields(h)[0].selection is None, (
            "顺带下发了 selection：光标会被显式挪走（本缺陷里表现为跳到末尾）"
        )


def test_push_updates_the_known_client_text():
    """我方下发新文本后，"已知客户端文本"必须跟着更新——否则下一轮会把上一版推回去。

    场景（真机上很常见）：Tab 缩进（我方下发）→ 客户端接着往下敲（本地文本又往前跑了，
    回报还在路上）→ 又一次无关重渲染。
    判据里的"已知文本"若停在缩进前那一版，这一轮就会觉得"文档 != 已知文本"、把缩进后
    那一版重新推给客户端，客户端刚敲的字符被覆盖——和原始缺陷同一个后果。
    """
    holder: list = []
    with _rendered(change=lambda li, v: _doc_editor(holder[0])(li, v), on_line=holder.append) as h:
        _enter_edit(h)
        _caret(h, _edit_fields(h)[0], 0, 0)
        _press(h, _edit_listener(h), ft.KeyboardKey.TAB)
        indented = holder[0].segments[0].text
        assert _edit_doc(h) == indented, "前置条件：缩进后应已下发给客户端"

        # 客户端在缩进后的文本上继续敲字（尚未回报）
        typed_on = indented + "  # note"
        _client_wrote_back(h, typed_on)

        del h.session.sent[:]
        _caret(h, _edit_fields(h)[0], indented.index("\n") + 1, indented.index("\n") + 1)
        _caret(h, _edit_fields(h)[0], 0, 0)

        assert _edit_doc(h) == typed_on, (
            "重渲染后编辑框拿到的不是客户端手里的文本（它刚敲的字会被覆盖）"
            f"（实得 {_edit_doc(h)!r}）"
        )
        assert indented not in _value_pushes(h), (
            f"把上一版文本又推给了客户端（下发过 {_value_pushes(h)!r}）"
        )


def test_app_rewritten_text_is_echoed_to_client():
    """我方改写的文本必须下发（否则客户端手里的旧文本会与文档脱节）。

    冻结 `value` 属性只是"防回灌"，不能变成"永不更新"：Tab 缩进、撤销、外部改写都要
    把新文本送到客户端——否则编辑框里（不可见地）还是缩进前的文本，后续光标的偏移
    与文档对不上。
    """
    holder: list = []
    with _rendered(change=lambda li, v: _doc_editor(holder[0])(li, v), on_line=holder.append) as h:
        _enter_edit(h)
        _caret(h, _edit_fields(h)[0], 0, 0)
        before = _edit_doc(h)
        del h.session.sent[:]
        # Tab 缩进：改写由组件发起（我方），必须下发到客户端
        _press(h, _edit_listener(h), ft.KeyboardKey.TAB)
        after = holder[0].segments[0].text
        assert after != before, "前置条件：Tab 应改写文档文本"
        assert after in _value_pushes(h), (
            "我方改写后没把新文本发给客户端（协议层没有对应补丁）：客户端手里的旧文本会"
            f"与文档脱节（下发过 {_value_pushes(h)!r}，应含 {after!r}）"
        )
        assert _edit_doc(h) == after, (
            f"我方改写后编辑框仍是 {_edit_doc(h)!r}（文档已是 {after!r}）"
        )
        # 顺带守住"光标随改写一起下发"（否则缩进后光标会落回 Flutter 默认的文末）
        assert _edit_fields(h)[0].selection is not None, "缩进后未下发光标位置"


def test_document_changed_elsewhere_is_echoed_to_client():
    """文档被"别人"改写（撤销 / 外部修改）时也要下发。

    判据是"文档文本 != 客户端回报的文本"，因此这里不需要谁显式打标记：直接把文本改掉
    再制造一次重渲染，编辑框就该跟上。
    """
    holder: list = []
    with _rendered(on_line=holder.append) as h:
        _enter_edit(h)
        v0 = _edit_doc(h)
        holder[0].segments[0].text = v0 + "\nUNDO"  # 模拟撤销/外部改写
        _caret(h, _edit_fields(h)[0], 0, 0)  # 触发一次重渲染
        assert _edit_doc(h) == v0 + "\nUNDO", (
            "文档被外部改写后未下发给编辑框，客户端会拿着过期文本继续编辑"
        )
        assert _edit_fields(h)[0].selection is None, (
            "外部改写只该更新文本，不该动光标（光标由客户端自己维护）"
        )


def test_reentering_edit_starts_from_current_document_text():
    """再次进入编辑态必须从"当前文档文本"起步（上一会话的文本基线不得残留）。

    场景：会话里敲了字 → 折叠（折叠是直接退出编辑态，不走失焦钩子）→ 展开 → 再点进来。
    若进入时不复位下发基线，判据会认为"文档 == 客户端手里那份"而**跳过首次下发**，
    新挂载的编辑框就拿着上一会话的旧文本 —— 可见字符来自高亮层（看着没问题），
    但光标的偏移全落在一份不存在的文本上。
    """
    holder: list = []
    with _rendered(
        change=lambda li, v: _doc_editor(holder[0])(li, v), on_line=holder.append
    ) as h:
        field = _enter_edit(h)
        typed = field.value + "\nNEW"
        h.interact(
            field.on_change,
            types.SimpleNamespace(control=types.SimpleNamespace(value=typed)),
        )
        assert holder[0].segments[0].text == typed, "前置条件：写回后文档应等于客户端文本"

        # 折叠（直接退出编辑态，不经过 on_blur）→ 展开
        h.interact(
            next(n for n in _header_icon_btns(h) if n.tooltip == "折叠").on_click, None
        )
        h.interact(
            next(n for n in _header_icon_btns(h) if n.tooltip == "展开").on_click, None
        )
        assert not _edit_fields(h), "前置条件：折叠后不应有编辑框"

        again = _enter_edit(h)
        assert again.value == typed, (
            "重新进入编辑态时编辑框拿到的是上一会话的旧文本 "
            f"（实得 {again.value!r}，应为 {typed!r}）"
        )


# ---------------------------------------------------------------------------
# 10. 字体：完全采用 cs-ui 的字体配置（族名 + 回退链）
# ---------------------------------------------------------------------------


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def test_code_block_uses_cs_ui_font_config_everywhere():
    """代码块里每一处显式字体声明都采用 cs-ui 的族名 + 平台回退链。

    - 代码正文 / 行号 / 编辑框：等宽族 FONT_MONO + FONT_MONO_FALLBACK（JetBrains
      Mono 无 CJK 字形，中文按 cs-ui 等宽回退链优先落到随包普惠体 Regular / Bold，
      系统字体仍兜底）；
    - 顶部行工具栏与折叠摘要中的中文界面文案：正文族 FONT_MAIN + FONT_MAIN_FALLBACK
      （不能用等宽族退回系统字体，会与整页普惠体不一致）。
    """
    import ui

    body = ui.BODY_FAMILY
    bold = ui.family_for_weight(ui.FontWeight.BOLD)
    mono = ui.monospace_family()
    body_fb = ui.body_font_fallback()
    mono_fb = ui.monospace_font_fallback()
    assert mono_fb[:2] == [body, bold], (
        f"等宽回退链应优先随包普惠体 Regular/Bold：{mono_fb}"
    )
    assert ui.monospace_font_fallback(ui.FontWeight.BOLD)[:2] == [bold, body], (
        "加粗等宽文本的中文回退应先落随包 Bold"
    )
    assert blk._span_style("#000000", 14).font_family_fallback[:2] == [body, bold], (
        "常规代码片段的中文回退应先落随包普惠体 Regular"
    )
    assert blk._span_style(
        "#000000", 14, weight=ui.FontWeight.BOLD
    ).font_family_fallback[:2] == [bold, body], (
        "加粗代码片段的中文回退应先落随包普惠体 Bold"
    )
    expected_fb = {body: body_fb, bold: body_fb, mono: mono_fb}
    body_side = {body, bold}

    def _check_style(st, label: str) -> int:
        family = getattr(st, "font_family", None)
        if not family:
            return 0
        assert family in expected_fb, f"{label} 用了非 cs-ui 字体族：{family}"
        assert st.font_family_fallback == expected_fb[family], (
            f"{label} 缺 cs-ui 回退链：{st.font_family_fallback}"
        )
        return 1

    def _check_tree(tree, *, expect_cjk_body: bool = True) -> int:
        checked = 0
        for node in walk(tree):
            if isinstance(node, ft.Text):
                for span in node.spans or ():
                    st = getattr(span, "style", None)
                    checked += _check_style(st, f"高亮片段 {span.text!r}")
                checked += _check_style(node.style, "代码行样式")
                if getattr(node, "font_family", None):
                    checked += _check_style(node, f"文本 {node.value!r}")
                    if isinstance(node.value, str) and _has_cjk(node.value):
                        assert expect_cjk_body and node.font_family in body_side, (
                            f"中文界面文本 {node.value!r} 未用 cs-ui 正文族："
                            f"{node.font_family}"
                        )
            elif isinstance(node, ft.TextField):
                checked += _check_style(node.text_style, "代码编辑框")
        return checked

    with _rendered() as h:
        checked = _check_tree(h.render_tree(), expect_cjk_body=True)
        assert checked >= 20, f"只检查到 {checked} 处字体声明"
        ref = _code_text(h).spans[0].style
        assert ref.font_family == mono and ref.font_family_fallback == mono_fb

        header = _header(h)
        line_count_text = next(
            n
            for n in _subtree(header)
            if isinstance(n, ft.Text) and str(n.value or "").endswith("行")
        )
        assert line_count_text.font_family in body_side
        assert line_count_text.font_family_fallback == body_fb

        field = _enter_edit(h)
        assert field.text_style.font_family == mono
        assert field.text_style.font_family_fallback == mono_fb

        h.interact(
            next(n for n in _header_icon_btns(h) if n.tooltip == "折叠").on_click, None
        )
        collapsed_tree = h.render_tree()
        checked += _check_tree(collapsed_tree, expect_cjk_body=True)
        preview_texts = [
            n
            for n in walk(collapsed_tree)
            if isinstance(n, ft.Text) and n.value == "import os"
        ]
        assert preview_texts, "折叠后未找到首行预览文本"
        assert preview_texts[0].font_family == mono
        assert preview_texts[0].font_family_fallback == mono_fb

    with _rendered(raw="```python\n# 中文注释\nprint('你好')\n```") as h:
        h.interact(
            next(n for n in _header_icon_btns(h) if n.tooltip == "折叠").on_click, None
        )
        tree = h.render_tree()
        _check_tree(tree, expect_cjk_body=True)
        preview = next(
            n
            for n in walk(tree)
            if isinstance(n, ft.Text)
            and str(n.value or "").startswith("# 中文注释")
        )
        assert preview.font_family in body_side, (
            f"中文折叠摘要用了等宽族：{preview.font_family}"
        )
        assert preview.font_family_fallback == body_fb
