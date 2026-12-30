"""编辑器根组件:Stack 双层叠加光标级实时渲染(Typora 式 WYSIWYG)。

包结构(EditorContext + 工厂模式):
- __init__.py(本文件):MarkdownEditor 组件入口
  hooks → state/ref 镜像 → 派生设置 → ctx 构造 → 工厂调用 → 装配槽填充
  → 稳定回调包装器 → use_effect → EditorActions → TOC → 行控件列表 → 渲染树
- _context.py:EditorContext dataclass(双区:稳定区 + 快照区)
- _helpers.py:模块级辅助函数与常量
- _history.py / _cursor.py / _navigation.py / _scroll.py / _outward.py /
  _indent.py / _blocks.py / _inline_format.py / _clipboard.py / _fence.py /
  _raw_mode.py / _focus.py / _key.py:工厂模块(build_xxx(ctx) -> dict)
- _actions.py:EditorActions 装配
- _render.py:行视图列表构造

状态分层:
- document:observable Document(行列表 + 文件元信息)
- cursor_li / cursor_off:光标位置(激活行号 + 行级 raw 偏移)
- nav_seq:仅撤销/重做/光标移动等强制重建场景递增(同行输入不递增,保 IME 组合态)

硬约束(来自重构架构说明书 / core/actions.py docstring):
- cursor_ref 必须是 ft.use_ref(非 state),避免重渲染打断 IME
- 透明 cursor TextField 不设 value 属性;value 清空随 nav_seq 重建自然完成
- nav_seq 仅在撤销/重做/光标移动时递增(同行输入不递增以保 IME 组合态)
- cursor_li=None 表浏览态;cursor_off 为行级 raw 偏移 0..len(line.raw)
- 所有 use_* hook 必须在组件函数体顶层顺序调用(Flet 声明式约束)
- IME 热路径必须用 reparse_line_atomic(仅 1 次 observable 通知)
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

import ui

import cs_text_editor.parser as parser
from cs_text_editor.callout import collapse_view
from cs_text_editor.core.cursor import CursorState
from cs_text_editor.core.history import EditHistory
from cs_text_editor.knowledge.completion import detect_completion, filter_choices
from cs_text_editor.models.document import BlockType, Document, SegType
from cs_text_editor.parser.block import apply_callout_context
from cs_text_editor.services.knowledge_service import get_knowledge_service, resolve_vault_root
from cs_text_editor.styles import _current_colors
from cs_text_editor.utils.date_syntax import (
    date_highlight_from_settings,
    set_active_date_highlight,
)
from cs_text_editor.utils.line_index import LineIndex
from cs_text_editor.utils.paragraph_spacing import paragraph_spacing_from_settings
from cs_text_editor.views import _align_div
from cs_text_editor.views._row_cache import RowCache
from cs_text_editor.views.completion_popup import CompletionPopup
from cs_text_editor.views.editor._actions import build_actions
from cs_text_editor.views.editor._blocks import build_blocks
from cs_text_editor.views.editor._callout import build_callout
from cs_text_editor.views.editor._clipboard import build_clipboard
from cs_text_editor.views.editor._completion import (
    CompletionState,
    build_completion,
    completion_popup_props,
    live_cursor_offset,
)
from cs_text_editor.views.editor._context import EditorContext
from cs_text_editor.views.editor._cursor import build_cursor
from cs_text_editor.views.editor._fence import build_fence
from cs_text_editor.views.editor._focus import build_focus
from cs_text_editor.views.editor._format import build_format
from cs_text_editor.views.editor._helpers import _make_stable_cb, _noop
from cs_text_editor.views.editor._history import build_history
from cs_text_editor.views.editor._image import build_image
from cs_text_editor.views.editor._indent import build_indent
from cs_text_editor.views.editor._inline_format import build_inline_format
from cs_text_editor.views.editor._key import build_key
from cs_text_editor.views.editor._multi_cursor import build_multi_cursor
from cs_text_editor.views.editor._navigation import build_navigation
from cs_text_editor.views.editor._outward import build_outward
from cs_text_editor.views.editor._raw_mode import build_raw_mode
from cs_text_editor.views.editor._render import (
    build_line_controls,
    line_padding,
    window_extent,
)
from cs_text_editor.views.editor._replace import build_replace
from cs_text_editor.views.editor._scroll import build_scroll
from cs_text_editor.views.editor._selection_toolbar import (
    build_selection_toolbar,
    selection_toolbar_props,
)
from cs_text_editor.views.raw_editor import RawEditor
from cs_text_editor.views.selection_toolbar import SelectionToolbar, toolbar_width
from cs_text_editor.views.tool_area import ToolArea

log = logging.getLogger(__name__)

# 大文件阈值:超过此行数自动切换到源码模式(RawEditor),避免 build_line_controls
# 为每行构造 LineView 控件对象(含光标层/格式段/围栏岛屿等十几个子控件)导致
# 渲染阶段卡死。RawEditor 使用单个原生 TextField,处理大文本高效。
#
# 注意:该阈值与「行视图窗口化」（下方 _WINDOW_* 常量）是两道独立防线,
# 不要因为窗口化上线就把阈值调大——本模块每次重渲染都会重新调用
# build_line_controls(受 @ft.memo 保护,行体不重跑,但控件对象仍会重建),
# 阈值抬高会让「每击键重建 N 个 LineView 对象」的开销线性增长。
_LARGE_DOC_LINES = 3000

# 纯文本文档（.py/.txt/…，整篇一个代码块）的行数上限：超过则直接进源码模式。
# 与 _LARGE_DOC_LINES 是同一类保护，但阈值更低——Markdown 大文件有行视图窗口化
# 兜底，而代码块内部没有窗口化（它自己就是"一行"），每多一行就多一组
# 「行号单元格 + 高亮行」控件。实测（`.workbuddy/probe/perf_code_doc.py`，
# 只量 Python 侧控件构造）：500 行 ≈ 0.4s、1500 行 ≈ 1.2s、3000 行 ≈ 2.6s。
# 取 1500 行 ≈ 1.2s 的"一次性打开成本"，再高的文件请用源码模式（可以立刻编辑）。
_PLAIN_SOURCE_MAX_LINES = 1500

# ---------- 行视图窗口化（大文件首屏优化）----------
# 背景：flet 的 ListView.build_controls_on_demand 只让 Flutter 客户端懒建
# widget，Python 侧 controls 里的控件对象仍是全量构造的。实测 3 千行文档构造
# 控件树约 2.4s，其中 95% 花在 flet 内部 _configure_dataclass（每个新增控件
# 都要遍历它的 dataclass 字段子树）。所以「打开大文件慢」的根因是**控件个数**，
# 只能靠不构造视口外的行来解决。
#
# 做法：只构造 [0, hi) 内的行，未构建区域的高度交给 **ListView 的 padding**
# （一个常量，不产生任何列表项；高度取自与滚动定位同一份行偏移前缀和，故
# 「窗口行真实总高 + 留白 == 文档总高」恒成立，滚动条长度与跳转落点不变）；
# 随着滚动 / 跳转按块外扩 hi。窗口上界单调不减 → 视口上方永远是真实行，
# 不会因估算误差而跳动。
#
# 「必须用 padding、不能用占位控件」是硬约束：ListView.build_controls_on_demand
# 下 Flutter 的 maxScrollExtent 由「已布局项平均高 × 项数」外推（只认真正布局过的
# 项），占位控件是列表项、落在布局窗口之外就永远不被计入 —— 实测 1555 行文档
# max 只有 4793（真值 ≈50000），文档后 90% 滚不到；而 padding 是常量，Flutter
# 无需布局即知高度、直接计入总高。padding 还让项数 = 窗口行数（而非总行数），
# 即编辑期 flet 控件树 diff 的成本与文档总行数解耦（实测 1555 行文档：项数
# 1555 → 160，单次重渲染 39.6ms → 4.5ms）。
# 详见 views/editor/_render.py 模块 docstring 与 tests/test_large_doc_open.py。
#
# 首屏行数取「常见窗口够用」的小值（64 行 ≈ 1900px 内容高，默认字号下覆盖
# 1080p / 1440p 最大化窗口还有余）；视口比它更高（4K / 小字号）时由
# `_scroll._on_content_resize` 拿到视口高度后把窗口补到覆盖视口（只增不减）。
# 为什么不沿用固定的 160 行：切标签 / 打开文件都要**重新挂载**一个编辑器，
# 挂载成本 ∝ 首屏构造的控件数（160 行 ≈ 1500 个控件，flet 差分 + 构造实测
# 占切换耗时的一半以上）。按需给窗口后，常见窗口的首屏与切换成本都跟着降。
_WINDOW_ACTIVATE = 200  # 行数超过此值才启用窗口化（小文档全量构造）
_WINDOW_INITIAL = 64  # 首屏构造行数（约 2 屏；更高的视口由 on_content_resize 补窗）
_WINDOW_MARGIN = 24  # 视口外上下各预留的行数（滚动时提前物化）
_WINDOW_CHUNK = 64  # 每次外扩的最少行数（迟滞：避免逐行跨越边界时频繁重渲染）
# 工具栏与正文之间的呼吸位（flet Column 的默认 spacing 就是 10，此处显式化：
# 它必须是**可关闭**的，见 root_spacing 的说明）
_TOOLBAR_GAP = 10


def root_spacing(show_toolbar: bool) -> int:
    """编辑区根 Column 的 spacing：工具栏可见时留一档呼吸位，隐藏时必须为 0。

    这一档间距是给"工具栏 → 正文"两个**不同层**的控件分段的（工具栏自己有底边框
    与内边距，再加 10px 才不会让正文顶在分割线上）。

    工具栏隐藏时 ToolArea 只返回一个零高度容器，但**零高度子项照样占一个间距槽**：
    Column 会在"空子项"与正文之间照样画那段 spacing，于是编辑区顶部凭空多出 10px。
    实测（真机 2240×1260，DPR 1.75）那条缝正好 17 物理 px ≈ 10 逻辑 px，颜色是
    页面底色 #FAFBFC —— 源码视图里就成了"代码块与框架之间的一条缝"，与"代码区
    就是视口"直接冲突。所以间距必须跟着工具栏一起开关，不能无条件保留。
    """
    return _TOOLBAR_GAP if show_toolbar else 0


def page_padding(settings: dict, zoom: float, *, is_plain: bool) -> tuple[int, int]:
    """内容区的页面级留白：返回 (左右, 上下) 两个整数逻辑像素。

    Markdown 文档按设置给（默认左右 36 / 上下 24，随 zoom 缩放）——那是"居中的
    一份文档"的阅读栏宽。

    纯文本文档（`.py`/`.txt`/…，整篇一个代码块）= 源码视图，两圈留白一律归零：
    代码区**就是**编辑器的视口本身，这里的留白不再是排版，而是代码与窗口之间的
    一圈空隙（桌面上打开 .py 期待的是 VSCode 那样铺满，而不是一张居中的卡片）。

    抽成纯函数是为了能直接测这条策略：归零后四个使用点（ListView 左右 padding、
    外层上下 padding、折行宽度、滚动贴顶偏移）读的都是同一对返回值，不存在
    "视觉贴边、逻辑仍缩进"的错位。
    """
    if is_plain:
        return 0, 0
    pad = round(settings.get("content_padding", 36) * zoom)
    pad_top = round(settings.get("content_padding_top", 24) * zoom)
    return pad, pad_top


def _code_enter_after_consumed(
    state: tuple[int, int, int] | None, li: int
) -> tuple[int, int, int] | None:
    """代码块兑现"进入编辑态"请求后，请求状态该变成什么。

    - 兑现的就是当前这条（`state[0] == li`）→ 作废（返回 None）。
    - 不是当前这条 → **原样返回同一个对象**（调用方据此跳过 set_state，不做无意义
      重渲染）：晚到的兑现回报不能误伤后来发出的新请求。

    抽成模块级纯函数是为了可测：它守护的规则（"请求只消费一次、且不会被重建的行
    重复消费"）在组件里只能靠"重建整行"才能触发，纯函数 + 单测比渲染级测试更直接。
    """
    if state is not None and state[0] == li:
        return None
    return state


@ui.component
def MarkdownEditor(
    document: Document,
    file_path: str | None = None,
    on_new: Callable[[], None] | None = None,
    on_open: Callable[[], None] | None = None,
    on_open_folder: Callable[[], None] | None = None,
    on_save: Callable[[], None] | None = None,
    on_export: Callable[[], None] | None = None,
    on_export_html: Callable[[], None] | None = None,
    on_export_docx: Callable[[], None] | None = None,
    on_export_pdf: Callable[[], None] | None = None,
    on_dirty_change: Callable[[bool], None] | None = None,
    nav_ref: ui.Ref | None = None,
    arrow_repeat_ref: ui.Ref | None = None,
    # 外部输入焦点域 ref（App 的 native_input_ref）：焦点在搜索框 / 对话框等原生
    # 输入框时，程序化光标移动（文档搜索跳转等）不得把键盘焦点抢回编辑器；
    # 点击编辑区则先释放外部焦点域再聚焦。None = 不参与（独立使用的编辑器）。
    native_input_ref: ui.Ref | None = None,
    # Ctrl 键状态：App 传入时全应用共享同一只 ref（拆分 / 对比两侧编辑器都读它，
    # KeyDispatcher 只同步焦点侧 actions 也覆盖全部视口）；未传时局部 ref 兜底。
    ctrl_pressed_ref: ui.Ref | None = None,
    clipboard_ref: ui.Ref | None = None,
    picker_ref: ui.Ref | None = None,
    theme_mode: ui.ThemeMode = ui.ThemeMode.LIGHT,
    on_toggle_theme: Callable[[], None] | None = None,
    settings: dict | None = None,
    on_open_settings: Callable[[], None] | None = None,
    sidebar_open: bool = False,
    on_toggle_sidebar: Callable[[], None] | None = None,
    shortcut_mgr=None,
    show_toolbar: bool | None = None,
    on_editor_focus: Callable[[], None] | None = None,
    on_editor_blur: Callable[[], None] | None = None,
    keyboard_autofocus: bool = True,
    # diff 对比模式:diff_marks 映射行号→标记,diff_gaps 映射行号→间隙高度列表
    diff_marks: dict[int, str] | None = None,
    diff_gaps: dict[int, list[float]] | None = None,
    # 对比标签中的侧别：0 = 左（比较源 / 删除侧），1 = 右（比较目标 / 新增侧）。
    # 只影响"替换行"的差异高亮取红还是取绿 —— 与 VSCode 并排视图同一语义。
    # 纯文本文档的 diff 高亮落在代码块的**逻辑行**上（见下方 _plain_diff 的分流）。
    diff_side: int = 0,
    # 行内字符级变更区间：{行号: [(起, 止), ...]}（只有"改行"才有，见
    # views.diff_view.compute_changed_ranges）。纯文本文档叠加在代码行的行底色之上；
    # Markdown 文档不使用（那里的差异由块级染色表达，行内高亮会与散文排版打架）。
    diff_ranges: dict[int, list[tuple[int, int]]] | None = None,
    # 滚动同步回调:滚动时上报 (offset, max_scroll, viewport_h),供 diff 对比模式
    # 驱动另一侧同步滚动。None 时不同步(单编辑器 / 拆分编辑器)。
    on_scroll_change: Callable[[float, float, float], None] | None = None,
    # 初始滚动锚点：源视口顶部可见行号。App 在开启拆分（Ctrl+\）时把左视口当前
    # 浏览处的行号下发给右侧新挂载的编辑器，由挂载期 use_effect 贴到视口顶部，
    # 避免新视口停在文档首行。用行号而非像素：拆分后窗格变窄，软换行口径变化
    # 会让像素偏移落到别的行上。None = 不干预（默认停在首行）。
    initial_scroll_line: int | None = None,
    # 状态栏命令式上报(高频局部 UI,跳过 set_state 全量重建):
    # on_cursor_move(row, col):光标位置变化时异步推送至状态栏(仅焦点视口上报)。
    # on_content_change():文档内容变化(mark_dirty)时触发,App 防抖重算字数。
    on_cursor_move: Callable[[int, int], Awaitable[None] | None] | None = None,
    on_content_change: Callable[[], None] | None = None,
    # 源码模式上报：effective_raw_mode 变化（手动切换 / 撤销重做 / 大文件强制）
    # 或回调身份变化（焦点切到 / 切离本视口）时通知 App 更新状态栏「源码」开关。
    # 仅焦点视口传入；非焦点视口为 None。
    on_raw_mode_change: Callable[[bool], None] | None = None,
    # 文档内搜索（浮层）：search_hits = {li: [(s, e, is_current), ...]}（raw 偏移，
    # is_current 标识当前选中匹配）；search_hits_version 数据变化时递增（行级
    # @ft.memo 失效兜底）。缺省/空 dict = 不渲染搜索高亮（纯装饰、不改文档）。
    search_hits: dict[int, list] | None = None,
    search_hits_version: int = 0,
):
    # ============ 派生设置 ============
    c = _current_colors()
    search_hits = search_hits or {}
    settings = settings or {}
    content_max_width = settings.get("content_max_width", 920)
    show_footer = settings.get("show_footer", True)
    body_font_size = settings.get("body_font_size", 16)
    # Typora 式缩放:zoom 百分比应用到正文字号和间距(50%~200%),整体视觉一致缩放
    _zoom = settings.get("zoom", 100) / 100.0
    body_font_size = max(8, round(body_font_size * _zoom))
    # 页面级留白（源码视图归零，见 page_padding 的说明）
    _is_plain_doc = bool(getattr(document, "plain", False))
    content_padding, content_padding_top = page_padding(settings, _zoom, is_plain=_is_plain_doc)
    line_height = settings.get("line_height", 1.6)
    # 段间距（段落块之间额外留白的倍数，默认 0.0 = 不加）：口径与钳制见
    # utils/paragraph_spacing.py。每行的额外留白在 _render.py 逐行算好下发
    # （pad_extra prop），渲染 / 命中 / 滚动估算同走一个函数。
    paragraph_spacing = paragraph_spacing_from_settings(settings)
    # show_toolbar prop:None 时回落到 settings,False 时强制隐藏(用于右侧拆分编辑器)
    show_toolbar = show_toolbar if show_toolbar is not None else settings.get("show_toolbar", True)
    word_wrap = settings.get("word_wrap", True)
    # 日期底色开关：同步到 utils.date_syntax 当前生效配置（行内渲染装饰读取）。
    # 与扩展语法同一模式：渲染热点不逐层透传配置，行视图靠 date_highlight_sig 失效。
    set_active_date_highlight(date_highlight_from_settings(settings))
    # 扩展语法开关签名（含文本对齐）：切换扩展语法后对齐布局变化，
    # 需清空按旧布局算出的拖拽命中 / 行高缓存（行视图本身由 extensions_sig prop 失效）
    _extensions_layout_sig = parser.extensions_signature(parser.extensions_from_settings(settings))

    # ============ diff 标记的分流（块级 vs 代码行级）============
    # 纯文本文档整篇只有一个文档行（`parser.plain`）：块级 diff 染色只能把整个文件
    # 染成一种颜色，等于没有信息。这类文档的差异必须下沉到代码块的**逻辑行**
    # （行号 = code.split("\n") 下标，恰好就是 `compute_diff_for_editors` 在
    # serialize 结果上算出的行号），因此把同一份 marks/gaps 换个下游使用方：
    # - 块级（wrap_block 的 diff_mark / ListView 里的间隙占位）：置空；
    # - 代码行级（views/code_block 的 code_diff_marks / code_diff_gaps）：接管。
    # Markdown 保持原样：那里的"一行"就是文档一行，块级染色正是对的。
    _plain_diff = bool(_is_plain_doc and (diff_marks or diff_gaps))
    _code_diff_marks = diff_marks if _plain_diff else None
    # 间隙原样下传（不在这里折成"行数"）：dict 身份要稳定，否则行级 @ft.memo
    # 每次 App 重渲染都失效，整块代码（含逐行高亮 span）会跟着重建。
    _code_diff_gaps = diff_gaps if _plain_diff else None
    _code_diff_ranges = diff_ranges if _plain_diff else None
    _block_diff_marks = None if _plain_diff else diff_marks
    _block_diff_gaps = None if _plain_diff else diff_gaps

    # ============ 状态:光标级(替代 active/active_seg/draft)============
    cursor_li, set_cursor_li = ui.use_state(None)  # 激活行号 | None(浏览态)
    cursor_off, set_cursor_off = ui.use_state(0)  # 行级 raw 偏移 0..len(line.raw)
    nav_seq, set_nav_seq = ui.use_state(0)  # 仅撤销/重做递增,强制 TextField 重建
    # 光标重聚焦触发器:点击同一位置时 cursor_li/cursor_off 不变,use_effect 不触发,
    # 但点击已使 cursor TextField 失焦。递增此值强制 _focus_cursor_field 重新聚焦。
    focus_seq, set_focus_seq = ui.use_state(0)
    # 软换行触发一次性选区折叠序号：_refocus_on_wrap_change 在换行边界变化时递增，
    # 渲染层据此给 cursor TextField 传 collapsed 选区（清掉 IME 因失焦/重挂载提交并
    # 选中的刚输入文本），use_effect 在下一次渲染前复位为 0（一次性）。
    wrap_sel_seq, set_wrap_sel_seq = ui.use_state(0)
    cursor_line, set_cursor_line = ui.use_state(0)  # 最近交互行(供工具栏块级操作)
    cursor_field_ref = ui.use_ref(None)  # 透明 cursor TextField 引用
    # IME 输入会话:on_change 期间不清空 TextField value,用"增量式"编辑同步文档
    # "line" 是会话所属行的**身份**（控件侧按身份比对归属；"li" 只是打开会话那一刻
    # 的行号，行号会因上方插入而漂移）
    input_session_ref = ui.use_ref({"li": -1, "line": None, "start_off": -1, "last_value": ""})
    # cursor TextField value 镜像:重渲染时 Flet 同步 value 到 Flutter,避免
    # value 被重置为空导致 IME 重新触发 on_change(连续输入字符吞没根因)。
    cursor_field_value, set_cursor_field_value = ui.use_state("")

    # 光标跟踪(ref 而非 state):避免 on_selection_change 触发重渲染导致光标跳动
    cursor_ref = ui.use_ref(CursorState())
    # 粘贴时抑制 on_blur
    suppress_blur = ui.use_ref(False)
    # 同行移动脉冲节流时间戳(monotonic):_set_cursor 窗口内只重建一次 TextField
    cursor_pulse_ref = ui.use_ref(0.0)
    # 上/下键自驱动重复标志:由 App 传入(KeyDispatcher 与 editor _on_key_up 共享)。
    # 兜底用的局部 ref 无条件建：hook 调用不能放进条件表达式（钩子顺序必须稳定）；
    # App 没传（拆分 / 对比编辑器曾经漏传）时它就是 KeyUp 碰不到的那只 ref →
    # KeyDispatcher 的重复任务永远停不下来（光标持续往上走），故各处都必须传。
    _arrow_repeat_local_ref = ui.use_ref(None)
    if arrow_repeat_ref is None:
        arrow_repeat_ref = _arrow_repeat_local_ref
    # 原文模式
    raw_mode, set_raw_mode = ui.use_state(False)
    raw_draft, set_raw_draft = ui.use_state("")
    # 源码模式切换的位置保持（切换源码模式时视图区域 / 光标位置不变）：
    # raw_seed：进入源码模式时的光标种子（整篇源码偏移；toggle_raw 写入，effect 消费）。
    # raw_sel：渲染给 RawEditor 的一次性选区（聚焦之后才设——flet 口径要求先聚焦，
    #   选区才可见、才会把光标滚进视口；设完即复位为 None，之后不再携带 selection）。
    # raw_exit_seq：退出源码模式的序号（递增 → effect 里滚动回原视图位置）。
    raw_seed, set_raw_seed = ui.use_state(None)
    raw_sel, set_raw_sel = ui.use_state(None)
    raw_exit_seq, set_raw_exit_seq = ui.use_state(0)
    raw_field_ref = ui.use_ref(None)  # 源码 TextField 引用（聚焦 → 滚到光标）
    raw_caret_ref = ui.use_ref(None)  # 源码光标（整篇偏移；on_selection_change 写入）
    raw_view_anchor_ref = ui.use_ref(None)  # 切换前的视图锚点（_raw_mode._view_anchor）
    # ListView ref + 滚动跟踪
    list_view_ref = ui.use_ref(None)
    scroll_offset_ref = ui.use_ref(0.0)
    viewport_h_ref = ui.use_ref(0.0)
    max_scroll_ref = ui.use_ref(0.0)
    # 视口宽度跟踪:程序尺寸变化时段落自适应宽度
    viewport_w, set_viewport_w = ui.use_state(0.0)
    viewport_w_ref = ui.use_ref(0.0)
    # 行实际渲染高度缓存:{line_idx: height_px}
    line_heights_ref = ui.use_ref({})
    # 行 → 当前行号（身份是行对象，行号在事件时刻现查）。ref 持有 → 跨渲染身份
    # 不变，可以安全地作为 LineView 的 prop；每帧只 reset 一次（O(1)）。
    line_index_ref = ui.use_ref(LineIndex())
    # 行控件复用（props 全等 → 复用同一个 LineView 组件对象）：ref 持有，
    # 跨渲染身份不变。见 views/_row_cache.py 的"为什么值得"。
    line_rows_ref = ui.use_ref(RowCache())
    # 行视图窗口上界（窗口化）：已构建的行区间恒为 [0, window_hi)。
    # 0 = 尚未外扩（首屏用 _WINDOW_INITIAL）；由 request_line_window 单调抬高。
    window_hi, set_window_hi = ui.use_state(0)
    # window_hi 的即时镜像：同一帧内多次请求（连续滚动事件）时防止按陈旧值重复扩窗。
    # 0 表示「尚未外扩」，此时有效上界按 _WINDOW_INITIAL 计算。
    window_hi_ref = ui.use_ref(0)
    # LineLayoutCache 缓存:跨行拖拽选区精确命中
    layout_cache_ref = ui.use_ref(None)
    # 行偏移前缀和缓存
    _offset_prefix_ref = ui.use_ref(None)
    # 记忆列:垂直导航时记录的 X 像素
    preferred_col_ref = ui.use_ref(None)
    # SelectionArea 当前选中的纯文本
    selection_text_ref = ui.use_ref("")
    # 撤销 / 重做栈
    history_ref = ui.use_ref(EditHistory(max_size=50))
    restoring = ui.use_ref(False)
    undo_push_pending = ui.use_ref(True)
    # 向外选区
    outward_sel, set_outward_sel = ui.use_state(None)
    outward_sel_ref = ui.use_ref(None)
    # 选区悬浮工具条：重算信号（滚动 / 手势结束时递增 → 重渲染重算位置）与节流时间戳
    selection_toolbar_tick, set_selection_toolbar_tick = ui.use_state(0)
    selection_toolbar_sync_ref = ui.use_ref(0.0)
    # 鼠标拖选进行中（pan_start → pan_end / cancel）：选区完成前浮条不弹出
    outward_drag_ref = ui.use_ref(False)
    shift_pressed_ref = ui.use_ref(False)
    # Ctrl 状态（与 App 共享，见入参说明）：局部 ref 无条件建（钩子顺序必须稳定），
    # App 没传（单元测试 / 旧调用）时用它兜底。
    _ctrl_pressed_local_ref = ui.use_ref(False)
    if ctrl_pressed_ref is None:
        ctrl_pressed_ref = _ctrl_pressed_local_ref
    # 跳转目标行脉冲高亮
    flash_li, set_flash_li = ui.use_state(-1)
    # 代码块 / 表格聚焦
    code_focus_ref = ui.use_ref(None)
    code_edit_snapshot = ui.use_ref(None)
    code_edit_changed = ui.use_ref(False)
    # 代码块编辑框光标/选区跟踪：on_code_selection 写入 (value, base, extent)，
    # 供 KeyDispatcher 代码块边界方向键跳出（↑/←/↓/→）判定边界
    code_caret_ref = ui.use_ref(None)
    # 代码块"外部请求进入编辑态"：(目标行, 序号, 初始光标偏移) | None。
    # 方向键在代码块上/下一行按到边界时由 _navigation 写入，经 _render → LineView
    # 传给 code_block 组件消费一次。
    # 用 state 而不是 ref：导航层设置它的那次按键必须**确保触发一次重渲染**，
    # 否则组件根本读不到请求（ref 变化不产生渲染）。
    # **请求必须被兑现后立刻作废**（见 `_clear_code_enter`）——它是"一次性待办"，
    # 不是"当前状态"。
    code_enter_state, set_code_enter_state = ui.use_state(None)
    code_enter_seq_ref = ui.use_ref(0)

    def _request_code_enter(li: int, off: int) -> None:
        """请求让 li 行的代码块进入编辑态并把光标放在 off。"""
        code_enter_seq_ref.current += 1
        set_code_enter_state((li, code_enter_seq_ref.current, off))

    def _clear_code_enter(li: int) -> None:
        """组件已兑现 li 行的进入请求 → 立刻作废它。

        **为什么请求必须被清掉**（不清的后果是真机上会复现的缺陷）：
        编辑器按 `window` 只物化视口附近的行，滚动出窗口的行其控件会被卸载。若请求
        一直挂在 state 上，目标行就会**永久**带着非 0 的 `enter_seq`；等它重新滚回
        窗口、组件重建时，挂载期 effect 会拿同一个序号再消费一次 —— 代码块自己跳进
        编辑态并抢走焦点（用户视角是"我什么都没点，它自己开始编辑了"）。

        为什么让**父层**作废、而不是让组件自己记"已消费"：组件一旦重建，它自己的
        标记也跟着重生，拦不住上面那条路径。请求的生命周期只能由持有它的那一层管。

        规则本体见 `_code_enter_after_consumed`（含"不误伤别人的新请求"）。
        """
        new_state = _code_enter_after_consumed(code_enter_state, li)
        if new_state is not code_enter_state:
            set_code_enter_state(new_state)

    table_focus_ref = ui.use_ref(None)
    table_nav_ref = ui.use_ref(None)
    # 表格聚焦 state(修复 table_focus_ref 从未赋值 Bug)
    table_focus_li, set_table_focus_li = ui.use_state(None)
    table_focus_ref.current = table_focus_li
    # 块级公式聚焦:浏览态 ft.Markdown 渲染 LaTeX,点击进入编辑态 TextField
    math_focus_li, set_math_focus_li = ui.use_state(None)
    math_focus_ref = ui.use_ref(None)
    math_focus_ref.current = math_focus_li
    math_field_ref = ui.use_ref(None)
    math_edit_snapshot = ui.use_ref(None)
    math_edit_changed = ui.use_ref(False)

    # ============ 多光标(VSCode 式 Alt+Click / Alt+Shift+Click)============
    # secondary_cursors:list[(li, base, extent)],base==extent 表示无选区
    # ref 镜像用于 IME 期间同步读取(避免 set_state 滞后)
    secondary_cursors, set_secondary_cursors = ui.use_state([])
    secondary_cursors_ref = ui.use_ref([])
    secondary_cursors_ref.current = secondary_cursors
    # 版本号:每次 _sync 递增,传给 LineView 强制 ft.memo 失效
    # (ft.memo 对 list 走身份比较,版本号 int 走 == 比较,确保选区变化时所有行刷新)
    secondary_cursors_version, set_secondary_cursors_version = ui.use_state(0)
    # 图片选中态：(行身份 uid, 段下标) | None；跨图片互斥，点击正文 / 光标激活行时清除
    selected_image, set_selected_image = ui.use_state(None)
    # 提示卡折叠状态：{首行 uid: (记录时的 fold_default, collapsed)}（纯阅读状态）
    callout_flips, set_callout_flips = ui.use_state({})
    # 语法补全弹层状态：CompletionState | None（None = 不显示）
    completion_state, set_completion_state = ui.use_state(None)
    # 补全弹层重定位信号（滚动时递增）+ 节流时间戳 + 可见状态快照（见 _completion）
    completion_tick, set_completion_tick = ui.use_state(0)
    completion_visible_ref = ui.use_ref(False)
    completion_ref = ui.use_ref(None)
    completion_dismissed_ref = ui.use_ref(None)
    # 光标输入框是否聚焦（ref）：失焦置 False（补全随之关闭且不再自动弹回），
    # 聚焦 / 输入置 True。默认 True：尚未收到任何失焦事件时按「在编辑」对待
    cursor_focused_ref = ui.use_ref(True)
    # Alt 键状态(用于点击分发:Alt+Click 切换副光标)
    alt_pressed_ref = ui.use_ref(False)
    # 粘贴进行中标志:Ctrl+V 时 KeyDispatcher 置 True,handle_char_input 检测到
    # True 时跳过原生 TextField 单行粘贴的 on_change(由 _do_paste_check 走
    # handle_paste 统一处理多行/单行粘贴,避免拼接成一行 + 重复插入)。
    paste_in_progress_ref = ui.use_ref(False)

    # ============ state → ref 镜像(单一编排点)============
    outward_sel_ref.current = outward_sel

    # ============ 共享闭包(留在 __init__.py,所有工厂通过 ctx 访问)============
    def _set_outward_sel(value):
        outward_sel_ref.current = value
        set_outward_sel(value)

    def mark_dirty():
        # 守卫:dirty 已为 True 时不再赋值/通知,避免 True→True 触发额外 observable
        # 通知和 on_dirty_change 回调(热路径每次按键调用,跳过冗余回调减少开销)
        was_dirty = document.dirty
        if not was_dirty:
            document.dirty = True
        if on_dirty_change and not was_dirty:
            on_dirty_change(True)
        # 状态栏字数防抖重算:在 reparse_line_atomic 之后调用,document 状态已更新。
        # on_content_change 仅调度防抖任务,不阻塞 IME 热路径。
        if on_content_change:
            on_content_change()

    # ============ content_width:段落换行宽度 ============
    # word_wrap=False:inf(不换行)
    # word_wrap=True:视口可用宽度(占满整行,VSCode 风格)
    #   viewport_w=0(首次渲染前)回退到 content_max_width
    if not word_wrap:
        content_width = float("inf")
    elif viewport_w > 0:
        available = viewport_w - 2 * content_padding
        content_width = available if available > 0 else content_max_width - 2 * content_padding
    else:
        content_width = content_max_width - 2 * content_padding

    # ============ 构造 EditorContext ============
    # 行表交给行号索引（O(1)，真正重建推迟到一次「行号变了」的查询）：
    # 光标处插入一行后，下面各行的事件回调据此查到自己**现在**的行号。
    line_index_ref.current.reset(document.lines)
    ctx = EditorContext(
        # Props
        document=document,
        line_index=line_index_ref.current,
        line_rows=line_rows_ref.current,
        file_path=file_path,
        on_new=on_new,
        on_open=on_open,
        on_open_folder=on_open_folder,
        on_save=on_save,
        on_export=on_export,
        on_dirty_change=on_dirty_change,
        nav_ref=nav_ref,
        clipboard_ref=clipboard_ref,
        picker_ref=picker_ref,
        theme_mode=theme_mode,
        on_toggle_theme=on_toggle_theme,
        settings=settings,
        on_open_settings=on_open_settings,
        sidebar_open=sidebar_open,
        on_toggle_sidebar=on_toggle_sidebar,
        shortcut_mgr=shortcut_mgr,
        show_toolbar=show_toolbar,
        on_editor_focus=on_editor_focus,
        on_editor_blur=on_editor_blur,
        keyboard_autofocus=keyboard_autofocus,
        diff_marks=_block_diff_marks,
        diff_gaps=_block_diff_gaps,
        # 代码块行级 diff（纯文本文档专用，见上方 _plain_diff 的说明）
        code_diff_marks=_code_diff_marks,
        code_diff_gaps=_code_diff_gaps,
        code_diff_ranges=_code_diff_ranges,
        diff_side=diff_side,
        on_scroll_change=on_scroll_change,
        on_cursor_move=on_cursor_move,
        on_content_change=on_content_change,
        # 派生设置
        c=c,
        content_max_width=content_max_width,
        content_padding=content_padding,
        content_padding_top=content_padding_top,
        show_footer=show_footer,
        body_font_size=body_font_size,
        line_height=line_height,
        paragraph_spacing=paragraph_spacing,
        word_wrap=word_wrap,
        content_width=content_width,
        # State 值
        cursor_li=cursor_li,
        cursor_off=cursor_off,
        nav_seq=nav_seq,
        focus_seq=focus_seq,
        wrap_sel_seq=wrap_sel_seq,
        cursor_line=cursor_line,
        cursor_field_value=cursor_field_value,
        raw_mode=raw_mode,
        raw_draft=raw_draft,
        raw_seed=raw_seed,
        raw_exit_seq=raw_exit_seq,
        viewport_w=viewport_w,
        outward_sel=outward_sel,
        flash_li=flash_li,
        table_focus_li=table_focus_li,
        math_focus_li=math_focus_li,
        secondary_cursors=secondary_cursors,
        secondary_cursors_version=secondary_cursors_version,
        selected_image=selected_image,
        callout_flips=callout_flips,
        # 代码块外部进入请求 (目标行, 序号, 初始光标偏移) | None
        code_enter_state=code_enter_state,
        # 选区悬浮工具条：重定位信号（见 _selection_toolbar 模块 docstring）
        selection_toolbar_tick=selection_toolbar_tick,
        # 文档内搜索（浮层）：{li: [(s, e, is_current)]} + 数据版本号
        search_hits=search_hits,
        search_hits_version=search_hits_version,
        # Setters
        set_cursor_li=set_cursor_li,
        set_cursor_off=set_cursor_off,
        set_nav_seq=set_nav_seq,
        set_focus_seq=set_focus_seq,
        set_wrap_sel_seq=set_wrap_sel_seq,
        set_cursor_line=set_cursor_line,
        set_cursor_field_value=set_cursor_field_value,
        set_raw_mode=set_raw_mode,
        set_raw_draft=set_raw_draft,
        set_raw_seed=set_raw_seed,
        set_raw_exit_seq=set_raw_exit_seq,
        set_viewport_w=set_viewport_w,
        set_flash_li=set_flash_li,
        set_table_focus_li=set_table_focus_li,
        set_math_focus_li=set_math_focus_li,
        set_secondary_cursors=set_secondary_cursors,
        set_secondary_cursors_version=set_secondary_cursors_version,
        set_selected_image=set_selected_image,
        set_callout_flips=set_callout_flips,
        set_code_enter=_request_code_enter,
        set_selection_toolbar_tick=set_selection_toolbar_tick,
        set_completion_tick=set_completion_tick,
        # Refs
        cursor_field_ref=cursor_field_ref,
        input_session_ref=input_session_ref,
        cursor_ref=cursor_ref,
        suppress_blur=suppress_blur,
        cursor_pulse_ref=cursor_pulse_ref,
        arrow_repeat_ref=arrow_repeat_ref,
        native_input_ref=native_input_ref,
        list_view_ref=list_view_ref,
        scroll_offset_ref=scroll_offset_ref,
        viewport_h_ref=viewport_h_ref,
        max_scroll_ref=max_scroll_ref,
        viewport_w_ref=viewport_w_ref,
        line_heights_ref=line_heights_ref,
        layout_cache_ref=layout_cache_ref,
        offset_prefix_ref=_offset_prefix_ref,
        preferred_col_ref=preferred_col_ref,
        selection_text_ref=selection_text_ref,
        raw_caret_ref=raw_caret_ref,
        raw_view_anchor_ref=raw_view_anchor_ref,
        history_ref=history_ref,
        restoring=restoring,
        undo_push_pending=undo_push_pending,
        outward_sel_ref=outward_sel_ref,
        selection_toolbar_sync_ref=selection_toolbar_sync_ref,
        completion_tick=completion_tick,
        completion_visible_ref=completion_visible_ref,
        completion_ref=completion_ref,
        completion_dismissed_ref=completion_dismissed_ref,
        cursor_focused_ref=cursor_focused_ref,
        outward_drag_ref=outward_drag_ref,
        shift_pressed_ref=shift_pressed_ref,
        ctrl_pressed_ref=ctrl_pressed_ref,
        code_focus_ref=code_focus_ref,
        code_edit_snapshot=code_edit_snapshot,
        code_edit_changed=code_edit_changed,
        code_caret_ref=code_caret_ref,
        table_focus_ref=table_focus_ref,
        table_nav_ref=table_nav_ref,
        math_focus_ref=math_focus_ref,
        math_field_ref=math_field_ref,
        math_edit_snapshot=math_edit_snapshot,
        math_edit_changed=math_edit_changed,
        secondary_cursors_ref=secondary_cursors_ref,
        alt_pressed_ref=alt_pressed_ref,
        paste_in_progress_ref=paste_in_progress_ref,
    )

    # 语法补全状态快照 / setter（工厂调用时读取）
    ctx.completion = completion_state
    ctx.set_completion = set_completion_state
    if completion_state is not None:
        # 只记住「最后一次可见」的状态：失焦/选区取消掉补全后，候选项的按下事件
        # 仍能拿到要插入的那一项（见 _completion.completion_pick）
        completion_ref.current = completion_state

    # ============ 工厂调用(无 hook,可任意顺序;闭包在调用时读 ctx)============
    cursor_cbs = build_cursor(ctx)
    history_cbs = build_history(ctx)
    scroll_cbs = build_scroll(ctx)
    nav_cbs = build_navigation(ctx)
    outward_cbs = build_outward(ctx)
    indent_cbs = build_indent(ctx)
    blocks_cbs = build_blocks(ctx)
    inline_fmt_cbs = build_inline_format(ctx)
    clipboard_cbs = build_clipboard(ctx)
    fence_cbs = build_fence(ctx)
    format_cbs = build_format(ctx)
    raw_mode_cbs = build_raw_mode(ctx)
    focus_cbs = build_focus(ctx)
    key_cbs = build_key(ctx)
    image_cbs = build_image(ctx)
    callout_cbs = build_callout(ctx)
    multi_cursor_cbs = build_multi_cursor(ctx)
    replace_cbs = build_replace(ctx)
    selection_toolbar_cbs = build_selection_toolbar(ctx)
    completion_cbs = build_completion(ctx)

    # ============ 装配槽填充(跨工厂调用通过 ctx 属性)============
    # 共享
    ctx.mark_dirty = mark_dirty
    # ============ 工厂输出装配 ============
    # 每个工厂返回 {槽位名: 回调}，槽位名与 EditorContext 字段同名，故统一循环装配，
    # 不再逐槽手写 139 行 ctx.x = cbs["y"]。同名映射由 tests/test_editor_wiring.py
    # 断言守护：改名漏改会立即测试失败，而不是运行时静默退化成默认 no-op。
    # 列表顺序即装配顺序（依赖拓扑序），后装配者覆盖前者，与原有语义一致。
    # replace_cbs 定义于下方「替换闭包组」，此处引用在循环执行时已绑定。
    _handlers: list[dict[str, object]] = [
        cursor_cbs,
        history_cbs,
        format_cbs,
        scroll_cbs,
        nav_cbs,
        outward_cbs,
        indent_cbs,
        blocks_cbs,
        inline_fmt_cbs,
        clipboard_cbs,
        fence_cbs,
        raw_mode_cbs,
        focus_cbs,
        key_cbs,
        image_cbs,
        callout_cbs,
        completion_cbs,
        multi_cursor_cbs,
        replace_cbs,
        selection_toolbar_cbs,
    ]
    # 共享闭包（非工厂产物）
    ctx.mark_dirty = mark_dirty
    ctx.set_outward_sel = _set_outward_sel

    def _request_line_window(li: int) -> None:
        """请求「确保 0..li 行已构建」（窗口化，幂等、只增不减）。

        调用点（见 _scroll 组）：滚动事件（视口底部接近边界时）、
        _on_content_resize（视口比首屏窗口高时把窗口补到覆盖视口）、
        _safe_scroll_to / _scroll_line_centered（跳转目标在窗口外时）。

        幂等且廉价：窗口足够时只做一次比较即返回，可安全地挂在滚动热路径上。
        扩窗按 _WINDOW_CHUNK 向上取整，避免视口每越过一行就触发一次重渲染。
        只增不减保证视口上方永远是已构建的真实行——若窗口能回缩，
        上方会换成估算高度的占位容器，滚动时内容会跳动。
        """
        n = len(document.lines)
        if n <= _WINDOW_ACTIVATE:
            return  # 小文档全量构建，不窗口化
        cur = window_hi_ref.current or min(n, _WINDOW_INITIAL)
        target = min(n, li + 1 + _WINDOW_MARGIN)
        if target <= cur:
            return
        new_hi = min(n, target + _WINDOW_CHUNK)
        window_hi_ref.current = new_hi  # 即时生效：同一帧内多次请求不重复扩窗
        set_window_hi(new_hi)

    ctx.request_line_window = _request_line_window

    for _group in _handlers:
        for _slot, _fn in _group.items():
            setattr(ctx, _slot, _fn)

    # ============ 替换闭包组(搜索面板触发)============
    # 必须装配到 ctx 替换默认 lambda,build_actions 才能将真实闭包写入
    # EditorActions.replace_match_in_doc / replace_all_in_doc,供 sidebar

    # ============ 大文件保护:自动切换源码模式 ============
    # 超过 _LARGE_DOC_LINES 行时跳过 build_line_controls(为每行构造 LineView
    # 控件树,数万行会导致渲染阶段卡死),改用 RawEditor(单个原生 TextField)。
    # _large_doc_draft 缓存 serialize 结果:首次加载时计算,后续编辑通过
    # set_raw_draft 更新(_on_raw_change),行数不变则不重算。
    _doc_line_count = len(document.lines)

    # 纯文本文档(.py/.txt…):整篇是**一个** CODE 行,看不见"行数",但代码块内部
    # 是逐逻辑行构造控件的(含行号单元格 + 高亮 span,实测约 0.8ms/行)。上万行的
    # 源码文件若按代码块渲染,一次渲染就是 8 秒级 —— 与 Markdown 大文件同一类
    # 问题、同一道防线:超限直接进源码模式(RawEditor 是单个 TextField,与行数无关)。
    _plain_body = (
        document.lines[0].segments[0].text
        if getattr(document, "plain", False) and document.lines and document.lines[0].segments
        else None
    )
    _plain_line_count = (_plain_body.count("\n") + 1) if _plain_body is not None else 0
    is_plain_too_long = _plain_line_count > _PLAIN_SOURCE_MAX_LINES
    is_large_doc = _doc_line_count > _LARGE_DOC_LINES or is_plain_too_long

    def _build_large_doc_draft() -> str:
        """大文件 serialize 缓存:仅大文件时执行,小文件返回空串。"""
        if is_large_doc:
            return parser.serialize(document)
        return ""

    _large_doc_draft = ui.use_memo(_build_large_doc_draft, [is_large_doc, _doc_line_count])

    # 有效渲染模式:用户源码模式 或 大文件强制源码模式
    effective_raw_mode = raw_mode or is_large_doc
    # 有效草稿:源码模式优先用 raw_draft(编辑中实时值),大文件首次加载用缓存
    effective_raw_draft = raw_draft if raw_mode else (_large_doc_draft if is_large_doc else "")

    # ============ use_memo:向外选区高亮映射 ============
    _highlight_map = ui.use_memo(
        scroll_cbs["build_highlight_map"], [outward_sel, len(document.lines)]
    )

    # ============ use_effect:光标进入编辑行 → 清除图片选中态 ============
    # 点击正文 / 键盘移动使 cursor_li 非空时，图片不再是当前操作对象；清除选中
    # 让缩放边框与手柄及时消失（点击图片本身时 cursor_li 为 None，不会误清）。
    def _clear_image_on_text_edit():
        if cursor_li is not None and selected_image is not None:
            set_selected_image(None)

    ui.use_effect(_clear_image_on_text_edit, [cursor_li, selected_image])

    # ============ use_effect:软换行选区折叠序号复位（一次性）============
    # 换行边界变化时 _refocus_on_wrap_change 递增 wrap_sel_seq，渲染层给 cursor
    # TextField 传 collapsed 选区（清掉 IME 提交并选中的刚输入文本，防止继续输入
    # 覆盖选区）；渲染提交后立刻复位为 0，后续渲染不再携带 selection prop
    # （客户端 getTextSelection 返回 null → 不动控制器选区，不干扰 IME 组合态）。
    def _reset_wrap_sel_seq():
        if wrap_sel_seq > 0:
            set_wrap_sel_seq(0)

    ui.use_effect(_reset_wrap_sel_seq, [wrap_sel_seq])

    # ============ use_effect:初始滚动锚点（拆分新视口继承浏览位置）============
    # 拆分开启时右侧是全新挂载的编辑器，其 ListView 默认停在文档首行；而用户
    # 此刻多半正在文档中部阅读，视觉上直接"跳回开头"。App 把源视口顶部可见行
    # 作为 initial_scroll_line 下发，这里在挂载后把它贴到视口顶部——复用 jump_to
    # 那条两步滚动骨架（先按估算滚动触发目标行构建，一帧后用实测行高精修），
    # 长文档也一次到位。
    # deps 非空同样在挂载期执行：正合"新编辑器落地即定位"的语义；值不变则不重跑，
    # 故 App 重渲染（主题/面板/滚动上报）不会把已滚开的视口拽回去。
    async def _apply_initial_scroll():
        if initial_scroll_line is None:
            return
        # 先让首帧布局落地：视口宽度（content_width，决定软换行）与行高缓存都要
        # 等 on_content_resize / on_size_change 回报，否则估算会偏出去一屏。
        await asyncio.sleep(0.08)
        await scroll_cbs["safe_scroll_to"](initial_scroll_line, to_top=True)

    ui.use_effect(_apply_initial_scroll, [initial_scroll_line])

    # ============ use_effect:聚焦 cursor TextField ============
    # 依赖 cursor_li + nav_seq + focus_seq + word_wrap + viewport_w:
    # - cursor_li 变化:切换行,TextField key 含 li,key 变 → 新控件需聚焦
    # - nav_seq 变化:撤销/重做/光标移动(移动脉冲,见 _set_cursor)。TextField
    #   key 含 seq,key 变 → 新控件需聚焦 → Flutter 光标以不透明相位重启闪烁,
    #   保证快速移动(含同行移动)时光标持续可视
    # - focus_seq 变化:点击同一位置(cursor_li/off 均不变,但点击已使 TextField
    #   失焦),须强制重聚焦避免光标丢失
    # - word_wrap/viewport_w 变化:视觉行布局变化更新 TextField 的 left/top/width
    #   属性,Flutter 端 widget 属性更新可能短暂移除焦点;此时 cursor_li/nav_seq/
    #   focus_seq 均不变,若不重新触发 effect 光标会丢失(长段落切换换行后光标
    #   所在行视觉行数变化,cursor_px_y 从 0 变 vline_idx*text_h 或反向,TextField
    #   属性大幅更新触发失焦)。此 effect 在 reset_line_heights(下方)之前执行,
    #   line_heights_ref 仍有旧实测高度,_line_built()=True 直接聚焦,无需延迟重试。
    ui.use_effect(
        focus_cbs["focus_cursor_field"], [cursor_li, nav_seq, focus_seq, word_wrap, viewport_w]
    )

    # 收起的对齐容器标签行集合签名：标签行在「收起（0 高、无行控件）」与「展开
    # （光标在行上 → 正常行高）」之间切换时，行高缓存里的旧实测值 / 偏移前缀和 /
    # LineLayoutCache 全部要作废（与行数 / 换行宽度 / 扩展语法开关变化同一路径）。
    # 集合只在光标进出标签行、该行出现搜索命中 / diff 标记时变化，常规光标移动
    # （内容行之间）不触发，不付出整表重算成本。
    # 提示卡（GitHub callout）收起视图签名：收起的正文行在「隐藏（0 高、无行控件）」
    # 与「显示」之间切换时，行高缓存 / 偏移前缀和 / LineLayoutCache 全部要作废。
    # 计算前先整篇刷新提示卡上下文（编辑任意行都可能改变卡片范围）。
    if effective_raw_mode:
        _hidden_callout_sig: tuple[int, ...] = ()
    else:
        apply_callout_context(
            document.lines, extensions=parser.extensions_from_settings(settings or {})
        )
        _collapsed_headers_sig, _hidden_callout_sig = collapse_view(
            document.lines,
            cursor_li=cursor_li,
            flips=callout_flips,
            search_hits=ctx.search_hits,
            in_diff_view=(
                ctx.diff_marks is not None or ctx.diff_gaps is not None or bool(ctx.diff_side)
            ),
        )

    _compact_div_sig = (
        ()
        if effective_raw_mode
        else _align_div.compact_div_indices(
            document.lines,
            cursor_li=cursor_li,
            diff_marks=ctx.diff_marks,
            search_hits=ctx.search_hits,
            secondary_cursor_lines=[sc[0] for sc in (ctx.secondary_cursors or ())],
            in_diff_view=(
                ctx.diff_marks is not None or ctx.diff_gaps is not None or bool(ctx.diff_side)
            ),
        )
    )

    # ============ use_effect:文档行数 / 换行 / 对齐收起集变化时清空行高缓存 ============
    ui.use_effect(
        scroll_cbs["reset_line_heights"],
        [
            len(document.lines),
            word_wrap,
            viewport_w,
            _extensions_layout_sig,
            _compact_div_sig,
            _hidden_callout_sig,
        ],
    )

    # ============ use_effect:段间距变化 → 作废由行高几何派生的两个缓存 ============
    # 段间距只改块级内边距：行尺寸变了的行会经 on_size_change 重新上报，所以不必
    # 整张清空实测行高；但布局缓存（把每行 Y / 内边距固化在构造时）与行偏移前缀和
    # 必须重建，否则跨行拖选命中与滚动定位会落在旧坐标上。
    def _drop_geometry_caches_on_spacing():
        layout_cache_ref.current = None
        _offset_prefix_ref.current = None

    ui.use_effect(_drop_geometry_caches_on_spacing, [paragraph_spacing])

    # ============ use_effect:侧边栏拖拽结束后同步 viewport_w ============
    # 拖拽中 _on_content_resize 跳过了 set_viewport_w(page.sidebar_dragging=True,
    # 避免开启换行时每帧全量软换行重算文本整形测量导致卡顿),viewport_w_ref 已
    # 记录最新宽度。拖拽结束 on_width_change→update_setting 改变 settings→App 重渲染
    # →此处 effect 触发,一次性 set_viewport_w 同步最终宽度。拖拽中即使 settings
    # 变化触发 effect,也因 sidebar_dragging=True 跳过,避免中途换行重算。
    def _sync_viewport_after_sidebar_drag():
        page = ui.context.page
        if getattr(page, "sidebar_dragging", False):
            return
        if viewport_w_ref.current != viewport_w and viewport_w_ref.current > 0:
            set_viewport_w(viewport_w_ref.current)

    ui.use_effect(_sync_viewport_after_sidebar_drag, [settings])

    # ============ use_effect:状态栏/大纲的光标位置上报 ============
    # 依赖 cursor_li/cursor_off/cursor_line/nav_seq:覆盖所有光标状态变化路径
    # (含围栏块 set_cursor_line、undo/redo nav_seq 递增、IME 会话结束 set_cursor_off),
    # 无需 instrument _set_cursor 的 15+ 散点。use_effect 在 commit 后触发,状态栏
    # 更新比光标渲染晚一帧(~16ms,人眼不可察)。on_cursor_move 由 App 路由到
    # 焦点视口的状态栏(拆分/对比模式下非焦点视口上报被丢弃)。
    # on_cursor_move 本身也在依赖里:它的身份只在「焦点切到这个视口 / 切走」时
    # 变化(None ↔ 稳定回调),此刻必须重发一次当前光标——否则焦点切过去、光标还没
    # 动之前,状态栏与大纲会停在另一个视口(另一份文档)的位置上,显示成错的章节。
    async def _report_cursor():
        if on_cursor_move is None:
            return
        if cursor_li is not None and 0 <= cursor_li < len(document.lines):
            row, col = cursor_li + 1, cursor_off + 1
        else:
            row, col = cursor_line + 1, 1
        res = on_cursor_move(row, col)
        if res is not None:
            await res

    ui.use_effect(_report_cursor, [cursor_li, cursor_off, cursor_line, nav_seq, on_cursor_move])

    # ============ use_effect:状态栏源码模式开关上报 ============
    # 依赖 effective_raw_mode（手动切换 / 撤销重做 / 大文件强制）与回调身份
    # （焦点切到 / 切离本视口，同 _report_cursor 模式）。同值重复上报幂等，
    # 状态栏内部只更新一个小 state。
    def _report_raw_mode():
        if on_raw_mode_change is not None:
            on_raw_mode_change(effective_raw_mode)

    ui.use_effect(_report_raw_mode, [effective_raw_mode, on_raw_mode_change])

    # ============ use_effect: 源码模式切换的位置保持（光标 / 视图不变）============
    # 进入源码模式：raw_seed（整篇源码偏移的光标种子）→ 先聚焦源码 TextField，再把
    # 选区设到该偏移（flet 口径：TextField 聚焦后 selection 才被客户端接受）→ 在下一拍
    # 重新聚焦一次（blur+focus）：Flutter 聚焦时会把光标滚进视口 → 源码视图落在光标
    # 附近（而不是跳回文档开头），光标也在所见即所对的同一逻辑位置。
    async def _apply_raw_seed():
        seed = raw_seed
        if seed is None:
            return
        if not effective_raw_mode:
            set_raw_seed(None)
            return
        field = raw_field_ref.current
        if field is None:
            return
        with contextlib.suppress(Exception):
            await field.focus()
        set_raw_sel(ui.TextSelection(seed, seed))
        set_raw_seed(None)

    ui.use_effect(_apply_raw_seed, [raw_seed])

    async def _refocus_raw_after_sel():
        """选区就位后重新聚焦一次（滚到光标），然后把一次性选区清掉。

        清掉（→ selection=None）是必须的：selection 字段带 ClientPolicy.WRITABLE，
        客户端选区变化会回写它；不清的话之后每次重渲染都会把旧选区再发一次，把用户
        挪开的光标拽回种子处（同 wrap_sel_seq 的一次性选区套路：null 等于不动选区）。
        """
        sel = raw_sel
        if sel is None or not effective_raw_mode:
            return
        field = raw_field_ref.current
        if field is None:
            return
        await asyncio.sleep(0.08)  # 等客户端把选区应用上（caret 就位）
        with contextlib.suppress(Exception):
            await field.blur()
            await field.focus()
        set_raw_sel(None)

    ui.use_effect(_refocus_raw_after_sel, [raw_sel])

    # 退出源码模式：toggle_raw 已把光标放回对应的 (行, 偏移)，这里等新的 ListView
    # 落地后把视图滚回切换前的位置（锚点：光标距视口顶的距离；光标不在视口里时
    # 则记的是原顶部行 —— 见 views.editor._raw_mode._view_anchor）。
    async def _restore_view_after_raw():
        if raw_exit_seq == 0 or effective_raw_mode:
            return
        anchor = raw_view_anchor_ref.current
        li = cursor_li
        if anchor is not None and anchor[0] == "line":
            target_line, top_offset = int(anchor[1]), 0.0
        else:
            if li is None or not (0 <= li < len(document.lines)):
                return
            target_line = li
            top_offset = float(anchor[1]) if anchor is not None else 0.0
        await asyncio.sleep(0.08)  # 等首帧布局（新 ListView 挂载 / 视口宽度回报）
        with contextlib.suppress(Exception):
            await scroll_cbs["safe_scroll_to"](target_line, to_top=True, top_offset=top_offset)

    ui.use_effect(_restore_view_after_raw, [raw_exit_seq])

    # ============ use_effect:聚焦公式 TextField ============
    ui.use_effect(focus_cbs["focus_math_field"], [math_focus_li])

    # ============ 语法补全：输入 / 光标变化 → 检测触发点并刷新候选弹层 ============
    _workspace_folder = (settings or {}).get("workspace_folder")
    _active_line_raw = ""
    if cursor_li is not None and 0 <= cursor_li < len(document.lines):
        _active_line_raw = document.lines[cursor_li].raw or ""
    # IME / 连续键入期间 cursor_off state 滞后，补全检测与弹层定位统一读实时光标偏移
    _completion_cursor_off = live_cursor_offset(ctx)
    _COMPLETION_SKIP_BLOCKS = (
        BlockType.CODE,
        BlockType.TABLE,
        BlockType.MATH,
        BlockType.TOC,
        BlockType.FRONTMATTER,
    )

    def _refresh_completion() -> None:
        """根据当前行 / 光标偏移刷新补全候选；不在触发点或候选为空时关闭弹层。

        选中文本（向外选区）时不触发也不保留：选区操作优先，弹层让位。
        """
        if (
            cursor_li is None
            or raw_mode
            or outward_sel is not None
            or not cursor_focused_ref.current
            or getattr(document, "plain", False)
            or not (0 <= cursor_li < len(document.lines))
        ):
            if completion_state is not None:
                set_completion_state(None)
            return
        line = document.lines[cursor_li]
        if line.block_type in _COMPLETION_SKIP_BLOCKS:
            if completion_state is not None:
                set_completion_state(None)
            return
        context = detect_completion(line.raw or "", _completion_cursor_off)
        if context is None:
            if completion_state is not None:
                set_completion_state(None)
            return
        if completion_dismissed_ref.current == (line.uid, context):
            # 这个触发点刚被 Esc / 失焦关掉：在触发内容变化（前缀 / 区间变了）之前
            # 不再自动弹出，否则输入法取消组合态等引起的 on_change 会把弹层弹回来
            if completion_state is not None:
                set_completion_state(None)
            return
        root = resolve_vault_root(_workspace_folder, file_path)
        service = get_knowledge_service(root)
        if service is None:
            if completion_state is not None:
                set_completion_state(None)
            return
        try:
            if context.kind == "note":
                raw_choices = [(c.label, c.insert, c.detail) for c in service.note_choices()]
            elif context.kind == "tag":
                raw_choices = [(c.label, c.insert, c.detail) for c in service.tag_choices()]
            else:
                raw_choices = [
                    (c.label, c.insert, c.detail)
                    for c in service.heading_choices(context.note_name)
                ]
        except Exception:
            # 候选来源（索引服务）出错时不能让 effect 带着异常中断：Flet 的 effect
            # 异常只发给客户端、不写日志，弹层会停在上一次的状态里关不掉。
            log.warning("补全候选读取失败，已关闭弹层", exc_info=True)
            if completion_state is not None:
                set_completion_state(None)
            return
        items = tuple(filter_choices(raw_choices, context.prefix, kind=context.kind, limit=8))
        if not items:
            if completion_state is not None:
                set_completion_state(None)
            return
        prev = completion_state
        index = 0
        if prev is not None and prev.items == items and prev.context == context:
            index = min(prev.index, len(items) - 1)
        new_state = CompletionState(
            context=context, items=items, index=index, line_uid=line.uid, line=line
        )
        if new_state != prev:
            log.debug(
                "补全候选刷新：kind=%s prefix=%r 共 %d 项（第 %d 行）",
                context.kind,
                context.prefix,
                len(items),
                cursor_li + 1,
            )
            set_completion_state(new_state)

    ui.use_effect(
        _refresh_completion,
        [
            cursor_li,
            _completion_cursor_off,
            _active_line_raw,
            cursor_field_value,
            raw_mode,
            outward_sel,
            file_path,
            _workspace_folder,
        ],
    )

    # ============ EditorActions 上报 ============
    build_actions(ctx)

    # ============ TOC 条目(use_memo 稳定化)============
    # 增量签名:tuple of (i, level, raw) 避免大字符串拼接复制;
    # 比较时利用 raw 同对象 O(1) 字符串比较(未编辑行 raw 引用稳定),
    # 较原 "|".join(...) 拼接(每次复制全部标题 raw)显著降低大文档开销。
    _toc_sig = tuple(
        (i, ln.level, ln.raw)
        for i, ln in enumerate(document.lines)
        if ln.block_type == BlockType.HEADING
    )

    def _build_toc():
        return [
            (
                i,
                line.level,
                "".join(
                    s.text for s in line.segments if s.seg_type != SegType.HEADING_PREFIX
                ).strip(),
            )
            for i, line in enumerate(document.lines)
            if line.block_type == BlockType.HEADING
            and "".join(
                s.text for s in line.segments if s.seg_type != SegType.HEADING_PREFIX
            ).strip()
        ]

    toc_entries = ui.use_memo(_build_toc, [_toc_sig])

    # ============ 回调稳定化:LineView 共享回调 ============
    # editor 每次重渲染时闭包重建,若直接传给 LineView 会导致 ft.memo 浅比较
    # 误判所有行变化并重渲染。此处用 ref 持有最新闭包,use_memo([]) 产出稳定引用。
    def _on_tap_clearing_image(li: int, raw_off: int) -> None:
        """行点击：先清除图片选中态，再走原有光标定位（避免图片保持选中）。"""
        image_cbs["clear_image_selection"]()
        cursor_cbs["on_tap_line"](li, raw_off)

    _cb_ref = ui.use_ref({})
    _cb_ref.current = {
        "on_tap": _on_tap_clearing_image,
        # pan_start 用专用闭包:以命中点为 anchor(不沿用光标位置),
        # 避免"有光标时拖拽把光标处作为选区起点"BUG。
        # pan_update 仍用 on_extend_outward:已有选区时仅更新 target 端。
        "on_pan_start": outward_cbs["on_pan_start_outward"],
        "on_pan_update": outward_cbs["on_extend_outward"],
        # 拖选结束（松手 / 手势取消）：选区完成 → 悬浮工具条弹出
        "on_pan_end": outward_cbs["on_pan_end_outward"],
        "on_toggle_task": blocks_cbs["toggle_task"],
        "on_change_code": fence_cbs["on_change_code"],
        "on_code_focus": fence_cbs["on_code_focus"],
        "on_code_blur": fence_cbs["on_code_blur"],
        "on_code_selection": fence_cbs["on_code_selection"],
        # 代码块兑现进入请求后的回报（清掉一次性待办，见 _clear_code_enter）
        "code_enter_consumed": _clear_code_enter,
        "on_change_lang": blocks_cbs["change_lang"],
        "on_change_math": fence_cbs["on_change_math"],
        "on_math_focus": fence_cbs["on_math_focus"],
        "on_math_blur": fence_cbs["on_math_blur"],
        "on_jump_to": scroll_cbs["jump_to"],
        "on_line_size_change": scroll_cbs["on_line_size_change"],
        "on_extend_outward": outward_cbs["on_extend_outward"],
        "on_clear_outward": outward_cbs["clear_outward_sel"],
        "on_hit_test_x": scroll_cbs["hit_test_line_x"],
        "on_hit_test_xy": scroll_cbs["hit_test_xy"],
        "on_double_tap": outward_cbs["select_word_at"],
        "on_image_action": image_cbs["on_image_action"],
        "on_image_select": image_cbs["on_image_select"],
        "on_image_edit": image_cbs["on_image_edit"],
        "on_image_zoom": image_cbs["on_image_zoom"],
        "on_image_resize": image_cbs["on_image_resize"],
        "on_callout_toggle": callout_cbs["on_callout_toggle"],
    }
    _STABLE_CB_KEYS = (
        "on_tap",
        "on_pan_start",
        "on_pan_update",
        "on_pan_end",
        "on_toggle_task",
        "on_change_code",
        "on_code_focus",
        "on_code_blur",
        "on_code_selection",
        "code_enter_consumed",
        "on_change_lang",
        "on_change_math",
        "on_math_focus",
        "on_math_blur",
        "on_jump_to",
        "on_line_size_change",
        "on_extend_outward",
        "on_clear_outward",
        "on_hit_test_x",
        "on_hit_test_xy",
        "on_double_tap",
        "on_image_action",
        "on_image_select",
        "on_image_edit",
        "on_image_zoom",
        "on_image_resize",
        "on_callout_toggle",
    )
    _stable_cbs = ui.use_memo(
        lambda: {k: _make_stable_cb(_cb_ref, k) for k in _STABLE_CB_KEYS},
        [],
    )

    # ============ 回调稳定化:TableView 回调 ============
    _table_cb_ref = ui.use_ref({})
    _table_cb_ref.current = {
        "on_change_cell": fence_cbs["on_change_cell"],
        "on_table_op": fence_cbs["on_table_op"],
        "on_table_focus": fence_cbs["on_table_focus"],
        "on_table_blur": fence_cbs["on_table_blur"],
    }
    _TABLE_CB_KEYS = ("on_change_cell", "on_table_op", "on_table_focus", "on_table_blur")
    _table_stable = ui.use_memo(
        lambda: {k: _make_stable_cb(_table_cb_ref, k) for k in _TABLE_CB_KEYS},
        [],
    )

    # ============ 回调稳定化:ToolArea / RawEditor 回调 ============
    def _on_raw_selection(e) -> None:
        """源码 TextField 光标 / 选区变化：记下源码光标（整篇偏移）。

        退出源码模式时按它换算回新文档的 (行, 行内偏移)，光标位置保持不变。
        """
        sel = getattr(e, "selection", None)
        if sel is None:
            sel = getattr(getattr(e, "control", None), "selection", None)
        if sel is None:
            return
        base = getattr(sel, "base_offset", None)
        if base is None:
            base = getattr(sel, "base", None)
        if base is None:
            return
        with contextlib.suppress(TypeError, ValueError):
            raw_caret_ref.current = int(base)

    _tool_cb_ref = ui.use_ref({})
    _tool_cb_ref.current = {
        "on_new": on_new or _noop,
        "on_open": on_open or _noop,
        "on_open_folder": on_open_folder or _noop,
        "on_save": on_save or _noop,
        "on_open_settings": on_open_settings or _noop,
        "set_block": blocks_cbs["set_block"],
        "apply_inline_format": inline_fmt_cbs["apply_inline_format"],
        "toggle_raw": raw_mode_cbs["toggle_raw"],
        "on_export": on_export or _noop,
        "on_export_html": on_export_html or on_export or _noop,
        "on_export_docx": on_export_docx or on_export or _noop,
        "on_export_pdf": on_export_pdf or on_export or _noop,
        "toggle_focus_mode": raw_mode_cbs["toggle_focus_mode"],
        "on_toggle_theme": on_toggle_theme or _noop,
        "on_raw_change": raw_mode_cbs["on_raw_change"],
        "on_raw_selection": _on_raw_selection,
        "on_raw_focus": raw_mode_cbs["on_cursor_focus"],
    }
    _TOOL_CB_KEYS = (
        "on_new",
        "on_open",
        "on_open_folder",
        "on_save",
        "on_open_settings",
        "set_block",
        "apply_inline_format",
        "toggle_raw",
        "on_export",
        "on_export_html",
        "on_export_docx",
        "on_export_pdf",
        "toggle_focus_mode",
        "on_toggle_theme",
        "on_raw_change",
        "on_raw_selection",
        "on_raw_focus",
    )
    _tool_stable = ui.use_memo(
        lambda: {k: _make_stable_cb(_tool_cb_ref, k) for k in _TOOL_CB_KEYS},
        [],
    )

    # ============ 回调稳定化:选区悬浮工具条 ============
    # 浮条 @ui.memo: on_action 身份一变就每次渲染重算。稳定包装器读 ref 里的最新闭包，
    # 与 LineView 的 _stable_cbs 同一套路。
    _tb_cb_ref = ui.use_ref({})
    _tb_cb_ref.current = {
        "on_action": selection_toolbar_cbs["run_selection_toolbar_action"],
    }
    _tb_stable = ui.use_memo(
        lambda: {"on_action": _make_stable_cb(_tb_cb_ref, "on_action")},
        [],
    )

    # ============ 回调稳定化:语法补全弹层 ============
    _comp_cb_ref = ui.use_ref({})
    _comp_cb_ref.current = {"on_pick": ctx.completion_pick}
    _comp_stable = ui.use_memo(
        lambda: {"on_pick": _make_stable_cb(_comp_cb_ref, "on_pick")},
        [],
    )

    # ============ 行视图列表 ============
    # 大文件(is_large_doc)跳过 build_line_controls:避免为每行构造 LineView
    # 控件树(数万行 → 数十万控件对象)导致渲染阶段卡死。改用 RawEditor
    # (单个原生 TextField)渲染。effective_raw_mode 为 True 时 line_controls
    # 不被使用(渲染走 RawEditor 分支),此处置空跳过构造开销。
    #
    # 窗口化:非大文件且行数超过 _WINDOW_ACTIVATE 时只构造前 _WINDOW_INITIAL 行
    # （小：常见窗口够用；更高的视口由 on_content_resize 补窗到覆盖视口）;
    # 未构建区的高度交给 ListView 的 padding（一个常量,不产生列表项）,
    # 滚动 / 跳转时由 request_line_window 按块外扩。
    # 对比标签(diff_marks/diff_gaps)不窗口化:左右两侧需逐行对齐间隙容器,
    # 而间隙高度不在 estimate_line_offset 的前缀和里,窗口外的留白会算错总高。
    _pad_top = _pad_bottom = 0.0
    if not effective_raw_mode:
        _win = None
        if _doc_line_count > _WINDOW_ACTIVATE and not diff_marks and not diff_gaps:
            _win_hi = min(window_hi or _WINDOW_INITIAL, _doc_line_count)
            if _win_hi < _doc_line_count:
                _win = (0, _win_hi)
        line_controls = build_line_controls(
            ctx,
            _stable_cbs,
            _table_stable,
            toc_entries,
            _highlight_map,
            window=_win,
        )
        # 窗口 + 留白 == 文档总高（同一份行偏移前缀和）。padding 是常量，
        # Flutter 无需布局即计入 maxScrollExtent → 滚动条长度与末页可达性正确。
        _pad_top, _pad_bottom = line_padding(ctx, _win)
        # **滚动条长度必须只由内容决定**（这是"滚动条抖动、不跟手"的根因修复）。
        #
        # 窗口化下 Flutter 的 `maxScrollExtent` 不是内容总高，而是外推值：
        #     leading + (已布局项总高 / 已布局项数) × 剩余项数
        # 「已布局项」只是视口 + cache 那几行，平均高度随视口移动而变；窗口外扩时
        # 项数又变。于是滚动条长度被反复重算，文档被钳制到新的最大值 —— 实测一次
        # 翻页里 max 从 84483 掉到 49578（-25%），拖动时"抖动、不跟手"。
        #
        # 把 `cache_extent` 覆盖整个已构建窗口，Flutter 就把窗口里**每一项**都布局
        # 出来，外推项数归零：max = 已布局项总高 + 上下留白 = 文档真实总高（与
        # `estimate_line_offset` 同一把尺子，已构建行用实测高度）。它是**内容的函数**，
        # 与窗口大小、视口位置无关 → 滚动条长度恒定，与文档位移 1:1。
        #
        # 代价：窗口里新增的行在**扩窗那一刻**被布局（原来分散在滚动过程中）。
        # 外扩步长 _WINDOW_CHUNK 已把每次突发压到一屏量级，总布局量与原来相同。
        _cache_extent = max(0.0, window_extent(ctx, _win) / 2.0)
    else:
        line_controls = []
        _cache_extent = 0.0

    # ============ 选区悬浮工具条 props（渲染期一次算好）============
    # 位置 / 激活态都从当前渲染快照 + ref 现算（见 _selection_toolbar.selection_toolbar_props）；
    # 无选区 / 源码模式 → None（浮层 visible=False，零命中不挡编辑区）。
    _tb_props = selection_toolbar_props(ctx) if not effective_raw_mode else None
    # 语法补全弹层 props（位置跟随光标；与选区浮条共用 Stack 坐标系）
    _completion_props = completion_popup_props(ctx) if not effective_raw_mode else None
    # 记下「弹层此刻是否可见」：滚动回调据此决定要不要触发位置重算（不可见时零开销）
    completion_visible_ref.current = _completion_props is not None

    # ============ 渲染树 ============
    return ui.KeyboardListener(
        autofocus=keyboard_autofocus,
        on_key_down=key_cbs["on_key_down"],
        on_key_up=key_cbs["on_key_up"],
        on_key_repeat=key_cbs["on_key_repeat"],
        expand=True,
        content=ui.Column(
            controls=[
                ToolArea(
                    theme_mode=theme_mode,
                    show_toolbar=show_toolbar,
                    shortcut_mgr=shortcut_mgr,
                    raw_mode=effective_raw_mode,
                    on_new=_tool_stable["on_new"],
                    on_open=_tool_stable["on_open"],
                    on_open_folder=_tool_stable["on_open_folder"],
                    on_save=_tool_stable["on_save"],
                    on_open_settings=_tool_stable["on_open_settings"],
                    set_block=_tool_stable["set_block"],
                    apply_inline_format=_tool_stable["apply_inline_format"],
                    on_toggle_raw=_tool_stable["toggle_raw"],
                    on_export_html=_tool_stable["on_export_html"],
                    on_export_docx=_tool_stable["on_export_docx"],
                    on_export_pdf=_tool_stable["on_export_pdf"],
                    on_toggle_focus_mode=_tool_stable["toggle_focus_mode"],
                    on_toggle_theme=_tool_stable["on_toggle_theme"],
                ),
                RawEditor(
                    theme_mode=theme_mode,
                    raw_draft=effective_raw_draft,
                    on_change=_tool_stable["on_raw_change"],
                    content_padding=content_padding,
                    content_padding_top=content_padding_top,
                    body_font_size=body_font_size,
                    # 进入源码模式的一次性选区（聚焦之后才设；见 _apply_raw_seed）
                    selection=raw_sel,
                    on_selection_change=_tool_stable["on_raw_selection"],
                    # 聚焦源码 TextField（Flutter 会把已设好的光标滚进视口）
                    field_ref=raw_field_ref,
                    # 源码编辑框聚焦 = 编辑器拿到键盘焦点（清外部输入焦点域）
                    on_focus=_tool_stable["on_raw_focus"],
                )
                if effective_raw_mode
                # 正文外层**不能**再包 ui.SelectionArea：Flutter 框架 bug
                # （flutter/flutter#192844）——多行 TextField 落在 SelectionArea 里时，
                # ↑/↓ 触发的 ExtendSelectionVerticallyToAdjacentLineIntent 会被
                # SelectionArea 的 _OverridableContextAction 接管，它的 callingAction
                # 把调用方强转成具体 intent 的 Action → TypeError（光标不动 + 客户端
                # 报错）。代码块 / 公式块的编辑框都是多行 TextField，必须留在
                # SelectionArea 之外。浏览态选区由项目自研的 outward 选区
                # （GestureDetector → hit_test_xy，raw 级精确偏移）承担，精度更高，
                # 本来就不依赖原生 SelectionArea。
                # 正文外层包一层 GestureDetector：点击行内由各行自己的 GestureDetector
                # 赢得手势；只有点击内容下方空白（含底部留白）才会落到这里，把光标
                # 置于文档末尾（on_tap_doc_end，位置判定见 _cursor 组）。
                # 外层再包 Stack：选区悬浮工具条叠在正文之上（绝对定位，不占布局）。
                # 浮层只在自身矩形内可命中（visible=False 时不可见），其余区域点击 /
                # 滚动全部穿透到编辑器（与文档内搜索浮层同一套叠放口径）。
                else ui.Stack(
                    controls=[
                        ui.GestureDetector(
                            content=ui.Container(
                                content=ui.ListView(
                                    ref=list_view_ref,
                                    controls=line_controls,
                                    expand=True,
                                    spacing=0,
                                    # 水平内边距移入 ListView 自身：滚动条贴紧列最右缘，
                                    # 不再浮在内容区内（VSCode/Typora 直觉）；
                                    # 垂直留白仍由外层 Container 提供（顶部不随内容滚动）。
                                    #
                                    # _pad_top/_pad_bottom：窗口化时未构建区的高度留白
                                    # （窗口 + 留白 == 文档总高，见 _render.line_padding）。
                                    # 必须走 padding 而不是等高的占位控件：占位是列表项，
                                    # 落在 Flutter 布局窗口之外就不计入 maxScrollExtent，
                                    # 实测会让 1555 行文档的滚动范围只剩 4793px（真值 ≈5 万），
                                    # 文档后段滚不到；padding 是常量，直接计入总高。
                                    padding=ui.Padding.only(
                                        left=content_padding,
                                        right=content_padding,
                                        top=_pad_top,
                                        bottom=_pad_bottom,
                                    ),
                                    # ListView 虚拟化(build_controls_on_demand=True 默认):
                                    # 仅构建视口内可见行,数千行文档不卡顿。maxScrollExtent
                                    # 由已布局项 + cache_extent 决定（见上方 _cache_extent 说明），
                                    # _scroll.py 的两步滚动逻辑仍然负责"视口外行无实测高度 →
                                    # 先估算滚动触发构建再精确贴顶"。
                                    cache_extent=_cache_extent,
                                    on_scroll=scroll_cbs["on_scroll"],
                                    clip_behavior=ui.ClipBehavior.HARD_EDGE,
                                ),
                                expand=True,
                                alignment=ui.Alignment.TOP_LEFT,
                                # 源码视图的编辑区底色 = 代码块底色：代码只写到文件末尾，
                                # 下面那段"没有内容"的区域若还是页面白，视觉上就成了
                                # "代码块被截断"（灰块 + 白块）。整片同色才像 VSCode 里
                                # 一个铺满视口的编辑器（也顺带解释了"这里可以继续写"）。
                                bgcolor=c.code_block_bg if _is_plain_doc else c.bg,
                                # 垂直留白固定不随内容滚动（顶部呼吸空间 + 底部结束留白）
                                padding=ui.Padding.symmetric(vertical=content_padding_top),
                                on_size_change=scroll_cbs["on_content_resize"],
                            ),
                            on_tap=cursor_cbs["on_tap_doc_end"],
                            mouse_cursor=ui.MouseCursor.TEXT,
                            expand=True,
                        ),
                        SelectionToolbar(
                            visible=_tb_props is not None,
                            left=_tb_props.left if _tb_props is not None else 0.0,
                            top=_tb_props.top if _tb_props is not None else 0.0,
                            width=_tb_props.width if _tb_props is not None else toolbar_width(),
                            active=_tb_props.active if _tb_props is not None else (),
                            on_action=_tb_stable["on_action"],
                            shortcut_mgr=shortcut_mgr,
                            theme_mode=theme_mode,
                        ),
                        CompletionPopup(
                            visible=_completion_props is not None,
                            left=_completion_props.left if _completion_props is not None else 0.0,
                            top=_completion_props.top if _completion_props is not None else 0.0,
                            width=_completion_props.width if _completion_props is not None else 300,
                            height=_completion_props.height if _completion_props is not None else 0,
                            items=_completion_props.items if _completion_props is not None else (),
                            active=_completion_props.active if _completion_props is not None else 0,
                            kind=_completion_props.kind
                            if _completion_props is not None
                            else "note",
                            on_pick=_comp_stable["on_pick"],
                            theme_mode=theme_mode,
                        ),
                    ],
                    expand=True,
                ),
            ],
            # 工具栏与正文之间的间距：**只在工具栏真的存在时**才给（见 root_spacing）
            spacing=root_spacing(show_toolbar),
            expand=True,
        ),
    )
