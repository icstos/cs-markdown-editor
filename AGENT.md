# AGENT.md - 项目AI专属导航文档

## 1. 项目核心定义

- **定位**：面向 Markdown、代码与通用文本的桌面编辑器（CS Text Editor）。Markdown 对标 Typora 的光标级所见即所得（WYSIWYG）体验；代码与纯文本文件按扩展名自动语法高亮、铺满编辑区，保留原编码与原换行。核心能力：Stack 双层架构（底层渲染层 + 顶层透明 TextField 光标层）、像素级光标对齐（原生 OpenType 整形）、IME 友好输入、软换行 2D 视觉行布局、多文档标签、文件对比 diff、拆分编辑器（左右独立标签组，同文件副本共享 document 实时同步）、侧边栏文件树（.lnk 快捷方式支持 + 外部变化实时监测）/大纲/搜索、快捷键自定义、自动保存与崩溃恢复、Git 版本管理。
- **技术栈与版本**：
  - Python ≥ 3.12（`requires-python`，模型层用 `StrEnum`）
  - **cs-ui ≥ 1.2.1，< 1.3**（唯一 UI 依赖；它自带受版本约束的 flet 1.2.x。声明式原语 `@ui.component` + `use_state`/`use_effect` + `@ui.observable`/`@ui.memo`，启动 `ui.run(main)` + `page.render(App)`；`ui.DataTable` 的滚动模式已并入原独立表格扩展引擎，表格不再有独立依赖）
  - Markdown 解析与 HTML 导出：纯标准库实现，零第三方依赖（`parser/_inline.py` 行内语法树 + `parser/html.py` 块级/行内渲染）
  - Pygments ≥ 2.19.0（代码块语法分词，`services/code_highlight.py`；惰性导入）
  - watchdog ≥ 4.0.0（外部修改检测，原生文件通知）
  - SQLModel ≥ 0.0.22 + 标准库 `sqlite3`（知识库索引：表模型 / WAL / 外键 / FTS5 中文全文检索；索引库固定在 `<软件根>/data/index.db`，与打开的笔记文件夹分离）
- **UI 门面约定（改 UI 前必读，事实源 `.workbuddy/probe/ui_semantics_audit.py`）**：
  - 产品代码**只 `import ui`**，不直接 import flet。`ui.ft.X` 是 cs-ui 官方暴露的 flet 原生门面，仅在 cs-ui 同名组件语义不同时使用（Switch / Checkbox / Slider / Image / Markdown / Button / MenuBar / FilePicker）；迁移映射与冲突表见 `.workbuddy/probe/migrate_to_ui.py`。
  - `ui.Row` / `ui.Column` 默认 spacing 是 8（flet 原生 10），`ui.ListView` 默认 clip_behavior 是 ANTI_ALIAS。项目里依赖原生默认值的地方都**显式传参锁住几何**（`spacing=10` / `clip_behavior=ui.ClipBehavior.HARD_EDGE`），删掉就会静默改掉全站像素。
  - 测试与探针统一 `from ui import ft`（`ui.ft` 就是 flet 模块，isinstance / 常量断言基准不变）；flet 私有 API 只在 `tests/_flet_internals.py` 一处导入。
  - 已反哺到 cs-ui 的公共能力：`ui.SearchField` / `ui.SearchFieldPalette`（行内搜索框，`views/_widgets._search_box` 消费它）、`ui.focus_ring`（实心外扩聚焦环，`styles.focus_ring` 委托它）、`ui.ObservableList`（声明式可观察列表）。改这些要同步跑 cs-ui 的 `gen_ui_registry.py`、`ui-mcp build`、`check_all.py`。
  - **flet 1.2.1 适配口径（护栏 `tests/test_flet12_compat.py`）**：键盘事件 `e.key` 是 `ft.KeyboardKey` 枚举（与自己的字符串值相等），测试构造键盘事件用枚举键（如 `ft.KeyboardKey.ESCAPE` / `TAB`），不要用全小写字符串；组合键归一 `views/_combo.combo` 同时接受枚举与字符串。输入框边框只写 `border=ui.OutlineInputBorder(...)` / `ui.NoInputBorder()`，不得再用 `InputBorder.OUTLINE` 或 `TextField.border_radius` / `border_color` / `border_width` / `focused_border_*`（flet 1.2 弃用、1.3.0 删除）。
  - **代码块大文件阈值归项目所有**：`views/code_block.py::_PLAIN_SIMPLE_EDIT_LINES`（80）与 `uses_simple_edit()` 是编辑器自己的性能策略；cs-ui 只保留 `CodeEditor(simple_edit=True)` 通用能力，不再提供经验阈值辅助。
- **运行环境与前提**：Windows 优先的桌面应用；字体由 cs-ui 随包提供（`ui.core.fonts`：阿里巴巴普惠体 Regular/Bold + JetBrains Mono），本项目**不携带、不登记任何字体文件**；用户设置持久化于项目根 `settings.json`（由 `config/settings.py` 深合并管理，非源码，禁止提交改动假设）；备份目录由 `services/backup.py` 管理。

## 2. 任务-目录-文档映射表

| 任务场景 | 对应代码目录/核心文件 | 必须前置阅读的文档 |
|---|---|---|
| 入口/窗口/主题/字体变更 | `main.py`、`src/cs_text_editor/bootstrap.py`、`src/cs_text_editor/app/__init__.py` | `README.md` |
| 架构分层调整/大重构 | `app/`、`views/editor/`、`core/` | `.trae/documents/架构重构收尾计划-最终版.md`、`.trae/documents/重构架构说明书.md`、`README.md`「架构设计」 |
| 光标/IME 输入体验修改 | `views/editor/_cursor.py`、`views/cursor_layer.py`、`views/editor/_focus.py` | `.trae/documents/fix-stack-overlay-bugs.md`、`.trae/documents/input-layer-simplification-plan.md`、`.trae/documents/stack-cursor-refactor-plan.md` |
| 光标导航（方向键/Home/End/翻页/记忆列） | `views/editor/_navigation.py`、`views/key_bindings.py` | `.trae/documents/cursor-selection-system-refinement.md` |
| 像素对齐/命中测试/软换行 | `views/pixel_layout.py`、`utils/text_layout.py`、`views/editor/_scroll.py` | `.trae/documents/soft-wrap-2d-cursor.md` |
| Markdown 解析/序列化/HTML 导出 | `parser/`（`_engine.py`/`_inline.py`/`inline.py`/`html.py`/`block.py`/`options.py`/`reparse.py`/`selection.py`/`serialize.py`/`plain.py`） | `parser/__init__.py` 模块文档字符串、`README.md` |
| Markdown 扩展语法开关（上标 `X^2^` / 下标 `H~2~O` / 块级文本对齐容器 `<div align="center">`） | `parser/options.py`（`MarkdownExtensions` / `EXTENSION_SETTING_KEYS` / 生效配置）、`parser/_inline.py`（上标/下标按配置缓存主正则）、`parser/{inline,block,reparse,html,serialize}.py`（透传配置；block/apply_text_align_context 块级对齐上下文）、`config/settings.py`、`views/settings_dialog.py`（编辑页「扩展语法」卡片）、`app/__init__.py`（渲染期同步 + 设置变化重解析）、`views/line_view.py`/`views/table_view.py`/`views/editor/_render.py`（`extensions_sig` / `align_sig` memo 失效）、`styles.py`（`sup_sub_font_size` / ALIGN_DIV 标签行弱化样式）、`views/pixel_layout.py`（上下标字号测量） | `tests/test_extended_syntax.py`、`CHANGELOG.md`「扩展语法」 |
| 块级自定义文本对齐容器（HTML `<div align="left/center/right/justify">` … `</div>`，大小写不敏感，标准 HTML 标签栈嵌套）；渲染态**不占行**、仅在首内容行左侧对齐槽显示轻量对齐图标 | `text_align.py`（HTML 标签解析 `parse_align_open_tag`/`parse_align_close_tag` + `format_align_open_tag` + `resolve_align_states` 逐行状态/嵌套配对，唯一真相；`ALIGN_GUTTER_W` 对齐槽宽）、`parser/block.py`（`apply_text_align_context` 整篇刷新上下文：标签行 `BlockType.ALIGN_DIV` / 内容行 `text_align`）、`models/document.py`（`BlockType.ALIGN_DIV` / `SegType.ALIGN_DIV` / Line 对齐上下文字段 `text_align` / `align_role` / `align_kind` / `align_empty` / `align_partner`）、`utils/segment_helpers.py`（`line_alignment` 读 `line.text_align`；`align_gutter(line)` 对齐槽宽——测量 / 渲染共用）、`views/editor/_render.py`（渲染前刷新上下文 + `align_sig` / `align_mark` / `align_partner_current` memo prop + 收起的标签行整行跳过不产生控件）、`views/pixel_layout.py`（`VisualLine.offset_x` / `letter_spacing_extra` / `_apply_line_alignment`（含两端对齐字距分摊）；`_block_padding` 的 left_pad 含对齐槽；`LineLayoutCache(zero_height=…)` 收起行为 0 高）、`views/_block_frame.py`（`wrap_block(gutter=…, gutter_width=…)` 左侧对齐槽列）、`views/{_spans,cursor_layer,line_view,rendered_line}.py`（偏移落到渲染 / 光标 / 选区 / 命中；LineView `align_mark` prop 渲染对齐槽图标）、`views/selection_toolbar.py` + `views/editor/{_selection_toolbar,_inline_format}.py`（四个对齐按钮 / 激活态 / 块级包裹·换对齐·取消）、`views/_align_div.py`（渲染态呈现：`is_compact_div` 单行收起判定（含 `partner_active`：光标在配对标签行上时成对展开）/ `compact_div_indices` 整篇收起行号（装配跳过·行高估算·布局缓存·缓存失效签名共用）/ `gutter_mark_kind` 对齐槽图标归属 / `gutter_mark_icon` / `gutter_tooltip` / `render_align_gutter` / `render_collapsed_div`）、`views/editor/_scroll.py`（`_is_compact_align_div`：`_estimate_line_height` 0 高、`LineLayoutCache(zero_height=…)`、ALIGN_DIV 高度变化作废布局缓存；`views/editor/__init__.py` 收起集签名驱动 `reset_line_heights`）、`views/editor/_cursor.py`（点击对齐槽激活标签行时不触发滚动兜底）、`services/shortcuts.py`（`format_align_*`）、`parser/html.py`（容器 → 标准 `<div align="…">`）、`services/export.py`（pandoc 改写为 `::: {style="text-align:..."}`） | `tests/test_text_align_syntax.py`、`CHANGELOG.md`「块级自定义文本对齐」 |
| 提示卡（GitHub Callout `> [!NOTE]` …；五种类型 + 自定义标题 + `-` 默认折叠仅阅读状态；正文支持行级语法嵌套：标题 / 无序列表 / 有序列表 / 任务列表，快捷键嵌套生效；不能改源码、不写回文件） | `callout.py`（语法解析 `parse_callout_header` / `format_callout_header` / 五种类型表 / 折叠状态换算 `resolve_collapsed` · `toggle_collapsed_state` · `collapse_view` · 隐藏判定 · 几何 `callout_outer_padding` / `callout_total_padding`，唯一真相）、`parser/block.py`（`apply_callout_context` 整篇刷新：首行 `callout_role=header` / 正文 `body` / `callout_kind` / `callout_title` / `callout_fold` / `callout_header_uid` / `callout_owner` / `callout_end` / `callout_last`；不改 raw/块类型）、`models/document.py`（Line 提示卡字段 compare=False）、`parser/{html,reparse,options}.py`、`config/settings.py`（`markdown_callout`）、`views/settings_dialog.py`（扩展语法提示卡开关）、`app/__init__.py`（扩展开关同步重解析）、`views/_callout.py`（卡片容器 / 标题组件 / 图标 / 配色取用 `styles.callout_*_color`）、`styles.py`（亮/暗主题 callout 配色）、`views/line_view.py`（标题行非激活态自定义组件 + `callout_collapsed` / `on_callout_toggle` prop；激活态回退普通文本源码）、`views/_block_frame.py`（`wrap_block(..., callout_collapsed=)` 卡片样式 + 外侧间距）、`views/pixel_layout.py`（`_block_padding` 调用 `callout_total_padding`、`_line_wrap_width` 扣右内边距）、`views/editor/_render.py`（`apply_callout_context` + `collapse_view` 跳过收起正文行 + prop）、`views/editor/_callout.py`（`build_callout` 点击标题切换折叠状态 + 收起时清光标 / 选区；`on_callout_toggle` 装配槽）、`views/editor/{_scroll,__init__}.py`（隐藏正文行高度 0 / 布局 zero_height / `_hidden_callout_sig` 作废高度缓存）、`views/editor/{_context,_contracts}.py`（`callout_flips` / `set_callout_flips` / `CalloutEnv`）、`parser/block.py`（`_CalloutNestedSpec` / `_nested_spec` / `_apply_callout_nested` / `apply_callout_body_nested`：正文行嵌套行级语法唯一真相）、`utils/segment_helpers.py`（`leading_prefix_segments` / `leading_prefix_len` / `quote_prefix_raw` / `inner_prefix_segment` / `list_indent_px`：行首前缀读取口）、`parser/reparse.py`（单行重解析后保持嵌套形态）、`views/editor/{_blocks,_cursor,_indent,_helpers,_navigation,_outward,_inline_format}.py`（快捷键 / Enter / 缩进 / 退格保留外层 `> ` 前缀）、`views/pixel_layout.py`（`_block_padding` 提示卡 + 列表缩进 + 任务复选框列）、`views/_callout.py`（卡片内边距含嵌套列表缩进）、`parser/block.py`（前缀实际 raw 保留）、`utils/segment_helpers.py`（`align_segments_to_raw` 空白容差对齐）；测试 `tests/test_callout_syntax.py`、`tests/test_callout_nesting.py` |
| 数据模型变更（Segment/Line/Document） | `models/document.py`（`Document` 的 `plain` / `eol` / `encoding` 三个字段只服务于纯文本文档的写回还原） | `README.md`「三级状态模型」 |
| 撤销/重做 | `core/history.py`、`views/editor/_history.py` | `README.md`「撤销/重做（混合快照）」 |
| 快捷键路由/自定义键位 | `views/key_bindings.py`、`views/editor/_key.py`、`services/shortcuts.py`、`views/settings_dialog.py` | `.trae/documents/快捷键自定义功能实现计划.md`、`README.md`「键盘事件分发」 |
| 行内格式（加粗/斜体/链接等 Toggle） | `views/editor/_inline_format.py`、`parser/selection.py` | `README.md`「关键设计决策」 |
| 超链接打开（Ctrl+左键外部浏览器 / 普通左键编辑光标） | `services/url_ops.py`（flet 1.2 `UrlLauncher` 服务统一入口）、`views/_line_helpers.py`（`ctrl_held` 物理键查询 / `_open_link_if_ctrl`）、`views/segment_view.py`（超链接 span 不绑点击）、`views/table_view.py`（单元格链接 Ctrl 感知回调） | `tests/test_link_open.py`、`CHANGELOG.md`「优化超链接支持」 |
| 向外选区（Shift+方向键/跨段选区/剪切） | `views/editor/_outward.py`、`views/editor/_clipboard.py` | `.trae/documents/向外选区键盘路由补全.md`、`.trae/documents/段级编辑-向外选区与剪切删除支持.md` |
| 选区悬浮工具条（选中文本浮条：复制/剪切/粘贴/行内语法；选区完成才弹；多行选区逐行包裹/取消） | `views/selection_toolbar.py`（项声明 / 宽度 / 摆放纯函数 / 组件）、`views/editor/_selection_toolbar.py`（位置 props / 激活态 / 动作分发 / 手势完成守卫 / 滚动同步）、`views/editor/_outward.py`（`on_pan_start_outward` / `on_pan_end_outward` / `outward_drag_ref`）、`views/rendered_line.py::on_pan_end`、`views/key_bindings.py::_sync_modifier_keys`（Shift 松开刷新）、`views/toolbar.py::shortcut_tip`、`services/clipboard.py::read_smart_paste_text` | `CHANGELOG.md`「选区悬浮工具条」、`tests/test_selection_toolbar.py` |
| 文档头文件 / 格式化维护头文件 / 预置值 / 默认收起 | `services/frontmatter.py`、`views/editor/_format.py`、`views/_frontmatter.py`、`views/frontmatter_settings.py`、`views/settings_dialog.py`、`config/settings.py` | `tests/test_document_header.py`、`tests/test_frontmatter_header_ui.py`、`CHANGELOG.md`「文档头文件」、`config/settings.py` 注释 |
| 代码块/表格/公式围栏岛屿 | `views/code_block.py`、`views/editor/_fence.py`、`views/table_view.py`、`utils/table_helpers.py` | `.trae/documents/table-refactoring-plan.md`、`.trae/documents/公式功能实现计划.md` |
| 标签栏/多文档管理（cs-ui AdvancedTabs 适配） | `app/_tab_management.py`（含 `reorder_tabs` 拖拽排序落库）、`app/_tab_helpers.py`、`views/tab_bar.py`（适配层：tab 字典 → `TabItem` 投影 / `_tab_menu_items` 右键菜单 / `use_effect` 回灌）；**通用组件逻辑在 `../cs-ui` 的 `ui/layout/advanced_tabs.py`**（`tab_height` / `content_height=None` 仅标签栏 / `menu_items` / `TabItem.width`）。配色角色表：`styles.cs_color_scheme`（bootstrap 装进 `page.theme`） | `tests/test_tab_bar_advanced.py`、`tests/test_topbar_height.py`、`tests/test_tab_management.py`（`TestReorderTabs`）；cs-ui：`scripts/_advanced_tabs_logic.py` |
| 文件对比（diff 标签） | `app/_diff_controller.py`、`views/diff_view.py`、`app/diff_scroll_sync.py`、`views/diff_markers.py` | `.trae/documents/diff-as-tab.md` |
| 拆分编辑器（左右独立标签组/共享document同步） | `app/_split_editor.py`、`app/_tab_management.py`、`app/_focus_router.py`、`app/_tab_helpers.py` | `README.md`「向右拆分编辑器（左右独立标签组）」 |
| 快捷方式（.lnk）解析/操作语义 | `services/shortcut.py`、`views/sidebar.py`、`app/_file_dialogs.py` | `tests/test_shortcut.py`、`README.md`「文件与导出」 |
| 文件夹实时监测（文件树刷新） | `views/sidebar.py`（`poll_fs_changes`）、`tests/test_fs_watch.py` | `README.md`「文件与导出」 |
| 侧边栏文件树/拖拽/右键菜单/搜索 | `views/sidebar.py`、`views/_file_menu.py`（右键菜单 observable 状态 + 页面浮层，参考标签右键）、`views/_menu_items.py`（面板与条目工厂）、`app/_file_dialogs.py` | `.trae/documents/vscode-style-file-tree.md`、`.trae/documents/sidebar-search-enhancement.md`、`.trae/documents/sidebar-drag-resize-fix.md` |
| 右侧大纲列（标题树 / 光标跟随高亮 / 跟随滚动） | `views/outline_panel.py`（列 + `OutlineFocus` 信号 + 滚动跟随）、`views/toc.py`（行渲染 + `reveal_offset`）、`utils/toc.py`（**行对象**口径 `compute_toc_nodes` / `toc_heading_signature` / `line_indices` / `active_node_index`；行号口径 `compute_toc` / `active_entry_index` 供 `[toc]` 卡片）、`styles.py`（`outline_heading_size` 13.5→11 / `outline_heading_weight` W_700→W_400） | `CHANGELOG.md`「大纲跟随光标」、`tests/test_outline_active.py`、`tests/test_outline_color.py` |
| 滚动范围 / 行高估算 / 窗口化 | `views/editor/_scroll.py`（`_estimate_line_height` / `_offset_prefix` / `cache_extent` 口径）、`views/editor/_render.py`（`line_padding` / `window_extent`）、`views/editor/__init__.py`（ListView 装配）、`bootstrap.py`（`ScrollbarTheme`） | `CHANGELOG.md`「滚动条抖动」、`README.md`「滚动范围只由内容决定」、`tests/test_scroll_extent.py` |
| 视觉口径：块边界 / 圆角 / 阴影 | `styles.py`（`block_edging` / `Elevation` / `card_shadow` / `Radius`）、`views/code_block.py`、`views/table_view.py`、`views/line_view.py`、`views/_frontmatter.py` | `CHANGELOG.md`「扁平化」、`README.md`「扁平化：文档流块没有阴影」、`tests/test_flat_design.py` |
| 右键 / 弹出菜单项视觉（菜单项工厂） | `views/_menu_items.py`（`menu_item` / `menu_separator` / `item_label`；行高 32 · 图标 16 · 14 号字 · 8 间距 · 9px 分隔 · 危险色）、各菜单调用点（`_widgets.py` / `rendered_line.py` / `table_view.py` / `_frontmatter.py` / `git_panel.py` / `tool_area.py`） | `CHANGELOG.md`「右键菜单视觉统一」、`tests/test_context_menu_style.py` |
| 编辑器行渲染 / 行身份 / 行控件复用 | `views/editor/_render.py`（行装配 + `RowCache` 装配）、`views/line_view.py`（分支 + `_size_cb`）、`views/rendered_line.py`（渲染层）、`views/_block_frame.py`（`line_key`）、`utils/line_index.py`（行 → 当前行号）、`views/_row_cache.py`（props 复用）、`models/document.py`（`Line.uid`） | `CHANGELOG.md`「行控件按身份重建为零」、`tests/test_line_identity.py`、`tests/test_line_size_report.py`、`tests/test_enter_perf.py` |
| Git 版本管理（面板/差异/历史/分支/同步） | `services/git/`（`runner`/`porcelain`/`repository`/`difftext`/`models`/`errors`）、`app/_git_controller.py`、`views/git_panel.py`、`views/git_diff.py`、`views/git_branch_menu.py`、`views/git_widgets.py` | `CHANGELOG.md`「Git 版本管理」、`README.md`「Git 版本管理」、`tests/test_git_*.py` |
| 文件 IO/打开/保存/导出/最近文件 | `app/_file_io_ops.py`、`services/file_io.py`、`services/document_loader.py`、`services/export.py`、`services/clipboard_html.py`、`services/html_to_markdown.py` | `README.md`「文件与导出」 |
| 自动保存/备份/崩溃恢复 | `app/autosave.py`、`services/backup.py`、`services/recovery.py`、`app/_backup_controller.py`、`views/recovery_dialog.py` | `config/settings.py` 注释、`README.md` |
| 会话恢复（关闭时记住会话，启动恢复：文件夹/标签/拆分布局/滚动位置） | `services/session.py`、`app/_session_controller.py`、`config/settings.py`（`restore_session` / `session_path()`）、`views/settings_dialog.py`（行为页「会话恢复」卡片）、`app/__init__.py`（初始 state 播种 + 窗口钩子） | `tests/test_session_restore.py`、`CHANGELOG.md`「会话恢复」 |
| 设置面板/配置项增删 | `views/settings_dialog.py`、`config/settings.py`、`app/_settings_controller.py`、`config/app_meta.py`（关于页的版本与外链唯一来源） | `README.md`、`config/settings.py` 模块文档字符串、`tests/test_settings_dialog.py` |
| 主题配色/字号阶梯/间距常量 | `styles.py` | `README.md`「样式系统」 |
| 搜索替换 | `views/editor/_replace.py` | `.trae/documents/搜索替换功能实现计划.md` |
| 知识库索引（双向链接 / 内联标签 / 内容嵌入 / FTS5 全文检索） | `knowledge/`：`db.py`（SQLModel 表模型 Note/Link/Tag/Embed、引擎 PRAGMA、FTS5 虚拟表与中文分词）、`parser.py`（Wiki 链接 / 嵌入 / 标签解析，排除代码块·行内代码·注释）、`index_manager.py`（增量索引 / `sync` / `rebuild` / 删除同步 / 链接解析 / watchdog `handle_change` 接入点，文本文件与 `.lnk` 快捷方式）、`query.py`（`search_notes` 全文检索与反链 / 出链 / 标签 / 标签树 / 统计）、`completion.py`（补全纯逻辑）；`services/knowledge_service.py`（UI 门面：搜索 / 链接面板 / 补全缓存）；`views/link_panel.py`（反链 / 出链渲染）；`views/outline_panel.py`（大纲 / 反向链接 / 出链三页签）；`views/completion_popup.py` + `views/editor/_completion.py`（语法补全弹层 / Tab 选择）；`utils/wiki_syntax.py` + `views/segment_view.py`（Wiki 语法渲染）；`_paths.py`（`data_dir()` / `knowledge_db_path()`） | `tests/test_knowledge_*.py`、`tests/test_wiki_syntax.py`、`tests/test_outline_links_panel.py`、`CHANGELOG.md`「知识库索引」 |
| 性能优化（大文档/重渲染/响应速度） | `views/editor/_render.py`、`views/line_view.py`（`@ft.memo`）、`views/global_menu.py`（`GlobalMenu` memo、`has_file`）、`views/outline_panel.py`（大纲行按行对象缓存）、`views/_row_cache.py`（`RowCache`：编辑器行 + 侧边栏文件树行）、`views/sidebar.py`（文件树行复用 + 稳定代理）、`views/status_bar.py`（`StatusNotice` observable）、`views/editor/_scroll.py`（`_HEIGHT_MEMO`、`viewport_window_rows`）、`views/editor/__init__.py`（`_WINDOW_*`）、`tests/test_enter_perf.py`、`tests/test_open_switch_perf.py`、`parser/reparse.py`、`app/_file_io_ops.py`（`_persist_document`）、`services/file_tree.py`（`watch_fs_changes`） | 本文件「8. 性能预算与复算」、`README.md`「响应速度与资源占用」、`tests/test_render_memo.py`、`tests/test_nonblocking_io.py`、`tests/test_open_switch_perf.py` |
| 原文模式（源码编辑） | `views/editor/_raw_mode.py`、`views/raw_editor.py` | `README.md` |
| 可编辑文本类型（扩展名/语言映射/编码与换行还原） | `utils/text_formats.py`、`services/document_loader.py`、`parser/plain.py`、`services/file_io.py`（`read_text_detailed`） | `tests/test_plain_text_docs.py`、`.workbuddy/probe/plain_doc_shot.py`、`README.md`「文件与导出」 |
| 图片交互（HTML `<img>` 尺寸语法 / 悬停按钮 / 选中缩放 / 预览 / 粘贴 / 右键菜单 / 另存为） | `html_image.py`（解析 / 格式化 / 显示尺寸唯一真相）、`parser/inline.py`、`utils/segment_helpers.py`、`utils/text_layout.py`（`image_display_size` / `image_fit_size`）、`views/image_view.py`（悬停按钮 / 八向缩放手柄 / 局部拖拽状态）、`views/editor/_image.py`（选择 / 编辑 / 预览 / 缩放提交 / 粘贴）、`views/rendered_line.py`、`views/line_view.py`、`views/editor/_render.py`、`views/editor/{__init__,_context,_contracts}.py`、`services/export.py` | `README.md`「关键设计决策」、`tests/test_html_image.py` |
| 测试编写 | `tests/`（按 `test_<模块>.py` 命名） | 同目录下同类测试文件、`pyproject.toml` `[tool.pytest.ini_options]` |
| 依赖更新 | `pyproject.toml` | `README.md`「技术栈」 |
| 打包发布 | `pyproject.toml` `[tool.flet.*]`
| 日志/异常排查/崩溃现场/性能卡顿定位 | `utils/log.py`、`utils/diagnostics.py`、运行时 `logs/` | 本文件「6. 异常排查」、`tests/test_logging.py` |

## 3. 全局架构与调用边界

**分层依赖顺序（上层 → 下层，禁止反向）**：

1. `main.py` — 启动引导（sys.path）；实现见 `src/cs_text_editor/bootstrap.py`：字体/主题（交给 cs-ui）、`page.render(App)`
2. `src/cs_text_editor/app/` — App 组件层（`AppContext` 状态容器 + 控制器模式）：唯一持有 `page` 全局操作权的层（`page.on_keyboard_event` 绑定、`page.theme_mode` 同步写入、对话框/overlay 挂载）
3. `src/cs_text_editor/views/` — 声明式视图层：`views/editor/`（MarkdownEditor 根组件包，`EditorContext` + 工厂模式，约 20 个 `_*.py` 工厂模块）+ 顶层视图组件（`sidebar.py`/`tab_bar.py`/`line_view.py`/`rendered_line.py`/`cursor_layer.py`/`pixel_layout.py`/`segment_view.py`/`key_bindings.py` 等）
4. `src/cs_text_editor/core/` — 编辑器核心状态契约：`actions.py`（EditorActions dataclass，editor → App/key_bindings 动作契约）、`cursor.py`（CursorState）、`history.py`（EditHistory）
5. `src/cs_text_editor/parser/` — Markdown 解析层（包内单向 DAG：`_engine` ← `inline` ← `block` ← `reparse` ← `selection`；`serialize` ← `_engine`）
6. `src/cs_text_editor/models/` — 数据模型层（`@ft.observable`：Segment/Line/Document 三级状态）
7. `src/cs_text_editor/services/` — 业务逻辑层（shortcuts/file_io/backup/recovery/export/file_ops/clipboard_html 等）
8. `src/cs_text_editor/utils/` — 通用工具层（`segment_helpers`/`text_layout`/`font_shaper`/`image_size`/`table_helpers`/`file_helpers`，**无任何项目内依赖、零第三方库**）
9. `config/` — 配置层（DEFAULT_SETTINGS/load/save 深合并）+ `styles.py`（主题配色与排版常量，根目录）

**禁止的调用规则**：

- 禁止 `services/`、`parser/`、`models/`、`core/`、`utils/`、`config/` 导入 `app/` 或 `views/`（反向依赖）；后果：架构循环依赖、组件无法独立测试。
- 禁止 `utils/` 内出现任何 `import models/parser/services/views/app`；后果：破坏叶子层纯函数定位，工具函数被状态耦合污染。
- 禁止绕过 `parser/__init__.py` 直接 `from parser.block import ...`（包外部调用方）；后果：绕过唯一聚合入口产生循环依赖风险。包内部子模块按 DAG 方向单向依赖。
- 禁止视图层（`views/`）内实现 Markdown 解析/序列化逻辑；解析一律走 `parser`。后果：解析口径分裂，roundtrip 测试失效。
- 禁止 UI 更新走命令式路径：不得手动增删控件、不得在组件渲染后手动 `control.update()`/`page.update()` 改 UI；一切界面变化由 `@ui.observable` 字段变更或 `use_state` 触发。后果：flet 1.2 组件在 render 中构建后被**冻结**，命令式 `row.update()` / `field.value = ...` / `field.selection = ...` 直接抛 `RuntimeError: Frozen controls cannot be updated.`；控件状态只能从渲染流入（写成渲染参数）。唯一例外是**方法调用**（如 `await field.focus()`）。
- 禁止用 `control.ref = my_ref` 事后绑定 `ref`：`ref` 是 `InitVar`，只在 `__init__` 里由 `BaseControl.__post_init__` 绑定，事后赋值永不生效（`my_ref.current` 恒为 `None`，聚焦/读值静默失效）。必须在构造函数里传 `ref=`。
- 禁止在事件回调里用 `e.control.value` 当"当前文本"：它是**渲染时**的取值，flet 不会把客户端输入回写到控件属性。拿它配 `e.selection` 的新偏移量做文本变换会用"旧文本 + 新偏移"越界裁剪，实测会吃掉用户刚输入的字符。文本一律以文档模型为唯一真相，回调里只记偏移量。
- 禁止把**行号**写进「以行为单位、会被整体挪位」的缓存键、控件 key 或组件 props：插入/删除
  一行会让后面所有行的行号变，缓存/`@ui.memo`/控件树全部失效 —— 一次回车就能让侧栏 300+ 行
  重建（实测 45ms）、编辑器下方 138 行重建（~700 条协议补丁）。一律：**身份用 `line.uid`**
  （控件 key 走 `views/_block_frame.line_key`，大纲条目存行对象、跳转用 `utils.toc.line_indices`），
  **位置在动作时刻现查**（编辑器侧 `utils/line_index.LineIndex.of(line)`，按 `is` 而非 `==`，
  否则文本相同的两行会跳错）。
- 禁止给行视图（`LineView` / `RenderedLine` / `code_block` / `_frontmatter` / `_render_math_block`）
  传行号参数或在渲染期把行号塞进闭包：它们按行身份复用，上方插入一行时**不会重建**，闭包里
  的旧行号会让"点击跳错行"（只在插入过一行之后复现）。行号一律在事件回调里现查（`_li()`）。
- 禁止让**滚动范围**依赖窗口大小、视口位置或估算口径：滚动条长度来自 Flutter 的
  `maxScrollExtent`，窗口化下它是「已布局项平均高 × 剩余项数」的**外推值**，会随视口
  移动与窗口外扩而变（实测一次翻页里从 84537 掉到 49578，-25%，滚动条抖动、不跟手）。
  两条铁律：(1) **行高估算必须等于渲染口径**——文本行用渲染层同一算法
  `_line_visual_layout` 数视觉行，**不许**拿 `line.raw` 的宽度估（raw 含 `**`、反引号等
  不渲染的标记，会系统性高估、每行多算一行）；代码块用 cs-ui 的 `LINE_HEIGHT`(1.5) 与
  `_HEADER_H`，不是正文的 `line_height`(1.6)；表格按渲染端常量算**整组**高度且组内每行同值。
  (2) ListView 必须设 `cache_extent` 覆盖整个已构建窗口（= 窗口总高一半），让 Flutter
  把窗口里每一项都布局出来、外推项数归零。护栏：`tests/test_scroll_extent.py`。
- 禁止把滚动条设成**常显**：滚动条可见性口径是「静止不可见、移到滚动条上或滚动时可见」，
  由 `styles.scrollbar_theme(mode)` 一处产出（`thumb_visibility=False` + `track_visibility=True`，
  轨道必须跟着拇指走，否则静止时会残留空轨道）。`ScrollbarTheme(` 只允许出现在 `styles.py`，
  不得在 `bootstrap` 或各视图里就地构造（两处各写各的迟早漂出不同的粗细或可见性）。
  护栏：`tests/test_flat_design.py`。
- 禁止给 `_block_frame.wrap_block(on_size_change=…)` 传**两参数**的回调：它的契约是「只回传高度」，
  行号由 `LineView._size_cb` 在事件时刻现查。传错不会在夹具里报错（无头环境从不触发布局事件），
  只会在真机上每次布局抛 `TypeError: missing 1 required positional argument: 'height'`
  —— 全库测试、`ruff` 全绿也拦不住（2026-12-16 代码块分支就这样漏了一轮）。
  护栏：`tests/test_line_size_report.py` 手动触发 11 种块类型的 `on_size_change`。
- 禁止绕过 `views/_row_cache.RowCache` 直接 `LineView(**kwargs)` 装配行控件：它就是"没变的行
  不复付代价"的那道闸（props 全等 → 复用同一个组件对象 → flet 差分在原对象上短路）。绕过它
  不会出错，但一次回车会重新多付 ~25ms（160 行窗口逐行构造 prop + 迁移 hook 状态）。
  需要"强制重建某一行"时改它的 prop（如 `theme_mode` / `line_raw_version`），不要绕开缓存。
- 禁止给**文档流块**（代码块 / 表格 / TOC / 公式 / 属性卡）加阴影，或在同一处叠两道边：
  正文块与正文同在一张纸上，边界只能是 `styles.block_edging(c, accent?)` 那一条 1px 线
  （圆角 `Radius.MD` = 6 = cs-ui `RADIUS["md"]`）；块自己再画一圈边框/圆角/底色就等于"两道边"
  （表格就是因此把 `DataTable.border/border_radius/bgcolor` 全部撤掉，交给外层卡片）。
  阴影只留给真的浮在内容之上的浮层（`Elevation.OVERLAY` / `Elevation.DIALOG`）。
  护栏：`tests/test_flat_design.py`（含源码级扫描：正文区出现 `shadow=` 即失败）。
- 禁止在渲染 / 命中 / 滚动估算任一处另写一份「段间距」公式：段间距（`settings.paragraph_spacing`）
  是**段落块之间**额外留出的垂直空白（默认 `0.0` = 不加），口径唯一真相是
  `utils/paragraph_spacing.py::block_padding_extra`（每个块上下各半；连续引用行、整张提示卡、
  同一个列表的连续列表项各算一个块，块内不加；空行与表格行不加；判定按可见行做）。渲染侧由 `views/editor/_render.py`
  逐行算好后作为 `pad_extra` prop 下发 → `_block_frame.wrap_block(pad_extra=…)` 叠在块级内边距上
  （`LineView` 全部分支含代码块 / 属性卡 / 公式都要透传）；`LineLayoutCache(paragraph_spacing=…)`、
  `_scroll` 的行高估算（含 `_HEIGHT_MEMO` 指纹）/ `_hit_test_xy`、`_selection_toolbar` /
  `_completion` 的锚点行高必须同走这一个函数。**别再只缩放空行**——本编辑器回车不插空行，
  正文段落大多是相邻行（首版就是这么「配置无效」的）。护栏：`tests/test_paragraph_spacing.py`。
- 禁止在设置面板的滑杆行里另写一份默认值 / 范围 / 单位：全部滑杆设置项的唯一清单是
  `views/settings_dialog.py::_SLIDER_SPECS`（`SliderSpec`：键名 / 标签 / 范围 / 档位 / 单位 /
  小数位）。**默认值不在表里写**——一律取自 `config/settings.py::DEFAULT_SETTINGS[key]`，
  「恢复默认」按钮写回的就是它；行内那个小按钮在值等于默认时置灰不可点（不隐藏：保证各行
  右缘对齐、值一改即点亮）。新加滑杆必须往 `_SLIDER_SPECS` 里填一条（用 `_slider_setting(c,
  settings, key, on_update)` 渲染），否则没有恢复默认入口。护栏：`tests/test_settings_dialog.py`
  第 5 节（规格表自洽 + 每个滑杆行恰好一个按钮 + 点一下写回 `DEFAULT_SETTINGS`）。
- 禁止让行高估算（`views/editor/_scroll.py::_estimate_line_height`）绕过 `_HEIGHT_MEMO`：
  行数一变就要重建行偏移前缀和，绕过 memo 就是 1600 行逐行文本测量（3~10ms，且随规模线性）。
- 禁止让大纲（或任何侧栏导航面板）自己追踪「当前项」：当前章节只由**光标上报**这一条通路回答
  （`app/__init__.py` 的 `push_cursor_to_status` 顺带写 `OutlineFocus.line` → `utils.toc.active_entry_index`）。
  自己解析点击 / 自己数行 / 另挂第二条回调，都会让侧栏与状态栏行列漂移（同一事实两份答案）。
- 禁止把光标位置放进 App `state`：它是最频繁的信号（每个字符都会上报），进 state 会让整棵树重建。
  高频局部 UI 一律走「稳定回调 + `@ui.observable` 小对象 / ref」（大纲 `OutlineFocus`、状态栏
  `status_ref` 是范例）。
- 禁止把 `KeyboardListener` 当作"需要撑满可用宽度的子项的父级"：它只把自己撑开，**不向 `content` 传递紧宽度**（内容拿到松约束）。后果：多行 `TextField` 缩到内在宽度（实测 728px 可用宽度下只有 300px），折行提前、块高变化。需要紧宽度时用 `Row([Container(expand=True, content=X)])`，监听器放最外层。
- 禁止在滚动 `Column` 内用 `Stack(fit=ft.StackFit.EXPAND)`：交叉轴约束无界 → 高度算成 `inf`，整块渲染不出来。叠层一律用默认的 `LOOSE`（按子项尺寸定型）。
- 禁止把"要不要显示"做成 `Container(height=0)` 还留着父级 `Column/Row` 的 `spacing`：**零高度子项照样占一个间距槽**，`Column` 会在空子项与下一个子项之间照画那段间距。实测代价：工具栏隐藏后源码视图顶部凭空多出 10 逻辑 px 的页面底色（真机 17 物理 px @DPR1.75），而控件树检查不出来（零高度容器确实在）。间距必须跟着子项一起开关——`views/editor/__init__.py` 的 `root_spacing(show_toolbar)` 是范例；像素护栏见 `.workbuddy/probe/plain_doc_shot.py::top_gap_px`。
- 禁止把 `ft.IconButton` / `ft.Dropdown` 放进需要紧凑行高的工具栏：**行高 = 最高子项**，二者有 Material 固有高度且**压内边距无效** —— `IconButton` 默认 40（`visual_density=COMPACT` 也只降到 32），`Dropdown` 恒为 48（即使 `dense=True` / `text_size=12` / `content_padding` 归零，内部 `InputDecorator` 的高度不减）。给 `Dropdown` 设 `height=` 能改外框但**会裁切内部文字**。紧凑替代：图标按钮用固定尺寸 `Container(ink=True, width/height=22, tooltip=...)`（见 `views/status_bar.py`），语言/选项选择用自绘触发器的 `PopupMenuButton`（见 `views/code_block.py`）。
- 禁止修改 `page.theme_mode` 于渲染期之外（`App` 渲染期间同步写入保证 `_current_colors()` 取色一致）。
- 键盘事件只经 `KeyDispatcher`（`views/key_bindings.py`）分发：`page.on_keyboard_event → KeyDispatcher.handle(e)`；`actions_ref` 传 `ActiveActionsRef(get_active_nav)`（`app/_focus_router.py`）**每次按键现查焦点视口**（diff > split > 单编辑器，读 `split_editor_ref` / `active_pane_ref` / `diff_active_pane_ref` 而非渲染快照）；禁止在别处直接挂接键盘事件处理编辑动作。
- 焦点域（“焦点在哪，键位就作用在哪”）统一收敛在 `views/native_scope.py`：每个外部原生输入框用 `native_focus_hooks(ref, name)` 登记**具名域**（`DOMAIN_DOC_SEARCH` / `DOMAIN_DOC_REPLACE` / `DOMAIN_GLOBAL_SEARCH` / `DOMAIN_GLOBAL_REPLACE` / `DOMAIN_SIDEBAR_FILTER` / `DOMAIN_GIT_COMMIT` / `DOMAIN_FILE_RENAME`），同一 ref 下**每个输入框一个独立 token**（同名会被 A→B 切换的 on_blur 误清）。禁止只靠 on_blur 收尾：浮层 / 面板被隐藏、卸载、重建时 Flet 不一定补发 on_blur，残留 token 会让后续 Backspace / Ctrl+B 被外部域门控整段吞掉——编辑器拿到焦点（`ctx.on_editor_focus`）、点击编辑区（`_cursor._on_tap_line` / `_on_tap_doc_end`）、代码块 / 公式 / 表格聚焦、面板切换（`Sidebar` effect）、命令式交还焦点（`App.return_to_editor` / `EditorActions.focus_document`）都必须调 `release_foreign_focus`。
- 禁止让程序化光标移动把键盘焦点从外部输入框抢回编辑器：`views/editor/_focus.py::_focus_cursor_field` 在 `foreign_focus_active(native_input_ref)` 时直接 return（否则在文档搜索框里按 Enter 跳下一个匹配后，后续输入 / Backspace 会打进文档）；只有“明确要回编辑器”的入口（点击 / `take_document_focus` / `return_to_editor`）才先收回焦点域再聚焦。

**全局扩展入口与规范**：

- 编辑器新动作：在 `views/editor/_actions.py` 实现 → 写入 `EditorActions`（`core/actions.py`）对应字段（必填，不许 Optional）→ `views/key_bindings.py` 或 `app/_keyboard.py` 路由。
- 新增设置项：`config/settings.py` 的 `DEFAULT_SETTINGS` 加默认值（深合并自动补齐老 `settings.json`）→ `views/settings_dialog.py` 加 UI → `app/_settings_controller.py` 接更新。
- 新增 Markdown 扩展语法开关：`parser/options.py` 声明字段与 `EXTENSION_SETTING_KEYS` → `parser/_inline.py` 按配置门控规则（关闭即退回字面文本）→ `config/settings.py` 加默认键 → `settings_dialog.py` 加开关 → App 渲染期同步 `set_active_extensions` + `use_effect` 调 `parser.reparse_document` 重解析已打开文档；渲染层需带 `extensions_sig`（`LineView` / `TableView`）才能让整行单个包裹段这类“段数不变”的场景失效 memo。
- 新增行内段类型：`models/document.py` `SegType` 加枚举 → `parser/_engine.py` 包裹器表 → `styles.py` `segment_style` 加样式 → `utils/segment_helpers.py` 更新 `PREFIX_SEGTYPES`/`MONO_SEGTYPES`/`WRAP_SYNTAX`/`display_text` → 补 `tests/test_parser_roundtrip.py` 用例。
- 新增块类型：`models/document.py` `BlockType` → `parser/block.py` 块级正则 → `views/editor/_render.py`/`views/line_view.py` 渲染分支。
- 新增测试：`tests/test_<模块>.py`，命令 `python -m tests.test_<name>` 或统一 pytest。
- 面向 Flet 写代码时遵循 `.trae/skills/flet-skill/SKILL.md`（声明式范式、Hooks 铁律、`ft.run`/`page.render` 启动约定）。
- 适配 cs-ui 组件（范例：`views/tab_bar.py` 的 `TabBar` 用 `ui.AdvancedTabs`）：**通用能力改 `../cs-ui`**
  （可调尺寸 / 新插槽 / 扩展点等，改完跑 cs-ui 的 `scripts/_*_logic.py`、`_doc_check.py`、`gen_ui_registry.py`），
  **应用语义留在本项目**（投影、回调映射、文案、业务动作）。两处约定：
  - 组件只写**主题角色**（`ft.Colors.PRIMARY / SURFACE_CONTAINER_LOW / OUTLINE_VARIANT /
    ON_SURFACE_VARIANT / SURFACE_CONTAINER_LOWEST` 等）→ 角色由 `styles.cs_color_scheme(mode)`
    从 app 调色板映射（`bootstrap` 装进 `page.theme` / `page.dark_theme`）。新增 cs-ui 组件用到
    未映射的角色时，在 `cs_color_scheme` 里补一行对到 `Colors` 同义档位，别在 views 里写死色值。
  - 通用组件若同时持有内部状态（如 `AdvancedTabs._items/_active`），应用状态仍是**唯一真相**：
    回调只把事件交回应用控制器，应用重渲染后经 `use_effect` 把投影 `set_tabs(...)` 回灌；
    关闭类回调返回 `False` 拦下组件自删（否则两边各写一次必然错位）。

## 4. 顶层红线规则（禁止修改清单）

- 禁止给透明光标 TextField（`views/cursor_layer.py`）设置 `value` 属性或改用受控值同步，后果：Flet 重渲染同步 value 打断 IME 组合态，中文输入丢字/跳变；清空内部 value 必须维持 `use_effect([clear_value_seq])` 异步清空机制。
- 禁止拆散 `views/editor/_cursor.py`（光标/IME 输入核心组为紧耦合设计），后果：跨文件状态同步引入光标跳动类回归。
- 禁止改动 `utils/font_shaper.py` 的整形语义（cmap / hmtx / GSUB liga·calt / GPOS kern）与 `utils/text_layout.py`、`views/pixel_layout.py` 的 letter_spacing=0.25/字形补偿、CJK 字体回退切分逻辑（回退片段用 cs-ui 等宽回退链首位的随包普惠体整形，汉字 0.984em；不可用时才退回 1em/字），后果：光标 X 与渲染层 TextSpan 像素级对齐失效，偏移随字符数线性累积。
- 禁止重新引入 Pillow / uharfbuzz 等图像与字体第三方库，或改动 `utils/image_size.py` 的尺寸口径（取图像自身像素宽高、不套 EXIF 旋转、认不出的格式返回 None），后果：依赖回到带 C 扩展的库，且「量出尺寸却渲染不出来」的图片会出现错配占位；解析器由 `tests/test_image_size.py` 守护。
- 禁止在项目内重新引入字体文件、字体文件路径、`page.fonts` 赋值或写死的字体族名（含 "Alibaba" / "NotoSansMonoCJKsc"），后果：渲染侧与测量侧两份清单开始漂移，“界面一半用新字体”且光标宽度失准；字体只从 `ui` 取（`ui.apply_fonts` / `FONT_MAIN` / `FONT_MONO` / `FONT_BOLD`），由 `tests/test_font_source.py` 守护。显式写 `font_family` 的文本/输入框必须同时带上对应回退链（`FONT_MAIN_FALLBACK` / `FONT_MONO_FALLBACK`，取自 `ui.body_font_fallback()` / `ui.monospace_font_fallback()`）；界面文案含中文一律用正文族 `FONT_MAIN`，代码正文保持等宽族 `FONT_MONO` + 回退链（链首位是随包普惠体 Regular / Bold，中文注释与整页字体风格一致）。参考写法：`styles.mono_text_style()`（等宽样式工厂，按字重选中文回退面，源码模式 `views/raw_editor.py` 即此写法）、`views/_frontmatter.py` 的 `_face()` 与 `_value_style()`。
- 禁止在渲染层与光标层使用不同的断行算法：两者必须共用 `_line_visual_layout`（软换行），后果：换行点不一致导致光标 Y 定位与渲染文本错位。
- 禁止在光标 / 命中 / raw→flat 映射里假设 `"".join(seg.raw) == line.raw` 后整行按 raw 重测（`measure_text_offsets(line.raw, …)`）：解析器会剥离内容首尾空白（`parse_inline`），前缀也可能与源码存在空白差异；必须走 `segment_helpers.align_segments_to_raw`（仅空白容差对齐，段间被剥离空白零宽、行尾保留可落点宽度）保留逐段字体/字号测量。列表 / 标题 / 任务前缀 raw 由 `_detect_block` 记录源码实际字符（`_make_prefix_segment` 优先使用），保持段拼接与行源码一致。后果：提示卡内嵌套无序列表 / 带多余空格或行尾空白的行会退回整行正文字体混算，光标与点击位置整体漂移（护栏：`tests/test_callout_nesting.py`、`tests/test_inline_code_cursor.py`）。
- 禁止在高频编辑路径用 `reparse_line` 替代 `reparse_line_atomic`，后果：单次编辑触发 2-7 次 observable 通知，大文档输入卡顿。
- 禁止原地修改 `lines[i].raw`（或任何 observable 集合元素字段）后直接 `document.lines = lines` 而不创建新 `Line`/`Segment` 对象，后果：observable 浅比较判定未变化，UI 不重渲染（表格 `add_col`/`set_align` 等结构操作已踩过此坑）。
- 禁止删除 `core/actions.py` `EditorActions` 任何字段或改为可选默认值，后果：构造时缺失参数直接 `TypeError`，全部键盘动作与 App 层联动失效。
- 禁止移动 `views/key_bindings.py` `KeyDispatcher.handle` 中「向外选区拦截块」到 layer 判定之后，后果：outward_sel 激活时 `cursor_li is None` → layer=browse，Backspace 误路由到 SelectionArea 删除分支。
- 禁止将 `core/history.py` `EditHistory` 固定容量 50 改为无界，或把行级 `LineEditSnapshot` 改为全文 `EditorSnapshot`，后果：大文档撤销栈内存膨胀。
- 禁止使同行输入时 `cursor_text_field` 的 `key` 发生变化（key 基于 `li + nav_seq`，仅撤销/重做等强制重建场景递增 `nav_seq`），后果：TextField 重建打断 IME 组合态。
- 禁止移除渲染层 Text 与 cursor TextField 共用的同一 `StrutStyle`（`force_strut_height=True`，仅适用于 `views/cursor_layer.py` 的**单行浮层光标**），后果：光标 baseline 与渲染文字 baseline 错位。
- 禁止删除代码块编辑框的 `strut_style=_edit_strut(size)`（`views/code_block.py`，`force_strut_height=False`）。注意这与上一条**取相反的值、且不可统一**：单行光标层是"TextField 浮在一个视觉行上"，两层都能钉死同一行高；代码块叠层是"多行 TextField 压在**多行 `ft.Text`** 上"，而 **`ft.Text` 没有 `strut_style` 字段**（已核实），只能反过来让 TextField 不强制行高。缺省时 Flutter 会自造 `force_strut_height=True` 的 strut 把每行钉在 `size×height`（16×1.5=24px），而 `ft.Text` 取"该行所有 run 的自然行高最大值"—— 行内一旦有字体回退字形（中文注释、emoji）就变成 25px，于是**每过一个中文/emoji 行，可见文字相对光标下移 1px**（折行中文注释一次 2px），越往下越明显，即"光标逐行上飘"。后果：编辑态光标与渲染文字纵向错位。
- 禁止绕过 `ft.memo` 缓存约定随意增删 `views/line_view.py` 的 prop（非激活行 prop 集合必须稳定），后果：光标移动触发全列表重渲染，性能退化。
- 禁止在 `views/editor/_fence.py` 之外给 CODE/TABLE/MATH 岛屿接入 active/draft 编辑系统，后果：独立岛屿架构被破坏，光标跳动；岛屿聚焦期间必须保留 `code_focus_ref`/`table_focus_ref` 守卫让 KeyDispatcher 放行原生键。
- 禁止用 `ft.PopupMenuButton` 实现右键菜单（项目约定统一 `ft.ContextMenu`），后果：与既有菜单体系（手动 `open(global_position=...)`、`secondary_trigger` 控制）不兼容。
- 禁止绕过 `views/_menu_items.py` 直接构造 `ui.PopupMenuItem(...)`（右键 / 弹出菜单项一律用 `menu_item` / `menu_separator`；`checked=` 选项类用工厂参数而不是 Material 的 `checked` 字段），后果：退回 Flet 默认 48px 行高、无统一字号与危险色，菜单视觉散掉（`tests/test_context_menu_style.py` 源码级扫描守护）。
- 禁止直接解析/编辑 `settings.json` 而不经 `config/settings.py` 深合并，后果：新增默认键缺失导致老用户 `KeyError`。
- 必须将 flet 的 `DeprecationWarning` 视为错误（`pyproject.toml` 已配置 `filterwarnings = ["error::DeprecationWarning:flet.*"]`），后果：使用废弃 API 时测试直接失败。
- 必须保持 `models/__init__.py` 重新导出全部公共符号（`from models import Document` 等引用兼容），后果：外部引用断链。
- 必须使用 `dispatcher_ref`（每次渲染同步最新 KeyDispatcher 实例）而非空依赖 effect 闭包捕获，后果：快捷键修改后不生效。
- 禁止给纯文本文档（`Document.plain=True`，整篇一个 CODE 行）的 `line.raw` 套 ``` 围栏：`line.raw` **就是文件正文本身**。后果：保存时围栏被写进 `.py`/`.txt`，源码文件被污染（`views/editor/_fence.py::on_change_code` 与 `views/editor/_blocks.py::change_lang` 已按此分流）。
- 禁止在纯文本文档上执行块级转换（`set_block`）或空块 Backspace 整体删除：整篇只有一个块，转换即摧毁纯文本形态、删除即清空文档结构（两处均已早返回；`handle_code_exit` 同样不许跳出，否则往源码里插入空段落行）。
- 禁止在侧边栏 / 加载器 / 快捷方式解析三处各写一份扩展名表：「这个文件能不能当文本打开、用哪个语言高亮」只由 `utils/text_formats.py` 回答（`lang_for_path` 的 `None` 与 `""` 含义不同：前者=不支持，后者=纯文本无分词）。
- 禁止纯文本文档保存时丢掉原编码与原换行：写盘必须带 `encoding=_encoding_for_write(doc)`，且 `Document.encoding/eol` 由装载层（`services/document_loader.py`）填。后果：GBK 的 .py 里有 `# -*- coding: gbk -*-` 时会被改成 UTF-8 而直接语法错误；CRLF 文件 diff 全红。
- 禁止给纯文本文档的代码块套"卡片"（圆角 / 边框 / 阴影 / 头部行 / 块级留白）：源码视图**就是编辑器视口本身**，四层留白（`wrap_block(pad_v=0)`、块容器 padding、`page_padding` 返回 0、`ListView` 左右 padding）必须同时归零，编辑区底色也要用代码块底色。后果：编辑区里浮出一张卡片 + 代码下方露白像被截断，与桌面端直觉冲突（`tests/test_plain_text_docs.py` 的 `flush_with_viewport` / `has_no_header_row` 守护，变异 n=90/93/94/95）。
- 禁止在对比标签里用 `parse_markdown` 解析两侧内容：一律走 `services/document_loader.parse_document_text`（按扩展名分派，并把 `eol` / `encoding` 落进 `Document`）。后果：同一个 `.py` 在编辑标签里是带语法高亮的代码块，在对比标签里却是「`# 注释` 成一级标题、`- x` 成列表」的散文，差异根本无从看起；且编码丢失后保存会把 GBK 的 `.py` 写成 UTF-8（`tests/test_plain_diff.py` 的 `parse_document_text_routes_by_extension` / `compare_builds_plain_documents_for_source_files` / `compare_keeps_gbk_encoding_for_save` 守护，变异 n=99/100）。
- 禁止把纯文本文档的 diff 标记留在**块级**（`wrap_block(diff_mark=…)`）：整篇只有一个逻辑行，块级染色会把整个文件罩成一片色。这类文档的差异必须下沉到**代码逻辑行**（`code_diff_marks` / `code_diff_gaps` / `code_diff_ranges` → `views/code_block.py`，分流入口是 `views/editor/__init__.py` 的 `_plain_diff`）。后果：对比视图里看不出「哪一行不同」，只剩一条整块色带（变异 n=101）。
- 禁止恢复崩溃草稿时用 `parse_markdown` 兜底：一律走 `services/recovery.load_backup_document`（从备份元数据取 `original_path` → `parse_document_text`）。上面那条只说了"对比"，而"把文本变成 `Document`"的入口还有恢复——漏掉它的后果是同一个 `.py` 在编辑标签里是代码块、崩溃恢复回来变成散文（`tests/test_plain_diff.py::test_restore_backup_parses_py_as_plain_document` / `test_open_backup_in_new_tab_loads_plain_document` 守护，变异 n=110）。恢复提示的行数同理不许数 `doc.lines`（纯文本恒为 1，会报"共 1 行"），要数序列化后的正文（变异 n=111）。
- 禁止让 `views/code_block.py::_emphasize_spec` 的字符级切片吞字或重排：拼接结果必须**逐字等于**分词原文（`test_emphasize_spec_keeps_text_intact` 守护，变异 n=107）。强调态只允许改 `TextStyle.bgcolor`，不许改动 span 顺序或文本内容 —— 这类缺陷只在对比视图里出现（代码缺字），最难被发现。
- 禁止在对比视图的**编辑态**插入对齐占位行：原生 `TextField` 的文本是连续的，插空行会让底色与字形错位（`_read_column` 用 `not is_editing` 关掉）。占位行高度也必须用代码行自身的 `text_h`，不能用段落行高（差异算法给的 30px 常量会让两侧越往下越错位）。
- 禁止让 `LineLayoutCache` 用「一行文本」的高度给围栏岛屿占位：必须传 `fence_height=_estimate_line_height`（`views/editor/_scroll.py` 已接）。浏览态拖选的 (行号, 偏移) 全靠 `hit_test` 的 Y 二分反算，一个 216px 的代码块被当成 ~26px 后，指针落在块中部却命中块下面好几行的段落 —— 症状是「从代码块前面/后面拖选，代码块永远选不上」，而控件树上完全看不出来（`tests/test_code_block_selection.py::test_fence_height_puts_hit_test_inside_the_block` 守护，变异 n=112/114）。围栏行高度变化后还要**额外作废**该缓存（它只在行数变化时清空，而"改代码"不改行数）。
- 禁止给围栏块（代码块/表格/公式/TOC）写行内字符级选区：`_build_highlight_map` 必须整块给 `(0, len(raw))`，`extract_outward_text` 必须整块取 raw，渲染层只吃 `is_selected` 布尔值。围栏块的 raw 是 ```` ```lang\ncode\n``` ```` 与屏幕上代码列不是同一套坐标，按偏移切会得到空串或半截围栏，而半截围栏粘回去就是坏文档（变异 n=115/116/117/118）。
- 禁止让删除/剪切/回车在选区覆盖围栏块时留下半截围栏：`_compute_delete_result` 必须把围栏端点吸附到整块（起点 0、终点 `len(raw)`，与 `_build_highlight_map` / `extract_outward_text` 的整块口径一致）；合并行原本是围栏块时必须用 `parse_markdown` 重建新行替换（`reparse_line_atomic` 不会把 CODE/MATH/TABLE 转回普通块，纯文本文档除外：原地 reparse 才是正文形态）。`tests/test_code_block_selection.py` 从 `handle_outward_cut/delete/enter` 入口守护（变异 n=119/120/121/122 已同步改写）。
- 禁止控制器闭包运行时调用与自身装配槽同名的 `ctx.set_*`（如 `ctx.set_active_pane` 在 `app/__init__.py` 装配后已被控制器函数覆盖），必须在 `build_*(ctx)` 构造期先捕获原始 state setter 再使用，后果：闭包读到自身 → 无限自调用 `RecursionError`（已踩坑，`tests/test_split_editor.py` 有装配覆盖回归测试）。
- 必须维护拆分编辑组不变式：`active_index == 焦点侧组激活索引`（经 `app/_tab_management.py` 的 `activate_index` 统一维护）；拆分态下右组不可为空（`do_close_many` 右组清空时自动收起拆分）。后果：手写 `set_active_index` 绕过统一入口会破坏标签行 / 编辑器 / 焦点三处状态一致性。
- 禁止绕过应用状态去改 `AdvancedTabs` 的内部 items / active：App 的 `tabs` state 是标签栏的唯一真相。
  `views/tab_bar.py` 的 `TabBar` 只是适配层 —— 选中 / 关闭 / 新建 / 拖拽排序 / 菜单动作都只把事件
  交回 App 控制器（`select_tab / close_tab / new_doc / on_tab_context_action / reorder_tabs`），
  `on_close` **恒返回 `False`**（不删组件内部项），App 重渲染后由 `use_effect` 把投影
  `set_tabs(items, selected_index)` 回灌（签名没变不调用）。后果：两边各写一次 → 索引错位 /
  关闭确认与组件自删打架。标签 key 必须是 `_tid`（`new_tab()` 分配的进程内唯一 id，标签栏与
  拖拽排序都按它定位）；**任何新建标签都必须走 `new_tab()` / `append_and_activate`** —— 手拼
  tab 字典没有 `_tid`，拖拽排序会把它当作不在显示列表里而静默失败（初始标签已在 App 初始化
  处改走 `new_tab`）。`reorder_tabs(keys)` 只重排「某一组的全部标签」占据的那些位置（另一组原地
  不动）、不 bump 会话（位置变了 ≠ 文档变了，编辑器不重建）。`tests/test_tab_bar_advanced.py`、
  `tests/test_tab_management.py::TestReorderTabs` 守护。
- 同文件多副本必须共享同一 `document` 对象（拆分开启 / 跨组打开时直接引用，非 re-parse 复制），且所有元数据变更（dirty / mtime / 路径 / 外部重载）必须按 document 身份（`is` 比较）同步所有副本、自动保存与定时备份必须按 document 身份去重。后果：副本内容与脏标记不一致——关闭确认误判、同内容双写盘、另一副本保存被误判为外部修改。
- 禁止在 `ACTION_REGISTRY` 登记**没有实现与分发分支**的动作：注册表是「设置 → 快捷键」面板的数据源，面板会为每一项渲染可编辑键位框，用户会看到「Ctrl+U 下划线」这类键位并可自定义，按下去却毫无反应。新增动作必须同时具备 `EditorActions` 实现 + `views/key_bindings.py` 的分发分支，`tests/test_shortcut_reachability.py` 会拦住"只有注册、没有接线"的条目。
- 禁止给全局窗口级动作的键位匹配只读单层配置：`_GLOBAL_ACTIONS` 的执行早于 layer 判定（保证两层行为一致），键位必须经 `KeyDispatcher._global_targets()` 取**浏览层 ∪ 编辑层 ∪ 表内默认**（并剔除空串，否则纯修饰键事件 `combo == ""` 会误触发）。只读浏览层会让「设置 → 快捷键」里编辑态那行改的键位被静默忽略。
- 禁止让 `toggle_word_wrap` 脱离 `alt+z`：README 核心特性、状态栏 tooltip、上下文菜单三处都向用户承诺 `Alt+Z`（VSCode 约定），默认键位必须与之一致；改键位时三处文档 + `DEFAULT_SHORTCUTS` + `_GLOBAL_ACTIONS` 必须同步（`tests/test_shortcut_reachability.py` 守护）。
- 禁止在解析路径放弃 `models/document.py` 的 `new_segment` / `new_line` / `new_document` 快速构造器（回退到常规 dataclass 构造），后果：构造器逐个字段触发 observable 通知，3 千行文档解析/构造耗时回到 2.4s 级。注意 `segments` / `lines` 仍须包装为 `ObservableList` 且归属正确对象，否则编辑期的原地变更（`insert` / `__setitem__` / `__del__`）不触发重渲染。
- 禁止把行视图窗口化的未构建区改回「占位控件」，**必须**用 `ListView.padding`（`views/editor/_render.py` 的 `line_padding()`，常量、零列表项）。后果：占位控件是列表项，而 `build_controls_on_demand` 下 Flutter 的 `maxScrollExtent` 由「已布局项平均高 × 项数」外推、**只认真正布局过的项**——占位落在布局窗口外就永远不被计入，实测 1555 行文档滚动范围只剩 4793px（真值 ≈50000），文档后 90% 滚不到；同时项数 = 总行数，编辑期控件树 diff 成本退化为 O(文档总行数)（实测单次重渲染 4.46ms → 39.58ms）。注意 padding 只解决「未构建区」，**已构建区**的范围还要靠 `cache_extent` 覆盖整个窗口（见上一条「滚动范围」铁律），两者缺一不可：只有 padding 时，已构建项仍走外推，范围随视口移动而变。
- 必须成对使用 `_render.resolve_window()` 的归一化结果：`build_line_controls()` 构建的行区间与 `line_padding()` 计算出的留白必须来自**同一次**窗口归一化（含表格边界对齐 `_snap_window`），否则表格行高度会被重复或漏算，总高不再守恒（`tests/test_large_doc_open.py::test_padding_accounts_for_table_snapped_window` 守护）。
- 禁止为「绕过慢」而抬高 `_LARGE_DOC_LINES`（3000）或 `_WINDOW_ACTIVATE`（200）：前者是超大批量文档切源码模式的兜底防线，后者决定窗口化介入点，抬高阈值只会让「每击键重建 N 个 LineView 对象」的开销线性增长，并不解决控件个数问题。
- 禁止让对比标签（`diff_marks` / `diff_gaps`）进入窗口化：diff 间隙容器的高度不在行偏移前缀和里，窗口外留白会算错总高导致左右两侧错位（`views/editor/__init__.py` 渲染入口已显式排除，`test_diff_mode_is_not_windowed` 守护）。
- 禁止把顶栏（标签行 `views/tab_bar.py` / 大纲头部 `views/outline_panel.py`）的高度交给 Material 固有尺寸控件决定：两处内容带必须显式定高 `styles.TOPBAR_H`。标签行本体是 cs-ui 的 `AdvancedTabs`（`tab_height=TOPBAR_H`：标签面 / 定位槽都等于它；栏总高 = `tab_height + 1px` 底边线，cs-ui 的「底边线外挂在标签高度之外」与大纲头部「定高 32 + 外挂 1px 线」同构），行内**不得出现 `ft.IconButton` / `ft.Dropdown`**（固有高 40 / 48，`visual_density=COMPACT` 也只降到 32）——**行高由最高子项决定，压内边距无效**；图标按钮统一用固定尺寸的 `Container(ink=True)`（cs-ui 组件的关闭 × / 新建 + / 滚动箭头也是这个做法，命中盒随 `tab_height` 收）。另：底边线必须挂在定高内容带**之外**，`Container(height=H, border=bottom 1px)` 的总高**就是 H**（边线被算进 H 内），会让两列底线差 1px 不共线。后果：编辑区与大纲列交界处出现可见台阶，顶栏被切成两段（改前实测差 12px）。`tests/test_topbar_height.py` 守护。

- 标题文字的取色口唯一：编辑区、侧栏大纲（`views/toc.py`）、文档内 `[toc]` 卡片（`views/line_view.py` 的 `BlockType.TOC` 分支）都必须走 `styles.heading_text_color(level, c)`，字重走 `block_weight(BlockType.HEADING, level)`（编辑区）/ `styles.outline_heading_weight(level)`（大纲与目录卡片）。禁止在任何一处另写 `c.heading_colors.get(...)`、另起一套字重分级（如「H1/H2 加粗、其余常规」）或写死颜色值。后果：大纲条目与正文标题不再逐级对应（改前大纲文字统一为正文灰 `#1F2329`，只靠 3px 色条区分级别，扫一眼认不出条目是哪一级），且切主题时四处各自漂移。另：`styles.heading_text_color` 的取色口**不得**替换为「渲染时把当时的颜色字符串存进 prop」之类的快照方案——`_current_colors()` 在渲染期读取 `page.theme_mode`，快照会让切主题后大纲停在旧色。`tests/test_outline_color.py` 直接比对「大纲渲染出的色/重」与「编辑区**真渲染输出**（`raw_to_visible_spans`）」，并锁定大纲字重 == 编辑区字重整体降一档（12px 紧凑列表的档位换算，不产生同重级别）。
- 禁止让侧栏大纲与文档内 `[toc]` 卡片出现第二套视觉规则：条目的缩进步长、色条宽度可以按容器密度不同（侧栏 14px/3px、卡片 16px/2px，因为卡片本身有边框与内边距），但**颜色与字重必须同源**（见上一条），否则两者会逐渐漂移成两个组件（`test_toc_card_matches_outline` 守护）。

- 禁止在 `async def`（事件循环线程）里直接做目录遍历、备份全文读取或远程图片下载：哪怕函数名叫「清理」也一样。2026-12-10 两次 17s 假死就是 `_backup_loop` 同步调 `cleanup_old_backups` → `parse_backup_file` 全文读 4400 份 / 133MB 备份造成的。打包丢后台用 `await asyncio.to_thread(...)`，并把 `diagnostics.timed(..., inflight=False)` 标成非 in-flight（等待期间主线程是空闲的，占位会让看门狗指错操作）。`tests/test_runtime_health.py` 守护。
- 禁止让长会话里会持续增长的缓存没有上界：`.lnk` 目标、图片尺寸、字符宽度等按文档/路径计数，浏览几十份文档就能积累数千条。新增模块级 `*_cache` dict 必须同时给出淘汰策略；`runtime_audit.py` 会把无 `clear/pop/popitem` 的缓存列出来。
- 禁止把设置面板的头部（标题 / 说明 / **关闭按钮**）放进内容滚动区：右列必须是
  `[固定头部, 分隔线, 唯一滚动区]` 三段，头部与分隔线在滚动区**之外**。后果：快捷键 tab 有近百行，
  往下滚一点关闭按钮就滚出视口，用户必须滚回顶部才能关窗（本轮改动前即是如此）。
  `tests/test_settings_dialog.py` 对**五个 tab** 参数化守护「关闭按钮不是滚动容器的子孙」。
- 必须给设置面板右列的**外层 `Column` 与内层滚动 `Column` 都写 `expand=True`**：父级 `Row` 的
  交叉轴约束是「至多 740」（不是紧约束），外层列不加 `expand` 就按内容取高，内层滚动列拿不到
  **有界高度**——内容被卡片裁掉**且滚轮完全无效**（真机实测滚 6 次内容零位移，肉眼却看不出
  与「滚到顶」的区别）。后果：设置页在长内容下静默失去滚动能力。
- 禁止在设置面板使用 `ft.IconButton`（含关闭按钮）：Material 固有高 40、`visual_density=COMPACT`
  也只降到 32，**压内边距无效**，会把头部与行高顶开。统一用固定尺寸的
  `Container(ink=True, width/height=..., tooltip=...)`（`views/settings_dialog.py::_icon_button`），
  与顶栏 / 状态栏同一惯例。
- 禁止把设置面板的「关于」页与全局「帮助」菜单的 URL / 版本号各写一份：必须取自
  `config/app_meta.py`（唯一来源）。后果：外链或版本改了但某个入口忘了改，两处静默漂移，
  没有任何测试能发现不一致。

- 禁止延迟 `utils.log.setup()` 的安装位置：必须在 `src/cs_text_editor/bootstrap.py` 顶部、**早于 `import ui` / `import app`** 执行（`LOG = setup()`）。这是「最早安装」原则——项目自己的模块在导入期就可能抛异常，日志装晚了这些异常就没有任何痕迹。后果：启动即崩时零现场，只能靠逐段注释代码二分。
- 禁止移除 `utils/log.py::attach_flet` 对 `page.run_task` 的异常现场包装（`_instrument_run_task` / `_report_task_failure`）：flet 的 `page.run_task` 把协程异常 **re-raise 在 `concurrent.futures` 的完成回调里**（该模块只打一行 ERROR，既不写现场文件、logger 名字也不含 crash），而这是本项目最常用的异步入口（打开/保存/导出/自动保存全走它）。后果：所有 `page.run_task` 内的异常重新退化成「只有一行日志、无线索」。
- 禁止在热路径（逐字符输入 / 每行渲染 / 滚动回调 / 光标移动）打重活日志：日志虽走 `QueueHandler` 入队（写盘在后台线程、调用方 O(1)），但**入队之前的参数求值在调用方线程执行**。因此热路径禁止 `log.debug(f"...")` 形式的 f-string（**无条件先求值**，即使级别过滤掉了也白算）、禁止 `repr(document)` / `json.dumps(...)` 这类为了打日志而遍历大对象、禁止逐行/逐段打日志。需要时用惰性参数形式 `log.debug("x=%s", x)`，并只在排查期临时调 `DEBUG`。

**Git 版本管理（`services/git/` + `app/_git_controller.py` + `views/git_*`）**：

- 禁止把提交框的 `Ctrl+Enter` / `Ctrl+Shift+Enter` 登记进 `views/key_bindings._GLOBAL_ACTIONS` 或 `services/shortcuts.DEFAULT_SHORTCUTS`：该表会被并进 `_global_targets()`（浏览层 ∪ 编辑层 ∪ 表内默认），变成窗口级全局键，从搜索框 / 设置面板等其它焦点域抢走 `Ctrl+Enter`。提交快捷键只能走**具名焦点域**分支：`views/native_scope.DOMAIN_GIT_COMMIT` + `KeyDispatcher._handle_git_commit_box`（`_handle_foreign_only` 开头调用，早于动作表）。注册表里这两个动作刻意留空默认键位，默认值只在焦点域分支内兜底。另：原文模式快捷键两层统一为 `Ctrl+/`，旧版的编辑态 `Ctrl+Enter` 与一次性迁移逻辑均已移除。
- 禁止让 Git 差异视图 / 分支面板成为标签页：它们是挂在 `app/_render.py` 根 `Stack` 上的**覆盖层**（`GitDiffView` / `GitBranchMenu`，用 `visible` / `open_state` 控制）。做成标签会牵扯标签模型、脏状态、关闭确认与自动保存四条既有链路，违反「不侵入原有编辑能力」。
- 禁止把 Git 的异步任务直接写成 `page.run_task(协程对象)` 或 `page.run_task(同步函数)`：`run_task` 要求 `inspect.iscoroutinefunction(handler)` 为真，否则抛 `TypeError`——该异常只在日志里出现，用户看到的是「点了没反应」。控制器统一走 `_schedule(fn, *args)` / `_spawn(op, make_coro)`（只读，不占忙碌态）/ `_run(op, make_coro)`（写仓库，占忙碌态并在 `finally` 释放）三件套。
- 禁止让只读任务占用 `git_busy`：刷新 / 读历史 / 读提交详情不写仓库（不抢 `index.lock`），若也占忙碌态，切标签触发的自动刷新会闪出「正在执行 Git 操作…」并误拦用户紧接着的暂存/提交。只读一律 `_spawn`。
- 禁止把「丢弃更改」简化成单一路径：必须按状态条目三分支——已跟踪 → `discard_working`（`git restore --worktree`）；未跟踪 → `delete_untracked`（删盘，带仓库内 / 仅文件 / 内部路径保护）；**已暂存的新增文件** → `unstage_and_delete`（HEAD 里本就没有它）。写成「已跟踪 / 未跟踪」两分支时，`git rm --cached` 对纯未跟踪文件只会报 `did not match` 而什么都不删，用户会以为「丢弃没生效」（`tests/test_git_controller.py` 守护）。
- 禁止用 `os.path.relpath` 的异常来判定「文件是否在仓库内」：它对仓库外路径**不会抛错**，只返回 `..\..\x` 这类相对路径，判定会全部漏过（`open_file_history` 曾因此把仓库外文件当作仓库内文件）。必须用 `GitRepository.contains(abs_path)`。
- 禁止在 `main`/`views` 层直接拼 `git` 命令：命令构造、非交互环境变量、超时、错误分类（网络/权限/冲突/损坏/无仓库）全部收敛在 `services/git/`（`runner`/`porcelain`/`repository`/`errors`），控制器只做「调度 + 状态映射 + 用户可读提示」。
- 必须给 `git log` / `git status` 这类列表结果保留分页与上限：`porcelain.LOG_FORMAT` 输出由 `GitRepository.log(limit, offset, ...)` 分页消费（`DEFAULT_PAGE_SIZE=50`），diff 解析另有 `difftext.MAX_DIFF_LINES` 与渲染预算三层保护；去掉任何一层都会让「万行 diff 不卡顿」的要求失效。

## 5. 标准验证流程

按顺序执行（工作目录 = 项目根）：

1. **依赖一致性检查**：
   ```bash
   pip install -e .
   # 或仅校验已装版本满足约束：
   pip check
   ```
2. **单元测试执行**（`pyproject.toml` 已配 `pythonpath=["src"]`、`testpaths=["tests"]`）：
   ```bash
   python -m pytest tests/ -q -p no:cacheprovider
   # 单模块：python -m pytest tests/test_parser_roundtrip.py -q
   # 按主题：python -m pytest tests/ -q -k "sidebar or parser"
   ```
   **受限环境注意事项**：若 `%TEMP%` 不可写（沙箱 / 安全软件），依赖 `tmp_path`
   的用例会在 setup 阶段报 `PermissionError: [WinError 5]`（属环境问题，非代码缺陷）。
   此时改用工作区内临时目录：`python -m pytest tests/ -q --basetemp=tests/.tmp
   -p no:cacheprovider`，并把 `tests/.tmp` 加入忽略。

   ⚠️ 另一类**更容易误判为回归**的环境性失败：Agent 宿主若注入了删除守卫
   （`sitecustomize.py` 劫持 `Path.unlink` / `os.remove` 并在同一次工具调用内累计删除计数），
   那么**测试自身调用 `unlink()` 清沙箱文件的用例会直接抛 `SystemExit: 1`**
   （如 `tests/test_first_run_sample.py`）。报错栈里能看到 `[safe-delete]` 前缀 —— 见到它
   就说明是环境拦截，不要去改测试。判断方法：单独跑该文件仍失败、且失败点是 `unlink()`
   而非断言。同理，一次工具调用里连续跑多轮全量回归会累积删除计数，越往后越容易整体失败，
   此时以**最早那一轮的摘要**为准。

3. **进程内集成冒烟**（`tests/test_boot_smoke.py`，无需 Flutter 前端）：
   ```bash
   python -m pytest tests/test_boot_smoke.py tests/test_harness.py -q -p no:cacheprovider
   ```
   夹具 `tests/harness.py` 在进程内渲染真实 `App` 组件树，可点击控件、经
   `page.on_keyboard_event` 派发按键、驱动 effect 与重渲染。这是覆盖「组件装配
   断链 / 回调丢失 / 快捷键失效」的唯一自动化手段，改动 `app/`、`views/` 装配层
   后必须跑通。
4. **核心功能主流程验证**（GUI 冒烟，`python main.py` 或入口命令 `cs-text-editor`）：
   - 打开/新建 `.md` → 中文 IME 连续输入（不丢字、光标不跳）→ 行内格式 Toggle（Ctrl+B 两次包裹/取消）→ Backspace 行首合并 / Delete 行尾合并
   - Ctrl+Z/Ctrl+Y 撤销重做 → Ctrl+S 保存落盘 → Ctrl+\ 拆分视口 → 侧边栏文件树右键/拖拽 → Alt+Z 软换行下长行光标上下移动
   - 亮/暗主题切换后代码块高亮联动、`settings.json` 写入合法
5. **代码规范/类型检查**（ruff 配置于 `pyproject.toml`：line-length=100、target=py312、select=E/F/W/I/UP/B/C4/SIM/RUF，忽略 E501/RUF001-003）：
   ```bash
   ruff check .
   ruff format --check .   # 如使用格式化
   ```

## 6. 异常排查：日志在哪、怎么看

**先记住一句话**：定位异常不需要猜，去看 `logs/` 下的现场文件；拿不准实际路径就用
`python -c "from utils.log import log_file; print(log_file())"` 问日志自己。

**日志位置解析顺序**（`utils/log.py::setup()`）：环境变量 `CS_TEXT_LOG_DIR` >
开发态（项目内 `logs/`，由 `pyproject.toml` + `.git` 存在与否判定）> 平台标准目录。
启动时 `logs/app.log` 首行即**会话头**（会话 id / 应用与 cs-ui / Python / flet 版本 /
pid / cwd / 实际日志路径 / 级别），任何一条日志都能据此回连到具体是哪次运行。

| 现象 | 去哪看 | 关键读法 |
|---|---|---|
| 报错（同步路径） | `logs/app.log` 的 `[ERROR]` / `[WARNING]` 行 | 格式为 `[级别] 模块:行号 (线程名) 消息`，按 `模块:行号` 直达 |
| 报错（异步任务） | `logs/crash-*-task.log` | `page.run_task` 内的协程异常，含「异步任务异常 + 协程名」 |
| Flutter 侧报错 | `logs/crash-*-flet-callback.log` | 无 Python traceback，Dart 原文在 `[附加]` 的「事件:」一行，配全线程栈定位控件路径 |
| 未响应 / 卡死 | `logs/crash-*-freeze.log` | **主线程栈就是卡住的那一行**，不必复现；2026-12-10 两次 17s 卡死即由此定位到备份清理的全文读取 |
| 闪退 / 无任何输出 | `logs/crash-*.log` | 主线程未捕获 / 子线程异常 / 析构期异常三类现场 |
| 某操作「变慢了」 | 现场文件的时间线段 | 找 `+delta` 突增的那一笔，即慢在哪个动作 |

**崩溃现场文件 `crash-*.log` 的结构**（`utils.log.crash_snapshot`）：

1. 首行：中文现场标题（如「现场快照 · 主线程无响应 5.1s」），文件名本身是纯 ASCII；
2. `[异常]`：完整异常链（无 Python traceback 的 Flutter 错误改为 `[附加]` 里的事件原文）；
3. `[最近操作时间线]`：最近 64 个关键动作，每条带 `+delta` 增量秒数；
4. `[线程栈]`：`sys._current_frames()` 抓的**全线程栈**（主线程置首）。

现场写盘走**同步直写**而非常规的队列——崩溃路径上后台监听线程可能已经死了，
只有同步写才留得住最后那一笔。

**可复算的运行时审计**（一次性脚本都在 `.workbuddy/probe/`，不进版本库）：

```bash
py -3.12 .workbuddy/probe/runtime_audit.py        # 静默 except / async 内同步 IO / 无界缓存清单
py -3.12 .workbuddy/probe/backup_io_bench.py      # 备份全文读 vs 只读元数据头的 IO 对比
py -3.12 .workbuddy/probe/runtime_health_mutation_check.py  # 15 条护栏变异，必须全 KILLED
```

审计脚本报的是**待评估清单**而非「必须全改」：例如保存失败兜底路径里的
`write_backup` 是同步写盘，但那是防数据丢失的有意选择。新增异步循环时先跑一遍，
重点看 `async def` 里有没有目录遍历、全文读取、网络请求这类同步长调用。

**三个机制的分工**：

- **操作时间线**（`diagnostics.mark(event, **fields)` / `timed(...)`）：内存里的有界
  环形缓冲（`TIMELINE_SIZE = 64`），平时零 I/O，只在出「现场」时整体 dump。
  新增关键动作时顺手 `mark()` 一笔，下一次崩溃就有迹可循。
- **慢操作检测**（`diagnostics.timed("打开 · 读取解析", slow_ms=200)`）：超 `SLOW_MS=200`
  打 WARNING、超 `VERY_SLOW_MS=1500` 打 ERROR。**跨 `await` 的计时段必须传
  `inflight=False`**，否则看门狗会把「正在等 IO、主线程正忙着跑事件循环」误判成
  「界面卡死」，并在 freeze 现场里指错人。
- **卡顿看门狗**（`diagnostics.start_watchdog()`）：主线程心跳协程每秒 `beat()`，
  超过 `FREEZE_S=5.0` 未跳即判定无响应、抓全栈出 `crash-*-freeze.log`；恢复后再记
  一笔「界面已恢复（约 X s）」。同一次卡顿只出一次现场（不刷屏）。

**级别开关**：设置项 `settings.json` 的 `log_level`（默认 `INFO`，改后重启生效）；
环境变量 `CS_TEXT_LOG_LEVEL` **优先于**设置项。排查卡顿/时序问题时临时调 `DEBUG`。

**加日志的姿势**：`from utils import log as ulog` 会拿到模块级 logger；
新增模块统一 `log = logging.getLogger(__name__)`；异常留痕优先
`log.warning("...", exc_info=True)`（带栈）而非 `log.warning(str(e))`（丢栈）。

## 7. 重构基线（当前进度）

**验证基线**：`python -m pytest tests/ -q -p no:cacheprovider` → **1629 collected**。
较上一基线 1492 净增 137 = Git 服务层 97（`tests/test_git_porcelain` 18 / `test_git_difftext` 13 /
`test_git_errors` 24 / `test_git_repository` 42）+ Git 装配与交互 40（`test_git_controller` 23 /
`test_git_render` 7 / `test_key_bindings` 内 Git 快捷键 10）。
受限会话下（`%TEMP%` 不可写、或宿主删除守卫拦截测试内的批量删除、或**同一轮工具调用里反复跑全量**）
会有若干 `tmp_path` 类用例报 `PermissionError` / `SystemExit: 1` / 夹具 `AssertionError`，
属环境性、非代码缺陷，见第 5 节「受限环境注意事项」。判别方法：**以该轮最早的摘要为准**，
把报错模块单独重跑一次——全部通过即确认是环境性。

**已完成**：

- 删除根目录命令式草稿 `test.py`（遗留 `page.add()` 实验文件）。
- 新增 `tests/harness.py`（进程内声明式渲染夹具）+ `tests/test_harness.py`
  （夹具自检）+ `tests/test_boot_smoke.py`（真实 App 启动 / 快捷键冒烟）。
- **删除 `models/__init__.py` 兼容 re-export 垫片**：62 处 `from models import …`
  改为直接的 `from models.document import …`。
- **拆分 `views/sidebar.py`（2181 → 2090 行），消除视图层反向私有依赖**：

  | 新模块 | 承接内容 |
  |---|---|
  | `services/file_tree.py` | 文件类型图标映射、`scan_files` / `tree_signature` / `poll_fs_changes` / `filter_tree` / `flatten_tree` / `collect_text_paths` |
  | `services/search.py` | `build_query_regex` / `match_lines` / `search_in_file` / 反向引用替换一族 + 上限常量 |
  | `services/clipboard.py` | 剪贴板读写辅助（原在 `views/line_view.py`） |
  | `utils/toc.py` | `compute_toc` 标题派生（纯函数） |
  | `views/toc.py` | 大纲标题树渲染 + 级别色条（自包含行工厂） |

  随之消除的反向依赖：`views/doc_search.py` → `services.search`（原 `views.sidebar._*`）、
  `views/outline_panel.py` → `utils.toc` + `views.toc`（原 `views.sidebar._*`）、
  `views/table_view.py` → `services.clipboard`（原 `views.line_view._*`）、
  `views/editor/_blocks.py` / `_fence.py` → `utils.table_helpers`（原 `views.table_view._*`）。
  表格工具（`split_row` / `join_row` / `align_marker` / `is_table_separator`）已统一到
  `utils/table_helpers.py` 单一来源，视图层不再自带副本。

- **消灭编辑器/应用层的逐槽手工装配（Service Locator 的机械化部分）**：

  | 文件 | 变化 | 做法 |
  |---|---|---|
  | `views/editor/__init__.py` | 856 → 731 行 | 137 处 `ctx.x = cbs["y"]` → 单个循环；契约集合 `EditorContext.wiring_slots()` |
  | `app/__init__.py` | 926 → 877 行 | 80 处同型赋值 → 单个循环（含 `_RENAMED` / `_UNSTORED` / `_HAND_WIRED` 三类例外） |

  新增守护测试：`tests/test_editor_wiring.py`、`tests/test_app_wiring.py`（共 12 条），
  用 AST 静态校验「控制器返回 key == ctx 字段名」约定，改名漏改立即失败。

  过程中修出两个**真实缺陷**：
  1. `handle_outward_enter` 从未装配到 ctx（`ctx.handle_outward_enter` 退化为默认 no-op，
     即向外选区按 Enter 不换行）——已补进契约与字段。
  2. 装配顺序必须早于 `build_keyboard`：KeyDispatcher 构造期立即求值 `ctx.toggle_theme`
     等回调，循环放在其后会让 dispatcher 捕获默认 no-op（Alt+T / Ctrl+Shift+B 静默失效）。
     该顺序由 `test_wiring_runs_before_keyboard_construction` 守护。

- **编辑器工厂显式依赖契约**：新增 `views/editor/_contracts.py`（19 个 `Protocol`，
  共 515 行），每个 `build_xxx(ctx: XxxEnv)` 的签名即依赖清单（只列该工厂实际读取的
  ctx 字段）。字段集合由 AST 静态提取，`tests/test_editor_contracts.py`（5 条）守护
  「契约 == 实际读取」；`EditorContext` 结构性满足全部契约，运行期零变化。

- **修正 README 快捷键表失真**：浏览态/编辑态两张表改为从
  `services/shortcuts.py::ACTION_REGISTRY` 生成（唯一事实来源）；新增「编辑态补充」
  收录未登记进注册表的固定键；并修正三处与实际实现不符的描述：
  删除线实际是 `Ctrl+D`（原写 `Alt+Shift+5`）、**`Escape` 已不再切换侧边栏**
  （源码注释明确 "Esc 不再切换侧边栏"，侧边栏固定 `Ctrl+Shift+B`）、
  下划线 `Ctrl+U` 与插入图片 `Ctrl+Shift+I` 的默认绑定已不在 `DEFAULT_SHORTCUTS` 中。
  另补登记 `paste_plain`（原先有默认绑定但设置页不可改）。

- **应用层控制器显式依赖契约**：新增 `app/_contracts.py`（9 个 `Protocol`，260 行），
  `build_xxx(ctx: XxxEnv)` 签名即依赖清单。`tests/test_app_contracts.py`（6 条）守护。
  过程中修出**真实缺口**：7 个槽位（`doc_search_*` / `open_doc_search` /
  `close_doc_search` / `global_search` / `open_external`）被 `build_keyboard` 读取，
  但 `AppContext` 从未声明它们——运行期靠动态 `setattr` 存在，静态不可见；已补进声明。

- **继续拆分巨型文件**：

  | 文件 | 变化 | 迁出内容 |
  |---|---|---|
  | `views/sidebar.py` | 2085 → 1671 | 424 行通用 UI 部件工厂 → `views/_widgets.py`（右键菜单 / 拖拽 / 行容器 / 搜索框 / 空态） |
  | `views/key_bindings.py` | 1306 → 1229 | 组合键原语 → `views/_combo.py`（`combo` / `extract_printable_char` / `NON_PRINTABLE_KEYS`） |

  累计：`sidebar.py` 2181 → 1671（-23%）、`key_bindings.py` 1219 → 1229（净持平，
  原基线为 1219，后因补功能增至 1306，本轮拆出 88 行）。

- **拆解 `KeyDispatcher.handle()` 单体（423 → 239 行）**：按关注点抽出四个方法，
  每个都是原代码的等价搬移（`if matches(...) → 动作 → return` 序列改为返回 bool +
  单处早退调用，逐段用 AST 校验「每个子句都以 return 结束」后才落盘）：

  | 新方法 | 行数 | 关注点 |
  |---|---|---|
  | `_handle_global_shortcuts` | 143 | 两层均生效的全局键链（文件/标签/视图/行内格式/搜索替换） |
  | `_handle_multi_cursor_clipboard` | 51 | 多光标下 Ctrl+C/X/V 同步所有光标选区 |
  | `_sync_modifier_keys` | 21 | 页面级事件 → editor `*_pressed_ref` 的修饰键同步 |
  | （原 `handle` 保留） | 239 | 捕获模式 / 焦点门控 / layer 判定 / 分发 |

- **拆分 `views/line_view.py`（1820 → 1054，-42%）**：先下沉 `wrap_block` 解除导入环，
  再迁出前置元数据整组：

  | 新模块 | 行数 | 内容 |
  |---|---|---|
  | `views/_block_frame.py` | 109 | `wrap_block`（块级容器包裹：缩进 / 引用边框 / 高亮 / diff 背景）——**必须先下沉它**，否则 `_frontmatter` 依赖它会与 `line_view` 成环 |
  | `views/_frontmatter.py` | 697 | `render_frontmatter`（原 612 行）+ `parse_yaml_pairs` / `pairs_to_yaml` / `drag_src_idx` / `reorder_pairs` |

- **修复行渲染分支的 3 处真实缺陷**（新增 `tests/test_line_render_branches.py` 时发现）：

  1. `_render_code_block` / `_render_frontmatter` 调用 `_wrap_block` 时**漏传必填位置
     参数 `base`** → 任何代码块 / YAML 前置元数据渲染都必然抛 `TypeError`；
  2. 由此连带 `on_code_blur` 与 `on_change_lang` **位置参数整体错位一位**（失焦回调
     被当作换语言回调）；
  3. 修复：两个渲染函数签名补上 `base: int`（与调用点参数顺序一致）。

  这 3 处此前**零测试覆盖**（渲染层 `ft.Control` 无法断言内容），因此长期潜伏。
  新测试用「调用点位置参数 vs 签名逐位比对」+「在组件渲染上下文内真实调用一次」
  双重锁定；已反向验证：把 `base` 从签名移除时该测试立即失败。

- **拆分 `views/rendered_line.py`（1200 → 668，-44%）**：

  | 新模块 | 行数 | 内容 |
  |---|---|---|
  | `views/_line_helpers.py` | 81 | 行级小工具：可见性 / 行内公式 / 图片段 / 行样式 / 链接打开 |
  | `views/_spans.py` | 483 | TextSpan 变换与视觉行切片：选区高亮 / 任务淡化 / 前缀剥离 / 搜索着色 / raw→flat 映射 / 软换行切片 |

  两组都不引用 `RenderedLine`（已用 AST 逐一确认），因此抽出后 `rendered_line`
  单向依赖它们，无导入环。调用点统一带模块前缀（`_spans.xxx` / `_line_helpers.xxx`）。

- **收紧静默异常（7 处）**：`views/editor/_scroll.py` 的 5 处与
  `views/key_bindings.py`、`views/editor/_clipboard.py` 各 1 处，原来是
  `except Exception: pass`——现在改为只容忍**预期**异常
  （`AttributeError` / `RuntimeError`：控件未挂载、会话已销毁），其余照常抛出。
  原先「翻页不动」「跳转位置错」「剪切无效」这类回归完全没有痕迹。
  剩余 22 处多为刻意的容错（自动保存失败不阻塞切标签、全屏切换不受支持时忽略、
  平台探测失败回退），保留但在源码中带原因注释。

- **放弃的两项（记录判断依据，避免后人重复踩）**：

  1. **按「未被读取」删除 ctx 字段**：写了两版扫描器都无法自证正确
     （第一版把明显被读取的 `content_max_width` 也判为 0；改成逐名 grep 后仍有
     47/141 个槽位被判「无消费者」，而 `on_key_down` 明明读取自 `_key.py` 的
     `ctx.on_key_down`）。根因是这类值大量经**下标或 prop 传入**被消费
     （如 `key_cbs["on_key_down"]` → `KeyboardListener(on_key_down=...)`），
     静态「找 `.name`」的启发式与真实消费模式不匹配。**结论：不做该类删除**——
     误删被读取的字段不会被任何测试拦住，风险远大于收益。
  2. **`EditorContext` / `AppContext` 字段拆分为多个契约对象**：`document` 一个字段
     就有 106 处 `ctx.document` 读取，全量拆分会触及数千处调用点；而 Service Locator
     的**实际危害**（依赖隐式、改名静默失效）已由两份 `_contracts.py` + 装配契约测试
     消除。按 objective 的「最简单实现」原则，不再为形式上的拆分引入大范围回归风险。

- **统一全局快捷键动作表（`key_bindings.py` 1300 → 1166）**：原先
  `_handle_global_shortcuts`（编辑器内焦点）与 `_handle_foreign_only`（搜索框 /
  对话框等原生输入框焦点）**各自维护一份 18 项重复 if 链**，且调用方式不一致
  （`open` / `open_folder` 在前者直接调用、在后者走 `page.run_task`）。这导致
  「新增一个全局快捷键只加进一条路径 → 在某类输入框里静默失效」。
  现抽为模块级单一来源：

  ```python
  _GLOBAL_ACTIONS = (("close_tab", "ctrl+w", "cb"), ("open", "ctrl+o", "task"), ...)
  #   "cb" 同步回调 / "task" 协程交 page.run_task / "raw" 作用于编辑器自身
  ```

  两条路径都改为遍历该表（`_run_global_action` 统一三种调用方式），并由
  `tests/test_global_actions_table.py`（6 条）守护：表结构合法、两条路径都遍历表、
  Ctrl+F / Ctrl+Shift+F 的浮层优先分支早于表循环、默认键无冲突、
  编辑器内路径不再长出重复 if 链。

  改造中被**既有测试抓到 1 次真实回归**：第一版把 Ctrl+F/Ctrl+Shift+F 的
  「浮层优先」写成表内分支，被同表内前序项抢先命中（`test_ctrl_f_routes_doc_search_when_available`
  失败）。修正为特例判断前置，两条路径对称。

- **补齐分发器缺失覆盖（`tests/test_key_dispatch_parity.py`，10 条）**：覆盖此前
  **无直接测试**的三处：

  | 覆盖对象 | 行数 | 测试要点 |
  |---|---|---|
  | `_handle_multi_cursor_clipboard` | 51 | Ctrl+C/X/V 的消费条件与守卫；无选区时不消费；无关组合键不吞 |
  | `_sync_modifier_keys` | 21 | 三个修饰键 ref 全同步；`actions=None` 不抛；每次 dispatch 都同步 |
  | 两路径行为等价性 | — | 13 个全局动作在「编辑器内」与「原生输入框内」触发同一 app 回调 |

  等价性测试是 `_GLOBAL_ACTIONS` 单一来源的核心保证：若某动作只加进一条路径，
  它就会在另一类焦点下静默失效。**已反向验证**：把 `toggle_theme` 从动作表移除后
  该套测试立即 `2 failed`；恢复后全绿。

- **修复 `focus_mode` 未接入外来输入域路径（真实缺陷）**：新增
  `tests/test_global_action_ids.py` 时发现——`Ctrl+Shift+K`（聚焦模式）已在
  `ACTION_REGISTRY` 登记且 `scope="both"`，但只存在于 `_handle_shortcuts`，
  **未接入 `_GLOBAL_ACTIONS`**。后果：焦点在搜索框 / 对话框时按 `Ctrl+Shift+K`
  完全无反应。根因是该动作走 `EditorActions.toggle_focus_mode`，而外来输入域路径
  拿不到编辑器动作实例。

  修复：`AppContext` 新增 `focus_mode` 槽位（桥接到当前焦点编辑器的
  `toggle_focus_mode`），并在 `_GLOBAL_ACTIONS` 登记。

- **动作表 id 一致性守护（`tests/test_global_action_ids.py`，4 条）**：
  `browse_sc.get(name, default)` 在 `name` 不存在时会**静默回退默认键**，因此
  动作 id 拼错或未登记会让用户的自定义键位被无声忽略（快捷键"部分失效"且无报错）。
  测试断言：表内 id 都在 `ACTION_REGISTRY` 与 `DEFAULT_SHORTCUTS` 中、默认键与
  registry 一致、**已登记的全局类动作必须接入表**（正是这条抓出了 `focus_mode`）。
  已反向验证：移除 `focus_mode` 条目后该测试 `1 failed`。

- **行视图端到端渲染测试（`tests/test_line_view_render.py`，4 条）+ 修出第 3 处
  `base` 漏传**：新增「构造真实 `LineView` 组件并渲染」的测试（覆盖 12 种块类型 ×
  浏览态 / 激活态，走完整用户路径：组件渲染 → 分支选择 → 岛渲染 → 块级容器包裹）。
  该测试立刻暴露出**代码块主分支**（`line_view.py` 的 `_render_code_block` 收尾处）
  同样漏传 `wrap_block` 的必填 `base`——这是第 6 轮同类缺陷的第三处，此前两处
  （`_render_code_block` / `_render_frontmatter` 的子函数调用）已修，但这一处
  位于真正被 `LineView` 调用的路径上，**意味着代码块渲染一直是坏的**。

  同时新增 AST 守护 `test_every_wrap_block_call_passes_base`：扫描全仓所有
  `wrap_block(...)` 调用，断言前 3 个位置参数齐全（或显式传 `base=`）。
  已反向验证：还原缺陷后该测试 `1 failed`。

  > 教训：把函数抽成模块并给参数加类型/位置约束时，**必须同时审计所有调用点**。
  > `wrap_block` 从 `line_view` 迁到 `_block_frame` 时加了 `base: int`，但只改了
  > 报错可见的那几处；渲染层无法断言内容，漏传只能靠端到端渲染或 AST 检查兜住。

- **补齐编辑器输入核心覆盖（`handle_char_input` / `on_tap_line`，共 26 条）**：

  | 新测试 | 条数 | 覆盖 |
  |---|---|---|
  | `tests/test_char_input_delta.py` | 15 | IME 热路径 delta：ASCII 追加 / composing 增长 / 上屏替换 / 连续上屏 / composing 取消与放弃 / 无变化 no-op / 完美翻倍折叠 / 行中会话；守卫：浏览态、围栏行、向外选区、粘贴中、越界、多光标选区替换 |
  | `tests/test_cursor_tap_routing.py` | 11 | `on_tap_line` 全部分支：越界、常规定位+重聚焦+按需滚动、选区清除、多光标退出、Alt+Click 副光标、Alt+Shift+Click 列光标、围栏块点击、公式编辑态退出/保留 |

  写这组测试时**花了 4 轮迭代才把 `handle_char_input` 的会话模型弄对**（我最初
  猜错了 ``start_off`` / ``last_value`` / ``value`` 三者的语义，产出的断言与实现
  不符）。最终由代码与实测确定并写入测试文档字符串：
  ``start_off`` = 会话在该行的**绝对**起点；``last_value`` = 上一次 TextField value
  （会话局部）；文档在会话期间**已包含** ``last_value``。
  **有一条我至今无法确证的「行中新会话」场景（`start_off>0` 且 `last_value=""`）
  被我删除而非写成猜测性断言**——测未定义行为比不测更糟。

- **补齐 `backspace_core` / `delete_core` 语义覆盖
  （`tests/test_backspace_delete_semantics.py`，20 条）**：既有测试只覆盖
  「软换行收拢时重聚焦」，**行首合并 / 行尾合并 / 边界行为**无直接测试，
  而它们正是 Typora 式编辑的核心手感。新测试固定：段内删字符与光标位移、
  行首与上一行合并（含接缝落点、上一行为空行）、首行行首 / 末行行尾无操作、
  相邻为围栏块不合并、光标在围栏行不处理、HR 行首/行尾转为空行
  （注意新行是 `BlockType.BLANK` 而非 `PARAGRAPH`——由 `parse_markdown("")` 产出）、
  向外选区激活时委托给选区删除、浏览态无操作。

**待重构的具名技术债**（审计结论，按优先级）：

| 问题 | 位置 | 目标 |
|---|---|---|
| `EditorContext` / `AppContext` 仍是单一大 dataclass | `views/editor/_context.py`(448) / `app/_context.py`(304) | **有意保留**（见上「放弃的两项」）；依赖已由 `_contracts.py` 显式化 |
| 巨型文件（剩余） | `views/_frontmatter.py` 697 / `views/sidebar.py` 1672（`_render_files_panel` 395） | 继续按职责拆分 |
| `key_bindings.py` 剩余 | `_handle_shortcuts`(160) / `_handle_edit_nav`(106) | 全局键已表驱动；这两支属「编辑态快捷键 + 光标导航」，语义不同，暂不强合 |
| 静默容错（剩余 22 处） | 自动保存 / 全屏 / 平台探测等 | 多为刻意容错，保留；新增时须带原因注释并只捕获预期异常 |

**重构操作注意（踩坑记录）**：

- 批量改名/迁移必须先用 `ruff check --select E9,F821,F811` 做语法与未定义名门禁，
  再跑全量测试；正则跨行匹配极易破坏多行括号导入（已踩坑并回滚重做）。
- 大文件按行号删除区块时须用「def 名锚点 + 不吞尾随空行」推导区间：硬编码行号会
  随文件变化漂移并误删相邻函数（`sidebar.py` 拆分时曾误删 `_resolve_files_root`）。
- 用锚点定位代码区块时**不要用注释文本**：同一个注释常出现在模块 docstring 里，
  曾导致整段被误删；改用唯一的代码行作锚点。
- 把「逐槽赋值」改成「循环装配」时，必须先确认该槽位没有在别处被手工覆盖
  （`_HAND_WIRED`），否则循环会把真实实现覆盖成默认 no-op。
- 提取函数到新模块时**重命名要检查同名局部变量**：把 `_combo` 改名为 `combo` 后，
  `combo = combo(e)` 变成自引用 → `UnboundLocalError`，一次性挂掉 90 个测试。
  改用别名导入（`from views._combo import combo as key_combo`）。
- 迁移符号后必须全仓搜索旧导入路径（不只搜源码，也要搜 `tests/`）：
  `_drop_allowed` 迁到 `_widgets` 后，`tests/test_sidebar_file_tree.py` 仍在
  `from views.sidebar import`，导致整份测试收集中断。
- 函数边界自动推导易错：`[def 行, 下一个顶层语句之前]` 这类规则在没有顶层语句时
  会把文件尾部整段吞掉。**用 AST 的 `lineno` / `end_lineno` 定位区间**，不要手写扫描。
- 自动抽取的判据必须**唯一标识目标，并加形状守卫**（长度 / 语句类型断言）：
  用 `has_secondary_cursors()` 这个谓词定位分支时，命中了另一个同谓词分支；
  因插入位置独立计算，结果同一条件在 `handle()` 里出现两次，而 ruff 与 111 个
  测试全部通过——只有人工核对调用点才发现。**测试全绿 ≠ 改对了**。
- 迁移模块后必须**全仓搜索旧导入路径（含 `tests/`）并更新函数新名**：
  `_wrap_block` → `_block_frame.wrap_block`、`_render_frontmatter` →
  `_frontmatter.render_frontmatter`，漏改会让整份测试收集中断。
- 拆分前先确认被迁函数**没有依赖留在原模块的私有常量**：`_FM_DRAG_GROUP`
  随 `render_frontmatter` 一起被引用，首轮漏迁导致 `F821`。
- 收紧 `except Exception: pass` 时，注释**不能单独构成 except 体**：
  `except X:\n    # 说明` 会报 `Expected an indented block`。
  正确写法是 `pass  # 说明` 或「注释 + pass」两行。
- 静态「找 `.字段名`」的启发式**无法**判断 ctx 字段是否被消费：这些值大量经
  下标或 prop 传递（`cbs["on_key_down"]` → `Component(on_key_down=...)`），
  因此不要据此删除字段——误删不会被任何测试拦住。
- 把重复的 if 链抽成「动作表」时，**特例分支的优先级必须显式保留**：
  Ctrl+F 在两个路径中都需要「浮层优先于侧边栏搜索面板」，若把它写成表内普通项，
  会被同表内前序项抢先命中。改造后应由测试断言「特例分支位置早于表循环」。
- **梳理快捷键不要只看实现，要建立「注册 → 默认值 → 分发 → 文档」四方的闭环检查**。
  本轮据此一次暴露三类缺陷：
  1. *幽灵动作*：`ACTION_REGISTRY` 里有 `delete_line` / `copy_rich` /
     `format_underline` / `insert_image` / `clear_format` / `format_h1..code_block`
     共 11 项，既无 `EditorActions` 实现也无分发分支，却在设置面板里显示可编辑键位。
     （前一轮只删了 `DEFAULT_SHORTCUTS`，注册表与 `settings.json` 仍留着 → 清理要三处同步。）
  2. *键位漂移*：`toggle_word_wrap` 文档三处写 `Alt+Z`，实际绑定 `Ctrl+Shift+R`。
     用户报「Alt+Z 失效」——根因不是按键没被识别（`combo()` 对 Alt 组合完全正常），
     而是**根本没人绑这个键**。定位捷径：先确认 `combo(evt("z", alt=True))` 有输出，
     再全仓搜该键位，若无绑定即可判定是「未绑定」而非「被吞」。
  3. *分层自定义被忽略*：全局动作统一按浏览层配置匹配，编辑态那行的改键静默失效。
  最后用 `tests/test_shortcut_reachability.py`（15 条）把三条不变量锁死，并做**变异测试**
  验证护栏真的会红（把动作表改回只读浏览层 / 把键位改回旧值，两次都精确失败）。
  **新增护栏后必须做一次变异验证**，否则无法区分「护栏有效」与「断言恒真」。
- 往 `DEFAULT_SHORTCUTS` 里删键位时**必须同时清 `settings.json`**：`load_settings()`
  做深合并，残留的旧键位会覆盖新默认值，导致"改了默认键但本地仍按旧键"。同理，
  改默认键位后若不同步 `settings.json`，本机（用户自己）会永远停在旧键位上。

**重构硬约束（不可回退项）**：`transparent cursor TextField 不设 value`、
`nav_seq` 仅撤销/重做递增（保 IME 组合态）、`reparse_line_atomic` 热路径、
`ft.memo` 行级缓存 prop 稳定性、`active_index == 焦点侧组激活索引` 不变式、
同文件多副本共享 `document` 身份、`utils.log.setup()` 早于 `import ui`/`import app`、
`page.run_task` 的异常现场包装不得移除。详见第 4 节红线规则。

## 8. 性能预算与复算

响应速度不是「感觉」，而是一组**可断言的不变量**。任何改动只要踩到下面三条之一，
就会在「感觉不出来」的前提下把某处变成几十毫秒的固定开销（或一次秒级假死），
因此每条都配了护栏测试 / 探针。

### 8.1 三条预算

1. **事件循环只推进界面状态，不做长任务**（`tests/test_nonblocking_io.py` 守护）
   - 打开 / 解析、保存（含覆盖前备份）、另存、导出（含 pandoc 子进程）、定时全量备份、
     字数统计、文件树扫描、跨文件搜索、git 命令，一律 `await asyncio.to_thread(...)`。
   - 保存的两次写盘集中在 `app/_file_io_ops.py::_persist_document`（**只在后台线程调用**）；
     字数统计走 `asyncio.to_thread(_compute_counts, doc)` 并在 await 之后重做身份校验。
   - 静态复算：`python .workbuddy/probe/runtime_audit.py` 的 `async_sync_io` 列表必须为空
     （曾列 4 条：保存的 3 次 `write_backup` + 图片粘贴的 `open`）。
2. **App 重渲染的固定成本与文档规模解耦**（`tests/test_render_memo.py` 守护）
   - 全局菜单 `views/global_menu.py::GlobalMenu`：`@ui.memo`，props 只放
     「主题 / 最近文件 / git 就绪 / 有没有文件（`has_file` 布尔量）」四个数据项；**全部回调经 `host`（`ctx.host_ref`）
     在点击瞬间读取**。菜单约 150 个控件，原先每次 App 重渲染重建 30+ms。
   - 大纲行 `views/outline_panel.py`：整批 `use_memo([_toc_sig, theme_mode])` 缓存，
     行点击经 `jump_ref` 取最新 `on_jump_to_line`（缓存控件不能冻结旧闭包）。
     334 个标题从 74ms → 缓存命中时的签名扫描（3k 行 ≈ 0.4ms）。
   - 行视图：`LineView` 的 `@ft.memo` + 窗口化 `ListView.padding`（既有设计，见
     `views/editor/_render.py` 模块文档）。
   - 新组件的判断口径：**props 里出现每次渲染新建的闭包 = memo 必然失效**。要么把回调
     挪进 ref（本项目惯例），要么明确接受重建成本并在评审里写下来。
   - **props 里也不要放「外观无关、但切换时就会变」的值**（典型：当前文件路径）。
     菜单里路径只用于「查看当前文件历史」这一项的禁用态，A 文件与 B 文件在菜单里
     逐像素一样，传路径 = 每次切标签整棵菜单重建（实测 ~25ms/次）；传「有没有文件」
     这个布尔量后，文件→文件命中 memo，只有未命名 ↔ 文件翻转才重建（见 8.1 第 4 条）。
3. **空闲零轮询**（`tests/test_fs_watch.py` 守护）
   - 侧边栏文件树监测走 `services/file_tree.py::watch_fs_changes`：watchdog 原生通知
     （ReadDirectoryChangesW / inotify / FSEvents），事件按 `FS_EVENT_DEBOUNCE=0.3s`
     合并后重算一次树签名；watchdog 缺失 / 监视失败时**自动回退**到 `poll_fs_changes`。
   - 内容修改（`modified`）不改变树结构，直接丢弃——否则编辑器自己保存会触发重扫抖动。
   - 自愈重算 `FS_RECONCILE_INTERVAL=60s` 一次（防平台漏事件）——**不是**把 2s 轮询
     换个名字装回来；`fallback_interval` 只服务 watchdog 缺失时的降级轮询。
4. **文件打开 / 文件切换只付「增量」的代价，不付「重建」的代价**（`tests/test_open_switch_perf.py` 守护）
   - 一次打开或切换 = 一次 App 重渲染 + 一个新挂载的编辑器。它们贵在哪、各砍哪一刀：
     | 成本项 | 旧写法 | 现口径 |
     |---|---|---|
     | 全局菜单（~150 控件） | props 含当前文件**路径** → 切文件就整棵重建（~25ms） | props 含 `has_file` 布尔量 → 文件→文件命中 memo |
     | 状态消息（打开会推「正在打开」「已打开」两条，3s 后再清） | 放进 App state → 每条消息一次 App 整树重渲染 | `StatusNotice`（`@ui.observable` 小对象，同 OutlineFocus 模式）→ 只有订阅它的 StatusBar 重渲染 |
     | 侧边栏文件树行 | App 每次重渲染重建全部行（30 行 ≈ 600 控件、~100ms，随文件数线性增长） | `RowCache` 按「类型+路径」缓存行控件 + 稳定回调代理 + 跨渲染会话字典（`menu_state` / `drag_registry`）→ 只重建「当前文件高亮」的旧行与新行 |
     | 编辑器首屏行控件 | 固定 `_WINDOW_INITIAL=160` 行（挂载成本 ∝ 控件数，flet 差分占切换耗时大半） | `_WINDOW_INITIAL=64` 行（默认字号覆盖 1080p/1440p）；更高的视口由 `_scroll._on_content_resize` 拿到视口高度后按 `viewport_window_rows()` 补窗（只增不减） |
   - 一次切换 / 一次打开都**只允许 1 次 App 渲染**（`test_tab_switch_renders_app_once` /
     `test_open_file_renders_app_once`）：状态更新批处理、消息不进 state。
   - 文件树行缓存的三件套缺一不可（否则缓存控件会调到旧闭包 / 右键分流失效）：
     props 缓存在 `RowCache`、回调走**身份稳定的代理**（`Sidebar._panel_cbs`）、
     `menu_state` / `drag_registry` 跨渲染是**同一个字典对象**（行缓存淘汰时同步清
     掉 `drag_registry` 里对应的 id 条目，防 `id()` 复用错配）。
   - 视口补窗的纯函数 `_scroll.viewport_window_rows(viewport_h, body_font_size, line_height)`
     用**最小行高**（字号 × 行高）作除数 → 结果一定是覆盖视口的保守上界；
     `request_line_window` 幂等且只增不减（上方永远是真实行）。

### 8.2 实测基线（进程内无头，同机同探针）

`python tools/perf_probe.py 0 300 3000`（单位 ms，取 3 次最小值）：

| 场景 | 改前 0 行 | 改后 0 行 | 改前 300 行 | 改后 300 行 | 改前 3000 行 | 改后 3000 行 |
|---|---|---|---|---|---|---|
| 首帧（渲染 + effect + 重渲染） | 91.8 | **85.9** | 226.9 | **216.9** | 461.4 | **389.8** |
| 切主题（Alt+T，全部行换色） | 17.6 | 17.7 | 85.7 | 84.8 | 136.0 | 139.1 |
| 开合侧边栏（Ctrl+Shift+B） | 17.0 | **8.0** | 27.7 | **14.2** | 68.8 | **20.0** |

测量口径：`tools/perf_probe.py`，同机交替跑旧/新代码各 3 轮取最小值
（旧代码用 `git worktree` 检出基线提交，同探针同机）。

3000 行首帧的降幅来自「挂载后第二次渲染」：菜单 / 大纲行此前会被整棵重建。
切主题本身必须重建所有行与大色阶，两项都在测量噪声内（本轮未动这条路径）。

**文件打开 / 文件切换（本轮新增两列，同探针 `tools/perf_probe.py 0 300 3000`）：**

| 场景 | 改前 0 行 | 改后 0 行 | 改前 300 行 | 改后 300 行 | 改前 3000 行 | 改后 3000 行 |
|---|---|---|---|---|---|---|
| 切标签（同规模两标签来回切） | 30.8 | **25.6** | 236.4 | **92.7** | 203.0 | **110.1** |
| 打开文件（读盘 + 解析 + 挂标签 + 挂载） | 95.4 | **73.0** | 266.4 | **138.4** | 381.0 | **264.9** |

口径：与上表同一探针同一台机器；每格取多轮运行的最小值（本机噪声约 ±20~30%，
同机前后对比只看量级）。「切标签」= `select_tab` 在两个同规模标签间来回切；
「打开文件」= `open_file_by_path` 走完后台线程读盘 → 解析 → 挂标签 → 挂载编辑器
（截获 `page.run_task` 的 future 等它跑完再 pump 渲染队列，量的是端到端）。

侧栏打开时文件树的重建是另一处大头（30 个文件的目录：一次 App 重渲染重建 ~600
个行控件、实测 ~100ms，随文件数线性增长）：行控件缓存 + 首屏窗口之后，「侧栏开」
与「侧栏关」的切换耗时基本一致（同一进程内实测中位数 377→101ms / 339→102ms，
临时探针口径）。行为护栏见 `tests/test_open_switch_perf.py`
（切标签后未变高的行必须是**同一个控件对象**）。

剩余成本结构（改后）：基本是 flet 对「旧编辑器 64 行控件卸载 + 新编辑器 64 行
控件配置」的差分（`ObjectPatch` 内 `_configure_dataclass` / `_removed_controls`），
以及 App 重渲染里那些固定成本小组件（菜单已 memo，TabBar/StatusBar/大纲等各 ~1ms）。
要再降一个量级只能让编辑器跨标签**常驻**（不卸载），属单独一轮的架构改造。
需要留意的两笔「有意保留」的成本：切换离开**脏**文档时 `auto_save_on_switch` 会同步
落盘（序列化 + 覆盖前备份 + 原子写，1200 行文档 ~10~40ms）——那是「切换 = 保存点」
的数据安全语义，本轮不动；草稿有路径才触发。

单次编辑（`reparse_line_atomic` + 重渲染，3k 行文档中间行追加一个字符）：**0.5ms**
（`LineView` memo 生效，App 不重渲染）；字数统计 20k 行 52ms / 60k 行 158ms——
这也是它必须进后台线程的原因。

### 8.3 复算与回归

```bash
# 1. 固定成本护栏（memo 身份 / 失效边界 / 回调新鲜度）
python -m pytest tests/test_render_memo.py -q -p no:cacheprovider
# 2. 非阻塞护栏（保存 / 导出 / 字数统计的执行线程）
python -m pytest tests/test_nonblocking_io.py -q -p no:cacheprovider
# 3. 文件树事件监测（含 watchdog 缺失回退）
python -m pytest tests/test_fs_watch.py -q -p no:cacheprovider
# 3b. 文件打开 / 切换护栏（菜单复用 / 状态消息零 App 渲染 / 文件树行复用 / 首屏窗口 + 视口补窗 / 渲染计数）
python -m pytest tests/test_open_switch_perf.py -q -p no:cacheprovider
# 4. 静态审计：async 内同步 IO / 无界缓存（本地探针，不进版本库）
python .workbuddy/probe/runtime_audit.py
# 5. 交互延迟基线（已纳入版本库；数字随机器变化，用于同机前后对比）
python tools/perf_probe.py 0 300 3000
```

**口径**：`tools/perf_probe.py` 是稳定探针（版本库内，`AGENT`/`README` 引用它）；
`runtime_audit.py` 与其它一次性排查脚本仍在 `.workbuddy/probe/`（本地、不入库）。
「可复算」以**可跟踪的测试 + 稳定探针**为准，避免引用了不存在的文件。

**护栏的变异验证**（新增护栏时的必做项）：把 memo 去掉 / 把 `to_thread` 改回同步调用，
对应测试必须变红。本轮已用旧提交（`git worktree` 于 `958e5c3`）实测：
`test_render_memo.py` 4 条红、`test_nonblocking_io.py` 6 条红。

### 8.4 相关红线（并入第 4 节口径）

- 禁止把「固定成本控件树」直接挂在 `App` 渲染体里构造（菜单 / 大纲 / 表格工具条这类
  与文档规模无关的树）。必须做成 `@ui.memo` 组件，props 只放数据，回调走 `ui.Ref`。
- 禁止让 memo 组件的 props 里混入「每次渲染新建的 lambda / 绑定方法」——那等于没 memo。
- 禁止在 `async def` 里直接 `open` / `write_*` / `subprocess.run` / `os.scandir` 大目录；
  保存路径统一走 `_persist_document` 的后台线程封装，字数统计走 `to_thread`。
- 禁止把文件树监测改回「固定间隔全树重扫」；新增目录级监测一律走 `watch_fs_changes`，
  并保留其轮询回退分支。
- 禁止把 `_compute_counts` 移回事件循环内联（大文档 50–160ms 会直接触发看门狗告警）。
- 禁止给 `@ui.memo` 组件的 props 传「外观无关、但切换时就会变」的值（典型：当前文件
  路径字符串）——只传影响外观的派生量（如 `has_file` 布尔量）。判据：两份不同的值
  渲染出的控件树**逐像素相同**，就不该让 memo 失效。
- 禁止把「一条文案级」的状态消息放回 App state（`StatusNotice` observable 小对象是唯一
  通路，见 `views/status_bar.py`）：打开文件要推两条消息，旧写法每条都是一次 App 整树
  重渲染。新增同类高频局部提示一律走「稳定回调 + observable 小对象 / ref」惯例。
- 禁止让侧边栏文件树在每次 App 渲染时重建行控件：行必须过 `RowCache`（按「类型+路径」
  缓存），且行控件闭包捕获的回调必须是**身份稳定的代理**、`menu_state` / `drag_registry`
  必须是跨渲染的**同一个字典对象**（缓存控件冻结旧闭包 → 点击调旧实现 / 右键分流失效；
  行被缓存淘汰时要同步清掉它在 `drag_registry` 里的 id 条目）。
- 禁止把 `_WINDOW_INITIAL` 改回大常数（它决定每次打开/切换挂载编辑器的首屏控件数）；
  视口比首屏高只能靠 `_scroll._on_content_resize` → `viewport_window_rows()` 补窗，
  且窗口只增不减；禁止改成「视口一变就缩窗」（上方会换成估算高度的留白 → 内容跳动）。
