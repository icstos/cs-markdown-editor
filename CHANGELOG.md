
# 更新日志

本项目的显著变更记录于此。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [未发布]

### 2026-12-31 修复：非 Markdown 大文件（如 .log）点击进入编辑态后行号消失

- **根因**：纯文本超过 `_PLAIN_SIMPLE_EDIT_LINES`（80 行）后走单层可见编辑框（`CodeEditor(simple_edit=True)`）以保证击键性能；该分支此前只渲染原生 `TextField`，不绘制高亮正文层，行号槽也一并丢失，点击文档进入编辑态后左侧只剩一段留白。
- **修复（cs-ui 通用能力）**：`ui/input/code.py::CodeEditor` 的单层编辑态独立保留行号槽——按逻辑行渲染静态行号列（每行底板高度 = 该行视觉行数 × 行盒高），当前行高亮带按实际视觉行定位；编辑框 `strut_style` 强制固定行高，避免 CJK 回退字形行高差导致行号逐行漂移。`ui/input/_code_text.py` 新增 `line_visual_row_count`（与点击定位同源的折行判据）与 `edit_strut(force_strut_height=…)`。静态行号列与折行行数均按签名/行文本缓存：单次击键仅重测改动行，行号控件树在布局不变时整体复用，大文件击键成本仍与行数无关；语法高亮仍按原策略在退出编辑后恢复。
- **测试**：`tests/test_plain_text_docs.py` 新增 `test_large_plain_doc_edit_keeps_line_numbers`（120 行 .log 浏览态与编辑态行号 1..N 完整且不重复）；cs-ui `scripts/_code_logic.py` 67 项（新增折行行数与强制行高用例）与本仓库纯文本 / 代码块定向测试通过。

### 2026-12-30 新增：滑杆设置项行内「恢复默认」按钮（列表算一个块）

- **恢复默认按钮**：`views/settings_dialog.py` 每个滑杆行尾加一个 22×22 定尺寸图标按钮（`RESTART_ALT`，不用 `ft.IconButton`——Material 固有高 40 会顶开行高）。当前值等于默认值时置灰不可点（悬停提示「默认 1080 px」），改过之后点亮（「恢复默认 1080 px」）；不隐藏是因为要保证各行右缘对齐、值一改按钮即亮而不产生布局跳动。点一下走 `on_update(key, DEFAULT_SETTINGS[key])`（与拖滑杆同一个出口）。
- **声明式规格表**：新增 `SliderSpec`（键名 / 标签 / 范围 / 档位 / 单位 / 小数位）与 `_SLIDER_SPECS` 唯一清单，10 个滑杆设置项（内容宽度 / 左右边距 / 顶部边距 / 正文大小 / 行高 / 段间距 / 保存间隔 / 备份间隔 / 备份保留天数 / 草稿保留天数）集中一处；**默认值不写在表里**，一律取自 `config/settings.py::DEFAULT_SETTINGS[key]`，由 `_slider_setting(c, settings, key, on_update)` 一处渲染（改值、显示文案、钳制、恢复默认共用同一个 `normalize`）。
- **默认值单一来源**：`config/settings.py` 的 `paragraph_spacing` 改为直接引用 `utils/paragraph_spacing.py::DEFAULT_PARAGRAPH_SPACING`（一份默认值，不再两处各写一个数）；**默认 `0.0`**（不留额外空白，与未开放本设置之前逐像素一致），想要段落间留白由用户在滑杆里自己调。
- **列表算一个块**：`same_visual_block` 补一条——同一个列表的连续列表项（同类列表块）算一个视觉块，项间不空段间距（列表是一个块，项间只按行距排，调大段间距也不会把列表拉松）。列表与前后段落之间照常空。
- **测试**：`tests/test_settings_dialog.py` 新增第 5 节（规格表与 `DEFAULT_SETTINGS` 自洽——键唯一 / 默认值在范围与档位上 / 规范化后逐值相等；每个 tab 的每个滑杆行恰好一个恢复默认按钮；默认时置灰不可点、改过后点亮并写回默认值且类型正确；10 项逐一点恢复默认写回 `DEFAULT_SETTINGS`；滑杆回调与文案同一套规范化；越界值钳制显示）；`tests/test_paragraph_spacing.py` 补「列表算一个块 / 无序与有序各自成块 / 列表与段落是块界」并更新 e2e（默认 0.0 不留白 → 拖滑杆拉开 → 真实 App 点恢复默认按钮回到 0.0 并落盘）。

### 2026-12-30 新增：段落间距（设置 → 外观 → 字体与排版）

- **设置项**：`config/settings.py::DEFAULT_SETTINGS` 新增 `paragraph_spacing`（默认 `0.0`，范围 `0.0`–`2.0`，步长 `0.1`，单位「倍正文行高」）；口径唯一真相为纯函数模块 `utils/paragraph_spacing.py`（`PARAGRAPH_SPACING_SETTING_KEY` / `normalize_paragraph_spacing` / `paragraph_spacing_from_settings` / `block_gap_px` / `same_visual_block` / `block_padding_extra`）。老 `settings.json` 缺键回退默认，**默认 0.0 时排版与改前逐像素一致**。
- **口径**：「行高」管段落**内部**的行距（含软换行后的各行）；「段间距」管**段落块之间**额外留出的垂直空白——每个段落块上、下各加 `段间距 × 正文字号 × 行高 / 2`，相邻两块合计正好空出「段间距 × 正文单行行高」。一个「段落块」= 一个行块（正文 / 标题 / 列表项 / 引用 / 代码块 / 公式 / 目录 / 属性卡 / 分隔线）；**连续引用行**与**整张提示卡**各算一个块（块内不加，否则引用条与卡片底色会被切断）；**空行**本身就是段落之间的空白，不再加；表格由 `TableView` 自管留白，不参与（两侧段落各贡献一半）。判定按**可见**行做（收起的对齐标签行 / 收起的提示卡正文行不参与）。
- **为什么改口径（修复「段间距配置无效」）**：首版只缩放**空行**（`BLANK` 行）的行框高度；本编辑器按回车**不会**自动插入空行，正文里的段落大多是**相邻行**（实测用户文档 43 行里 28 处是相邻段落、只有 8 个空行），于是拖滑杆几乎看不到变化。现改为加在段落块之间：有无空行都生效。
- **渲染与几何同一把尺子**：`views/editor/_render.py` 逐行用 `block_padding_extra(...)` 算出 `(上, 下)` 额外留白作为 `pad_extra` prop 下发 → `views/_block_frame.wrap_block(pad_extra=…)` 叠在块级内边距之上（`LineView` 全部分支：普通文本 / HR / 提示卡标题 / TOC / 公式 / 代码块 `render_code_block` / 属性卡 `render_frontmatter` 均透传）；`views/pixel_layout.py::LineLayoutCache(paragraph_spacing=…)` 的 `_build_line`、`views/editor/_scroll.py` 的 `_estimate_line_height`（含 `_HEIGHT_MEMO` 指纹）/ `_hit_test_xy`、`_selection_toolbar.py` / `_completion.py` 的锚点行高同走这一个函数。
- **缓存失效**：新增 effect——`paragraph_spacing` 变化时作废 `layout_cache_ref` 与 `offset_prefix_ref`（实测行高里非空行仍有效，块尺寸变了会重新上报）。
- **设置面板**：外观 tab「字体与排版」卡片新增「段间距」滑杆（`0.0`–`2.0 行`，档位由范围 / 步长派生 = 20 档，数值列显示「0.0 行」），卡片说明区分「行高」与「段间距」；手改越界的值显示为钳制后的值。
- **测试**：`tests/test_paragraph_spacing.py`（34 条：纯函数口径 / 归一化钳制 / 缺键回退 / 两块间距公式 / 同块判定（连续引用、提示卡、引用≠提示卡）/ 每行额外留白成对出（块内只在外缘、空行与表格为 0、不占行的行不参与）/ 渲染块级 padding 叠加 / 布局缓存高度与命中落点 / 滚动估算 == 渲染口径 / 估算 memo 指纹失效 / `hit_test_xy` 命中额外留白 / 目录公式实测高度不双算（`_ISLAND_HEIGHT_MEMO` 键带段间距）/ 设置面板滑杆与回调键名 / 真实 App 端到端：默认不加、拖滑杆后**相邻段落**也立刻拉开且空行不变并落盘）；`test_scroll_extent` / `test_selection_toolbar` / `test_wiki_syntax` / `test_code_block_selection` / `test_lag_diagnostics` / `test_text_align_syntax` 的 ctx 桩补 `paragraph_spacing=0.0`。

### 2026-12-29 修复：提示卡内无序列表编辑时光标位置异常（前缀空白 / 坐标映射架构梳理）

- **根因**：光标 X 与命中映射依赖 `_line_raw_offsets_x` / `build_raw_to_flat_map` 的「段拼接 == 行源码」假设；当 `parse_inline` 剥离内容空白或前缀空白被规范化时（如 `> -  项` 标记后多余空格、`>  正文` 引用后多余空格、行尾空白），段拼接比 `line.raw` 短，旧兜底会把整行 raw 按正文字体/字号重测（或恒等 flat 映射），与渲染层「隐藏引用前缀 + 圆点 + 内容」的 spans 宽度分家，光标与点击位置整体漂移。
- **解析层保持源码不变量（`parser/block.py`）**：`_detect_block` 为标题 / 任务 / 无序列表 / 有序列表记录源码实际前缀 `prefix`（含 `#` 后与列表标记后的原始空白），`_make_prefix_segment` 优先使用它（缺省仍走规范格式）；列表 / 标题前缀 raw 不再被规范化为单空格，`"".join(seg.raw) == line.raw` 在段内空白场景恢复成立。
- **统一空白容差坐标映射（`utils/segment_helpers.py` + `pixel_layout` + `_spans`）**：新增 `align_segments_to_raw(line_raw, segments)`，仅允许跳过空白字符地对齐每段 `(start, end)`；`_line_raw_offsets_x` / `build_raw_to_flat_map` 在段拼接长度不等时优先按对齐结果展开——行首空白零宽贴 0、段间被剥离空白零宽贴前段末尾、行尾空白保留可落点宽度（沿用历史行为）；只有非空白结构性差异（代码块 / 公式等围栏无围栏标记）才退回旧整行兜底。
- **测试**：`tests/test_callout_nesting.py` 新增 5 条（`align_segments_to_raw` 空白容差、多余前缀空白 / 引用后多余空白的 raw 不变量与光标对齐、嵌套无序列表各形态光标与渲染 spans 宽度一致、点击命中内容位置）；定向回归（光标 / 行内代码 / 引用 / 列表 / 解析 / 格式化 / 提示卡共 237 条）与 `ruff check .` 通过。

### 2026-12-29 新增：提示卡正文行级语法嵌套（快捷键嵌套生效）

- **语法 / 解析**：提示卡正文行（连续的层级 1 引用行）支持嵌套行级语法——标题（`> ## 标题`）、无序列表（`> - 项`）、有序列表（`> 1. 项`）、任务列表（`> - [ ] 任务`）；`line.block_type` 为内层块类型（HEADING / LIST_UO / LIST_O），`segments[0]` 仍保留外层 `QUOTE_PREFIX` 段，`line.raw` / 序列化逐字不变。普通正文行保持 `BlockType.QUOTE`；嵌套引用（层级 2）/ 分隔线 / `[toc]` / 围栏块不参与嵌套，按既有规则处理。
- **上下文刷新（`parser/block.py`）**：`apply_callout_context` 整篇记录 `_CalloutNestedSpec`（块类型 / level / task / checked / 内层前缀 raw / 内容），形态一致时零解析跳过；编辑 / 卡片范围变化 / 扩展关闭时恢复普通引用行。`reparse_line` / `reparse_line_atomic` 经 `apply_callout_body_nested` 在单行重解析后立即保持嵌套形态（编辑态不闪回普通文本）。
- **前缀抽象（`utils/segment_helpers.py`）**：新增 `leading_prefix_segments` / `leading_prefix_len` / `quote_prefix_segment` / `quote_prefix_raw` / `inner_prefix_segment` / `inner_prefix_raw` / `list_indent_px`，统一读取「引用前缀 + 内层标题 / 列表前缀」，替换各处写死的 `segments[0]`。
- **渲染 / 几何**：嵌套任务渲染复选框（`skip_prefix` 跳过行首全部前缀段）、嵌套列表渲染圆点 / 编号、嵌套标题走标题字号与配色；卡片内边距左侧增加列表缩进（`views/_callout.py`），`pixel_layout._block_padding` 同步 `CALLOUT_INDENT + 列表缩进 + TASK_GUTTER` 与右内边距，换行宽度 / 光标 / 命中口径一致；`LineView` 新增 `line_block_sig` memo 触发 prop（等长等段数转换也能刷新），`line_raw_version` 改为 raw 内容哈希。
- **快捷键 / 编辑**：`_line_block_plan` 对提示卡正文保留外层 `> ` 只转换内层块——正文按 `Ctrl+Shift+L` 得到 `> - [ ] 文本`，`Ctrl+1`~`6` / `Ctrl+L` / `Ctrl+Q` 等同样嵌套生效（`Ctrl+Q` 退掉内层前缀回到普通正文）；`_task_toggled_raw` / 任务勾选、列表 Tab/Shift+Tab 缩进、Enter 续行（`_next_line_raw`）、空列表 / 空任务退出、内容首退格、Smart Home / 行首点击兜底均保留引用前缀，不破坏卡片范围。
- **导出**：HTML 导出沿用递归渲染，提示卡内嵌套列表输出标准 `<ul><li>` / 任务复选框结构。
- **测试**：新增 `tests/test_callout_nesting.py`（17 条：解析 / 上下文恢复 / 幂等 / 折叠 / 几何 / LineView 渲染 / 快捷键 / 勾选 / 缩进 / 回车 / 退格 / HTML 导出）；定向测试与 `ruff check` 通过。

### 2026-12-29 新增：窗口最小尺寸下调至 600×320，窄窗口（半屏）自适应

- **最小窗口尺寸**：`bootstrap.py` 抽出 `INITIAL_WINDOW_SIZE` / `MIN_WINDOW_SIZE`，`min_width` 720 → 600、`min_height` 480 → 320（逻辑像素，仍按系统 DPI 放大成物理像素）；原最小宽度 720 大于 2560×1600@200% 与 1920×1080@150% 的半屏宽度 640（逻辑像素），Windows 分屏被最小宽度卡住、贴不上半屏。
- **状态栏精简版**：`views/status_bar.py` 经 `ui.use_page_size` 订阅窗口宽度，窗口 < 720 时切换精简版——只保留侧边栏开关、脏标记、文件名（`expand` + 省略号截断；有状态消息时临时顶替文件名）、行列位置与大纲开关，避免完整版约 700px 的固定内容在窄窗口横向溢出；≥ 720 保持原完整版（尺寸未知/首帧前按宽窗口处理，拖动窗口只在跨阈值时重绘状态栏）。
- **弹层贴窗**：`views/settings_dialog.py`（1040×740）与 `views/recovery_dialog.py`（720×560）改为经 `ui.use_page_size` 按窗口尺寸收缩盒子（四边最少留 16px），半屏窗口下不再裁掉对话框两侧；窗口尺寸未知时维持原默认尺寸。
- **测试**：新增 `tests/test_window_min_size.py`（最小尺寸满足常见半屏尺寸 / 状态栏精简版阈值与真实 App 端到端切换 / 两个弹层盒子随窗口收敛）；`ruff check` 与定向测试通过。

### 2026-12-29 重构：焦点处理（焦点域）彻底梳理——编辑区 / 全局搜索框 / 文档搜索框 / 拆分左右

- **痛点**：焦点在文档搜索框 / 全局搜索框时，文档编辑异常（Backspace 不回退、快捷键失灵）；文档搜索框里 Enter 跳匹配后焦点被拉回编辑器，后续输入跑进文档；拆分 / 对比切到另一侧后键盘仍作用在旧视口。
- **具名焦点域（`views/native_scope.py`）**：`native_focus_hooks(ref, name)` 登记域名 token——`DOMAIN_DOC_SEARCH` / `DOMAIN_DOC_REPLACE`（文档内浮层）、`DOMAIN_GLOBAL_SEARCH` / `DOMAIN_GLOBAL_REPLACE`（侧边栏搜索 / 替换框）、`DOMAIN_SIDEBAR_FILTER`、`DOMAIN_GIT_COMMIT`、`DOMAIN_FILE_RENAME`；新增 `focused_domain` / `foreign_focus_active` / `release_foreign_focus`（清 token + 让最后聚焦的控件失焦），`clear_native_focus` 转为它的别名。同一 ref 下每个输入框独立 token，A→B 焦点切换不会被旧框的 on_blur 误清。
- **按域路由（`views/key_bindings.py`）**：文档搜索浮层专属键（Enter / Shift+Enter / Esc）只在焦点在浮层两个输入框之一时生效（按具名域判定，不再被任意外部输入框或浮层开着但焦点在编辑区的场景误触发）；侧边栏搜索 / 替换框内 Enter=下一个匹配、Shift+Enter=上一个、Esc=交还焦点给编辑器（`_handle_foreign_only`）；浮层开着但焦点已回编辑区时 Esc 先关浮层；其余外部输入框（对话框 / 过滤框 / 重命名框 / Git 提交框）只放行不碰文档的窗口级快捷键。
- **拆分 / 对比左右**：新增 `ActiveActionsRef(get_active_nav)` 取代渲染期按快照选 `nav_ref`——每次按键现查焦点视口（diff > split > 单编辑器）；`get_active_nav` / `on_dirty_change` 改读 `split_editor_ref.current`，`_split_on` / `_split_off` 同步写 ref，切侧后不等重渲染键盘已跟着走。
- **不抢焦点**：`views/editor/_focus.py::_focus_cursor_field` 在 `foreign_focus_active(native_input_ref)` 时直接 return（编辑器新增 `native_input_ref` prop，App 两侧公共 props 下发）——在搜索框里 Enter 跳匹配 / 大纲跳转不再把焦点抢回编辑器；只有「明确要回编辑器」的入口先收回焦点域再聚焦：点击编辑区（`_cursor._on_tap_line` / `_on_tap_doc_end`）、代码块 / 公式 / 表格聚焦（`_fence.on_code_focus` / `on_math_focus` / `on_table_focus`）、`EditorActions.focus_document`（新增 `take_document_focus` 槽位）、App `return_to_editor`、编辑器 `on_editor_focus`（= 清文件树焦点行 + 释放外部焦点域）；源码模式 TextField 补 `on_focus`（与光标框 `on_cursor_focus` 同语义）。
- **不漏清 token**：`_ds_close`（Esc 关浮层）、对话框关闭、侧边栏面板切换（`Sidebar` effect，仅真的换面板时清，避开 Ctrl+Shift+F 同 tick 竞争）均显式 `release_foreign_focus` / `clear_native_focus`；点击搜索结果（`_click_jump`）、点击大纲条目（`_render._outline_jump`）、跨文件搜索点击（`_open_file_and_jump`）跳转后把焦点交还编辑器，搜索框内 Enter 导航则保持焦点在框内。
- **App 装配**：`sidebar_search_ref` 桥接（Sidebar 渲染期写 `{next, prev}`）、`sidebar_search_next/prev`、`return_to_editor`、`on_editor_focus`；`KeyboardEnv` / `FocusRouterEnv` / `SplitEnv` / `EditorContext`（`native_input_ref` / `take_document_focus`）与契约同步。
- **测试**：新增 `tests/test_focus_domains.py`（28 条：具名域原语与 A→B 竞态、按域路由、拆分左右实时解析、程序化光标不抢焦点、点击收回焦点域，以及真实 App 端到端：Ctrl+F 搜索框持焦→Enter 跳匹配不丢焦点→点击编辑区收回、Esc 关浮层释放、全局搜索框具名域、搜索框 Enter 逐条跳转）；更新 `test_key_bindings`（浮层输入框改用具名域）、`test_cursor_tap_routing` / `test_split_editor` mock ctx 补新字段、`test_render_memo` 大纲回调新鲜度改为对齐 OutlinePanel 的 `on_jump_to_line` prop（App 传的是跳转 + 还焦点包装）。

### 2026-12-28 修复：鼠标拖选涉及代码块等围栏块时 Ctrl+X 剪切 / 删除 / 回车无效

- **根因**：`views/editor/_outward.py` 的 `handle_outward_cut` / `handle_outward_delete` / `handle_outward_enter` 遇选区覆盖围栏块（代码块 / 表格 / 公式 / TOC）时调用 `range_hits_fence` 直接 return，剪切既不复制也不删除；且 `_compute_delete_result` 只按 raw 偏移拼首尾行，会把半截围栏拼进相邻段落。
- **修复**：删除决策 `_compute_delete_result`（`views/_editor_helpers.py`）改为围栏端点整块吸附（起点 0 / 终点 `len(raw)`），与选区高亮 `_build_highlight_map`、复制 `extract_outward_text` 的整块口径一致；合并行原本是围栏块时由 `_outward.py::_apply_delete_result` 用 `parse_markdown` 重建新行（`reparse_line_atomic` 不会把 CODE/MATH/TABLE 转回普通块），纯文本文档通过 `fence_atomic=False` 保持普通 raw 切片。移除已无用的 `range_hits_fence`。
- **拖选一致性**：`handle_outward_cut` 复制整块围栏后删除选区（单次历史），删除 / 回车 / 粘贴覆盖围栏块均可用；`select_all`（Ctrl+A）不再跳过首尾围栏块；Tab 缩进 / 行内格式 / 选区工具条维持跳过围栏块的既有行为。
- **测试**：`tests/test_code_block_selection.py` 改写围栏选区语义为“整块原子删除”，新增删除决策端点吸附 / 始末围栏合并行重建 / 整块删除 / 正反向剪切 / 回车 / Ctrl+A 包含围栏 / 纯文本切片用例；`ruff check .` 与定向测试（264 passed）通过。

### 2026-12-28 新增：文档内文本替换（Ctrl+H）与全局替换分流（Ctrl+Shift+H）

- **文档内替换浮层（Ctrl+H）**：`views/floating_search.py::FloatingSearch` 新增可展开的替换行（替换输入框 + 替换当前 / 全部替换紧凑按钮，`replace_open` / `replace_text` / `focus_target` 受控 props）；Ctrl+H 打开浮层并展开替换行（未打开时聚焦搜索框，已打开时聚焦替换框，Ctrl+F 回到纯搜索态）。
- **替换计算纯函数**：`views/doc_search.py` 新增 `expand_doc_match` / `build_doc_replacements`（正则模式同时支持 `$N` 与 `\1` 反向引用，非法匹配回退字面量），与编辑器替换闭包 `views/editor/_replace.py` 的 `replace_match_in_doc` / `replace_all_in_doc` 对接；App 经 `get_active_nav()` 路由到焦点视口（单编辑器 / 拆分 / diff 统一），`doc_search_revision` 信号保证替换后浮层计数与高亮即时刷新。
- **快捷键分流与冲突处理**：新动作 `doc_replace` 默认 `Ctrl+H`（文档内替换），`toggle_replace_bar` 默认改为 `Ctrl+Shift+H`（侧边栏全局搜索替换栏，与 `Ctrl+Shift+F` 成对）；`replace_current`（Alt+Enter）/ `replace_all`（Ctrl+Alt+Enter）在浮层替换行展开时优先作用于文档，否则回退侧边栏替换面板。原 `format_highlight`（`==高亮==`）默认键位由 `Ctrl+Shift+H` 让位并调整为 `Ctrl+Alt+H`（菜单 / 文档同步）。
- **菜单与文案**：`views/global_menu.py` 编辑菜单区分「查找 Ctrl+F / 替换 Ctrl+H / 全局查找 Ctrl+Shift+F / 全局替换 Ctrl+Shift+H」；侧边栏替换栏 tooltip、设置注释、README 快捷键表同步更新。
- **测试**：新增 `tests/test_doc_replace_overlay.py`（真实 App 端到端：单次替换 / Alt+Enter / 全部替换 / 单次撤销还原 / 正则反向引用 / 无匹配无副作用）、`tests/test_doc_search.py` 新增替换计算纯函数用例；更新快捷键、高亮、侧边栏聚焦与分发一致性用例；`ruff check` 通过。

### 2026-12-28 新增：日期 / 日期时间底色独立开关（设置 → 编辑 → 日期底色）

- **设置项**：`config/settings.py::DEFAULT_SETTINGS` 新增 `date_highlight` / `datetime_highlight`（默认开启）；键名映射唯一真相为 `utils.date_syntax.DATE_HIGHLIGHT_SETTING_KEYS`，设置面板「日期底色」卡片提供两个独立开关（含 `2026-12-27` / `2026-12-27 14:58:42` 示例说明），旧 `settings.json` 缺键自动补默认值。
- **配置模型**：`utils/date_syntax.py` 新增 `DateHighlightConfig` / `date_highlight_from_settings` / `active_date_highlight` / `set_active_date_highlight` / `date_highlight_signature`（与 `parser.options` 扩展语法同一模式，非布尔值回退默认开启）；`iter_date_runs` 支持按配置过滤类别（只开日期时日期时间整体不高亮）。
- **渲染与失效**：`MarkdownEditor` 渲染期按 `settings` 同步生效配置；`LineView` / `TableView` 新增 `date_highlight_sig` memo 失效 prop（由 `_render.py` 计算并逐行/逐表下发），切换开关即时重渲染、不改源码与排版宽度。
- **测试**：`tests/test_date_highlight.py` 新增配置映射 / 签名 / 分类过滤 / 显式及生效配置渲染 / 设置面板开关 / 真实 App 端到端即时切换（26 passed）；全量测试与 `ruff check` 通过。

### 2026-12-28 新增：日期 / 日期时间浅蓝底色

- **识别口径**：新增纯函数模块 `utils/date_syntax.py`（`DATE_TIME_RE` / `iter_date_runs`），识别 `YYYY-MM-DD` 与 `YYYY-MM-DD HH:MM:SS`（兼容 ISO `T` 分隔），约束月/日/时分秒范围与数字边界，输出长度守恒的 `(片段, 是否日期)` 序列。
- **主题 token**：`styles.py::Colors` 新增 `date_bg`（亮色 `#E8F2FE` / 暗色 `#1B2A3E`），亮/暗主题随主题切换。
- **纯装饰渲染**：`views/segment_view.py` 新增 `decorate_date_spans`（保留 `data` / `on_click` / `tooltip`，幂等），接入 `raw_to_visible_spans`、`views/_spans.py::spans_with_selection` 与 `views/table_view.py::_render_cell_spans`；不改文本内容与长度，像素测量 / 光标偏移不受影响；已有底色（行内代码 / 公式 / `==高亮==` / 选区 / 搜索命中）优先级更高，不被覆盖。
- **类型注解**：`_wiki_piece_style` 的 `colors` 由 `object` 收紧为 `Colors` 并移除 `type: ignore`；`_click_activate` 事件参数明确标注。
- **测试**：新增 `tests/test_date_highlight.py`（识别边界 / 浏览态与激活态 / 粗体 / 既有底色优先 / 选区 / 幂等 / 亮暗 token / 表格单元格）；`ruff check` 通过，全量 `3013 passed, 2 skipped`。

### 2026-12-28 测试清理：移除冗余样板与失效断言，复用测试辅助

- **共用夹具辅助**：`tests/harness.py` 新增 `Ref` 与 `texts()`，替换 8 个测试文件中重复的 `_Ref` 桩类与 7 个文件中的 `_texts()` 文本提取函数。
- **移除冗余/失效测试**：删除与 `test_sidebar_file_tree.py` 重复的 3 条 `collect_text_paths` 用例（补充嵌套/空树用例到 file_tree）；删除未被引用的 `_flat_names` / `_line_at` / `run_all` 死辅助；修复 `test_event_guard.py` 两处漏写 `assert` 的空表达式断言；强化 `test_boot_smoke.py::test_editor_actions_published`：通过 Ctrl+/ 切换源码模式并断言状态栏文案；消除 52 个测试文件中的 `if __name__ == "__main__"` 手动运行样板与 128 个文件中已被 `pyproject.toml` 的 `pythonpath` 覆盖的 `sys.path.insert` 样板。
- **修复环境相关失败**：`test_plain_text_docs` 改为断言代码块头部的语言文本值与复制/折叠 tooltip（不再依赖已变更的语言选择器 tooltip）；`test_table_view_native` 仅在 `uv.lock` 存在时纳入依赖检查。
- **注释清理**：更新 `test_sidebar_search` / `test_sidebar_file_tree` 中已迁移模块的过时路径与兼容措辞，清理 `test_autosave` / `test_extended_syntax` / `test_native_markdown` / `tests/harness.py` 等处的历史兼容说明；`ruff check .` 全仓通过。

### 2026-12-28 重构：清理旧版本兼容代码与重复实现（面向开发阶段）

- **移除历史兼容层**：删除旧索引库 `ALTER TABLE` 补列迁移（`knowledge/db.py`）；移除旧版快捷键迁移 `_migrate_shortcuts` / `shortcuts_schema`（`config/settings.py`，同步删除 `tests/test_shortcuts_migration.py`）；移除 `RenderedLine._on_pan_start` 的旧回调回退、侧边栏拖拽载荷的旧单路径字符串兼容、`force_save_doc` 的同步 handler 兼容包层（默认实现改为协程 no-op，`page.run_task` 直接调度）；清理 `Note.kind` 的空值兜底。
- **复用 Wiki 语法原语**：`utils/wiki_syntax.py` 提升为唯一解析原语（`WIKI_LINK_RE` / `TAG_RE` / `BLOCK_SUFFIX_RE` / `parse_wiki_inner` / `clean_tag_name`），`knowledge/parser.py` 删除重复正则与解析函数；统一换行/BOM 归一化。
- **收拢重复逻辑**：`services/search.py` 抽取 `_spans_in_raw` / `_read_search_lines`，消除当前文档 / 单文件 / 索引多词行匹配的三份重复；`services/knowledge_service.py` 合并出链构造循环、去掉内部 helper 的多余参数传递；`views/link_panel.py` 合并嵌入/待建胶囊为 `_chip`，并修正空 `Container` 占 `Row/Column` 间距槽的布局问题。
- **代码规范**：源码层 `ruff check src` 全绿（补齐 `zip(strict=True)`、`contextlib.suppress`、集合解包、排序 `__all__` / import 等）。

### 2026-12-28 修复：有 `[toc]` 目录时 `[[` 候选弹层位置偏（少算目录高度）

- **根因**：弹层纵向锚点 = `content_padding_top + estimate_line_offset(cursor_li) - scroll`，行偏移来自 `line_heights_ref`（实测高度缓存，目录卡片走 `on_size_change` 上报）。换行宽度 / 行数 / 折叠集变化时 `reset_line_heights()` 会把整张缓存清空，而 Flutter 的 `on_size_change` 只在尺寸**变化**时才再上报 —— 尺寸只由内容决定的目录卡片清空后再也收不到上报，估算退回「单行占位高」（~29.6px，实际卡片 ~200px+），它下方所有行的偏移都少算了一整个目录高度。
- **修复**：`views/editor/_scroll.py` 新增按内容签名的岛屿实测高度记忆 `_ISLAND_HEIGHT_MEMO`（`_island_height_key`：TOC = 字号 + 条目数，MATH = 源码 + 字号 + 换行宽度）；`on_line_size_change` 上报时同步记一份，`_estimate_line_height` 的 TOC / MATH 分支优先取它，估算 memo 指纹也带上该值（实测到位后不会读到旧占位值）；`reset_line_heights` 不再把它清掉。
- **测试**：`tests/test_scroll_extent.py` 新增 `test_toc_measured_height_survives_line_heights_reset` / `test_toc_height_key_tracks_entry_count`；`tests/test_completion_interaction.py` 新增 `test_popup_position_counts_toc_height_after_layout_reset`（实测 260px 目录 → 行数变化清缓存 → 弹层 top 不变）。

### 2026-12-28 修复：`[[` 候选弹层显示的文字与输入不符

- **根因**：`KnowledgeService.note_choices()` 把笔记的 H1 标题当 `label`（展示名），`insert` 才是文件名。输入 `[[人` 命中 `人生指南.md`，弹层却显示该笔记的 H1「1、搞钱」——看起来与输入毫无关系；Tab 用的是 `insert`，所以插入结果是对的。
- **修复**：`services/knowledge_service.py` 笔记候选 `label = insert`（展示名 = 会插入的笔记名），`detail` 仍为相对路径；标签候选不变（`#知识库` 与输入前缀一致）。
- **测试**：`tests/test_knowledge_service.py` 更新 `test_note_choices` 断言；`tests/test_completion_interaction.py` 新增 `test_popup_label_matches_typed_prefix_not_heading`（输入 `[[人` 显示 `人生指南` 而非 H1 标题）。

### 2026-12-28 修复：补全弹层激活后 Backspace / Esc 失灵

- **可见性闸门去掉上界（`completion_trigger`）**：键入新字符的那一帧，state 里的 `context.end` 还是上一帧的旧光标；原先判 `start <= offset <= end`，新字符落键瞬间就被判「已离开语法」→ `completion_active` 变 False、弹层闪一下：这期间 **Esc 落回常规分支（关不掉弹层）、Tab 变成缩进**。现只卡下界 `offset >= context.start`（上界交给 `_refresh_completion` 用最新文本重检）。
- **Esc / 失焦关闭后「钉住」**：`completion_cancel` 记下被关掉的触发点 `(行身份, 触发上下文)` 到 `completion_dismissed_ref`，`_refresh_completion` 命中同一触发点不再自动弹出——否则 Esc 之后文档再动一下（如输入法取消组合态撤回刚敲的字 → on_change → 刷新 effect）弹层又被弹回来，看起来像「Esc 关不掉」；继续输入（前缀 / 区间变化）后补全恢复。`_apply` 确认后清除该记录。
- **Esc 兜底通道**：`_key.py::_on_key_down` 在组件级 KeyboardListener 上也处理一次 Escape（`ctx.completion is not None` → `completion_cancel`）——若页面级 KeyDispatcher 被焦点域门控（外部输入域 token 残留）拦下，弹层仍能关掉。
- **补全候选读取加保护 + 日志**：`_refresh_completion` 取候选包 try/except，索引服务异常时打 `warning` 并关闭弹层（Flet 的 effect 异常只发给客户端、**不写日志**，原先会静默卡在旧状态）；`_completion.py` 增加 `logging`：关闭（Esc/失焦）/ 确认插入记 info，候选刷新记 debug。
- **契约 / 上下文**：`_context.py` 新增 `completion_dismissed_ref`；`_contracts.py` 同步 `CompletionEnv` / `KeyEnv`。
- **测试**：`tests/test_wiki_syntax.py` 增 `test_cursor_just_past_context_end_stays_active`（滞后 state 仍算补全中）；`tests/test_completion_interaction.py` 增 `test_escape_dismissal_is_sticky_until_trigger_changes`（Esc 后同一触发点不弹回、继续输入恢复）。

### 2026-12-28 修复：语法补全弹层不跟手 / 弹层在时无法编辑其它区域

- **弹层跟随光标**：`views/editor/_scroll.py::_on_scroll` 补调 `refresh_completion_position()`（与选区悬浮工具条同一套「滚动 → 重算坐标」口径）——弹层坐标含 `- scroll_offset`，滚动只写 ref 不重渲染，原先滚轮 / 自动滚屏后弹层停在旧坐标。`views/editor/_completion.py` 新增 `completion_visible_ref`（弹层不可见时零开销返回），不做时间节流（一次大幅滚动后没有后续事件补，节流会丢掉最后位置）。
- **弹层不阻塞其它编辑**：新增 `completion_trigger(ctx)` 作为唯一可见性闸门（无状态 / 源码模式 / **选中文本（outward_sel）** / 光标不在可编辑行 / **光标离开触发区间 `context.start..context.end`** / 行身份失配 → 不显示）；`_actions.completion_active` 改用它，**弹层隐藏时 ↑/↓/Tab/Esc 立刻交还编辑器**（原先「弹层已隐藏但按键仍被吃掉」）。`_refresh_completion` effect 依赖加入 `outward_sel`，选中文本 / 光标离开语法即清状态。
- **失焦即消失且不再弹回**：`_raw_mode.on_blur` 置 `cursor_focused_ref=False` 并 `completion_cancel()`；`_refresh_completion` 在未聚焦期间不再重新弹回（失焦会清空 `cursor_field_value` 触发该 effect，原先会立刻弹回来）。`on_cursor_focus` 与 `handle_char_input`（正在输入 = 必然聚焦）把该 ref 置 True，聚焦事件丢失也能恢复。
- **候选项按下即确认**：`views/completion_popup.py` 候选项由 `on_click` 改 `on_tap_down`——按下瞬间 Flutter 的 TextField 失焦、弹层随即收起，等松手的 click 控件已不在树上。`completion_pick` 在 state 已被失焦清空时回退到渲染期快照 `completion_ref`（`_apply` 成功后清空，防重复插入）。
- **契约**：`_contracts.py` 同步 `CompletionEnv` / `ScrollEnv` / `RawModeEnv` / `CursorEnv` / `ActionsEnv`；`_context.py` 新增 `completion_tick` / `completion_visible_ref` / `completion_ref` / `cursor_focused_ref` 与 `refresh_completion_position` 槽位。
- **测试**：新增 `tests/test_completion_interaction.py`（6 条：输入过滤+跟随、滚动重算、失焦隐藏且不弹回、失焦后按下仍插入、点击其它行关闭、失焦后再输入可恢复）；`tests/test_wiki_syntax.py` 新增 `TestCompletionGate`（选区/离开语法/滚动 tick/失焦快照 pick）。

### 2026-12-28 修复：语法补全弹层不跟随光标 / 候选不随输入更新

- **根因**：编辑器在 IME / 连续键入期间不逐字更新 `cursor_off` state（避免打断 IME 组合态），实时位置只在 `cursor_ref.current.base`；补全检测与弹层定位原先读取滞后的 state，导致输入 `[[张` 后仍按旧偏移算候选与坐标。
- **修复**：`views/editor/_completion.py` 新增 `live_cursor_offset(ctx)`，`completion_popup_props` 与编辑器 `_refresh_completion` 统一读取实时光标偏移；effect 依赖加入实时偏移与 `cursor_field_value`，输入内容 / 候选列表 / 弹层坐标逐字同步更新。
- **测试**：`tests/test_wiki_syntax.py` 新增 `TestLiveCursorOffset`（滞后 state + 实时 ref 场景下检测前缀、弹层坐标与行失配隐藏）。

### 2026-12-28 新增：知识库接入 UI（索引全局搜索 / 反链出链面板 / 语法补全与渲染）

- **全局搜索走知识库索引**：侧边栏「搜索文件夹」在非正则模式下改走 `services/knowledge_service.py` → FTS5 检索命中笔记，再仅对命中文件做行级定位与高亮（新增 `services.search.split_search_terms` / `search_terms_in_file`）；区分大小写 / 整词在命中文件行级筛选生效，正则模式保留原逐文件扫描回退；文档内搜索（Ctrl+F）维持原方案不变。
- **快捷方式与文本文件纳入索引**：`Note` 新增 `source_path`（.lnk 指向的目标绝对路径）与 `kind`（markdown / text）；`IndexManager` 扫描全部可编辑文本文件与指向可编辑文本的 `.lnk`（失效快捷方式不索引），仅 Markdown 解析双链 / 嵌入 / 标签，`.lnk` 内容取自目标且链接可按快捷方式名 / 目标文件名解析；旧库启动时自动 `ALTER TABLE` 补列；全文检索命中附 `open_path`，点击直接打开目标文件。
- **右侧面板三页签（大纲 / 反向链接 / 出链）**：`OutlinePanel` 头部新增三段式页签；反向链接来自索引（含嵌入项与来源行摘录），出链按当前编辑器正文实时解析（未保存编辑也即时反映，`KnowledgeService.outgoing_from_text`），未解析目标以「待建」警示色展示；点击条目打开对应文件并跳转行；空态 / 未打开文件夹给出下一步提示（`views/link_panel.py`）。App 向 `OutlinePanel` 传入 `file_path / vault_root / on_open_file_and_jump / fs_version`。
- **语法输入补全**：`knowledge/completion.py`（上下文检测 `[[` / `![[` / `[[笔记#` / `#标签`、候选过滤、插入文本构造）+ `views/editor/_completion.py`（弹层定位、上下选项 / Tab 确认 / Esc 取消 / 点击确认）+ `views/completion_popup.py`（浮层视觉）；`KeyDispatcher` 在弹层激活时优先消费 ↑ / ↓ / Tab / Esc，不拦截 Enter；插入后自动闭合 `[[...]]` / `![[...]]`，标签末尾补空格；补全候选来自索引缓存（笔记标题 / 标签 / 目标笔记标题）。
- **Wiki 语法渲染**：新增 `utils/wiki_syntax.py`（长度守恒的片段切分，与像素测量 / raw→flat 映射共用 `split_seg_for_display`）；浏览态折叠 `[[ ]]` 标记、别名链接只显示别名、嵌入轻底色、标签胶囊底色、链接 / 标题悬停 tooltip；编辑态（光标在段内）显示完整源码且括号灰化。
- **测试 / 文档**：新增 `tests/test_knowledge_service.py`、`tests/test_wiki_syntax.py`、`tests/test_outline_links_panel.py`；更新 `test_knowledge_index.py`（文本文件索引 / 无语法解析）、`test_editor_contracts.py`（`CompletionEnv` 契约）、`test_flat_design.py`（浮层白名单）；`AGENT.md` 同步。

### 2026-12-28 新增：知识库索引（SQLModel + SQLite / FTS5）

诉求原文：「将原有的「纯文本扫描式」知识库能力，重构为基于 SQLModel + SQLite 的索引化方案，完整支撑双向链接、内联标签、内容嵌入语法，并将全文搜索从「逐文件遍历匹配」升级为「SQLite FTS5 全文索引检索」。」

- **内容与索引彻底分离**：新增 `knowledge/` 包，原始 Markdown 是唯一真值，索引库固定为 `<软件根>/data/index.db`（`_paths.data_dir()` / `knowledge_db_path()`，不落在打开的笔记目录内），删库可随时 `rebuild()` 重建；索引过程只读文件，绝不修改原笔记（测试断言字节与 mtime 不变）。
- **数据层 `knowledge/db.py`**：SQLModel 表 `Note`（`relative_path` TEXT UNIQUE、`file_name`、`title`、`file_hash`(SHA-256)、`modified_at` REAL、`indexed_at` REAL、`size`）、`Link`（来源 / 解析目标 `target_id` / 目标名与归一化 key / `heading` / `block` / `alias` / 行号）、`Embed`、`Tag`（`(note_id, name)` 唯一）；每条连接开启 `journal_mode=WAL`、`foreign_keys=ON`、`synchronous=NORMAL`、`busy_timeout`；FTS5 虚拟表 `notefts(title, body)`，`unicode61` 分词器配合 `segment_text` 逐字切分中文/日文/韩文词元，支持任意长度中文子串检索。
- **解析器 `knowledge/parser.py`**：纯函数 `parse_note`；支持 `[[笔记名]]`、`[[笔记名#标题]]`、`[[笔记名#^区块]]`（兼容 `[[笔记名^区块]]`）、`[[笔记名|显示别名]]`（Obsidian 约定：竖线左侧目标、右侧别名）、`![[笔记名]]`、`![[笔记名#标题]]`、`#标签`、`#父标签/子标签`（拒绝纯数字 `#2026`、`##标题`、`C#`、URL 锚点、Markdown 链接地址与 HTML 属性里的 `#`）。解析前屏蔽 YAML frontmatter、围栏代码块（``` / ~~~ 与缩进代码块）、行内代码（等长反引号，可跨行）、HTML `<!-- -->` 与 Obsidian `%% %%` 注释、反斜杠转义；屏蔽保留换行，行号与原文一一对应；首个 H1 作为标题。
- **索引管理 `knowledge/index_manager.py`**：`index_file` 单文件增量（大小 / mtime 快速跳过 → 哈希比对 → 仅变更重解析，单事务整体替换 Note/Link/Embed/Tag/FTS 行）；`remove_file` 级联清理并把指向它的链接重置为未解析；`sync` 全库增量（新增 / 修改 / 删除，逐文件 SAVEPOINT 隔离失败）；`rebuild` 清空后全量重建作为兜底；`handle_change` 为 watchdog 回调预留接入点。链接按 Obsidian 规则解析：归一化（正斜杠 / 去 `.md` / casefold）→ 完整相对路径精确匹配 → 文件名匹配（同名取最短路径）；指向未创建笔记的链接保留 `target_id=NULL`（「待建」），目标出现后自动回填。
- **查询层 `knowledge/query.py`**：`search_notes` 走 FTS5 `MATCH` + `bm25(title×8, body×1)` 排序，支持多词 AND、双引号精确短语、非引号词前缀匹配，命中按需读原文件生成行号与上下文摘要（索引库不保存原文；代码块 / 行内代码 / 注释内容在全文检索中可搜到）；结构化查询 `backlinks`（可含嵌入）、`outgoing_links`、`unresolved_links`、`tags` / `note_tags` / `notes_by_tag`（支持层级子标签）/ `tag_tree`、`list_notes`、`get_note_by_path`、`stats`。
- **性能**：1000 篇笔记测试库下全文检索约 3–6ms/次（含摘要读取），未变更 `sync` 约 36ms，单文件变更同步约 42ms，全量重建约 5.4s。
- **测试 / 文档**：新增 `tests/test_knowledge_parser.py`（45 项）、`tests/test_knowledge_index.py`（23 项）、`tests/test_knowledge_query.py`（25 项）、`tests/test_knowledge_perf.py`（1000 篇性能冒烟）；`pyproject.toml` 新增 `sqlmodel` 依赖；`AGENT.md` / `.gitignore`（忽略 `/data/`）同步更新。

### 2026-12-28 新增：扩展语法「提示卡」（GitHub Callout，`> [!NOTE]`）

诉求原文：「参考图中的样式、GitHub的相关效果，实现扩展语法：提示卡……包括以下五类：NOTE / TIP / IMPORTANT / WARNING / CAUTION……类型后面跟 `-` 表示默认折叠。点击标题展开——展开与收起只是阅读时的状态，文件内容保持原样。」

- **语法**：引用块首行写 `> [!note]`（大小写不敏感；五种 `note` / `tip` / `important` / `warning` / `caution`），其后连续的层级 1 引用行是卡片正文；`[!tip] 标题` 的后续文字即自定义标题（缺省用类型名 Note / Tip / Important / Warning / Caution）；`[!warning]-` 紧跟 `-` 表示默认折叠。非引用块首行 / 非五种类型 / 嵌套引用 / 代码块内均按普通引用或原文保留；提示卡只是渲染语义，行 `raw` / 块类型 / 序列化完全不变。
- **纯语法模块** `callout.py`：`parse_callout_header` / `format_callout_header` / `CALLOUT_KINDS` / `CALLOUT_LABELS`；折叠状态换算 `resolve_collapsed`（过期翻转记录随 `-` 标记变化自动失效）/ `toggle_collapsed_state`；整篇收起视图 `collapse_view` / `effective_collapsed` / `is_hidden_callout_body`（光标进入正文自动展开、对比视图 / 搜索命中强制展开）；几何口径 `callout_outer_padding` / `callout_total_padding`。
- **解析上下文**：`parser/block.py::apply_callout_context`（缓存签名 = uid 元组 + raw 元组 + 开关）整篇刷新行字段：首行 `callout_role="header"` / `callout_kind` / `callout_title` / `callout_fold` / `callout_header_uid` / `callout_owner` / `callout_end` / `callout_last`，正文行 `role="body"`；编辑任意行（改 `[!type]` / 插删引用行）后在编辑器每次渲染前重算；`parse_markdown` / `reparse_document` 同步调用。
- **渲染**：`views/_callout.py` + `views/_block_frame.py` → 类型浅色底 + 左侧 4px 类型强调条 + 6px 圆角 + 内侧 padding 的连续卡片（行间无透明缝；首行 / 末行圆角与外侧 8px 透明间距）；标题行非激活态渲染图标 + 类型色标题 + 折叠箭头（`callout_collapsed` 控制箭头 / 底部圆角），激活态（光标进入）/ 搜索命中 / 向外选区回退普通文本路径显示 `[!type] 标题` 源码；正文行仍由 LineView 正常渲染（完整行内 Markdown 与编辑能力不变）。
- **配色**：`styles.py` 亮 / 暗主题新增 `callout_accent` / `callout_bg`（蓝 / 绿 / 紫 / 橙 / 红）与 `callout_accent_color` / `callout_bg_color`。
- **交互**：`views/editor/_callout.py::build_callout`（`on_callout_toggle` 装配槽）——可折叠卡片点击标题切换展开 / 收起，只改 `callout_flips` 阅读状态（不 push_history、不标脏、文件不变）；收起时若光标在正文里先退出编辑并清除选区；不可折叠卡片点击标题进入该行源码编辑。
- **布局 / 测量**：隐藏的正文行在装配层跳过、高度估算 0、`LineLayoutCache.zero_height` 同口径；`_hidden_callout_sig` 加入 `reset_line_heights` 失效依赖；收起 / 展开即重算高度缓存。`_block_padding` 提示卡行返回 `callout_total_padding` 与左缩进 15；新增 `_line_wrap_width`（左缩进 + 右内边距）统一全部换行宽度入口（`line_view` / `rendered_line` / `pixel_layout` / `cursor` / `navigation` / `scroll` / `selection_toolbar`）。
- **扩展语法开关**：`MarkdownExtensions.callout`（`markdown_callout`，默认开启）；设置 → 编辑 →「扩展语法」新增「提示卡」开关；关闭后不识别提示卡（按普通引用 / 字面导出），签名扩展为 4 位（`15` = 全开）。
- **HTML 导出**：GitHub 风格 `<div class="markdown-alert markdown-alert-{kind}" data-callout="{kind}">` + `<p class="markdown-alert-title">标题</p>` + 正文；折叠卡片附加 `markdown-alert-folded` 与 `data-collapsed="true"`；导出 CSS 自带亮 / 暗主题提示卡样式；开关关闭时退回普通 `<blockquote>`。
- **测试 / 文档**：新增 `tests/test_callout_syntax.py`（26 项：语法 / 上下文 / 折叠 / 几何 / LineView / MarkdownEditor 端到端 / 导出 / 设置）；`tests/test_extended_syntax.py` 同步新增 `callout` 键 / 签名 / 设置开关断言；README / AGENT / docs 站点内容更新。
### 2026-12-28 重构：自定义文本对齐改用 HTML `<div align="…">` 格式

诉求原文：「彻底重构自定义文本对齐语法的支持，采用HTML的格式（完全去除现有的 :<居左显示的文字<: 形式的对齐）语法相关的内容与解析逻辑，面向开发阶段的代码设计，去除所有为旧版本的兼容、冗余元素。HTML支持逻辑如下：1、HTML标准格式为：<div align="xxx">，对齐能力覆盖 center / left / right 三种，大小写不敏感；当改动到文本对齐方式（比如：选中文本后的弹出的悬浮工具栏）时，配置文本段为HTML格式对齐」

- **语法**：块级对齐容器改为标准 HTML `<div align="left|center|right|justify">` … `</div>`（标签名 / 属性名 / 属性值大小写不敏感，属性值支持双引号 / 单引号 / 无引号）；完全移除旧 `:::` 冒号围栏与更早的 `:<…<:` 行内标记相关解析逻辑；按标准 HTML 标签栈嵌套配对，未配对标签按普通文本保留；围栏代码块 / 公式 / 元数据内不解析。
- **对齐能力**：保留 `left` / `center` / `right` / `justify` 四种（两端对齐沿用原有字距分摊渲染：非末视觉行按字形均摊额外字距 `letter_spacing_extra`，末行保持左对齐）。
- **解析 / 模型**：`text_align.py` 重写为 HTML 标签解析（`parse_align_open_tag` / `parse_align_close_tag` / `format_align_open_tag` / `resolve_align_states`）；`BlockType` / `SegType` 改为 `ALIGN_DIV`，移除 `align_colons` 字段；`apply_text_align_context` 整篇刷新内容行 `text_align` 与标签行 `align_role` / `align_kind` / `align_empty` / `align_partner`。
- **交互**：选区悬浮工具条四个对齐按钮（左 / 右 / 两端 / 居中）；顶层选区包裹为 `<div align="…">` … `</div>`，再次点击取消整块，切换对齐改写开头标签 align 并把闭合标签规范化为 `</div>`；选区跨容器边界安全跳过；快捷键 `Ctrl+Alt+L/R/J/E`。渲染态保留原有交互：标签行不占行、首内容行左侧对齐槽显示轻量图标，点击图标 / 进入标签行成对展开源码，离开收回。
- **导出**：HTML 导出输出标准 `<div align="…">` 嵌套容器；pandoc 预处理把 HTML 标签改写为 `::: {style="text-align:…"}` / `::: `；关闭 `markdown_text_align` 开关时原样保留字面 HTML；同时移除不再需要的 `-fenced_divs` 禁用逻辑。
- **测试**：`tests/test_text_align_syntax.py` 重写（56 项）覆盖标签解析 / 大小写 / 嵌套 / 上下文 / 布局（含两端对齐字距）/ 工具条 / 导出；`tests/test_html_image.py` 组合用例同步更新。

### 2026-12-28 重构：图片尺寸改用 HTML `<img>` 格式 + 完整图片交互

诉求原文：「彻底重构图片扩展语法的支持，采用HTML的格式（完全去除现有的 ![图片大小使用示例|200x100](./images/xx.png)）语法相关的内容与解析逻辑，面向开发阶段的代码设计，去除所有为旧版本的兼容、冗余元素。」

- **语法**：图片源码支持原生 Markdown `![alt](url)` 与 HTML `<img src="…" alt="…" width="…" height="…">`；移除旧 `![描述|宽x高](url)` 解析、`image_size_syntax.py` 与 `markdown_image_size` 扩展开关（扩展签名收回 3 位）。
- **解析 / 导出**：`html_image.py` 是 HTML 图片解析、格式化与显示尺寸换算的唯一真相；行内 `<img>` → IMAGE 段（width/height 写入 `image_width`/`image_height`）；HTML 导出规范化 `<img … />`；pandoc 预处理把 HTML 图片改写为 `![alt](src){width=… height=…}`；粘贴 HTML 图片保留宽高。
- **交互**：新增 `views/image_view.py`（`ImageView` 组件）——悬停右上角「放大 / 编辑源码」按钮；单击激活选中态（2px 边框 + 8 个缩放手柄 + 尺寸标签）；四边手柄单方向改宽/高、四角手柄双向改宽高；松手通过 `on_image_resize` 提交一次，把 Markdown 图片改写为 HTML `<img … width="…" height="…">`，已 HTML 图片原地更新；再次单击图片内部 / 双击弹出预览弹窗；光标进入图片所在行（移动到图片左右）显示源码；「编辑源码」按钮进入源码显示。
- **编辑器状态**：`selected_image = (行身份 uid, 段下标)` 跨图片互斥，点击正文 / 光标进入编辑行时清除；悬停 / 拖拽中间态留在组件局部 state，拖拽过程只重渲染图片、不逐帧重解析文档。
- **测试**：新增 `tests/test_html_image.py` 覆盖解析 / 格式化 / 尺寸换算 / 拆分 / 导出 / pandoc / 渲染 / 交互组件 / 工厂提交；`tests/test_extended_syntax.py` 同步移除图片大小扩展开关断言。

### 2026-12-27 修复：图片大小语法比例不一致时不再占据超出图片的空白区域

诉求原文：「修复BUG：图片设置为较小尺寸后，在界面中仍占据较大的显示区域」

- **根因**：同时指定宽高时直接按指定宽高建控件，再以 `fit=CONTAIN` 居中绘制。原图 375×399 写 `![test|100x510](…)` 时可视图片只有 100×106，控件却仍占 100×510，上下多出近 400px 空白（`512x100` 则左右大块空白）。
- **修复**：`compute_image_display_size` 同时指定宽高时把宽高当作**显示范围**，按原图宽高比等比缩放到刚好装入其中，控件宽高与可视图片等大（比例一致时仍精确为该宽高）；自然尺寸读不到时保留指定值。
- **测试**：`tests/test_image_size_syntax.py` 增补比例不一致时的尺寸与控件宽高断言（渲染区域 = 可视图片区域）。

### 2026-12-27 新增：图片大小扩展语法（`![描述|宽x高](地址)`）

诉求原文：「配置扩展语法：图片大小语法：在图片语法里的描述区域结尾添加图片大小控制单元|宽度数字x高度数字，类似于 ![图片描述|200x100](图片地址)，如果只想指定宽度，高度按图片大小比例变化，可以写成 |宽度数字x_；如果只想指定高度，宽度按图片大小比例自动变化，可以写成 |_x高度数字」

- **语法**
  - `![图片大小使用示例|200x100](./images/xx.png)` → 宽 200、高 100；
  - `![只指定宽度|200x_](./images/xx.png)` → 宽 200，高度按原图宽高比自动变化；
  - `![只指定高度|_x100](./images/xx.png)` → 高 100，宽度按原图宽高比自动变化；
  - 写法非法（两边都是 `_`、非正整数、大写 X 等）时整段保留为描述文本，不改变图片尺寸。
- **渲染与编辑**
  - 渲染态图片按指定尺寸显示（指定一边时用 `utils/image_size` 读原图宽高换算另一边；两边都指定时以指定宽高为显示范围、按原图比例等比装入，不留空白区域；原图不可读时交给控件按比例布局）；
  - 尺寸控制单元从 alt / tooltip 中剔除，但在源码态与图片段 raw 中完整保留；编辑态在图片段内作为语法标记显示；
  - 右键「拷贝图片 Markdown」优先取段 raw，保留尺寸控制单元；选区部分包裹也保留尺寸单元。
- **导出**
  - HTML：输出 `width` / `height` 属性（只指定一边时只出对应属性），`alt` 不含尺寸单元；
  - pandoc（HTML / Word / PDF）：预处理改写为 pandoc 原生链接属性 `{width=200px height=100px}`（只定宽 / 高只出对应 attr），跳过围栏代码块 / 公式块 / YAML 元数据 / 行内代码。
- **配置开关**：`markdown_image_size`（默认开启）纳入「设置 → 编辑 → 扩展语法」卡片；关闭后解析器不识别尺寸语法（`|宽x高` 留在描述文本里、图片按默认尺寸显示，HTML / pandoc 同步字面），切换开关后已打开文档即时重解析；`extensions_signature` 新增第 4 位（8=图片大小）驱动行视图 / 行高缓存失效。

| 位置 | 改动 |
| --- | --- |
| `image_size_syntax.py`（新增） | 唯一真相：`parse_image_size_suffix` / `format_image_size_suffix` / `compute_image_display_size` |
| `parser/options.py` | `MarkdownExtensions.image_size`、`EXTENSION_SETTING_KEYS` 加 `image_size → markdown_image_size`、签名第 4 位 |
| `models/document.py` | Segment 新增 `image_width` / `image_height`（0=未指定）；`new_segment` 同步快速构造 |
| `parser/inline.py` | IMAGE 段按开关解析尺寸后缀，写入尺寸字段并从 alt 剔除 |
| `parser/html.py` | 图片输出 `width` / `height` 属性，alt 剔除尺寸单元 |
| `parser/selection.py` | 部分选区包裹 IMAGE 时保留尺寸控制单元 |
| `utils/segment_helpers.py` | 图片段显示拆分把 `|宽x高` 作为语法标记（仅解析成功时） |
| `utils/text_layout.py` | 新增 `image_display_size`（指定宽 / 高按原图比例换算） |
| `views/rendered_line.py` | 图片行渲染使用 `image_display_size` |
| `views/editor/_image.py` | 拷贝图片 Markdown 取段 raw，保留尺寸语法 |
| `services/export.py` | pandoc 预处理新增 `_pandoc_image_size_markdown` 并合入 `_pandoc_preprocess_markdown` |
| `config/settings.py` / `views/settings_dialog.py` / `app/__init__.py` | 默认键、扩展语法开关行、设置变化重解析签名 |
| `tests/test_extended_syntax.py` / `tests/test_image_size_syntax.py`（新增 19 条） | 配置映射 / 签名 / 设置开关回归；解析、开关、重解析、HTML / pandoc 导出、尺寸换算、显示拆分、渲染控件、选区保留 |
| `README.md` / `AGENT.md` / `docs/cmsite/_content.py` | 语法说明、模块映射与站点格式表更新 |

验证：`tests/test_image_size_syntax.py` + `tests/test_extended_syntax.py` 38 passed；全量 `pytest` 2789 passed, 2 skipped（同为既有 4 条环境相关失败：`test_flat_design` 既有阴影用法、`test_plain_text_docs` 代码块头部 tooltip、`test_shortcut` lnk mtime 缓存、`test_table_view_native` 缺 `uv.lock`）。


### 2026-12-27 修复：光标进入对齐语法行时成对完整显示容器语法（`::: center` 与 `:::` 同时可见）

诉求原文：「修复效果：光标进入语法文本行时需完整显示 ::: center / ::: 源码」

- **问题**：光标进入容器的开头（或闭合）分隔行时，只展开光标所在的那一条语法行，另一条仍收起 —— 屏幕上只能看到半截容器语法（只有 `::: center` 或只有 `:::`），不是完整的容器源码。
- **修复：成对展开** —— 光标进入任一分隔行，配对的另一条分隔行也一并展开显示源码（`::: center` 与 `:::` 同时完整可见）：
  - 光标所在语法行：正常编辑态（光标输入层 + 当前行高亮，可编辑）；
  - 配对语法行：只读显示源码（无光标输入层、不高亮、不可编辑），光标离开容器语法行后两条一起收回，对齐槽图标恢复；
  - 行高 / 布局 / 滚动同口径：成对展开的两行都按正常行高计入（不再 0 高）。
- **实现（单一判据，可查可复算）**：
  - `Line.align_partner`（`parser/block.apply_text_align_context` 写入：开头 → 闭合行下标、闭合 → 开头行下标，其余 -1）；
  - `views/_align_fence.is_compact_fence(..., partner_active=…)`：配对行被激活也不收起；`compact_fence_indices` / `gutter_mark_kind` 同步采用；
  - `views/editor/_render.py`：装配跳过判定传 `partner_active`，行 props 新增 `align_partner_current`；`align_sig` 纳入 `align_partner`；
  - `views/editor/_scroll.py::_is_compact_align_fence` 同步 `partner_active`（行高估算 0 高 / `LineLayoutCache(zero_height=…)` 判定一致）；
  - `views/line_view.py`：新增 `align_partner_current` prop（防御分支与装配判定一致）；
  - 收起集签名 `_compact_fence_sig` 随光标进出语法行成对变化 → 自动触发 `reset_line_heights`（行高缓存 / 偏移前缀和 / 布局缓存失效）。

| 位置 | 改动 |
| --- | --- |
| `models/document.py` / `parser/block.py` | Line 新增 `align_partner` 并在 `apply_text_align_context` 同步（含一致性快速路径与内容行重置 -1） |
| `views/_align_fence.py` | `is_compact_fence(partner_active=…)`；`compact_fence_indices` / `gutter_mark_kind` 传入配对激活判定 |
| `views/editor/_render.py` | `_compact_align_fence_at` 传 `partner_active`；新增 `align_partner_current` prop；`align_sig` 含 `align_partner` |
| `views/editor/_scroll.py` | `_is_compact_align_fence` 传 `partner_active`（行高估算 / 布局缓存同口径） |
| `views/line_view.py` | 新增 `align_partner_current` prop，收起分支按成对展开判定 |
| `tests/test_text_align_syntax.py`（53 → 55 条） | 配对下标 / `partner_active` 收起判定 / 整篇收起行号成对变化 / 槽图标随配对展开收起 / 行高估算成对展开 / 编辑器端到端（光标在闭合行 → 两条语法行同时可见、非光标行无输入层；移到容器外一起收回）/ LineView 防御分支 |
| `README.md` / `AGENT.md` | 成对展开说明与模块映射更新 |

验证：`tests/test_text_align_syntax.py` 55 passed；关联回归（`test_selection_toolbar`、`test_line_view_render`、`test_extended_syntax`、`test_inline_format_multiline`、`test_soft_wrap`、`test_line_size_report`、`test_editor_contracts`、`test_editor_wiring`、`test_app_contracts`、`test_boot_smoke`、`test_render_memo`、`test_scroll_extent` 等）248 passed；全量 `pytest` 2770 passed, 2 skipped（仅 4 条既有环境相关失败：`test_flat_design` 既有阴影用法、`test_plain_text_docs` 代码块头部 tooltip、`test_shortcut` lnk mtime 缓存、`test_table_view_native` 缺 `uv.lock`）；并在真实运行的应用中截图确认：光标落在闭合 `:::` 行时，`::: right` 与 `:::` 两条语法行同时完整显示。

### 2026-12-26 渲染态优化（其二）：对齐容器分隔行不再占行，仅对齐块首行左侧轻量显示图标；光标进入语法行时显示 `::: center` / `:::` 源码

诉求原文：「进一步优化：渲染态不占据行，仅在行左侧轻量显示，保证视觉效果简洁。光标进入语法文本时显示 ::: center :::的行」

（取代上一版「收起为一行轻量边界」方案：分隔行本身也不占行了。）

- **用户视角**
  - 渲染态下 `::: center` / `:::` 分隔行**不占行**：正文流里看不到这两行，也不留空白带；
  - 对齐块（含嵌套块）的每个内容行左侧统一留 16px「对齐槽」（`text_align.ALIGN_GUTTER_W`），同块各行文字起点一致；
  - 仅**对齐块首条内容行**的槽顶显示一枚 12–16px 对齐图标（居中 / 左 / 右 / 两端），不配文案，悬停显示「居中对齐 · 点击编辑」——即「仅在行左侧轻量显示」；
  - 点击图标 → 激活该块开头分隔行（光标落行首），该行照常显示 `::: center` 源码可编辑；光标离开即自动收回；方向键走进任一分隔行同样显示源码；
  - diff 对比视图 / 搜索命中 / 副光标落在分隔行时不收起（保留源码与差异 / 命中高亮）；
  - **空容器**（`::: center` 后紧跟 `:::`、中间没有任何内容行）不收起（显示源码行），避免整块凭空消失；只有空行的容器照常收起、由首条空行承接对齐槽图标；
  - 点击槽空白 / 内容行仍走既有行点击语义；激活分隔行时不再触发 `ensure_visible` 滚动兜底（避免视口无故跳一下）。

- **实现（单一判据，可查可复算）**
  - `views/_align_fence.py`：
    - 纯函数 `is_compact_fence(line, *, is_active, diff_mark, search_hits, has_secondary_cursor, in_diff_view)`；
    - `compact_fence_indices(lines, ...)`（整篇收起行号元组；装配层跳过行控件 / 行高估算 / 布局缓存 / 高度缓存失效签名共用）；
    - `gutter_mark_kind(lines, li, ...)`（哪一行的对齐槽显示哪种图标）、`gutter_mark_icon` / `gutter_tooltip`；
    - 组件 `render_align_gutter`（对齐图标或空占位）、`render_collapsed_fence`（零高防御占位，LineView 单独构造时用）。
  - 装配：`views/editor/_render.py` 对收起的 `ALIGN_FENCE` 行**整行不产生控件**（不占行）；每行新增 `align_mark` prop 传给对齐槽；
  - 布局：`utils/segment_helpers.align_gutter(line)` → `pixel_layout._block_padding` 的 `left_pad`；`wrap_block(gutter=…, gutter_width=…)` 画槽列（Row：槽列固定宽 + 内容 expand）；
  - 高度：`views/editor/_scroll.py` 的 `_is_compact_align_fence` → `_estimate_line_height` 返回 0、`LineLayoutCache(zero_height=…)` 0 高行；`ALIGN_FENCE` 实测高度变化也作废布局缓存；`views/editor/__init__.py` 用 `_compact_fence_sig` 驱动 `reset_line_heights`（只在收起集变化时重算）。

| 位置 | 改动 |
| --- | --- |
| `views/_align_fence.py` | 重写：收起判定 / 整篇收起行号 / 对齐槽图标归属 / `render_align_gutter` / `render_collapsed_fence`；移除边界行组件 |
| `text_align.py` | `ALIGN_COMPACT_LABELS` → `ALIGN_GUTTER_W = 16` |
| `models/document.py` / `parser/block.py` | Line 新增 `align_empty`（空容器：成对分隔行紧邻）→ 空容器不收起；`align_sig` 同步 |
| `utils/segment_helpers.py` | 新增 `ALIGN_GUTTER_BLOCK_TYPES` / `align_gutter(line)` |
| `views/pixel_layout.py` | `_block_padding` 的 `left_pad` 含对齐槽；`LineLayoutCache(zero_height=…)` 支持 0 高行 |
| `views/_block_frame.py` | `wrap_block(gutter, gutter_width)` 左侧对齐槽列（引用 / 列表等缩进叠加在槽之后） |
| `views/line_view.py` | 新增 `align_mark` prop；收起的 `ALIGN_FENCE` 返回零高占位（防御路径）；正文路径传入 gutter 列 |
| `views/editor/_render.py` | 跳过收起的分隔行（不产生控件）；新增 `align_mark` prop；diff 视图不收起 |
| `views/editor/_scroll.py` | `_is_compact_align_fence`；`_estimate_line_height` 0 高；布局缓存 `zero_height`；`ALIGN_FENCE` 高度变化作废布局缓存；估算指纹加 `text_align` |
| `views/editor/__init__.py` | `_compact_fence_sig` 作为 `reset_line_heights` 的依赖 |
| `views/editor/_cursor.py` | 点击 `ALIGN_FENCE` 行跳过 `ensure_visible`（不滚动跳一下） |
| `views/editor/_contracts.py` | `ScrollEnv` 补声明 `diff_marks / diff_gaps / diff_side / search_hits / secondary_cursors` |
| `tests/test_text_align_syntax.py` | 新增：收起判定与整篇行号 / 空容器不收起 / 对齐槽图标归属（含嵌套）/ 图标与 tooltip / 对齐槽宽度与 `_block_padding` / 行高估算与布局缓存的 0 高 / LineView 渲染（无 `:::`、仅一枚轻量图标、点击激活开头行）/ 零高占位 / MarkdownEditor 端到端（点击图标显示源码并离开收回、方向键进入闭合行） |
| `README.md` / `AGENT.md` | 渲染态说明与模块映射更新 |

验证：`tests/test_text_align_syntax.py` 53 passed；关联回归（`test_selection_toolbar`、`test_line_view_render`、`test_extended_syntax`、`test_inline_format_multiline`、`test_soft_wrap`、`test_line_size_report`、`test_editor_contracts`、`test_editor_wiring`、`test_app_contracts`、`test_boot_smoke`、`test_render_memo`、`test_native_markdown`、`test_export` 等）全绿；全量 `pytest` 2769 passed, 2 skipped（仅 3 条与本次无关的既有环境失败：`test_flat_design` 既有阴影用法、`test_plain_text_docs` 代码块头部 tooltip、`test_table_view_native` 缺 `uv.lock`）。

### 2026-12-26 彻底更改扩展语法：自定义文本对齐改为块级容器（`::: center ... :::`）

诉求原文：「彻底更改扩展语法设计，采用以下语法实现自定义文本对齐（面向块级语法设计）：`::: center` … `:::`；对齐类型 left/center/right/justify；通过冒号数量区分容器层级；开头 3+ 连续英文冒号紧跟对齐类型、闭合与开头冒号数量一致整行仅冒号、外层冒号数量 > 内层、行首 `\:::` 转义原样输出」

- **语法替换**：移除上一版行内标记（`:<…<:` 等四种组合 + `SegType.ALIGN_MARKER` + 行内 `align_open`/`align_close` 解析规则与相关段工具），改为块级围栏容器：
  - 开头：`^[ \t]*(:{3,})[ \t]*(left|center|right|justify)[ \t]*$`（3+ 英文冒号 + 对齐类型，前后允许空白）
  - 闭合：`^[ \t]*(:{3,})[ \t]*$`，冒号数量必须与开头一致
  - 嵌套：内层冒号数必须严格小于外层（`:::: center` 内可开 `::: right`），不满足数量关系 / 未闭合 / 数量不匹配的标记按普通文本保留；未闭合外层内部合法闭合的嵌套容器仍有效
  - 转义：行首 `\:::`（可带前导空白）不解析为容器，由行内转义机制原样显示 `:::`
  - 保护：围栏代码块 / 块级公式 / YAML 元数据内部的行不参与容器识别
- **上下文落地**：`text_align.resolve_align_states` 产出逐行状态（分隔行 `open`/`close` + 对齐类型 + 冒号数 + 配对 / 内容行最内层对齐 + 深度 / 归属）；`parser.block.apply_text_align_context` 整篇应用——分隔行 `BlockType.ALIGN_FENCE` + `SegType.ALIGN_FENCE` 弱化样式可编辑行，内容行写 `line.text_align`。
- **编辑同步**：编辑器渲染前调用 `apply_text_align_context`（带行 uid/raw/开关签名缓存，未变化时零重扫）；`align_sig` 作为 LineView memo 失效 prop——改分隔行 / 改闭合数量 / 切换开关都会整篇重算上下文并即时刷新；`reparse_document` 切换开关注入重算；`extensions_sig` 仍含文本对齐位。
- **渲染 / 布局**：沿用并按块级上下文驱动行级对齐布局（`VisualLine.offset_x` / `letter_spacing_extra`、`_apply_line_alignment`）；容器内段落 / 标题 / 列表 / 引用等块按最内层对齐方式排版，分隔行不偏移；光标层 / 选区 / 命中 / 导航 / 浮条位置均计偏移。
- **选区工具条 / 快捷键**：四个对齐按钮改为块级动作——顶层选区（或光标所在行）→ 插入 `::: <align>` / `:::` 包裹；容器内同对齐 → 移除整块分隔行（toggle 取消）；不同对齐 → 改写开头行对齐类型；跨容器边界 / 选区含分隔行 → 安全跳过；选区端点与光标随插入 / 删除行映射平移；快捷键仍为 `Ctrl+Alt+L/R/J/E`。
- **HTML 导出**：容器输出嵌套 `<div style="text-align:...">` 包裹内部块（内层覆盖外层继承）；列表 / 引用内层不会把闭合分隔行吞成续行；转义 / 关闭开关按字面输出。
- **pandoc 导出**：开头行改写为 `::: {style="text-align:...}"`（保留冒号数量即嵌套层级），闭合行原样；关闭开关时同时传 `-f markdown-…-fenced_divs`，避免 pandoc 把字面 `::: center` 误认成容器。
- **配置开关**：`markdown_text_align`（默认开启，设置 → 编辑 →「扩展语法」卡片文案更新为 `::: center … :::`）。

| 位置 | 改动 |
| --- | --- |
| `text_align.py`（重写） | 块级容器语法：`parse_open_fence` / `parse_close_fence` / `is_escaped_align_fence` / `resolve_align_states`（含围栏代码块 / 公式 / 元数据保护、嵌套配对、`AlignLineState`）/ `align_open_line` / `align_close_line` |
| `models/document.py` | 移除 `SegType.ALIGN_MARKER`；新增 `BlockType.ALIGN_FENCE`、`SegType.ALIGN_FENCE`；`Line` 新增 `text_align` / `align_role` / `align_kind` / `align_colons`（`compare=False`） |
| `parser/block.py` | `parse_markdown` 末尾调用 `apply_text_align_context`；新增 `apply_text_align_context`（静默应用 + 签名缓存；分隔行 ↔ 普通块恢复） |
| `parser/reparse.py` | `reparse_document` 末尾刷新对齐上下文 |
| `parser/_inline.py` / `parser/inline.py` | 移除行内对齐规则 / `align` 节点转换（恢复上标/下标扩展机制） |
| `utils/segment_helpers.py` | 移除旧行级标记辅助函数；`line_alignment(line)` 改为读取 `line.text_align` |
| `parser/html.py` | `render_blocks` 用 `resolve_align_states` 输出嵌套 `div[style=text-align]`；段落 / 列表 / 引用不再吞掉对齐分隔行 |
| `services/export.py` | pandoc 前处理改为改写容器开头行为 `::: {style=...}`；关闭开关追加 `-fenced_divs` 禁用 |
| `views/editor/_render.py` | 渲染前刷新上下文；新增 `align_sig` prop（内容对齐 / 分隔行角色 / 冒号数签名） |
| `views/editor/_inline_format.py` | 移除旧行级对齐计划函数；新增 `_apply_block_alignment`（块级包裹 / 换对齐 / 取消 / 选区光标映射） |
| `views/editor/_selection_toolbar.py` / `views/selection_toolbar.py` | 四个对齐按钮（左 / 右 / 两端 / 居中）+ 激活态读 `line_alignment` |
| `services/shortcuts.py` | `format_align_left/right/justify/center` 动作与默认键位（`Ctrl+Alt+L/R/J/E`） |
| `styles.py` | `SegType.ALIGN_FENCE` 弱化样式（muted） |
| `views/pixel_layout.py` / `_spans.py` / `cursor_layer.py` / `line_view.py` / `rendered_line.py` / `_editor_helpers.py` / `_navigation.py` / `_scroll.py` | 沿用块级上下文驱动的视觉行偏移 / 两端对齐字距 / 命中与光标对齐 |
| `parser/serialize.py` | `strip_markdown` 跳过 `BlockType.ALIGN_FENCE` 分隔行 |
| `views/settings_dialog.py` / `parser/options.py` | 扩展语法开关说明文案更新为块级语法 |
| `tests/test_text_align_syntax.py`（重写，35 条） | 容器语法 / 嵌套 / 转义 / 围栏保护 / 上下文应用与编辑刷新 / 布局 / 工具条与动作 / HTML / pandoc |
| `README.md` / `AGENT.md` / `docs/cmsite/_content.py` | 功能与模块映射同步 |

验证：`tests/test_text_align_syntax.py` 35 passed；关联回归（`test_extended_syntax`、`test_selection_toolbar`、`test_inline_format_multiline`、`test_native_markdown`、`test_export`、`test_line_view_render`、`test_soft_wrap`、`test_editor_*`、`test_app_contracts` 等）全绿；全量 `pytest` 2751 passed（仅 3 条与本次无关的既有环境失败：`test_flat_design` 既有阴影用法、`test_plain_text_docs` 代码块头部 tooltip、`test_table_view_native` 缺 `uv.lock`）。

### 2026-12-26 配置扩展语法：自定义文本对齐（`:<文字<:` 等四种标记组合 + 选区悬浮工具条）

诉求原文：「配置支持扩展语法：自定义文本对齐……四种标记组合与对齐效果一一对应……功能添加到选区浮动工具栏」

- **语法与映射**：左对齐 `:<文字<:`、右对齐 `:>文字>:`、两端对齐 `:<文字>:`、居中对齐 `:>文字<:` —— 映射表唯一真相在 `text_align.py`（解析 / 渲染 / 工具条 / HTML 导出共用）。
- **解析**：标记对作为行内语法节点解析，内部照常递归解析全部行内 Markdown（粗体 / 斜体 / 链接 / 行内代码 / 删除线等）；反斜杠转义（`\:<` / `\<:`）不触发解析，原样输出标记字符；空内容 / 仅空白的标记对不成语法，字面保留；未闭合 / 孤立标记字面保留；行 `raw` 拼接守恒。
- **行级对齐**：一行内容被一对对齐标记完整包裹时整行按对应方式对齐（块级前缀 `# ` / `- ` / `> ` 保留在标记外）；标记在渲染态折叠（与其它语法标记同口径），光标进入标记段时灰色可见。
- **渲染口径**：左对齐与原来一致；右对齐 / 居中把每条视觉行右移（`VisualLine.offset_x`）；两端对齐非末视觉行按字形均摊额外字距（`VisualLine.letter_spacing_extra`，末行保持左对齐）；光标层 / 选区块 / 点击命中 / 拖选命中 / 上下导航 / 选区浮条定位都计入视觉行偏移与字距。
- **选区悬浮工具条**：新增 左对齐 / 右对齐 / 两端对齐 / 居中对齐 四个按钮（带激活态，选区所在行已是该对齐则点亮）；单行 / 多行选区逐行整行包裹或取消（toggle）：全已是目标对齐 → 整体取消；否则已对齐的行不变，其它行替换 / 添加目标对齐标记（不嵌套）；空行 / 围栏块 / 元数据 / 分隔线跳过；选区端点按偏移映射平移；多行一次撤销。
- **快捷键**：`Ctrl+Alt+L/R/J/E`（左 / 右 / 两端 / 居中，编辑态，可在设置中改键）。
- **可配置开关**：`markdown_text_align`（默认开启，设置 → 编辑 →「扩展语法」卡片）；关闭后解析器不识别对齐标记，编辑区与 HTML 导出按原始文本显示，行 `raw` 不变；`extensions_signature` 第 3 位（4）编码文本对齐开关。
- **HTML 导出**：整段对齐输出 `<p style="text-align:...">`（标题为 `<hN style=...>`），段落内联对齐输出 `span`；pandoc 可用时把行级对齐预处理为 `::: {style="text-align:..."}` 围栏 div，避免把标记原样导出到 HTML / Word / PDF。

| 位置 | 改动 |
| --- | --- |
| `text_align.py`（新） | 对齐方式常量 / 标记组合映射 / 中文名 / 工具条 fmt 名 / `alignment_for_markers`（唯一真相） |
| `parser/_inline.py` | 主正则新增 `align_open` / `align_close` 规则（转义优先）；`_AlignFrame` 配对、空内容不成语法、内部递归折叠强调；`text_align` 开关按配置门控规则 |
| `parser/inline.py` | 行内语法树 `align` 节点 → `ALIGN_MARKER` 开闭标记段 + 内部子节点递归展开为常规段（嵌套语法正常渲染） |
| `models/document.py` | `SegType.ALIGN_MARKER` |
| `utils/segment_helpers.py` | 对齐标记段显示口径；`alignment_from_segments` / `line_alignment` / `line_alignment_span` / `line_content_bounds` |
| `parser/options.py` / `config/settings.py` / `views/settings_dialog.py` | 新增 `text_align` 开关（`markdown_text_align`）、`extensions_signature` 第 3 位、设置面板开关 |
| `app/__init__.py` / `views/editor/__init__.py` | 扩展语法签名含文本对齐；切换开关时清空拖拽命中 / 行高缓存 |
| `views/pixel_layout.py` | `VisualLine.offset_x` / `letter_spacing_extra`；`_apply_line_alignment`（左 / 右 / 居中 / 两端）；命中 / 光标 / 拖拽偏移计入 |
| `views/_spans.py` / `views/cursor_layer.py` / `views/line_view.py` / `views/rendered_line.py` / `views/editor/{_navigation,_scroll,_editor_helpers}.py` | 视觉行偏移与字距落到渲染层、光标层、选区高亮、命中与导航 |
| `views/selection_toolbar.py` / `views/editor/_selection_toolbar.py` / `views/editor/_inline_format.py` | 四个对齐按钮 + 激活态 + 单行 / 多行 toggle 与替换 + 选区偏移映射 + 光标模式骨架 |
| `services/shortcuts.py` | `format_align_left/right/justify/center` 动作登记与默认键位（`Ctrl+Alt+L/R/J/E`） |
| `parser/html.py` / `services/export.py` | HTML 导出对齐样式；pandoc 导出前把行级对齐预处理为围栏 div |
| `tests/test_text_align_syntax.py`（新） | 40 条：解析 / 开关 / 布局 / 真实 LineView 渲染 / 工具条与格式操作（含行内字面标记转义包裹）/ HTML 导出 / strip / pandoc 预处理 |
| `tests/test_extended_syntax.py` | 设置键集合与签名测试覆盖新增 `text_align` 位 |

验证：`tests/test_text_align_syntax.py` 40 passed；回归（`test_extended_syntax`、`test_selection_toolbar`、`test_inline_format_multiline`、`test_native_markdown`、`test_soft_wrap`、`test_line_view_render` 等）全绿；全量 `pytest` 仅 4 条与本次无关的既有环境失败（`test_flat_design` 既有阴影用法、`test_plain_text_docs` 代码块头部 tooltip、`test_shortcut` lnk mtime 缓存、`test_table_view_native` 缺 `uv.lock`）。

### 2026-12-26 行内语法支持多行选区逐行设置（粗体 / 斜体 / 高亮等）

诉求原文：「配置行内语法（粗体、斜体、高亮等）支持多行选中时多行设置（比如选中多行文本，标记为粗体，选中的文本均变为粗体）」

#### 设计口径

- **跨行选区逐行拆分**：首行取 `[选区起点, 行尾]`、中间行取整行内容、末行取 `[行首, 选区终点]`，
  再由 `_selected_content_span` 收紧到实际选中的可见内容——跳过块级前缀（`# ` / `- ` / `> `）
  与折叠的语法标记（`**` / `==` / 链接括号与 URL 等），避免把上一轮包裹留下的标记再次包进去；
  围栏块（代码块 / 表格 / 公式 / 目录）、元数据、分隔线、空行跳过。
- **统一 toggle 口径**：选区所有有效行区间都已带该格式 → 逐行取消；否则只给未带格式的行
  加上（已带格式的行保持不动，不重复嵌套）；再次按下全部取消。
- **选区与撤销**：选区端点按各行的包裹 / 取消结果平移（保持归一化方向）；多行修改合并为
  一次全文快照（单次撤销）与一次重渲染；无实际变化不入栈。
- **链接**：跨行逐行包裹 `[文本]()`，选区保持在文本上。
- **工具条**：行内语法按钮不再跨行置灰（移除 `formats_enabled` 与「仅支持单行选区」提示）；
  跨行激活态仅在选区内所有有效行都带该格式时点亮（`active_formats` 复用同一口径）。
- **纯函数重构**：`_compute_wrap_toggle` 拆为 `_unwrap_plan` / `_wrap_plan`，新增
  `is_format_wrapped` 与 `selection_line_ranges`，单行 / 跨行 / 工具条激活态共用一套判定。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/editor/_inline_format.py` | 新增 `selection_line_ranges` / `_selected_content_span` / `is_format_wrapped` / `_unwrap_plan` / `_wrap_plan`；`_apply_outward_wrap` 转向跨行（`_apply_multiline_wrap`：多行 toggle / 链接 / 单次快照 / 选区映射） |
| `views/editor/_selection_toolbar.py` / `views/selection_toolbar.py` / `views/editor/__init__.py` | `active_formats` 支持跨行「全部已包裹才点亮」；移除跨行禁用逻辑（`formats_enabled` 字段 / 组件参数 / 「仅支持单行选区」tooltip） |
| `views/editor/_contracts.py` | `InlineFormatEnv` 增加 `push_history`（多行一次全文快照） |
| `tests/test_inline_format_multiline.py`（新，25 条） | 选区拆行 / 前缀与标记收紧 / 6 种行内语法跨行包裹 / 二次取消 / 部分已格式化 / 前缀保留 / 围栏与分隔线跳过 / 链接 / 无变化不入栈 / 组合层 / 激活态 |
| `tests/test_selection_toolbar.py` | 跨行禁用相关 3 条改为跨行可点 + 激活态，并新增 App 级跨行加粗 - 取消回归 |
| `README.md` / `AGENT.md` | 行内格式与悬浮工具条说明补多行选区逐行生效 |

#### 验证

`tests/test_inline_format_multiline.py` 25 passed；相关回归（选区工具条 / 混合格式 toggle / 契约 / 高亮 / 链接选区 / 行内代码 / 快捷键）303 passed；
全量回归 2611 passed（跳过已知既存环境失败：`test_flat_design` / `test_plain_text_docs` / `test_git_controller` 超时 / `test_table_view_native` 缺 `uv.lock`；`test_shortcut` 缓存用例偶发时序失败）。

### 2026-12-26 选区悬浮工具条：选区完成才弹出（拖选松手 / 松开 Shift）

诉求原文：「选区悬浮工具条在选区完成时才进行弹出，避免过程影响观感（比如鼠标拖选按键弹起后）」

#### 设计口径

- **鼠标拖选**：拖选过程（pan_start..pan_update）浮条隐藏，松手（pan_end / cancel）才弹。
  `outward_drag_ref`（新 ref）在 `on_pan_start_outward` 置 True；行渲染 GestureDetector 新增
  `on_pan_end` / `on_pan_cancel` 回调（LineView → `_render` 稳定回调 → `on_pan_end_outward`），
  松手时清标志并 `refresh_selection_toolbar(True)` 立即弹出。
- **Shift 扩展**（Shift+方向键 / Shift+点击）：`shift_pressed_ref` 为真时浮条隐藏；
  页面级 `KeyDispatcher._sync_modifier_keys` 检测到 Shift 松开（True→False）调
  `actions.refresh_selection_toolbar()` 立即弹出（`KeyboardListener` 在浏览选区态不可靠，
  页面事件为准——与既有修饰键状态同步同一处）。
- **一键到位的选区**（双击选词 / Ctrl+A）立即弹出；`clear_outward_sel` / 键盘扩展 /
  双击选词 / 全选同时复位拖选标志（避免异常残留导致浮条再也不弹）。
- **重算入口统一**：`selection_toolbar_scrolled` 改名 `refresh_selection_toolbar(immediate=False)`
  —— 滚动 50ms 节流；手势结束（拖选松手 / Shift 松开）`immediate=True` 立即重渲染。
- 顺带修：工具条「粘贴」等删除选区的重渲染由「固定睡眠 0.05s」改为按「光标落到删除点」
  状态轮询（`_await_cursor_actions`，上限 0.3s）—— 消除慢机器 / 夹具里拿旧快照导致粘贴
  被静默丢弃的竞态。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/editor/_outward.py` | `on_pan_start_outward` 置 `outward_drag_ref`；新增 `on_pan_end_outward`（清标志 + 立即刷新）；`clear_outward_sel` / `_extend_outward_step` / `_select_word_at` / `select_all` 复位拖选标志 |
| `views/rendered_line.py` / `views/line_view.py` / `views/editor/_render.py` | 行渲染 GestureDetector 新增 `on_pan_end` / `on_pan_cancel` → `on_pan_end` prop（可空，四处 GestureDetector 同挂）；`_STABLE_CB_KEYS` 增 `on_pan_end` |
| `views/editor/_selection_toolbar.py` | `selection_toolbar_props` 增「手势进行中」守卫（`outward_drag_ref` / `shift_pressed_ref`）；钩子更名 `refresh_selection_toolbar(immediate=False)`；粘贴等待改为 `_await_cursor_actions` 状态轮询 |
| `views/editor/_scroll.py` / `views/editor/_context.py` / `_contracts.py` | 滚动改调 `refresh_selection_toolbar()`；新增 `outward_drag_ref` ref、`on_pan_end_outward` / `refresh_selection_toolbar` 槽位与契约（OutwardEnv / ScrollEnv / SelectionToolbarEnv 同步） |
| `core/actions.py` / `views/editor/_actions.py` / `views/key_bindings.py` | `EditorActions.refresh_selection_toolbar`（立即重算）；`_sync_modifier_keys` 在 Shift 松开时调用 |
| `tests/test_selection_toolbar.py`（32 → 39 条） | 拖选过程隐藏 / 松手弹出（App 级真实 GestureDetector 手势）、Shift 按住隐藏 / 松开弹出（App 级）、`on_pan_start/end` 标志与刷新（工厂单测）、Shift 松开由 KeyDispatcher 触发刷新（单测） |
| `README.md` | 「选区悬浮工具条」补充：拖选松手 / 松开 Shift 后才浮现 |

#### 验证

`tests/test_selection_toolbar.py` 39 passed；全量回归 2692 passed（仅 2 条既存失败：`test_flat_design` /
`test_plain_text_docs`，`test_float_layer_rebind` 本轮偶发通过）；`ruff check` 改动文件全绿。

### 2026-12-26 选区悬浮工具条：选中文本即浮现复制 / 剪切 / 粘贴 / 常用行内语法

诉求原文：「选中文本时，显示悬浮菜单按钮，包括但不限于复制、剪切、粘贴，粗体、高亮等常用功能/语法。」

#### 设计口径

- **何时出现**：存在向外选区（鼠标拖选 / 双击选词 / Shift+方向键 / Ctrl+A）且非零长度、
  非源码模式、锚点不是围栏岛屿、锚点行仍在视口内；选区消失 / 滚出视口自动隐藏。
- **摆在哪**：贴在选区首行上方（水平以选区首行的选中区间中线居中，钳在视口内）；
  上方放不下时翻到选区首行下方；视口还没量到高度时不钳垂直方向。
- **有什么**：剪贴板三件套 ‖ 行内语法（加粗 / 斜体 / 删除线 / 高亮 / 行内代码 /
  行内公式 / 链接）。`views.selection_toolbar.SELECTION_TOOLBAR_ITEMS` 是唯一真源
  （UI 构造、总宽计算、测试共用）。
  - 行内语法按钮带**激活态**：选区已带该格式 → 点亮，再点即取消（toggle）；
  - 跨行选区时行内语法按钮置灰（仅支持单行包裹），剪贴板三件套仍可用；
  - tooltip = 动作名 + 当前键位（`views.toolbar.shortcut_tip` 统一口径，随改键同步）。
- **视觉**：与文档内搜索浮层同一套浮层语言（surface 底 + 1px 描边 + Radius.XL +
  Elevation.OVERLAY 阴影）；图标按钮复用 `_compact_btn`（28×28，不用会撑高的 IconButton）。
- **动作全部复用既有入口**：剪切 / 复制 → `handle_outward_cut/copy`；行内语法 →
  `apply_inline_format`（toggle）；粘贴 → 先删选区、图片优先、文本走
  `services.clipboard.read_smart_paste_text`（Ctrl+V 同一口径），与 KeyDispatcher 的
  Ctrl+V 共用同一个取文本入口，不重写一份。
- **滚动同步**：滚动只写 ref（不触发渲染）；选区存在时 `selection_toolbar_scrolled`
  节流 50ms 触发一次重渲染，让浮条跟着选区走（无选区零开销）。
- **性能**：锚点视觉行只现算当前行（不走 LineLayoutCache 的 `get(li)` → `_ensure_to`
  整册构建），大文档拖选不卡。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/selection_toolbar.py`（新） | 项声明 `SelectionToolItem` / `SELECTION_TOOLBAR_ITEMS`（唯一真源）、宽度 `toolbar_width`、摆放纯函数 `place_selection_toolbar`、`SelectionToolbar` 组件（@ui.memo、纯受控） |
| `views/editor/_selection_toolbar.py`（新） | `active_formats`（选区已包裹的行内格式，单段 marks 口径）、`selection_toolbar_props`（渲染期位置 / 可见性 / 激活态）、`build_selection_toolbar`（`run_selection_toolbar_action` 动作分发 + `selection_toolbar_scrolled` 滚动钩子；粘贴 `_paste_into_selection` 等重渲染后从 `nav_ref.current` 取最新快照） |
| `views/editor/__init__.py` | 新增 `selection_toolbar_tick` state + `selection_toolbar_scroll_ref`；`build_selection_toolbar` 纳入工厂装配；正文外包 `ui.Stack` 叠 `SelectionToolbar`（绝对定位，visible=False 零命中），`on_action` 经 `_make_stable_cb` 稳定 |
| `views/editor/_context.py` / `_contracts.py` | 新增 tick state / setter / 滚动时间戳 ref / 两个装配槽（`run_selection_toolbar_action` / `selection_toolbar_scrolled`）；新增 `SelectionToolbarEnv` 契约，`ScrollEnv` 增 `selection_toolbar_scrolled` |
| `views/editor/_scroll.py` | `_on_scroll` 调 `ctx.selection_toolbar_scrolled()`（节流重定位） |
| `views/editor/_inline_format.py` | `_compute_wrap_toggle` 支持叶段（行内代码 / 行内公式：marks 为空、seg_type 即自身）→ 这两类也能 unwrap（此前只能层层叠加） |
| `services/clipboard.py` | 新增 `read_smart_paste_text(clipboard)`：智能粘贴取文本的唯一入口（HTML→Markdown 优先、回退纯文本）；`views/key_bindings.py::_get_smart_paste_text` 改为委托 |
| `views/toolbar.py` | `format_combo` 公开；新增 `shortcut_tip(shortcut_mgr, label, action_id)` 统一 tooltip 口径（顶部工具栏与悬浮工具条共用） |
| `tests/test_selection_toolbar.py`（新，32 条） | 项声明不变量 / 宽度 / 摆放纯函数 / 激活态 / props（可见性、滚动跟随、滚出视口隐藏、零长度、源码模式、围栏锚点、跨行禁用语法）/ 组件渲染（按钮数、tooltip、激活态、跨行置灰、点击分发、隐藏）/ App 级接线（选区显示→加粗 toggle、复制保持→剪切隐藏、粘贴替换选区、跨行禁用语法） |
| `tests/test_mixed_format_toggle.py` | +2 条：行内代码 / 行内公式 unwrap |
| `tests/test_editor_contracts.py` | `SIGNATURE_ENV` 登记 `build_selection_toolbar → SelectionToolbarEnv` |
| `README.md` / `AGENT.md` | 功能特性 / 模块地图 / 任务映射表补选区悬浮工具条 |

#### 验证

`tests/test_selection_toolbar.py` 32 passed；`test_mixed_format_toggle` 25 passed；
全量回归 2684 passed（仅 3 条既存失败：`test_flat_design` / `test_float_layer_rebind` /
`test_plain_text_docs`，与本次无关）；`ruff check` 改动文件全绿。

### 2026-12-26 修复：外部内容粘贴进文档丢失空行（空段落 / &nbsp; / 段尾 br）

诉求原文：「优化外部内容粘贴进文档的效果（当前存在丢失空行问题）」

#### 根因

- `services/html_to_markdown.py` 只在遇到 `<br>` 时才产出换行。外部富文本里的空行大多不是 `<br>`，
  而是**空段落**：Word 的 `<p class=MsoNormal><o:p>&nbsp;</o:p></p>`、网页 / 富文本的空 `<p></p>` /
  `<div></div>`、只包 `&nbsp;` 或零宽字符的块——这些块一个字符都不写，空行就丢了。
- 段尾 `<br>`（`<p>a<br></p>`，Shift+Enter 留下的空行）被下一块开始的「当前行有正文才换行」吞掉。
- 顺带：空 `<li></li>` 会让下一项拼成 `- - b`；`<td><b>x</b></td>` 的行内包裹符会写到表格前面
  （多出 `****`）。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `services/html_to_markdown.py` | 新增块帧 `_BlockFrame` + 帧栈（p / div / section / article / header / footer / h1~h6 / li / blockquote；ul/ol 作为列表范围帧）：块结束时按块自身内容收尾——写过可见文字 → 收尾本行（段尾 `<br>` 自然留一空行）；只有一个 `<br>`（`<p><br></p>` 空段落占位）→ 已是空行，不重复补；完全空块（`<p></p>` / `<p>&nbsp;</p>` / `<div></div>` / 零宽字符段落）→ 补一空行，连续空块逐个保留；只嵌子块（`<div><p>…</p></div>`）→ 子块已收尾，不重复补。块边界仍只保一个换行（不凭空加空行），引用内的空行带 `>` 前缀。 |
| 同上 | 块内 `<br>` 记数（`_mark_br`）、块内出现 pre / hr / 表格标记为非空块（`_mark_block`）；HTML 隐式闭合（`<li>a<li>b`、`<p>a<div>…`）先收尾上一项；块结束不再依赖下一块启动才换行。 |
| 同上 | 表格单元格内忽略块标签 / 行内格式标签：`<td><b>x</b></td>` 不再往表格前写 `****`；单元格仍只收文本。 |
| `services/paste_normalize.py` / `services/html_to_markdown.py` | 模块文档同步空行口径（空段落 / `&nbsp;` / 段尾 br 产出空行；相邻块只换行）。 |
| `tests/test_paste_normalize.py`（+15 条） | Word `&nbsp;` 空段落、空 `<p>` / `&nbsp;` 段落 / 空 `<div>` / `&nbsp;` span / 零宽字符段落、连续空段落、段尾 `<br>`（单 / 双）、引用内空段落与段尾 br 带 `>` 前缀、空 `<li>` 不吞并下一项、未闭合 `<li>` 自动收尾、相邻段落仍不凭空造空行、端到端 `handle_paste` 保留空行。 |
| `README.md` | 「智能复制粘贴」补充：富文本（浏览器 / Word / 外部编辑器）粘贴保留来源空行。 |

#### 验证

`tests/test_paste_normalize.py` 49 passed（原 34 + 新增 15）；`test_paste.py` / `test_line_clipboard_paste.py`
全绿；全量回归 2650 passed（仅 3 条既存失败，与本改动无关：`test_flat_design` /
`test_float_layer_rebind` / `test_plain_text_docs`）。`ruff check` 新增代码无告警。

### 2026-12-26 多光标 / 多行选区下块级语法快捷键逐行生效

诉求原文：「优化多光标、选中多行文本时，快捷键对语法激活的效果，使每行都生效（比如：多行选中时，按Ctrl+Shift+L激活任务列表，对选中的所有行配置为任务列表）」

#### 设计口径

- `set_block` 的行级文本块分支（段落 / 标题 / 无序列表 / 有序列表 / 任务列表 / 引用）统一走批量计划；目标行由 `_line_block_targets` 一处决定：多行 outward 选区覆盖的行（尾部落在下一行行首的行不计）→ 多光标主 / 副光标所在行（去重排序）→ 单光标 / 最近交互行兜底。
- 单光标、多行选区、多光标共用纯函数 `_line_block_plan`（新 raw + 旧 / 新前缀长度），转换规则只有一处真源；多行修改合并为一次历史记录、一次 `document.notify()` 重渲染，无实际变化不记历史。
- 选区端点与副光标偏移随前缀长度变化经 `_shift_cursor_off` 同步平移，保留反向选区方向与各光标选区；`_multi_cursor.remap_secondary_cursors(mapper)` 统一同步 ref / state。
- 批量转换跳过围栏岛屿（代码块 / 表格 / 公式 / 目录）、元数据与分隔线；结构块快捷键（`Ctrl+R` / `Ctrl+T` / `Ctrl+Shift+M` / `Ctrl+Shift+U`）保持单行语义。
- `Alt+C` 切换任务状态同样支持多行选区 / 多光标：对每个目标任务行批量切换，非任务行保持不动，合并为一次历史记录与一次重渲染。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/editor/_blocks.py` | 新增 `_line_block_plan` / `_line_block_targets` / `_bulk_protected` / `_task_toggled_raw` 与 `_format_line_blocks`；`set_block` 行级文本块走批量、结构块保持单行；`toggle_task_at_cursor` 支持批量切换；`toggle_task` 与 `set_block` 复用前缀长度 / 任务 raw 纯函数 |
| `views/editor/_multi_cursor.py` | 新增 `remap_secondary_cursors(mapper)`：批量行编辑后同步平移所有副光标偏移（保留选区端点） |
| `views/editor/_context.py` / `_contracts.py` | 新增装配槽 `remap_secondary_cursors`；`BlocksEnv` 依赖契约补 `outward_sel_ref` / `set_outward_sel` / `secondary_cursors_ref` / `remap_secondary_cursors` |
| `tests/test_block_format_multi.py`（新增，18 条） | 多行选区任务 / 标题 / 列表 / 引用 / 段落批量转换、尾部行首端点排除、反向选区保留、围栏 / 元数据 / 分隔线跳过、无变化不记历史；多光标批量转换与偏移 / 选区平移；Alt+C 批量切换；单光标回归；真实 `build_multi_cursor` 重映射 |
| `tests/test_key_bindings.py` | outward 选区激活时 Ctrl+Shift+L 仍路由到 `format_task` 的回归用例 |
| `README.md` | 功能特性与固定键说明补充多行 / 多光标批量生效口径 |

#### 验证

- `tests/test_block_format_multi.py` 18 passed；`test_key_bindings.py`、`test_editor_contracts.py`、`test_editor_wiring.py`、`test_code_block_defaults.py`、`test_task_smoke.py`、`test_outward_list_indent.py`、`test_selection_ops.py`、`test_extract_outward.py`、`test_blank_line_selection.py`、`test_editor_format.py`、`test_editor_helpers.py`、`test_boot_smoke.py`、`test_harness.py` 等相关回归合计 325 passed。
- 全量 `tests/`：2633 passed、2 skipped；5 项失败均为环境 / 既有无关项（git 根目录探测受 `tests/.tmp` 位于仓库内影响、代码块头部 tooltip / 浮动层复用 / 扁平化扫描）。

### 2026-12-26 修复：行内代码编辑态宽度失准（行尾/行首空白行仍点击落点与光标偏移）

诉求原文：「修复行内代码语法使用BUG：当编辑行内代码时，点击行内代码右侧文本时光标落点仍存在异常，且光标在行内代码里时也光标位置存在偏差」。

- **根因**：`parse_inline` 按既有语义会剥离行首/行尾 ASCII 空白（如用户复现行 `test.md`
  的 `` `teaewrq`wqerqwe ␠ `` 末尾空格），因此 `"".join(seg.raw)` 比 `line.raw` 短；
  `_line_raw_offsets_x` / `build_raw_to_flat_map` 的长度兜底把**整行**改按正文字体/字号重测，
  行内代码（等宽小字号、编辑态还要展开反引号）的宽度与渲染彻底分家 →
  光标在代码内偏移、点击代码右侧文本落点漂移。
- **修复**：`utils/segment_helpers.outer_whitespace_padding(line_raw, segments)` 识别
  「仅首/尾空白被剥离」场景：行首空白按零宽贴到内容起点（渲染也不显示缩进）；行尾空白
  保留可落点宽度（用 base 样式测量）；其余结构差异仍走旧兜底。`_line_raw_offsets_x` 与
  `build_raw_to_flat_map` 都先按此补位，保留逐段字体/字号测量与 raw→flat 映射。

| 位置 | 改动 |
| --- | --- |
| `utils/segment_helpers.py` | 新增 `outer_whitespace_padding`：段拼接相对行源码仅缺首/尾空白时返回剥离量 |
| `views/pixel_layout.py` | `_line_raw_offsets_x` 长度兜底：首空白零宽补位 / 尾空白按 base 测量递增，不再整行重测 |
| `views/_spans.py` | `build_raw_to_flat_map` 长度兜底：首空白映射 flat 0 / 尾空白映射 flat 末尾 |
| `tests/test_inline_code_cursor.py` | 增至 52 条：新增带行尾空白的真实复现行、首尾剥离空白的 offsets / 点击右侧文本 / raw→flat 回归 |

验证：`tests/test_inline_code_cursor.py` 52 passed；解析 / 选区 / 渲染 / 上下标 / 头文件相关回归 346 passed。

### 2026-12-26 修复：上标语法渲染成下标样式（上下标视觉无区分）

诉求原文：「修复BUG：上标语法渲染异常（当前上标语法也渲染成了下标的样式）」。

- **根因**：`styles.segment_style` 给 SUPERSCRIPT / SUBSCRIPT 返回了完全相同的样式
  （同字号 `base-4`、同色 `supsub_fg`），而 `ft.TextSpan` 不支持逐 span 基线偏移、
  Flet 1.2 也没有 WidgetSpan / Transform 叠层可用 → 两者都躺在基线上，上标看起来就是小字。
- **实现**：内容 span 写入语义 `data`（`cs-script-superscript` / `cs-script-subscript`），
  由 `segment_view` 统一产出并在选区 / 搜索 / 视觉行切片 / 勾选样式变换中保留；
  `_spans.maybe_stack_multi` 对含上下标的视觉行把上下标内容从底线 Text 拆出：
  底线用**透明占位**保留字宽与基线盒，上下标内容作为独立 `ui.Text` 叠在上层，按语义
  垂直偏移（上标 `-0.34×字号` 抬高、下标 `+0.20×字号` 降低），叠层统一排在全部底线 Text
  之后避免被下一行遮挡；底线与叠层都追加零宽锚点 span，保证两段 Text 的行盒/基线由
  同一 base 字号决定。横向位置用与光标/命中同源的 `measure_text_width` 逐 span 累加，
  光标偏移与点击命中不变。

| 位置 | 改动 |
| --- | --- |
| `views/segment_view.py` | 新增 `SCRIPT_SPAN_SUPERSCRIPT` / `SCRIPT_SPAN_SUBSCRIPT` / `SCRIPT_SPAN_KINDS` 与 `_script_span_data`；`segment_to_span` / `segment_to_spans_partial` / `raw_to_visible_spans` 给上下标内容 span 写入 `data`（编辑态标记不标） |
| `views/_spans.py` | `apply_checked_style` / `decorate_search_hits` / `slice_spans_for_visual_line` 保留 `data`；新增 `_script_shift` / `_span_measure_width` / `_transparent_script_style` / `_split_script_spans`；`maybe_stack_multi` 为含上下标行构建透明占位底线 + 垂直偏移叠层（含零宽基线锚点），无上下标行仍走原单一 Text 快捷路径 |
| `tests/test_sup_sub_rendering.py`（新） | 6 条：语义标记 / 上标抬高且下标降低 / 透明占位保留宽度 / 叠层横向位置等于前缀实测宽度 / 激活态带上标标记仍抬高 / 切片与勾选样式保留语义标记 |

验证：`tests/test_sup_sub_rendering.py` 6 passed；扩展语法 / 渲染 / 行视图 / 光标 / 选区相关回归 343 passed；启动冒烟 / 行身份 / 行高上报 40 passed。

### 2026-12-25 修复：编辑行内代码时点击右侧文本光标落点异常

诉求原文：「修复行内代码语法使用：当编辑行内代码时，点击行内代码右侧文本时光标落点异常
（分析是未正常计量编辑态的行内代码文本宽度）」。

- **根因 1（raw 被规范化导致长度失配）**：`parser/inline.py` 把行内代码段 `raw`
  重写成单反引号 + 裁剪后内容（`` ``co`de`` `` → `` `co`de` ``、`` ` x ` `` → `` `x` ``），
  `"".join(seg.raw) != line.raw`。`pixel_layout._line_raw_offsets_x` 的长度兜底于是把整行
  改按**正文字体/字号**重测，编辑态行内代码展开围栏后宽度与渲染/命中失准，点击右侧文本
  落点偏移。现 `InlineToken` 新增 `markup` 保留原始围栏与填充空白，`Segment.raw` 原样
  保存（行源码不变、可往返）；`split_seg_for_display` 对行内代码按任意长度反引号围栏 +
  CommonMark 首尾填充空白拆分：围栏与填充空白作为标记（折叠零宽、编辑态灰色可见），
  内容用规范化文本 `seg.text`，各 piece 长度之和恒等于 `raw`（光标偏移/raw→flat 映射长度守恒）。
- **根因 2（渲染与测量字体/字号口径分家）**：行内代码渲染样式未带 `font_family_fallback`
  （测量按随包普惠体回退、渲染落到系统默认回退），且字号下限不一致（渲染 `base-1`
  vs 测量 `max(base-1,12)`）。现新增 `styles.inline_mono_font_size` 为渲染/测量唯一口径，
  行内代码/行内公式样式成对下发 `ui.monospace_font_fallback()`；所有重建 TextStyle 的
  路径（选区/标题/标记/勾选删除线等）都透传 `font_family_fallback`。

| 位置 | 改动 |
| --- | --- |
| `parser/_inline.py` | `InlineToken.markup`（codespan 原始源码片段）；`_parse_codespan` 同时产出展示内容与原始 markup |
| `parser/inline.py` | CODESPAN 的 `Segment.raw` 保留 `tok.markup`，`text` 仍为规范化展示内容 |
| `utils/segment_helpers.py` | 新增 `_split_codespan_for_display`：支持多反引号围栏 / 首尾填充空白，piece 长度守恒 |
| `styles.py` / `views/pixel_layout.py` | `inline_mono_font_size` 单一字号口径；行内代码/行内公式样式带等宽回退链 |
| `views/segment_view.py` / `views/_spans.py` / `views/rendered_line.py` | TextStyle 重建路径全部保留 `font_family_fallback` |
| `tests/test_inline_code_cursor.py`（新） | 42 条：raw 保真与往返 / 拆分长度守恒 / 多光标位置宽度对齐 / 编辑态点击右侧文本正确命中 / 字号回退链与口径 / raw→flat 映射 |

验证：`tests/test_inline_code_cursor.py` 42 passed；解析 / 选区 / 渲染回归 332 passed。

### 2026-12-25 配置扩展语法：上标 `X^2^` / 下标 `H~2~O` 可独立开关

诉求原文：「配置扩展语法支持：上标、下标语法：上标 X² 写作 X^2^；下标 H₂O 写作 H~2~O。」

- **设置入口**：设置 → 编辑 →「扩展语法」卡片，上标 / 下标两个独立开关（`markdown_superscript`、
  `markdown_subscript`，默认开启）；说明文案用「源语法 → 渲染结果」：`X^2^` 渲染为 X²、
  `H~2~O` 渲染为 H₂O。
- **语义**：开启时按语义段渲染（`<sup>` / `<sub>` 导出）；关闭时解析器不识别对应语法，
  编辑区与 HTML 导出均按原始文本显示，行 `raw` 与文档源码不变，切换后不标记脏。
  上标 / 下标开关互相独立，也不影响删除线 `~~...~~` 等其它扩展语法。
- **即时生效**：切换开关后 App `use_effect` 对已打开文档（含对比两侧）调用
  `parser.reparse_document` — 保留行身份 / 行号 / 光标，仅刷新 `segments` 并单次通知；
  `LineView` / `TableView` 新增 `extensions_sig` memo 失效 prop（整行只有单个包裹段时
  段数不变也能刷新）。
- **口径一致**：`styles.sup_sub_font_size` 统一渲染与测量字号（比正文小 4 号、下限 10）；
  `pixel_layout._seg_font_metrics` 计入上下标及其组合格式（修复光标 X 偏移误差）；
  亮色 `supsub_fg` 提高到 `#5C6573`（WCAG AA 对比度）。

| 位置 | 改动 |
| --- | --- |
| `parser/options.py`（新） | `MarkdownExtensions`（不可变值对象）/ `DEFAULT_EXTENSIONS` / `EXTENSION_SETTING_KEYS`（键名唯一真相）/ `extensions_from_settings` / `active_extensions` / `set_active_extensions` / `extensions_signature` |
| `parser/_inline.py` | `parse_inline_tokens(..., *, extensions=None)`；主正则按开关组合编译并 `lru_cache`；关闭的规则不进入 alternation，语法自然退回字面文本；递归子解析沿用同一配置 |
| `parser/{inline,block,reparse,html,serialize}.py` | 解析 / 行重建 / 重解析 / HTML 导出全链路透传可选 `extensions`（显式传入即纯函数，可复算）；新增 `reparse_document` 整篇重解析（保留行身份、不标记脏） |
| `services/export.py` | pandoc 导出（HTML / Word / PDF）按生效配置追加 `-f markdown-superscript` / `-subscript`，关闭后字面文本与编辑器一致；纯 Python HTML 回退路径自动读生效配置 |
| `config/settings.py` | `DEFAULT_SETTINGS` 新增 `markdown_superscript` / `markdown_subscript`（默认 `True`，旧设置缺键自动补齐） |
| `views/settings_dialog.py` | 编辑页新增「扩展语法」卡片（`_extensions_card`）：上标 / 下标两个开关 + 文案示例 |
| `app/__init__.py` | 渲染期同步 `set_active_extensions(extensions_from_settings(settings))`（早于初始解析 / 会话恢复）；`use_effect` 监听开关变化并重解析已打开文档 |
| `views/editor/_render.py` / `views/line_view.py` / `views/table_view.py` | 传递 `extensions_sig` 作为 memo 失效 prop |
| `styles.py` / `views/pixel_layout.py` | `sup_sub_font_size` 单一字号口径；测量计入上下标字号；亮色上下标文字色提升对比度 |
| `tests/test_extended_syntax.py`（新） | 19 条：默认解析 / 组合格式 / 设置映射与旧文件补键 / 开关语义与删除线隔离 / raw 与 HTML 导出 / pandoc 导出参数 / 生效配置 / 整篇重解析保留行身份 / 字号测量口径 / 设置面板开关渲染与回调 / 真实 App 端到端切换重解析 |
| `README.md` / `AGENT.md` / `docs/cmsite/_content.py` | 功能说明、模块映射与文档示例同步 |

验证：`tests/test_extended_syntax.py` 19 passed；解析 / 设置 / 渲染 / 契约回归（`test_native_markdown`、
`test_settings_dialog`、`test_app_contracts`、`test_render_memo`、`test_line_*`、`test_table_inline_render`、
`test_export`、`test_boot_smoke` 等）全绿；仅 `test_table_view_native` 1 条既有 `uv.lock` 缺失失败（与本次无关）。

### 2026-12-25 修复：外部编辑器复制 Markdown 粘贴后引用 / 列表被异常拆行

- **根因**：Typora / Obsidian / 浏览器复制渲染后的 Markdown 时，引用与列表项内部会带
  段落块（`<blockquote><p>…</p></blockquote>`、`<li><p>…</p></li>`）；HTML→Markdown
  转换器在 `<p>` / `<div>` 开始时无条件补换行，导致产出 `>` 换行 `正文`、`- ` 换行 `项`，
  粘贴后无法解析为引用 / 列表。
- **修复**：`services/html_to_markdown.py` 增加行前缀上下文：
  块开始只在当前行有正文时换行（前缀行与正文保持同一行）；引用块内换行自动补齐 `> `；
  列表项首段与 `- ` / `1. ` 同行，嵌套列表与列表续行保持缩进；
  用 `_prefix_line` 区分转换器写的前缀与源文本字面 `>`/`-` 行（VS Code div 源码不被误判）。
- 同步覆盖引用多段、引用内换行、无序 / 有序 / 嵌套列表内嵌 `<p>`、引用内列表、
  松列表续行等场景；`tests/test_paste_normalize.py` 增至 34 条。

### 2026-12-25 修复：外部编辑器复制 Markdown 粘贴后空行异常（多空行 / 空行丢失）

- **异常多空行的根因**：`services/html_to_markdown.py` 在每个块边界（标题 / 段落 / div 行）
  无条件补双换行，即使来源文本没有空行 → 粘贴后标题、段落之后凭空多出空段落。
  现改为块边界只保证单换行；来源里的空块（VS Code `<div><br></div>`、富文本
  `<p><br></p>`）与 `<br><br>` 才产生空行，连续空块按原数量保留（不再压缩 3+ 换行）。
- **保留原生空行**：`services/paste_normalize.py::normalize_pasted_markdown` 只统一
  CRLF/CR（纯空白文本归一为空），不再删除围栏块之外的任何空行；外部复制的标题 /
  段落 / 代码围栏间与围栏内空行、连续多空行全部原样保留。
- `handle_paste`（整行剪贴板与多行分支）与 `handle_paste_plain` 保持整行剪贴板末尾
  换行标记语义，同时不丢正文空行；`tests/test_paste_normalize.py` 重写为 23 条覆盖上述场景。

### 2026-12-25 修复：右键菜单「打开文件位置」「重命名」等点击无反应（静默丢事件）

- 根因在 cs-ui `float_layer.py` 的复用分支：浮层宿主重渲染后，新子树只迁移了控件 `_i`，
  没有重绑 `_parent` 也没有登记回 session 索引；事件护栏把不在索引里的控件判为已卸载，
  点击事件被静默丢弃（无报错、菜单不收起）。
- 修复：复用分支 `page.update()` 后调用 `bind_subtree_controls`，逐层重绑父子链并按当前
  `_i` 写回 session 索引；文件树与标签共用的右键菜单、其他浮层面板在重渲染后点击均恢复。
- 回归：cs-ui `scripts/_float_layer_logic.py` + 项目 `tests/test_float_layer_rebind.py`。

### 2026-12-25 文件树 Shift 多选与批量拖拽移动

- 文件树支持 Shift+点击从锚点连选多行（不打开文件 / 不展开文件夹）、Ctrl+点击增删选区；
  普通点击仍替换选区并保持原有的打开 / 展开行为。
- 拖起选中行即拖出整个选区（预览标签显示「N 个项目」），拖到文件夹行或根空白区批量移动；
  未选中的行仍只拖自己。目标落在任一待拖文件夹内时整组拒绝，父文件夹与其子项同时选中
  只移动父文件夹。
- 选区按可见行顺序保存并随折叠 / 过滤 / 删除自动收敛；多选行以更实的主题色底区分，
  描边仍只留给焦点行。批量移动成功后同步标签路径、汇总 snack 提示并刷新文件树。
- 纯逻辑独立为 `views/_tree_selection.py`（选区推导 / 收敛 / 载荷 / 路径重映射），
  批量移动落到 `services/file_ops.move_paths`；新增 `tests/test_sidebar_multi_select_drag.py` 20 条。

### 2026-12-25 适配 cs-ui 1.2.1（flet 1.2.1 正式版）更新

cs-ui 今日提交至 1.2.1（flet 1.2.1 正式版基线）：清理了旧版兼容/冗余元素，
`CodeEditor` 的键盘处理改为按 `ft.KeyboardKey` 枚举比对，并移除了应用侧
`uses_simple_edit()` / `_PLAIN_SIMPLE_EDIT_LINES` 这类经验策略（保留
`CodeEditor(simple_edit=True)` 通用能力）。本项目按新的公共面完成适配：

| 位置 | 改动 |
| --- | --- |
| `views/code_block.py` | 大文件单层编辑阈值收归编辑器自己的策略：`_PLAIN_SIMPLE_EDIT_LINES = 80` 与 `uses_simple_edit()` 在项目侧实现，不再调用 cs-ui 已移除的私有辅助 |
| `views/cursor_layer.py` / `views/file_dialogs.py` / `views/frontmatter_settings.py` / `views/git_branch_menu.py` / `views/git_widgets.py` | flet 1.2 弃用的 `InputBorder.OUTLINE` 与 `TextField.border_radius` 统一去掉或改为 `border=ui.OutlineInputBorder(...)`（1.3.0 会删除旧写法） |
| `views/settings_dialog.py` | 下拉选项从旧 `ui.dropdown.Option` 改为 `ui.DropdownOption(key=..., text=...)` |
| `tests/test_code_block_native.py` | CodeEditor 键盘事件按真实 flet 1.2 形态构造（`ft.KeyboardKey.ESCAPE` / `TAB`），不再用已不匹配的全小写字符串 |
| `tests/test_flet12_compat.py`（新增 8 条） | 护栏：依赖下限 `cs-ui>=1.2.1,<1.3`、`KeyboardKey` 枚举键名的组合键/可打印字符归一、源码不得回流弃用的输入框边框 API（AST 扫描） |
| `pyproject.toml` / `README.md` / `AGENT.md` / `docs/cmsite/_content.py` | 依赖下限与文档版本口径统一为 `cs-ui >= 1.2.1, < 1.3` |

验证：

- `tests/test_code_block_native.py` 86 passed；`tests/test_flet12_compat.py` 8 passed。
- 受影响回归（设置 / 头文件 / Git / 文件对话框 / 源码视图 / 滚动范围）全绿；
  全量剩余 4 条既有环境性失败与上一条目相同（与本次改动无关）。

### 2026-12-24 修复：保存失败 PermissionError（WinError 5）与「强制保存」点击 TypeError

现场（用户机器日志）：

- `17:33:32` 保存 `0-InBox-TODO-待办事项.md`：`write_text_atomic` 的
  `os.replace(tmp, path)` 抛 `PermissionError: [WinError 5] 拒绝访问`，保存失败。
- `17:33:45` 在失败弹窗点「强制保存」：`page.run_task(ctx.force_save_doc, tab_index)`
  抛 `TypeError: handler must be a coroutine function`，点击回调直接崩、强制保存未执行。

#### 根因

1. Windows 的 `os.replace`（`MoveFileExW(REPLACE_EXISTING)`）在目标文件被其他
   进程/线程打开且未允许删除共享（资源管理器预览窗格、同步盘、杀毒扫描、本程序
   其他线程读取原文件做备份）时直接报 WinError 5/32/33；原实现一次失败就放弃，
   哪怕只是几十毫秒的短暂占用。同路径写入也未串行化：自动保存（后台线程）与
   手动/同步保存可能同时写同文件，互相挡住对方的替换句柄。
2. `force_save_doc` 写成同步函数，而 `page.run_task` 只接受协程函数，导致
   「保存失败 → 强制保存」这条兑底路径永远点不动。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `services/file_io.py` | `write_text_atomic`：同路径进程内串行化（`_path_lock`）；`os.replace` 遇 Windows 占用（WinError 5/32/33）退避重试（0.02→0.2s，约 0.5s）；重试耗尽且目标可写时退化为「原地覆盖 + 写后 SHA256 校验」；目标带只读属性提前报明确提示；彻底失败时翻译成可操作文案（被预览窗格/同步盘/其他编辑器占用）并清理临时文件、原文件不变 |
| `app/_file_io_ops.py` | `force_save_doc` 改为 `async def`；整篇拼接 + `write_text` + 失败兑底备份搬进后台线程（`_force_write_snapshot`），与 `save_doc` 一致不占 UI 线程 |
| `app/_file_dialogs.py` | 「强制保存」改调度 `_run_force_save` 协程包装：await 异步实现、兼容装配未就绪时的同步 no-op |
| `tests/test_backup.py` | 新增 4 条：短暂占用重试成功 / 持续占用退化为原地覆盖 / 彻底失败的可操作提示与临时文件清理 / 只读属性提示 |
| `tests/test_nonblocking_io.py` | 新增 `force_save_doc` 是协程函数且写盘在后台线程的护卫用例 |
| `tests/test_file_dialogs.py` | 新增「强制保存」点击经 `run_task` 调度协程函数、兼容同步 no-op 的回归 |

#### 验证

- `tests/test_backup.py` / `tests/test_file_dialogs.py` / `tests/test_nonblocking_io.py`：104 passed。
- 全量回归：2474 passed、2 skipped，4 条既有环境性失败（与本次改动无关：
  `test_flat_design` 阴影、`test_plain_text_docs` 代码块语言提示、`test_shortcut` 缓存、
  `test_table_view_native` 旧依赖扫描）。
- 真实复现：本机对已另持有读取句柄的文件调用 `write_text_atomic`，由原先抛
  WinError 5 改为重试后自动退化为原地覆盖写入成功（日志：「原子替换被占用，
  已退化为原地覆盖写入」），无临时文件残留。

### 2026-12-21 修复：点开链接时异步任务崩溃（`page.launch_url` 已移除）

现场：`logs/crash-20261221-202614-task.log`（用户机器快照）——点击超链接后
`views/segment_view._open_link_url.<locals>._launch` 调 `page.launch_url(...)` 抛
`AttributeError: 'Page' object has no attribute 'launch_url'`（flet 1.2 已移除该 API）。

#### 现状与加固

- 打开链接已统一迁到 `services/url_ops.py`（flet 1.2 `UrlLauncher` 服务 +
  `web_only_window_name="_blank"`），源码中不再有旧的 `page.launch_url` /
  `web_popup_window_name`；编辑器超链接、表格单元格、帮助菜单、关于页外链同一入口。
- `open_url` 的 `_launcher_for` 构造调用补上异常保护：服务构造失败（API 变化 /
  无页面上下文）与调度、`launch_url` 失败一样返回 `False` 并只记 debug 日志，
  不再从点击回调冒泡；`ui.context.page` 读取也统一兜住异常。
- `tests/test_link_open.py` 新增构造失败不冒泡用例。

#### 验证

- `tests/test_link_open.py`（19 条）、`tests/test_table_inline_render.py` 全绿。

### 2026-12-21 修复：最后一行生成代码块时无法往代码块下方编辑

诉求原文：「修复BUG：最后一行生成代码块时，无法往代码块下方编辑」

#### 根因

- 代码块是围栏岛屿（无行内文本光标可落）。在文档末行执行 `set_block(CODE)`（Ctrl+R / 工具栏「代码块」）或由 ` ``` `+回车触发围栏创建时，只把末行替换成 CODE 行，**没有下方承接行**。
- 此后无论点击内容下方空白（末行 CODE 走 `_on_tap_doc_end` 进入代码块正文末尾）、还是 Ctrl+End / 方向键，都只能在代码块内部/浏览态徘徊，光标无法落到代码块下方，用户无法继续往下写内容。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/editor/_blocks.py`（`set_block` CODE 分支） | 目标行是文档末行时，在代码块后追加一个空段落行（`parser.parse_markdown("").lines[0]`，Typora 式尾随段落）；非末行不追加，避免引入多余空行 |
| `views/editor/_cursor.py`（`on_submit` 围栏触发分支） | 同上：` ``` `+回车 在末行生成代码块时补尾随空段落 |
| `tests/test_code_block_defaults.py` / `tests/test_cursor_fence_submit.py` | 新增末行生成补空段落 / 非末行不补 的单元用例 |
| `tests/test_tap_below_doc_end.py` | 新增真实渲染集成用例：生成后的形态点击代码块下方空白，光标落到尾随空段落（可继续编辑） |
| `README.md` | 代码块特性行补充「末行生成代码块时在下方补一个空段落承接光标」 |

#### 口径

- 生成后光标状态保持原样（浏览态停在代码块行，待点击进入编辑），只是文档末尾多了一个可编辑空段落：点击代码块下方空白 / Ctrl+End 均可落到该段落继续写内容。
- 纯文本文档（整篇一个 CODE 行）不受影响（`set_block` 早返回，`on_submit` 不处理围栏行）。
- 已打开的文件末行仍是代码块（无尾随换行）时保持原行为（点下方空白进入代码正文末尾），本次只动「生成」路径。

#### 验证

- 新增用例全绿；相关回归（代码块 / 光标点击路由 / 段落跳转 / 契约装配）全绿；全量回归除 5 条既有环境性失败外全绿。

### 2026-12-21 优化超链接支持：Ctrl+左键在浏览器打开，普通左键仍是编辑光标

诉求原文：「优化超链接支持：Ctrl+鼠标左键点击时浏览器打开网站（仅鼠标左键点击时仍为编辑的光标）」

#### 背景 / 根因

- **打开链接这一步此前是坏的**：`views/segment_view._open_link_url`、设置「关于」页外链、帮助菜单都还在调 `page.launch_url(url, web_popup_window_name=...)`——这是旧版 flet 的 API，当前 flet 1.2 的 `Page` 上已没有 `launch_url`，点下去只会在异步任务里抛 `AttributeError`，浏览器根本不会打开。flet 1.2 的正路是 `UrlLauncher` 服务：`await UrlLauncher().launch_url(url, web_only_window_name=...)`。
- **普通左键曾会直接打开浏览器**：表格单元格的行内链接由 `segment_to_span(..., link_click=True)` 绑了 `on_click`（单击即开浏览器，进不了编辑）；编辑器行内链接一直不绑 span `on_click`，靠点击入口判定 Ctrl+Click，两边口径不一致。
- **Ctrl 判定只信 ref 会误判**：`ctrl_pressed_ref` 由 `page.on_keyboard_event` 的 Ctrl 状态维护——KeyUp 在窗口失焦 / 控件重建的焦点空档会丢（ref 残留 True → 之后普通左键点链接被误当成 Ctrl+Click 打开浏览器）；拆分 / 对比模式下每侧编辑器各持一份 ref，KeyDispatcher 只同步「焦点侧」，在另一侧 Ctrl+Click 读到的仍是 False。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `services/url_ops.py`（新增） | `open_url(url)`：每页复用一个 `ui.UrlLauncher` 服务，`page.run_task` 异步 `launch_url(url, web_only_window_name="_blank")`；无页面上下文 / 空 URL / 启动失败返回 False 并只记 debug 日志（不打断点击处理） |
| `views/_line_helpers.py` | 新增 `_ctrl_key_down()`（Windows `GetAsyncKeyState(VK_CONTROL)` 物理键查询，同 `key_bindings._arrow_key_still_down` 做法）与 `ctrl_held(ref)`（物理键优先、查不到时（非 Windows）回退 ref）；`_open_link_if_ctrl` 改用它 |
| `views/segment_view.py` | `_open_link_url` 委托 `url_ops.open_url`；删掉 `_click_open_link` 与 `link_click` 开关（超链接 span 不再绑「单击打开浏览器」，只留 URL tooltip）；`segment_to_spans_partial` 同步去掉该参数 |
| `views/_spans.py` | 移除已无意义的 `link_click=False` 传参 |
| `views/table_view.py` | 单元格链接文字改绑 Ctrl 感知回调（`_cell_link_click_handler`）：**Ctrl+左键 → 打开浏览器；普通左键 → `_start_edit` 进入该格编辑**（TextSpan 点击优先于 DataCell.on_tap，普通左键的进编辑要显式做）；`_render_cell_spans` 增 `link_click_handler` 参数、默认不绑点击；`TableView` 新增 `ctrl_pressed_ref` prop |
| `views/editor/_render.py` | TableView 传入 `ctrl_pressed_ref` |
| `app/__init__.py` / `app/_context.py` / `app/_render.py` / `views/editor/__init__.py` | Ctrl 状态 ref 改为**全应用共享**（App 建一只 → `_editor_common` / `_diff_common` 下发给每个 `MarkdownEditor`，未传时局部 ref 兜底，同 `arrow_repeat_ref` 模式）：拆分 / 对比两侧编辑器共读同一个 Ctrl 状态（KeyDispatcher 只同步焦点侧 `actions.ctrl_pressed_ref` 也覆盖全部视口） |
| `app/_render.py` / `views/global_menu.py` | 「关于」页外链 / 帮助菜单外链改走 `url_ops.open_url`（同一入口，顺带修好本来也坏的打开） |
| `tests/test_link_open.py`（新增 18 条） | 物理键优先于 ref、非 Windows 回退 ref、Ctrl+左键打开且不定位光标（真实 `RenderedLine` 手势）、普通左键定位光标不打开、ref 残留 True 不劫持普通左键、点链接外不打开、`open_url` 走 `UrlLauncher` 且每页只构一个服务、无页面上下文 / 空串 / `launch_url` 抛错都静默、源码不许再出现旧 `page.launch_url`、表格单元格 Ctrl 打开 / 普通左键进编辑、编辑器接受共享 ctrl ref / 不传时局部兜底、单编辑器 + 拆分 + 对比公共 props 都注入共享 ref |
| `tests/test_table_inline_render.py` | 链接默认不绑 `on_click`；新增 `link_click_handler` 路由用例 |

#### 交互口径

- 编辑器行内（段落 / 标题 / 列表 / 引用 / 任务项）与表格单元格统一：**Ctrl+鼠标左键点链接文字 → 系统默认浏览器打开**，不移动光标、不进入编辑；**普通左键 → 仍是编辑光标**（行内定位光标 / 单元格进编辑）。
- 链接 span 仍保留 URL tooltip（悬停预览完整地址）；选区态 / 拖拽选中文本不绑任何打开回调，不误开浏览器。
- 进程内渲染夹具验证（`tests/test_link_open.py` + 全量回归除 4 条既有环境失败外全绿）；真机行为请以实际运行确认。

### 2026-12-21 优化：文件功能区右键菜单改用页面浮层（参考标签右键效果，极速响应）

诉求原文：「优化文件功能区右键上下文菜单，（参考标签的右键效果）保持极速响应」

#### 设计口径

- 参考标签右键菜单（cs-ui `AdvancedTabs` + `ui.use_float_layer`）：页面浮层自绘卡片、指针定位并夹进视口、点击外部收起，无原生弹窗路由与展开动画。
- 文件功能区（文件树行 / 文件夹行 / 最近文件行 / 空白区）此前用零尺寸共享原生 `ContextMenu` + effect 异步 `open()`：右键要绕「重渲染 Sidebar → effect → 异步 open → 原生弹窗动画」。现改为同一浮层路径：
  - `FileMenuState`（`@ui.observable` 小对象，Sidebar 持 ref 写入）只驱动唯一订阅者浮层组件 `FileContextMenuLayer` 重渲染；右键不重建 Sidebar / 文件树 / 编辑器（夹具实测单次右键周期约 1.9ms，Sidebar 渲染体身份不变）。
  - 浮层面板由 `views._menu_items.menu_panel` 用既有条目工厂产出，版面与标签右键菜单逐像素同档（212 宽 / 32 行高 / 16 图标 / 8 分隔 / Radius.LG 圆角 + 1px 发丝边 + elevation 3 轻阴影 + 4px 内边距；行定宽 204、圆角 6、ink 悬停）。
  - 位置按标签同口径 `clamp_menu_position` 夹进视口（8px 边距）；点击条目先收起浮层再执行动作；点击外部遮罩收起并复位行 / 空白分流标志；文件面板切走 / 侧栏关闭时收起。
  - 条目仍按需构建：未右键不建菜单控件、不调条目工厂；空白区菜单抽为纯工厂 `blank_context_items`。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/_menu_items.py` | 新增 `menu_panel`（浮层面板 + 高度）、`clamp_menu_position`、`ROW_WIDTH` / `MENU_MARGIN` |
| `views/_file_menu.py`（新增） | `FileMenuState`（observable）+ `FileContextMenuLayer`（`ui.use_float_layer` 浮层） |
| `views/_widgets.py` | 新增 `blank_context_items`；`_wrap_blank_context_menu` 改为纯右键触发器（不再建 ContextMenu 载体） |
| `views/sidebar.py` | 去掉 row_menu state / 共享 ContextMenu 载体 / effect open；接入 FileMenuState 与浮层组件 |
| `tests/test_context_menu_lazy.py` | 重写为浮层护栏：不预建、右键仅重渲染浮层组件、指针定位与夹取、点击先收起再执行、外部收起后空白菜单仍可弹 |
| `tests/test_context_menu_style.py` | 新增浮层面板比例 / on_pick / 禁用态 / 位置夹取护栏；空白菜单改测纯工厂 |
| `tests/test_flat_design.py` | 阴影白名单加入 `_menu_items.py`（浮层菜单面板） |

#### 验证

- `test_context_menu_lazy.py`、`test_context_menu_style.py`、`test_flat_design.py`（除既有正文阴影扫描项）、侧栏 / 标签 / 表格 / 接线相关用例通过。

### 2026-12-20 修复：拖选期间界面无响应（失效控件事件反复触发全树扫描）

现象：`logs/crash-20261220-202916-freeze.log`（用户机器现场）——主线程心跳停 5.1s，
时间线最后一步是「开始拖选 行=17 偏移=7」，线程栈卡在
`Session.__find_live_control` 的递归扫描里（`event_guard._resolve` → 原实现）。

#### 根因

- 上一次护栏（12-13）把失败扫描结果记进负缓存，但**每次 `patch_control` /
  `get_page_patch` 都会清空整个缓存**。拖选时每一下 `pan_update` 都要重渲染 →
  发补丁 → 缓存被清空；客户端还在持续上报旧控件 ID 的事件，于是同一个失效 ID
  的每个事件都再扫一遍整棵控件树（实测 1000+ 控件单次扫描 20–60ms；连续事件 +
  补丁交替就能把主线程占满数秒）。
- 另外 flet 控件协调会**迁移 `_i`**（同一 ID 可以重新绑定到新实例），所以
  「ID 用过就再也不出现」不成立，也解释了为什么当初只能靠清空缓存保证正确。

#### 修复（`utils/event_guard.py`）

- **索引缺失直接短路**：`session._Session__index`（弱引用索引）在每次补丁后收录
  所有挂载控件；`control_id not in index` ⇒ 已卸载 / 从未挂载，原实现扫完整棵树
  也只会返回 `None` —— 直接返回 `None`，一次扫描都不做。失效 ID 的事件风暴成本
  从「每事件一次全树扫描」降为零。
- **正向身份缓存**：索引里还有候选但挂载链断掉、原实现扫树找回时，按
  `cached is index.get(id)` 缓存结果；同一对象再解析直接命中缓存。索引里的实例被
  补丁换成新对象（同 ID 重新绑定）时身份比较失效，自动回到原实现 —— 不会拦住
  重新挂载的控件。
- **慢解析留痕**：真正走到原实现且耗时 ≥ `SLOW_RESOLVE_MS`（200ms）记 WARNING
  （control_id + 耗时），后续再冻结可从日志直接确认事件控件来源。
- **降级保底**：拿不到 `_Session__index` 时退回旧「负缓存 + 补丁清空」模式。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `utils/event_guard.py` | 索引缺失短路 + 正向身份缓存 + 慢解析告警 + 降级模式；`stats()` 新增 `mode` / `slow` |
| `tests/test_event_guard.py` | 重写为 12 条行为护栏：失效 ID 零扫描、真实控件解析与缓存命中、同 ID 重新绑定不被拦、慢解析告警、降级模式负缓存、缓存在上界、启动安装 |

### 2026-12-20 修复拆分开启时标签异常消失

诉求原文：「修复BUG：拆分开启时，标签异常消失」

#### 根因与修复

- 根因：上一次跨栏拖放把空白区 `DragTarget` 包在标签栏 viewport 外层（`expand=True`）——在 Flet/Flutter 布局下这个外层 DragTarget 让视口宽度塌成 0，拆分模式下左右两组标签栏只画空白底条，标签全部不可见（单栏未启用跨栏拖放所以不受影响）。
- 修复：viewport 恢复为 Row 的直接子项（原布局路径不变）；空白区拖放目标改放到 Stack 首个子项（带 `left/top/right/bottom` 定位的 Container 内，`DragTarget(expand=True)` 承载双击新建/空白拖放），事件与共享拖拽组语义不变。
- 新增 cs-ui 逻辑回归断言：跨实例配置下 viewport 必须是 Row 直接子项 Container，空白区 DragTarget 在 Stack 内部且组键与标签一致。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `../cs-ui/src/ui/layout/advanced_tabs.py` | `_build_viewport` 不再外层包 DragTarget；空白区拖放目标移入 Stack 的定位 Container |
| `../cs-ui/scripts/_advanced_tabs_logic.py` | 新增 3 项结构回归断言（169→172 项） |

#### 验证

- 真机探针：拆分开启后左右两组标签正常显示；从左栏拖一枚标签到右栏空白区成功合并为单栏（左侧唯一标签被拖空自动收起拆分）。
- cs-ui `_advanced_tabs_logic.py`：172 项全部通过；`test_tab_bar_advanced.py`、`test_tab_management.py`：64 passed。

### 2026-12-20 拆分模式支持拖拽标签在左右标签栏之间移动

诉求原文：「拆分开启时，支持拖拽标签在左右之间移动」

#### 设计口径

- cs-ui `AdvancedTabs` 新增通用跨实例拖放能力：`drag_group`（相同值的多个实例共享拖拽组，标签可互拖）与 `on_tab_drop(key, index)`（外部标签拖入回调，插入位置按目标标签中心对中心决定前后，落在空白区 = 末尾）；固定区仍与普通区隔离，同实例排序仍走 `on_reorder`。空白区悬停时给出淡色高亮反馈。
- 项目标签栏适配层 `TabBar` 透传 `drag_group` / `on_tab_drop`；拆分渲染 `_group_tab_bar` 给左右两栏传同一拖拽组，回调路由到 `move_tab_to_group(key, dest_group, dest_index)`。
- 跨组落库：只改被拖标签的 `group` 字段并调整全局顺序（其它标签相对顺序不变）；被拖标签成为目标组激活标签并聚焦目标组；源组原激活被拖走时选右邻 / 左邻（与关闭一致），仅激活标签变化的一侧递增会话；任一组被拖空时自动收起拆分并统一为单组（group 0）。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `../cs-ui/src/ui/layout/advanced_tabs.py` | 新增 `drag_group` / `on_tab_drop`、跨实例拖放处理与空白区 DropTarget 高亮；docstring / 组件 SPEC / API 同步 |
| `../cs-ui/scripts/_advanced_tabs_logic.py` | 新增跨实例拖放 15 项逻辑断言（拖入前/后、空白区、共享组隔离、同栏排序不变） |
| `views/tab_bar.py` | `TabBar` 新增 `drag_group` / `on_tab_drop` props，经 live ref 转发到 `AdvancedTabs` |
| `app/_tab_management.py` | 新增 `move_tab_to_group(key, dest_group, dest_index)`（跨组移动、焦点/激活/会话、空组收起拆分） |
| `app/_context.py` / `app/_render.py` | 新增 `move_tab_to_group` 槽位；拆分组标签栏传共享拖拽组与落点回调 |
| `tests/test_tab_management.py`（新增 5 条） | 跨组插入位置、非激活标签移动、左右组拖空收起拆分、no-op 与越界夹取 |
| `tests/test_tab_bar_advanced.py`（新增 2 条） | 共享 `drag_group` 接线与外部落点回调、单栏不启用跨栏拖放 |
| `README.md` | 拆分编辑器说明补充标签左右拖动移动 |

#### 验证

- cs-ui `_advanced_tabs_logic.py`：169 项全部通过；`_doc_check.py`：0 fail。
- `test_tab_management.py`、`test_tab_bar_advanced.py`、`test_app_contracts.py`、`test_app_wiring.py`、`test_topbar_height.py`、`test_split_editor.py`、`test_session_restore.py`：134 passed。

### 2026-12-20 拖选多行列表项时 Tab / Shift+Tab 对所有选中项统一调整层级

诉求原文：「鼠标拖拽选中多行无序列表、有序列表、任务列表时，Tab与Shift+Tab调整层级对所有选中的项生效」

#### 设计口径

- 新增 `indent_outward_lists(delta)`（`views/editor/_indent.py`）：读取 outward 选区覆盖的行范围，仅对无序 / 有序 / 任务列表项执行与单光标一致的缩进 / 降级规则，段落、引用、围栏块等非列表行保持原样。
- 选区尾部端点落在下一行行首（偏移 0）时该行无选中字符，不参与缩进；首尾端点随各行前缀长度变化平移，保留原始选区方向；多行修改合并为一次历史记录、一次 `document.notify()` 重渲染。
- 单行缩进与批量缩进共用纯函数 `_list_indent_new_raw(line, delta)`，层级规则（2 空格一级、上限 10 空格、有序重置 1、顶级降级转段落、任务保留勾选）只有一处真源。
- `key_bindings` 在 outward 选区路由中拦截无 Ctrl/Alt/Meta 的 Tab / Shift+Tab（Ctrl+Tab 切换标签不受影响）。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/editor/_indent.py` | 新增 `_list_indent_new_raw` 与 `indent_outward_lists`；单光标列表缩进复用同一纯函数 |
| `views/key_bindings.py` | outward 选区激活时 Tab / Shift+Tab 路由到 `indent_outward_lists` |
| `core/actions.py` / `views/editor/_context.py` / `_actions.py` / `_contracts.py` | 新增动作槽位 `indent_outward_lists` 与 `IndentEnv` 依赖字段 |
| `tests/test_outward_list_indent.py`（新增，9 条） | 单光标与批量缩进/降级、有序与任务列表、非列表行不动、行首尾端点排除、反向选区方向保留、上限无变化不记历史 |
| `tests/test_key_bindings.py` | outward 选区 Tab / Shift+Tab 路由及 Ctrl+Tab 标签切换回归用例 |
| `README.md` | 列表缩进与快捷键表补充拖选多行批量行为 |

#### 验证

- `test_outward_list_indent.py`、`test_key_bindings.py`、`test_editor_contracts.py`、`test_editor_wiring.py`、`test_code_block_selection.py`、`test_blank_line_selection.py`、`test_extract_outward.py`、`test_selection_ops.py`、`test_editor_helpers.py`：287 passed。

### 2026-12-20 优化效果：删除确认弹窗按钮文字清晰可读（对比度达 WCAG AA）

诉求原文：「优化效果：删除文件时，弹窗的按钮文字与背景色差异小，看不清」

#### 根因与设计

- 根因：`FileActionDialog` 危险确认按钮把文字色与背景色都设成同一个 `#E5484D`，红字压红底对比度 1.0:1，按钮文字几乎不可见。
- 按钮配色抽成纯函数 `_confirm_button_colors(danger, theme_mode)`：
  - 危险（删除）：纯白字 + 深一档 `#D1343A` 红底（对比度 4.9:1），图标仍用鲜红 `#E5484D` 作警示。
  - 普通确认：纯白字 + 深一档主色底（亮 `#0958D9` / 暗 `#2563EB`，对比度均 ≥ 5:1）；不再直接用 `c.link`（暗色下白字仅 2.6:1）。
- 次级按钮（取消/不保存/跳过）与恢复面板操作按钮改用新增的 `Colors.muted_strong`（亮 `#5C6573`、暗 `#B0B8C1`），在 `toolbar_bg` 上对比度 5.3:1 / 8.4:1，替代原来亮色仅 ~2.9:1 的 `c.muted`。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `styles.py` | `Colors` 新增 `muted_strong`（亮/暗各一档），供次级按钮文字使用 |
| `views/file_dialogs.py` | 新增 `_confirm_button_colors` 与 `_DANGER_BG` / `_PRIMARY_BG_*`；危险按钮改白字深红底；取消按钮用 `muted_strong` |
| `views/tab_bar.py` / `views/recovery_dialog.py` | 关闭确认弹窗与恢复面板的次级按钮文字同改用 `muted_strong` |
| `tests/test_file_dialogs.py` | 新增对比度用例：确认按钮（危险/普通 × 亮/暗）与次级按钮文字对比度 ≥ 4.5:1 |

#### 验证

- 新增 2 条对比度用例通过（自算 WCAG 相对亮度）；相关文件 `py_compile` 通过。

### 2026-12-20 移除 Ctrl+Enter 切换源码模式：原文模式两层统一为 Ctrl+/

诉求原文：「去除Ctrl+Enter快捷键切换到源码模式（Ctrl+/仍保留）」

#### 设计口径

- 默认键位：`DEFAULT_SHORTCUTS` 与 `ACTION_REGISTRY` 的 `toggle_raw` 编辑层值由 `ctrl+enter` 改为 `ctrl+/`（浏览层本就是 `ctrl+/`，两层统一）；设置面板的「原文模式」两行默认键跟随更新。
- 分发：`_GLOBAL_ACTIONS` 的 `("toggle_raw", "ctrl+/", "raw")` 按 `_global_targets()`（浏览层 ∪ 编辑层 ∪ 默认）两层均生效，删除 `_handle_shortcuts` 编辑层里那条残留的 `toggle_raw` 分支（携带旧默认 `ctrl+enter` 兜底、且已被全局表抢先，实为死代码）。编辑器里 Ctrl+Enter 不再被消费（静默不做）；提交框的 Ctrl+Enter 提交不受影响（走具名焦点域 `git_commit` 分支）。
- **旧 settings.json 迁移**：默认快捷键会整层落盘，只改默认值不够。`load_settings` 新增一次性 `_migrate_shortcuts`（`shortcuts_schema` 版本从 1 升到 2）：旧版里仍等于旧默认 `ctrl+enter` 的编辑层 `toggle_raw` 迁到新默认 `ctrl+/`；用户自定义过的其它键位不动；已迁移后（schema=2）用户再显式绑回 Ctrl+Enter 也尊重。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `services/shortcuts.py` | `DEFAULT_SHORTCUTS["edit"]["toggle_raw"]` 与 `ACTION_REGISTRY` 默认值改为 `ctrl+/`；提交动作注释同步 |
| `views/key_bindings.py` | 删除编辑层残留的 `toggle_raw` 分支（全局动作表已覆盖两层）；提交框焦点域注释更新 |
| `config/settings.py` | 新增 `SHORTCUTS_SCHEMA_VERSION = 2` / `_LEGACY_EDIT_TOGGLE_RAW` / `_migrate_shortcuts`；`DEFAULT_SETTINGS` 加 `shortcuts_schema`；`load_settings` 迁移旧默认值 |
| `app/_keyboard.py` / `views/native_scope.py` / `views/git_widgets.py` / `views/git_panel.py` | 关于 Ctrl+Enter 的注释同步（不再提及「编辑器里切换原文模式」） |
| `tests/test_key_bindings.py` | 编辑态 Ctrl+/ 切换原文模式；编辑态 Ctrl+Enter 不触发 `toggle_raw`（也不误触提交）；旧用例改名与断言更新 |
| `tests/test_shortcuts.py` | 新增：两层默认均为 `ctrl+/`、编辑层不含 `ctrl+enter` |
| `tests/test_shortcuts_migration.py`（新增，5 条） | 旧版编辑态 `ctrl+enter` 迁移到 `ctrl+/`（含大小写/空格变体）；自定义键位保留；已迁移后显式 Ctrl+Enter 保留；缺失条目补新默认 |
| `README.md` / `AGENT.md` | 快捷键表与提交框说明同步；AGENT 补充迁移约定 |

#### 验证

- `test_shortcuts_migration.py`、`test_shortcuts.py`、`test_key_bindings.py`、`test_global_action_ids.py`、`test_global_actions_table.py`、`test_shortcut_reachability.py`、`test_key_dispatch_parity.py`：199 passed；`ruff check` 通过。

### 2026-12-20 源码模式中文字体优先落到随包普惠体 Regular / Bold（英文仍用 JetBrains Mono）

诉求原文：「修复效果：源码模式中的中文字体优先配置为AlibabaPuHuiTi-3-55-Regular.otf/AlibabaPuHuiTi-3-85-Bold.otf（英文仍为JetBrainsMono-Regular.otf），保持整体字体风格一致。根据需要可直接修改cs-ui。」

#### 根因与设计

- 源码模式（`views/raw_editor.py` 的 `RawEditor`）的 `TextField.text_style` 只写了 `font_family=FONT_MONO`，没带 `font_family_fallback`：Flet/Flutter 合并主题样式时中文落到主题正文回退链（Segoe UI / 微软雅黑），而不是 cs-ui 的等宽回退链——上一步给代码块接上的随包普惠体回退，源码模式没吃到。
- 在 `styles.py` 新增共享工厂 `mono_text_style(...)`：**族名与回退链成对下发**，回退面按字重选——常规 `[BODY_FAMILY, BOLD_FAMILY, …]`（普惠体 Regular 优先）、加粗 `[BOLD_FAMILY, BODY_FAMILY, …]`（普惠体 Bold 优先），系统等宽 / 中文字体仍在链尾兜底；未指定的维度保持 `None`，沿用 `TextField` 对 `text_field_theme.text_style`（行高 / 字距）的继承，不改变现有行距。
- `RawEditor` 改用 `mono_text_style(color=c.text)`；同时补齐完整类型注解（返回值 `-> ui.Control`、输入回调 `_on_change(e: ui.ft.ControlEvent) -> None`）。英文 / 数字 / 符号仍由 JetBrains Mono 出字形。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `styles.py` | 新增 `mono_text_style()`（等宽族 + 按字重选中文回退面；其余维度 None 继承主题） |
| `views/raw_editor.py` | 源码编辑框样式改走 `mono_text_style()`（补回退链）；补全函数 / 回调类型注解 |
| `tests/test_raw_editor_fonts.py`（新增，2 条） | 真实进入源码模式：族名 = JetBrains Mono、回退链 = cs-ui 等宽链且前两位为普惠体 Regular/Bold、不得复用正文链；工厂常规 / 加粗回退面按字重排序 |
| `README.md` / `AGENT.md` | 原文模式字体说明与字体回退参考写法同步 |

#### 验证

- `tests/test_raw_editor_fonts.py`、`test_raw_mode_position.py`、`test_status_bar_raw_mode.py`、`test_font_source.py`、`test_code_block_native.py`：103 passed；`test_text_layout.py` + `test_font_shaper.py`：56 passed；`ruff check` 通过。

### 2026-12-20 点击文档内容下方空白：光标置于文档末尾

诉求原文：「点击文档的已有内容的下方（没有内容的，比如空文档的第一行往下），需将光标置于文档末尾。」

#### 设计口径

- 正文外层容器（包住 ListView 的 `Container`）包一层 `GestureDetector(on_tap=on_tap_doc_end)`：行内点击由各行自己的 GestureDetector 赢得手势，只有空白区点击会冒泡到这里。
- **只认「内容下方」**：事件 `local_position.y` 相对正文外层容器顶，`content_y = scroll_offset + (y - content_padding_top)`；`content_y > 文档内容总高` 才算内容下方（含底部留白）。上方留白（顶距）/ 左右页边距 / 对比模式的对齐间隙点击保持原样（静默忽略）。总高取 `estimate_line_offset(n)`（与滚动定位同一把尺子），对比模式另补 `diff_gaps` 间隙总高（它们在 ListView 里占实际高度、不在行高前缀和里）。
- 落点语义与行点击一致（清公式编辑态 / 向外选区 / 多光标），按末行类型分流：代码块 → 进入代码编辑态、光标落代码正文末尾（与 ↓ 进入代码块同语义）；其他围栏块（表格/公式/TOC）→ 落在该块的浏览态（与 Ctrl+End 一致）；普通行（含空文档首行）→ 落末行行尾。
- 点击外层 GestureDetector 会使主光标 TextField 失焦：递增 `focus_seq` 强制重聚焦（同 `_on_tap_line`）；点击落点恰为当前光标位置时也靠它重新聚焦。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/editor/_cursor.py` | cursor 组新增闭包 `on_tap_doc_end`：下方判定 + 状态清理 + 末行分流落点 + `focus_seq` 重聚焦 |
| `views/editor/__init__.py` | 正文外层 `Container` 改为 `GestureDetector(content=Container, on_tap=on_tap_doc_end, mouse_cursor=TEXT, expand=True)` |
| `views/editor/_context.py` / `_contracts.py` | 登记槽位 `on_tap_doc_end`；`CursorEnv` 补 `content_padding_top` / `estimate_line_offset` / `scroll_offset_ref` / `diff_gaps` / `set_code_enter` |
| `tests/test_cursor_tap_routing.py`（+9 条） | 内容下方落末行行尾、清状态、内容区/上方留白/边界不触发、滚动偏移换算、空文档首行、代码块末行进入编辑末尾、表格末行选块、对比间隙不算下方、缺局部坐标忽略 |
| `tests/test_tap_below_doc_end.py`（新增，3 条） | 真实 `MarkdownEditor` 渲染树：外层 GestureDetector 装配 → 下方点击后光标落末行行尾 / 空文档首行；内容区与顶部留白点击不改光标 |

#### 验证

- 新增用例全绿；`test_editor_contracts.py` / `test_editor_wiring.py` 契约与装配守护全绿；全量回归 2388 passed，其余 4 项失败经 stash 对照确认为改动前既存的无关项（阴影扫描 / 纯文本头部提示 / 快捷方式缓存 / 缺 uv.lock）。

### 2026-12-20 代码块中文字体优先落到随包普惠体 Regular / Bold（英文仍用 JetBrains Mono）

诉求原文：「修复效果：代码块中的中文字体优先配置为AlibabaPuHuiTi-3-55-Regular.otf/AlibabaPuHuiTi-3-85-Bold.otf（英文仍为JetBrainsMono-Regular.otf），保持整体字体风格一致。根据需要可直接修改cs-ui。」

#### 根因与设计

- 代码块正文用等宽族 JetBrains Mono（无 CJK 字形），中文注释 / 字符串依赖 `font_family_fallback` 逐字回退。原回退链把平台系统等宽 / 中文屏显字体排在前面，代码里的中文因此显示为雅黑 / 苹方，与正文的普惠体风格不一致。
- cs-ui 的等宽回退链改为 **先随包普惠体、后系统字体**：常规文本 `[BODY_FAMILY, BOLD_FAMILY, …]`，粗体文本 `[BOLD_FAMILY, BODY_FAMILY, …]`（Flutter 不会在 fallback 链里按字重选族，必须按 weight 显式排序）；系统等宽与中文屏显字体保留为兜底。英文 / 数字 / 符号仍由 JetBrains Mono 出字形，中英混排自然一致。
- 测量层同步：`utils/text_layout.py` 的 CJK 回退片段不再假设系统字体 1em/字，而是按 cs-ui 等宽回退链首位（随包普惠体）整形，汉字真实 advance 为 0.984em，与 Skia 按 `fontFamilyFallback` 回退的渲染宽度一致；cs-ui 估算器同样改用 `cjk_advance_em()`（0.984em）。
- 粗体链路：`font_fallback` / `span_style` 接受 `weight`，按字重选择中文回退面（Bold 优先）；项目 `code_block._span_style` 透传该参数，供加粗代码片段使用。

#### 改动

| 位置 | 改动 |
| --- | --- |
| cs-ui `ui/core/fonts.py` | 等宽回退链新增 `prefer` 参数；`_cjk_fallback_pair(weight)` 按字重排列普惠体 Regular / Bold；`get_monospace_font_config` / `monospace_font_fallback` 接受 `weight`；新增 `cjk_advance_em()`（随包普惠体汉字 0.984em，字体缺失时退回 1.0） |
| cs-ui `ui/input/_code_text.py` | `font_fallback` / `span_style` 接受 `weight` 并按字重给中文回退面；`measure_mono_width` 的 CJK 估算改用 `cjk_advance_em()`（`_char_advance` / `_plain_width` / `_default_offsets` 共用） |
| cs-ui `ui/input/code.py` | 顶部工具栏文案继续走正文族 + 正文回退链；`CodeEditor` 高亮 span / 行号 / 编辑框 / 折叠摘要成对带回退链（链首位即普惠体）；文档与注释同步 |
| cs-ui `scripts/_fonts_logic.py` / `_code_logic.py` / `_theme_logic.py` | 新增等宽回退链顺序、按字重切换、加粗 span 回退与 0.984em 估算断言；主题脚本中的代码字体回退链期望同步（163 + 56 + 160 项全绿） |
| 项目 `utils/text_layout.py` | 新增 `_resolve_cjk_fallback`（按 cs-ui 等宽回退链找实际承接中文的随包字体族，缓存）；`_cjk_run_width` / `_cjk_run_offsets` 用该族整形，宽度与逐字偏移同源；缓存清理同步 |
| 项目 `views/code_block.py` | `_span_style` 补齐类型注解并透传 `weight` 给 cs-ui `span_style` |
| 项目 `styles.py` / `tests/test_text_layout.py` / `tests/test_code_block_native.py` | 注释与测试同步：等宽中文宽度由 1em 改为普惠体 0.984em；锁定等宽回退链前两位为 Regular / Bold 且粗体优先 Bold；同步头部折行按钮 / 语言菜单自绘勾选槽的旧测试口径（86 条全绿） |
| `README.md` / `AGENT.md` / cs-ui `README.md` / `README_CN.md` | 代码块字体说明、CJK 回退实现口径与红线规则同步为「随包普惠体整形」 |

#### 验证

- `tests/test_code_block_native.py`（86 条）、`tests/test_text_layout.py`、`tests/test_cursor_font_alignment.py`、`tests/test_font_shaper.py`、`tests/test_font_source.py`、`tests/test_frontmatter_header_ui.py` 全绿；`ruff check` 通过；cs-ui `_fonts_logic.py` / `_code_logic.py` / `_theme_logic.py`、注册表校验与组件文档规格通过。
- 全量回归：本改动相关用例全部通过；剩余失败均经核实为改动前既存的无关项（Git 非仓库探测、表格依赖扫描、源码视图头部等）。

### 2026-12-20 会话恢复：直接关闭程序时记住会话（文件夹 / 文件 / 布局 / 滚动位置），再次启动恢复

诉求原文：「直接关闭程序时记住会话（所打开的文件夹、文件、布局（是否拆分等）、视野中的文档的滚动到的位置），再次打开程序时恢复。并配置设置功能是否开启该功能」

#### 设计口径

- 会话快照 `session.json`（与 `settings.json` 同目录，自动生成不入库）：记录左/右两组标签路径与顺序、各组激活位置、是否拆分与焦点视口；**滚动位置只记「视野中的文档」**（每组激活标签的视口顶部可见行号，与拆分滚动锚点同源）；未命名草稿（由退出备份/恢复面板兜底）与对比标签不进快照。
- 文件夹不重复存：沿用 `settings.workspace_folder` 的跨会话持久化；关闭「记住会话」开关时把它一并置空，下次启动为真正干净状态。
- 恢复走与「打开文件」同一装载口径（`load_document`）：失效项（文件已删/非文本类型/读取失败）逐项跳过，激活项失效时回落该组首个可恢复标签，滚动行号按装载后行数鉗制；右组全失效 → 自动不拆分，左组全失效而右组仍在 → 收归左组。
- 滚动恢复复用既有 `initial_scroll_line` 锚点机制（`split_scroll` state 的初始值），恢复拆分态时右组初始会话号用 1 与左组 0 错开。
- 落盘时机：窗口 close（X / Alt+F4）、 websocket 断连（崩溃）、平台失焦/最小化/隐藏时都会刷新快照（幂等、原子写、失败不影响退出）。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `services/session.py`（新增） | 会话快照纯逻辑 + 薄 IO：`build_snapshot`（只收有路径的普通标签，滚动只挂激活标签）/ `normalize`（版本与结构校验、钳制激活位置）/ `load_snapshot` / `save_snapshot`（临时文件→替换的原子写）/ `clear_snapshot` / `restore_plan`（装载文档、跳过失效项、钳制滚动行） |
| `app/_session_controller.py`（新增） | `plan_startup_session(settings)` 生成启动初始 state（标签走 `new_tab` 工厂 / 拆分 / 两组激活 / 滚动锚点）；`build_session_controller(ctx)` 提供 `save_session`（读 ref 最新值采集落盘，设置关闭不写盘）与 `clear_session`（删快照） |
| `app/__init__.py` | 初始 `tabs / active_index / active_index_left|right / session_right / split_editor / active_pane / split_scroll` 改由恢复计划播种（无会话时仍为既有默认：首启示例 / 空白）；新增 `split_editor_ref`（窗口钩子绑在首帧 effect，读 state 会拿到过期快照，采集一律读 ref 最新值）；窗口钩子 close/disconnect/blur(minimize/hide) 调 `ctx.save_session()`（close/disconnect 里放在既有退出链最前面：小快照先落盘，不依赖后续较重的备份） |
| `config/settings.py` | `DEFAULT_SETTINGS["restore_session"] = True`；新增 `SESSION_FILENAME` 与 `session_path()`（动态由 `SETTINGS_PATH` 派生，沙箱/测试隔离设置路径时会话文件一并隔离） |
| `app/_settings_controller.py` | `update_setting("restore_session", False)` → 同一次写入里把 `workspace_folder` 置空并 `ctx.clear_session()`；开启开关不清旧快照 |
| `views/settings_dialog.py` | 「行为」页新增「会话恢复」卡片：开关「关闭时记住会话」+ 说明（默认开启） |
| `app/_context.py` / `app/_contracts.py` | AppContext 新增 `split_editor_ref` / `save_session` / `clear_session` 字段；新增 `SessionEnv` 契约（8 字段），`SettingsEnv` 补 `clear_session` |
| `.gitignore` / `README.md` | 忽略 `/session.json`；README 补会话恢复功能说明与文件结构条目 |
| `tests/test_session_restore.py`（新增，33 条） | 快照构造（滚动只挂激活标签 / 跳过草稿与对比 / 激活项被跳过回落）/ 校验与读写往返 / 恢复计划（装载口径、失效跳过与激活重映射、钳制、拆分降级、纯文本无行号锚点）/ 控制器采集与清除 / 关闭开关清快照与文件夹 / 设置面板行为页开关渲染 / App 集成（带快照启动后的初始 state、拆分、锚点与 `_tid`） |
| `tests/test_app_contracts.py` | 契约表同步：新增 `build_session_controller → SessionEnv` |

#### 验证

- `tests/test_session_restore.py` 33 条全绿；`test_app_contracts / test_app_wiring / test_boot_smoke / test_first_run_sample / test_split_editor / test_split_scroll_anchor / test_settings_dialog / test_tab_management / test_backup / test_autosave` 等核心回归 265 条全绿；全量回归除 8 条（代码块换行按钮 / 表格依赖扫描等，经 HEAD 基线核实为改动前既存的无关失败）外全部通过。
- 进程内探针：带快照渲染真实 App 后初始 state 为恢复结果（3 标签分属左/右组、split、焦点右视口、锚点 ((0,14),(1,22))）；模拟窗口 close/blur 事件时 `session.json` 确实落盘；带滚动锚点（第 20 行）启动时编辑器挂载后确实发起贴顶滚动。

### 2026-12-20 分隔线颜色改回浅色：中性灰细横线，与整体线条层次协调

诉求原文：「分隔线颜色仍保持浅色。要求线条美观、科学，与整体协调。」

#### 改动

| 位置 | 改动 |
| --- | --- |
| `styles.py` | 新增 `HR_ALPHA = 0.30` 与唯一取色口 `hr_color(c)`：以 `muted` 中性灰按低透明度派生，亮/暗主题自动合成浅灰线（亮 ≈ #DCDFE2，暗 ≈ #383C42），对比度亮 1.34 / 暗 1.63，量级一致；与 `Colors.border` 同语言且比块边界略清晰一档（层次：块边界 < 分隔线 < 正文），不再复用标题色 |
| `views/line_view.py` | 浏览态 HR 横线颜色由 `heading_text_color(1, c)` 改为 `hr_color(c)`；激活态 `---` 源码编辑分支保持不变 |
| `tests/test_hr_color.py` | 更新并扩充为 3 条：亮/暗主题下 HR 横线颜色 == `hr_color(c)` 且保持浅色（对比度 < 2、比 border 略清晰）；不再等于 H1 色；激活态不渲染横线容器 |
| `README.md` | 块级支持表「分隔线」行颜色说明同步为浅色中性灰派生 |

### 2026-12-20 修复：拆分模式下编辑任务列表等换行的行时行尾字符被遮挡

诉求原文：「继续修复BUG：开启拆分时，仍会存在异常：编辑换行的行时，换行的行的行末尾的字符会被遮挡。」

#### 根因

`_block_padding` 计算的文本区左内缩与真实行渲染占位不一致：

1. 任务列表行：文本渲染在 Checkbox 列（`TASK_CHECKBOX_W=32`）+ Row 间距（`Spacing.SM=4`）之后，但 `_block_padding` 只算 `level*20` 列表缩进，换行宽度 `ww = content_width - left_pad` 比真实文本区宽出 36px；视觉行文本超出文本区宽度后被 Flutter 裁在文本区右缘（实测 1620px 窗口拆分后，文本区边界 1554px，行尾字符被硬切），且左/右两栏换行点不一致（浏览态任务行文本还伸进右侧 padding）。
2. 引用行：每层 `_quote_wrappers` 实际占 `padding 12 + 强调条边框 3 = 15`，`_block_padding` 只算 12，每层少了 3px 边框宽度。

拆分后窗格变窄（换行宽度减半）→ 每行可容纳字符变少、行数变多，36px 占比也翻倍，任务行/引用行几乎必现行尾被裁，所以只在拆分时被稳定暴露。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/pixel_layout.py` | 新增 `TASK_CHECKBOX_W = 32` / `TASK_GUTTER = TASK_CHECKBOX_W + Spacing.SM`；`_QUOTE_INDENT` 改为 `Spacing.XL + QUOTE_BAR_WIDTH`（12+3）；`_block_padding` 任务行 left_pad 叠加 `TASK_GUTTER`（换行宽度、命中、行高估算、光标测量共用同一真源） |
| `views/rendered_line.py` | 任务行 Checkbox 容器显式 `width=TASK_CHECKBOX_W`，使真实布局与 `_block_padding` 常量对死（换行宽度 == 文本区宽度，不再溢出） |
| `tests/test_wrap_clip.py` | 新增 3 条：任务行 left_pad 含复选框列+间距且视线宽 <= 真实文本区宽；任务行浏览/编辑态渲染 Text 宽度 == 文本区宽且 Checkbox 列宽固定；引用 left_pad == padding+边框宽且不超宽 |
| `tests/test_soft_wrap.py` | `test_cache_quote_indent` 断言更新为 `Spacing.XL + QUOTE_BAR_WIDTH`（15） |

### 2026-12-19 彻底去除 mistune 依赖：纯标准库 Markdown 行内解析与 HTML 导出

诉求原文：「彻底去除mistune依赖，采用Python原生或标准库实现相关功能，保证功能不受影响、高性能。要求采用最佳实践，实现简洁、易理解、高性能的声明式程序。面向用户（效果与文案密度）、开发者（可读可测）、AI智能体（可查可复算）三者的体验进行优化，不破坏现有的功能」

#### 改动

| 位置 | 改动 |
| --- | --- |
| `parser/_inline.py`（新增） | 纯标准库行内解析器：声明式规则表 `_RULES` + 单条主正则一次扫描 + CommonMark 分隔符栈（左右邻接 / 3 取模 / 嵌套深度 20）处理 `*` / `_` 强调；覆盖转义、行内代码、删除线、高亮、上下标、链接 / 图片、自动链接、行内 HTML、脚注引用、引用式链接；`InlineToken` 作为统一行内语法树 |
| `parser/inline.py` | `parse_inline` 改为 `_inline.parse_inline_tokens` → Segment 语义映射，保持 marks 顺序 / 嵌套 raw 重建 / `$...$` 拆段 / 首尾空白与未闭合反引号的既有行为 |
| `parser/html.py`（新增） | 纯标准库 Markdown → HTML 渲染器：围栏 / 缩进代码、ATX / Setext 标题、引用、紧凑 / 松散 / 嵌套 / 任务列表、对齐表格、分隔线、引用式链接、脚注区、自动链接、原始 HTML 转义、危险协议 URL 拦截；行内渲染复用 `_inline` 同一棵语法树 |
| `parser/_engine.py` / `serialize.py` / `services/export.py` | 移除 `_get_md` / `_get_html_md` mistune 实例；`to_html` 与 pandoc 不可用时的 HTML 回退统一走 `markdown_to_html` |
| `pyproject.toml` / `README.md` / `AGENT.md` / `docs/cmsite/_content.py` / `config/sample.py` | 移除 mistune 运行时依赖与文档描述；示例文案改为纯 Python 原生解析渲染 |
| `tests/test_native_markdown.py`（新增，38 条） | 行内解析语义、HTML 渲染结构化断言，以及「源码无 mistune 导入 / pyproject 无 mistune 依赖」护栏 |

#### 验证

- 130 条行内对照用例（组合格式 / 链接图片 / 强调边界 / 转义 / 代码 / 上下标）逐一与旧 mistune 输出一致。
- 39 条 HTML 特性用例中，除示例文档因旧 mistune 引用块输出顺序反常外全部逐字符一致；示例文档导出内容完整、源序正确。
- `tests/test_native_markdown.py` 38 条全过；`ruff check` 通过。
- 同机微基准（重复 3 轮取平均）：行内 token 化 95.1 µs vs mistune AST 104.0 µs；示例文档 `to_html` 5.1 ms vs mistune 10.6 ms（约 2 倍快）。

### 2026-12-19 修复：连按两下上键光标持续往上走（问题仍存在）· 拖选超链接文字时切回渲染态

#### 根因（本轮真机复现定位）

**1) 上/下键重复：KeyUp 会丢，重复任务没人叫停**

- 光标每上/下移动一次，透明 TextField 就重建一次（行身份/seq 进 key）：重建→重新聚焦的
  窗口期里 Flutter 没有焦点承载者，落进窗口的 **KeyUp 被丢**（拆分编辑器必现，单编辑器
  视速度偶发）。KeyUp 一丢，`arrow_repeat_ref` 永远没人清 → 自驱动定时器一直把光标往
  上推，直到文档边界（=「连按两下上键光标持续往上走」）。
- 叠加上一轮的漏洞：`_render.py` 只给**单编辑器**传了 `arrow_repeat_ref`，拆分 / 对比
  编辑器漏传 → 编辑器自建局部 ref，KeyUp 清的是局部 ref，KeyDispatcher 里的任务完全
  没受影响（拆分模式实测：按两下上键 → 一路走到第 0 行）。

**2) 拖选超链接文字「切回渲染态」：前缀段可见性漏了选区这一路**

- 上一轮修了「光标所在段被选区覆盖也保留链接标记（keep_markers）」，但 `spans_with_selection`
  对**前缀段**仍走 `segment_to_span`（按渲染态折叠）：标题行光标在本行时 `## ` 本该可见
  （`raw_to_visible_spans` 的规则），一拖选就消失 → 整行看起来「切回渲染态」（标题含
  链接时最明显：`[链接文字](url)` 还在，`## ` 没了）。`build_raw_to_flat_map` 同步修：
  有选区时标题前缀也按 raw 逐字符平铺（否则 raw→flat 与可见 spans 错位）。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/key_bindings.py` | 新增 `_arrow_key_still_down(norm)`（Windows `GetAsyncKeyState` 物理按键查询；其他平台返回 `None`=未知）；重复循环每一拍先查「键还按着吗」，已松开立即退出（不再只靠 KeyUp）；新增 `import sys` |
| `app/_render.py` | `_editor_common`（单/拆分共用）与 `_diff_common`（对比）都带 `arrow_repeat_ref=ctx.arrow_repeat_ref`（单编辑器不再重复显式传） |
| `views/editor/__init__.py` | 兜底局部 ref 改为**无条件** `ui.use_ref(None)`（钩子调用不许放进条件表达式）；注释说明漏传即复原该 BUG |
| `views/editor/_key.py` | `on_key_up` 清 ref 的同时对任务 `cancel()`（立即停，不等下一拍） |
| `views/_spans.py` | `spans_with_selection`：`prefix_visible = 光标在该前缀段内 or（HEADING_PREFIX 且光标在本行）`，非重叠走 `gray_marker_spans`、重叠走 `segment_to_spans_partial(keep_markers=True)`；`build_raw_to_flat_map` 同一规则（去掉 `not has_selection` 限制） |
| `views/segment_view.py` | `segment_to_spans_partial` 前缀段分支支持 `keep_markers=True`：按 `raw_to_visible_spans` 同款灰标记样式逐字符渲染，被选区覆盖的字符加高亮底色 |
| `tests/test_key_repeat.py` | 新增 `_arrow_held` 桩（测试进程里没真按方向键）；新增 3 条：KeyUp 丢了也能被物理键查询叫停、按着时照常重复/松开下一拍即停、`_render.py` 各编辑器都共享 `arrow_repeat_ref`；既有定时器用例套桩并把固定 sleep 改轮询（Windows 定时精度 ~15ms 偶发） |
| `tests/test_link_selection.py` | 新增 2 条：各类块（段落/标题/列表/引用/任务/加粗）拖选链接时可见文本与编辑态逐字一致；标题行拖选保留 `## ` 前缀且与测量逐字符对齐 |

#### 验证

- 真机（桌面客户端 + 日志插桩）：拆分模式下「Ctrl+反斜杠 → 连按两下上键」修复前光标一路走到 0 行，
  修复后每下只走 1 行即停；长按 0.8s 仍连续移动、松手即停；单编辑器长按/连按照常。
- 真机截图：标题行里拖选链接文字——`## 标题 [链接文字](url) 尾` 全程保持，选区只覆盖选中的文字。
- 相关测试 253 条全过（新增 5 条），`ruff` 通过。

### 2026-12-19 工作区文件夹行新增：新建文件 / 新建文件夹 / 全部收起 / 定位到当前文件

诉求原文：「左侧边栏，当前打开文件夹行，在关闭文件夹按钮右侧添加：新建文件、新建文件夹、全部收起、定位到当前文件按钮，并配置对应功能。要求采用最佳实践，所有函数添加完整类型注解，参数与返回值明确标注，遵循软件交互直觉，实现简洁、易理解、高性能的声明式程序。面向用户（效果与文案密度）、开发者（可读可测）、AI智能体（可查可复算）三者的体验进行优化，不破坏现有的功能。界面美观、大气、科学、清晰，操作自然」

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/sidebar.py` | 工作区文件夹标题行升级为 32px 标题带（`_folder_header`，与标签行 / 大纲头部同高同底色 + 1px 底边线）：文件夹名（省略 + tooltip）右侧为 `[关闭文件夹] │ [新建文件][新建文件夹][全部收起][定位到当前文件]` 五个 24px 紧凑图标按钮（`_title_action`，tooltip 即文案，条件不满足置灰禁用）；原 `ft.IconButton` 换成定尺寸按钮不撑高标题带 |
| 同上（新建） | 「新建文件 / 新建文件夹」复用行内新建同一入口 `_request_create(kind, root_dir)`：按焦点定位（焦点文件夹 → 其内；焦点文件 → 其目录；无焦点 → 工作区根），预填唯一默认名并全选，回车落盘 / Esc 取消，不弹对话框 |
| 同上（全部收起） | `_collapse_all_dirs`：先提交进行中的行内编辑 → 清空过滤词（过滤态强制全展开）→ 清空展开集合（只留根级直接子项）→ 嵌套焦点行随收起隐藏一并清除；无可收起内容时按钮置灰 |
| 同上（定位到当前文件） | `_reveal_current_file_row`：展开当前文件祖先目录链 → 清过滤 → 聚焦当前文件行 → `reveal_seq` 驱动 effect `_scroll_to_revealed_row` 把该行滚入视口（已露在视口内则不动）；当前文件不在工作区内时按钮置灰 |
| 同上（可复算/纯函数） | 新增 `_path_in_root` / `_ancestor_dirs_for`（`include_self` 区分文件与目录目标）/ `_flat_index_of` / `tree_reveal_offset`（行高定长 `_TREE_ROW_H=28` × 行下标 = 目标滚动偏移）；文件树 ListView 改用 `item_extent=_TREE_ROW_H`（行高锁定，移除 `first_item_prototype`），`on_scroll` + 容器 `on_size_change` 只写 ref 跟踪视口；`_request_create` / 自动展开祖先链复用上述纯函数 |
| `tests/test_sidebar_folder_header.py`（新） | 14 条：纯函数（路径归属 / 祖先链文件与目录 / 行下标 / 滚动偏移四种区间 + 视口未知）；按钮顺序与启用态；关闭文件夹仍清空 `workspace_folder`；新建文件 / 新建文件夹走行内新建并按焦点定位；全部收起隐藏子项、清过滤、清嵌套焦点、置灰；定位展开祖先 + 聚焦当前行 + 按 `行高 × 下标` 调用 `scroll_to`（视口外）/ 已在视口不滚 / 工作区外置灰 |

### 2026-12-19 修复：编辑换行的行时行末尾字符被遮挡

诉求原文：「修复BUG：编辑换行的行时，换行的行的行末尾的字符会被遮挡。」

#### 根因（两层）

1. `views/pixel_layout.py::_wrap_offsets_into_visual_lines` 对长不可断词（英文长词 / URL）强制断行时把**导致溢出的字符**也放进当前视觉行（`break_at = i`），该行实际宽度超过 `wrap_width`；
2. `views/_spans.py::maybe_stack_multi` 每个视觉行 `Text(width=wrap_width, no_wrap=True)` 未指定 overflow，Flutter 默认 clip 把超出宽度的行末尾字符裁掉——只有多视觉行（换行）走这条定宽分支，所以表现为“换行的行末尾字符被遮挡”。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/pixel_layout.py` | `_wrap_offsets_into_visual_lines` 强制断行改为**断在溢出字符之前**（`break_at = i - 1`），每行可见字符宽度 <= wrap_width；仅单字符宽于整行时独占一行（防死循环）；行尾空白仍留当前行（可见字符已装下） |
| `views/_spans.py` | `maybe_stack_multi` 的视觉行 `Text` 显式 `overflow=ui.TextOverflow.VISIBLE`，禁止 Flutter 默认 clip 裁切行尾字形（换行点仍由算法决定，不触发自动折行/省略号） |
| `tests/test_wrap_clip.py`（新） | 5 条：长不可断词每行 <= wrap_width、空格留行尾既有规则不变、超宽单字符推进、真实渲染视觉行 overflow=VISIBLE 且末字符不丢、激活行（编辑态）同样不裁切 |
| `tests/test_soft_wrap.py` | 更新超长 URL 强制断行用例注释（新断行结果） |

### 2026-12-19 分隔线颜色与一级标题颜色保持一致

诉求原文：「分隔线颜色与一级标题颜色保持一致」

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/line_view.py` | 浏览态 HR 横线颜色由 `with_opacity(0.25, muted)` 改为 `heading_text_color(1, c)`——与一级标题共用唯一取色口，亮/暗主题自动同步；激活态 `---` 源码编辑分支保持不变 |
| `tests/test_hr_color.py`（新） | 2 条：亮/暗主题下 HR 横线颜色 == H1 标题色；激活态 HR 不渲染横线容器（既有交互不变） |
| `README.md` | 块级支持表「分隔线」行补充颜色说明 |

### 2026-12-19 引用语法配色优化：多级层级与标题色阶一一对应

诉求原文：「优化引用语法的颜色效果，多级的配色与标题的颜色的对应。要求采用最佳实践，所有函数添加完整类型注解，参数与返回值明确标注，遵循软件交互直觉，实现简洁、易理解、高性能的声明式程序。面向用户（效果与文案密度）、开发者（可读可测）、AI智能体（可查可复算）三者的体验进行优化，不破坏现有的功能。界面美观、大气、科学、清晰，操作自然」

#### 改动

| 位置 | 改动 |
| --- | --- |
| `styles.py` | 新增引用层级配色唯一取色口：`quote_level(level) -> int`（1..6 钳制）、`quote_level_color(level, c=None) -> str`（与 `heading_text_color` 同源同值，1 级=H1 … 6 级=H6）、`quote_bg_color(level, c=None) -> str`（同级别色相按 `QUOTE_BG_ALPHA=0.10` 派生柔和底色）；新增 `QUOTE_MAX_LEVEL` / `QUOTE_BAR_WIDTH` / `QUOTE_BG_ALPHA` 常量，全部函数带完整类型注解 |
| `views/_block_frame.py` | 抽出 `_quote_wrappers(content, line, c) -> ui.Control`：引用行由外到内逐层包裹左侧 3px 强调条（外层 H1 色 → 最内层本行级别色），仅最外层铺本行级别色相底色（避免多层叠色变深）；`wrap_block` 补全参数与返回值类型注解 |
| `tests/test_quote_colors.py`（新） | 7 条：亮/暗主题 1..6 级引用色 == 同级别标题色、越界钳制、底色由同级别强调色派生且逐级可辨、缺 heading_colors 回退、4 级嵌套边框顺序与仅外层底色、单级/0 级回退 H1、非引用行无引用包裹 |
| `README.md` | 更新块级支持表「引用」行配色说明 |

### 2026-12-19 超链接语法编辑时拖拽选中不再异常切回渲染态

诉求原文：「优化对超链接语法支持，避免编辑时异常切换至渲染状态（当前对超链接语法中的文字进行拖拽选中时会异常切换至渲染态导致无法选中文本）」

#### 问题根因

光标在超链接段内编辑时，`_line_raw_offsets_x` 按“光标段标记可见”测量（`[文本](url)` 全宽，含 URL）；但拖拽选区一覆盖该段，`spans_with_selection` 就无条件走 `segment_to_spans_partial` 跳过所有 marker——链接瞬间折叠成渲染态的“文本”样式，文本宽度跳变，选区偏移与测量/命中错位，表现为无法选中文本。同时选区态还给链接 span 绑定了 `on_click` 打开浏览器，绕过 Ctrl+Click 交互且容易与拖拽手势冲突。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/segment_view.py` | `segment_to_spans_partial` 新增 `keep_markers=True`：保留段语法标记并按 raw 字符参与字符级高亮（marker 用灰色样式，被选中时加选区底色）；新增 `link_click=False` 开关，`segment_to_span` / `segment_to_spans_partial` 可跳过绑定链接 `on_click`（仅保留 tooltip） |
| `views/_spans.py` | `spans_with_selection` 与 `raw_to_visible_spans` / `pixel_layout` 统一 `cursor_in_seg` 判定：光标所在段被选区覆盖时传 `keep_markers=True`，其他段维持标记折叠；选区渲染一律 `link_click=False`。`build_raw_to_flat_map` 同步：光标在段内时无论有无选区交集都按 raw 逐字符平铺，保证 raw→flat 与可见 spans 同一真源 |
| `tests/test_link_selection.py`（新） | 7 条：编辑态拖选保留完整语法且仅高亮选中文字、flat 映射恒等、选区 span 不绑 on_click、浏览态/光标在段外仍折叠链接、真实 `LineView` 渲染含完整链接语法、选区跨 URL 时 marker 参与高亮 |

### 2026-12-19 切换源码模式时保持「视图区域 + 光标位置」不变

诉求原文：「切换源码模式时，保持视图区域、光标位置不变」

#### 改前

- 进源码模式：`toggle_raw` 只是 `set_cursor_li(None)` + 塞整篇草稿 → RawEditor 是全新的 TextField，
  **光标在文档末尾、视图回到文档开头**（刚读到/写到哪全丢了）；
- 退源码模式：光标 `cursor_li` 仍是 None（所见即所得里没有光标），新 ListView 从顶部开始 → 同样跳回开头。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/_editor_helpers.py` | 新增纯函数 `raw_offset_at(lines, li, off)` / `line_col_at_raw_offset(lines, offset)`：(行, 行内偏移) ↔ 整篇源码偏移的双向映射（`serialize` 口径 `"
".join(line.raw)`，含围栏块跨行 raw）；往返对任意偏移可逆 |
| `views/editor/_raw_mode.py` | `toggle_raw`：**进**源码 → 把光标换算成整篇偏移作 `raw_seed` 种子（`raw_caret_ref` 同步记下）+ 记「视图锚点」（光标在视口里时记它距视口顶的像素距离；光标不在视口里时记视口顶部行）；**退**源码 → 按源码光标（`on_selection_change` 实时记在 `raw_caret_ref`）换算回新文档的 (行, 偏移) 并 `set_cursor`，同时递增 `raw_exit_seq` |
| `views/raw_editor.py` | 新增 `selection`（一次性选区）/ `on_selection_change`（记录源码光标）/ `field_ref`（聚焦用）三个可选 prop |
| `views/editor/__init__.py` | 新 state `raw_seed` / `raw_sel` / `raw_exit_seq` + ref `raw_field_ref` / `raw_caret_ref` / `raw_view_anchor_ref`；effect **`_apply_raw_seed`**：进源码时先 `focus()` 再把 `raw_sel` 设到种子偏移（flet 口径：TextField 聚焦后 selection 才被客户端接受）→ **`_refocus_raw_after_sel`**：等选区应用上后 blur+focus 一次（Flutter 聚焦会把已就位的光标滚进视口 → 源码视图落在光标附近），随后清空 `raw_sel`（一次性：`selection` 带 ClientPolicy.WRITABLE，不清会把用户挪开的光标拽回种子处，同 `wrap_sel_seq` 套路）；**`_restore_view_after_raw`**：退源码后按锚点调 `safe_scroll_to(行, to_top, top_offset)` 把光标/正在读的行摆回切换前在屏幕上的相对位置 |
| `views/editor/_scroll.py` | `_safe_scroll_to` 新增 `top_offset` 参数（`to_top` 时目标行顶距视口顶的像素数：偏移多少就少滚多少，两步滚动都计入） |
| `views/editor/_context.py` / `_contracts.py` | `EditorContext` 加 `raw_seed` / `raw_exit_seq` / `set_raw_seed` / `set_raw_exit_seq` / `raw_caret_ref` / `raw_view_anchor_ref`；`RawModeEnv` 契约同步补齐 |
| `tests/test_raw_mode_position.py`（新） | 7 条：偏移映射往返（含跨行围栏）、无光标回退文档头 / 越界钳制、进源码时 TextField 拿到的 selection = 同一逻辑偏移、退源码按源码光标还原 (行, 偏移)、退源码按锚点滚回视图、滚动过的视口落点随锚点走 |

桌面客户端真机核验：文档读/编辑在「小节 18」处按状态栏「源码」开关 → 源码视图落在光标附近（不再回到开头，光标在同一处，直接打字『x』正好接在「## 小节 18」之后）；再切回 → 光标仍在「## 小节 18x」列 10，视图还是 小节 16–20 那片（与切换前 小节 16–21 一致）。

### 2026-12-19 右键菜单性能：菜单改成右键那一刻才构（文件树 / 表格），不再每行每格预建

诉求原文：「优化右键菜单性能，保证极速响应」

#### 问题（先量再改）

右键菜单此前是**每一行 / 每一格**预建一套 `ContextMenu`（14 项 ≈ 52 个控件）：

- 文件树 300 个文件 → 300 套菜单 ≈ **1.5 万个控件**随行一起构出来、发给客户端：实测「300 行出现」要 **~1.25s**，其中 **~1.08s** 全花在菜单控件上；
- 8 列 × 20 行的表一次渲染跑 **1659 次 `menu_item`**（~525ms）——每次选格 / 进入编辑触发重渲染都要白付一遍。

而这些菜单只有用户真去右键那一刻才看得到。

#### 改动：惰性构建 + 一份共享菜单载体

| 位置 | 改动 |
| --- | --- |
| `views/_widgets.py` | 拆出 `file_context_items(path, is_dir, on_action, compare_source)`（纯条目工厂，只在右键时调）；`_wrap_context_menu` 变成「右键触发器」GestureDetector（`on_secondary_tap_down` → 上报目标，置 `inner_active`、先聚焦该行）；`_wrap_row_gesture` 增加 `on_secondary` 参数（拖拽模式下 DragTarget 吞掉行内 GD 的右键 → 请求挂在这一层） |
| `views/sidebar.py` | Sidebar 持有 state（`row_menu` = 目标 + 指针位置 + seq）+ ref + 一份零尺寸共享载体 `ContextMenu(key="row-menu")`（挂在文件面板 Column 末尾）；行右键 → `_request_row_menu` 记目标 → 重渲染（行控件命中 RowCache，只有 1 份菜单是新控件）→ `use_effect` 调 `holder.open(global_position=指针)`；`on_select / on_dismiss` → 清目标并复位 `inner_active` 分流标志（否则下一次右键空白区会被吞掉）；只在该行被右键时才调 `file_context_items` |
| `views/table_view.py` | 同一套：单元格的 `ContextMenu` 换成 `GestureDetector(on_secondary_tap_down=…)`，TableView 持有 `cell_menu` state + 共享载体 `ContextMenu(key="cell-menu")` + effect open；表头 / 数据格共用 |
| `tests/test_context_menu_lazy.py`（新） | 护栏：未右键时不预建任何菜单（树里只有两份共享载体、items 为空）；右键 → 条目出现 + open 到指针位置 + 点「打开」照常打开文件；关闭后条目清空且空白区右键菜单仍能弹；触发器只上报事件不携带菜单项 |
| `tests/test_context_menu_style.py` / `tests/test_table_view_native.py` | 改走 `file_context_items` / 右键触发器模拟（原来直接取每格 `ContextMenu.secondary_items`） |

#### 效果（进程内渲染实测）

- 文件树 300 个文件：「行出现」**1255ms → 约 430ms**（菜单 0 预建；耗时回到行控件本身）；
- 表格 8 列 × 20 行：渲染 **~525ms → ~98ms**，`menu_item` 调用 1659 → 3；
- 真机（桌面客户端）核验：行右键菜单、表头 / 数据格右键菜单照常弹出且位置正确；行菜单 Esc 关闭后空白区右键菜单照常弹；点「打开」正常打开文件。

### 2026-12-19 文件树右键菜单改用标签右键菜单的样式（同一套浮层语言）

诉求原文：「功能区文件上的右键菜单样式风格参考标签的，保持整体一致性、美观、大气、清晰」

#### 问题（真机对比后定位）

标签右键菜单是 cs-ui `AdvancedTabs` 自绘的浮层卡片（近白底 + 1px 发丝边 + 8px 圆角 + 轻阴影 + 4px 内边距 + 32px 行高 + 8px 分隔）；而文件树 / 表格 / 图片 / Git「⋯」等右键菜单是 Flet 原生 `ContextMenu`（Flutter `PopupMenu`），`page.theme` 里**没装 `popup_menu_theme`**，于是落到 Material 默认值：一块 `#F2F2F2` 灰底、方角、无描边、8px 内边距、16px 分隔，宽度还随最长项收缩（文件菜单 173 vs 标签 212）——同一份条目在文件树和标签上右键看到的是两套样子。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `styles.py` | 新增 `popup_menu_theme()` + `MENU_PANEL_PAD = 4`：`SURFACE_CONTAINER_LOWEST` 底 / `elevation 3` / `RoundedRectangleBorder(radius=Radius.LG, side=1px OUTLINE_VARIANT)` / 行圆角 `Radius.MD` / `menu_padding 4` / label 文案 14 号走 cs-ui 字体 —— 与 cs-ui `build_theme` 的同名主题同口径，颜色全走角色色（明暗共用一份，ColorScheme 运行时解析） |
| `bootstrap.py` | `page.theme` 与 `page.dark_theme` 都装上 `popup_menu_theme=popup_menu_theme()`（此前只给了 color_scheme / scrollbar_theme） |
| `views/_menu_items.py` | 行左右内边距 10→8（+ 面板 4 = 图标距面板左缘 12，与标签菜单对齐）；行内容定宽 `ITEM_CONTENT_WIDTH = 188`（+ 16 行内边距 + 8 面板内边距 = 菜单面板 212，与标签菜单 `MENU_WIDTH` 同宽，不再随最长项忽宽忽窄）；`menu_separator()` 不用 `content=None`（客户端会画固定 16px 的 `PopupMenuDivider`、不认 `height`），改自绘 1px 发丝 + 定高 8px + 左右 8 缩进（同标签菜单 `Divider(height=8, indent=8)`）；新增 `is_separator(item)` 判定 |
| `tests/test_context_menu_style.py` | 更新分隔线断言（8px 发丝、不可点）+ 新增 `popup_menu_theme` 字段与 bootstrap 接线护栏（含源码级扫描：`PopupMenuTheme` 只许在 styles 里构造） |
| `tests/test_table_view_native.py` | 分隔线改走 `is_separator` 判定 |

桌面客户端真机核验（150% 缩放）：文件菜单面板 224 逻辑像素宽（标签菜单 212，同为白底 / 圆角 / 发丝边 / 轻阴影），行高 32px、分隔 8px、图标距面板左缘 12px、首尾行上下内边距 4px 均与标签菜单一致。

### 2026-12-19 修复：编辑后切到别的软件再点回编辑区，先异常选中刚编辑的内容

#### 根因

编辑时 cursor 透明 TextField 的 `value` 是 IME 会话镜像（`last_value`，即刚输入的内容）。真实失焦（切换窗口 / 点出编辑器）后会话未结束、`value` 仍非空；焦点回来时（窗口激活自动恢复焦点，或点回编辑区触发聚焦 effect）Flutter 会把整段 value 选中 → 屏幕上先出现一块选中高亮（即“异常选中刚才编辑的内容”），而不是直接在点击处生成光标。

#### 修复

- `views/editor/_raw_mode.py::on_blur`：真实失焦（非 `suppress_blur` 的内部点击）→ `ctx.end_input_session(rebuild=False)`——只清 session / `cursor_field_value`（Flet diff 把 TextField 的 value 清空），不递增 `nav_seq`（不重建 TextField → 不会被聚焦 effect 立刻拉回焦点）。焦点回来时 value 为空，无从选中；点回编辑区照常由 `_on_tap_line` 生成光标。
- `views/editor/_contracts.py`：`RawModeEnv` 契约补 `end_input_session`。
- 新增 `tests/test_blur_ends_input_session.py`：真实失焦结束会话（rebuild=False）、抑制失焦不清会话、聚焦仍上报 on_editor_focus。
- 真机验证：编辑 → Alt+Tab 切走 → 切回/点回编辑区，修复前「abc」整段蓝底选中，修复后无选中高亮、光标直接落在点击位置。

### 2026-12-19 整行复制 / 剪切后的粘贴：整行插到光标所在整行之前（VSCode 式）

诉求原文：「Ctrl+C、Ctrl+X整行复制、剪切时，粘贴时为在光标所在的整行之前插入整行（而不是粘贴在光标处）」

#### 改动

- **新增编辑态整行复制（Ctrl+C）**：光标所在整行的 raw + 末尾换行写入剪贴板（`views/editor/_clipboard.py::copy_current_line`）；围栏块（代码/表格/公式/HR/TOC）不处理，与剪切同口径；不改文档、不入历史。
- **整行剪切的剪贴板同口径**：`cut_current_line` 写入 `raw + "\n"`（空行也写 `"\n"`）——末尾换行即整行剪贴板标记。
- **整行粘贴**：新增纯函数 `split_line_clipboard(clip_text)`（`views/_editor_helpers.py`）——以换行结尾则返回去掉末尾换行的行列表（判定整行剪贴板）；`handle_paste` 命中则把整行插到光标所在行**之前**（当前行不被劈开），光标留在原行（被新行推到下方）、列位置不变；Ctrl+Shift+V（纯文本粘贴）同样生效。不以换行结尾的普通文本仍按旧行为在光标处插入。
- 接线：`EditorActions.copy_current_line` / `EditorContext.copy_current_line` / `ClipboardEnv` / `_actions.py`；`KeyDispatcher` 编辑层 Ctrl+C → 调度 `_do_copy_current_line`（延迟 0.05s 避开原生 TextField 复制，同 `_do_copy` 套路）；浏览态 Ctrl+C 仍走 SelectionArea 路径。
- 新增 `tests/test_line_clipboard_paste.py`（10 条）：整行剪贴板判定、整行粘贴插入位置与光标列不变、空行/多行/纯文本粘贴、`copy_current_line` 与 `cut_current_line` 剪贴板口径、快捷键路由、App 级接线。

### 2026-12-19 修复：连按两下上键时光标异常持续往上走

#### 根因

上/下键长按重复由 `KeyDispatcher._start_arrow_repeat` 的自驱动定时器实现，任务存在共享的 `arrow_repeat_ref` 里，旧逻辑把「ref 非 None」当作「按键仍按住」。KeyUp（编辑器 `_on_key_up`）只把 ref 清 None，**老任务还在延迟睡眠里并未退出**；连按第二下时新任务写进同一个 ref，老任务醒来看到 ref 非 None → 误以为仍在长按 → 自己复活并继续把光标往上推（与新任务双跑）。另：老任务结束时无条件清 ref 会误杀新任务。

#### 修复

- `views/key_bindings.py`：重复循环的续行条件改为「ref 里就是我自己这个任务」（`ref.current is asyncio.current_task()`），finally 也只清自己的槽；`_stop_arrow_repeat` 同时 `cancel()` 运行中的任务。
- 新增 `tests/test_key_repeat.py` 回归：KeyUp 后老任务不复活、ref 被别的任务占用时老任务不再移动、停止即取消任务；同时把边界自停用例的固定睡眠改为轮询（Windows asyncio.sleep 精度 ~15ms 导致偶发）。

### 2026-12-19 修复：关软换行（`word_wrap=False`）时光标控件下发 `width=Infinity` 引发 Flet 回调异常

现象：崩溃快照「事件: Converting object to an encodable object failed: Infinity」（来源 Flet 客户端，前一步操作为「开始拖选」）。

#### 根因

关闭软换行时 editor 的 `content_width` 是 `float("inf")`（不换行口径），光标透明 TextField 的宽度按 `max(content_width - cursor_px_x, 200)` 计算——`inf - x` 仍是 inf，控件带 `width=Infinity` 下发。它在 Stack 里是 `Positioned(width: Infinity)`，Flutter 得到 tight 无限宽约束而抛布局异常，异常上报自身的 JSON 序列化又卡在 Infinity 上，最终以这条 Flet 回调错误报出。

#### 修复

- `views/cursor_layer.py::cursor_text_field`：`content_width`（或 cursor_x）非有限值时宽度回退 200px 保底，与 `content_width=None` 同口径；不再把 Infinity 当宽度下发到客户端。
- 新增 `tests/test_cursor_width_nowrap.py`：`content_width=inf` 时光标 TextField 宽度有限且为 200；开软换行时仍按「行尾剩余宽度，保底 200px」计算。
- 真客户端探针复验：`word_wrap=False` 下打开文档 / 光标激活 / 240 次跨行拖选 → 0 条客户端错误；`word_wrap=True` 同样 0 条。

### 2026-12-19 编辑区焦点按 `F2` 重命名当前文件

诉求原文：「编辑文件时（焦点在编辑区），按F2快捷键，修改当前文件的文件名。」

- 快捷键「重命名（`F2`）」在编辑区焦点下不再空转：侧边栏有聚焦行时仍优先重命名该行（既有语义不变）；无聚焦行时取当前焦点编辑视口的文件路径（拆分按焦点组、对比按焦点侧），重命名当前文件。
- 交互复用统一入口：侧边栏可用且文件可见时进入文件树原位重命名（预填全名并全选）；侧边栏关闭 / 非文件面板 / 文件不在树中时回退重命名输入对话框；未保存的新文件（无路径）静默不响应。
- 文件树 `rename_focused` 返回是否已处理（含“已在改该行”），避免编辑区 F2 重复触发回退弹窗；重命名后照旧同步标签路径并刷新文件树。
- 新增 `tests/test_editor_f2_rename.py`：编辑区 F2 原位改名并同步标签、侧边栏关闭回退对话框（预填当前文件名）、未保存文档不弹窗、文件树焦点行 F2 回归。

### 2026-12-18 右键上下文菜单视觉统一（菜单项工厂 · 紧凑比例 · 危险项可辨）

诉求原文：「美化右键上下文菜单视觉效果，保持整体美观、简洁、大气、科学、清晰、具有现代感，操作自然。」

#### 问题（先量再改）

右键菜单此前各处直接构造 `ui.PopupMenuItem`，落到 Flet 默认样式：48px 行高、无统一字号 / 间距、图标尺寸随客户端默认 —— 侧边栏文件菜单十余项 ≈ 700px 高，又高又散；而标签右键菜单（cs-ui `AdvancedTabs`）是 32px 行高的紧凑桌面菜单，两套比例并存、观感割裂。删除等危险动作与普通项长得一模一样；分隔项也走默认高度，把菜单撑得更散。

#### 改动

- **新增 `views/_menu_items.py`（全应用菜单项视觉语言的唯一来源）**
  - `menu_item(label, *, icon, on_click, danger, disabled, checked)`：行高 32 / 图标 16（`ON_SURFACE_VARIANT`，比文字轻一档）/ 文字 14 号（`FONT_MAIN` + `FONT_MAIN_FALLBACK` 成对，`ON_SURFACE`）/ 图标文字间距 8 / 左右内边距 10 / 悬停手型光标；行内布局自绘 `Row`（不依赖 Flet `icon=` 的客户端排版，比例不随版本漂移）。
  - 危险动作（`danger=True`）：文字与图标同取 `Colors.ERROR`（删除类一眼可辨，明暗主题自适应）。
  - 禁用项：退到 `disabled_layer()`、不绑点击、不显手型。
  - 选项类（`checked=True/False`）：选中行前置主色对勾，未选中行留等宽空位 → 同菜单文字左缘对齐（不用 Material `checked` 字段，那会让选中 / 未选中缩进不一致）。
  - `menu_separator()`：`content=None` 的 9px 矮分隔项（客户端按 Flet 约定画 `PopupMenuDivider`；默认高度会把菜单撑散）。
  - `item_label(item)`：取回自绘 `Row` 里的文字（测试 / 断言用；分隔项返回 `""`）。
- **全部右键 / 弹出菜单统一走工厂**：`_widgets._wrap_context_menu`（文件树 / 最近文件）、`_wrap_blank_context_menu`（工作区空白区）、`rendered_line`（图片右键）、`table_view`（单元格右键 + 工具栏对齐下拉）、`_frontmatter`（属性行菜单）、`git_panel._more_menu`（Git ⋯ 菜单）、`tool_area`（文件 / 导出菜单）。
- **删除类动作标红**：文件 / 文件夹「删除」、图片「删除图片」、属性行「删除」、表格「删除行 / 删除列 / 删除表格」。
- **表格右键菜单补齐图标**：上方 / 下方插入行（↑ / ↓）、左 / 右侧插入列（← / →）、左 / 中 / 右对齐（`FORMAT_ALIGN_*`），与其它菜单同构。
- **表格工具栏对齐下拉**：改用 `menu_item(checked=…)`（32 行高 + 主色对勾槽位），替换原先 28px / 12 号字 + Material `checked` 的另一套样式。
- 视觉语言与标签右键菜单（cs-ui `AdvancedTabs` 的 `_menu_row`）同档：32 行高 / 16 图标 / 14 号字 / 8 间距；菜单面板底色 / 发丝描边 / 圆角 / 阴影仍由 cs-ui 主题 `popup_menu_theme` 一处决定。

#### 护栏与验收

- 新增 `tests/test_context_menu_style.py`（10 条）：工厂比例（32 / 16 / 14 / 8 / 内边距 / 字体回退链）；危险色；禁用态；勾选槽位对齐；分隔项；侧边栏文件 / 文件夹菜单、空白区菜单、Git ⋯ 菜单真的走了工厂（行高 / 图标 / 文字 / 回调）；**源码级扫描**：`views/` 下除 `_menu_items.py` 外不得再出现裸 `ui.PopupMenuItem(...)`。
- `tests/test_table_view_native.py` 同步：菜单文字改用 `item_label` 读取；对齐下拉的勾选态断言改为对勾槽位；新增「表格右键菜单项紧凑 + 删除类走错误色」一条。
- 真机核验（桌面客户端，150% 缩放）：文件菜单项间距实测 48px 物理像素（= 32 逻辑，与工厂比例一致），圆角面板 + 发丝分隔 + 灰阶图标 + 深色文字；截图核对无截断 / 重叠。
- `ruff check src tests tools` 通过；相关回归：`test_context_menu_style` / `test_table_view_native`（除环境缺 `uv.lock` 的既有失败）/ `test_line_view_render` / `test_frontmatter_header_ui` / `test_tab_bar_advanced` / `test_key_bindings` 等通过。

### 2026-12-18 标签栏适配 cs-ui `AdvancedTabs`（通用能力改 cs-ui · 应用语义留本项目）

诉求原文：「标签功能适配使用 cs-ui 的 AdvancedTabs 组件。根据应用区分项目级逻辑（改动至该项目）与通用组件逻辑（直接改动 cs-ui）。」

#### 分工

| 层 | 改动 |
| --- | --- |
| **cs-ui（通用组件逻辑）** | `ui/layout/advanced_tabs.py`：新增 `tab_height`（标签本体高；栏总高 = 本值 + 1px 底边线，底边线外挂在标签高度之外）、`content_height=None` **仅标签栏模式**（不渲染内容区 / 不套内容卡片外框）、`menu_items: (item, index) -> [TabMenuItem | None, ...]` **整份自定义右键菜单**（`None` = 分隔线；`TabMenuItem(label, on_click, icon, disabled)`）、`TabItem.width` 逐项宽度覆盖、`ui()` 加 `@ft.memo`（父级重渲染不重建标签栏）；`TabMenuItem` 加入 `ui` 门面（`layout/__init__` + 重新生成 `_registry` + `ui-mcp build`）；SPEC / 示例（新增「仅标签栏、逐项宽度与自定义菜单」）/ 逻辑单测同步（135 → 155 项） |
| **本项目（应用语义）** | `views/tab_bar.py::TabBar` 重写为 `ui.AdvancedTabs` 的**适配层**（`content_height=None`、`tab_height=TOPBAR_H`、`tab_width=180`）：tab 字典 → `TabItem` 投影（key = `_tid`、标题 = 文件名 / 对比「左 ⟷ 右」、对比 `⇄` 图标 + 宽 260、未保存 → 后缀橙色小圆点 + tooltip「（未保存）」）；`_tab_menu_items` 右键菜单（文件操作 / 对比交换 / 关闭组，动作名与旧菜单逐项一致）；`on_select / on_close / on_new / on_context_action / on_reorder` 映射；回调经 `live` ref 读当前渲染闭包（实例 `use_memo([])` 只建一次）。`app/_tab_management.py` 新增 `reorder_tabs(keys)`（拖拽排序落库；`AppContext.reorder_tabs` 装配槽）；`app/__init__.py` 初始标签改走 `new_tab()`（补 `_tid`）；`app/_render.py` 传 `on_reorder=ctx.reorder_tabs`、去掉 `theme_mode` / 已无用的 `leading`；`styles.cs_color_scheme(mode)` + `bootstrap` 把 app 调色板映射进 `ColorScheme` 的主题角色（`surface_container_low=toolbar_bg` / `outline_variant=border` / `on_surface_variant=muted` / `surface_container_lowest=surface` / `on_primary`），cs-ui 组件的角色色与全应用同源 |

#### 状态所有权（不破坏现有功能的关键）

`AdvancedTabs` 内部也有 items / active 状态，App 的 `tabs` state 是唯一真相：
- `on_close` 恒返回 `False` → 组件不删内部项；关闭仍走 `confirm_close`（脏标签弹 `ConfirmCloseDialog` → 保存并关闭 / 不保存 / 取消）→ `do_close_many`；
- App 每次重渲染后 `use_effect` 把最新投影 `set_tabs(items, selected_index)` 回灌（投影签名没变就不调用）—— 选中（组件先乐观改 active 再 `on_change`）、关闭、变脏、拖拽排序后组件树都与 App 一致；
- 拖拽排序 `reorder_tabs(keys)` 只重排「某一组全部标签」占据的位置（拆分下两组各自排序、另一组原地不动），激活跟着原标签对象（下标重算），**不 bump 会话**（位置变了 ≠ 文档变了，编辑器不重建）；
- 新标签一律 `new_tab()` 分配 `_tid`（标签 key / 拖拽定位都按它，防下标漂移）。

#### 界面与交互（用 cs-ui 组件的既定观感）

- 行高不变：标签本体高 = `TOPBAR_H`(32)、栏总高 = 32 + 1px 底边线 —— 与大纲头部「定高 32 + 外挂 1px 线」同构，两列顶栏仍连成同一条水平带；紧凑密度里关闭 × / 新建 + 的命中盒随高度收（24 / 28），全为定尺寸 `Container(ink=True)`（无 Material 固有高控件）；
- 标签：定宽 180 + 省略号 + 全名 tooltip；激活态淡主色底 + 2px 主色底线，悬停有状态底色；未保存 = 标题后 6px 橙色圆点（悬停「未保存的修改」，标签 tooltip 追加「（未保存）」）；
- 新增能力（来自组件）：**拖动标签排序**、**溢出时左右滚动箭头 + 滚轮横向滚动**、关闭 × 常显、双击标签栏空白新建；
- 右键菜单为页面浮层（替换原 `ft.ContextMenu`）：条目 / 分组 / 图标 / 动作与旧菜单一致，禁用态由 `TabMenuItem.disabled` 控制；
- 拆分模式：左右两组各一个 `AdvancedTabs`（各自滚动 / 拖拽 / 菜单），中缝分隔线不变。

#### 护栏与验收

- 新增 `tests/test_tab_bar_advanced.py`（12 条）：标题 / 脏判定与 `app._tab_helpers` 同口径交叉断言；`_tab_item` 投影字段；`_tab_menu_items` 条目 / 分隔线 / 动作上抛（有路径 / 无路径 / 对比 / 有比较源）；渲染树标题与未保存圆点；点标签 → `on_select`；关闭 × → `on_close` 且组件不删项、App 状态变更后回灌生效；+ → `on_new`；拖拽 → `on_reorder(_tid 顺序)` 与回灌；`active_index` 回灌；变脏回灌且实例不重建。
- `tests/test_topbar_height.py` 按新结构重写 9 条：标签面 / 定位槽高 == `TOPBAR_H`；栏总高 == `TOPBAR_H + 1`；无 IconButton/Dropdown；墨迹按钮 ≤ `TOPBAR_H` 且有 tooltip / on_click；大纲头部三条不变；两列顶栏上下 padding 为 0 且总高相等（底线共线）；对比标签同高且槽宽 260。
- `tests/test_tab_management.py` 新增 `TestReorderTabs`（4 条）：全量重排 / 同序 no-op / 拆分下组内重排不影响另一组位置 / 键不全或跨组或含未知键忽略。
- cs-ui：`scripts/_advanced_tabs_logic.py` 155 项通过（新增 20 项：密度派生量、`TabItem.width`、`content_height=None` 不建内容体、自定义菜单行数 / 高度 / 禁用 / 点击收起、内置菜单不变）；`_doc_check.py`（含新示例真渲染）、`gen_ui_registry.py --check`、`_ui_mcp_logic.py`、`_perf_logic.py`、`_tokens_logic.py`、`build_docs_i18n.py --check` 全部通过；`ui-mcp build` 已重建索引。
- 本项目：`ruff check src tests tools` 通过；`test_tab_bar_advanced` / `test_topbar_height` / `test_tab_management` / `test_boot_smoke` / `test_app_wiring` / `test_flat_design` / `test_render_memo` / `test_open_switch_perf` / `test_split_editor` / `test_split_scroll_anchor` / `test_reopen_closed` / `test_file_dialogs` / `test_shared_doc_sync` 等 280+ 用例通过。

### 2026-12-18 性能：文件打开 / 文件切换极速化（菜单按需重建 · 状态消息不进 App state · 文件树行复用 · 首屏窗口按需）

诉求原文：「梳理代码，极致优化文件打开、文件切换的速度，保证高性能、极速响应。要求采用最佳实践，遵循软件交互直觉，实现简洁、易理解、高性能的声明式程序。面向用户（效果与文案密度）、开发者（可读可测）、AI智能体（可查可复算）三者的体验进行优化，不破坏现有的功能。」

#### 先量再改（诊断）

一次打开 / 一次切换 = **一次 App 重渲染 + 新挂载一个编辑器**。探针 + cProfile 拆出来的大头：

| 成本项 | 与什么成正比 | 旧写法的问题 |
| --- | --- | --- |
| flet 差分包（旧编辑器子树卸载 + 新子树配置） | 首屏构造的控件数 | 固定首屏 160 行 ≈ 1500 个控件；切标签 / 打开文件都要付一遍 |
| 全局菜单重建（~25ms/次） | 菜单内容是否真的变 | props 里有「当前文件**路径**」→ A 文件 → B 文件每次都判 props 变化，整棵 ~150 控件重建 |
| 状态栏消息 | 消息条数 | 存在 App state 里：「正在打开」「已打开」「已保存」「3 秒后清空」每条 = 一次 App 整树重渲染（打开文件推两条） |
| 侧边栏文件树 | 文件夹里的行数 | App 每次重渲染都把全部行重建一遍（30 个文件 ≈ 600 控件、~100ms，随文件数线性增长）；切标签只是高亮换一行也要整棵重建 |

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/global_menu.py` | `build_global_menu` 传 `has_file=bool(ctx.file_path)`（**取代路径字符串**）；`GlobalMenu` prop `current_path` → `has_file`，只用于「查看当前文件历史」的禁用态。效果：文件→文件切标签命中 `@ui.memo`，只有「未命名 ↔ 有文件」翻转才重建 |
| `views/status_bar.py` | 新增 `@ui.observable` 小对象 `StatusNotice`（`text / kind / seq` + `show()` / `clear(seq)`，同大纲 `OutlineFocus` 模式）；`StatusBar` 新增 `notice` prop 并订阅它（取代 `status_message` / `on_status_clear`）；3 秒自动清空的计时器按 `seq` 校验——过期计时器不会清掉后来推送的新消息，同文案再次推送也重启倒计时 |
| `app/__init__.py` · `app/_context.py` · `app/_render.py` | `status_message` state → `status_notice`（`use_memo` 持有的 `StatusNotice`）；`set_status_message` 只写这个 observable；`ctx.status_notice` 下发给状态栏 |
| `views/_row_cache.py` | `RowCache` 泛化为 `Hashable` key（编辑器行 = 行对象 uid，文件树行 = 类型 + 路径）；docstring 补「谁在用」「缓存控件里的回调必须身份稳定」 |
| `views/sidebar.py` | `_render_files_panel` 增 `row_cache / menu_state / drag_registry` 参数；文件行 / 文件夹行 / 最近文件行三类行按**整张外观输入表**（props）走 `RowCache`；`Sidebar` 持有 `RowCache`、身份稳定的回调代理（`_panel_cbs`，调用时取最新闭包）、跨渲染的会话字典（右键分流标志 `menu_state` / 拖拽注册表 `drag_registry`）；行缓存淘汰时同步清掉 `drag_registry` 里失效 id 条目（`id()` 会复用） |
| `views/editor/__init__.py` | `_WINDOW_INITIAL` 160 → **64**（默认字号下覆盖 1080p / 1440p 窗口）；`_WINDOW_MARGIN` 40 → 24、`_WINDOW_CHUNK` 120 → 64（扩窗步长 ~一屏，滚动扩窗更平滑） |
| `views/editor/_scroll.py` | 新增纯函数 `viewport_window_rows(viewport_h, body_font_size, line_height)`（用**最小行高** = 字号 × 行高作除数 → 一定是覆盖视口的保守上界）；`_on_content_resize` 读 `e.height` 记录视口高度并 `request_line_window(...)` 把窗口补到覆盖视口（首屏拿视口高度只能靠它：`on_scroll` 要等用户先滚动）——4K / 小字号首屏不会在视口底部留空白带；窗口只增不减，常见窗口下是一次比较即返回 |
| `tests/test_large_doc_open.py` | 表格跨窗口边界用例的行数按 `_WINDOW_INITIAL` **现算**（不再写死 155/160 行）；幂等用例补 `before == _WINDOW_INITIAL`（首屏窗口必须盖住 800px 测试视口 + 余量） |
| `tests/test_open_switch_perf.py`（新） | 14 条行为护栏（见下） |
| `tools/perf_probe.py` | 新增「切标签」「打开文件」两列（8 个场景）；截获 `page.run_task` 的 future 等打开任务跑完再 pump，量端到端 |

#### 护栏（`tests/test_open_switch_perf.py`，全部行为断言，不看墙钟）

- 菜单：两文件间切标签 → 菜单控件对象**同一个**；未命名 ↔ 文件翻转 → 必重建；`has_file` 直接决定「查看当前文件历史」禁用态；
- 状态消息：推送 / 清空 → **0 次 App 渲染**，文案出现在状态栏；`StatusNotice.seq` 语义（过期清空被拦、同文案重启倒计时）；
- 文件树：切标签后未变高的行是**同一个控件对象**（新旧当前文件两行换新）；推状态消息时一行都不重建；
- 首屏窗口：`_WINDOW_INITIAL` 在「覆盖常见视口」量级（40..96 且 × 字号×行高 ≥ 1080）；`viewport_window_rows` 保守性；1200 行首屏只建 `_WINDOW_INITIAL` 行；视口 4000px → `on_content_resize` 补窗到 ≥ 视口所需行且 top 留白恒 0；800px 常见视口不扩窗；
- 渲染计数：一次切标签 = 1 次 App 渲染；一次打开文件 = 1 次 App 渲染。

#### 实测（进程内无头，`tools/perf_probe.py 0 300 3000`，同机取多轮最小值，本机噪声约 ±20~30%）

| 场景 | 改前 0 行 | 改后 0 行 | 改前 300 行 | 改后 300 行 | 改前 3000 行 | 改后 3000 行 |
| --- | --- | --- | --- | --- | --- | --- |
| 切标签（同规模两标签来回切） | 30.8 | **25.6** | 236.4 | **92.7** | 203.0 | **110.1** |
| 打开文件（读盘 + 解析 + 挂标签 + 挂载） | 95.4 | **73.0** | 266.4 | **138.4** | 381.0 | **264.9** |

侧栏打开、同一文件夹内切标签（30 个文件的目录，临时探针中位数）：**377.2 → 100.9 ms**；
侧栏关同场景：**338.7 → 101.7 ms**——文件树整棵重建那一笔（~100ms 起、随文件数线性增长）已消除。

剩余成本结构：flet 对「旧编辑器 64 行控件卸载 + 新编辑器 64 行控件配置」的差分包
（`ObjectPatch` 的 `_configure_dataclass` / `_removed_controls`，切标签里最大的一笔）
+ App 重渲染里的固定成本小组件（各 ~1ms）。要再降一个量级需让编辑器跨标签常驻（不卸载），
属另一轮架构改造，本轮不做。有意保留：`auto_save_on_switch` 在切换离开**脏**文档时
同步落盘（序列化 + 覆盖前备份 + 原子写，1200 行 ~10~40ms）——「切换 = 保存点」的
数据安全语义。

#### 验收

- `tests/test_open_switch_perf.py` 14 passed；`tests/test_large_doc_open.py` + `tests/test_scroll_extent.py` 27 passed；
  `tests/test_render_memo.py` / `tests/test_boot_smoke.py` / `tests/test_app_wiring.py` / `tests/test_app_contracts.py` /
  `tests/test_plain_text_docs.py` / `tests/test_sidebar_file_tree.py` / `tests/test_fs_watch.py` 既有用例无新增回归；
  `ruff check src tests tools` 通过。
- 护栏变异验证：把 `has_file` 改回传路径 → `test_menu_is_reused_when_switching_between_two_files` 红；
  把文件树行缓存短路（`if True: return make()`）→ `test_file_tree_rows_are_reused_across_tab_switch` 红；
  把 `_WINDOW_INITIAL` 改回 160 → `test_initial_window_is_small_and_covers_common_viewport` 红。
- 环境性既有失败（与本次改动无关，HEAD 同样复现）：`test_plain_text_docs.py::test_plain_doc_has_no_header_row`、
  `test_code_block_native.py` 4 条头部/语言菜单用例、`test_table_view_native.py::test_no_legacy_table_dependency_in_source_or_manifest`（缺 `uv.lock`）、
  `test_key_repeat.py` / `test_shortcut.py` 少数计时敏感用例（偶发）。

### 2026-12-18 修复：拖拽多行选区跨过空行 / 仅空格行时显示行尾换行符选中色块

诉求原文：「鼠标拖拽选中多行时，若行为空（或仅有空格）、仍需显示对应选中视觉效果。」
修正口径：「不是渲染整行，而是以选中空字符形式选中行尾的换行符。」
补充口径：「空行中的空格也需要有正常的选中效果并验证换行符选中效果。」

#### 根因

空白行（空 / 仅空格）走 `RenderedLine` 的空白行分支，只渲染一个空格占位、完全忽略 `outward_range`；
且 `_build_highlight_map` 对空行给出的 `(0, 0)` 与「选区终点恰在行首」无法区分，不能直接拿
`outward_range is not None` 当选中判据。

#### 修复

| 位置 | 改动 |
| --- | --- |
| `views/_editor_helpers.py` | 新增纯判定 `_blank_line_selected`（空白行是否参与选区）与 `_outward_eol_selected`（本行行尾换行符是否被跨行选区选中，仅 `b_li > li` 为真）；`_build_highlight_map` 对空白行保留真实字符级范围（仅空格行只铺选中那段空格），空行恒 `(0,0)` |
| `views/_spans.py` | 新增 `blank_line_spans(raw, style, outward_range)`：空行单空格占位；仅空格行按原始空格渲染（宽度与光标 raw 偏移一致）并对落入选区范围的空间字符铺常规选区底色（`selection_highlight_bg`） |
| `views/rendered_line.py` + `line_view.py` + `editor/_render.py` | 下发 `outward_eol_selected` prop；空白行分支在换行符真被选中时，于行尾（末视觉行实际行尾 x）叠一个空字符窄色块：宽 = 一个空格字符宽（保底 2px）、高 = `base*line_height`，不铺满整行 |
| `tests/test_blank_line_selection.py` | 新增覆盖：选区/换行符判定规则表、映射中间空行 / 锚点 / 终点行首 / 零长度 / 仅空格局部与端点范围、真实 `LineView` 渲染中空格字符级选中与换行符色块位置/宽度/高度/选中色，以及未选中无装饰 |

#### 验收

- `tests/test_blank_line_selection.py`（11 项）全部通过；`tests/test_editor_helpers.py`、`tests/test_code_block_selection.py`、`tests/test_line_view_render.py` 既有用例无回归；`ruff check` 通过。

### 2026-12-18 调整：头部文案缩写为「元数据」+ 收起态单行摘要替代头部

诉求原文：「1、{}YAML前置元数据 在界面上的描述缩写为元数据。2、元数据收起状态时，直接把内容行替代 “{}YAML前置元数据”（即收起时只有一行）」

| 项 | 行为 |
| --- | --- |
| 界面文案 | 属性卡头部 `YAML 前置元数据` → `元数据`；设置开关 `前置元数据默认收起` → `元数据默认收起`；全局菜单「段落」→ `元数据` |
| 收起态（单行） | 不再渲染头部（图标 / 标题 / 计数徽标 / 复制 / 折叠按钮全部不出现），卡片内只剩一行内容摘要（如 `类型：笔记，教程 \| 标签：技术，生活 \| 系列：通用，专题 \| 短链接：…`），行尾一个 12px 展开箭头；点击整行或箭头展开；四字段全空时显示 `元数据 · 未填写` |
| 展开态 | `{} 元数据  [9 项]  ⧉ ⌄` 头部 + 可编辑属性表；点头部折叠按钮可再次收起 |
| 紧凑几何 | 收起态卡片上下内边距 `XS(2)`、卡片内只有单行 Row（无内部 Column 间距）；展开态仍为 `XS + SM` 与 `XS` 间距 |

改动：`views/_frontmatter.py`（头部文案、收起态改为摘要行直接替代头部 Column、空值占位 `元数据 · 未填写` + 展开箭头）、`views/settings_dialog.py`、`views/global_menu.py`、`tests/test_frontmatter_header_ui.py`。

验收：`tests/test_frontmatter_header_ui.py` + `tests/test_document_header.py` 44 passed；`ruff check src tests` 全部通过。

### 2026-12-18 功能：前置元数据属性卡默认收起 + 一行紧凑摘要

诉求原文：「YAML前置元数据默认收起（可在设置中设置），收起时保持极致精致、紧凑，减小卡片内行距，内容行以“ | ”划分类型、标签、系列与短链接，类型、标签、系列的多项文字以“，”隔开。」

#### 口径

| 项 | 行为 |
| --- | --- |
| 默认收起 | 设置项 `frontmatter_collapsed` 默认 `True`（老 settings.json 缺键自动取默认）；设置 → 编辑 →「文档头文件」→「前置元数据默认收起」开关可改 |
| 收起态内容行 | 只取 `类型 / 标签 / 系列 / 短链接` 四字段，按此顺序以 ` | ` 分隔；多选字段的多项以 `，` 连接；空字段整段省略；四字段全空显示「未填写」；单行省略 + 悬停 tooltip 显示全文 |
| 极致紧凑 | 卡片上下内边距 `XS(2)`（展开态为 `XS + SM`）；头部与内容行间距 `0`（展开态 `XS`）；摘要字号 `base-6`；头部复制/折叠图标按钮由 `ft.IconButton`（Material 固有高 40）改为 22×22 定尺寸 Container |
| 交互 | 点摘要行或头部「展开」按钮展开；展开后点「折叠」收起；手动切换仅作用于当前卡片（override）；改设置时清掉手动 override，所有卡片跟随新默认 |

#### 改动

| 位置 | 改动 |
| --- | --- |
| `services/frontmatter.py` | 新增纯函数口径：`SUMMARY_FIELDS`、`SUMMARY_FIELD_SEP = " | "`、`SUMMARY_VALUE_SEP = "，"`、`summary_segments(pairs)`（→ `[(字段, 展示文本)]`，跳过空值）、`summary_text(pairs)`（纯文本形式） |
| `config/settings.py` | 新增 `DEFAULT_SETTINGS["frontmatter_collapsed"] = True` |
| `views/_frontmatter.py` | `render_frontmatter(..., collapsed_by_default=True)`；折叠态改为 `use_state(None)` override + `use_effect` 跟随默认；摘要用 `TextSpan`（字段名 `_key_color`、值 `c.text`、分隔符淡灰，字体均走 `_face(FONT_MAIN)`）；紧凑内边距 / 行距；头部图标按钮改 `_header_icon_button`（22×22 Container） |
| `views/line_view.py` / `views/editor/_render.py` | 新增行 prop `frontmatter_collapsed`（取自 `ctx.settings.get("frontmatter_collapsed", True)`）并透传 |
| `views/settings_dialog.py` | 「文档头文件」卡片新增「前置元数据默认收起」`_switch_row`（写回 `frontmatter_collapsed`） |
| `tests/test_document_header.py` / `tests/test_frontmatter_header_ui.py` | 新增摘要纯函数用例、默认收起/空字段省略/「未填写」交替、摘要点击与图标切换、紧凑几何对比、设置项写回、默认 prop 变更后跟随与 override 清除 |

#### 验收

```
python -m pytest tests/test_document_header.py tests/test_frontmatter_header_ui.py -q   # 44 passed
python -m ruff check src tests --output-format=concise                                # All checks passed
```

### 2026-12-18 修复：YAML 前置元数据完全采用 cs-ui 的字体配置

诉求原文：「修复：YAML 前置元数据的字体未能完全采用 cs-ui 的字体配置（需要使用 cs-ui 的字体配置）」。

#### 根因（两条）

cs-ui 的字体配置包括两部分：**族名**（`ui.BODY_FAMILY` / `ui.monospace_family()`）与
**平台回退链**（`ui.body_font_fallback()` / `ui.monospace_font_fallback()`），且随包等宽族
JetBrains Mono **不含 CJK 字形**。属性卡里手写了 `font_family=FONT_MONO` / `FONT_MAIN`，等于绕过
cs-ui 的主题默认字体，问题有二：

1. **中文被放到系统字体**：「类型 / 标签 / 系列 / 创建时间…」等中文键名、计数徽标「9 项」、
   折叠摘要「类型: [技术]」、拖拽预览都是等宽族，中文只能回退到系统字体（微软雅黑 / 苹方），
   而不是 cs-ui 随包的普惠体——属性卡看起来和整页「两套字」；中文数组值（如 `[技术, 生活]`
   在无预置回退为文本框时）同理；
2. **回退链缺失**：显式写了族名的文本 / 输入框 `text_style` / `hint_style` 没有 `font_family_fallback`；
   拖拽预览的分隔符 `": "` 根本没写字族。

#### 修复

| 位置 | 改动 |
| --- | --- |
| `styles.py` | 新增 `FONT_MAIN_FALLBACK` / `FONT_MONO_FALLBACK`（取自 `ui.body_font_fallback()` / `ui.monospace_font_fallback()`），与族名常量成对 |
| `views/_frontmatter.py` | 新增 `_face(family)`：把 cs-ui 字体配置拆成 `font_family` + `font_family_fallback`；卡片内全部文本 / 键值与占位样式 / 表头 / 拖拽预览 / 折叠摘要统一走它。**中文一律用 cs-ui 正文族（普惠体）**：键名字段、计数徽标、折叠摘要、拖拽预览全部改用 `FONT_MAIN`；`_value_style` 只对纯 ASCII 的结构化值（数字 / 布尔 / 英文数组）用等宽族，含中文的值用正文族 |
| `tests/test_frontmatter_header_ui.py` | 扩展 `test_frontmatter_uses_cs_ui_font_config_everywhere`：显式族名必属 cs-ui 三族、回退链与 cs-ui 配置完全相等，**且含中文的文本/输入框/占位不得用等宽族**（纯 ASCII 数值仍用等宽） |

#### 验收

```
python -m pytest tests/test_frontmatter_header_ui.py -q   # 12 passed
python -m ruff check src tests --output-format=concise   # All checks passed
```

### 2026-12-17 功能：格式化时添加 / 更新文档头文件（可在设置中开关）

诉求原文：「配置功能（可在设置中配置是否开启）：格式化时添加、更新头文件；未存在头文件时添加，
存在时若本次格式化有内容修改，则更新更新时间为当前时间；设置中增加配置，对预置键的值进行增加、
删除、修改：类型、标签、系列。」

#### 头文件格式（固定 9 字段，顺序即写出顺序）

```yaml
---
类型:            # 多选（设置预置值，YAML 行内数组 [a, b]）
标签:            # 多选（同上）
系列:            # 多选（同上）
创建时间:        # 默认 = 文件创建时间，属性卡可改
更新时间:        # 默认 = 文件最后修改时间，属性卡可改
是否可评论:      # 是 / 否
是否附带版权:    # 是 / 否
短链接:          # 文本
摘要:            # 文本
---
```

#### 口径

| 场景 | 行为 |
| --- | --- |
| `format_frontmatter=false` | 格式化与旧版完全一致（不碰头文件） |
| 格式化时**无**头文件 | 在正文最前添加标准头文件；创建时间 = 文件创建时间，更新时间按下方统一规则（未保存文档的文件时间回退当前时间） |
| 格式化时**有**头文件 + 本次内容有改动 | 只把 `更新时间` 改为**当前时间**；其它字段、自定义键与顺序原样保留（缺 `更新时间` 行时补在闭合围栏前） |
| 格式化时**有**头文件 + 本次内容无改动 | 把 `更新时间` 改为**文件最后修改时间**；若与现有值一致则原样返回（不写回、不推撤销历史） |
| 属性卡编辑 | `类型 / 标签 / 系列` 用 cs-ui `MultiSelect`（选项 = 设置预置值 ∪ 文档已有值，可累积点选、面板保持展开）；`是否可评论 / 是否附带版权` 用 Switch 开关（开=是 / 关=否）；时间/短链接/摘要保留紧凑 TextField；未知键仍为通用文本 |
| 设置 → 编辑 →「文档头文件」 | 总开关 + 三组预置值编辑器：新增（输入框回车或点「添加」）/ 修改（行内确认 / 取消）/ 删除（每次回传完整映射） |

#### 改动

| 位置 | 改动 |
| --- | --- |
| `services/frontmatter.py`（新） | 唯一口径的纯函数服务：`HEADER_FIELDS` 常量、`header_span` / `has_header`、`build_header`、`apply_header`（缺失添加 / 改动刷新更新时间）、多选/布尔/时间解析序列化、`file_times`、`normalize_presets` / `presets_from_settings` |
| `config/settings.py` | 新增默认项 `format_frontmatter: True`、`frontmatter_presets`（类型/标签/系列默认预置）；`load_settings` 深合并预置值（老 settings.json 缺键补默认，用户删空保留空列表） |
| `views/editor/_format.py` | 格式化动作接入开关：原文模式与普通模式都先判定 `changed`（对齐末尾换行比较），再经 `apply_header` 添加/更新头文件；依赖契约 `FormatEnv` 增加 `settings` / `file_path` |
| `views/_frontmatter.py` | 属性卡值编辑器按字段语义分发：`类型/标签/系列` → `_PresetMultiSelect`（`use_memo` 缓存实例，选中后面板保持展开；`use_effect` 同步外部文档变化）；布尔字段 → Switch 开关；时间字段提示格式 |
| `views/line_view.py` / `views/editor/_render.py` | 把 `frontmatter_presets` 作为行 prop 透传（内容相等 memo 仍命中），不把整份 settings 塞进每行 |
| `views/frontmatter_settings.py`（新） / `views/settings_dialog.py` | 设置「编辑」页新增「文档头文件」卡片与 `PresetEditor`；面板关闭时提前返回空隐藏层，不构建整棵对话框子树（避免隐藏输入框干扰全局“当前可编辑输入框”定位） |

#### 验收

```
python -m pytest tests/test_document_header.py tests/test_frontmatter_header_ui.py -q   # 33 passed
python -m ruff check src tests                                                        # All checks passed
```

新增测试：

1. `tests/test_document_header.py`：9 字段顺序与布局、缺失添加、已有无改动改为文件最后修改时间、已有有改动改为当前时间、
   自定义键保留、多选/布尔/时间/预置值归一化、设置默认值与旧 settings 深合并；格式化接入（开关关闭不改行为、
   缺失添加、文件时间默认值、已有+改动刷新、无改动零写回、原文模式生效）。
2. `tests/test_frontmatter_header_ui.py`：属性卡 MultiSelect 渲染与已选 Chip、
   预置外旧值保留、无预置回退文本、布尔 Switch 切换写回 YAML、MultiSelect 选中两项写回 `[笔记, 文章]` 且面板保持展开；
   设置面板卡片渲染、开关写回 `format_frontmatter`、预置值新增 / 修改 / 删除均回传完整映射。

### 2026-12-17 交互：滚动条静止隐藏，悬停 / 滚动时显示

诉求原文：「滚动条需在静止时不可见、移到滚动条上或滚动时可见（而不是始终可见）」

上一轮把滚动条改成了主题里的 `ScrollbarTheme`，但当时取的是**常显**（`thumb_visibility=True`）——
长文档侧边会一直挂着一条竖条。本轮按诉求改成「静止隐藏、需要时出现」。

#### 口径

| 状态 | 表现 | 实现 |
| --- | --- | --- |
| **静止** | 整条滚动条都不可见（拇指淡出，轨道随之消失） | `thumb_visibility=False` + `track_visibility=True`（轨道**跟着拇指走**，拇指不可见时轨道也不可见） |
| **滚动** | 拇指出现（含程序化滚动：翻页 / 大纲跳转 / 搜索定位） | Flutter 的 Scrollbar 在滚动（含动画）期间显示拇指 |
| **悬停** | 指针移到滚动条上，拇指出现，可直接拖动 | 同上（Scrollbar 自身响应悬停） |

`track_visibility=True` 是关键：若把它也设成 `False`，轨道会与拇指解耦，静止时可能残留一条
空轨道；设成 `True` 后「轨道 + 拇指」一体出现、一体消失，静止时界面是干净的。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `styles.py` | 新增纯函数 `scrollbar_theme(mode)`：**滚动条主题的唯一来源**（文档区 / 大纲列 / 表格内的滚动条共用），可见性口径与几何都写在这里 |
| `bootstrap.py` | 亮 / 暗两套主题都改用 `scrollbar_theme(mode)`，删掉原先就地手写的 `_scrollbar_theme` |

#### 验收

```
python -m pytest tests/test_flat_design.py -q        # 13 passed
python -m pytest tests -q                            # 1832 passed（既有环境性失败 7 项）
python -m ruff check src tests                       # All checks passed
```

`tests/test_flat_design.py` 新增 2 条：

1. **可见性口径**：`thumb_visibility is False`（常显即失败）、`track_visibility is True`
   （轨道必须跟着拇指）、几何取 token（8px / `Radius.MD`）、拇指用正文色降不透明度、
   轨道用 `Colors.border`，且亮暗两套主题的拇指色不同；
2. **单一来源**：源码扫描确认 `ScrollbarTheme(` 只在 `styles.py` 出现，`bootstrap` 不得
   再就地构造（两处各写各的迟早漂出不同的粗细或可见性）。

反向验证：把 `thumb_visibility` 改回 `True`，第 1 条立刻变红。

**真机**（per-monitor DPI 感知抓图 + 逐列像素比对，1200 行文档）：

| 状态 | 编辑区右缘的滚动条 |
| --- | --- |
| 静止 | **不可见**（该列与静止态逐像素相同） |
| 悬停（指针移到滚动条上） | **出现**（细柄 + 拇指，整图差异 4310 像素） |
| 滚动（滚轮翻页瞬间） | **出现**（细柄 + 拇指） |

### 2026-12-17 修复：文档滚动条抖动、不跟手（滚动范围不再随物化而变）

诉求原文：「修复滚动条效果，当前在文档中会异常抖动、不跟手。需保证流畅稳定、操作自然。」

**先量再改**：在真机客户端上挂钩 `on_scroll`，把每次上报的 `maxScrollExtent`（滚动条
长度的唯一来源）记下来，再驱动翻页滚动。修复前一次翻页里它从 **84537 掉到 49578**
（**-25%**，极差 35058px）——滚动条长度被反复重算，文档被钳制到新的最大值，拇指跟着跳。

#### 根因（四条，全是「范围被算错」，不是滚动逻辑本身）

| # | 根因 | 后果 |
| --- | --- | --- |
| 1 | 文本行高度用 `line.raw` 的宽度估视觉行数，而 raw 含 `**`、反引号、`~~` 等**不渲染**的标记 | 宽度被系统性高估，每行被算成多一个视觉行（29.6 → 55.2），1600 行文档**总高高估 73%** |
| 2 | 代码块估算用正文行高 1.6，渲染端实际是 cs-ui 的 1.5 | 每块高估 ~10px，滚动条随代码块被实测逐块回落 |
| 3 | 表格整组高度没有算准（`TableView` 不上报尺寸） | 每张表偏小 ~24px，滚动条随表格被布局而变长 |
| 4 | Flutter 的 `maxScrollExtent` 是**外推值**（已布局项平均高 × 剩余项数），随视口移动而变 | 范围本身不稳定，即使模型对了也会抖 |

模型总高偏大 ⇒ 写进 ListView padding 的「未构建区留白」偏大 ⇒ 滚动条偏长；行被实测后
模型回落 ⇒ 留白缩小 ⇒ 滚动条缩短。**长度一路缩水，就是用户看到的抖动与不跟手。**

#### 修法（一条原则：滚动范围只由内容决定）

| 位置 | 改动 |
| --- | --- |
| `views/editor/_scroll.py::_estimate_line_height_uncached` | 文本行改用**渲染层同一算法** `_line_visual_layout` 数视觉行（与渲染 / 光标共用一份换行逻辑），不再拿 raw 源码宽度估；代码块改用 cs-ui 的 `LINE_HEIGHT`(1.5) 与 `_HEADER_H`(22) 常量，并按字号缩放（不再写死 14） |
| 同上 | 表格：整组高度 = 工具栏 + 表头行 + 数据行 × 行高 + 容器纵向内边距（全部取渲染端同组常量），**组内每行同值**（组高 / 组行数），前缀和在组内与组外都对得上 |
| `views/editor/__init__.py` | ListView 加 `cache_extent`（= 已构建窗口总高的一半）：让 Flutter 把窗口里**每一项**都布局出来，外推项数归零，`maxScrollExtent` = 已布局项总高 + 留白 = 内容总高。新增 `_render.window_extent()` 提供窗口总高 |
| `bootstrap.py` | 滚动条统一走主题 `ScrollbarTheme`（单一来源）：始终可见（不忽隐忽现）、8px 细柄、圆角 4、淡轨道；中性色不占用「主题色只留给高亮」的配额 |

#### 效果（同机、同无头夹具之外的**真机客户端**实测，40 次翻页）

| | 修复前 | 修复后 |
| --- | --- | --- |
| `maxScrollExtent` 极差 | **35058 px（70.7%）** | **110 px（0.22%）** |
| 最大单次跳变 | 26217 px | 90.9 px |
| 变化次数 | 多次 | 3 次（且都 ≤91px） |
| 滚动过程慢操作 / 界面无响应告警 | — | **0**（仅启动期 1 条既有告警） |

模型总高从「高估 73% 且一路回落」变成**稳定的常数**（与窗口大小、视口位置无关），
剩余 110px 是数学块等占位估算的固有残差（0.22%，拇指长度变化约 1px，不可感知）。

#### 验收

```
python -m pytest tests/test_scroll_extent.py -q        # 11 passed
python -m pytest tests -q                              # 1832 passed（既有环境性失败 7 项）
python -m ruff check src tests                         # All checks passed
```

`tests/test_scroll_extent.py`（**新增** 11 条）钉的是**不变量**，不是墙钟：

1. 文本行估算 == 渲染层同一算法的视觉行数，且**与行内标记无关**（刻意构造「渲染文本
   刚好不换行、raw 刚好换行」的用例，旧写法在这里必然算错）；
2. 代码块估算用 cs-ui 的行高常量（并断言它**小于**按正文行高算出的旧值，防回归）；
3. 代码块估算随字号缩放（不写死 14）；
4. 表格组内每行同值、组高 == 渲染端常量公式、且随数据行数增长；
5. **滚动范围只由内容决定**：小窗口与全量窗口下「留白 + 已构建总高」恒等于文档总高，
   总高逐位不变；
6. 渲染出的 ListView：`cache_extent` 覆盖整个已构建窗口，且 padding 与前缀和自洽
   （小文档同样覆盖）。

反向验证：把估算退回旧写法（raw 宽度 + 正文行高），第 1、2、3 条立刻变红。

**真机**：per-monitor DPI 感知抓图确认滚动条贴在编辑区右缘、细柄、位置随滚动到中部；
滚动过程日志无 ERROR / CRITICAL、无慢操作告警。

### 2026-12-17 视觉：扁平化——文档流块去阴影，边界收成一条线

诉求原文：「面向扁平化设计，优化元素边界干净利落（比如去除代码块、表格的阴影）」

看图能立刻指出的三处"不干净"：

1. 代码块、表格各自挂一层 `card_shadow(Elevation.LOW)` 淡阴影 —— 它们与正文同在一张
   纸上，阴影却把它们读成"浮起来的窗口"，而且块的边界因此变成**两层**（模糊的影 +
   硬的线）；
2. 表格的边界画了**两遍**：外层容器 `1px @0.08 + 圆角 16`，里面的 `DataTable` 再来
   `1px @0.10 + 圆角 12`，两条线相距 4px、粗细圆角都不同；
3. 边线用了三种透明度（属性卡 `text@0.08`、表格 `border@0.08`、TOC/代码块实色），
   并排时深浅不一；圆角也有 16 / 12 / 8 / 6 四种在正文区同时存在。

#### 口径（一条规则，三句话）

| 类别 | 长相 | 用在 |
| --- | --- | --- |
| **文档流块** | **无阴影** + `block_edging`：1px `Colors.border`（可选左侧 3px 强调条）+ 圆角 `Radius.MD`(6) | 代码块、表格、TOC 卡片、公式块、属性卡 |
| **浮层** | 阴影（`Elevation.OVERLAY` / `DIALOG`）+ 大圆角 | 对话框、下拉菜单、浮动搜索、标签溢出层 |
| **同一处只有一道边** | 块的外框只由**一层**容器表达；块内部的分隔线（表格网格、卡片头部细线）属内容纹理 | 表格不再自带边框 / 圆角 / 底色 |

依据：扁平化去掉的是**装饰性海拔**，不是层级语义。阴影在阅读界面上表示"这块盖在
纸面之上"，用在正文块会与"文字贴着纸面"的直觉冲突；浮层则真的浮着，那里阴影是
"谁盖住谁"的信息。`Radius.MD` = cs-ui 代码块卡片的 `RADIUS["md"]`，所以同一篇文档里
代码块 / 表格 / TOC 排在一起时圆角严丝合缝。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `styles.py` | `Elevation` 收窄为 **OVERLAY / DIALOG** 两档（删除正文块的 `LOW`），阴影改写成声明式预设表 `_SHADOW_PRESETS`；新增 `block_edging(c, accent?)` 作为**文档流块的唯一边界**；`Radius` 注释按新分工重写 |
| `views/code_block.py` | 不再传 `shadow`：定界交给 cs-ui 卡片自带的 1px 描边（`border_color = c.border`，与 `block_edging` 同色同粗细） |
| `views/table_view.py` | 去阴影；容器改 `block_edging` + `Radius.MD` + `clip_behavior`（表头色带/行底纹裁到圆角）；`DataTable` 的 `border` / `border_radius` / `bgcolor` / 底部边框全部撤掉 —— 底色交还卡片（`code_block_bg`，与代码块同档），网格线提到 0.8 / 0.55（它现在承担表格内部结构）；当前行描边环 18 → 8 = 内层 6 + padding 1 取最近 token |
| `views/line_view.py` | TOC 卡片：四边各写一次 `BorderSide` → `block_edging`，圆角 8 → 6；公式块浏览态补上编辑态那条 3px 左侧强调条（块长相不随光标进出而变形） |
| `views/_frontmatter.py` | 三边线色 `text@0.08` → `block_edging` 的 `Colors.border`，左侧 3px 强调条保留 |
| `views/floating_search.py` | `Elevation.MEDIUM` → `Elevation.OVERLAY`（重命名，行为不变） |
| `tests/test_flat_design.py` | **新增** 11 条，见下 |

#### 验收

```
python -m pytest tests/test_flat_design.py -q                      # 11 passed
python -m pytest tests -q                                          # 1821 passed（既有环境性失败 7 项，见下）
python -m ruff check src tests                                     # All checks passed
```

`tests/test_flat_design.py` 断言的是**规则**而不是像素：

1. `Elevation` 里不存在正文块档位（`LOW` / `MEDIUM` 被加回来即失败）；
2. 浮层阴影随档位单调变强（模糊 / 偏移），`NONE` 与未知档位恒为空；
3. `Radius.MD == 6 == cs-ui RADIUS["md"]`（上游改数字会立刻红，而不是等眼睛发现错位）；
4. 渲染出的代码块卡片：**无阴影** + 四边 1px + 圆角 6；
5. 渲染出的表格：卡片无阴影，且 `DataTable` 的 `border is None` / 圆角为 0 / 底色为
   透明 / 底部边框关闭（任何一项回来都等于"两道边"复辟）；
6. 公式块在 `is_editing` 两态都有 3px 左侧强调条；
7. 恢复面板（浮层）仍**有**阴影——扁平化不等于压平层级；
8. **源码级扫描**：`views/` 里除 6 个浮层文件外出现 `shadow=` 即失败（打印文件:行号）。

反向验证：把表格的阴影与自带边框加回去，第 5、8 条立刻失败。

**真机**（per-monitor DPI 感知，屏幕 DC BitBlt 抓窗）：亮色下代码块 / 表格 / 公式 /
引用并排，块与纸面之间只有一条细线，表格没有第二圈边框、没有阴影，表头色带贴着卡片
圆角；日志无 ERROR / CRITICAL。

### 2026-12-16 修复：代码块每次布局都抛 `TypeError`（行高上报少了一个参数）

```
TypeError: build_scroll.<locals>.on_line_size_change() missing 1 required positional argument: 'height'
  _block_frame.py:140  kwargs["on_size_change"] = lambda e: on_size_change(e.height)
```

**根因**：上一轮把 `wrap_block(on_size_change=…)` 的契约从 `(行号, 高度)` 收成 `(高度)`
（行号改为事件时刻现查），`LineView` 的普通/公式/前置元数据分支都换成了翻译器
`_size_cb`，**唯独代码块分支漏改**：它把两参数的稳定包装器原样传了下去。于是真机上
代码块每布局一次就报一次错——无头夹具里 `on_size_change` 从不触发（没有真实排版），
单元测试、全库回归、`ruff` 全绿，缺陷只出现在真机日志里。

**修法**：代码块分支传 `_size_cb`；同时把前置元数据里的**双层翻译**拆掉（它自己也包了
一层 `_li()`，而入参已经是单参）。现在整个仓库只有**一处**翻译：`LineView._size_cb`。

| 位置 | 改动 |
| --- | --- |
| `views/line_view.py` | 代码块分支 `on_line_size_change` → `_size_cb`；三个分支的文档说明统一写明「入参签名 `(height)`，行号由调用方现查」 |
| `views/_frontmatter.py` | 删掉内部重复的 `_li()` 包装，直接透传（否则单参函数会被按双参调用） |
| `tests/test_line_size_report.py` | **新增** 23 条：11 种块类型 × 浏览/激活两态，**手动触发** `on_size_change`，断言上报的是 `(当前行号, 高度)`、每个行控件恰好挂 1 处、且上方插入一行后行号立刻 +1；另 1 条 AST 守护「`wrap_block(on_size_change=…)` 只接受已翻译的单参形态」 |

**为什么这次能挡住**：不依赖夹具自己的调度，直接按真机的调用形态
`handler(SimpleNamespace(height=…))` 打进去。反向验证过——把 bug 放回去，这两条用例立刻红。

**真机验收**（同机 A/B，首屏即含代码块 + 公式块，跑 30s）：

| | `on_size_change` 报错次数 |
| --- | --- |
| 带 bug | **2** |
| 修复后 | **0**（且日志无任何 ERROR/CRITICAL） |

```
python -m pytest tests/test_line_size_report.py -q      # 23 passed
```

### 2026-12-16 性能：回车换行（Enter）第二步 —— 行控件按「身份」重建为零

诉求原文：「极致优化回车换行功能，保证极速响应。」（承接同日上一轮的 ≈154ms → ≈115ms）

上一轮末尾写明剩下的 ≈100ms 全花在 **flet 对行列表的差分**上，根因是行视图的 props
里带着**行号**。本轮把它拔掉，两个口径同时量（同机、同无头夹具、8 次中位）：

| 场景 | 改前 | 改后 | 关键工程量（与机器无关） |
| --- | --- | --- | --- |
| 光标在窗口前部（160 行窗口，1600 行文档） | ≈115ms | **≈19ms** | 重建行 **138 → 1**；下行补丁 **≈700 → 6 条** |
| 光标在文档中部（窗口已外扩到 963 行） | **≈947ms** | **≈66ms** | 同上（行数越多，旧写法越塌方：每行都要重建 + 逐 prop 比对） |

行数越多差距越大——这正是"把行号当身份"的病根：插入一行，插入点**下方每一行**的行号都变了。

> 夹具的数字里含两笔真机不在交互路径上的钱：夹具每轮遍历整棵控件树（≈4ms/轮）、
> 字数统计防抖（`await asyncio.sleep(0.3)`，真机按键 300ms 后才跑）。真机同步段
> （文档变更 + 状态 setter + 入队）实测 **0.5ms**；探针 `tools/perf_probe.py` 的
> 「回车」列已把这两笔异步等待隔离掉，并注明口径。

#### 三件事，一句话各一条

| 概念 | 做法 | 文件 |
| --- | --- | --- |
| **身份** | `Line.uid`：进程内唯一、永不复用、不参与 `==`。行控件 key 与 `@ui.memo` 的判据都用它，**不用行号** | `models/document.py`、`views/_block_frame.py::line_key` |
| **位置** | 行号一律在**事件时刻**现查：`LineIndex.of(line)`（快路径 O(1)，结构变了重建一次表，查不到就扫一遍兜底） | `utils/line_index.py` |
| **复用** | props 与上一版逐项相等 → 复用同一个组件对象，flet 的差分在原对象上直接短路（不发补丁、不迁移状态、不重跑组件体） | `views/_row_cache.py` |

#### 改动

| 位置 | 改动 |
| --- | --- |
| `models/document.py` | `Line.uid`（`compare=False` / `repr=False`）；`new_line()` 同步发放 |
| `utils/line_index.py` | **新增** `LineIndex`：`reset(lines)` O(1) + `of(line)` O(1)。失效判据是**自校验**（`lines[i] is line`），不要求 30 多个编辑操作各自 `invalidate()`——那种约定一定会漏一处，而漏一处就是"点了跳错行" |
| `views/_row_cache.py` | **新增** `RowCache`：判据是**整个 kwargs 字典**（语义与 `@ui.memo` 一致），所以以后新增 prop 无需登记指纹；`keep()` 淘汰滚出窗口/已删除的行，规模恒等于窗口行数 |
| `views/line_view.py` / `rendered_line.py` / `code_block.py` / `_frontmatter.py` / `line_view._render_math_block` | `line_idx` 参数 → `line_index`；所有 `(li, …)` 回调改成事件时刻 `_li()`；行内控件 key（光标框 / 代码编辑框 / 公式框）用 `line.uid` |
| `views/cursor_layer.py` | 光标 TextField 的 key 由 `cursor-field-li-{行号}` 改为 `cursor-field-line-{行身份}`：上行插入一行不再重建光标框（重建＝丢 IME 组合态） |
| `views/_block_frame.py` | 新增 `line_key()` / `is_line_key()`（行身份键的唯一出处）；`on_size_change` 只回传**高度**，行号由调用方现查 |
| `views/editor/_render.py` | key 用 `line_key(line)`；`toc_entries` 只给 `[toc]` 行（它是按行号列的清单，塞给每一行等于每次分行让整屏 memo 失效）；表格 key 改用首行身份，上方插入一行不再重挂载表格 |
| `views/editor/__init__.py` / `_context.py` / `_cursor.py` | 装配 `line_index` / `line_rows`；输入会话增加 `"line"` 字段，控件侧按**行身份**判断会话归属 |
| `tests/test_line_identity.py` | **新增** 11 条：行号跟随插入/删除/整表替换/换位；`RowCache` 复用与淘汰；回车只新增 1 行且下方行对象不变（≤2 行重建）；补丁 ≤20 条、新增控件 ≤3 个；`toc_entries` 只到目录行；行 key = 行身份；**插入一行后点下方行命中的仍是它自己**；**就地改写（勾选任务框）仍刷新行控件** |
| `tests/test_line_view_render.py` / `test_line_render_branches.py` / `test_code_block_native.py` / `test_plain_diff.py` / `test_plain_text_docs.py` | 适配新口径：行容器 key 由 `line-0` 改为 `line-{行身份}`（统一走 `_block_frame.is_line_key`），内部渲染函数的位置参数改 `line_index` |

#### 不变式（`tests/test_line_identity.py` 逐条钉住）

1. **行控件的身份是行对象**：插入/删除一行，只多/少一个控件 key，其余 key 不变。
2. **没变的行不付出代价**：props 全等即复用同一个组件对象（补丁数是个位数）。
3. **复用不等于用旧值**：任何回调里的行号都在事件时刻现查——插入一行后点下方行，
   命中的仍是它自己（这是"行号不进 prop"唯一新增的风险面，单独一条用例守着）。

#### 验收

```
python -m pytest tests/test_line_identity.py tests/test_enter_perf.py tests/test_outline_active.py -q
python -m pytest tests -q            # 全库：1787 passed / 7 项既有环境性失败
python tools/perf_probe.py 300 1600  # 「回车」列（本轮新增）：同机趋势与前后对比
```

**改前对照**（同机、同无头夹具、8 次中位）：光标在窗口前部 115ms → 19ms；
光标在文档中部（963 行窗口）**947ms → 66ms**。与机器无关的三笔：重建行 138 → 1、
下行补丁 ≈700 → 6 条、行高测量 1600 → 2 次。

### 2026-12-16 性能：回车换行（Enter）去掉两处「随文档规模增长」的浪费

诉求原文：「极致优化回车换行功能，保证极速响应。」

先量再改。进程内无头（真 App 组件树 + 真 `on_submit`，1600 行文档，同期对照「字符输入」），
一次 Enter 从 **≈154ms 降到 ≈115ms**（字符输入 ≈8ms，两者都不含客户端绘制）：

| 阶段 | 改前 | 改后 | 说明 |
| --- | --- | --- | --- |
| 大纲列重渲染 | **45ms** | **≈1ms** | 插入一行会让后面所有标题的行号整体挪位 → 条目的缓存签名（含行号）变化 → 侧栏 334 行控件整批重建 |
| 行偏移前缀和重建 | 3–10ms | 1–2ms | 行数变化使前缀和失效重建，重建对 1600 行逐行估高（含文本测量） |
| 其余（编辑器行视图 diff / 侧栏 / 状态栏） | ≈100ms | ≈100ms | flet 对 160 行列表的差分 + 行控件重渲染，本轮不动（见下「剩余成本」） |

#### 改动

| 位置 | 改动 |
| --- | --- |
| `utils/toc.py` | 新增**行对象**口径 `compute_toc_nodes` / `toc_heading_signature`（签名**不含行号**）/ `line_indices`（行对象→当前行号）/ `active_node_index`。行号口径 `compute_toc` / `active_entry_index` 原样保留，供文档内 `[toc]` 卡片与编辑器使用 |
| `views/toc.py` / `views/outline_panel.py` | 大纲条目改存**行对象**而不是行号：缓存签名只含（级别, 原文），行控件 key 用行对象身份。于是「插入/删除一行」不再让整列重建；点击时用行对象现查行号再跳转（O(n) 查表，人眼不可察），行号漂移也不会跳错行 |
| `views/editor/_scroll.py` | 行高估算加**按行对象身份**的 memo（指纹含 raw / 块类型 / 级别 / 换行宽度 / 字号 / 行高）：前缀和重建从「逐行测量」降为「逐行查表」。插入一行时只测新行附近（实测一次 Enter 2 次测量，改前 ≈1600 次） |
| `tests/test_enter_perf.py` | **新增** 2 条护栏：①一次 Enter 的行高测量次数 ≤5（工程量计数，与机器快慢无关）；②一次分行只刷新编辑器，不大动大纲列 |
| `tests/test_outline_active.py` | **新增** 2 条：插入一行后大纲行控件整批复用；插入行后点大纲条目仍跳到**标题当前所在**行（防行号漂移）。行索引改按标题文本（key 已不含行号） |
| `tests/test_outline_color.py` | 行采集改为按渲染顺序（key 不含行号） |

#### 不变式（任一被改坏，上面两个测试文件立刻红）

1. **大纲条目身份与行号解耦**：插入/删除行不重建大纲行；点击跳转的行号在动作时刻现查。
2. **行高估算不随文档规模重算**：一次分行只测量新行附近（≤5 次文本测量）。
3. **分行只动编辑器**：侧栏 / 大纲列不因「行号挪位」而重建（大纲只随标题集合或当前章节变化）。

#### 剩余成本（明确记录，不在本轮糊过去）

一次 Enter 仍有 ≈100ms，全部花在 **flet 对编辑器行列表的差分与行控件重渲染**上：
行视图 `LineView` 的 props 里带着**行号** `line_idx`，插入一行后它下面所有行的
「行号 + 行对象」都变了 → `@ft.memo` 全部失效，139 行重建 + 逐个 props 比对。

要把它也消掉，需要把「行控件」改成**按行身份 memo**：props 不带行号，所有回调
（点击定位、代码块编辑、图片菜单、行高上报…）在**事件时刻**由行对象解析行号。
收益 ≈100ms → ≈20-30ms（Enter/删除行/粘贴多行都受益），代价是触及
`line_view.py` / `rendered_line.py` / `code_block.py` 的全部交互回调，需要在真机上
逐项验收点击、拖选、代码块进出。本轮未做，留作单独一轮。

#### 验收

```
python -m pytest tests/test_enter_perf.py tests/test_outline_active.py tests/test_outline_color.py tests/test_large_doc_open.py -q
```

**改前对照**（同机、同探针、16 次中位数）：`python tools/perf_probe.py` 之外，Enter 专用
探针的结论是 154ms → 115ms；组件级明细（大纲列 45ms → 1ms）与「测量次数 1600 → 2」
两条都可复算，不依赖墙钟。

### 2026-12-16 视觉：大纲六级字号阶梯（层级 = 缩进 + 字号 + 字重，三者同向）

诉求原文：「大纲中不同级别的文字采用粗细、大小区分。保持整体美观、科学、清晰、大气」。

上一轮把侧栏大纲的级别颜色去掉后，六级标题只剩「缩进 + 字重」两个信号，H2/H3、H4/H5 的
字重本就同档（`_OUTLINE_HEADING_WEIGHTS` 900 档只有四级，降到 400 只够分四档）。补一条
**字号阶梯**，让六级各有一眼可辨的落点，同时保持「不需记映射表」的性质。

#### 口径

| 级别 | 字号 | 字重 | 缩进 |
| --- | --- | --- | --- |
| H1 | 13.5 | W_700 | 0 |
| H2 | 13.0 | W_600 | 14 |
| H3 | 12.5 | W_600 | 28 |
| H4 | 12.0 | W_500 | 42 |
| H5 | 11.5 | W_500 | 56 |
| H6 | 11.0 | W_400 | 70 |

- **等差 -0.5px**（六级共 2.5px 跨度）：12px 档下这是「看得见、但不夸张」的步长；照搬编辑区
  那套 30→15（等比缩到 12px 后 H6 只剩 7px）读不动。
- **下限 11px**：正文色中文在 1.5 倍缩放下约 16.5 物理像素，再小就开始糊。
- **三者同向**：越高越靠左、越大、越粗——三条信号永远指向同一个方向，不会出现「更高级却更小」。
- **行高仍定长 28px**（`item_extent` 依赖它，跟随滚动的偏移口径不变）：行内可用高 = 28 - 4×2 = 20px；
  最高档 13.5px 的文本行高 = (hhea ascender 1060 - descender -340)/upem 1000 × 13.5 = **18.9px**
  （随包阿里巴巴普惠体实测，Regular/Bold 同一组纵向度量），剩 1.1px → 不裁切、不溢出；
  最低档 11px 为 15.4px。

#### 改动

| 位置 | 改动 |
| --- | --- |
| `styles.py` | 新增 `_OUTLINE_HEADING_SIZES`（13.5→11）+ `outline_heading_size(level)`（越界回退 11）；`_OUTLINE_HEADING_WEIGHTS` 注释补上与字号的配合关系 |
| `views/toc.py` | 行文字 `size=outline_heading_size(level)`（原为常量 12）；模块 docstring 的层级口径改为「缩进 + 字号 + 字重」 |
| `tests/test_outline_color.py` | +7 条：字号阶梯逐级 -0.5、字号与字重**同向不矛盾**、最小档 ≥11、helper 越界回退 |

#### 验收

```
python -m pytest tests/test_outline_color.py tests/test_outline_active.py tests/test_topbar_height.py -q
```

不变式：字号、字重、缩进三者的**级别顺序完全一致**（`test_outline_size_and_weight_never_disagree`）；
字号全程等差 0.5、下限 11（可读性护栏）；行高常量不变（跟随滚动的偏移口径不变）。

### 2026-12-16 交互：大纲跟随光标（当前章节高亮 + 滚出视口才带回）

诉求原文：「优化大纲显示效果，光标在哪个段落，对应大纲内容文字就会同步高亮。要求采用
最佳实践，遵循软件交互直觉，实现简洁、易理解、高性能的声明式程序。面向用户（效果与文案
密度）、开发者（可读可测）、AI智能体（可查可复算）三者的体验进行优化，不破坏现有的功能。
界面美观、大气、科学、清晰，操作自然。」

大纲原先只表达「文档里有哪些标题」，不表达「我现在在哪一节」——长文档里侧栏与正文各走
各的，导航栏就失去了意义。本轮把它变成一根跟随光标的指针：光标落在哪个段落，该段落**所属
章节**那一条就高亮；它滚出视口时再把它带回来。

#### 口径（三处共用同一份回答，可复算）

| 概念 | 定义 | 实现 |
| --- | --- | --- |
| 当前章节 | 光标行之前（含）最近的一条标题；首条标题之前的导语**不属于**任何章节 | `utils.toc.active_entry_index(toc, cursor_line)`，`bisect_right(key=行号) - 1`，O(log n) |
| 高亮皮肤 | 文字转主题色 `c.link` + 12% 主题色底（与文件树「当前文件」同一套 `_list_item` active） | `views/toc.py::OutlineRow` |
| 层级 | 缩进 `(level-1)×14px` + 字重 `styles.outline_heading_weight`（编辑区字重降一档） | 同上（**不再**用级别色） |
| 跟随滚动 | 完全滚出视口才动：上方 → 贴顶，下方 → 贴底，两端各留 2px；行高定长 28px 故纯算术 | `views/toc.py::reveal_offset` |

#### 改动

| 位置 | 改动 |
| --- | --- |
| `utils/toc.py` | 新增纯函数 `active_entry_index`：光标行 → 章节下标（二分；首条标题前返回 None） |
| `views/toc.py` | 行改为 `@ui.memo` 组件 `OutlineRow`（props 全是数据 + 主题失效 prop）；级别色条与按级别取色**删除**，层级改由缩进 + 字重表达；当前章节高亮（主题色文字 + 12% 主题色底 = 文件树的「当前项」皮肤）；`ListView.item_extent=28` 定长行 + 新增纯函数 `reveal_offset` |
| `views/outline_panel.py` | 新增 `OutlineFocus`（`@ui.observable`，只装一个 `line`）；面板作为它唯一订阅者算出 `active_index`，并用 `use_effect([active, viewport_seq])` 做滚动跟随（视口/偏移写 ref，不进 state） |
| `app/__init__.py` / `_context.py` / `_render.py` | 光标上报（已有的 `push_cursor_to_status`）顺带写 `OutlineFocus.line`，经 `ctx.outline_focus` 传给 `OutlinePanel`。**不新增第二条上报通路**，大纲与状态栏永远同源同频 |
| `views/_widgets.py` | `_list_item` 增加 `height` 参数 + 内容垂直居中（定长行才可用 `item_extent` 精确算滚动范围） |
| `views/editor/__init__.py` | 光标上报 effect 的依赖补上 `on_cursor_move`：它的身份只在「焦点切进/切出该视口」时变化，此刻必须重发一次光标，否则焦点切过去、光标还没动之前，状态栏与大纲会停在**另一个视口（另一份文档）**的行号上 |
| `tests/test_outline_active.py` | **新增** 21 条：章节定位（含与线性扫描逐点对照）/ 只有旧新两行重建 / 同章节零重建 / 滚动跟随几何 / 真 App 端到端（点条目 → 编辑器跳 → 高亮跟） |
| `tests/test_outline_color.py` | **改写**为「侧栏不用级别色」契约：条目统一正文色 + 高亮是唯一发色 + 缩进编码层级 + 字重仍逐级对应；`[toc]` 卡片保持级别着色且与正文同源 |
| `tests/test_topbar_height.py` | 构造 `OutlinePanel` 时补传 `focus` |

#### 性能（进程内无头，334 标题，同机）

| 场景 | 改前 | 改后 |
| --- | --- | --- |
| 光标在同一章节内移动（逐字输入路径） | 大纲不跟随（状态栏之外的 UI 无感知） | **0 行重建**（面板体重渲染 ≈1.1ms，行控件同一个对象） |
| 跨章节（每次换节） | — | **≈8.1ms**（333 行 memo 命中，仅旧/新两行真正重画） |
| 无关 App 重渲染（开合侧边栏 / 状态消息） | 74ms（334 行整批构造，2026-12-14 已修） | 仍走整批 `use_memo`，行对象复用（`tests/test_render_memo.py` 守护） |
| 光标上报次数 | 每次光标变化 1 次（现有状态栏通路） | **不变**：大纲复用同一次上报，未增加任何回调或 effect |

#### 验收

```
python -m pytest tests/test_outline_active.py tests/test_outline_color.py tests/test_topbar_height.py tests/test_render_memo.py -q
```

不变式（任一被改坏，上列测试立刻红）：

1. **章节口径唯一**：`active_entry_index` 的二分实现必须与「线性扫描」定义式在全行号上逐点
   一致；首条标题之前回答 None（不硬指第一条）。
2. **重渲染范围 = 旧/新两行**：同章节内移动一行都不重建；跨章节只重建 `toc-旧` 与 `toc-新`。
3. **跟随滚动只救场**：条目还露在视口里就不动（避免贴边反复微跳）。
4. **一条通路**：大纲高亮只由光标上报驱动，不解析点击、不自己数行，故与状态栏行列永远一致。


### 2026-12-14 性能：响应速度与资源占用（固定成本 memo / 长任务出事件循环 / 事件驱动文件监测）

诉求原文：「极致优化程序响应速度与低资源占用，保证操作零延迟、毫秒级响应、稳定流畅运行。
合理配置后台线程，避免阻塞UI主线程。要求采用最佳实践，遵循软件交互直觉，实现简洁、易理解、
高性能的声明式程序。面向用户（效果与文案密度）、开发者（可读可测）、AI智能体（可查可复算）
三者的体验进行优化，不破坏现有的功能。」

先用进程内无头探针量，再改——四处真实成本，量级都足以被用户感知：

| 位置 | 实测 | 根因 |
| --- | --- | --- |
| 全局菜单 `build_global_menu` | 12–34ms / 次 App 重渲染 | ~150 个菜单控件挂在 App 渲染体里直接构造，props 全是每次新建的闭包，无法 memo |
| 大纲行 `render_outline_panel` | 74ms（334 个标题） | 无关的 App 重渲染（开侧边栏 / 状态消息）也整批重建行控件 |
| 保存 / 导出 / 字数统计 | 20k 行字数 52ms、60k 行 158ms；导出 spawn pandoc | 写在 `async def` 里但仍是同步调用，事件循环（= 主线程）被占住 |
| 文件树监测 | 每 2s 全树重扫（2000 文件 2–4ms） | 固定间隔轮询，空闲也持续占 CPU/IO，变化最坏 2s 才被发现 |

#### 改动

| 位置 | 改动 |
| --- | --- |
| `views/global_menu.py` | 新增 `@ui.memo` 组件 `GlobalMenu`：props 只有「主题 / 最近文件 / git 就绪 / 当前文件」；全部回调经 `ctx.host_ref` **点击瞬间**读取最新装配槽。`build_global_menu` 退化为 4 行适配器 |
| `app/_context.py` / `app/__init__.py` | 新增 `host_ref`（最新 AppContext 访问器），App 每次渲染同步写入 |
| `views/outline_panel.py` | 大纲行整批 `use_memo([_toc_sig, theme_mode])`；行点击经 `jump_ref` 取最新 `on_jump_to_line`（缓存控件不冻结闭包） |
| `app/__init__.py` | 字数统计 `_compute_counts` 改 `await asyncio.to_thread(...)`，await 后重做「文档身份仍是焦点侧」校验 |
| `app/_file_io_ops.py` | 新增 `_persist_document`（覆盖前备份 + 原子写入，**只在后台线程调用**）；`save_doc` / `save_as_doc` / 对比标签保存 / 导出（含 pandoc）全部改 `to_thread` |
| `app/_backup_controller.py` | 定时全量备份（所有标签 serialize + 写盘）改 `await asyncio.to_thread(...)`，`timed(inflight=False)` |
| `views/editor/_image.py` | 粘贴图片的文件复制 / 位图落盘改 `to_thread`（大图不再让粘贴停一拍） |
| `services/file_tree.py` | 新增 `watch_fs_changes`：watchdog 原生通知 + 0.3s 事件合并 + 只认树结构变化；60s 自愈重算；缺失 / 监视失败自动回退 `poll_fs_changes`；忽略目录规则收敛为 `is_ignored_name` 一份来源 |
| `views/sidebar.py` | 文件树监测改用 `watch_fs_changes`（空载零扫描，外部变化毫秒级上报） |
| `views/editor/_scroll.py` | 行高估算热路径的函数内 import 提到模块级（O(行数) 路径上的模块查找） |
| `tests/test_render_memo.py` | **新增** 7 条：菜单/大纲行跨无关重渲染复用、切主题必须失效、缓存控件点击取最新回调、菜单端到端写设置 |
| `tests/test_nonblocking_io.py` | **新增** 6 条：保存/另存/导出/字数统计必须在非主线程执行（记录执行线程断言） |
| `tests/test_fs_watch.py` | **新增** 6 条：事件驱动建删上报、内容修改不触发、隐藏/node_modules 不触发、watchdog 缺失回退轮询、侧边栏装配必须走事件驱动、自愈间隔不得退化成秒级轮询 |
| `README.md` / `AGENT.md` | 新增「响应速度与资源占用（性能预算）」章节 + 第 8 节「性能预算与复算」：三条不变量、实测表、复算命令、新增红线 |

#### 实测（进程内无头，同机交替跑旧/新代码各 3 轮取最小，ms）

| 场景 | 改前 0 行 | 改后 0 行 | 改前 300 行 | 改后 300 行 | 改前 3000 行 | 改后 3000 行 |
| --- | --- | --- | --- | --- | --- | --- |
| 首帧（渲染 + effect + 重渲染） | 91.8 | **85.9** | 226.9 | **216.9** | 461.4 | **389.8** |
| 开合侧边栏 | 17.0 | **8.0** | 27.7 | **14.2** | 68.8 | **20.0** |
| 切主题（全部行换色） | 17.6 | 17.7 | 85.7 | 84.8 | 136.0 | 139.1 |

- 3000 行首帧的降幅来自挂载后的第二次渲染：菜单 / 大纲行此前会被整棵重建。
- 切主题必须重建全部行与色阶，差值在测量噪声内——本轮**没有**声称优化它。
- 单次编辑（3k 行文档中间行追加字符 → 重解析 + 重渲染）**0.5ms**：`LineView` memo 生效，App 不重渲染。
- 切主题本身必须重建所有行与色阶，故只随文档规模线性变化（不在本轮范围）。
- 静态审计 `runtime_audit.py` 的 `async_sync_io` 列表 **4 → 0**；无界缓存 0。

#### 验收

复算入口：`python tools/perf_probe.py 0 300 3000`（同机前后对比）+ 三个护栏测试文件。

- 新增护栏 20 条全绿（`test_render_memo` 7 / `test_nonblocking_io` 6 / `test_fs_watch` +6 / `test_runtime_health` +1）；用旧提交（`git worktree` 于 `958e5c3`）实测变异：`test_render_memo` 4 条红、
  `test_nonblocking_io` 6 条红，证明护栏不是恒真断言。
- 全量 `python -m pytest tests/ -q`：**基线即失败**的用例仍在基线 worktree 复核过、与本轮无关：
  `test_code_block_native` ×3、`test_plain_text_docs` ×1、`test_git_*` 临时目录 ×2；
  `tests/test_backup.py::TestWriteTextAtomic` ×7 只在受限环境（`%TEMP%` 不可写）出现 `PermissionError`；
  `tests/test_shortcut.py::test_cache_invalidates_on_content_change` 是 Windows 目录元数据缓存导致的
  **偶发**（基线 1/5 复现），单跑该文件通常全绿。


### 2026-12-13 重构：彻底去除 Pillow，改用原生图片头部解析

诉求原文：「彻底去除Pillow模块的依赖，使用原生进行图片尺寸获取等功能。要求采用最佳实践，遵循软件交互直觉，实现简洁、易理解、高性能的声明式程序。面向用户（效果与文案密度）、开发者（可读可测）、AI智能体（可查可复算）三者的体验进行优化，不破坏现有的功能。」

改之前，Pillow 只干两件事，却把一个带 C 扩展的图像库拖进了运行时：① `text_layout._read_image_size`
读图片宽高（本地 / URL），② 粘贴截图时把剪贴板位图「标准化」成 PNG 落盘。②尤其没道理——
为了换个文件格式，先解码整帧再重编码，截图因此变大、掉画质，还多一次全帧 IO。

新增 `src/cs_text_editor/utils/image_size.py`（**仅标准库**）：尺寸就写在文件开头的定长字段里，
读几十个字节即可，不需要图像库。

| 能力 | 做法 |
| --- | --- |
| 格式识别 | 魔数：PNG / JPEG / GIF / BMP / WebP，外加 Windows 剪贴板的无文件头 DIB（按头部尺寸 + 字段合理性判定，避免把任意二进制误判成图片） |
| 宽高读取 | PNG 的 IHDR、GIF 逻辑屏幕描述符、JPEG 首个 SOFn、BMP/DIB 头（负高度取绝对值）、WebP 的 VP8X / VP8L / VP8 |
| 读取入口 | 本地文件与 URL 都**只读前 64KB 头部**；只有头部超大（JPEG 的 SOF 被大 EXIF/ICC 顶出窗口）才整读兜底 |
| 粘贴落盘 | **不解码、不重编码**：原字节原格式落盘，扩展名随格式（`.png` / `.jpg` / `.gif` / `.webp` / `.bmp`）；DIB 补 14 字节 BITMAPFILEHEADER 存成 `.bmp` |
| 认不出的格式 | 一律返回 None（与 Pillow「打不开」一致），渲染层照旧走 `ft.Image` 自适应尺寸 |

| 位置 | 改动 |
| --- | --- |
| `pyproject.toml` / `uv.lock` | 删掉 `pillow>=12.3.0`（锁文件同步移除），运行时依赖只剩 cs-ui / mistune / watchdog |
| `utils/image_size.py` | **新增**：格式识别 / 尺寸解析 / 读取入口 / 剪贴板落盘 |
| `utils/text_layout.py` | `_read_image_size` 改为委托原生解析；`image_fit_size` 的缩放与按 src 缓存逻辑、对外接口**全部不变** |
| `views/editor/_image.py` | 粘贴位图从「PIL 解码 → 重编码 PNG」改为「原生识别 → 原样落盘」；无效数据仍返回 True 不回退文本粘贴（避免二进制当文本插入） |
| `tests/test_image_size.py` / `tests/_image_bytes.py` | **新增** 43 条解析器测试 + 纯标准库图片字节构造器（测试不再需要 Pillow） |
| `tests/test_text_layout.py` / `tests/test_image_paste.py` | 去掉 Pillow 导入与 skip 分支；新增「JPEG 原样落盘」「DIB 补文件头」两条粘贴用例 |
| `README.md` / `AGENT.md` / `docs/cmsite/` | 依赖表、安装命令、模块树、技术栈、红线条目同步；新增红线：禁止重新引入图像/字体第三方库、禁止改动尺寸口径 |

#### 行为变化（都是往「更少意外」的方向）

- 粘贴截图**不再统一转 PNG**：JPEG 截图存 `.jpg`、GIF 存 `.gif`……字节与画质原样保留，文件名后缀与实际格式一致。
- TIFF / ICO 不再量出尺寸：Skia 本来就渲染不了它们，以前量出宽高只是给一张渲染不出来的图占位，
  现在返回 None，与「量不出来」一致。
- 尺寸口径不变：取图像自身像素宽高，不套 EXIF 旋转方向（与 Pillow 相同）。

#### 性能与一致性（实测）

- **与 Pillow 对拍**：用 Pillow 现场生成真实图片（PNG / JPEG / GIF / BMP / WebP / TIFF × 8 种尺寸 × 多种色彩模式）
  加仓库内样例图，共 423 张——其中 PNG / JPEG / GIF / BMP / WebP 与 `Image.open().size` **全部一致**；
  仅 TIFF 与 `.ico` 返回 None，这两种是有意不支持（Skia 渲染不了）。
- **头部解析快约 700 倍**：同一张 4K PNG，原生 0.0005ms/次，Pillow `Image.open().size` 0.38ms/次；
  远程大图也不再整张下载（只读 64KB 头部）。
- **截断安全**：对每种格式从 0 字节起逐字节截断，原生解析均不抛异常（下载到一半的图片不会让界面报错）。

#### 验收

- `tests/test_image_size.py` 43 条全绿；图片相关（`test_image_paste` / `test_image_ops` / `test_text_layout` /
  `test_runtime_health`）129 条全绿。
- 全量 1970 条：4 条失败（`test_code_block_native` ×3、`test_plain_text_docs` ×1）在 HEAD 基线上**同样失败**，
  与本次改动无关；另 2 条 git 用例的失败是测试临时目录落在仓库内导致 git 根探测命中，改用系统临时目录后全绿。

### 2026-12-13 重构：彻底去除 uharfbuzz，改用原生 OpenType 整形测量

诉求原文：「彻底去除uharfbuzz模块的依赖，使用原生进行文本整形测量。要求采用最佳实践，遵循软件交互直觉，实现简洁、易理解、高性能的声明式程序。面向用户（效果与文案密度）、开发者（可读可测）、AI智能体（可查可复算）三者的体验进行优化，不破坏现有的功能。」

改之前，测量端把 uharfbuzz 当运行时依赖：它是 C 扩展，装不上就整条测量链失效，而且它比渲染层（Skia 走
FreeType + HarfBuzz）多一层版本差——升级一次，advance 可能差半个像素，光标与文字分家。真正需要的其实
只有「把字形算出来」这一件事，而字形数据全在字体文件里。

新增 `src/cs_text_editor/utils/font_shaper.py`（约 1400 行，**仅标准库**）：按字体文件自己算字形，
覆盖所有**会改变 advance** 的来源。

| 解析的表 | 作用 |
| --- | --- |
| `cmap`（format 4 / 12） | 码点 → 字形号，含 BMP 外 |
| `hmtx` / `hhea` | 每个字形的 advance（设计单位） |
| `GDEF` | 字形类别，只取组合符号（IgnoreMarks 过滤用） |
| `GSUB` | `ccmp` / `locl` / `liga` / `calt` / `clig` / `rlig`（单字替换 / 连字 / 链式上下文 / 扩展表） |
| `GPOS` | `kern`（单字调整 / PairPos 格式 1、2 / 扩展表） |

`mark` / `mkmk` / `curs` 只挪墨迹不动 advance，本项目字体也没默认启用 `dist` / `palt`，所以不解析；
未实现的查找表类型逐条记在 `OpenTypeFont.unsupported` 里，`describe()` 一次给出「这份字体量得准不准」，
开发者与 AI 智能体都能查。

| 位置 | 改动 |
| --- | --- |
| `pyproject.toml` / `uv.lock` | 删掉 `uharfbuzz>=0.40.0`（锁文件同步移除），运行时依赖只剩 cs-ui / mistune / pillow / watchdog |
| `utils/font_shaper.py` | **新增**：解析 + 整形 + 能力自述，按路径缓存（解析一次约 12ms/字体） |
| `utils/text_layout.py` | `_hb_shape_width` → `_shape_width`；CJK 覆盖探测从 HarfBuzz `get_nominal_glyph` 换成 `cmap` 查表；letter_spacing=0.25/字形补偿、CJK 回退 1em/字、对外接口与缓存策略**全部不变** |
| `tests/test_font_shaper.py` | **新增** 22 条：表解析、liga / calt / kern、零宽字符、cluster、缓存上界、快速路径一致性 |
| `README.md` / `AGENT.md` / `docs/cmsite/` | 依赖表、技术栈、架构图、禁令条目同步改成「原生 OpenType 整形」 |

#### 性能与一致性（实测，非估算）

- **与 uharfbuzz 逐位对拍**：480 条语料（拉丁 / 中文 / 混排 / 代码 / 路径，共 19,080 个光标偏移点），
  宽度差 **0.0**，偏移最大差 5.7e-13 px（纯浮点噪声）。
- **未命中缓存的整形**（18.2 万字符）：原生 166ms vs uharfbuzz 21ms。纯 Python 跑不过 C 扩展，这 8 倍
  由三层缓存兜住：整形结果按文本记忆化、宽度/偏移 LRU（4096 条）、单字符宽度表；480 条语料命中缓存后
  整体 0.1ms。字体解析是一次性的 12ms/字体。
- **触发集快速路径**：预计算「能触发任何规则的字形」集合，文本里一个都没有时整段跳过 GSUB / GPOS
  （结果与完整流程逐字相同），纯中文段落实测快 1.67 倍；等宽族 157 个 calt 查找表同理受益。

#### 验收

- `tests/test_font_shaper.py` + `tests/test_text_layout.py` 共 56 条全绿。
- 全量 1925 条：4 条失败（`test_code_block_native` ×3、`test_plain_text_docs` ×1）在 HEAD 基线上**同样失败**，
  与本次改动无关；另 2 条 git 用例的失败是测试临时目录落在仓库内导致 git 根探测命中，改用系统临时目录后
  65 条全绿。

### 2026-12-13 重构：字体配置彻底交给 cs-ui（不再随项目自带字体文件）

诉求原文：「彻底去除项目内字体文件配置，采用 cs-ui 的字体的配置。要求目标简单、架构简单、设计简单、实现简单，采用最佳实践，遵循软件交互直觉，符合用户体验，界面美观、大气、科学、清晰。」

改之前，字体配置散在四处：`assets/fonts/*.otf`（随包）、`bootstrap.py` 的 `page.fonts`
字面量、`styles.py` / `text_layout.py` 各自写死的族名与文件路径、设置面板里一个**对排版
毫无作用**的「字体」下拉，导出的 HTML 里还有另一份字体栈。换一次字体要改五处，漏一处就是
“界面一半用新字体”的半张脸效果。

顺带发现一个真 bug：cs-ui 的字重钩子（weight ≥ 600 落到同族 Bold 字面）早就在生效，
但项目从没登记过 Bold 字面——所以标题、加粗一直在用系统回退字体渲染，和正文不是同一套字。

#### 单一来源：`ui.core.fonts`

| 位置 | 改动 |
|---|---|
| `assets/fonts/` | **删除**（字体随 cs-ui 包分发：普惠体 Regular/Bold + JetBrains Mono） |
| `bootstrap.py` | `page.fonts` 字面量 → `ui.apply_fonts(page)`（登记清单 + 字重钩子 + 返回正文字体族）；主题只跟着这个族名走；Web 端先 `ui.stage_fonts` |
| `styles.py` | `FONT_MAIN/MONO` = `ui.BODY_FAMILY` / `ui.monospace_family()`；新增 `FONT_BOLD` = 同族 Bold 字面 |
| `utils/text_layout.py` | `FONT_FILES` = `ui.font_sources()`（渲染侧登记哪几个文件，测量就量哪几个）；族名直接 import `styles`，不再写第二份 |
| `views/pixel_layout.py` | 新增 `_line_family`：标题行按 `block_weight` 用 Bold 字面测宽（渲染层已被钩子换族，测量不跟就会比实际窄 ~2%）；`strong` / 块级前缀同 |
| `services/export.py` | 导出 HTML 的字体栈改由 `ui.active_family()` + `ui.body_font_fallback()` / `ui.monospace_*` 拼 |
| `config/settings.py` / `views/settings_dialog.py` | 删掉 `font_family` 设置项与「字体」下拉（它从没接过渲染，是个无效开关） |
| `docs/` | 站点同样改调 `ui.apply_fonts`；Web 端启动前 `ui.stage_fonts` 铺字体 |

#### 等宽族换成 JetBrains Mono 后的测量口径

cs-ui 的等宽字体不含 CJK 字形，代码块里的中文由平台中文屏显字体出字形。测量端原来用
正文字体（普惠体，汉字 0.984em）去量回退片段，每个汉字少 0.256px，光标会随中文注释长度
左偏。改为：**回退片段按整字宽 1em 累加**（雅黑 / 苹方 / Noto CJK 的汉字 advance 实测都是
1.0em，全角与半角严格 2:1），与 Skia 的实际排版同口径。

行盒高度不受影响：cs-ui 的代码视图两层（高亮 `ft.Text` 与叠层编辑框）都给 `height`，
CJK 回退字形撑不高某一行，不会回到“光标逐行上飘”。

#### 验收

- 新增 `tests/test_font_source.py`（6 条架构守护）：源码禁止再出现 `assets/fonts` / `page.fonts =` / `.otf` / 具体字体文件名；`apply_fonts` 确实登记了 BODY+BOLD+MONO；字重 → 字面的映射正确；设置里没有字体项。
- `tests/test_text_layout.py` 改写字体可用性判定（改取 `ui.font_sources()`），等宽拉丁 0.5em → 0.6em，CJK 改为「1em/字」口径。
- 真机截图：正文字体一致、标题为真 Bold、代码块 5 行行高均匀（含 2 行中文注释）。
- 全量 `pytest -q`：1883 → 1889 passed（4 条原已失败的 code-block 头部 tooltip 用例不变）。

### 2026-11-01 修复：从代码块前/后拖动鼠标时选不上代码块

诉求原文：「优化对代码块的支持：鼠标从代码块前/后点击拖动选中代码块区域时当前无法选中代码块（需要可以正常选中）」。

两条成因，都靠真机探针（`.workbuddy/probe/app_code_sel_probe.py`）打点定位，
缺一条症状就复现：

1. **命中错位** —— 浏览态拖选不经过 `SelectionArea`，而是每行的
   `GestureDetector.on_pan_start/on_pan_update` → `on_hit_test_xy` →
   `LineLayoutCache.hit_test` 反算 (行号, raw 偏移)。而 `LineLayoutCache` 把围栏岛屿
   按**一行文本**占位：一个 216px 高的代码块在它眼里只有 ~26px。指针落在代码块中部，
   反算出来却是块下面好几行的段落，`outward_sel` 直接跳到下一个段落。
2. **不渲染选中态** —— 即使行号算对了，代码块岛屿（`views/code_block.py`）根本不接收
   选区信息，整块照旧无底色。

#### 改了什么

| 位置 | 改动 |
|---|---|
| `views/pixel_layout.py` | `LineLayoutCache` 接受 `fence_height(li) -> float \| None`：围栏块占位高度优先用实测值（`on_size_change` 上报），拿不到才退回单行估算 |
| `views/editor/_scroll.py` | 把 `_estimate_line_height` 接成 `fence_height`；围栏行高度变化时**额外作废** `LineLayoutCache`（该缓存只在行数变化时清空，而"改代码"不改行数） |
| `views/_editor_helpers.py` | `_build_highlight_map`：围栏行在选区范围内即整块 `(0, len(raw))`；新增纯函数 `range_hits_fence(lines, li_a, li_b)` |
| `parser/selection.py` | `extract_outward_text` 对围栏行取整块 raw（不按偏移裁切） |
| `views/editor/_outward.py` | `handle_outward_delete` / `handle_outward_cut` / `handle_outward_enter` 覆盖围栏块时直接让路 |
| `views/code_block.py` | `render_code_block(..., is_selected=…)` 逐行铺选区底色；选中时行号列让出自己的色带 |
| `views/line_view.py` | `is_selected=outward_range is not None`（围栏块只吃布尔值） |

#### 围栏块的选区语义是原子的

代码内部没有"第 N 个字符的 raw 偏移"这种东西（行号列、软折行、头部工具栏都不在 raw 里），
所以围栏块整块要么全选中要么全不选：

- 命中：块内任意 (x, y) 都折算到该行行首。不需要特判分支 —— 围栏行的占位是单视觉行、
  `offsets_x=[0.0]`，`hit_test_line_x_raw` 对任何 x 都落到唯一起点，行为天然如此
  （这条不变量由 `test_fence_hit_ignores_x` 守着，变异 n=113 把占位改成多视觉行即变红）。
- 复制：取整块 raw（含开闭围栏），`text.count("```") == 2`。按偏移切会得到空串或半截围栏，
  粘回去就是坏掉的 markdown。
- 删除 / 剪切 / 回车：一律让路。`_compute_delete_result` 只拼首尾行的 raw，把
  ```` ```python ```` 并进上一段会让文档直接坏掉。

#### 验收

- `tests/test_code_block_selection.py`（16 条）：真实高度使块内 y 命中本块 / 反证不给
  `fence_height` 时同一 y 落到别的行 / 块内 x 无关 / `build_scroll` 真的接上了
  `fence_height` / 映射整块 + 普通行仍字符级 / 复制含完整围栏（零长度端点也取整块）/
  `range_hits_fence` 正反向 / 渲染层每行铺底色且行号列让位 / 未选中时逐像素不变 /
  删除·剪切·回车三条让路的**接线**（从 `handle_*` 入口进，不只测纯函数）。
- 变异 n=112–122 **全部 KILLED**（新增 11 条）。
- 真机：段落→代码块（向下）`HILITE outward_sel=(0,26,2,0)`、`CODE_RENDER is_selected=True`，
  截图里段落尾部 + 4 行代码整宽淡蓝；段落下→代码块（向上）`outward_sel=(4,26,2,0)`，
  代码块 + 下方段落开头一起高亮。探针里"注入动作"与"截图"必须分两段、各自 sleep 后再拍，
  否则 `CODE_RENDER` 日志会晚于截图（第一版假证据就是这么来的）。
- 全量 `pytest -q`：1869 → 1873 passed。

### 2026-11-01 优化：非 Markdown 文档的「与已选项目进行比较」（对齐 VSCode 并排对比）

诉求原文：「参考VSCode的效果优化非Markdown文档的 与已选项目进行比较 功能（与常规编辑文档效果保持一致性，实现高亮等）」。

两处不一致，一处信息缺失：

1. **同一个文件两种长相** —— 对比标签把两侧内容一律 `parse_markdown`。`.py` 在编辑标签里是
   带语法高亮的代码块，在对比标签里 `# 注释` 变成一级标题、`- x` 变成列表，成了散文。
2. **编码 / 换行没跟过来** —— `read_text_auto` 只返回 `(正文, 换行)`，`Document.encoding`
   一直是默认 UTF-8。对比标签两侧也能编辑保存，这会静默把 GBK 的 `.py` 改写成 UTF-8，
   源码里的 `# -*- coding: gbk -*-` 当场失效。
3. **差异高亮看不见** —— 纯文本文档整篇只有**一个**文档行，而 diff 标记是按文档行索引挂的，
   于是整块代码被染成一种颜色（或者干脆没有颜色）。

#### 改了什么

| 位置 | 改动 |
|---|---|
| `services/document_loader.py` | 新增 `parse_document_text(path, text, eol, encoding)`：把「内存里的文本」按扩展名解析成文档（`.py/.txt` → 纯文本单代码块，`.md` → 行结构），`load_document` 改为复用它，两个入口不再可能给出不同形态 |
| `app/_diff_controller.py` | `compare_with_selected` 两侧改走 `parse_document_text`，并把读盘拿到的 `eol` / `encoding` 一起落进文档；新增 `_payload_for_compare` 统一「内存优先、磁盘兜底」的取材 |
| `views/diff_view.py` | 新增 `compute_changed_ranges`：行内**字符级**变更区间（只算改行），带 `_MAX_CHAR_DIFF_LINES`（4000）规模上限 |
| `views/editor/__init__.py` | 新增 `_plain_diff` 分流：纯文本文档的 marks/gaps 不再进块级，改投 `code_diff_marks/gaps/ranges`；新增 `diff_side` prop（0=左 1=右） |
| `views/code_block.py` | 逐逻辑行差异底色（左红右绿）+ 行号列左缘 3px 标记条 + 对侧缺失行的等高占位行（仅浏览态）+ 行内字符强调（只切 span 样式，不重排文本） |
| `views/line_view.py` / `editor/_render.py` / `editor/_context.py` / `editor/_contracts.py` / `app/_render.py` | 把 `code_diff_marks/gaps/ranges` 与 `diff_side` 透传到位；App 的 diff memo 扩展为 9 元组（多出 ranges），统计徽章语义不变 |

#### 为什么占位行只在浏览态插

编辑态会换成原生 `TextField`，它的文本是连续的、无法在中间留空行。插了占位行的话，
底色与字形就会错位（文本上移、色块留在原处）。因此进编辑时对齐暂停、退出编辑立即恢复，
与「大文件单层编辑失去高亮」是同一类取舍。

#### 验收

- `tests/test_plain_diff.py`（31 条）：解析分派 / 对比建出纯文本文档 / GBK 编码保留 /
  配色侧别语义 / 逐行底色 / 块级不染色 / 占位行与编辑态开关 / gutter 标记条 /
  字符强调 / 切片不吞字 / 规模上限 / 恢复草稿与编辑标签同形。
- 变异 n=99–111 **全部 KILLED**（含"对比继续 parse_markdown"、"不插占位行"、
  "切片少取一个字符"、"恢复时丢掉 original_path"等 13 条）；顺带修好失效的 n=26
  （片段因上一轮改动失配，一直是 SKIP）。
- 真机探针新增 `diff` 模式（`plain_doc_shot.py diff`）与像素判据 `diff_panes_ok`：
  代码块底色占比 60%（证明确实是代码块而非散文）、删除色 51896px / 新增色 153775px、
  两者横坐标中位数 1213 < 2719（左红右绿）、彩色种类 44（语法高亮仍在）；`rc=0`。
  既有 `verify` 回归 `rc=0`（gap=0px、colors py=37 / txt=2）。

#### 顺手补掉的同源缺口：恢复草稿

排查「还有哪些入口把文本变成 `Document`」时找到一个：`app/_backup_controller.py` 的
`open_backup_in_new_tab` 用 `parser.parse_markdown(body)` 恢复备份 —— 崩溃恢复回来的
`.py` 草稿又变回 Markdown 行结构（`# 注释` 成标题、失去高亮），与编辑标签里不是同一个东西。

备份文件是纯文本落盘的，类型信息在元数据的 `original_path` 里（`services/backup.py`
一直有写、只是读取侧被 `load_backup_content` 丢掉了）。因此新增
`services/recovery.load_backup_document`：取到 `original_path` 后交给
`parse_document_text`，与 Ctrl+O / 文件树 / 对比标签走同一个分派。未命名草稿没有
`original_path`，按 Markdown 兜底（与保存对话框的默认值一致）。恢复出的标签仍是
`file_path=None` 的未命名草稿，不会覆盖原文件。

顺带修掉恢复提示的行数读数：原先数正文行，纯文本文档「整篇一行」这点只在 `doc.lines`
上成立，改用序列化后的正文计数（与状态栏「按非空逻辑行数」的语义一致）。

### 2026-10-22 修复：源码视图顶部仍有一条缝（第五层留白 = 根 Column 的 spacing）

诉求原文：「非Markdown文档时，代码块顶部与整体框架间无边距（当前仍有边距）」。

上一轮把四层留白都归零了，代码区左右与下方确实贴边，**但顶部还剩 17 物理 px**（真机
2240×1260、DPR 1.75，即约 10 逻辑 px）。量出来的颜色是页面底色 `#FAFBFC`，说明它不是
代码块的内边距，而是代码块**上方**的某层留白 —— 与"四层归零"无关的第五个来源。

#### 真凶：零高度子项照样占一个间距槽

编辑区根 `ft.Column` 是 `[ToolArea, SelectionArea]`，而 flet 的 `Column` 默认
`spacing=10`，用于隔开工具栏与正文。工具栏隐藏时 `ToolArea` 只返回
`ft.Container(height=0)` —— 高度为 0，**但作为子项仍然占一个间距槽**，于是正文之上
照样画出 10px 的页面底色。单元测试里控件树"看起来"是对的（零高度容器确实在），
只有量像素才能看见这条缝。

#### 改了什么

| 位置 | 改动 |
|---|---|
| `views/editor/__init__.py` | 新增纯函数 `root_spacing(show_toolbar)`：工具栏可见 → 10（那档呼吸位是给工具栏与正文两个不同层分段的），隐藏 → **0**；根 Column 的 `spacing` 改为读它，不再依赖 flet 的默认值 |

Markdown 侧同样受益：`content_padding_top`（默认 24）此前实际渲染成 34，因为那 10px
默认间距一直叠加在上面；现在设置值就是所见值。

#### 验收

- `tests/test_plain_text_docs.py`（70 条）：新增 `test_root_spacing_follows_toolbar`
  与 `test_editor_tree_has_no_gap_above_first_block`（真实渲染断言根 Column 的 spacing）。
- 变异 n=97/98 **两条 KILLED**（无条件保留 spacing / 渲染树写死 spacing=10）。
- 真机探针新增**像素级**断言 `top_gap_px`：从代码区底色第一行往上数"连续多少行还是
  页面底色"，容差 1px。同一张旧图测得 17px、新图 0px —— 这条断言能真的把回归杀红
  （先用旧图校准过，不是"恰好通过"）。`verify` 全流程 rc=0：`gap=0px`、
  `colors py=37 / txt=2`。

### 2026-10-22 调整：源码视图去掉代码块头部行，改为铺满编辑区

诉求原文：「非Markdown文档时，代码块区域不显示头部行，参考VSCode的紧凑、周边与整体框架间无边距，遵循桌面端软件交互直觉，符合用户体验，界面美观、科学、清晰，操作自然」。

上一轮把源码文件装进代码块后，它在视觉上仍是「文档里嵌了一张卡片」：上方有语言 / 行数 /
复制 / 折叠的工具栏，四周是圆角 + 边框 + 阴影，外面还套着 Markdown 排版用的 36px 页面留白。
但源码视图不是"一份排版的文档"，它**就是编辑器视口本身** —— 桌面上打开 `.py` 时，那片区域
应该直接从窗口边缘开始铺代码。

#### 改了什么

| 位置 | 改动 |
|---|---|
| `views/code_block.py` | `is_plain_doc` 时**不构造**头部（不是构造后隐藏）：语言下拉、行数、复制、折叠整行都不存在；块容器去掉圆角/边框/阴影/内边距；头部与正文之间的分隔线随头部一起去掉 |
| `views/_block_frame.py` | 新增 `pad_v`（块级上下留白可显式归零）与 `highlight_current`（可关闭"当前行"整块染色） |
| `views/editor/__init__.py` | 新增纯函数 `page_padding()`：源码视图返回 `(0, 0)`，Markdown 仍按设置随 zoom 缩放；编辑区底色改为代码块底色 |

#### 四处 `padding` 必须同时归零

"无边距"不是一处 `padding=0` 的事，代码区与视口之间压着四层**内边距**，漏一层都会剩下一条缝
（此外还有一层不是 padding 的来源：根 `Column` 的 `spacing`，见上方那条修复）：

1. `wrap_block` 的块级 `padding`（Markdown 里是段落呼吸位）→ `pad_v=0`；
2. 代码块容器自身的 `padding`（原先顶部 4px 是给 22px 工具栏留的呼吸位）；
3. `page_padding` 的页面级留白（左右 36 / 上下 24，原先给"居中阅读栏"用）；
4. `ListView` 的左右 `padding` 与外层容器的上下 `padding`（两者都读 `page_padding` 的返回值）。

归零后四者仍**同源**（块宽度、折行点、滚动贴顶偏移都读同一对返回值），不存在"视觉贴边、
逻辑仍缩进"的错位。

#### 两个顺带修掉的观感问题

- **编辑区底色**：代码只写到文件末尾，以下若仍是页面白，浅灰的代码区看上去像"被截断的
  灰块"。源码视图下整片区域统一用代码块底色，才像 VSCode 里一个铺满视口的编辑器。
- **状态栏「0 段」**：整篇是一个 CODE 行，`document.lines` 恒为 1，按段落统计自然是 0 ——
  一份 35 行的 `.py` 显示"0 段"是读数错误。源码视图改按非空逻辑行数计，单位写「行」。

#### 不动的东西（守住的既有行为）

行号列与"装订线"、语法高亮、跨行选中不连带行号、点击定位到具体字符、Tab 缩进、方向键
边界跳出、复制（`Ctrl+A` / `Ctrl+C`）。Markdown 围栏代码块**完全不变**：卡片、头部、
分隔线、折叠入口原样保留（真机对照组 `_pd_md.png` 逐项核对）。

#### 验收

- `tests/test_plain_text_docs.py`（68 条）：新增「无头部行」「无卡片 + 四个留白归零」
  「不做整块 current 高亮」「页面级留白策略」「状态栏按行计」五组用例，均带 Markdown 对照断言。
- 变异 `.workbuddy/probe/mutation_check.py` n=90–96，**6 条全部 KILLED**（无 SKIP）。
- 真机 `.workbuddy/probe/plain_doc_shot.py`：`open`（真实入口打开 .py，无头部 + 贴边铺满）、
  `edit`（真实鼠标点进编辑态）、`md`（同内容 Markdown 对照组：卡片与头部原样）。

### 2026-10-21 新增：任意文本文件（.txt / .py / .cpp …）按代码块渲染

诉求原文：「增加对所有文本文档格式（.txt、.py、.C++等）的支持，基于Markdown的代码块语法形式渲染」。

#### 做法：整篇 = 一个代码块（复用代码块岛屿，而不是另开一条渲染路径）

| 环节 | 落点 | 关键决定 |
|---|---|---|
| 类型判定 | `utils/text_formats.py`（新增，叶子层） | 扩展名表 ~90 条 + 固定文件名表（Makefile/Dockerfile…）；`lang_for_path` 用 `None`/`""` 区分「不支持」与「纯文本无分词」 |
| 装载 | `services/document_loader.py`（新增） | 三个打开入口（Ctrl+O / 文件树 / 外部修改重载）共用**同一条**装载规则，避免"重载后 .py 变回 Markdown 行" |
| 解析 | `parser/plain.py`（新增） | `Document.plain=True` + 单行 `BlockType.CODE`，`line.raw` **就是文件正文**（不套 ``` 围栏） |
| 渲染 | `views/code_block.py` | 无头部行、无卡片、铺满编辑区（见 10-22 条）；行数 > 80 时编辑态改用**单层可见编辑框** |
| 写回 | `app/_file_io_ops.py` + `services/file_io.py` | 按 `Document.encoding` / `eol` 还原；原子写入改为**字节级**校验 |

#### 六处会被静默破坏数据的坑（每处都补了守卫 + 变异用例）

1. `on_change_code` 照常套围栏 → 保存把 ``` 写进源码文件；`change_lang` 同理（重建围栏）。
2. 空块 Backspace 整体删块 → 唯一的块被换成空段落，文件结构没了；边界方向键跳出 → 往源码里插空段落行。
3. `set_block`（Ctrl+1~6）→ 整篇变成一个标题。
4. 原版模式 / 撤销重放的草稿重解析走 `parse_markdown` → `#include` 变 H1、`---` 变分隔线（改用 `views/_editor_helpers.parse_draft_lines` 按文档类型分流）。
5. 保存按 UTF-8 写回 → GBK 的 `.py` 里 `# -*- coding: gbk -*-` 当场语法错误（新增 `Document.encoding` 贯通 7 个写盘点）。
6. 保存按 `\n` 写回 → CRLF 文件 git diff 全红（`_text_for_write` 还原）。

#### 性能：两个阈值（实测数据）

把 N 行源码装进一个代码块，控件构造耗时 500 行 398ms / 1500 行 1226ms / 3000 行 2632ms
（`.workbuddy/probe/perf_code_doc.py`）；且该块**每次击键都会整块重渲染**，叠层方案要逐行
重建高亮（约 0.8ms/行）→ 1000 行 ≈ 0.8s/键。故：

- `_PLAIN_SOURCE_MAX_LINES = 1500`：超过则退回原文模式（单个原生 TextField）；
- `uses_simple_edit()`（`_PLAIN_SIMPLE_EDIT_LINES = 80`）：编辑态不再叠高亮层，击键成本与行数无关。

#### 验收

- `tests/test_plain_text_docs.py`（64 条）：类型映射 / 编码与换行 / 解析形态 / 装载 / 写回字节往返 /
  草稿分流 / 五处结构操作守卫 / 折叠隐藏 / 阈值 / 侧边栏点击分流。
- 变异验证 `.workbuddy/probe/mutation_check.py` n=76–89，**13 条全部 KILLED**（无 SKIP）。
- 真机探针 `.workbuddy/probe/plain_doc_shot.py verify`：真实 `open_file_by_path` 打开 .py（标签名、
  逐字节序列化）+ 同一内容 `lang=python` / `lang=""` 两帧的像素对照（彩色种类 35 vs 2，差值 ≥ 3 判定高亮生效）。
- 全量 `pytest` 1820 通过；改动文件 `ruff check` 无新增。

### 2026-10-08 修复：开启 / 收起拆分时视口跳回文档首行

诉求原文：「切换拆分时不自动滚动至第一行，而是自动滚动至当前在浏览的内容处的行，优化
用户体验」。

#### 缺陷（真机实测，DPR 1.5，220 行文档在第 60 / 120 行埋蓝色标记）

`Ctrl+\` 向右拆分后，新视口默认停在**文档第一行**。更麻烦的是**左视口（用户正在读的
那一侧）也跟着跳回首行**——两侧一起闪回开头。探针按"蓝色标记簇"反解浏览位置：

| 阶段 | 改前 | 改后 |
|---|---|---|
| 滚到中部（PRE） | 标记簇 y **604**，1 个 | 同左 |
| 开启拆分（ON1） | **蓝色标记簇 0 个**（两侧都在首行，标记已滚出视野） | 左 y **652** / 右 y **652**（同处一个浏览位置） |
| 收起拆分（OFF） | 单编辑器跳回首行 | 左 y **704**（浏览位置不变） |
| 再次开启（ON2） | — | 左右同 y **756** |

两侧都跳的成因：单编辑器树是 `body → Container → 编辑器`，拆分树是
`body → Row → Container → 编辑器`。控件树路径不同 → Flutter 不复用元素 →
**两个视口都被重建**，而新建 `ListView` 的 offset 默认是 0。

#### 改法：锚点走"行号 + 组会话号"，在新编辑器挂载期贴顶

- **锚点用行号而非像素**：拆分后窗格变窄，软换行口径随之改变，旧像素偏移会错位；
  行号不受窗格宽度影响。
- 编辑器新增可选 prop `initial_scroll_line`；挂载用的 `use_effect` 里
  `await asyncio.sleep(0.08)` 后调 `safe_scroll_to(line, to_top=True)`——复用现成的
  两步滚动（先按估算滚到目标附近触发动态构建，再实测行高精修贴顶），长文档窗口化下
  也能一次贴顶。
- 新增 `get_top_line()`（`views/editor/_scroll.py`）：用**同一份**行偏移前缀和二分反查
  当前视口顶部可见行；`offset <= 0` 时走快路径直接返回 0，不依赖任何已构建的行。
  `EditorActions` 补可选字段 `get_top_line`（可选是为了不破坏既有 `_make_actions`）。
- 锚点存成 `((session_left, line), (session_right, line))`：**每个视口只认自己那一组的
  会话号**。组内换标签会 bump 会话号 → 旧锚点自动失配，不会把新标签拽到上一个标签的
  位置；因此不需要"消费后清除"的生命周期。
- `_split_on()` 在 bump `session_right` **之前**读焦点窗格的浏览位置，记完再切；
  `_split_off()` 读左组（收起后存活的是左组激活标签）后同样下发。两侧拿同一行号。

#### 踩到的坑：闭包里的 `_anchor_line` 让整棵树静默渲染失败

`_anchor_line` 最初写在 `build_render` 闭包里，而拆分树由**模块级**函数
`_build_split_area` 构建 —— 闭包对它不可见 → `NameError` → 整棵树渲染失败。表现极具
迷惑性：**状态已翻转、界面纹丝不动、应用日志一声不响**（真机看来就是"点击投递了但
应用毫无反应"）。已提为模块级纯函数，并加 App 级测试钉死这一失效模式。

#### 护栏与验证

- 新增 `tests/test_split_scroll_anchor.py` 7 条：挂载期确实按锚点滚动 / 无锚点不滚动 /
  `get_top_line` 快路径与真实 `ListView.on_scroll` 链路 / 查表只认自己的会话号 /
  真实 App 渲染树走"滚动 → 点拆分 → 两侧 `scroll_to` 落点递增" / AST 静态守护 3 个
  滚动视口的 `key` 会话号与 `initial_scroll_line` 一致。
- 改造 `tests/test_split_editor.py`（12 条）：补齐 `nav_ref` 等新字段与
  `_bump_session_right`（`append_and_activate` 的真实副作用替身），断言锚点用的是
  **bump 后**的会话号 + **bump 前**读到的行号。
- 变异验证 **12/12 全杀**（第 5 批 59–70）：不再下发锚点（开/收）、两侧都用左组会话、
  永远读左组 nav、不吞异常、挂载期不滚动、`None` 被当成 0、右视口用左组会话、左视口
  不接锚点、参数名写错、查表忽略会话号、`get_top_line` 未接入 `EditorActions`。
- 真机探针 `.workbuddy/probe/split_scroll_probe.py`（退出码 0/1/2/3）：先 `git stash`
  取得**改动前 FAIL 基线**（`ON1 蓝色标记簇 0 个`），改动后 **RESULT PASS**——三条判据
  分别是"左右同处一个浏览位置""左窗格浏览位置不变""再次开启仍左右同处"。位移容差取
  120px：新挂载编辑器的行高全是估算值，两步滚动会留下 2~3 行（≈60~80px）累积误差；
  而"跳回首行"的位移约 420px，不会混淆。
- 全量 `pytest` 绿；改动文件 ruff 无新增。

#### 未做

多视口**持续**滚动同步（本轮只做切换瞬间的位置继承）；拆分比例变化时保持两侧可见行
（行号仍然准，但窗格宽度变了，同一行的视觉高度在两侧不一定相同）。

### 2026-10-02 修复：编辑单元格时输入框没有覆盖整个单元格

诉求原文：「修复BUG：表格编辑单元格输入框未覆盖整个单元格。需优化显示效果，提高用户
交互体验」。

#### 缺陷（真机实测，DPR 1.5）

| 量项 | 改前 | 改后 |
|---|---|---|
| 编辑态底面填充矩形（纵向） | y 462..497（**36** 物理 px） | y **450..507** |
| 该单元格矩形（纵向） | y 450..508（59 物理 px） | 不变 |
| 纵向覆盖率 | **61%**（上下各空 7.5 逻辑 px） | 100% |
| 横向 | x 458..708 = 单元格宽 | 不变（本来就铺满） |

所以问题**只在纵向**：40px 的行里浮着一个 24px 高的小输入框，读起来是"格子里嵌了个
控件"，而不是"这一格可以打字"。两个成因缺一都修不掉：

1. 编辑态外层 `Container` **没有 `alignment`**。`Container` 只有设了它才会吃满父级给的
   宽高，否则贴住子项 —— 而 `ft.TextField` 的固有高只有 24 逻辑 px。
2. 输入框自己还画了一层 `filled=True` 的 10% 底色，与外层的 5% 叠加。即使外层铺满，
   也会在格子里看出一个更深的"格中格"。

#### 改法：表面归表面，输入框归输入框

表头格与数据格合并为**一份实现** `_cell_edit_surface()`（此前两支各写各的，只修一支就
会漂移）：

- **底面**：`alignment=ft.Alignment.CENTER`（铺满整格 + 把输入框垂直居中）+
  `bgcolor=link@0.20`（新增常量 `_EDIT_CELL_TINT`）+ `padding=0`。
  用 `alignment` 而不是写死 `height=40`：不必知道单元格内侧究竟是 39 还是 40px
  （分隔线会吃掉 1px），也不会因为写多 1px 而溢出。
- **输入框**：`filled=False` + `bgcolor=TRANSPARENT` —— 底色只由底面**一处**提供
  （`views/code_block.py` 的编辑框同一做法）。
- 底色权重 0.20：明显重于"活动列 0.04 / 活动行 0.07 / 活动列表头 0.10"，让"正在打字"
  与"我在这一行/列"分得开。护栏按不透明度比较（`Colors.with_opacity` 的返回值可直接
  解析），而不是写死一个数。

#### 连带下线：上一轮的 `_EDIT_LEAD_INSET` 补偿

上一轮为了让"点进编辑不跳字"，曾加过 `_CELL_EDIT_PAD_H = _CELL_PAD_H - 4`，理由是
"`ft.TextField` 有固有行首内缩"。本轮把输入框改成 `filled=False` 后，编辑态字形左缘
从 1003 变成 997（左移 6 物理 px = 4 逻辑 px），那条补偿反而变成了偏差。

**单变量复测定位成因**（其余结构一律不动）：

| 输入框配置 | 编辑态字形左缘（第0列 / 第2列） |
|---|---|
| `filled=True` + 透明 `fill_color` | 474 / 1003（与浏览态重合） |
| `filled=False` | 468 / 997（左移 6 物理 px） |

⇒ **行首内缩是 `filled` 的属性，不是 `TextField` 的固有几何。** 补偿常量因此删除，
三态内边距回到**同值**（`_CELL_PAD_H`），并加了一条护栏禁止 `_EDIT_LEAD_INSET` 复活
（复活即说明某处又在自绘底色）。

#### 护栏与验证

- 新增 `tests/test_table_view_native.py` 4 条：底面铺满（`alignment` 非 None + `padding`
  为 0 + 输入框 `filled is False`，表头/数据格各验一遍）、表头与数据格**共用同一张底面**
  （形状指纹逐项相等）、编辑态底色是状态色板里**最重**的一档（解析不透明度比较）、
  三态内边距同值。相应下线 2 条已被取代的旧用例。
- 变异验证 **60/60 全杀**（本轮新增 5 条：去掉 `alignment` / 输入框改回自绘底色 / 表头
  另写一份 / 底色降到与活动列同重 / 底面完全不上色；另按新实现重定向 2 条）。过程中
  修掉一处**恒真护栏**：`test_toolbar_children_are_height_locked` 原来全树扫 `Container`
  并 `if height is None: continue`，于是"把 height 删掉"这种变异反而通过。
- 真机探针脚本升级为**会判 PASS/FAIL**（`.workbuddy/probe/table_cell_fill_measure.py`，
  退出码 0/1）：底面矩形必须与单元格矩形重合、编辑态字形左缘必须等于浏览态（±1px）。
  验收结果 PASS；对照图 `.workbuddy/probe/_tb_fill_ab.png`（红虚线 = 单元格矩形）。
- 全量测试 **1735 通过 / 0 失败**；改动文件 ruff 无新增（`table_view.py` 3 条 `RUF005`
  为既有）。纵向位置三态一致（编辑态比浏览态高 1 物理 px，与本轮改动前完全相同，无回归）。

#### 未做（需先确认交互）

单元格内多行换行、编辑态下划线/边框式焦点环（会给文字左缘再加一项补偿）、双击选词。

### 2026-10-01 优化：表格的用户体验（对齐 / 行高 / 工具栏 / 操作目标，并补上删除整表）

诉求原文：「参考Typora等编辑器对表格的支持，优化表格的用户体验，要求遵循桌面端软件
交互直觉，符合用户体验，界面美观、科学、清晰，操作自然」。

#### 对标：Typora 的表格基线（先确认"该有什么"，再补"缺了什么"）

| 能力 | Typora | 本项目（改前） |
|---|---|---|
| 建表 | `Ctrl+T` | 已有（`set_block(TABLE)`） |
| 单元格间移动 | `Tab` / `Shift+Tab` | 已有 |
| 末格 `Tab` 新增行 | 有 | 已有 |
| 单元格内换行 / 换行到下一行 | `Shift+Enter` / `Enter` | 已有（`Enter` 下行） |
| 列对齐 | 表头悬浮出对齐图标 | **有，但常驻在表头里（下方缺陷 1 的根因）** |
| 右键菜单（增删行列） | 有 | 已有 |
| **删除整张表** | 有（菜单） | **完全没有入口**（只能切原文模式手删） |

所以本轮不是"重做表格"，而是**修掉四处真机可测的交互/几何缺陷 + 补上唯一缺失的能力**。

#### 缺陷 1（最主要）：表头比数据格右移 21 物理 px，进编辑又跳回来

表头单元格里前置了一个**常驻对齐图标**（12px 图标 + 4px 间距），而数据格只缩进
`_CELL_PAD_H`。真机 A/B（同窗口、同 DPR 1.5、物理像素，红虚线 = 数据格字形左缘）：

| 列 | 表头字形左缘 | 数据格字形左缘 | 偏移 | 改后（表头/数据） | 偏移 |
|---|---|---|---|---|---|
| 名称（左对齐） | 495 | 474 | **+21 px** | 474 / 474 | **0** |
| 类型（居中） | 840 | 828 | **+12 px** | 828 / 828 | **0** |
| 说明（左对齐） | 1026 | 1003 | **+23 px** | 1004 / 1003 | +1 px（抗锯齿） |

而编辑框按 `_CELL_PAD_H` 缩进 → **点进表头时文字又跳回左边**：同一格三种状态两个位置。
做法：表头**只留文字**（对齐状态改由工具栏承载，见下方工具栏一节），三态统一到
"字形左缘同一条竖线"（下一条）。

#### 缺陷 2：编辑框有固有行首内缩 —— "padding 同值"并不等于"文字同 x"

把三态 padding 调成同值之后复测，编辑态字形左缘仍比浏览态**右移 6 物理 px**
（474 → 480）：编辑框填充左缘 458、字形左缘 480，而 `content_padding.left = 10` 只
解释得了 15 物理 px —— 差额来自 `ft.TextField` 自身的行首留白，与列、行、字号无关。

故把不变量改写成**文字位置口径**：编辑框横向内边距 = `_CELL_PAD_H − _EDIT_LEAD_INSET`
（`_EDIT_LEAD_INSET = 4`，逻辑像素口径，与 DPR 无关）。复测 474 → **474**、1003 →
**1003**，跳字归零。

#### 缺陷 3：数据行行高被内容撑高，长单元格第二行被"横向切半"

改前 `max_lines=4` 而行高固定 40 逻辑 px：只放得下一行半，第二行被**沿水平方向切掉
下半**（真机截图里 Alpha「说明」格的「请求分发」只剩上半个字），既不是完整内容、也没有
省略号 —— 比直接裁掉更难看。同时 `data_row_height` 是**最小**行高，内容一折行整行就被
撑高，表格总高随之浮动。

| 量 | 改前 | 改后 |
|---|---|---|
| 数据行行距（真机同一列相邻行） | **72 / 72 px**（≈48 逻辑，随内容浮动） | **60 / 60 / 60 px**（= 40 逻辑，恒定） |
| Alpha「说明」格 | 两行，第二行下半被切 | 单行 + 省略号；完整文本走 hover tooltip |
| 总行数可见性 | 表格更高，Gamma 行被推到视口外 | 三行数据完整可见 |

不改"内容撑高"而是改"内容单行"：`views/editor/_scroll.py` 的滚动范围是按**行数**估高
的，行高一浮动总高就失估。tooltip 的触发门槛（`_TOOLTIP_MIN_CHARS = 20`）是**刻意的
启发式** —— 真实列宽只有客户端知道，方向取"宁可多挂"（挂上没悬停零成本，漏挂则内容
永远看不到）；不挂 tooltip 也不丢内容，点进编辑框就是全文。

#### 缺陷 4：工具栏 67 物理 px（≈45 逻辑），是卡片里最大的一块空白

`Row` 的高度 = **最高子项**，而 Material 固有尺寸压不动（`TextButton` 36 / `IconButton`
40 / `Dropdown` 48 —— `visual_density`、内边距、`height=` 都只能改外框不能改固有高）。
改前是 4×`TextButton` + `Dropdown` + `IconButton`；改后统一为固定高度的
`Container(ink=True)` + 自绘 `PopupMenuButton` 触发器（与 `views/code_block.py` 的头部
同一套做法），并补上**删除整表**的垃圾桶按钮。

| 量 | 改前 | 改后 |
|---|---|---|
| 卡片顶 → 表头底（含工具栏与内边距） | **141 px** | **102 px（−39）** |
| 尺寸标签 | `4 × 4`（两个数字同形，分不清行/列） | `4 行 × 4 列` |
| 列对齐控件 | 常驻表头内 / 工具栏里一个 48px 下拉 | 22px 行上的图标 pill（反映当前列，勾选态可读） |

#### 缺陷 5：悬停高亮是死配置 + 无选区时行/列操作会误删

- `ft.DataRow.color` 是 `ControlStateValue`（字典），Flutter 侧它**优先于**表级
  `data_row_color`。改前这里给的是单一颜色（奇数行 1.5% 斑马、偶数行 0% 而非 `None`），
  恒为非 `None` → 表级配的 `HOVERED` / `PRESSED` **从来没生效过**。改后三种语义
  （斑马 / 悬停 / 当前行）全部写进 `ft.DataRow.color` 的状态映射，表级 `data_row_color`
  刻意不设，单一来源。
- 无活动单元格时，删行/删列/对齐默认作用在"**最后一个数据行的最后一列**"：点一下
  「删列」就删掉一列，与用户意图无关。改后三者 `enabled=has_active` 置灰，并在 tooltip
  里说明"先点击一个单元格"。
- 定位高亮改用**独立**的 `edit_cell`（不再是兜底后的 `sel`）：表格没被点过时不再出现
  "最后一行最后一列"的假选区。

#### 补上缺失能力：删除整张表

工具栏垃圾桶 + 右键菜单末项（用分隔线与"删一行/删一列"隔开 —— 它是唯一会一次删掉整块
内容的菜单项，不能与它们相邻）。表格是**多行**结构，删干净会让原位置没有任何可落光标
的块，故与 `handle_code_backspace` 删空代码块同款处理：**用一行空段落承接光标**，并
`set_table_focus_li(None)`（否则 `KeyDispatcher` 仍把 Tab/方向键路由给已消失的表）、
`suppress_blur`、`set_cursor(ts, 0)`。`on_table_op` 开头统一 `push_history()`，`Ctrl+Z`
可整体还原。

#### 真机验证（`.workbuddy/probe/table_ux_probe.py` + `table_ab_compare.py`）

同窗口、同文档、同 DPR 1.5 的改前/改后 A/B（三栏对照见 `_tb_triptych.png`）。探针里
两处**踩出来的坑**已写进注释：

- **不能拿打印出来的客户区原点换算截图坐标**：`force_front` 把窗口挪到 (60,60)，随后
  应用自己 `ensure_window_on_screen()` 又把保存的几何恢复回来 —— 打印几何的时刻（+1.5s）
  与真正投递点击的时刻（+5s）**不是同一个窗口位置**，按前者换算整整偏了 59 物理 px
  （点数据格结果点中表头）。可靠做法是把"点击后的效果出现在截图的哪里"当**标定**，
  反解出投递时刻的原点 ≈ (7.5, 46)，再换算成 `PNG = (7.5 + 1.5·lx, 46 + 1.5·ly)`。
- 量墨迹必须用"亮度阈值包围盒"，不能用色块游程边界（底色是半透明叠加，游程起点落在
  过渡带上，会把文字起点报偏十几个像素）。

交互序列（真实鼠标 + 真实按键，投递前校验前台，非前台则**一步输入都不发**）：
点首格 → 编辑框出现且字形左缘 474（与浏览态同 x）→ `Tab` → 编辑框移到**同一行的下一列**
→ 点说明格（改前被切半的那格）→ 编辑框里是全文、字形左缘 1003（与浏览态同 x）→ `Esc` 退出。

#### 测试与验证

- 新增 `tests/test_table_view_native.py`（23 条）：三态文字位置、表头无装饰、单行 + 省略号、
  tooltip 接线、行高常量、工具栏行高与"无 Material 固有尺寸控件"、操作目标置灰、
  行底色状态映射、活动列/行定位、对齐控件反映当前列
- 新增 `tests/test_fence_table_ops.py`（14 条）：**文档级**驱动 `on_table_op` 的七支 op。
  此前 op 发出之后"文档到底有没有被改"一行断言都没有 —— 把 `_fence.py` 里任何一支实现
  删掉，全量测试依然全绿，而真机上表现为"点了没反应"
- **变异验证 55/55 全部被杀死**（新增 25–53，覆盖上表每条不变量），还原后 git 状态与
  开始前一致。过程中发现并修掉一条**恒真护栏**：`test_toolbar_children_are_height_locked`
  原先是全树扫 `Container` 并 `if height is None: continue` → "把 height 删掉"这种变异
  反而会**通过**；改成逐个检查工具栏自己的子项后才真正拦得住
- 全量 **1733 通过 / 0 失败**；改动文件 ruff 无新增问题（`views/table_view.py` 3 条、
  `views/editor/_fence.py` 1 条 `RUF005` 为改动前既有）

#### 已知边界（如实记录）

- 未做（需要产品/交互确认）：`Ctrl+Enter` 在下方插行（与本项目"焦点在岛屿里"的按键
  路由不同源）、列宽拖拽与列序拖动、单元格内写 markdown 源码（当前是所见即所得渲染）、
  单元格内 `Shift+Enter` 换行
- 三态对齐锁的是**字形左缘**（`_EDIT_LEAD_INSET` 为真机实测反解值）：改动
  `_CELL_PAD_H` / 字号 / 换字体后必须重新在真机上量一次

### 2026-09-30 优化：代码块行号色带通高（去掉上下空隙，整体更紧凑）

诉求原文：「去除代码块行号顶部与代码块框架间的空隙，保持整体的紧凑。要求符合用户
体验，界面美观、科学、清晰、和谐」。这是上一轮"贴左边框"在**纵轴**上的延续。

#### 问题：色带上下各悬空一截

行号色带原先只覆盖"代码行"那一段，上下各留一层留白：

| 位置 | 空隙（改动前） | 来自哪一层 |
|---|---|---|
| 细分隔线 → 色带顶端 | **4 逻辑 px**（`Spacing.SM`） | 窗格（body）的 `padding.top` |
| 色带底端 → 块下边框 | **8 逻辑 px**（`Spacing.SM` × 2） | 窗格 `padding.bottom` + 卡片 `padding.bottom` |

于是真机上是"一条灰色行号轨悬在代码块中间"——左侧已经贴紧边框、上下却各断一截，
既不紧凑，也让这条装饰条看起来像贴错了位置。

#### 做法：把"贴边"从横轴延伸到纵轴

沿用已确立的那条规则并补全它的另一半：

> **代码窗格贴边（上贴分隔线、左右贴边框、下贴下边框），工具栏与文本各自内缩。**

| 层 | 改前 | 改后 |
|---|---|---|
| 窗格（body）`padding` | `top/bottom = Spacing.SM` | **`all(0)`** |
| 卡片容器 `padding` | `top = Spacing.XS`、`bottom = Spacing.SM` | **只留 `top = Spacing.XS`**（工具栏的上呼吸位） |
| 折叠态摘要卡 | `margin: horizontal = Spacing.MD` | 再加 **`bottom = Spacing.SM`**（卡片下内边距已归零，圆角要避开下边框） |

**关键判断：窗格那 4px 是"重复留白"，删掉不会把文字顶到分隔线上。** 代码文本的纵向
留白本来就不靠容器 —— 行盒高度是「字号 × 1.5」，字形只占约 1em，上下各有约 0.25em
的 leading。真机实测（DPR≈1.72 那张前后对照图）"行盒顶 → 字形顶"是 11 物理 px
≈ 6.4 逻辑 px；改后这段 leading 就成了字形与分隔线之间的全部留白。所以这是删掉冗余，
不是牺牲呼吸感。

#### 真机验证（同窗口同 DPR 的 A/B，物理像素）

跨窗口比像素是**没有意义**的：本探针两次真机运行落在不同显示器上（同色带的物理宽度
37px vs 43px，DPR 分别约 1.48 与 1.72）。故必须做同窗口对照 —— 用
`.workbuddy/probe/ab_pane_before.py` 把上面三处改动临时回退、跑同一支探针拿到"改动前"
基线，再**无论如何都还原**源码（脚本末尾校验"源码已还原：True"）。

| 量 | 改前 | 改后 | 差 |
|---|---|---|---|
| 上缺口（分隔线下缘 → 色带顶） | 6px = **4.1 逻辑 px** | 0px = **0** | **−4**（= `Spacing.SM`） |
| 下缺口（色带底 → 块下边框） | 12px = **8.1 逻辑 px** | 0px = **0** | **−8**（= `Spacing.SM` × 2） |
| 色带高度 | 94px = **63.5 逻辑 px** | 94px = **63.5 逻辑 px** | **不变**（= 3 行 × 字号 14 × 1.5） |
| 块体高（分隔线 → 下边框） | 113px = **76.4 逻辑 px** | 95px = **64.2 逻辑 px** | **−12.2**（= 3 × `Spacing.SM`） |

改前的 4.1 / 8.1 逻辑 px 与代码常量（`Spacing.SM`、2×`Spacing.SM`）对得上（多出的 0.1
是那条线的抗锯齿像素），这同时验证了**测量方法本身**；块体高恰好矮 12 逻辑 px
（4+4+4）也与改动的算术完全一致。色带内部排布一寸未动。

#### 测试与验证

- `tests/test_code_block_native.py` 新增 `test_code_pane_is_flush_with_divider_and_bottom_frame`
  （逐层断言窗格无上下内边距、卡片无下内边距、且**上边距仍为 `Spacing.XS`**），
  并给折叠态用例补上"摘要卡必须自带下边距"的断言；新增 `_pane()` 取"承载正文列的
  那一层"（不用"border 只画了上边"作判据：`only_border` 会把其余三边填成
  `BorderSide.none()`，那样得比 `.width` 才成立，反而绕）
- **变异验证 29/29 全部被杀死**（新增 25–27：窗格恢复上下内边距 / 卡片恢复下内边距 /
  折叠态丢掉下边距），还原后 git 状态与开始前一致
- 全量 **1696 通过 / 0 失败**（1696 collected）；改动文件 ruff 无新增问题

#### 新增真机探针：`.workbuddy/probe/pane_flush_probe.py`

纵轴这条轴需要**沿色带中线做列扫描**，与横轴探针的 y 行扫描口径不同，故另开一支。
两处为真机踩出来的设计：

- **自动定位色带**（三层判据：行内"最多次色比文档底色暗"→ 色带是"宽 18~70px、
  比卡片底色暗、比文字亮"的一段 → 纵向上同色高度 ≥ 40px）。只做前两层时，窗口标题栏
  与左侧栏文件树里的浅灰块会误判成色带（实测在 y=120、y=160 各误判一次）。
- **归一化到逻辑像素**：色带宽度是代码常量（`gutter_w = 26` 逻辑 px，减去装订线 1px
  得 25），故 `scale = 色带物理宽 / 25`，缺口除以它再报出来 —— 于是"改动前后"与
  "两次运行之间"都可比，还能直接与 `Spacing.SM` 对表。

#### 真机验证的边界（如实记录）

本轮只拿到**浏览态**的真机证据。两次输入步骤（点代码行进编辑态、点折叠按钮）在这台
机器上都没生效：驱动把逻辑坐标换算成物理坐标时依赖窗口所在显示器的 DPR，本次运行
窗口落在另一块显示器上（DPR 1.48，上一次 1.72；两张截图里色带物理宽 37px vs 43px），
点击因此落空 —— 截图与浏览态逐像素一致即为证据。

- 编辑态：可见层与浏览态**是同一层**（编辑框文字与底色全透明，只多一个光标），
  几何证据可直接沿用；两层同 x 同宽另有关系断言守住。
- 折叠态：靠用例断言 `margin.bottom == Spacing.SM` 保证（它正是原先由卡片
  `padding.bottom` 提供的 8 逻辑 px），未取到真机截图。

### 2026-09-29 优化：代码块行号色带贴齐块边框（去掉左侧空隙，整体更紧凑）

诉求原文：「去除代码块行号左侧与代码块框架间的空隙，保持整体的紧凑。要求符合用户
体验，界面美观、科学、清晰」。

#### 问题：一条 6px 的背景色死区

卡片容器原先左右各留 `Spacing.MD`（6px），行号色带的左缘因此被推开 6px —— 真机上
就是"块边框与行号列之间还有一条与代码块同色的缝隙"。真机截图逐像素量化
（`.workbuddy/probe/gutter_flush_probe.py`，DPR=2，物理像素）：

| 量 | 改前 | 改后 |
|---|---|---|
| 块边框内缘 → 色带左缘 | **12px**（= 6 逻辑 px） | **1px**（只剩抗锯齿） |
| 色带左缘 x | 818 | 807 |
| 装订线（色带右缘）x（最暗像素） | 861 | 851 |
| 色带纯色宽度（扫描线游程） | 43px | 43px（**不变**） |
| 细分隔线左端 x | 818（跟着缩进） | 807（与边框连成一体） |

> 口径说明：上表的 x 取自扫描线的**纯色游程起点**（`.workbuddy/probe/_scan.py`），
> 色带宽度即该游程长度。装订线两侧各有 1px 抗锯齿，探针的 `band_edges` 会把它们
> 归入色带、于是报出 45px —— 两种口径下"改前改后同宽"的结论一致，此处统一为
> 可复现的游程口径。测量行：改前 `_ec6_00_boot.png` / 改后 `_gf_3_00_boot.png`，
> `y=358`（代码区，无字形干扰行取 `y=360..366` 结果相同）。

即：色带与分隔线贴到块内缘，而色带**内部**的排布（宽度、行号位置、行号与代码的
间距）一寸未动 —— 这正是"紧凑但不局促"的做法。

#### 做法：把水平内边距从容器**下移到内容自身**

不再让卡片容器统一留白，而是让每块内容自己决定缩进（规则一句话：
**代码窗格贴边，工具栏与文本内缩**）：

| 层 | 改前 | 改后 |
|---|---|---|
| 卡片容器 `padding` | `left/right = Spacing.MD` | **无左右内边距**，只留上下 |
| 工具栏 | 无（吃容器的） | 自持 `left/right = Spacing.MD`（否则图标贴边框） |
| 浏览态行容器 | 无 | 自持 `right = Spacing.MD`（代码列右缘留白） |
| 编辑框 | `content_padding.right = 0` | `= Spacing.MD`（其外框已与块内缘同宽） |
| 折叠态摘要 | 无（吃容器的） | 自持 `margin: horizontal = Spacing.MD`（它是嵌在块里的圆角卡片，贴边框会与框架线叠成双层边） |

**代价与收益**：原先左侧那段 6px 不再浪费 —— 代码列整体左移一个 `Spacing.MD`、
可用宽度也多出一个 `Spacing.MD`。因此 `text_area_w`（点击定位算折行点用）从
`- 3 * Spacing.MD` 改为 `- 2 * Spacing.MD`：**它必须与渲染出来的内边距同源**，
否则点在有折行的行上会落错列（新用例把这条钉死了）。

编辑态与浏览态**仍然严格同 x 同宽**：两层各自的留白分别由
`ft.TextField.content_padding` 与行容器的内边距承担，表单里唯一不变式是"两层的
文本区相等"，测试就断言这个关系本身（而不是"右侧必须是 0"这类单侧细节）。

#### 测试与验证

- `tests/test_code_block_native.py` 新增 3 项、改写 1 项、扩展 1 项：
  - `test_gutter_band_is_flush_with_block_frame`：逐层断言"贴边"——卡片不得有左右
    内边距、行容器不得有左内边距（任一层的左内边距非 0，色带就又被推离）
  - `test_toolbar_keeps_its_own_inset_after_padding_moved_in`：工具栏自带左右缩进
  - `test_click_wrap_width_matches_rendered_insets`：用**渲染树里实测的内边距**反推
    文本区宽度，喂给同一套映射，再与真实点击下发的偏移比对（折行宽度写错一位即红）
  - `test_edit_field_text_area_aligns_with_highlight_column` 改写为断言"两层同 x 同宽"
    的关系本身；`test_collapse_button_switches_to_preview` 增加折叠态缩进断言
- **变异验证 26/26 全部被杀死**（新增 18–24 七条：恢复容器内边距 / 行容器加左内边距 /
  行容器丢右内边距 / 编辑框右内边距改回 0 / 工具栏去掉内边距 / 折叠态去掉 margin /
  折行宽度回到 3 段），还原后 git 状态与开始前一致
- 全量 **1695 通过 / 0 失败**；改动文件 ruff 无新增问题（余下为基线既有）

#### 真机验证的边界（如实记录）

真机探针本轮**只拿到浏览态**：`force_front` 连续 12 次失败
（`GRAB_TOP 失败：目标点始终被 root=854450 覆盖`），窗口不在前台，故点击 / 按键
一步都没投递（探针已加"非前台即跳过全部输入"的闸门 —— 上一版探针在这种情况下把
9 个回车打进了别的应用）。编辑态的几何与浏览态的**可见层**是同一层（编辑框文字与
底色全透明，只多一个光标），其对齐关系由上面那条关系断言守住。

### 2026-09-29 修复：代码块内连打回车时光标异常跳到代码块末端

诉求原文：「修复 BUG：代码块中连续回车换行时光标会异常跳转至代码块末端」。
真机复现（连打 6 次回车、光标在正文中段）：前 3 个落在光标处，**第 4 个落到代码块
末尾**，之后输入的字符也跟着落在末尾，被覆盖的那几次回车同时丢失。
慢速回车（500ms 以上）却完全正常 —— 这正是它藏得深的原因。

#### 根因：编辑框的 `value` 被"我方上次传进去的旧值"冻住了

三层机制，缺一层就推不出正确写法（flet 源码 + 真机探针双重确认）：

1. **补丁是差分的**：`Session.patch_control` → `ObjectPatch.from_diff`，
   拿本次渲染的控件对象与**上一次渲染的控件对象**逐属性比，不同才发补丁。
2. **客户端上报的属性会被写回那个对象**：客户端发 `UPDATE_CONTROL_PROPS`
   （用户输入时上报输入框内容）→ `Session.apply_patch` → `patch_dataclass`
   **直接写进上一次渲染的控件对象的 `_values`**。该函数的 docstring 明说它绕过
   `Prop.__set__`，因此也**绕过 frozen 检查**（原话：applying patches that
   originate "from Dart" 不需要 dirty-tracking 与 frozen-checks）。
3. **于是"上一轮渲染的对象"≠"我上一轮传的值"**：`prev_control` 里
   `TextField.value` 躺着的是**客户端手里的文本**（可能比文档还新）。
   连打回车时客户端已经跑到前面，若这时把文档文本（落后）当 `value` 发下去，
   差分就产生一条"把旧文本推回去"的补丁 → Flutter 重设文本 → 光标落到末尾。

慢速输入时"我传的旧值"恰好等于客户端手里的值，差分不出补丁，**看不出问题**。

#### 修复（`views/code_block.py` 的 `_build_edit_body`）

- 判据：`文档文本 == 我们最后确知客户端手里有的文本` ⇒ 这段是客户端自己敲的
  ⇒ **不下发**，并把 `value` 取成**上一次渲染那个编辑框对象的 `value`**
  （`edit_field_ref.current.value`，即客户端手里那份）；不等 ⇒ 是我方改写
  （Tab 缩进 / 撤销 / 外部改写）⇒ 下发文档文本
- `client_text_ref` 的语义收紧为"最后确知客户端手里有的文本"，两个来源写它：
  客户端 `on_change` 回报、我方**真正下发**时。
  ⚠️ 冻结分支**不更新**它 —— 那份可能已抢跑到文档前面，跟着改会在下一轮
  把文档推回去，绕一圈回到原缺陷
- 上一版尝试（"干脆永远不下发这个属性"）在真机上更糟：少了 Tab 缩进的下发，
  客户端会拿着缩进前的文本继续编辑。**防回灌 ≠ 永不更新**，两个方向都要守

#### 测试与验证

- `tests/test_code_block_native.py` 第 8 节重写为 6 项，两个方向各两项 + 会话复位 +
  下发后更新判据；新增 `tests/harness.py` 的 `sent` 留档（出站消息留档，
  让"有没有打扰客户端"这类**协议层**不变量可断言）
- **协议层断言**（关键）：`test_client_typed_text_is_not_echoed_back` 直接检查
  flet 实际下发的补丁里**没有**把文档文本推给编辑框 —— 只断言"我这轮传了什么参数"
  会整体漏掉本缺陷（属性相同根本不产生补丁）；客户端回写用 flet 自己的
  `patch_dataclass` 复现，不手工改属性
- **变异验证 19/19 全部被杀死**（`.workbuddy/probe/mutation_check.py`，
  新增 13–17 五条，覆盖"一律用文档文本""永远冻住""不复位判据""下发后不更新判据"
  "冻结时误更新判据"）；其中一条"冻结分支改传 None"实测为**等价变异**，
  已在表里注明原因，不列为守卫
- 全量 **1692 通过 / 0 失败**；改动文件 ruff 无新增问题（余下为此前基线既有）
- **真机证据**（`.workbuddy/probe/enter_caret_probe6.py` + `_ec6.log`，
  同一条渲染路径，日志并排三条线：文档 / 客户端上报 / 出站补丁）：
  - 慢速回车：文档 3 → 4 行，补丁只有 `min_lines=4` 与行数文本，**无 `value`**
  - 连打回车 ×3：客户端上报 `AA\n\n\nBB\nCC` → `…\n\nBB\nCC` → `…\n\n\nBB\nCC`
    （5 / 6 / 7 行），**每次回车都落在光标处、文档单调增长、无 `value` 补丁**
  - 随后打字 `9`：落在空白行中间（`AA\n\n\n\n9\nBB\nCC`），**不再跑到末尾**

#### 顺手沉淀（探针方法论，已写进技能）

1. **插桩必须先证明"它真的被调用了"**：`views/line_view.py` 顶部是
   `from views.code_block import render_code_block as _render_code_block`
   ——**导入期绑定**的别名。探针改 `code_block.render_code_block` 完全没有效果，
   于是 `CHANGE/FOCUS/SEL` 日志一条都没有，连续两轮被误读成"那些回调没触发"。
   规则：包装函数里留一行无条件哨兵日志，grep 不到就别信后面的结论。
2. **"有没有打扰客户端"只能看补丁**，且补丁条目是
   `[Operation, <路径节点号>, "<属性>", <值>]`（路径编码进共享路径表，
   第二个元素**不是控件 id**，跨消息不可比）。这条只在协议层能验。
3. **先跑进程内再上真机**：无传输 `Session` 的渲染夹具**照样收到出站消息**，
   补丁完全可以在没有前端时断言；真机只用来确认"客户端真的按预期动了"。
   本轮在真机上试了三轮之后才想到该这么做，绕了远路。

### 2026-09-29 代码块：桌面编辑器级交互强化（进得去 / 出得来 / 选得对）

诉求原文：「整体强化对代码块功能的支持，提升交互体验，要求交互符合桌面编辑器直觉，
样式高级，性能流畅。比如避免跨行选中时会异常连带选中行号，支持按上下左右时光标从
代码块内、外之间合理移动。」两个"比如"是硬指标，其余按桌面编辑器直觉补齐。

改了 8 处，其中 4 处是**真机可达的缺陷**（不是新特性），每处都写明根因与判据。
所有守卫都做了**变异验证**：逐条破坏被守护的那行代码，确认对应用例真的会红
（见 `.workbuddy/probe/mutation_check.py`，**14/14 全部被杀死**）。

#### ① 跨行选中不再连带行号（诉求明确点名）

- **根因**：行号格子用的是普通 `ft.Text`。`selectable=False` **摘不出外层
  `SelectionArea`** —— 它只是"不可交互选择"，不是"不参与外层的选择区"。
  加一个 6 变体探针（同一个 `SelectionArea` 里并排 6 种行号写法的格子，
  真实拖拽注入，`SelectionArea.on_change` 载荷全部落盘）实测：

  | 行号写成什么 | 跨行拖选时会被连带选中？ |
  |---|---|
  | `ft.Text(...)`（默认 / `selectable=False`） | **是**（缺陷本身） |
  | `selectable=True` | 否 |
  | `selectable=True, enable_interactive_selection=False` | 否 |
  | `ft.canvas.Text`（CustomPaint） | 否（需自己管绘制与裁剪） |
  | 内嵌 `ft.SelectionArea` | 否 |

- **修复**：`selectable=True, enable_interactive_selection=False`。选它而不是
  canvas 版：视觉渲染与普通 `ft.Text` 完全一致，改动只有一行，不必承担自绘的
  字距/裁剪/主题取色维护成本
- **真机端到端复核**（完整 App，不是控件级探针）：文档放两行 64 字符纯字母代码
  （**不含任何数字**），跨行拖选后选区文本 `len=67 digits=''` —— "选区里出现数字"
  等价于"行号被连带选中"，判据无歧义

#### ② 方向键「外 → 内」：光标进入相邻代码块（诉求明确点名）

- **根因**：`handle_code_exit` 一直负责"内 → 外"，反向缺失 —— `_move_vline` 遇到
  围栏块一律**跳过**，于是"段落 → 代码块 → 段落"这种最常见结构里 ↑/↓ 会直接
  穿过代码块，用户只能用手去点
- **修复**：`_move_vline` 新增两个分支，目标行是**相邻**代码块时改为进入编辑态：
  ↓ 落正文首行行首（偏移 0）、↑ 落正文末行行尾（偏移 `len(segments[0].text)`）。
  发起方只算"目标行 + 目标偏移"交出去，进入编辑态由组件自己完成（组件内部状态
  不该被外部直接改）
- **偏移必须取"正文长度"而不是 `line.raw`**：`raw` 含 ``` 围栏标记，用它会让 ↑ 进入
  时光标落到围栏标记之后（围栏外的空行）。已用变异验证锁死
- 其它岛屿类型（公式 / 表格 / TOC / FRONTMATTER）**仍然跳过** —— 本次只动代码块，
  不顺手改变它们的既有导航手感

#### ③ 方向键「内 → 外」：加固既有跳出路径

- 跳出时分行原本读的是**编辑框控件上的 `value`**。flet 不会把客户端输入回写进
  控件属性，那个值是**上一个渲染周期**的，用它分行会拿到偏旧的行结构
- 改为以**文档**为唯一真相（`line.segments[0].text`），与进入侧同源

#### ④ 修掉「幽灵进入编辑态」（真机可达，本轮发现）

- **根因**：进入请求原先是"只增序号 + 组件自己记已消费序号"。但组件一旦被**重建**，
  它自己的标记也跟着重生 —— 而编辑器只物化视口附近的行（`window`），滚出视口的行
  其控件会被卸载。于是：目标行带着永不作废的非 0 序号滚回来重建时，挂载期 effect
  拿同一个序号**再消费一次**，代码块自己跳进编辑态并抢走焦点。用户视角是
  "我什么都没点，它自己开始编辑了"
- **修复**：请求的生命周期只能由**持有它的那一层**管。父层在兑现后立刻把请求置
  `None`（`_code_enter_after_consumed`：行号相符才清，晚到的回报不误伤后来发出的
  新请求；不相符时**原样返回同一对象**，调用方据此跳过 `set_state`，不做无意义
  重渲染）；渲染期再把 `None` 翻译成 `(0, None)`（`_render.code_enter_props`）。
  两道一起才成立，各自有独立单测
- 组件侧不再自己记"已消费序号"：那个标记**拦不住重建路径**，留着只会让测试误以为
  已经覆盖

#### ⑤ Esc 退出编辑态

- 在组件内嵌的 `KeyboardListener` 里处理（Tab 缩进本来就走这条链路，可达性已被
  既有测试覆盖），不新增全局动作、不把 `is_editing` 暴露给编辑器
- 只退出编辑态，**不动文档**（单独一条用例锁死）

#### ⑥ 代码块跨行复制能还原出换行

- **根因**：Flutter 的 `SelectionArea` 跨行拼接时**不插换行**，而代码块是多行文本
  挤在**一个** `Line` 里 → 复制出来是"无换行拼接"，`match_text_to_selections`
  在文档行文本里**必然匹配不到**（文档侧那行是带 `\n` 的）
- **修复**：新增 `_match_on_projection` —— 把文档文本**去掉换行**做成投影串，
  在投影上定位，再把命中位置映射回 (行, 偏移)；重建时按原行结构填回换行
- **歧义保护**：同一段文本在投影里出现多次时**不敢猜**，直接返回 `{}`
  （退化为改动前的行为，而不是复制错内容）

#### ⑦ 渲染期翻译抽成纯函数

- `code_enter_props(state, li) -> (序号, 偏移)`：把"只有目标行拿到非 0 序号"
  （否则逐行击穿 `ft.memo`，一次方向键重渲染整个代码块的全部高亮 span）与
  "已作废的请求必须翻译成 `(0, None)`"两条规则从内联表达式提成可单测的纯函数

#### ⑧ 样式（全部**静态**，无 `on_hover`）

- 行号列加分隔竖线；**编辑态光标所在逻辑行**的行号提亮（加粗 + 链接色 + 淡底）
- 头部与代码体之间加分隔线；语言选择器做成胶囊（带底色 + 悬停层）
- 复制成功时按钮短暂转绿底；折叠态左侧加强调条
- **为什么刻意不做 hover 效果**：`on_hover` 里 `set_state` 会重渲染整块 ——
  大代码块的几十上百个高亮 span 全部重建。样式一律走静态属性，性能优先

#### 测试与验证

- `tests/harness.py` 修正一处**与真机语义不符**的地方：挂载期 effect 原先只跑
  `deps == []` 的，而 flet 真机在 `did_mount()` 时**不论 deps 一律执行**
  （`_run_mount_effects` 的源码注释就是 "all effects are running on mount"）。
  修正后每个组件级测试都更贴近真机，不只是让新增用例变绿
- 新增 `tests/test_navigation_code_enter.py`（10 项：↓/↑ 进入、偏移取正文长度、
  软换行行内不误进、非相邻代码块仍跳过、其它岛屿仍跳过、文档边界退化、
  请求生命周期 3 项、渲染期翻译 3 项）；`tests/test_code_block_native.py` 新增
  10 项（行号摘出选区 / 分隔线 / Esc 两条 / 进入请求四条 / 行号高亮两条）；
  `tests/test_selection_ops.py` 新增 4 项（跨行复制、部分复制、跨段落、歧义）
- 全量 **1686 通过 / 0 失败**；改动文件 ruff 无新增问题（余下为此前基线既有）
- **真机证据**（`.workbuddy/probe/`，全部真实键鼠注入 + 截图，不靠"看起来变了"）：
  - 跨行拖选：`SELAREA len=67 digits=''`（0 个数字 ✓）
  - ↓↓ 进代码块：状态栏 `行 3 列 1`，且截图里**行号 1 的格子有高亮底**（行号高亮只在
    编辑态出现）；随后打一个 `Z` 落在代码正文**最前面**（`ZAAAA…`），文本输入也进了
    该编辑框 —— 即"光标确实落在正文首行偏移 0"

#### 顺手沉淀（探针方法论，值得复用）

真机探针第一版把 `log()`（含 `flush` 的同步文件 I/O）直接挂在 `_render_code_block`
里，而代码块一次交互会触发十几次渲染 —— 应用被拖到停在 "Working…" 白屏，之后注入的
按键**全部落空**，读出来的是探针自己的扰动。教训：**凡是往渲染热路径里插日志的探针，
必须先算清"这一秒会被打印多少次"**；改成"三元组翻转才记一行"后量级从几十条降到个位数。
另外两点本机限制已记入技能：`SendInput` 的 Ctrl 修饰位不被 Flutter 认作按下
（`ctrl+/` 注入进去是裸 `/` 字符），以及键盘注入对窗口激活态比鼠标更敏感 ——
所以探针里要**先在应用侧记录按键是否到达分发器**，才能把"没反应"拆成
"注入失败"与"逻辑没走"两种完全不同的原因。

### 2026-09-28 代码块：改用随包等宽中日韩字体；修复「点哪都跳到代码块末尾」

诉求原文：①「代码块字体使用：`assets\fonts\NotoSansMonoCJKsc-Regular.otf`」；
②「优化对代码块的支持，避免点击代码块区域时光标异常置于代码块末端（需要落于鼠标
实际点击的合理区域）」。两件事都在 `views/code_block.py` 这一条渲染路径上，
故合并为一条记录。

#### ① 字体：`Consolas` → 随包分发的 Noto Sans Mono CJK SC

- **问题**：代码块此前用 `FONT_MONO = "Consolas"`。Consolas **不含 CJK 字形**，
  行内中文注释必须走字体回退 —— 回退字形不参与等宽栅格，**列对齐被破坏**，
  且回退字体行盒更高，叠加层光标随之纵向漂移（与本文件 09-18 那条同一族根因）
- **修复**：`styles.FONT_MONO = "NotoSansMonoCJKsc"`，字体随包分发并在 `main.py`
  的 `page.fonts` 注册。该字体 upem=1000 下**拉丁恒 0.5em、CJK 恒 1.0em**，
  是严格 2:1 的等宽栅格，中文注释不再触发回退、也不再破坏列对齐
- **同时修掉一个测量层错路由（不然换了字体也白换）**：`utils/text_layout` 的
  CJK 回退分支此前判据是 `font_family == FONT_MAIN` —— 只要文本含中文就**一律**
  改用比例字体（Alibaba）测量，即使调用方明明传的是等宽字体。于是"渲染用 Noto、
  测量用 Alibaba"：中文 15.744px/字 对 16.0px/字，**每字差 0.256px**，长行折行点
  与光标随字数线性漂移。判据改为"该字体文件**自身是否含 CJK 字形**"
  （`_font_covers_cjk()` 用 HarfBuzz `get_nominal_glyph` 探测并缓存），
  换任何含 CJK 的等宽字体都能自动走对分支
- 测试：`tests/test_text_layout.py` 新增 6 项（等宽拉丁严格半宽 / 等宽 CJK 全宽且
  字体真的含 CJK 字形 / 含 CJK 的等宽字体**不得**被路由到比例主字体 / `styles` 与
  `text_layout` 的字体常量必须一致 / 每个注册字体族都要有可测量的字体文件 /
  等宽字体文件不得是系统字体）；全量 **1630 通过**

#### ② 点击定位：光标落在鼠标点击处，而不是代码块末尾

- **问题**：点击代码块任意位置进入编辑态，光标**总在代码块最后一行**（点第 3 行也
  跳到末尾），鼠标无法定位到想改的那一行
- **根因 A（坐标根本没到手）**：行级点击容器绑的是 `Container.on_click`，而它的
  声明是 `ControlEventHandler` → 回调收到的是 **`ControlEvent`**（只有
  `name`/`data`/`control`/`page`），**没有 `local_position`**；带坐标的是
  `on_tap_down: EventHandler[TapEvent]`。真机探针实测确认：
  `EVT.on_click type=Event local=None` —— 行容器**确实收到了事件，但拿不到坐标**，
  映射没有输入，只能退化为"进入编辑态"
- **根因 B（光标被聚焦覆盖）**：即使把映射结果作为 `selection` 随**挂载当次**渲染
  下发，Flutter 在本帧末尾给编辑框聚焦时**会把光标重置到文末**。真机探针实测：
  `TF selection=base_offset=14`（确实发给了客户端）→ 客户端回报 `SEL base=38`
- **修复**：
  - 位置与动作**分成两个 handler**：`on_tap_down` → `_record_tap` 只把
    `(行号, x, y)` 写进 `tap_pos_ref` 快照；`on_click` → `_click_row` 取快照算偏移、
    派发 `selection`、进编辑态。拆开的额外收益：`on_tap_down` 在"按下后被判为拖动"
    时也会触发，若在那里直接进编辑态，**在代码块上拖动滚动文档就会误入编辑**，
    而 `on_click` 只在真正的点击（抬起且未被取消）时触发，语义正好
  - 光标**改在聚焦之后补发**：新增 `edit_focused` 状态，挂载当次 `selection` 留空，
    `on_focus` 触发第二次渲染时才作为**属性更新**下发。这条"更新到已聚焦编辑框"
    的路径是既有能力 —— Tab 缩进（`_apply_indent_edit` → `set_tab_epoch`）本来就走它
- **真机探针实测（三组，`_caret_offset_in_code` / TextField / 选区全部落盘）**：

  | 点击（逻辑客户区坐标） | 命中行 | 映射结果 | 客户端最终光标 |
  |---|---|---|---|
  | `(60, 88)` 第 3 行行首+2 字 | row=2 | `off=14` | **`SEL base=14`** ✅ |
  | `(76, 112)` 第 4 行缩进内 | row=3 | `off=27` | **`SEL base=27`** ✅ |
  | `(300, 112)` 第 4 行行尾之外 | row=3 | `off=38` | **`SEL base=38`** ✅ |

  即"点哪落哪"，且"超出该行右端落在**该行**末尾"（不是代码块末尾）
- 测试：`tests/test_code_block_native.py` 新增 4 项（tap_down→click 全链路 +
  两段式下发 / 仅 tap_down 不进编辑态（拖动安全）/ 光标只在聚焦后下发 /
  过期快照不被另一行误用），并把既有 `_tap_row` 改为复现**真实事件序列**
  （坐标只喂 `on_tap_down`，`on_click` 只给无坐标事件）、`_enter_edit` 复现
  "进入编辑态即取得焦点"。两个新增守护均做过**变异验证**：去掉 `on_tap_down`
  挂 10 项失败、取消两段式 8 项失败；`views/code_block.py` ruff 全绿，全量 **1653 通过**


### 2026-09-20 Git 版本管理：完整对标 VS Code 内置源代码管理

诉求原文：「为现有文档编辑器完整集成 Git 版本管理模块，严格对标 VS Code 内置 Git
功能……更改文件管理 / 内容更新与同步 / Git 历史记录 / 配套体验 / 技术约束」。

**分层**：命令层 `services/git/`（新增 6 个模块）→ 装配层 `app/_git_controller.py`（41 个
装配槽）→ 视图层 `views/git_panel.py` / `git_diff.py` / `git_branch_menu.py` / `git_widgets.py`。
原有编辑器链路（标签模型 / 脏状态 / 关闭确认 / 自动保存 / 光标）**一行未改**。

- **命令层独立封装**（`services/git/`）：
  - `runner.py`：`find_git_executable()` + `GitRunner`（非交互 env `GIT_TERMINAL_PROMPT=0`、
    `DEFAULT_TIMEOUT=20s`、网络操作 `NETWORK_TIMEOUT=180s`、stdout/stderr 分离、`ok` 判定）。
  - `errors.py`：`GitError` 基类 + 9 个子类（未装 Git / 非仓库 / 权限 / 网络 / 认证 / 冲突 /
    仓库损坏 / 超时 / 命令失败），`classify_error` 按**固定优先级**（认证 → 网络 → 损坏 →
    非仓库 → 权限 → 冲突）匹配，另给 `friendly_message` / `friendly_hint`（用户可读 + 修复建议）。
  - `porcelain.py`：`git status --porcelain=v2 -z`、`git log`（内嵌 `\x1f`/`\x1e` 分隔符，
    一次拿全短哈希 / 作者 / 时间 / 摘要 / 父提交 / refs）、分支列表解析。
  - `difftext.py`：统一 diff 解析（hunk 归属、行号）、分栏行装配 `build_split_rows`、
    新增文件合成 diff、二进制探测、冲突标记扫描；`MAX_DIFF_LINES=12000` 上限保护。
  - `repository.py`：`GitRepository`（status / branches / log 分页 / 提交详情 / 工作区与
    历史 diff / stage / unstage / discard_* / delete_untracked / unstage_and_delete / commit /
    undo_last_commit（`reset --mixed`）/ fetch / pull / push（含 `--force-with-lease`）/
    switch / create / delete / merge / abort_merge / abort_rebase / conflict_markers / init）
    + 按仓库根缓存的 `GitService`。
- **侧边栏 Git 面板**（`views/git_panel.py`）：活动栏图标（带变更数角标）打开；「暂存的更改 /
  更改」两个可折叠分区，原生状态字母 + 颜色（`styles.git_status_color()`）；分区标题栏
  「全部暂存 / 全部取消暂存 / 丢弃所有工作区更改」，单文件行「暂存 / 取消暂存 / 丢弃」；
  文件名过滤；顶部多行提交框 + 两个提交按钮 + 「提交后自动推送」开关 + Fetch/Pull/Push +
  领先/落后计数；非仓库时给「初始化仓库」，未装 Git 时给「重新检测」。
- **内嵌差异视图**（`views/git_diff.py`）：覆盖式面板（挂在根 `Stack`，不占标签、不动文档状态），
  行级增删高亮 + 行号栏 + 统一/分栏切换（结果持久化到 `settings.git_diff_mode`）；点击行号
  跳到编辑器对应行。**三层性能保护**：解析层 `MAX_DIFF_LINES`、渲染预算（首屏 2000 行、
  滚动按需 +3000）、`ListView(build_controls_on_demand=True, item_extent=20)` 虚拟化。
- **分支面板**（`views/git_branch_menu.py`）：本地/远端分组、当前分支置顶、过滤、新建输入框、
  切换 / 合并 / 删除（删除走二次确认）。
- **历史记录**：倒序提交列表（短哈希 / 作者 / 相对时间 / 摘要）→ 点击展开变更文件 → 单文件
  历史 diff；按作者 / 关键词 / 文件名筛选；分页 `DEFAULT_PAGE_SIZE=50`（`git_history_page_size`
  可配，上限 500）。标签右键与文件树右键新增「查看文件历史」。
- **状态栏 / 活动栏**：状态栏新增 Git 段（分支 chip、`↑/↓` 领先落后、待提交计数、合并/变基
  警示），点击分支开分支列表、点击计数开面板；活动栏「源代码管理」图标带变更数角标（>99 显示
  `99+`）；全局菜单新增「Git」组。
- **提交框快捷键的焦点域解法**：`Ctrl+Enter` / `Ctrl+Shift+Enter` 在编辑器里是「切换原文模式」，
  在提交框里必须是「提交」。做法是新增**具名焦点域** `views/native_scope.DOMAIN_GIT_COMMIT`
  + `KeyDispatcher._handle_git_commit_box`（在外来输入域门控**之前**消费），并**刻意不登记**
  全局默认键位——登记就会被并进 `_global_targets()`，在编辑器里抢走 `Ctrl+Enter`。
- **真实缺陷修复（写集成测试时发现，非本次新引入）**：
  1. `丢弃所有工作区更改` 不删未跟踪文件：原实现调 `unstage_and_delete(["."])`，而
     `abspath(".")` 是目录、`os.path.isfile` 判定为假 → 一个文件都没删。改为按状态条目
     **三分支**（已跟踪 → `discard_working`；未跟踪 → `delete_untracked`；已暂存的新增 →
     `unstage_and_delete`），并明确「丢弃所有」只覆盖它所在的分区（不动已暂存内容）。
  2. 「单文件历史」把仓库外的文件当成仓库内文件：`os.path.relpath` 对仓库外路径**不会抛错**，
     原来的 `try/except` 判边界全部漏判 → 改用 `GitRepository.contains()`。
  3. 打开 Git 面板不刷新（活动栏入口只切面板）：保存文件不递增 `fs_version`，面板可能停在
     上一次快照。`open_panel()` 与活动栏 `git` 分支现在都触发一次刷新（控制器内 0.12s 去抖）。
- **自动刷新**：App 新增 `use_effect`，依赖 `workspace_folder 设置 + fs_version + 各标签脏标记
  元组`——打开文件夹 / 换工作区 / 文件增删改 / 文档保存后自动重探仓库并刷新；脏标记只翻转一次，
  不会每次击键触发 git 子进程。
- **测试**：`tests/test_git_controller.py`（23 项，真实临时仓库 + 「手动泵」假页面把异步任务
  变成确定性执行：探测 / 降级 / 暂存提交撤销闭环 / 丢弃三分支 / 差异视图与行号跳转 / Escape
  逐层关闭 / 面板入口 / 历史筛选 / 分支增删切 / 无远端推送的失败上报）；`tests/test_git_render.py`
  （7 项，真实 App 渲染树：面板与 props 齐备 / 非 Git 面板不渲染 / 覆盖层已挂载且默认隐藏 /
  状态栏回调已接线 / 活动栏按钮开面板与收起面板 / 全局菜单 Git 组）；`tests/test_key_bindings.py`
  追加 10 项（面板快捷键在编辑焦点与外来输入域都生效、提交框焦点域内 `Ctrl+Enter` /
  `Ctrl+Shift+Enter` 分别提交暂存区与全部、匿名外来域与编辑器里 `Ctrl+Enter` 均不触发提交、
  提交快捷键可自定义、Escape 的覆盖层优先与返回 False 时继续走编辑器路径、修饰键 Escape 不被吃）。
  连同 `services/git/` 的 97 项服务层测试（`test_git_porcelain` 18 / `test_git_difftext` 13 /
  `test_git_errors` 24 / `test_git_repository` 42），本模块共 **137 项**。
  另修掉装配守护测试的两处假警报：`test_app_wiring.py` 原来把**嵌套辅助函数**（如
  `_filters()`）返回的字典也当成控制器装配槽，导致 `author` / `keyword` / `path` 被误判为
  「AppContext 缺失字段」；改为只收集控制器**顶层** return 的字典键。
- 全量基线：**1629 collected**（此前 1492，净增 137 = 新增测试数）。受限会话下
  `test_first_run_sample.py` 两项与若干 `tmp_path` 类夹具报错属环境性（宿主删除守卫 / 临时目录），
  单独重跑全部通过。

### 2026-09-19 设置面板：固定关闭按钮 / 分组卡片排版 / 快捷键改动标记 / 新增「关于」页

诉求：「右上角关闭按钮不随滚动条滚动；整体更和谐、美观、精致；快捷键分类相对默认有修改的要标记；
增加关于（版本、联系邮箱、官方社群、用户手册）」。

- **关闭按钮固定（结构保证，不是视觉补丁）**：改前头部（标题 + 关闭按钮）本身就在滚动 `Column`
  里，快捷键页近百行，往下滚一点关闭按钮就滚出视口，用户必须滚回顶部才能关窗。现在对话框右列是
  `[固定头部, 分隔线, 唯一滚动区]`，头部与分隔线在滚动区**之外**——关闭按钮在物理上不可能随内容移动。
- **顺带修掉一个真机才暴露的真 bug**：拆掉快捷键页原有的「内层滚动」后，外层列漏写 `expand=True`
  → 该列按内容取高，内层滚动列拿不到**有界高度**：内容被卡片裁掉**且滚轮完全无效**（真机实测滚
  6 次内容零位移）。父级 `Row` 的交叉轴约束是「至多 740」，只有 `expand` 才把它变成紧约束。
  修复：外层列与内层滚动列都显式 `expand=True`。
- **单层滚动**：五个 tab 的内容统一由右列这一个滚动区承载，不再有嵌套滚动条（嵌套滚动条既难用
  又难对齐滚动位置）。
- **排版重做**：设置项从「裸 `Text` + `Divider` 平铺」改为**语义分组卡片**（细边框 + 圆角 +
  可选标题/说明），卡片间距统一 `Spacing.XXL`；新增统一行工厂 `_switch_row` / `_slider_row` /
  `_dropdown_row` / `_value_row`，标签列与数值列定宽，**各行左右边缘对齐**；新增小圆角角标
  `_badge`。侧栏导航项改为**整行可点**（改前把 `TextButton` 嵌在 `Container` 里，只有文字那
  一点能点，行内其余位置点不动）。
- **图标按钮统一为定尺寸 `Container(ink=True)`**：全部撤掉 `ft.IconButton`（Material 固有高 40，
  `visual_density=COMPACT` 也只降到 32，压内边距无效），与顶栏 / 状态栏同一惯例。
- **快捷键「已修改」标记**：以 `ACTION_REGISTRY` 的 `default` 为基准逐项比对，偏离默认的动作名旁
  打**已修改**角标，清空绑定的打**已清空**（红色）；每个分类标题汇总「N 项已调整」；顶部概览条
  给出「已调整 N 项 / 共 M 项」。**比对前先 `normalize`**——否则 `ctrl+comma` 与 `ctrl+,` 这类
  等价写法会被误判成「已修改」（有别名 / 等价拼写用例守护）。另加「只看已修改」开关（面板内部
  `use_state`，不引入 App 级状态）。被清空的项键位框显示**未绑定**而非回退显示默认键（否则
  「已清空」角标旁边写着 `Ctrl+S`，自相矛盾），默认键改在说明行以「默认 Ctrl+S」给出。
- **新增「关于」页**（替换原先占位的「高级」tab）：版本 / 运行环境 / 作者 / 开源许可 + 联系邮箱 /
  官方社群 / 用户手册 + 相关链接；每行提供**复制**与**在浏览器中打开**，邮箱行自动转 `mailto:`。
- **新增 `config/app_meta.py`（应用身份与外链的唯一来源）**：版本走 `importlib.metadata.version`，
  源码直跑时回退 `_FALLBACK_VERSION`；名称 / 标语 / 作者 / 许可与 5 个外链常量集中一处，
  「关于」页与全局「帮助」菜单**共用同一来源**——外链一旦分散，没有任何测试能发现两处不一致。
  `views/global_menu.py` 里 6 个硬编码 URL 已改为引用它。
- **修正**：`app/_settings_controller.py` 的 `reset_shortcuts()` 原本会跳到已删除的 `"advanced"`
  tab（静默落到编辑 tab），改为跳 `"shortcuts"`。
- 新增 `tests/test_settings_dialog.py`（31 项）：关闭按钮在滚动区之外（**对五个 tab 参数化**）+
  正文在滚动区之内 + 全窗只有一个滚动容器；改动标记（等价拼写不标记 / 别名不标记 / 清空 /
  只看已修改过滤 / 分类分组）；关于页必备行与取值来自 `app_meta`；邮箱 `mailto:` 与社群外链打开；
  版本复制；tab 定义一致性；每个 tab 都能渲染出自己的说明；代码中不再引用已删除的 `advanced` tab。
- 变异验证：分别把关闭按钮挪回滚动区、去掉改动标记逻辑，对应护栏测试各自精确失败一次，
  证明断言不是恒真。
- 全量回归：**1492 passed**（较设置面板改动前 1461 净增 31，即新增测试数，无回归）。
  注：受限环境下 `tmp_path` 类用例偶发 `PermissionError`，且宿主删除守卫会对测试内的批量删除
  抛 `SystemExit(1)` —— 均为环境性，与应用代码无关。
- 真机验证（`_probe_drive2.py` 驱动真实窗口）：内容区发生滚动的那次运行里，**关闭按钮区与头部区
  逐像素全等**（`close diff=None head diff=None`），且内容无卡死假死、`ScrollMode` 生效。
  注：本会话的 OS 级输入注入不稳定（同参数时灵时不灵），该结论取自确实注入成功的那一次运行。

### 2026-09-19 可观测性：日志与崩溃现场（卡顿 / 报错 / 未响应可定位）

诉求：「优化日志功能，保证在异常（卡顿、报错、未响应等）时 Agent/人工能通过日志定位问题」。
改前项目**零日志**（0 处 `logging` 调用）却有 **187 处 except**，其中 **57 处纯静默
`pass`**——任何异常发生时既无痕迹也无现场，只能靠反复复现与逐段注释代码二分。

- **基础设施（两个新模块，纯标准库、刻意不依赖项目内任何模块以便最早安装）**：
  - `utils/log.py`（约 550 行）：`RotatingFileHandler` 分级轮转；**`QueueHandler`
    + 后台 `QueueListener`** —— 调用方只 `put_nowait` 入队（O(1)，不阻塞 UI 线程），
    写盘在监听线程；`setup()` 幂等（root 已有 handler 时自动 no-op，与 flet 自带的
    env 日志配置互不打架，装不上时降级 stderr 而不拖垮应用）。位置按
    `CS_TEXT_LOG_DIR` > 开发态项目内 `logs/` > 平台标准目录 解析，启动首行打印会话头。
  - `utils/diagnostics.py`（约 300 行）：`mark()` 操作时间线（有界 `deque`，内存里留
    最近 64 个动作）、`timed()` 慢操作检测、`beat()` + **卡顿看门狗**（`freeze_s=5.0`）、
    `snapshot()` 手动现场。
- **全局异常钩子全覆盖**：`sys.excepthook`（主线程未捕获）、`threading.excepthook`
  （子线程）、`sys.unraisablehook`（析构期异常）、asyncio `loop.set_exception_handler`、
  `page.on_error`（flet 层）。
- **关键补漏：`page.run_task` 的异常原本无现场**。真机验证发现 flet 把协程异常
  `raise` 在 `concurrent.futures` 的完成回调里——该模块只打一行 ERROR、不写现场文件、
  logger 名字也不含 crash，而这是本项目最常用的异步入口（打开 / 保存 / 导出 / 自动保存
  全走它）。修复：`attach_flet` 幂等包装 `page.run_task`，失败时经 `_report_task_failure`
  补写 `crash-*-task.log`。**这是本轮最实质的收益**。
- **崩溃现场文件 `crash-*.log`**：`crash_snapshot()` **同步直写**（不走队列——崩溃路径
  上监听线程可能已经死了，同步才留得住），内容 = 中文标题首行 + 完整 traceback +
  **时间线（带 `+delta` 增量毫秒）** + **`sys._current_frames()` 全线程栈**（主线程置首）。
  文件名纯 ASCII（中文标题进文件内首行），同秒多次触发由 `_unique_path()` 防覆盖。
- **现场文件保留上限（`CRASH_KEEP = 50`）**：`app.log` 有 `RotatingFileHandler` 兜底，
  但现场文件为了不互相覆盖是**每次一个新名字**，天生不受轮转约束——不裁剪的话，
  崩溃循环（心跳 / 看门狗 / 自动保存循环里周期性抛错）能在几分钟内产出上千份文件
  写满磁盘。现在每次写现场后 + 每次启动各裁一次，只留最新 50 份；清理自身全程
  吞异常（绝不把异常带进崩溃路径）。这也顺手激活了此前**定义却从未被使用**的
  `CRASH_GLOB` 常量。
- **静默点补日志**：`app/_file_io_ops.py`(11 处)、`app/_backup_controller.py`、
  `services/backup.py`、`services/recovery.py`、`config/settings.py`、`views/status_bar.py`
  的静默 `pass` 按性质分级留痕；打开 / 导出 / 读取解析 / 备份循环等关键路径包 `timed()`。
  原有刻意的容错语义（自动保存失败不阻塞切标签等）保留，只补痕迹。新增设置项
  `log_level`（默认 `INFO`，环境变量 `CS_TEXT_LOG_LEVEL` 优先于设置项）。
- **真机端到端验证，三类异常全部定位成功**：
  - 报错：`logs/crash-20260919-150335-task.log`，含「异步任务异常 · _boom_async」+
    完整 traceback + 时间线 + 全线程栈；
  - 卡顿：`logs/crash-20260919-150341-freeze.log`，判定「界面无响应 5.1s」，
    **主线程栈精确停在探针注入的 `time.sleep(7)` 那一行**，恢复后记「约 7.7s」；
  - 启动：`logs/app.log` 首行会话头（版本 / pid / cwd / 日志路径）完整。
- 新增 `tests/test_logging.py`（32 项）：`setup` 幂等、目录与级别解析、env 优先、
  钩子落现场、崩溃文件含 traceback + 时间线 + 线程栈、时间线有界、`timed` 慢/极慢/失败、
  看门狗 freeze → recovery → 静默（同次不刷屏）、`snapshot`、现场文件裁剪（含启动期
  与写后两个触发点、最新一份绝不被删、目录不存在时安静返回）。夹具隔离宿主 logging 状态。
- 变异验证：分别移除「写后裁剪」与「启动裁剪」两处调用，对应测试各自精确失败一次
  （`1 failed`），证明护栏不是恒真断言。
- 另一处顺带修正：`_prune_crash_files` 的 `keep` 曾写成默认参数 `keep: int = CRASH_KEEP`
  ——默认参数在**函数定义时**求值，运行期调常量或 monkeypatch 都不会生效，已改为
  `keep: int | None = None` + 调用时读取。
- 全量回归：**1461 passed**（较改动前 1429 净增 32，即新增测试数，无回归）。

### 2026-09-19 视觉：大纲文字色与编辑区标题逐级对应

诉求：「优化大纲内容显示，文字与编辑区标题颜色保持对应」。改前侧栏大纲与文档内
`[toc]` 卡片的条目文字**都是同一种正文色**（`c.text` / `#1F2329`），级别只体现在
左侧 3px 色条上——在侧栏扫到一条时，无法凭颜色认回正文里对应的是哪一级标题。

- **改法（同源而非同值）**：新增 `styles.heading_text_color(level, c)` 作为**标题
  文字色的唯一取色口**；编辑区（`views/segment_view.py` 3 处 + `views/rendered_line.py`
  1 处）、侧栏大纲（`views/toc.py`）、文档内 `[toc]` 卡片（`views/line_view.py`）
  共 6 处统一改走它。于是「大纲这一条 ↔ 正文那行标题」颜色一致由**同源**保证，
  不靠两边各自维护对照表；亮/暗主题各自的六级色阶仍由 `Colors.heading_colors`
  提供，切主题时六处一起变。
- **色条与文字同色**：色条不再单独取色（原来 `.get(level, c.muted)`，与文字是两套
  回退值），现在就是同一颜色的短竖线强调。
- **字重同序**：新增 `styles.outline_heading_weight(level)` —— 编辑区字重**整体降
  一档**（800→700→…→500→400）。编辑区那套字重是按 30→15px 字号设计的，大纲条目
  只有 12px，照搬 W_800 会糊；降档后「大纲里的粗细顺序」与正文逐级一致，相邻级别
  仍差 ≥100（不产生同重级别）。原先「H1/H2 加粗、其余常规」的两档粗分法随之删除，
  两处调用点各写一遍的规则合并为一处。
- **真机复验**（真实 App + 六何级标题文档，`PrintWindow` 整窗抓屏 + 逐行墨迹取色，
  dpr=1.75）：大纲 7 条标题的最深色由清一色 `(31,35,41)` 变为
  `#1A4480` / `#2C7BE5` / `#0E7C66` / `#6B5B95` / `#B54708` / `#5C6573`（末条 H2 重复），
  与编辑区渲染出的 `c.heading_colors[level]` **逐级一致**；文档内 `[toc]` 卡片同步。
- 新增 `tests/test_outline_color.py`（13 项，亮/暗各半）锁定三条不变式：**颜色同源**
  （比对编辑区**真渲染输出** `raw_to_visible_spans`，不是「两边都读同一常量」的同义
  反复，故「把编辑区标题改个色」会立刻让它失败）、**字重逐级 -100**、**两处一致**
  （`[toc]` 卡片 == 侧栏大纲）。变异验证：把大纲文字色改回 `c.text`，6 项立刻失败。
- 功能零变化：布局、缩进、点击跳转、悬停与条目顺序均未改，只换取色来源。

### 2026-09-19 视觉：标签行与大纲头部等高，顶栏连成一条水平带

诉求：「标签行高度与大纲顶部高度保持一致，使整体视觉效果更协调」。改前真机实测
（`PrintWindow` 整窗抓屏 + 逐列行程编码）：标签行内容 44px、大纲头部内容 32px，
两条底边线相差 12px——编辑区与大纲列交界处有一条可见台阶，顶栏被切成两段。

- **根因**：标签行高度由**最高子项**决定，而关闭 / 「+」按钮原用 `ft.IconButton`
  ——Material 的最小点击区给它 40px 固有高（`visual_density=COMPACT` 也只降到 32），
  把标签行顶到 `40 + 上下 padding 2×2 = 44`；压内边距完全无效。与
  `views/code_block.py` 头部「顶部行过高」是同一款故障（其注释里已记录该结论）。
- **改法**：新增跨模块常量 `styles.TOPBAR_H = 32`（= 大纲头部的内容固有高），标签行与
  大纲头部都显式定高到它；标签行的图标按钮改为固定 22 见方的 `Container(ink=True)`
  （点击水波、悬停 tooltip 不变，只是不再有 Material 的 40px 下限）。
- **两处构造细节**：
  - 标签容器加 `height=TOPBAR_H` 后铺满整条顶栏，激活态背景**直达底边线**（与下方
    编辑区的「无缝连接」视觉保持）；
  - 底边线挂在定高内容带**之外**：`Container(height=H, border=bottom 1px)` 的总高
    **就是 H**（边线被算进 H 内，内容带只剩 H-1）。标签栏的边线本就加在内容带之外，
    大纲头部若把边线套在定高盒里就会差 1px（真机实测 33 vs 32），故大纲头部改为
    「定高内容带 + 外挂 1px 边线」。
- **真机复验**：标签行与大纲头部的内容带均 56 物理 px（dpr=1.75 → 32 逻辑 px），
  底边线**同为第 108 物理行（差值 0）**；标签标题、大纲标题、「+」按钮的墨迹中心
  同落在 `y=16`（内容带中线）；标签底色直达底边线、无缝隙；关闭按钮与「+」未被裁切。
- 新增 `tests/test_topbar_height.py`（9 项）锁定三条不变式：两处内容带定高同源、
  标签行内无 Material 固有尺寸控件（`IconButton`/`Dropdown`）、两列底边线共线
  （内容高 + 上下 padding + 边线宽三者相同）。对比标签（双文件名）一并覆盖。
- 功能零变化：标签点击 / 关闭 / 悬停显隐 / 右键菜单 / 新建按钮行为与改动前一致。

### 2026-09-19 性能：大文件打开提速 + 编辑重渲染 39.6ms → 4.5ms（功能不增不减）

用户提出两条相邻诉求——「加快大文件打开速度」与「保持功能不变，提高整体操作响应速度」。
两条诉求的根因同一：**Python 侧控件对象个数**。flet 的
`ListView.build_controls_on_demand` 只让 **Flutter 客户端**懒建 widget，Python 侧
`controls` 列表里的控件对象仍是全量构造的。实测 3 千行文档构造控件树约 2.4s，其中约
95% 花在 flet 内部的 `_configure_dataclass`（每个新增控件都要遍历它的 dataclass
字段子树）。所以只能靠「不构造视口外的行」来解决，分三步落地。

**优化 1 — 解析走快速构造器（打开大文件）**
- `models/document.py` 新增 `new_segment` / `new_line` / `new_document`：用
  `object.__new__` + `object.__setattr__` 直填字段，跳过 dataclass 构造与
  observable 逐字段通知；`segments` / `lines` 仍包装为 `ObservableList`，
  与常规构造的字段类型逐一对齐（编辑期赋值/替换语义完全不变）
- `parser/inline.py`、`parser/block.py` 的解析路径改走这三个构造器

**优化 2 — 行视图窗口化（打开大文件）**
- 只构造 `[0, hi)` 内的行，`hi` 随滚动/跳转按块外扩（`_WINDOW_INITIAL=160` /
  `_WINDOW_MARGIN=40` / `_WINDOW_CHUNK=120`，行数 ≤ `_WINDOW_ACTIVATE=200` 时不启用，
  小文档行为与旧版逐字一致）
- 表格是「连续 TABLE 行合并为单个 TableView」渲染的，窗口边界必须对齐到表格块边界
  （`_render._snap_window`），否则会渲染出只有后半截的表格
- 窗口上界单调不减（`window_hi_ref` 即时镜像防止同一帧重复扩窗）→ 视口上方永远是
  真实行，不出现估算误差导致的跳动
- 对比标签（`diff_marks` / `diff_gaps`）不窗口化：间隙高度不在行偏移前缀和里，
  窗口外的留白会算错总高

**优化 3 — 未构建区用 ListView padding，不用占位控件（编辑响应速度）**
这是本轮的关键修正。窗口化的第一版用「逐行等高占位容器」补齐未构建区，实测在真机上
**滚动范围严重退化**：
- 占位控件是**列表项**，而 `build_controls_on_demand` 下 Flutter 的 `maxScrollExtent`
  由 `SliverChildBuilderDelegate._extrapolateMaxScrollOffset` 外推
  （`已布局项总高 / 已布局项数 × 剩余项数`）——**只认"真正布局过"的那些项的高度**。
  占位容器落在布局窗口之外就永远不被计入 → 实测 1555 行文档 `max` 只有 4793
  （真值 ≈50000），**文档后 90% 滚不到**
- 单个大占位容器更差（永远在布局窗口外）；逐行占位虽能收敛到正确值，但项数 = 行数，
  等于没省下 diff 成本
- 改为 `ListView.padding`（`_render.line_padding()`）：padding 是**常量**，
  Flutter 无需布局即知高度、直接计入总高 → 项数 = 窗口行数

真机实测（真实 App，1750 行文档，逐段驱动滚动）：

| 指标 | 实测 |
|---|---|
| 首屏构建项数 | 138（窗口 162 行，表格合并为 1 项）—— 无任何填充项 |
| 首屏滚动范围 | `max=60482`（文档前缀总高 60302）；旧占位方案同规模只有 4793 |
| 滚到底 | `offset` 追平 `max=65302`，`padding` 归零，窗口覆盖 `(0,1750)` |
| 窗口外扩 | 162 → 408 → 758 → 1486 → 1750，全程单调不回缩 |
| 总高守恒 | `pad.bottom` 54744 → 46238 → 34178 → 9094 → 0，与窗口同步收缩 |

单次重渲染基准（1555 行文档）：

| 指标 | 全量构造 | 占位方案（v1） | padding 方案 |
|---|---|---|---|
| 列表项数 | 1555 | 1555 | **160** |
| 单次重渲染 | 39.58ms | 19.7ms | **4.46ms** |
| ├ build_line_controls | 1.85ms | — | 1.45ms |
| └ flet 控件树 diff | 17.46ms | 18.57ms | 2.47ms |

代价：窗口行的总高仍走同一条外推（平均高 × 项数），误差只作用在「窗口那几屏」上
（实测 <1% 文档总高，且随窗口增长自行收敛）；换来的是控件树 diff 成本与文档总行数解耦。

**测试**
- `tests/test_large_doc_open.py` 重写：删除占位断言，改为 padding 断言 ——
  `test_windowed_doc_has_no_filler_items`（列表项必须全是真实行/表视图）、
  `test_padding_equals_unbuilt_line_offset_span`（总高守恒，与被测代码共用
  `_build_offset_prefix` 同一把尺子）、`test_padding_shrinks_as_window_grows`、
  `test_padding_accounts_for_table_snapped_window`（表格边界对齐）、
  `test_small_doc_not_windowed`、`test_large_doc_first_paint_builds_only_window`、
  `test_scroll_extends_window_and_never_shrinks`、
  `test_scroll_to_end_materialises_all_and_clears_padding`、
  `test_diff_mode_is_not_windowed`
- 全量 `1407 passed`

### 2026-09-18 修复 Alt+Z 自动换行失效；清理幽灵快捷键；全局动作认两层自定义键位

**问题**：`Alt+Z` 切自动换行完全无反应（VSCode 约定、README 核心特性段与状态栏
tooltip 都这么写）。顺着这条线做了一次「注册 → 默认值 → 分发 → 文档」四方闭环梳理，
共暴露三类缺陷。

**缺陷 1 — `toggle_word_wrap` 键位漂移（用户报告的 BUG）**
- 实际绑定是 `Ctrl+Shift+R`，而 README 核心特性段 / 状态栏 tooltip
  「自动换行 (Alt+Z)」/ `_settings_controller.toggle_word_wrap` 文档串**三处都写 Alt+Z**，
  上下文菜单又写 `Ctrl+Shift+R` —— 四处说法不一，用户按的 `Alt+Z` **根本没有被绑定**
- 排除了"按键被吞"：`combo(evt("z", alt=True))` 输出 `alt+z` 完全正常
  （`Alt+T` 切主题、`Alt+C` 切任务一直是好的），确认是**未绑定**而非事件链路问题
- 修复：两层默认键统一为 `alt+z`（`DEFAULT_SHORTCUTS` / `ACTION_REGISTRY` /
  `_GLOBAL_ACTIONS` / `settings.json`），并同步菜单标签与 README 表格
- ⚠️ `settings.json` **必须同步**：`load_settings()` 深合并会让残留的旧键位
  永久覆盖新默认值（不同步则本机仍按 `Ctrl+Shift+R`）

**缺陷 2 — 11 个「幽灵动作」占据设置面板（有键位、无实现、无分发）**
- `delete_line`(Ctrl+Shift+D) / `copy_rich`(Ctrl+Shift+C) / `format_underline`(Ctrl+U) /
  `insert_image`(Ctrl+Shift+I) / `clear_format`(Ctrl+R)，以及无默认键的
  `format_h1` / `format_h2` / `format_h3` / `format_paragraph` / `format_quote` /
  `format_code_block` —— 全部只有注册表条目，**没有 `EditorActions` 实现、
  没有分发分支**。设置面板却为它们渲染「修改 / 恢复默认」按钮
- 上一次清理只删了 `DEFAULT_SHORTCUTS`，注册表与 `settings.json` 都还留着，
  于是面板照旧显示、`reset()` 还能把它们还原成"有键位的死项"
- 修复：三处同步移除；`ACTION_REGISTRY` 顶部写明「登记即必须接线」的不变量。
  上下文菜单里那几条 `disabled=True` 的占位项保留（本就是灰显的规划位）
- 标题级别（`Ctrl+0~6`）改由既有的「固定键盘（不可自定义）」提示说明

**缺陷 3 — 全局动作只认浏览层配置，编辑态的自定义键位被静默忽略**
- `_GLOBAL_ACTIONS` 里 23 个全局窗口级动作统一在 layer 判定**之前**执行，
  却只拿 `ShortcutManager.get("browse")` 做匹配。而设置面板对 `scope=both` 的动作
  会分别渲染浏览态 / 编辑态两行 —— 用户在**编辑态那行**改的键位一点用都没有
- 修复：新增 `KeyDispatcher._global_targets()`，目标键位取
  **浏览层 ∪ 编辑层 ∪ 表内默认**，并**剔除空串**
  （`matches("", "")` 为真，而纯修饰键事件的 combo 恰是空串，保留空键位会让
  动作在每次单按 Ctrl/Shift/Alt 时误触发）
- 两条路径（编辑器内 / 原生输入框内）共用该方法，行为保持一致

**顺带清理**
- 删除 `_handle_shortcuts` 中已被动作表覆盖的**死分支**（browse 的
  save / save_as / new / open_settings / focus_mode，edit 的 save / save_as）。
  这些分支里的硬编码兜底默认键（`focus_mode` 写 `"ctrl+k"`，实际是 `ctrl+shift+k`）
  正是「改键后行为不一致」的来源
- `toggle_split_editor` 补上 edit 层默认键（`Ctrl+\` 本就两层可用，注册表却只声明
  browse，导致设置面板编辑态那行显示「未绑定」）
- README 快捷键表全面校对：补 `Ctrl+Shift+V` 纯文本粘贴（两处缺失）、
  删除 5 个幽灵动作行、`Ctrl+Shift+R` → `Alt+Z`；「编辑态补充」一节改名为
  「其他固定键（不可自定义）」——原表把 `paste_plain` / `close_tab` / `Ctrl+\` /
  `toggle_raw` 等**已登记**的动作误列为「未登记」

**测试**
- 新增 `tests/test_shortcut_reachability.py`（15 条）：注册动作必须可分发、
  `DEFAULT_SHORTCUTS` 无孤儿键、registry 与默认值双向一致、同层无重复键、
  `Alt+Z` 绑定锁定、全局动作认两层配置、空键位不匹配纯修饰键
- `tests/test_key_bindings.py` 新增 `Alt+Z` 两个用例 + 旧键位 `Ctrl+Shift+R` 已解绑护栏；
  `tests/test_key_dispatch_parity.py` 的 parity 用例改为 `Alt+Z`
- **变异测试验证护栏有效**：把动作表改回"只读浏览层"→
  `test_global_action_honours_edit_layer_binding` 精确失败；把键位改回
  `ctrl+shift+r` → `test_toggle_word_wrap_bound_to_alt_z` 精确失败
- 全量 **1391 通过**（修改前 1376）

### 2026-09-18 修复代码块编辑态光标纵向漂移（换行开启时越往下越偏）

- **问题**：代码块开启换行后进入编辑态，**越靠后的行，可见文字相对光标越往上偏**
  —— 即光标看起来"逐行向上飘"，行号越大偏移越明显，违背桌面编辑器的直觉
- **根因（真机对照探针锁定，非猜测）**：`TextField` 未指定 `strut_style` 时，
  Flutter 会**自造一个 `force_strut_height=True` 的 strut**，把每行高度钉死为
  `size × height`（16 × 1.5 = 24px）；而浏览层高亮用的 `ft.Text` 没有 strut，
  行盒取"该行所有 run 的自然行高最大值"。两者**只在纯 ASCII 下相等** ——
  行内一旦出现需要**字体回退**的字形（中文注释、emoji），回退字体的度量更大，
  `ft.Text` 行盒变成 **25px**，编辑框仍是 **24px**
- 于是每经过一个含中文/emoji 的行，可见文字相对光标下移 1px（折行的中文长注释
  一次下移 2px）→ **逐行累积的纵向错位**。这也解释了为什么它是"透明叠层"改造后
  才暴露的：两层一旦同行同列，行盒就必须逐行严格相等，而非"看起来差不多"
- **修复**：新增 `_edit_strut(size)`，编辑框显式带上
  `force_strut_height=False` 的 strut —— strut 只保证**下限** 24px，不再压制回退
  字号的自然行高，编辑框行盒因此退化为与 `ft.Text` 相同的"自然最大值"
- **真机实测 6 组样本（同宽同样式，`Text` vs `TextField` 行盒对照）**：

  | 样本 | `ft.Text`（浏览层） | 修复前编辑框 | 修复后编辑框 |
  |---|---|---|---|
  | 纯 ASCII 1 行 | 24 | 24 | 24 ✅ |
  | 中文 1 行 | **25** | 24 ❌ | **25** ✅ |
  | 中文 2 行 | **50** | 48 ❌ | **50** ✅ |
  | `x = 1  # 注释` 混合 2 行 | **51** | 48 ❌ | **51** ✅ |
  | emoji 1 行 | **27** | 24 ❌ | **27** ✅ |

  修复后编辑框与浏览层**逐行逐一相等**，且 `_edit_strut` 的字体族/字号/行高倍数
  与正文 `_span_style` 同源同值
- **与单行光标层的区别（易混淆点，已在 `AGENT.md` 显式隔离）**：
  `views/cursor_layer.py` 的单行浮层光标用 `force_strut_height=True`，而代码块叠层
  必须用 `False`，**二者取相反值且不可统一** —— 单行层是"TextField 浮在一个视觉行
  上"，两层都能钉死同一行高；代码块叠层是"多行 TextField 压在**多行 `ft.Text`**
  上"，而 **`ft.Text` 没有 `strut_style` 字段**，只能反过来让 TextField 不强制行高
- 测试：`tests/test_code_block_native.py` 新增 2 项（编辑框声明非强制 strut、
  `_edit_strut` 字段与正文样式同源同值）；全量 **1374 通过**

### 2026-09-18 压缩代码块头部行高（48 → 22），整体更紧凑

- **问题**：代码块顶部工具栏占一整行 48px，视觉上像"顶上多了一条空白带"，
  与正文的紧凑排版不协调
- **根因（真机探针逐控件量高，非猜测）**：行高由**最高子项**决定，与内边距无关。
  实测 `ft.Dropdown` **恒为 48px** —— 即使 `dense=True` / `text_size=12` /
  `content_padding` 全部归零，内部 `InputDecorator` 的固有高度不减；`ft.IconButton`
  默认 40px（`visual_density=COMPACT` 也只降到 32）。二者就是行高的唯一下限，
  把内边距压到最小也不会有任何变化（已实测确认）
- **语言选择器：`ft.Dropdown` → 自绘 `ft.PopupMenuButton`**
  - 给 `Dropdown` 设 `height=` 能改外框，但**会裁切内部文字**（真机截图：压到 28px
    文字下坠错位、24px 时直接溢出到下一行标签上）→ 此路不通，只能整体换掉
  - 新触发器是紧凑标签（当前语言展示名 + 小箭头），22px 高；菜单
    `menu_position=UNDER`（不遮住代码）、项高 28、**勾选当前语言**（打开即知当前状态）
  - 当前语言不在常用清单内时（如围栏写了 `py3`）仍追加为末项并勾选
  - 选中走 `PopupMenuItem.on_click`（可闭包捕获标识），与项目既有的
    `views/tool_area.py` / `views/tab_bar.py` 同一写法；`on_select` 只给控件 ID 字符串
- **折叠 / 复制按钮：`ft.IconButton` → 固定尺寸 `Container(ink=True)`**
  - 与 `views/status_bar.py` 的紧凑按钮同一套做法，22×22、14px 图标、
    水波反馈 + tooltip，全局观感一致
  - 头部行高额外用 `Row(height=_HEADER_H)` **硬锁**，并配套断言"每个子项声明高度
    ≤ 该值"，避免将来有人塞进高子项被静默裁切
- **移除装饰性 `DATA_OBJECT` 图标**：语言标签紧邻其右，语义重复；紧凑头部里
  多一个字形只会让起点更乱
- **真机验证**：同一条渲染路径做 A/B（只改 `_HEADER_H` 常量，两块并列渲染），
  块高 **260 → 286（Δ=26px）**，与 48−22 严格相符；`PrintWindow` 高保真截图
  逐项确认标签 / 图标 / 行数在 22px 内垂直居中、无裁切
- **契约不变**：`on_change_lang(line_idx, 标识)` 语义与旧 `Dropdown` 完全一致，
  `views/editor/_fence.py` 与 `views/editor/_render.py` 无需改动
- 测试：`tests/test_code_block_native.py` 新增 12 项（头部行高锁定、头部不得出现
  Material 固有尺寸控件、子项高度不超上限、图标按钮形态与提示、行数标签、
  语言标签显示展示名、菜单项与勾选态、选中回传契约、清单外语言追加、
  `_lang_display` / `_lang_entries` 纯函数、折叠可用）；全量 **1372 通过**

### 2026-09-18 修复代码块编辑态行宽异常；编辑时保留语法高亮

- **问题**：代码块进入编辑态后**每行可用宽度明显小于浏览态**（真机实测编辑框文本区
  300px，浏览态代码列 728px），长行折行点大幅提前、块高多出 2 个视觉行；且编辑时
  语法高亮完全消失
- **根因（真机探针对比量测）**：`ft.KeyboardListener(expand=True)` **只把自己撑开，
  传给 `content` 的是松约束** —— 里面的多行 `TextField` 据此缩到内在宽度。该监听器
  原先是"直接包住编辑框"用来接 Tab 的（见下方 Tab 缩进说明），于是顺带把宽度也
  收窄了。次要因素两处：编辑框右侧 `content_padding` 多留了一个 `Spacing.MD`
  （每行少 8px），以及编辑框未显式指定 `letter_spacing`（`TextStyle` 默认 `None`
  走继承，与渲染层可能取到不同字距 → 光标随字数线性漂移）
- **改法一：编辑态改为叠层 —— 编辑时语法高亮持续可见（Typora 式）**
  - 浏览态那段高亮正文层（`_read_column()`，逐逻辑行 `ft.Text(spans=...)`）同时作为
    **编辑态的底层**，上面叠一个**文字透明**的原生 `ft.TextField`；字符仍由高亮层
    呈现，编辑框只提供原生光标 / 选区 / IME / 撤销
  - 两层吃同一份容器约束、同一套字体度量（字体族 / 字号 / 行高倍数 / `letter_spacing`
    全部显式同值），因此**宽度、折行点、行高逐字对齐**，进出编辑态零位移
  - `_build_read_body()` 拆出 `_read_column()`，两种状态共用同一层实现
- **改法二：宽度约束归位**
  - `KeyboardListener` 移到**最外层**包住整个正文（不再只包编辑框）
  - 编辑框改由 `Row([Container(expand=True, ...)])` 承载以获得**紧宽度**，
    右侧 `content_padding` 归零 → 文本区与浏览态代码列严格同 x 同宽
  - `Stack` 用默认 `LOOSE`：本组件位于滚动 `Column` 内、交叉轴约束无界，
    `StackFit.EXPAND` 会把高度算成 `inf`（整块渲不出来）
  - 关闭换行时，高亮层与编辑层放进**同一个横向滚动容器**，滚动位置天然同步
- **真机验证**：编辑态块高与浏览态完全一致（`SIZE li=2 h=219.0` 不再变化，修复前
  为 259.0）、折行点相同、语法高亮可见、Tab / Shift+Tab 缩进与焦点保持照常；
  光标位置经逐帧差分确认（帧间差分 bbox 为 5px 竖条，落点与插入缩进后的列位一致）
- **测试**：`tests/test_code_block_native.py` 新增 5 项并改写 3 项（叠层结构、
  编辑框由 flex 赋予紧宽度、字体度量逐项一致、文本区与代码列对齐、
  关闭换行时两层共享滚动），全量 **1360 通过**

## [未发布]

### 2026-09-17 代码块重写：Flet 原生双态实现，支持块内软换行 + 语法高亮

- **问题根因**：代码块原用 `flet-code-editor` 的 `CodeEditor`，但上游
  `flutter_code_editor` 的 `CodeField.wrap` 是"已声明未实现"的空属性（对应 PR
  仍为 Draft），Flet 侧也未暴露任何换行开关 —— 开启换行时"代码块内也折行"在
  产品上无法达成（改 Python 属性无效，改 Dart 需整体 `flet build`）
- **移除依赖**：`flet-code-editor` 从 `pyproject.toml` 与 README 依赖表移除，
  改由 `pygments` 提供分词（`views/line_view.py` 中的惰性 `_ce()` 导入与
  `_code_language` 语言枚举映射一并删除）
- **新增 `views/code_block.py`（Flet 原生双态）**：
  - **浏览态**：逐逻辑行 `ft.Text(spans=...)` 高亮渲染，语义类别（关键字 / 字符串 /
    注释 / 数字 / 函数 / 类型 / 变量 / 运算符 / 词法错误）经 `styles.Colors.code_syntax`
    上色（亮色 GitHub Light 语义色阶 / 暗色 One Dark 统一降饱和）；行号列位数自适应，
    折行时底色带连续、编号仍与首行基线对齐
  - **编辑态**：原生多行 `ft.TextField`（等宽字体、独立行高倍数与浏览态一致），
    选区 / IME / 撤销 / 软换行全部交给框架；点击块体进入（`use_effect` 移交焦点），
    失焦回到高亮浏览态
  - **Tab / Shift+Tab 缩进**：原生多行 `TextField` 不消费 Tab —— Flutter 把它当焦点
    遍历键，flet 1.0 既无 Focus / Shortcuts 控件、`TextField` 也无 `on_key_down`，
    控件层无从拦截（真机探针实测：回调返回 `True` 也拦不住遍历，`KEYDOWN Tab` 与
    `BLUR` 同帧发生）。故组件内嵌 `ft.KeyboardListener` 包住编辑框，捕获 Tab 后自行
    插入 4 空格缩进（Shift+Tab 反向去缩进，多行选区逐行处理），改写走 `on_change_code`
    从而与手工输入共享撤销 / 标脏 / 重渲染路径；随后的遍历失焦被识别为副作用（不退出
    编辑态），焦点在本次重渲染提交后由 `use_effect` 收回，缩进后的光标位置随渲染参数
    下发。`Ctrl+Tab` 属全局标签切换，不插入缩进
  - **软换行**：`word_wrap=True` 时文本按容器宽度折行、续行与首行同列；`False` 时
    单行不折、整块横向滚动（编辑态按最长行撑开宽度后横向滚动，与浏览态行为一致）
  - 保留头部语言下拉 / 折叠 / 复制 / 行数，保留 diff 背景、当前行高亮、高度上报
- **新增 `services/code_highlight.py`**：纯逻辑分词服务（Pygments 惰性导入，结果
  按 (语言, 代码) FIFO 缓存）。**不变式**：`highlight_lines` 行数恒等于
  `code.split("\n")` 行数、逐行拼接恒等于原文 —— 行号、逻辑行坐标与边界方向键
  跳出都依赖它；未知语言 / Pygments 缺失 / 超长代码（>200k 字符）/ 分词行数不符
  四种情况统一回退纯文本（只失去上色，内容与行数不变）
- **新增 `utils/code_indent.py`**：Tab / Shift+Tab 的缩进变换纯函数
  （`apply_indent(value, base, extent, direction) -> (value, base, extent)`）。
  收敛折叠光标插入 / 去缩进（优先 4 空格，退化为制表符）、多行选区逐行缩进
  （排除起点恰好等于选区终点的行）、偏移量裁剪与"无可去缩进时零改动"等边界
- **新增 `styles.Colors.code_syntax`**：语义类别 → 颜色映射（亮 / 暗各一套），
  配色属主题、分词属服务，同一份分词结果可跨主题复用
- **契约零改动**：`on_change / on_focus / on_blur / on_selection_change` 四件套
  与旧 `CodeEditor` 语义完全一致，`views/editor/_fence.py` 的围栏闭包组与
  `views/key_bindings.py` 的"边界方向键跳出 / 空块 Backspace 删除 / Tab 放行"
  未作任何修改；`LineView` 新增 `word_wrap` prop（`views/editor/_render.py` 透传
  `ctx.word_wrap`）。`on_code_focus` 改为幂等（重复聚焦不重启撤销会话）
- **flet 1.0 坑位修复（顺带）**：`ref` 是 `InitVar`，只在构造时绑定，事后
  `control.ref = x` 永远不生效 —— `views/code_block.py` 与 `views/line_view.py`
  的公式编辑框均改为构造参数传入；渲染后的控件被标记为冻结，事后改属性会抛
  `Frozen controls cannot be updated.`，故光标位置只能经渲染参数下发
- 测试：新增 `tests/test_code_block_native.py` 25 项（分词不变式与回退、缓存命中、
  换行开关下的 expand/no_wrap 与横向滚动容器、空行行盒、主题语义色、点击进入
  编辑态、四个回调透传、`code_field_ref` 赋值、Tab / Shift+Tab 缩进与光标保持、
  Tab 引发的失焦不退出编辑态、真实失焦仍退出、依赖清理守卫）；
  新增 `tests/test_code_indent.py` 21 项（折叠光标插入/去缩进、部分缩进、制表符、
  多行选区、偏移裁剪与往返一致性）；pytest 1356 通过

## [未发布]

### 2026-09-05 搜索体验升级：文档内搜索浮层（Ctrl+F）+ 侧边栏全局文件夹搜索（Ctrl+Shift+F）

- **Ctrl+Shift+F**：激活侧边栏搜索面板、自动开启「文件夹范围」并聚焦搜索输入框
  （与 Ctrl+F 严格分流；KeyDispatcher 正常域/外来域四处路由重排，未装配新动作
  时回退旧行为，兼容用户改键）
- **Ctrl+F → 文档内搜索浮层**（新增 views/floating_search.py）：悬浮于编辑区
  右上角的小尺寸浅灰半透明圆角搜索条，包含搜索框（唤起即聚焦、可直接打字）、
  大小写 Aa、正则 .*、上一个/下一个按钮、实时计数「第 N / 共 M 个匹配」、
  无匹配「0/0 未找到结果」、关闭按钮；Enter=下一个、Shift+Enter=上一个、
  Esc=关闭并交还焦点给编辑器；输入框经 native_focus_hooks 接入外来输入焦点域
  （Ctrl+A/C/V 等只作用输入框，不再波及编辑器文档）
- **匹配高亮（纯装饰层）**：全量匹配在编辑器文档内以浅黄背景高亮（亮色
  #FFE082 / 暗色 #5D4E1A），当前选中匹配以橙黄更深高亮（新增 search_active_bg
  亮 #FFB300 / 暗 #A67B12）；文字颜色不变、不改文档数据；注入点在
  rendered_line 的 TextSpan.bgcolor（flat 区间切分，跨软换行由既有切片管线保留
  style），HarfBuzz 测量/换行/光标像素对齐零影响（红线内）
- **行级数据流**：App 层状态（open/query/case/regex/active/焦点序号）→
  use_memo 行级命中图（含版本号）→ MarkdownEditor props → LineView/RenderedLine；
  @ft.memo 浅比较友好（命中行数据变化才重建），搜索作用文档按焦点视口选择，
  仅身份一致的编辑器获得高亮数据（拆分/对比安全）
- **跳转定位**：EditorActions 新增 jump_to_line_center（视口中部平滑滚动：
  估算→构建→实测精修 150/250ms 两步）与 focus_document（关闭浮层后焦点交还）；
  actions.py 仅追加可选字段，向后兼容
- 已知限制：代码块/表格/公式块等独立岛屿与 >3000 行大文档/RawEditor 模式无
  行内 spans 可注入，仅提供计数与跳转定位（不绘制字符级高亮）
- 测试：tests/test_key_bindings.py 新增 16 项（浮层 Enter/Shift+Enter/Esc、
  关闭态放行、Ctrl+F 浮层分流、Ctrl+Shift+F 全局分流、外来域隔离回归）；
  pytest 987 通过（另 182 项为沙箱 PermissionError 环境限制，与基线一致）；
  ruff 无新增告警

## [未发布]

### 2026-09-05 界面紧凑化：去除窗口四周边缘空白带（功能不增不减）

- **根因**：Flet 根视图默认 `padding=10` / `spacing=10`（page.padding 代理根视图
  padding），且未显式覆盖 → 四列布局整体被 10px 内边距抬离窗口边缘：最左
  活动栏左边有空白、顶栏与顶部程序框架之间有缝隙、大纲列右侧与窗口最右
  分离、底部状态栏下方悬空（main.py）
- **修复**：`page.padding = 0`、`page.spacing = 0`（main.py，随窗口配置设置，
  渲染前生效）——四列布局与窗口四边严格贴合（活动栏贴左、标签/编辑区贴顶、
  大纲贴右、状态栏贴底），符合 VSCode / Obsidian 式整窗紧凑布局
- 校验：ruff / py_compile 通过；纯布局配置改动，无单测覆盖

## [未发布]

### 2026-09-05 修复：快捷键焦点域隔离——非编辑区聚焦时不误操作编辑器内容

- **根因**：页面级 KeyDispatcher 对所有按键无差别按「编辑器当前状态」分发，
  不校验键盘焦点归属。焦点切到侧边栏搜索/替换/过滤输入框、文件对话框输入框等
  原生输入控件后，Ctrl+A/C/V/X/Z、方向键/Backspace/Delete、打字等仍被路由到
  编辑器——例如搜索时 Ctrl+A 会误全选（并选中/改动）编辑器文档，而非只全选
  搜索框文本（views/key_bindings.py）
- **修复（焦点域门控）**：
  - KeyDispatcher 新增 `native_input_ref` 外部输入焦点域：任一非编辑器原生输入框
    on_focus 时置 token（views/native_scope.py 生成带独立 token 的
    on_focus/on_blur 闭包，防 A→B 焦点切换竞态误清空）
  - 外部输入域聚焦时：文档编辑/选区/导航/剪贴板/撤销/行内格式等快捷键一律
    不消费（交原生输入框——搜索框内 Ctrl+A 只全选搜索框文本、Ctrl+Z 只撤销
    框内编辑、方向键只移动框内光标）；仅放行不触碰文档的全局窗口级快捷键
    （新建/打开/保存/另存为/设置、切标签、侧边栏/主题/缩放/换行/拆分、
    Ctrl+F/H 与替换动作）
  - 接入输入框：侧边栏搜索/过滤/替换三框、文件操作对话框输入框（app 层
    ctx.native_input_ref 贯穿；收起侧边栏/切换面板时主动清空防 token 残留）
- 测试：tests/test_key_bindings.py 新增 10 项外部输入焦点域用例（Ctrl+A 不再
  全选文档、剪贴板/撤销不调度、导航/删除键不放行到文档、打字不碰 outward
  选区、PageUp/Down 不滚编辑区、Ctrl+S 与窗口级快捷键仍生效、失焦后恢复），
  模块 99 项全部通过；ruff 无新增告警

## [未发布]

### 2026-09-05 修复：活动栏底部 ≡ 菜单按钮未居中 / 视觉偏右并被右侧截断（功能不增不减）

- **根因（最终确认）**：≡ 触发按钮是 `MenuBar`/`SubmenuButton`，若不给它显式
  定宽，桌面客户端按其最小交互宽度展开（Material 默认 ≥48px，宽于 44px 活动栏）
  ——按钮比列宽，靠任何 Row/Column 对齐都无法居中，内容视觉偏右、右侧溢出/
  被截断（60px 旧列宽恰好容纳所以此前正常，列收窄到 44px 后问题显现）
  （views/global_menu.py build_global_menu）
- **修复**：SubmenuButton 显式定宽 `_MENU_TRIGGER_W = 44`（= 活动栏列宽），使
  MenuBar 恰好等于列宽、不再溢出；按钮样式加 `alignment=ft.Alignment.CENTER`
  强制 ≡ 图标在按钮内严格居中。配合活动栏底部菜单行的整宽居中 Row
  （views/activity_bar.py，无 expand/flex、沉底交给 SPACE_BETWEEN），图标最终
  落在 44px 列正中
- 测试：ruff / py_compile 通过；纯视图布局改动，无单测覆盖

## [未发布]

### 2026-09-05 界面紧凑化：活动栏（第一列）宽度 60 → 44（功能不增不减）

- **功能栏（活动栏）收窄**：最左侧图标式功能区列固定宽度由 60px 收窄至 44px——
  对齐 VSCode / Obsidian 风格活动栏带宽（仅容纳 20px 图标 + 两侧 ~12px 呼吸），
  消除图标两侧大面积留白，横向空间让给文档编辑区；桌面交互直觉不变
  （文件 / 搜索切换面板、再点当前图标收起、底部 ≡ 全局菜单沉底）（views/activity_bar.py）
- 活动栏内部布局自动适配新带宽：激活 3px 强调条 + 图标仍在剩余空间严格居中
- 测试：全量通过；ruff 无新增告警

## [未发布]

### 2026-08-27 任务列表复选框首行对齐（Typora 式）

- **复选框固定第一行**：开启软换行、任务内容折成多视觉行时，复选框不再被上下居中到整块多行文字中部，而是始终停留在第一行、与首行文字对齐（views/rendered_line.py 任务行 Row 由 CENTER 改为 START 垂直对齐，与 Typora 任务列表交互直觉一致）；单行任务视觉不变
- 测试：全量 1153 通过（经 flet 0.86.2 渲染实测：CENTER 居中 ↔ START 首行对比验证）

## [未发布]

### 2026-08-27 代码块边界方向键跳出（Typora 式）

- **代码块边界方向键跳出**：光标在代码块第一行按 `↑`、第一行行首按 `←` 时跳出到代码块上一行行尾；最后一行按 `↓`、最后一行行尾按 `→` 时跳出到下一行行首——光标自然移出代码块继续文档编辑，无需点击外部（views/editor/_fence.py handle_code_exit + views/key_bindings.py 路由）
- **自动补行**：代码块前/后无行（文档首/末行，或相邻行为代码块/公式/表格等岛屿块）时自动创建新空段落行承接光标，不落死角；新行入撤销历史（Ctrl+Z 可回退）
- **实现细节**：CodeEditor `on_selection_change` 实时跟踪光标/选区（`code_caret_ref`），KeyDispatcher 在原生控件聚焦守卫内拦截无修饰方向键，非边界/有选区/表格公式聚焦时原样放行原生导航；跳出后清理代码块聚焦态，光标 TextField 无缝接管
- 测试：新增 tests/test_fence_code_exit.py（23 项）+ test_key_bindings.py 路由用例，全量 1153 通过

## [未发布]

### 2026-08-24 修复：程序无法运行 + 高分屏 DPI 布局错乱（功能不增不减）

- **修复启动即退出**：中断的 let build windows（复制阶段 PermissionError）删除了
  uild\windows\data\app.so（Flutter AOT 客户端），导致 exe 无法启动、python main.py
  静默退出（exit 0 无输出）。完整重建后恢复；另需 --clear-cache 强制重编内嵌 Python
  字节码（否则复用 build\flutter\build\build_python_3.14.6 的旧 pyc）
- **修复高分屏 DPI 布局错乱**：exe 为 PerMonitorV2 DPI 感知，但窗口按物理像素创建导致
  逻辑布局被压缩到 物理宽/DPR；main.py 读取系统 DPI（注册表 AppliedDPI）按比例放大
  窗口尺寸，使 物理尺寸/DPR = 期望逻辑尺寸（100% 缩放下行为不变）
- 已知限制（flet 0.86.5 桌面客户端组件渲染 bug，非本项目代码问题）：Row/Column/Stack 中
  expand 子控件之后的兄弟控件、以及右侧/底部 padding/margin/定位在桌面端不渲染
  （Web 端正常）——右侧大纲列、底部状态栏、活动栏底部菜单、标签栏 + 按钮、对话框
  在桌面端不可见；最小复现已确认，建议向 flet-dev/flet 反馈
- 测试：全量 1123 通过

## [未发布]

### 2026-08-24 界面重构（四）：滚动条贴列最右缘，状态栏/活动栏精修（功能不增不减）

- **文档编辑区滚动条贴紧列最右缘**：WYSIWYG 编辑器水平内边距从外层 Container 移入
  ListView 自身（views/editor/__init__.py），原文模式移入 TextField content_padding
  （views/raw_editor.py）——滚动条不再浮在内容区内 36px 留白处，与 VSCode / Typora
  直觉一致；文本起始位置与换行宽度保持不变（仍为 content_padding 缩进）
- **状态栏紧凑化**：IconButton（默认 48px 最小触控区）替换为 22px 紧凑 ink 图标按钮，
  状态栏高度由 ~46px 降至 ~26px（views/status_bar.py），信息密度不变
- **活动栏激活态改为 VSCode 风格**：去除整块半透明圆角底色，改为左侧 3px 主题色
  强调条 + 主题色图标（views/activity_bar.py），与冷灰底色更协调
- **大纲列左侧 1px 分割线**：与侧边栏右缘对称，列边界清晰（views/outline_panel.py）
- Web 模式跳过 window.center()（无原生窗口，避免 invoke_method 超时，main.py）
- 测试：全量 1123 通过，ruff 无新增告警

### 2026-08-23 界面重构：VSCode / Obsidian 风格横向四列布局（功能不增不减）

- **第一列 功能栏**（新增 views/activity_bar.py ActivityBar）：图标式大功能选项，顶部 文件 / 搜索，底部 设置；选中项主题色高亮。点击当前活动图标 = 一键收起第二列（VSCode 直觉），点击其他图标 = 切换面板并展开（若已收起）；设置按钮打开设置对话框。
- **第二列 管理面板**：原 Sidebar 精简为文件 / 搜索两面板（顶部三面板 Tab 行移除），面板切换改由功能栏驱动；拖拽调宽、sidebar_open 收起动画、文件树/搜索/替换/跨文件搜索全部功能原样保留（views/sidebar.py）。
- **第三列 文档编辑区**：单编辑器 / 拆分 / 对比标签三种模式不变。
- **第四列 大纲**（新增 views/outline_panel.py OutlinePanel）：从侧边栏独立为右侧常驻大纲列（复用 _compute_toc / _render_outline_panel，标题签名 use_memo 缓存），标题点击跳转；左侧常驻竖条 + 头部按钮一键收起/展开（outline_open 设置持久化，默认展开，200ms 动画 + HARD_EDGE 裁剪）。
- **全局菜单 视图 组**新增「切换大纲」；Ctrl+F 仍自动展开第二列并切到搜索。
- 新增设置 outline_open（config/settings.py）；AppContext 新增 toggle_outline
（app/_settings_controller.py / _context.py / __init__.py）。

### 2026-08-23 界面重构（二）：去除顶部行，标签行移入第三列，菜单收纳进功能栏底部

- **去除顶部行**：原顶栏（菜单 ≡ + 标签行）整体移除，主布局只剩 功能栏/管理面板/
  编辑区/大纲 + 底部状态栏；窗口竖向空间让给编辑区。
- **菜单按钮进功能栏底部**：≡ 全局菜单（文件/编辑/段落/格式/视图/帮助，设置功能
  在 文件→设置 / Ctrl+,）从标签行移到第一列底部，替代原设置按钮；菜单样式透明、
  与功能栏背景融合（app/_render.py / views/activity_bar.py）。
- **标签行移入第三列**：TabBar 从全窗宽顶行改为编辑区上方的局部行，宽度与文档编辑区
  一致（含拆分模式双 TabBar + 中缝分隔线，对比标签全宽）；TabBar 不再携带菜单 leading
  （views/tab_bar.py leading 参数保留但传 None）。
- 测试：全量 1122 通过；ruff 无新增告警。

### 2026-08-24 外部修改重新加载后自动切换到对应文件

- 检测到外部修改（后台监测弹窗 / 保存前校验两条路径共用同一处理分支）选择「重新加载」时，除刷新标签文档为磁盘最新内容并清脏外，额外调用 select_tab 切换到该文件（后台检测场景下来源标签可能非激活；已激活则 no-op，拆分模式下跨组切换自动聚焦对应组）
（app/_file_dialogs.py）
- 测试：tests/test_file_dialogs.py 新增 reload_external 回归用例（文档刷新/清脏/mtime 更新/select_tab 切换），全量 1123 通过；ruff 无新增告警。

### 2026-08-24 界面重构（三）：功能栏独占整列高度，状态栏仅存在于第二~四列下方并紧凑化

- **功能栏独占整列**：第一列活动栏改为 STRETCH 撑满窗口整高（VSCode 式整高活动栏，
  菜单按钮仍沉底）；主布局重组为 活动栏 + 右侧列（管理面板/编辑区/大纲 + 状态栏），
  底部状态栏只存在于第二~四列下方，不再横穿第一列（app/_render.py）
- **状态栏紧凑化**：垂直内边距 LG(8)→XS(2)、文字 12→11、图标 16→14、按钮内边距收窄、
  段间距 XXL(16)→LG/MD，整条高度约降低 40%，界面更紧凑（views/status_bar.py）
- 测试：全量 1123 通过；ruff 无新增告警（status_bar 既有 4 项基线未动）。

### 2026-08-24 界面重构（四）：大纲开合入口移入状态栏最右侧，去除大纲列内嵌按钮

- 去除第四列大纲的「展开/收起」竖条与头部 chevron 按钮（views/outline_panel.py）：
  收起/展开统一收敛到底部状态栏最右侧的新按钮（参考「切换侧边栏」交互，与左侧
  侧边栏切换按钮对称；图标 FORMAT_LIST_BULLETED，展开时主题色高亮，tooltip 切换大纲）
（views/status_bar.py 新增 outline_open / on_toggle_outline props；app/_render.py 装配）
- 测试：全量 1123 通过；ruff 无新增告警（status_bar 既有 5 项基线未动）。

### 2026-08-22 修复：侧边栏文件树拖拽精确落到文件夹所在行，消除抖动误移

- **根因**：文件行没有行级 DragTarget，Flutter 拖拽命中取「最深同组目标」——指针在文件行（或行间空隙）上时命中穿透到包裹整个 ListView 的根目录 DragTarget，松手即把文件移入工作区根目录；拖拽过程中高亮在「悬停文件夹行」与「根目录行」间来回切换，表现为抖动异常移动。
- **修复**：文件行在拖拽模式下包「拒绝型」DragTarget（dst_dir=None，_drop_allowed 恒 False）——占位目标把命中挡在行内，悬停不高亮、松手静默忽略；文件夹行目标不变（悬停高亮、松手移入该文件夹）；根空白区仍可拖到根目录（仅真正的空白区域触发）。命中路径为最深目标优先，因此只要指针在某一行上，该行（或其拒绝型占位）必胜，根目录目标永远不会在行内被选中
（views/sidebar.py _wrap_drop_target / _render_files_panel）
- 测试：tests/test_sidebar_file_tree.py 新增 5 用例（_drop_allowed 拒绝型目标/原地/自身/子孙；文件行占位不触发移动且清高亮；文件夹行合法时高亮+移动）

### 2026-08-22 修复：软换行触发时保持光标稳定与 IME 组合态，修复整行内容丢失

- **换行瞬间 IME 组合态保持（五笔/拼音不被上屏）**：输入使行视觉行数/光标视觉行变化（换行/收拢）时，会话值跨视觉行——单行 TextField 的 value 从 left 线性布局，旧代码 caret 渲染在距文字约一个 value 宽度之外且被字段裁切 → 光标"丢失"、IME 候选框 弹错位置。_cursor_overlay 改用 _value_linear_width（views/pixel_layout.py，与渲染层 同源 offsets_x 跨视觉行累加）定位 left = caret_x - textwidth，caret 精确落回光标像素 位置；handle_char_input / backspace_core / delete_core 编辑前后对比视觉行签名（_vline_signature），变化时仅递增 focus_seq 重聚焦——不重建 TextField、不结束会话， 正在拼写的编码不被打断、不上屏，可继续选择候选字（views/editor/_cursor.py）

- **换行后焦点/可见性兜底**：客户端在下一帧才应用 Stack children move + left/top 属性 更新，若移除焦点发生在重建之后，立即 focus() 已在其之前执行（no-op）→ 焦点丢失、 无法继续编辑。_refocus_on_wrap_change 延迟 0.1s 再聚焦一次，并调用 ensure_visible 确保光标所在视觉行可见（换行使行变高，视口底部输入时光标可能被推出可视区）（views/editor/_cursor.py）

- **换行后文字被选中、继续输入覆盖选区**：换行触发（1→2 视觉行）时 Stack children 数量 变化，diff 对 cursor overlay 产生 move 操作 → Flutter 元素重挂载 → 焦点/IME 组合态被打断， Windows IME 提交并选中刚输入的文本 → 继续输入覆盖选区。① _maybe_stack_multi 把视觉行 Text 放入内层 Stack，overlay 作为外层 Stack 独立子项（index 稳定）——换行时外层 children 不变，不产生 move，overlay 不移动/不重挂载（views/rendered_line.py）；② _refocus_on_wrap_change 递增 wrap_sel_seq → 渲染层给 cursor TextField 传 collapsed 选区（caret 在 value 末尾）， 清掉 IME 提交并选中的文本；use_effect 随即复位（仅一次，平时不携带 selection prop， 不干扰 IME 组合态）（views/editor/_cursor.py / line_view.py / cursor_layer.py）

- **继续编辑整行丢失（IME 翻倍误判）**：_fix_ime_doubling 非 ASCII 分支把合法连续输入误判为 IME 翻倍折叠——逐字累积（"你你你你" ← "你你你"）与上屏后行内容形如 X+X（"你"*14 ← "你"*13+"i"）时吞掉已输入内容，且折叠值回推客户端触发 on_change 级联清空整行。新增与 ASCII 分支同型的"逐字累积"守卫（len(value)==len(last_value)+1 且 startswith），仅全 ASCII composing 转上屏或新会话空 last_value 时才折叠（views/_editor_helpers.py）

- 测试：tests/test_cursor_wrap_refocus.py（10 用例：换行触发重聚焦且会话保持 / 文档不丢 / 连续输入不误折叠 / IME 上屏不误折叠 / Backspace、Delete 收拢）+ tests/test_soft_wrap.py（_value_linear_width 5 用例）+ tests/test_editor_helpers.py（3 用例）

### 2026-08-21 增强自动保存：关闭/切换/失焦即时触发

- **关闭程序时**：窗口 close 事件与 websocket 断连钩子在写退出哨兵前，先同步把所有脏且有路径的标签写回原文件（`app/_backup_controller.py` `autosave_on_exit`，受 `auto_save` 主开关控制；未命名文档仍由备份 + 启动恢复面板兑底）
- **关闭文档时**：`request_close` 先同步自动保存待关闭标签——有路径的脏标签保存后变干净直接关闭、不再弹确认框；未命名标签无法自动保存，保持脏状态走既有确认流程（`app/_tab_management.py`）
- **切换文档时**：`activate_index` 在切换前同步自动保存即将离开的文档（全局焦点侧 + 拆分下目标组被替换的标签，共享 document 去重只存一次）
- **光标从文档移出时**：新增 `MarkdownEditor.on_editor_blur` 回调，cursor TextField 真实失焦（焦点移到侧边栏 / 菜单 / 另一窗格 / 另一窗口）时触发即时自动保存；编辑器内部点击（`suppress_blur`）不触发（`views/editor/_raw_mode.py` / `app/_render.py`）
- **新设置** `auto_save_on_switch`（默认开启）：切换 / 关闭文档时保存的总闸，需 `auto_save` 主开关开启；设置面板「切换/关闭文档时立即保存」开关可调（`config/settings.py` / `views/settings_dialog.py`）
- **同步保存原语**：`save_doc_sync`（`app/_file_io_ops.py`）同步静默写盘（原子写入 + 覆盖前备份 + 失败兑底，无对话框）；`autosave_all_dirty_sync`（`app/autosave.py`）支持 indices 范围扫描，供事件回调阻塞落盘后继续流程
- 测试：`tests/test_autosave.py`（同步保存 / 开关门控 / indices 过滤）+ `tests/test_tab_management.py`（关闭直关 / 未命名仍确认 / 切换保存 / 开关门控）

### 2026-08-20 Shift+Alt+F 全文 Markdown 格式化

- 新增 `services/markdown_format.py` 纯函数格式化器，5 条规则：清理行尾多余空格与末尾统一换行；行内代码统一反引号包裹（内容首尾含反引号时升级分隔符并保留空格）；任务列表 `- [ ]`/`- [x]` 规范统一（含引用行内）；引用 `>` 后统一加空格、嵌套 `> >` 合并为连续前缀；中英文混排加半角空格（行内代码/代码块/frontmatter 内容不被改动）
- 快捷键 `shift+alt+f`（browse/edit 两层，`services/shortcuts.py` DEFAULT_SHORTCUTS + ACTION_REGISTRY）；KeyDispatcher 两层路由 → 编辑器动作 `format_document`（`views/editor/_format.py`：全文格式化 + 推全文撤销快照 + 重建 lines + 退出编辑态，原文模式格式化 raw_draft）；编辑菜单「格式化文档」同步可用
- 测试：`tests/test_markdown_format.py`（23 用例）+ `tests/test_editor_format.py`（6 用例）

### 2026-08-20 快捷方式（.lnk）打开的文件：标签栏显示链接文件名

- 打开指向 .md 的 .lnk 时，标签栏与状态栏显示链接文件名（如 `Deepseek-cordis.md.lnk`），而非目标文件名；`file_path` 仍存目标路径——编辑 / 保存 / 去重 / 外部修改监测全部作用于目标文档，仅显示名用链接名（`app/_file_io_ops.py` 打开时记录 `display_name`，`views/tab_bar.py` / `views/status_bar.py` / `app/_tab_helpers.py` 优先展示）
- 新增测试：`tests/test_tab_helpers.py`（display_name 优先/回退）+ `tests/test_open_dedupe.py`（.lnk 打开带 display_name、复用空白标签写入 display_name、普通 .md 不带）

### 2026-08-19 Ctrl+F：侧边栏切换到搜索面板并自动聚焦搜索输入框

- `focus_search`（App 稳定闭包）在切换 `sidebar_panel=search` 后递增 `search_focus_seq`；Sidebar 收到序号变化后经 `use_effect` 聚焦搜索输入框（`views/sidebar.py` `_focus_search_field` + `search_field_ref`），菜单「查找 Ctrl+F」/「全局查找 Ctrl+Shift+F」同样生效
- 搜索输入框 `_search_box` 增加 `ref` 参数（默认 None 不破坏文件过滤框等既有调用）
- **修复测试污染 BUG**：`tests/test_open_folder.py` 的 `open_folder` 会经 `save_settings` 把最小 settings 写回真实 `settings.json`（曾把用户配置覆盖成残缺内容）；新增 autouse fixture 把 `save_settings` 重定向到 pytest 临时目录

### 2026-08-19 修复：首部元数据（YAML frontmatter）删除行内容后无法撤销（Ctrl+Z）

- **修复未聚焦操作的撤销缺失**：直接点 × 删除行 / 拖拽排序 / 粘贴 / 剪切行时，若从未聚焦过属性字段（无聚焦快照），修改不会写入历史栈，Ctrl+Z 无效；现改为修改前惰性捕获快照并推入历史，每次离散操作独立撤销条目（`views/editor/_fence.py` `on_change_code`）
- **修复撤销后表格不刷新**：撤销 / 重做恢复文档后，frontmatter 表格的本地编辑态（`editing_pairs`）不同步，界面仍显示删除后的旧内容，看起来“撤销无效”；新增 `use_effect` 监听文档内容变化，仅在内容与编辑态序列化不一致时同步（不打断输入中的内容与待定空键行，`views/line_view.py`）
- **修复撤销后继续编辑无法再次撤销**：撤销 / 重做恢复后旧聚焦快照已失效，继续编辑不再产生新撤销条目；恢复时清空会话态，下次修改惰性重新捕获（`views/editor/_history.py` `_restore_snapshot`）
- 新增 `_pairs_to_yaml` 序列化助手（写回与同步判定共用同一口径）及 `tests/test_frontmatter_undo.py`（12 个用例）

### 2026-08-16 拆分编辑器：左右独立标签组

- **左右独立标签**（VSCode「向右拆分」）：`Ctrl+\` 开启拆分后标签行与编辑区同步分左右两栏，两组拥有完全独立的标签列表，可打开不同文件并行编辑；`tab.group` 字段（0=左 / 1=右）驱动组感知的标签管理
- **开启拆分默认复制当前文件**：右组以当前焦点侧激活标签创建副本（共享 document 对象，含未保存修改），焦点切到右组；合并时右组空白丢弃、非空白并入左组
- **同文件多副本实时同步**：同一文件左右各开一份时两侧共享同一 Document 对象——任一侧编辑实时同步到另一侧（光标 / 滚动 / 撤销历史仍独立）；脏状态、保存、外部重载、自动保存、定时备份全部按 document 身份联动 / 去重
- **组感知交互语义**：点击某组标签即聚焦该组；`Ctrl+Tab` 仅焦点组内循环；右键「关闭其他 / 关闭全部」仅影响当前组；点哪组「+」就在哪组新建；打开 / 新建 / 恢复备份定向到焦点侧组；右组清空自动收起拆分
- **修复**：修复拆分后点击编辑器触发 `RecursionError`（控制器闭包运行时读取被装配槽覆盖的同名 setter 导致无限自调用；改为构造期捕获原始 state setter）

### 2026-08-15 文件夹实时监测

- 打开文件夹后后台轮询监测外部变化（创建 / 删除 / 重命名 / 移动等树结构变化），文件树自动刷新
- 零依赖方案：后台线程重扫 + 签名对比，2 秒间隔天然节流；应用内文件操作触发的重扫同步监测基准，不重复上报；切换目录时旧监测自动退出

### 2026-08-15 快捷方式（.lnk）支持

- 指向 `.md` 的 Windows 快捷方式在文件树与「打开」对话框中与常规 `.md` 一致：打开 / 编辑作用于目标实际文件（保存写回原文件），复制 / 移动 / 重命名 / 删除仅操作快捷方式本身
- 纯 Python 解析 MS-SHLLINK 二进制格式（LocalBasePath ANSI/Unicode + RelativePath 回退），PowerShell COM 作为解析失败回退；基于 mtime + size 的缓存避免重复 IO；链式快捷方式自动展开（上限 5 层）；跨文件搜索以目标路径参与并与树内文件去重
