# Markdown 编辑器

基于 [cs-ui](https://github.com/icstos/cs-ui)（Flet 1.2 声明式组件库）与 [mistune](https://mistune.lepture.com/) 实时解析，对标 [Typora](https://typora.io/) 的**光标级所见即所得（WYSIWYG）**编辑体验。

采用 **Stack 双层架构**：底层渲染层始终以渲染样式呈现 Markdown，顶层透明 TextField 承载光标与输入。每个字符输入即时渲染到文档，光标与渲染层文字像素级对齐——彻底消除传统「源码 / 预览」双栏割裂与「段级编辑」的语法噪声跳变。

## 特性

### 沉浸式编辑体验

- **光标级实时渲染**：点击任意位置即显示光标，输入字符立即融入渲染样式；语法标记（`#`、`**`、`` ` ``、`-`、`>` 等）在非激活段透明，仅光标所在段的最小语法标记变灰可见，对齐 Typora 最小语法噪声
- **像素级光标对齐**：基于 HarfBuzz（与 Skia/Flutter 同引擎）整形测量文本 advance，光标 X 坐标与渲染层 TextSpan 像素级贴合；Flet 默认 letter_spacing 已补偿
- **IME 友好**：透明 TextField 不设 `value` 属性，由 `use_effect` 异步清空内部值；同行输入 `key` 不变（基于 `li + nav_seq`），保持 IME 组合态不被重渲染打断
- **多文档标签页**：顶部标签栏支持并行编辑多个文档，未保存修改标星号 `*`；新建 / 关闭 / 切换标签，关闭未保存文档时弹出确认对话框；右键菜单支持「打开 / 选择以进行比较 / 与已选项目进行比较 / 新建文件 / 新建文件夹 / 复制路径 / 打开文件位置 / 重命名 / 创建副本 / 删除 / 关闭 / 关闭其他 / 关闭全部」；普通编辑标签与文件对比标签并存、自由切换；拆分模式下标签行同步分左右，两组标签完全独立（同一文件可在两侧各开一份，内容实时同步）
- **跨段光标导航**：方向键在段间 / 行间无缝移动，`Home` / `End` 跳转行首 / 行尾，`Ctrl+Home` / `Ctrl+End` 跳文档首末，`PageUp` / `PageDown` 翻页；上下方向键跨短行时记忆列偏移（VSCode 风格），点击命中按中点吸附到最近段边界
- **行首 / 行尾合并**：`Backspace` 在行首与前一行合并，`Delete` 在行尾与下一行合并——所有行内块类型（标题 / 列表 / 引用 / 段落）行为一致，光标落在合并点
- **向外选区**：`Shift+Click` 或 `Shift+方向键` 从编辑光标起始跨段 / 跨行选区，高亮覆盖范围；支持 `Ctrl+X` 剪切、`Backspace` / `Delete` 删除、`Escape` 取消、`Ctrl+C` 复制选区 raw 文本
- **行内格式快捷键**：`Ctrl+B` 加粗、`Ctrl+I` 斜体、`Ctrl+Shift+H` 高亮、`Alt+Shift+5` 删除线、`` Ctrl+` `` 行内代码、`Ctrl+K` 链接；选中文本自动包裹对应语法并**保持选区**，再次按下同一快捷键取消语法标记（Toggle 行为），无选中插入空语法标记（光标落标记中间）；浏览态无需先进入编辑态即可生效，渲染态同段选区同样支持包裹
- **URL 智能折叠**：链接 `[text](url)` 与图片 `![alt](url)` 的 URL 子段根据光标位置动态折叠——光标在文本/alt 段时 URL 折叠为零宽度（最小语法噪声），光标进入 URL 段时完整可见；链接编辑视为常规文本编辑，光标移出链接区间即自动折叠回渲染态
- **图片交互（Typora 式）**：左键点击图片进入 `![alt](url)` 源码编辑（光标定位到图片段，激活行渲染源码）；右键弹出上下文菜单：拷贝图片 Markdown / 拷贝图片（二进制写入系统剪贴板）/ 将图像另存为（FilePicker 保存对话框）/ 删除图片（移除图片段并重解析，混合行保留其余文本）；支持本地路径、http(s) URL、data URI 三类图片源
- **自适应宽度与软换行**：长行超出视口时按可用宽度自动断行（CJK 逐字、西文按词），`Alt+Z` 一键切换自动换行开关（VSCode 风格，设置持久化）；窗口尺寸变化时段落宽度实时自适应重排
- **向右拆分编辑器（左右独立标签组）**：`Ctrl+\` 开启 VSCode 风格拆分——标签行与编辑区同步分左右两栏，各自拥有**独立标签列表**，可同时打开不同文件并行编辑；开启时右侧默认以当前文件创建副本。交互直觉对齐 VSCode：点击某组标签即聚焦该组、`Ctrl+Tab` 仅焦点组内循环、右键「关闭其他 / 关闭全部」仅影响当前组、点哪组「+」就在哪组新建、打开 / 新建 / 恢复备份均定向到焦点侧组；右组标签全部关闭时自动收起拆分。同一文件左右各开一份时两侧**共享同一文档对象**——任一侧编辑实时同步到另一侧（光标 / 滚动 / 撤销历史仍独立），脏状态 / 保存 / 外部重载联动一致；再次 `Ctrl+\` 合并：右组空白标签丢弃、非空白标签并入左组
- **文件对比（标签化双编辑器 diff）**：VSCode 风格的文件对比以标签形式管理——在标签或侧边栏文件上右键「选择以进行比较」标记源文件，再在另一文件上右键「与已选项目进行比较」即创建对比标签（`type: "diff"`）。对比标签内左右并排两个原生可编辑 `MarkdownEditor`，行级 diff 背景着色标识差异（绿色=新增、红色=删除、灰色=修改），缺失侧行高间隙对齐保持视觉对应。对比头部显示「左文件名 → 右文件名」及差异统计（`+新增` / `-删除` / `~修改`）。两侧均可直接编辑，差异标记实时重算；`Ctrl+S` 分别保存两侧脏文档到各自路径。左右侧像素级同步滚动（VSCode 行为：一侧到底时另一侧可继续独立滚动）；右键「交换左右侧」可快速切换对比视角
- **源码文件也能对比（.py / .txt / .cpp …）**：两侧内容按扩展名解析（`services/document_loader.parse_document_text`），因此非 Markdown 文件在对比视图里仍是**带语法高亮的代码块**，与普通编辑标签完全同构，而不是被当成 Markdown 散文。差异高亮下沉到**代码行**：变更行整行底色（左红右绿）+ 行号列左侧 3px 标记条 + 行内字符级强调（只有改动的那几个字加深），对侧多出来的行在本侧留等高占位行对齐——与 VSCode 并排对比的观感一致
- **列表 / 引用缩进**：`Tab` / `Shift+Tab` 在列表项内调整缩进级别（每级 2 空格，与色阶同步：每次缩进切换一种项目符颜色）；在引用行内调整引用嵌套层级（增减 `>` 前缀），左侧彩色边框随之重排。智能效果：有序列表缩进时序号重置为 1（嵌套子列表自然计数）、任务列表保留勾选状态、`Shift+Tab` 在顶级时转为普通段落（移除标记保留内容）、缩进有上限（列表 6 级 / 引用 6 级）防止无限嵌套；光标保留在文字中的相对位置
- **行级撤销快照**：单行编辑（字符输入 / backspace / delete / 行内格式包裹）使用 `LineEditSnapshot` 行级快照（内存 O(1)/操作），行结构变化（回车 / 行合并 / 多行粘贴）才使用全文快照；撤销栈固定容量 50，大文档不膨胀
- **智能复制粘贴**：跨行复制自动还原为 Markdown 源码；多行粘贴自动拆分为新行
- **智能剪切**：渲染态 `Ctrl+X` 复制 Markdown 源码并删除选中；编辑态段内选区同步提交剪切后草稿（避免与原生 TextField 剪切竞态导致双份剪切）；向外选区复制 raw 文本并删除选区
- **原文模式**：一键切换到纯 Markdown 源码编辑
- **设置面板**：编辑 / 外观 / 行为 / 快捷键 / 高级五个分区，可配置内容宽度、边距、字号、行高、字体、自动保存、专注模式、工具栏显隐、代码主题、导出格式等

### 块级支持

| 类型 | 说明 |
|------|------|
| 标题 H1–H6 | 六级字号与字重递进；阅读态隐藏 `#`，用颜色区分级别；`Ctrl+1`–`6` 切换级别、`Ctrl+0` 恢复段落 |
| 无序 / 有序列表 | 嵌套缩进；无序列表圆点 `•` 按层级着色（与标题共用色阶），有序保留数字 |
| 任务列表 | `- [ ]` / `- [x]`，可点击复选框切换状态；软换行折行时复选框始终停留在第一行（Typora 式顶对齐），已勾选内容删除线 + 半透明淡化 |
| 引用 | 支持多层嵌套，左侧逐层包裹彩色边框（复用标题色阶红橙绿青蓝紫，半透明柔和色调），`Tab` / `Shift+Tab` 行内调整引用层级 |
| 代码块 | Flet 原生双态实现（`views/code_block.py`）：**浏览态**语法高亮（Pygments 分词 → 主题语义色，亮色 GitHub Light / 暗色 One Dark 降饱和）、行号（位数自适应，折行时色带连续）、语言选择下拉、折叠、复制按钮；**点击进入编辑态**（原生多行 `TextField`，选区 / IME / 撤销交给框架）；**开启换行时块内自动折行**（续行与首行同列），关闭换行时整块横向滚动；边界方向键跳出（第一行 `↑`/行首 `←`、最后一行 `↓`/行尾 `→` 移出代码块，无相邻行时自动新建空行） |
| 行间公式 | `$$...$$`；浏览态 ft.Markdown 渲染 LaTeX，点击进入编辑态同时显示源码编辑器与实时渲染预览（垂直堆叠） |
| 分隔线 | `---` / `***` / `___` |
| 目录 | `[toc]` 卡片式目录：头部图标 + 标题 + 计数，彩色细竖线区分标题级别，同级别左对齐，H1/H2 加粗；点击条目跳转对应标题（带高亮脉冲反馈） |
| 表格 | 基于 cs-ui `DataTable` 滚动模式，单击单元格编辑（**编辑态底色铺满整格**、且与浏览态**文字左缘同 x**，点进去不跳字），行列增删、对齐设置、**删除整张表**、`Tab` / `Enter` 单元格导航（末格 `Tab` 新增行）、右键菜单；单元格**单行 + 省略号**（行高恒定，完整内容走 hover tooltip）；表头/当前行/当前列三重定位高亮；无活动单元格时行/列操作自动置灰；自管理独立岛屿 |
| 图片 | `![alt](url)` 独占一行时渲染为 `ft.Image`（等比缩放，读取失败显示占位）；左键进入源码编辑，右键菜单（拷贝 Markdown / 拷贝图片 / 另存为 / 删除）；支持本地路径 / http(s) URL / data URI |

### 行内格式

加粗、斜体、行内代码、删除线、==高亮==、上标 `^x^`、下标 `~x~`、链接、图片、行内公式 `$...$`，支持组合语法（如 `***加粗斜体***`）。

### 视觉与主题

- **标题色阶**：红 → 橙 → 绿 → 青 → 蓝 → 紫（H1–H6），亮 / 暗主题各自适配对比度
- **标题字重**：H1 `W_800` 至 H6 `W_500`，逐级递减
- **列表圆点**：嵌套层级复用标题色阶（每 2 空格一级）
- **亮 / 暗主题**：工具栏一键切换，代码块高亮主题随主题联动
- **向外选区高亮**：选区段注入半透明背景色（`link` 色 22% 不透明度），与激活行色调一致
- **侧边栏开合动画**：宽度 200ms `EASE_OUT` 平滑过渡，`HARD_EDGE` 裁剪防溢出
- **跳转高亮脉冲**：大纲 / 搜索 / TOC 点击跳转后目标行 300ms 淡蓝底脉冲反馈
- **当前行高亮**：激活行左侧 3px `link` 色边条 + 半透明背景，编辑焦点清晰可辨
- **行内代码 / 公式选区着色**：左键拖选时背景色随选区高亮变化
- **标签栏紧凑化**：普通标签固定宽度 200px、对比标签加宽至 280px（容纳「左 ⟷ 右」双文件名）、文件名超出省略、鼠标悬停显示全名 tooltip、整体高度收紧，保持简洁专业；对比标签以对比图标 `⇄` 标识
- **软换行视觉行布局**：长行按可用宽度切分为多个视觉行，渲染层与光标测量共用同一断行算法，光标 Y 按视觉行精确定位；上下方向键 / PageUp / PageDown 按视觉行导航（非逻辑行），跨视觉行一致列定位

### 文件与导出

- 新建 / 打开 / 保存（`.md` / `.markdown` / `.txt`）
- **任意文本文件可直接编辑**：`.txt` / `.py` / `.cpp` / `.js` / `.json` / `.yaml` / `.sh`… 等近百种扩展名（以及 `Makefile`、`Dockerfile` 这类固定文件名）都能在编辑器中打开，按 **Markdown 代码块的形式**渲染——行号、语法高亮、横向滚动、Tab 缩进、复制一应俱全，语言由扩展名自动判定。编码自动识别（UTF-8 / BOM / GBK），保存时按**原编码与原换行**写回，不会把 GBK 的 `.py` 改成 UTF-8、也不会把 CRLF 文件写成一堆变更。**源码视图与 Markdown 是两种版式**：Markdown 代码块是文档里的一张卡片（带语言 / 行数 / 复制 / 折叠工具栏），而源码文件没有头部行、没有圆角边框、也没有页面留白——代码从窗口边缘铺满整片编辑区，与 VSCode 打开同一份文件的观感一致
- **快捷方式（`.lnk`）支持**：指向 `.md` 的 Windows 快捷方式在文件树与「打开」对话框中与常规 `.md` 一致——打开 / 编辑作用于目标实际文件（编辑保存写回原文件，标签显示目标文件名）；复制 / 移动 / 重命名 / 删除仅操作快捷方式本身；目标失效（被移动或删除）时显示置灰断链样式；快捷方式链式指向另一快捷方式时自动展开（最多 5 层）
- **文件夹实时监测**：打开文件夹后后台轮询监测外部变化（创建 / 删除 / 重命名 / 移动等树结构变化），文件树自动刷新——零依赖方案（后台线程重扫 + 签名对比，2 秒间隔天然节流，无第三方库）；应用内文件操作触发的重扫会同步监测基准，不会被轮询重复上报；切换目录时旧监测自动退出
- 导出 HTML（mistune 渲染，含表格、脚注、任务列表等扩展）
- 自动保存（可配置间隔，异步回写避免阻塞 UI）
- 最近文件列表（侧边栏无 `file_path` 时显示）
- 文件对比保存：对比标签 `Ctrl+S` 分别保存两侧脏文档到各自路径，任一侧无修改则跳过

### Git 版本管理

对标 VS Code 内置源代码管理，命令层独立封装（`services/git/`），不侵入编辑能力：

- **侧边栏 Git 面板**：活动栏图标（带待提交变更角标）打开独立面板，分「暂存的更改 / 更改」两个可折叠分区，按 Git 原生状态标记字母与颜色（新增 `A` / 修改 `M` / 删除 `D` / 重命名 `R` / 冲突 `U` / 未跟踪 `??`）；分区标题栏提供「全部暂存 / 全部取消暂存 / 丢弃所有工作区更改」，单文件行提供「暂存 / 取消暂存 / 丢弃」；顶部支持文件名过滤
- **内嵌差异视图**：点击文件在编辑器之上唤起覆盖式 diff（不占用标签、不影响文档状态），行级增删高亮 + 行号栏；**统一 / 分栏**两种视图一键切换（选择持久化）；点击差异行号即跳到编辑器中对应行（`git_diff_meta.jump_path` 缺失——如历史里已删除的文件——时自动禁用并给出提示）
- **提交与同步**：面板顶部多行提交信息框 +「提交暂存区」「提交所有更改」+「提交后自动推送」开关；Fetch / Pull / Push 与领先 / 落后计数；提交成功后清空输入框；「撤销上次提交」把改动回退到工作区（保留暂存状态可选）
- **冲突处理**：合并 / 变基中把冲突文件标红并置顶，点击跳到编辑器中的 `<<<<<<<` 标记处，面板提供「中止合并 / 中止变基」；处于操作中时切换分支 / 拉取 / 合并 / 丢弃一律被守卫拦下并提示
- **历史记录**：按时间倒序的提交列表（短哈希 / 作者 / 相对时间 / 摘要），点击展开该提交的变更文件列表并可查看单文件历史 diff；支持按作者 / 关键词 / 文件名筛选（文件名筛选即「单文件专属修改历史」），分页加载（`git_history_page_size`，默认 50 条）；标签与文件树右键菜单均有「查看文件历史」入口
- **分支管理**：状态栏分支 chip 与面板分支按钮唤起分支列表（本地 / 远端分组、当前分支置顶、过滤、领先 / 落后标记），支持切换 / 新建并切换 / 合并 / 删除（删除走二次确认）
- **状态栏**：显示当前分支名（分离 HEAD 时提示）、`↑待推送` / `↓待拉取` / `待提交` 数量与进行中的合并 / 变基警示；点击分支名开分支列表，点击计数打开 Git 面板
- **仓库初始化**：工作区不是 Git 仓库时面板给出「初始化仓库」一键 `git init`；未检测到 Git 时给出安装提示与「重新检测」
- **错误全覆盖**：网络 / 认证 / 权限 / 冲突 / 仓库损坏 / 非仓库 / 超时分别归类为用户可读消息（面板红条 + 状态栏 + SnackBar），并附修复建议；所有 git 调用非交互（`GIT_TERMINAL_PROMPT=0`）且带超时

## 技术栈

| 依赖 | 用途 |
|------|------|
| [cs-ui](https://github.com/icstos/cs-ui) ≥ 1.2.0.dev0，< 1.3 | **唯一 UI 依赖**，基于受版本约束的 flet 1.2.x：`@ui.component` + `use_state` / `use_effect` + `@ui.observable` / `@ui.memo`，启动 `ui.run(main)` + `page.render(App)`。未覆写的 flet 名字由 `ui` 透传；同名但语义不同的控件走 `ui.ft.X` 兼容门面；表格直接使用 `ui.DataTable` 的滚动模式（原独立表格扩展引擎已并入 flet 核心） |
| [mistune](https://mistune.lepture.com/) ≥ 3.3.4 | 行内 AST 解析；HTML 导出（含 strikethrough / mark / 上下标 / 表格等插件） |
| [uharfbuzz](https://github.com/harfbuzz/uharfbuzz) ≥ 0.40.0 | 文本整形测量（与 Skia/Flutter 同引擎，光标像素级对齐渲染层文字） |
| [Pillow](https://pillow.readthedocs.io/) ≥ 12.3.0 | 图片尺寸读取与缩放 |
| [Pygments](https://pygments.org/) ≥ 2.19.0 | 代码块语法分词（`services/code_highlight.py`，惰性导入；未知语言 / 超长代码回退纯文本，仅失去上色） |
| watchdog ≥ 4.0.0 | 文件树外部修改检测 |

> **Python** ≥ 3.12（`pyproject.toml`）；模型层使用 `StrEnum`（3.11+ 特性）

## 安装与运行

**推荐**（基于 `pyproject.toml`）：

```bash
pip install -e .
python main.py
```

或安装依赖后运行：

```bash
pip install "cs-ui>=1.2.0.dev0,<1.3" mistune pillow uharfbuzz pygments watchdog
python main.py
```

> cs-ui 1.2 dev 尚未发布到 PyPI：本地开发把 `cs-ui` 检出到与本仓库同级的目录，用
> `uv sync`（`pyproject.toml` 已配本地可编辑源）即可复现；`pip install -e .` 则复用
> 当前环境里已装好的 cs-ui 1.2。

安装后也可通过入口命令启动：

```bash
cs-markdown-editor
```

## 快捷键

所有快捷键均可在 **设置 → 快捷键** 中自定义：点击「修改」→ 按下新组合键 → 立即生效；`Esc` 取消、`Backspace` 清空。支持冲突检测、导入 / 导出方案、恢复默认。

### 浏览态（无激活行）

| 快捷键 | 功能 |
|---|---|
| `Ctrl+s` | 保存 — 保存当前文档到磁盘 |
| `Ctrl+Shift+s` | 另存为 — 另存为新文件（Ctrl+Shift+S），保存后切换到新路径 |
| `Ctrl+o` | 打开 — 打开 Markdown 文件 |
| `Ctrl+Shift+o` | 打开文件夹 — 打开文件夹作为工作区，锚定侧边栏文件树根目录 |
| `Ctrl+n` | 新建 — 创建空白文档 |
| `Ctrl+z` | 撤销 — 回退上一笔编辑 |
| `Ctrl+y` | 重做 — 恢复最近撤销的编辑 |
| `Ctrl+Shift+z` | 重做（备用） — 兼容 VS Code 风格的重做键位 |
| `Ctrl+Shift+b` | 切换侧边栏 — 显示或隐藏侧边栏 |
| `Alt+t` | 切换主题 — 在亮色与暗色主题间切换 |
| `Ctrl+/` | 原文模式 — 在可视化编辑与原始 Markdown 间切换 |
| `Ctrl+comma` | 打开设置 — 进入设置中心 |
| `Ctrl+Shift+k` | 聚焦模式 — 切换窗口全屏聚焦写作 |
| `Alt+z` | 自动换行 — 切换文档长行是否自动换行（VSCode 风格） |
| `Ctrl+\` | 拆分编辑器 — 向右拆分编辑器，多视口查看同一文档（VSCode 风格 Ctrl+\） |
| `Ctrl+w` | 关闭标签 — 关闭当前标签（全局生效，脏标签走确认） |
| `Ctrl+Shift+t` | 重新打开关闭的标签页 — 按关闭顺序恢复最近关闭的标签（可连续按多次，文件从磁盘重新加载） |
| `Ctrl+tab` | 下一个标签 — 切换到右侧标签（循环） |
| `Ctrl+Shift+tab` | 上一个标签 — 切换到左侧标签（循环） |
| `Ctrl+l` | 无序列表 — 将当前行切换为无序列表 |
| `Ctrl+Shift+l` | 任务列表 — 将当前行切换为任务列表项（- [ ]） |
| `Alt+c` | 切换任务状态 — 勾选/取消勾选当前任务列表项 |
| `Ctrl+Shift+m` | 公式块 — 将当前行切换为块级公式（$$...$$），并进入编辑态 |
| `Ctrl+Shift+u` | 分隔线 — 将当前行切换为分隔线 |
| `Ctrl+t` | 表格 — 将当前行切换为 2×2 表格（1 表头 + 1 数据行），并进入表格编辑态 |
| `Ctrl+c` | 复制 — 复制选区文本到剪贴板 |
| `Ctrl+x` | 剪切 — 复制选区文本到剪贴板并删除选中内容 |
| `Ctrl+v` | 粘贴 — 在光标处插入剪贴板内容，多行自动拆分 |
| `Ctrl+Shift+v` | 纯文本粘贴 — 粘贴并剥离 Markdown 语法（MarkText 风格） |
| `Ctrl+a` | 全选 — 选中整个文档内容 |
| `Ctrl+f` | 聚焦搜索 — 切到侧边栏搜索面板并聚焦搜索框 |
| `Ctrl+h` | 切换替换条 — 展开/收起替换条（VSCode 风格 Ctrl+H），自动切到搜索面板 |
| `Alt+enter` | 替换当前匹配 — 替换当前匹配项并跳到下一个匹配 |
| `Ctrl+Alt+enter` | 全部替换 — 替换当前文档/工作区内所有匹配项 |
| `Ctrl+;` | 插入日期 — 在光标处插入当前日期（YYYY-MM-DD），浏览态在当前行末尾插入 |
| `Ctrl+Shift+;` | 插入日期时间 — 在光标处插入当前日期时间（YYYY-MM-DD HH:mm:ss），浏览态在当前行末尾插入 |
| `Shift+Alt+f` | 格式化文档 — 按规范格式化整篇 Markdown：行尾空格/末尾换行、行内代码、任务列表、引用、中英文混排空格 |
| `Ctrl+Shift+f` | 全局查找 — 在侧边栏搜索面板中跨文件查找 |
| `Ctrl+Shift+g` | 源代码管理 — 展开侧边栏并切到 Git 面板（VSCode 风格 `Ctrl+Shift+G`） |
| `Ctrl+Shift+=` | 放大 — 放大界面（Ctrl+Shift+=），每次 +10% |
| `Ctrl+Shift+-` | 缩小 — 缩小界面（Ctrl+Shift+-），每次 -10% |
| `Ctrl+Shift+0` | 实际大小 — 重置缩放为 100%（Ctrl+Shift+0） |

### 编辑态（光标在文档中）

| 快捷键 | 功能 |
|---|---|
| `Ctrl+s` | 保存 — 保存当前文档到磁盘 |
| `Ctrl+Shift+s` | 另存为 — 另存为新文件（Ctrl+Shift+S），保存后切换到新路径 |
| `Ctrl+z` | 撤销 — 回退上一笔编辑 |
| `Ctrl+y` | 重做 — 恢复最近撤销的编辑 |
| `Ctrl+Shift+z` | 重做（备用） — 兼容 VS Code 风格的重做键位 |
| `Ctrl+Shift+b` | 切换侧边栏 — 显示或隐藏侧边栏 |
| `Ctrl+enter` | 原文模式 — 在可视化编辑与原始 Markdown 间切换 |
| `Ctrl+Shift+k` | 聚焦模式 — 切换窗口全屏聚焦写作 |
| `Alt+z` | 自动换行 — 切换文档长行是否自动换行（VSCode 风格） |
| `Ctrl+\` | 拆分编辑器 — 向右拆分编辑器，多视口查看同一文档（VSCode 风格 Ctrl+\） |
| `Ctrl+l` | 无序列表 — 将当前行切换为无序列表 |
| `Ctrl+Shift+l` | 任务列表 — 将当前行切换为任务列表项（- [ ]） |
| `Alt+c` | 切换任务状态 — 勾选/取消勾选当前任务列表项 |
| `Ctrl+Shift+m` | 公式块 — 将当前行切换为块级公式（$$...$$），并进入编辑态 |
| `Ctrl+Shift+u` | 分隔线 — 将当前行切换为分隔线 |
| `Ctrl+t` | 表格 — 将当前行切换为 2×2 表格（1 表头 + 1 数据行），并进入表格编辑态 |
| `Ctrl+b` | 加粗 — 选中文本包裹 **，无选中插入空标记 |
| `Ctrl+i` | 斜体 — 选中文本包裹 *，无选中插入空标记 |
| `Ctrl+Shift+h` | 高亮 — 选中文本包裹 ==，无选中插入空标记 |
| `Ctrl+`` | 行内代码 — 选中文本包裹 `，无选中插入空标记 |
| `Ctrl+k` | 链接 — 选中文本包裹为 [text](url)，无选中插入空链接 |
| `Ctrl+m` | 行内公式 — 选中文本包裹 $，无选中插入空标记 |
| `Ctrl+d` | 删除线 — 选中文本包裹 ~~，无选中插入空标记 |
| `Ctrl+c` | 复制 — 复制选区文本到剪贴板 |
| `Ctrl+x` | 剪切 — 复制选区文本到剪贴板并删除选中内容 |
| `Ctrl+v` | 粘贴 — 在光标处插入剪贴板内容，多行自动拆分 |
| `Ctrl+Shift+v` | 纯文本粘贴 — 粘贴并剥离 Markdown 语法（MarkText 风格） |
| `Ctrl+a` | 全选 — 选中整个文档内容 |
| `Ctrl+f` | 聚焦搜索 — 切到侧边栏搜索面板并聚焦搜索框 |
| `Ctrl+h` | 切换替换条 — 展开/收起替换条（VSCode 风格 Ctrl+H），自动切到搜索面板 |
| `Alt+enter` | 替换当前匹配 — 替换当前匹配项并跳到下一个匹配 |
| `Ctrl+Alt+enter` | 全部替换 — 替换当前文档/工作区内所有匹配项 |
| `Ctrl+;` | 插入日期 — 在光标处插入当前日期（YYYY-MM-DD），浏览态在当前行末尾插入 |
| `Ctrl+Shift+;` | 插入日期时间 — 在光标处插入当前日期时间（YYYY-MM-DD HH:mm:ss），浏览态在当前行末尾插入 |
| `Shift+Alt+f` | 格式化文档 — 按规范格式化整篇 Markdown：行尾空格/末尾换行、行内代码、任务列表、引用、中英文混排空格 |
| `Ctrl+Shift+f` | 全局查找 — 在侧边栏搜索面板中跨文件查找 |
| `Ctrl+Shift+g` | 源代码管理 — 展开侧边栏并切到 Git 面板（VSCode 风格 `Ctrl+Shift+G`） |
| `Ctrl+Shift+=` | 放大 — 放大界面（Ctrl+Shift+=），每次 +10% |
| `Ctrl+Shift+-` | 缩小 — 缩小界面（Ctrl+Shift+-），每次 -10% |
| `Ctrl+Shift+0` | 实际大小 — 重置缩放为 100%（Ctrl+Shift+0） |

### 其他固定键（不可自定义）

下表为**未登记进 `ACTION_REGISTRY`** 的固定键（不出现在「设置 → 快捷键」中），
键位与行为写在 `views/key_bindings.py` 的分发实现里：

| 快捷键 | 功能 |
|--------|------|
| `Ctrl+0` | 当前行恢复为普通段落 |
| `Ctrl+1` – `Ctrl+6` | 当前行为 H1–H6 标题 |
| `Escape` | 清空所有副光标 → 清除向外选区；均无时交给编辑器默认行为（**不再切换侧边栏**，侧边栏固定为 `Ctrl+Shift+B`） |
| `Alt+Click` / `Alt+Shift+Click` | 添加副光标 / 列光标（多光标） |
| `Shift+Click` / `Shift+方向键` | 从光标处向外扩展选区（跨段 / 跨行） |

> 上面的「编辑态」表中，行内格式（加粗 / 斜体 / 高亮 / 删除线 / 行内代码 / 链接 /
> 行内公式）由 `ShortcutManager.inline_format_combos()` 从设置动态解析，改键后立即生效。
>
> 「浏览态」与「编辑态」两张表所列动作均登记在 `ACTION_REGISTRY` 中，可在
> 「设置 → 快捷键」里逐层改键。**全局窗口级动作（文件 / 标签 / 视图 / 搜索替换）在两层
> 都生效，两层各自改的键位都会被识别**（见表内说明）。
>
> **Git 提交框**另有两条只在「提交信息输入框获得焦点」时生效的快捷键：`Ctrl+Enter`
> 提交暂存区、`Ctrl+Shift+Enter` 提交所有更改（VSCode 同款）。它们**刻意不设全局默认键位**
> ——否则会在编辑器里抢走 `Ctrl+Enter`（那里是「切换原文模式」）。可在「设置 → 快捷键」
> 中用 `git_commit` / `git_commit_all` 两项自定义，改后只在提交框内生效。

### 光标导航（固定，不可自定义）

| 快捷键 | 功能 |
|--------|------|
| `←` / `→` | 段间跨行移动（到边界时跳到相邻段；标题整行编辑时在行首 / 行尾跨行）；软换行时跨视觉行移动 |
| `↑` / `↓` | 按视觉行上下移动（软换行开启时按视觉行而非逻辑行），跨行记忆列偏移 |
| 代码块边界方向键 | 光标在代码块第一行按 `↑`（或行首按 `←`）跳出到上一行行尾、最后一行按 `↓`（或行尾按 `→`）跳出到下一行行首（Typora 式）；代码块前/后无行（或相邻行为岛屿块）时自动创建新空行承接光标 |
| `Home` / `End` | 跳到行首 / 行尾 |
| `Ctrl+Home` / `Ctrl+End` | 跳到文档首 / 末 |
| `PageUp` / `PageDown` | 按视觉行向上 / 下翻页 |
| `Backspace` | 行首与前一行合并（删除换行符，光标落在合并点）；向外选区激活时删除选区 |
| `Delete` | 行尾与下一行合并（删除换行符，光标落在合并点）；向外选区激活时删除选区 |
| `Tab` / `Shift+Tab` | 列表项缩进 / 降级（每级 2 空格，有序列表缩进重置为 1，顶级降级转段落）；引用行增减嵌套层级（顶级降级转段落）；表格内单元格导航（**末格 `Tab` 新增一行**，Typora 式） |
| `Enter` | 提交当前段并换行（列表自动续行；标题在光标处拆分为两行）；表格内移动到下行同列（**末行新增一行**） |
| `Shift+Click` | 从编辑光标起始向外选区（跨段 / 跨行）；渲染态同段选中可被行内格式快捷键包裹 |
| `Shift+←` / `Shift+→` | 向左 / 右扩展向外选区（段边界时起始选区） |
| `Shift+↑` / `Shift+↓` | 向上 / 下扩展向外选区 |

工具栏按钮提供 H1–H3、正文、列表、引用、代码块、分隔线，以及加粗、斜体、高亮、行内代码、链接、删除线等行内格式操作，tooltip 动态显示当前绑定的快捷键。

## 架构设计

### 分层架构

```
┌──────────────────────────────────────────────────────────────┐
│  main.py            sys.path 引导 → bootstrap.run()         │
├──────────────────────────────────────────────────────────────┤
│  app/               App 组件（AppContext + 控制器模式）       │
│    __init__.py      App：hooks → ctx → 控制器装配 → render    │
│    _context.py      AppContext：状态容器（稳定区+快照区+装配槽）│
│    _tab_management  组感知标签 CRUD（激活/关闭/循环按组）      │
│    _file_io_ops     文件读写/打开/保存/导出（组内去重+共享doc）│
│    _file_dialogs    对话框 + 右键菜单分发                     │
│    _diff_controller 对比标签创建/脏状态                       │
│    _settings_...    设置/主题/快捷键捕获/侧边栏               │
│    _split_editor    拆分组开关（右组创建/合并）/焦点视口切换   │
│    _focus_router    焦点路由/跳转/脏状态按组路由与同步        │
│    _keyboard        KeyDispatcher 装配 + 绑定                 │
│    _render          渲染树：sidebar/editor_area/footer/Stack  │
│    _tab_helpers     纯函数（new_tab/tab_group/group_indices…）│
│    autosave.py      自动保存（间隔触发+共享doc去重）          │
│    diff_scroll_sync DiffScrollSync（对比双视口同步滚动）      │
├──────────────────────────────────────────────────────────────┤
│  views/             声明式 cs-ui 视图组件                    │
│    editor/          编辑器根组件包（EditorContext + 工厂模式） │
│      __init__.py    MarkdownEditor：hooks → ctx → 工厂 → 渲染 │
│      _context.py    EditorContext：状态容器（双区 + 装配槽）  │
│      _cursor.py     光标/IME 输入核心组（紧耦合不拆散）       │
│      _navigation    光标移动（视觉行/垂直导航/记忆列）        │
│      _scroll.py     滚动/行高缓存/命中测试/跳转              │
│      _outward.py    向外选区（步进/扩展/删除/剪切/复制）      │
│      _clipboard.py  剪贴板/SelectionArea 选区                │
│      _fence.py      围栏岛屿（CODE/MATH/TABLE）编辑           │
│      _image.py      图片右键菜单（拷贝/另存为/删除）          │
│      _render.py     行控件列表构造（LineView/TableView/diff） │
│      _history/_indent/_blocks/_inline_format/                │
│      _raw_mode/_focus/_key/_actions/_helpers  其他工厂       │
│    line_view.py     行视图（围栏岛屿 / RenderedLine + Stack）  │
│    rendered_line.py 渲染层：TextSpan + GestureDetector 命中   │
│    cursor_layer.py  透明光标 TextField（IME 友好）            │
│    pixel_layout.py  像素布局缓存 + 命中测试                   │
│    segment_view.py  段级 TextSpan 渲染                        │
│    key_bindings.py  KeyDispatcher 键盘事件分发                │
│    toolbar.py / sidebar.py / tab_bar.py / status_bar.py       │
│    settings_dialog.py / table_view.py / diff_view.py /        │
│    file_dialogs.py                                            │
├──────────────────────────────────────────────────────────────┤
│  core/              编辑器核心状态                            │
│    actions.py       EditorActions：editor → App 动作契约      │
│    cursor.py        CursorState：光标位置镜像（ref 非 state）  │
│    history.py       EditHistory：撤销/重做栈（混合快照）      │
├──────────────────────────────────────────────────────────────┤
│  services/          业务逻辑层                                │
│    shortcuts.py     ShortcutManager：读取/更新/冲突检测       │
│    file_io.py       read_text / write_text                    │
├──────────────────────────────────────────────────────────────┤
│  utils/             通用工具层（无项目内依赖）                │
│    segment_helpers  段类型常量 / display_text / 段拆分        │
│    text_layout      HarfBuzz 文本测量 / 图片尺寸              │
│    table_helpers    表格行解析与拼接                          │
│    file_helpers     文件名派生                                │
├──────────────────────────────────────────────────────────────┤
│  config/            配置层                                    │
│    settings.py      DEFAULT_SETTINGS / load / save（深合并）  │
│    sample.py        示例文档                                  │
├──────────────────────────────────────────────────────────────┤
│  models/            数据模型（@ft.observable）                │
│    document.py      Segment / Line / Document 三级状态        │
├──────────────────────────────────────────────────────────────┤
│  parser.py          Markdown 解析：行级 / 段级 / 选区↔源码    │
│  styles.py          主题配色 / 段→TextStyle / 排版常量        │
└──────────────────────────────────────────────────────────────┘
```

### 三级状态模型

```
Document ─── Line ─── Segment
  │           │          │
  │           │          └─ 最小可编辑单元（纯文本 / **加粗** / `代码` / 链接 …）
  │           └─ 块级行（标题 / 列表 / 引用 / 代码块 / 分隔线 …）
  └─ 整个文档（行列表 + 文件元信息）
```

三者均用 `@ft.observable` 装饰，字段变更自动触发依赖组件重绘，符合 `UI = f(state)` 声明式范式。`models/` 是包，`__init__.py` 重新导出所有公共符号，保持 `from models import Document` 等引用兼容。

### Stack 双层光标级架构

```
┌─────────────────────────────────────────────┐
│  ft.Stack                                   │
│  ┌───────────────────────────────────────┐  │
│  │  底层：RenderedLine                    │  │
│  │  - TextSpan 列表（raw_to_visible_spans）│  │
│  │  - cursor_off=None：所有标记透明       │  │
│  │  - cursor_off=int：光标段标记变灰可见  │  │
│  │  - GestureDetector：点击/拖拽命中测试  │  │
│  ├───────────────────────────────────────┤  │
│  │  顶层：cursor_text_field（透明）       │  │
│  │  - 全透明背景/边框/文字                │  │
│  │  - StrutStyle 与底层共用（行高对齐）   │  │
│  │  - Stack 内绝对定位 (cursor_px_x, 0)   │  │
│  │  - 不设 value（IME 友好）              │  │
│  └───────────────────────────────────────┘  │
└─────────────────────────────────────────────┘
```

**编辑流（光标级，无段级编辑态，IME 友好）**：

```
点击渲染层 → hit_test(x, y) → (li, raw_off) → set_cursor(li, off) → 重渲染
  → use_effect 调 cursor_field.focus() → 透明 TextField 聚焦，光标像素位置闪烁
  → 输入字符 → TextField.on_change(value) → handle_char_input（ignore/replace/append）
  → line.raw 插入 value → parser.reparse_line_atomic（原子化，1 次 observable 通知）
  → cursor_ref.reset(off + len(value))  # 不递增 nav_seq，保持 IME 组合态
  → use_effect([clear_value_seq]) 异步清空 TextField 内部 value → 准备下次输入
  → 渲染层 Text 显示新内容，TextField 重新定位到新光标位置
```

**围栏岛屿**（CODE / TABLE / MATH / HR / TOC）：自管理独立控件，不进入 Stack。代码块用 Flet 原生双态（`views/code_block.py`：高亮浏览 + 多行 `TextField` 编辑）；表格用 cs-ui `DataTable` 滚动模式 + 单元格编辑（行高由常量锁定，滚动容器有界）；公式 / 分隔线 / TOC 视图态渲染。

### 像素布局与命中测试（`views/pixel_layout.py`）

```
LineLayoutCache（每次渲染重建）
  ├─ 逐行累加 Y：top / height / text_top / text_height
  ├─ 逐段累加 X：raw_offsets_x[0..len(raw)]（相对文字左起点）
  │   ├─ cursor_raw_offset=None（浏览态）：所有段标记折叠，仅 display_text 占宽度
  │   └─ cursor_raw_offset=int（激活行）：光标段 measure_text_offsets 整形 raw
  │      （含标记宽度，捕获 kerning），其余段标记折叠
  ├─ cursor_px(li, off) → (x, y_in_stack, height)：光标像素位置
  └─ hit_test(x, y) → (li, raw_offset)：先 y 二分定位行，再 x 中点吸附 + 折叠标记扫描
```

**光标在段内**：该段标记变灰可见占宽度（逐字符测量 raw）；其余段标记折叠。保证光标 X 与渲染层 TextSpan 像素级对齐（HarfBuzz 与 Skia 同引擎）。

### 自适应宽度与软换行（2D 视觉行布局）

开启自动换行（`Alt+Z`，默认开）时，长行按可用宽度切分为多个视觉行，光标从 1D（行内偏移）升级为 2D（视觉行 + 列）定位：

```
_line_visual_layout(line, base, wrap_width, cursor_raw_offset, line_height)
  ├─ 按可用宽度 wrap_width 切分逻辑行 → N 个 VisualLine
  │   ├─ CJK 逐字断行、西文按词断行（保留断行点偏移）
  │   ├─ 每个 VisualLine 记录 start_raw / offsets_x[]（逐字符 X 像素）
  │   └─ vline_idx（视觉行序号，用于光标 Y 定位）
  ├─ 渲染层 _maybe_stack_multi：按视觉行切片 flat spans → 多个单行 Text
  └─ 光标层 _cursor_overlay：_find_vline_for_raw 定位视觉行
      └─ cursor_px_y = vline.vline_idx * text_h（2D Y 定位）

raw-flat 映射（_build_raw_to_flat_map）
  └─ 原始 Markdown 偏移 ↔ 渲染文本位置，支持跨视觉行 span 切片
```

渲染层与光标测量**共用同一 `_line_visual_layout` 断行算法**，换行点天然一致；上下方向键 / PageUp / PageDown 按视觉行导航，跨视觉行保持记忆列（`preferred_col_ref`）。窗口尺寸变化时 `viewport_w` state 触发 `content_width` 重算，段落实时重排。

### 向右拆分编辑器（左右独立标签组）

`Ctrl+\`（VSCode 风格）开启拆分：标签行与编辑区同步分左右两栏，**每组拥有独立标签列表**（`tab.group`：0=左 / 1=右），可打开不同文件并行编辑：

```
app/
  ├─ split_editor / active_pane state（是否拆分 / 焦点组 0=左 1=右）
  ├─ active_index_left / active_index_right：各组激活标签全局索引（独立 state + ref 镜像）
  ├─ session_left / session_right：各组编辑器会话计数（key 的一部分）
  │   └─ 仅本组激活标签变化时递增 → 另一侧编辑器 key 不变，光标/滚动不重置
  ├─ tabs[i]["group"]：标签归属组（缺省 0=左；diff 标签固定左组全宽渲染）
  ├─ nav_ref / nav_ref_split：两组编辑器各自的 EditorActions 引用
  └─ KeyDispatcher.actions_ref = 焦点组编辑器的 nav_ref（键盘事件作用于焦点组）
```

**开启 / 合并**（`app/_split_editor.py`）：开启时右组以**当前焦点侧激活标签**创建副本——直接共享源标签的同一 `document` 对象（含未保存修改与 dirty），焦点切到右组；合并时右组空白标签丢弃、非空白标签改 `group=0` 并入左组，按对象身份重新定位左组激活。

**组感知标签管理**（`app/_tab_management.py`）：

- `activate_index`：统一激活入口——设置所属组激活索引、切换焦点侧、按组递增会话计数（同组同标签且焦点已在该组时完全 no-op）
- `do_close_many`：按组选择新激活（组内右邻居优先、不跨组取标签）；右组清空时自动收起拆分（拆分态下右组不可为空的不变式）
- `cycle_tab`（`Ctrl+Tab`）：仅焦点组内循环
- 右键「关闭其他 / 关闭全部」：仅关闭该标签所属组的标签（组内语义）

**渲染**（`app/_render.py`）：拆分且非 diff 标签时双 `TabBar` 并排（各过滤显示本组标签，组内索引映射回全局索引；全局菜单栏在左组头部，中缝分隔线与编辑区对齐）；双 `MarkdownEditor` 各绑定本组激活标签的 document，key 为 `f"{session_left}-0"` / `f"{session_right}-1"`——左视口 key 与单编辑器模式一致，切换拆分不重置左视口状态。

**同文件多副本实时同步**（共享 document 对象，`@ft.observable` 自动传播）：

```
打开语义（_file_io_ops）：组内去重——同组已打开该路径则激活该组标签；
  另一组已打开 → 目标组新建副本并共享其 document（含未保存修改）
同步链路：
  ├─ 脏状态（_focus_router.on_dirty_change_pane）：一侧变脏/干净 → 按
  │   document 身份同步所有共享副本
  ├─ 保存（save_doc）：任一侧保存 → 共享副本同步 dirty=False + mtime + 路径
  ├─ 外部重载（_file_dialogs）：磁盘新内容统一替换所有共享副本 + 各自重建编辑器
  ├─ 外部修改检测（_backup_controller）：自我写入过滤取所有副本 mtime 最大值
  │   （否则另一副本保存会被误判为外部修改）
  └─ 自动保存 / 定时备份：按 document 身份去重，同内容不双写盘 / 双备份
```

焦点跟踪：点击某组标签 / 编辑区、光标 TextField 聚焦时切换 `active_pane`（同值不重渲染）；状态栏光标位置、TOC 跳转、键盘事件均跟随焦点组。右组编辑器隐藏工具栏（`show_toolbar=False`）且不抢占 autofocus（`keyboard_autofocus=False`），保持简洁。

### 文件对比（标签化双编辑器 diff）

文件对比以 `type: "diff"` 标签融入 tabs 系统，可与普通编辑标签并存、切换、关闭，替代独立的 overlay 对比视图：

```
main.py
  ├─ tabs[i] = {type:"diff", left_path, right_path, left_doc, right_doc, left_dirty, right_dirty}
  ├─ _tab_is_dirty(tab) / _tab_paths(tab)：统一脏状态 / 路径判断（diff 任一侧脏即为脏）
  ├─ _compare_with_selected(right_path)：创建 diff 标签（复用空白标签或追加）
  ├─ diff_nav_left / diff_nav_right：两侧编辑器各自的 EditorActions 引用
  ├─ diff_active_pane state（0=左, 1=右 焦点跟踪）
  ├─ _get_active_nav()：优先级 diff > split > 单编辑器，统一路由键盘事件 / 跳转
  ├─ save_doc：diff 标签分别保存两侧脏文档到各自路径
  └─ 同步滚动：diff_syncing_ref + diff_sync_direction_ref 防循环 + pending 追赶
```

**diff 计算与渲染**（`views/diff_view.py`）：

```
compute_diff_for_editors(left_text, right_text)
  ├─ difflib.SequenceMatcher 行级 diff
  ├─ 返回 (marks_left, marks_right, gaps_left, gaps_right)
  │   ├─ marks_left:  {line_idx: "equal"|"removed"|"modified"}
  │   ├─ marks_right: {line_idx: "equal"|"added"|"modified"}
  │   └─ gaps_*:      {after_line_idx: [height, ...]} 缺失侧行高间隙
  └─ MarkdownEditor 接收 diff_marks / diff_gaps prop → 行级背景着色 + 间隙占位

compute_changed_ranges(left_text, right_text)
  ├─ 只处理"改行"配对（纯增/纯删整行就是变更，不需要字符区间）
  ├─ 返回 (ranges_left, ranges_right)：{line_idx: [(起, 止), ...]}
  ├─ 行数超过 _MAX_CHAR_DIFF_LINES（4000）时返回空 dict（行级底色照旧）
  └─ MarkdownEditor 接收 diff_ranges → 代码块在行底色之上叠字符级强调
```

**两种文档形态的分流**（`views/editor/__init__.py` 的 `_plain_diff`）：

```
Markdown 文档（document.lines 与文本行一一对应）
  └─ diff_marks / diff_gaps 直接给块级：wrap_block(diff_mark=…) + ListView 里的间隙容器

纯文本文档（整篇恰 1 个 CODE 行，见 parser/plain.py）
  ├─ 块级置空（整篇一个逻辑行，块级染色 = 整片代码一种颜色）
  └─ 改投 code_diff_marks / code_diff_gaps / code_diff_ranges → views/code_block.py
      ├─ 行号 = code.split("\n") 下标（与行号列同一坐标系）
      ├─ 逐行底色（added/del/modified，modified 按 diff_side 取红或绿）+ gutter 3px 标记条
      ├─ 占位行仅在浏览态插入（编辑态是连续 TextField，插了底色与字形错位）
      └─ 行内强调只切 span 样式，不重排文本（拼接结果必须逐字等于原文）
```

**同步滚动**（VSCode 风格像素同步）：

```
左侧 on_scroll_change(offset) → _on_diff_left_scroll
  ├─ diff_syncing_ref=True 期间：仅主动侧（direction=lr）累积 pending，被动侧忽略
  └─ 否则 → _sync_diff_scroll_to(diff_nav_right, offset, "lr")
      ├─ 置 syncing + direction 标记
      ├─ target.scroll_to_offset(offset)  # duration=0 即时
      └─ _after_diff_sync：异步等待 60ms → 清除标记 → 追赶 pending 请求
```

方向标记区分主动 / 被动侧：syncing 期间仅主动侧 on_scroll 累积 pending 追赶，被动侧忽略，避免短文档侧 clamp 后反向拉回长文档侧（VSCode 行为：一侧到底时另一侧可继续独立滚动）。

焦点跟踪：点击侧或 `on_editor_focus` 回调切换 `diff_active_pane`（同值不重渲染）；`KeyDispatcher.actions_ref` 按焦点侧选择 `diff_nav_left` / `diff_nav_right`；状态栏光标位置、侧边栏大纲/搜索跟随焦点侧文档。右视口隐藏工具栏且不抢占 autofocus。

### EditorActions 数据契约

`core/actions.py` 的 `EditorActions` dataclass 是 editor.py 每次渲染上抛给 App 层（main.py / key_bindings.py）的动作集合，替代旧的 `nav_ref` 字典。所有字段在构造时必填（缺失即报错），包含：

- **当前状态**：`cursor_li` / `cursor_off` / `active_line` / `raw_mode` / `cursor_ref` / `selection_text_ref` / `nav_seq`
- **光标导航**：`move_left` / `move_right` / `move_home` / `move_end` / `move_doc_start` / `move_doc_end` / `move_up` / `move_down` / `page_up` / `page_down`
- **删除 / 缩进**：`backspace_core` / `delete_core` / `indent_or_outdent`
- **剪贴板 / 选区**：`handle_paste` / `handle_cut` / `handle_delete_selection` / `apply_inline_format_to_selection` / `compute_markdown_from_text`
- **向外选区**：`outward_sel` / `shift_pressed_ref` / `ctrl_pressed_ref` / `extend_outward_{left,right,up,down}` / `handle_outward_{cut,delete,copy}` / `clear_outward_sel` / `select_all`
- **全局动作**：`undo` / `redo` / `jump_to_line` / `toggle_raw` / `toggle_focus_mode` / `set_block`（Ctrl+0~6 标题级别）/ `apply_inline_format`（Ctrl+B/I/U/… 行内格式）
- **代码块 / 表格**：`code_focus_ref` / `table_focus_ref`（聚焦守卫）
- **状态栏**：`get_cursor_row_col`
- **滚动同步**：`get_scroll_state`（返回 offset / max_extent / viewport_h）/ `scroll_to_offset`（异步 scroll_to，duration=0 即时，供 diff 对比模式左右像素同步）

### 撤销 / 重做（混合快照）

```python
Snapshot = EditorSnapshot | LineEditSnapshot

@dataclass(frozen=True)
class EditorSnapshot:    # 全文快照：行结构变化（回车 / 行合并 / 多行粘贴）
    markdown: str
    cursor_li: int | None
    cursor_off: int
    raw_mode: bool
    raw_draft: str

@dataclass(frozen=True)
class LineEditSnapshot:  # 行级快照：单行编辑（字符输入 / backspace / 行内格式）
    line_idx: int
    raw: str
    cursor_li: int | None
    cursor_off: int
    raw_mode: bool
    raw_draft: str
```

`EditHistory` 固定容量 50，混合存储两种快照：单行编辑走 `LineEditSnapshot`（内存 O(1)/操作，大文档撤销栈不膨胀）；行结构变化走 `EditorSnapshot` 全文序列化。相邻相同快照去重。

### 键盘事件分发

`KeyDispatcher`（`views/key_bindings.py`）替代 main.py 的 on_key 闭包，持有 `actions_ref` 引用，每次渲染读取最新 `EditorActions`：

```
page.on_keyboard_event → KeyDispatcher.handle(e)
  ├─ 快捷键捕获模式（capturing != (None, None) 时优先拦截，写入新组合键）
  ├─ 原生编辑控件聚焦守卫（code_focus_ref / table_focus_ref → 放行导航 + 剪贴板键）
  ├─ 向外选区拦截块（outward_sel is not None 时优先路由）
  │   ├─ BackSpace / Delete → handle_outward_delete
  │   ├─ Ctrl+X → handle_outward_cut
  │   ├─ Ctrl+C → handle_outward_copy
  │   ├─ Escape → clear_outward_sel
  │   ├─ Shift+Arrow → extend_outward_*
  │   └─ 非 Shift 方向键 → clear_outward_sel
  ├─ layer 判定（cursor_li is not None → edit；否则 browse）
  ├─ edit 层：_handle_edit_nav（导航键 + Shift+Arrow 起始 outward）
  ├─ browse 层 Backspace：handle_delete_selection（SelectionArea 选区）
  └─ _handle_shortcuts（save / new / open / copy / cut / paste / undo / redo …）
```

**关键路由点**：向外选区激活时 `cursor_li is None` → `layer=browse`，若不拦截则 `_handle_edit_nav` 不被调用、Backspace 误路由到 SelectionArea 删除分支。因此在 `handle` 顶部加拦截块，在 layer 判定前优先路由 outward_sel 相关键。

**多视口 actions_ref 选择**：`actions_ref` 在每次渲染时按当前模式动态绑定——对比标签按 `diff_active_pane` 选择 `diff_nav_left` / `diff_nav_right`，拆分编辑器按 `active_pane` 选择 `nav_ref` / `nav_ref_split`，单编辑器用 `nav_ref`。优先级：diff > split > 单编辑器（`_get_active_nav()` 统一路由）。

### 快捷键自定义（捕获式）

```
设置 → 快捷键 tab → 点击「修改」
  → set_capturing((layer, action_id))
  → KeyDispatcher.handle 顶部拦截下一个组合键
  → _on_capture(layer, action_id, combo)
  → shortcut_mgr.update(layer, action_id, combo)
  → set_capturing((None, None)) 退出捕获模式
  → 改键立即生效（dispatcher_ref.current 每次渲染读取最新实例）
```

`dispatcher_ref` 解决空依赖 effect 闭包捕获首次 dispatcher 的 bug：每次渲染 `dispatcher_ref.current = dispatcher`，`_handler` 通过 ref 读取最新实例，改键后即时生效。`Esc` 取消捕获、`Backspace` 清空绑定。

### 文件结构

```
cs-markdown-editor/
├── main.py                  # 启动引导：把 src/ 放进 sys.path 后调用 bootstrap.run()
├── settings.json            # 用户设置（内容宽度、边距、字号、行高、主题、代码高亮、快捷键等）
├── pyproject.toml           # 项目元数据与依赖
├── assets/
│   ├── fonts/
│   │   └── AlibabaPuHuiTi-3-55-Regular.otf
│   └── images/              # 示例图片等资源
└── src/cs_markdown_editor/  # 应用包（下列功能子包均在其下）
    ├── bootstrap.py         # 入口实现：注册字体/主题、page.render(App)
    ├── _paths.py            # 资源/设置路径唯一出口
    ├── styles.py            # 主题配色、段→TextStyle、标题字重、列表色阶、Border 工具
    ├── app/                     # App 组件包（AppContext + 控制器模式）
    │   ├── __init__.py          # App 组件：hooks → ctx 构造 → 控制器装配 → render
    │   ├── _context.py          # AppContext dataclass（kw_only：稳定区+快照区+装配槽）
    │   ├── _tab_management.py   # 组感知标签 CRUD / 统一激活 / 批量关闭 / 关闭确认 / 会话计数
    │   ├── _file_io_ops.py      # 文件读写 / 打开（组内去重+共享doc）/ 保存 / 导出 / 最近文件
    │   ├── _file_dialogs.py     # 文件操作对话框 + 标签/侧边栏右键菜单分发 + 外部重载同步
    │   ├── _diff_controller.py  # 对比标签创建 / 选源 / 脏状态上报
    │   ├── _settings_controller.py # 设置更新 / 主题 / 快捷键捕获 / 侧边栏 / 导入导出
    │   ├── _split_editor.py     # 拆分组开关（右组创建/合并）/ 对比焦点视口切换
    │   ├── _focus_router.py     # 焦点路由 / 跳转 / 脏状态按组路由与共享副本同步
    │   ├── _keyboard.py         # KeyDispatcher 构造 + page.on_keyboard_event 绑定
    │   ├── _render.py           # 渲染树：sidebar/双TabBar/editor_area/footer/dialogs/Stack
    │   ├── _tab_helpers.py      # 纯函数：new_tab / tab_group / group_indices / is_blank_untitled …
    │   ├── _backup_controller.py # 定时备份 / 自动保存 / 外部修改检测（多副本mtime过滤）/ 崩溃恢复
    │   ├── autosave.py          # 自动保存（间隔触发 + 共享doc去重，AutosaveContext 注入依赖）
    │   └── diff_scroll_sync.py  # DiffScrollSync：对比双视口同步滚动状态机（4-ref + 60ms 追赶）
    ├── config/
    │   ├── settings.py          # DEFAULT_SETTINGS / load_settings / save_settings（深合并 shortcuts）
    │   └── sample.py            # 示例文档 SAMPLE_MD
    ├── core/
    │   ├── actions.py           # EditorActions dataclass：editor → App/key_bindings 动作契约
    │   ├── cursor.py            # CursorState：base / extent / draft_len 光标状态
    │   └── history.py           # EditHistory：撤销/重做栈（EditorSnapshot | LineEditSnapshot）
    ├── models/
    │   └── document.py          # Segment / Line / Document（@ft.observable）
    ├── services/
    │   ├── shortcuts.py         # ShortcutManager：读取/更新/重置/冲突检测 + ACTION_REGISTRY
    │   ├── shortcut.py          # .lnk 快捷方式解析（MS-SHLLINK 纯解析 + PowerShell 回退 + 缓存 + 链式展开）
    │   ├── file_io.py           # read_text / write_text（原子写入）
    │   ├── file_ops.py          # 文件树操作（新建/重命名/删除/复制/移动/在资源管理器中显示）
    │   ├── backup.py / recovery.py / export.py # 备份 / 崩溃恢复 / 导出
    │   └── clipboard_html.py / html_to_markdown.py # 富文本剪贴板转换
    ├── utils/
    │   ├── segment_helpers.py   # PREFIX_SEGTYPES / MONO_SEGTYPES / WRAP_SYNTAX / display_text / split_seg_for_display
    │   ├── text_layout.py       # HarfBuzz measure_text_offsets / measure_text_width / image_fit_size
    │   ├── table_helpers.py     # 表格行解析与拼接、对齐正则
    │   └── file_helpers.py      # 文件名派生等文件工具
    └── views/
        ├── editor/              # 编辑器根组件包（EditorContext + 工厂模式）
        │   ├── __init__.py      # MarkdownEditor：hooks → ctx → 工厂调用 → 装配 → 渲染
        │   ├── _context.py      # EditorContext dataclass（双区：稳定区 + 快照区）
        │   ├── _helpers.py      # _make_stable_cb / _noop / 模块级常量与 re.compile
        │   ├── _cursor.py       # 光标/IME 输入核心组（set_cursor/handle_char_input/handle_paste/backspace/delete）
        │   ├── _navigation.py   # 光标移动（left/right/home/end/up/down/视觉行/记忆列）
        │   ├── _scroll.py       # 滚动/行高缓存/命中测试/跳转/页面滚动
        │   ├── _outward.py      # 向外选区（步进/扩展/选词/删除/剪切/复制/全选/切行）
        │   ├── _clipboard.py    # 剪贴板/SelectionArea 选区/行内格式包裹
        │   ├── _fence.py        # 围栏岛屿编辑（CODE/MATH/TABLE 聚焦/失焦/防抖历史）
        │   ├── _image.py        # 图片右键菜单操作（拷贝Markdown/拷贝图片/另存为/删除）
        │   ├── _blocks.py       # 块级操作（标题/任务/表格/语言切换/新行）
        │   ├── _inline_format.py # 行内格式（加粗/斜体/代码/删除线/链接）
        │   ├── _indent.py       # 缩进/反缩进/新行后
        │   ├── _history.py      # 撤销/重做（快照/行编辑/防抖）
        │   ├── _raw_mode.py     # 原文模式/聚焦模式
        │   ├── _focus.py        # 光标/公式 TextField 聚焦
        │   ├── _key.py          # 键盘事件（on_key_down/up）
        │   ├── _actions.py      # EditorActions 装配（37 字段写入 nav_ref）
        │   └── _render.py       # 行控件列表构造（LineView/TableView/diff 间隙合并）
        ├── line_view.py         # 行视图：围栏岛屿分支 + RenderedLine + Stack + 跳转高亮 + diff 行级背景着色
        ├── rendered_line.py     # 渲染层：raw_to_visible_spans + GestureDetector 命中 + 图片行渲染（左键编辑/右键菜单）
        ├── cursor_layer.py      # 透明光标 TextField（IME 友好，StrutStyle 行高对齐）
        ├── pixel_layout.py      # LineLayoutCache：像素布局缓存 + cursor_px + hit_test
        ├── segment_view.py      # 段级 TextSpan 渲染（含向外选区字符级高亮）
        ├── key_bindings.py      # KeyDispatcher：浏览/编辑两层 + outward 拦截 + 快捷键捕获 + 原生控件守卫
        ├── table_view.py        # 表格视图：cs-ui DataTable 滚动模式 + 单元格编辑、行列增删、对齐、删除整表、Tab/Enter 导航
        ├── diff_view.py         # 文件对比：compute_diff_for_editors 行级 diff + compute_changed_ranges 字符区间
        ├── file_dialogs.py      # 文件操作对话框：新建文件/文件夹/重命名/删除确认
        ├── toolbar.py           # 格式工具栏：块级/行内按钮，tooltip 动态显示自定义键位
        ├── tab_bar.py           # 顶部多文档标签栏（含 diff 标签渲染）+ ConfirmCloseDialog + 右键菜单
        ├── sidebar.py           # 侧边栏：文件树（.lnk快捷方式/外部变化轮询监测）/ 大纲 / 搜索
        ├── settings_dialog.py   # 设置对话框：五分区配置面板 + 快捷键捕获式自定义
        ├── raw_editor.py        # 原文模式编辑器（RawEditor）
        ├── tool_area.py         # 工具栏区域容器
    └── status_bar.py        # 状态栏：光标行列 / 段落数 / 词数 / 字符数 / 阅读时长 / 换行 / 拆分指示
```

```
tests/                      # 单元测试（python -m pytest tests/ -q，共 970+ 项）
├── 解析/序列化：test_parser_roundtrip / test_serialize / test_reparse / test_selection_ops / test_highlight / test_mixed_format_toggle
├── 编辑器交互：test_soft_wrap（2D视觉行）/ test_cursor*（IME/段尾/围栏提交）/ test_paste / test_history / test_extract_outward
├── 标签管理：test_tab_management（组感知激活/关闭）/ test_tab_helpers（new_tab/tab_group/group_indices）
├── 拆分编辑器：test_split_editor（拆分开合/递归回归）/ test_open_dedupe（组内去重）/ test_shared_doc_sync（共享document同步）
├── 文件侧边栏：test_shortcut（.lnk解析）/ test_fs_watch（文件夹监测）/ test_sidebar_file_tree / test_sidebar_search / test_sidebar_replace / test_open_folder
├── 保存备份：test_file_io / test_autosave / test_backup
├── 文件对比：test_diff_scroll_sync / test_plain_diff（非 Markdown 文件的代码行级 diff）
├── 岛屿/渲染：test_table_smoke / test_table_copy / test_table_inline_render / test_fence_code_backspace / test_hr_render / test_task_smoke / test_image_ops / test_image_paste
└── 其他：test_key_bindings / test_shortcuts / test_text_layout / test_editor_helpers / test_export / test_utils_helpers …
```

### 样式系统（`styles.py`）

| 能力 | 说明 |
|------|------|
| `Colors` dataclass | 亮 / 暗两套配色（bg / surface / text / muted / link / code_bg / heading_colors / diff_add_bg / diff_del_bg / diff_gap_* …） |
| `get_colors(mode)` | 按 `ft.ThemeMode` 返回对应 `Colors` |
| `_current_colors()` | 渲染期同步取色（与 `page.theme_mode` 一致） |
| `heading_colors` | H1–H6 六级标题色（红橙绿青蓝紫） |
| `block_text_size` | 标题字号阶梯 30 → 24 → 20 → 18 → 16 → 16 |
| `block_weight` | 标题字重阶梯 W_800 → W_500 |
| `list_color_level` | 列表缩进 → 1..6 色阶（`indent // 2 + 1`） |
| `segment_style` | 行内段类型 → `TextStyle`，支持 `marks` 组合格式 |
| `only_border` | 单边 Border 工具（避免 `ft.border.all` 兼容性问题） |
| `card_shadow` / `Elevation` / `Radius` / `Spacing` | 阴影 / 圆角 / 间距常量 |

### 关键设计决策

- **Stack 双层架构**：底层 `RenderedLine` 渲染 + 顶层透明 `cursor_text_field` 输入，光标与渲染层文字像素级对齐；替代段级编辑态的 `[前段 Text] + [激活段 TextField] + [后段 Text]` 拼接布局
- **光标用 `ref` 而非 `state`**：`cursor_ref` 在 `on_selection_change` 中直接修改 `base` / `extent`，避免输入时触发重渲染导致光标跳动；`cursor_off` state 仅在 `_end_input_session` 同步
- **`nav_seq` 触发重建**：仅撤销/重做等强制重建场景递增，作为 `cursor_text_field` 的 `key` 一部分；同行输入 `nav_seq` 不变 → `key` 不变 → 不重建 → IME 组合态保持
- **不设 `value` 属性**：透明 TextField 不设 `value`，避免 Flet 重渲染同步 value 打断 IME 组合态；由 `use_effect([clear_value_seq])` 在重渲染后异步清空 Flutter 端内部 value
- **`StrutStyle` 强制行高**：渲染层 Text 与 cursor TextField 共用同一 `StrutStyle` 实例（`force_strut_height=True`），保证光标 baseline 与渲染层文字 baseline 像素级对齐
- **HarfBuzz 整形测量**：替代 Pillow `getlength`（截断字形 advance，数字每字偏差 0.2px 累积导致光标重叠）；HarfBuzz 与 Skia 同引擎，光标像素级对齐渲染层 TextSpan
- **letter_spacing 补偿**：Flet 0.86 `Text` 默认 `letter_spacing=0.25`（非 Flutter 标准 0.0），测量端按 0.25/字形补偿，否则光标偏移随字符数线性累积
- **CJK 字体回退**：主字体不含 CJK 字形时按 CJK 边界切分，CJK 片段改用主中文字体测量，贴合 Skia 渲染回退行为
- **行级撤销快照**：`LineEditSnapshot` 仅存单行 raw + 光标位置（内存 O(1)/操作），替代全文档序列化；行结构变化仍走 `EditorSnapshot` 全文快照
- **URL 智能折叠**：`split_seg_for_display(seg, cursor_local)` 根据 `cursor_local` 控制 LINK/IMAGE 的 URL 子段可见性；`cursor_local=None` 返回非空供 `pixel_layout` 偏移测量，渲染层对 marker 零宽度处理
- **原子化重解析**：高频编辑路径用 `reparse_line_atomic`（仅触发 1 次 observable 通知，替代 `reparse_line` 的 2-7 次）
- **`ft.memo` 行级缓存**：`LineView` 用 `@ft.memo` 装饰，非激活行的 prop 集合稳定（`line` / `line_idx` / `content_width` / `line_height` + 版本号 prop + 回调），cursor 移动时仅旧激活行 + 新激活行 prop 变化，其余 N-2 行直接复用缓存
- **块级前缀也是段**：`#`、`-`、`>` 统一抽象为 `Segment`；标题在阅读态隐藏前缀、编辑态整行原文
- **独立岛屿架构**：代码块（`views/code_block.py`，Flet 原生双态）与表格（cs-ui `DataTable` 滚动模式）作为自管理独立岛屿，不走 active/draft 系统；内部自管编辑状态，通过 `on_change_*` 原地更新行模型避免频繁重渲染致光标跳动，仅在行数变化时触发重渲染更新高度
- **代码块 / 表格聚焦守卫**：`code_focus_ref` / `table_focus_ref` 跟踪聚焦状态，`KeyDispatcher` 据此跳过全局导航 / 剪贴板键，交由原生 TextField 处理 Tab / Enter / Backspace / 方向键 / 复制
- **表格五条几何 / 交互不变量**（`views/table_view.py` 模块 docstring，逐条由 `tests/test_table_view_native.py` 钉死）：① **三态文字同 x** —— 表头 / 数据格 / 编辑框的字形左缘落在同一条竖线（表头**不放常驻装饰控件**；编辑框 `filled=False` + 底面单独着色，"padding 同值"才真的同 x）；② **编辑态铺满整格** —— 底面 `Container(alignment=...)` 吃满单元格，输入框自身不上色，避免"格中格"；③ **网格行高恒定** —— 单元格单行 + 省略号，完整内容走 tooltip（行高随内容浮动会让进出编辑产生高度跳动，也让 `views/editor/_scroll.py` 按行数估的滚动范围失准）；④ **工具栏行高锁 `_TB_H`** —— 行高由最高子项决定，故内部不得出现 Material 固有尺寸控件，统一用固定高度 `Container(ink=True)` 与自绘触发器；⑤ **操作目标显式** —— 行/列级操作在没有活动单元格时置灰
- **`ft.DataRow.color` 是 `ControlStateValue` 且优先于表级 `data_row_color`**：只要它恒为非 `None`，表级的 `HOVERED` / `PRESSED` 就会被整个遮住（悬停高亮沦为死配置）。表格的行底三种语义（斑马 / 悬停 / 当前行）**只写在 `DataRow.color` 的状态映射里**，表级 `data_row_color` 刻意不设，单一来源
- **结构操作重建新 Line 对象**：表格 `add_col` / `delete_col` / `set_align` / `delete_table` 等原地修改 `lines[i].raw` 时，必须创建新 `Line` 对象替换，否则 `document.lines = lines` 浅拷贝元素引用不变，observable 判定未变化不触发重渲染
- **渲染态选区包裹行内格式**：渲染态选中文字产生 `outward_sel` 而非 `active`，`toggle_inline` / `toggle_link` 在 `cursor_li is None` 时检查 `outward_sel_ref`，同段选区在 raw 两侧插入包裹标记并 `reparse_line`；跨段选区静默跳过
- **段内剪切同步执行**：`handle_segment_cut_sync` 同步捕获选区 + 剪切 + 提交（不通过 `page.run_task`），在原生 TextField 剪切前完成；原生剪切产生的 `on_change` 因值相等被去重跳过，避免双份剪切竞态
- **`EditorActions` 替代 `nav_ref` 字典**：旧 `nav_ref.current = {20+ 字符串 key}` 字典改为 `EditorActions` dataclass，必填字段构造时校验，避免 `nav.get("xxx")` 静默失败
- **`dispatcher_ref` 防过期**：`ft.use_effect(_bind_keyboard, [])` 空依赖会捕获首次渲染的 dispatcher；用 `dispatcher_ref.current = dispatcher` 每次渲染同步，`_handler` 通过 ref 读取最新实例，改快捷键后即时生效
- **主题同步渲染**：`App` 在渲染期间同步写入 `page.theme_mode`，保证子组件 `_current_colors()` 取色与切换一致
- **侧边栏开合动画**：`Container` 包裹 `Sidebar`，宽度 200ms `EASE_OUT` 动画 + `HARD_EDGE` 裁剪防溢出
- **跳转高亮脉冲**：`flash_li` state + `is_flash` prop 传入 `LineView._wrap_block`，淡蓝底 18% 不透明度 + 300ms `animate` 淡入淡出，1.2s 后自动清回 -1
- **两步精准滚动**：大纲点击跳转先估算偏移触发目标行构建，再用 `on_size_change` 实测高度修正，首次点击即滚动到视口顶部
- **软换行共用断行算法**：渲染层（`_maybe_stack_multi`）与光标层（`_cursor_overlay`）共用 `_line_visual_layout`，换行点天然一致；光标 Y 按视觉行序号 × 行高定位，避免渲染与光标错位
- **raw-flat 映射**：`_build_raw_to_flat_map` 建立原始 Markdown 偏移 ↔ 渲染文本位置映射，支持跨视觉行 span 切片；前缀段末偏移特殊处理（映射到 `flat_pos + display_len` 而非 `flat_pos`）
- **视口宽度去重**：`viewport_w_ref` 缓存上次宽度，`on_size_change` 仅在 >1px 变化时 `set_viewport_w`，避免微小抖动触发频繁重排
- **拆分编辑器左右独立标签组**：`tab.group`（0=左 / 1=右）+ 每组独立的 `active_index_left/right` / `session_left/right`，标签行与编辑区同步分栏；不变式 `active_index == 焦点侧组激活索引` 由 `activate_index` 统一维护；编辑器 key 用组会话（左视口与单编辑器模式同 key）→ 切换拆分不重置左视口、仅本组激活变化只重建本组编辑器
- **同文件多副本共享 document**：拆分开启 / 跨组打开同文件时副本直接引用同一 `document` 对象（非 re-parse 复制），`@ft.observable` 自动传播实现实时同步；光标 / 滚动 / 撤销历史是编辑器内部状态天然独立。配套元数据同步：脏状态按 document 身份联动、保存后副本同步清脏 + mtime、外部重载统一替换所有副本、自动保存 / 定时备份按 document 身份去重（同内容不双写盘）
- **拆分焦点跟踪**：`active_pane` state + `active_pane_ref` 镜像（防同值重渲染），`KeyDispatcher.actions_ref` 与状态栏光标位置均按焦点组选择 `nav_ref` / `nav_ref_split`；右组编辑器 `keyboard_autofocus=False` 避免挂载时抢走左组焦点
- **控制器闭包构造期捕获原始 setter**：ctx 装配槽与 state setter 同名（如 `ctx.set_active_pane` 先以原始 setter 构造、后被控制器返回值覆盖），控制器闭包运行时读 `ctx.set_active_pane` 会递归调用自身（`RecursionError`）——所有控制器统一在 `build_*(ctx)` 构造期捕获原始 state setter 再使用
- **行内格式 Toggle**：`apply_inline_format` 检测选区是否已被对应语法包裹，已包裹则取消（移除两侧标记）、未包裹则包裹，包裹后通过 `outward_sel` 保持选区；浏览态（`cursor_li is None`）优先处理 `outward_sel`，无需先进入编辑态
- **链接常规文本编辑**：链接编辑不再走专用字段跳转状态机，视为常规文本编辑，依赖渲染层 `split_seg_for_display` 按光标位置自动显示 / 折叠 URL；避免 `set_nav_seq+1` 重建 TextField 导致快速输入丢失
- **对比标签融入 tabs 系统**：文件对比以 `type: "diff"` 标签管理，复用 tabs 的切换 / 关闭 / 脏状态确认流程，避免独立 overlay 视图的焦点 / 状态管理复杂度；`_tab_is_dirty` / `_tab_paths` 辅助函数统一 editor 与 diff 标签的脏状态判断和路径匹配，使关闭确认 / 自动保存 / 文件重命名同步等流程无需分支特判
- **diff 实时重算**：对比标签每次渲染由 `serialize(left_doc)` / `serialize(right_doc)` 重算 `compute_diff_for_editors`，Document 为 `@ft.observable`，任一侧编辑自动触发 App 重渲染，diff 标记 / 间隙即时更新——无需手动刷新或 diff 阈值节流
- **diff 同步滚动防循环**：`diff_syncing_ref` + `diff_sync_direction_ref` 双标记区分主动 / 被动侧；syncing 期间仅主动侧 on_scroll 累积 `pending` 追赶（连续滚轮滚动不丢帧），被动侧忽略（避免短文档侧 clamp 后反向拉回长文档侧）；`_after_diff_sync` 异步等待 60ms 清除标记后追赶 pending，保证 duration=0 的 scroll_to 完成一帧往返
- **diff 焦点统一路由**：`_get_active_nav()` 按优先级 diff > split > 单编辑器返回当前焦点视口的 `nav_ref`，键盘事件 / TOC 跳转 / 状态栏光标位置均经此路由，避免散落分支判断；侧边栏大纲 / 搜索也跟随 `diff_active_pane` 选择对应侧文档
- **图片交互复用激活行机制**：左键点击图片触发 `on_tap(line_idx, seg_raw_off)` 定位光标到图片段，该行变激活态后 `cursor_overlay` 非 None 自动跳过图片渲染分支，回退到普通文本渲染显示 `![alt](url)` 源码 + 光标——无需新增编辑路径；右键菜单通过 `ft.ContextMenu(secondary_items)` 挂载于每个 `ft.Image`，操作经 `on_image_action(action, li, seg_idx, url, alt)` 统一分发到 `build_image` 工厂，async 剪贴板 / 文件 IO 用 `page.run_task(coro_fn, *args)` 调度（run_task 期望协程函数 + 参数，非协程对象）；多图片行场景下菜单回调的 `url` / `alt` / `seg_idx` 全部通过默认参数绑定，避免闭包捕获循环变量末值
- **图片源统一获取**：`_fetch_image_bytes` 统一处理本地路径 / http(s) URL / data URI 三类源，拷贝图片（`Clipboard.set_image`）与另存为（`FilePicker.save_file`）共用；删除图片段从行 raw 移除对应段 raw 后走 `reparse_line_atomic` 原子重解析，与 `cut_current_line` 一致走 `push_history` + `mark_dirty` + 光标复位路径

## 许可证

MIT
