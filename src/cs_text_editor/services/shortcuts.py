"""快捷键管理：动作注册、键位匹配、冲突检测。

从 main.py 抽出，消除 main.py 中 ~200 行快捷键相关代码。原 _ACTION_REGISTRY、
_DEFAULT_SETTINGS["shortcuts"]、_normalize_shortcut、_shortcut_conflicts、
_conflict_map、_conflict_summary、_first_conflict_target、get_shortcuts、
update_shortcut、_reset_action 等函数全部封装为 ShortcutManager 类方法。

main.py 仅持有 ShortcutManager 实例，设置面板（SettingsDialog）与 KeyDispatcher
通过实例方法访问。
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# 浏览态 / 编辑态两层快捷键默认值（原 main.py _DEFAULT_SETTINGS["shortcuts"]）
DEFAULT_SHORTCUTS: dict[str, dict[str, str]] = {
    "browse": {
        "save": "ctrl+s",
        "save_as": "ctrl+shift+s",
        "open": "ctrl+o",
        "open_folder": "ctrl+shift+o",
        "new": "ctrl+n",
        "undo": "ctrl+z",
        "redo": "ctrl+y",
        "redo_alt": "ctrl+shift+z",
        "toggle_sidebar": "ctrl+shift+b",
        "toggle_theme": "alt+t",
        "toggle_raw": "ctrl+/",
        "open_settings": "ctrl+comma",
        "focus_mode": "ctrl+shift+k",
        "close_tab": "ctrl+w",
        "reopen_closed_tab": "ctrl+shift+t",
        "next_tab": "ctrl+tab",
        "prev_tab": "ctrl+shift+tab",
        "toggle_word_wrap": "alt+z",
        "toggle_split_editor": "ctrl+\\",
        "copy": "ctrl+c",
        "cut": "ctrl+x",
        "paste": "ctrl+v",
        "paste_plain": "ctrl+shift+v",
        "select_all": "ctrl+a",
        "format_math_block": "ctrl+shift+m",
        "format_table": "ctrl+t",
        "format_list": "ctrl+l",
        "format_quote": "ctrl+q",
        "format_code_block": "ctrl+r",
        "format_hr": "ctrl+shift+u",
        "toggle_task": "alt+c",
        "format_task": "ctrl+shift+l",
        "global_find": "ctrl+shift+f",
        "focus_search": "ctrl+f",
        "doc_replace": "ctrl+h",
        "toggle_replace_bar": "ctrl+shift+h",
        "replace_current": "alt+enter",
        "replace_all": "ctrl+alt+enter",
        "insert_date": "ctrl+;",
        "insert_datetime": "ctrl+shift+;",
        "format_markdown": "shift+alt+f",
        "zoom_in": "ctrl+shift+=",
        "zoom_out": "ctrl+shift+-",
        "zoom_reset": "ctrl+shift+0",
        # 源代码管理面板（VSCode workbench.view.scm 的默认键位；两层均生效）
        "git_panel": "ctrl+shift+g",
        "rename": "f2",
    },
    "edit": {
        "save": "ctrl+s",
        "save_as": "ctrl+shift+s",
        "undo": "ctrl+z",
        "redo": "ctrl+y",
        "redo_alt": "ctrl+shift+z",
        "toggle_raw": "ctrl+/",
        "toggle_sidebar": "ctrl+shift+b",
        "focus_mode": "ctrl+shift+k",
        "toggle_word_wrap": "alt+z",
        "toggle_split_editor": "ctrl+\\",
        "format_bold": "ctrl+b",
        "format_italic": "ctrl+i",
        "format_highlight": "ctrl+alt+h",
        "format_strike": "ctrl+d",
        "format_code": "ctrl+`",
        "format_link": "ctrl+k",
        "format_inline_math": "ctrl+m",
        "format_align_left": "ctrl+alt+l",
        "format_align_right": "ctrl+alt+r",
        "format_align_justify": "ctrl+alt+j",
        "format_align_center": "ctrl+alt+e",
        "format_math_block": "ctrl+shift+m",
        "format_table": "ctrl+t",
        "format_list": "ctrl+l",
        "format_quote": "ctrl+q",
        "format_code_block": "ctrl+r",
        "format_hr": "ctrl+shift+u",
        "copy": "ctrl+c",
        "cut": "ctrl+x",
        "paste": "ctrl+v",
        "paste_plain": "ctrl+shift+v",
        "select_all": "ctrl+a",
        "toggle_task": "alt+c",
        "format_task": "ctrl+shift+l",
        "global_find": "ctrl+shift+f",
        "focus_search": "ctrl+f",
        "doc_replace": "ctrl+h",
        "toggle_replace_bar": "ctrl+shift+h",
        "replace_current": "alt+enter",
        "replace_all": "ctrl+alt+enter",
        "insert_date": "ctrl+;",
        "insert_datetime": "ctrl+shift+;",
        "format_markdown": "shift+alt+f",
        "zoom_in": "ctrl+shift+=",
        "zoom_out": "ctrl+shift+-",
        "zoom_reset": "ctrl+shift+0",
        "git_panel": "ctrl+shift+g",
        "rename": "f2",
    },
}


@dataclass(frozen=True, slots=True)
class ActionDef:
    """单个动作的元信息（原 _ACTION_REGISTRY 列表元素）。"""

    id: str
    label: str
    scope: str  # "both" | "browse" | "edit"
    category: str
    description: str
    default: dict[str, str]  # {layer: combo}


# 动作注册表（原 main.py _ACTION_REGISTRY）
#
# **不变量：注册表里的每个动作都必须有真实的分发路径**（见
# tests/test_shortcut_reachability.py）。注册表是「设置 → 快捷键」面板的数据源，
# 面板会为每一项渲染可编辑的键位框；一旦注册了不存在的动作，用户会看到
# 「Ctrl+U 下划线」这类键位并可自定义，按下去却什么都不会发生——静默失效。
# 因此历史上那些「有键位、无实现、无分发」的幽灵条目（删除行 / 复制为富文本 /
# 下划线 / 插入图片 / 清除格式，以及无默认键的标题级别条目）已全部移除；
# 需要它们时先补实现与分发，再加回注册表。
ACTION_REGISTRY: list[ActionDef] = [
    ActionDef("save", "保存", "both", "文件", "保存当前文档到磁盘。",
              {"browse": "ctrl+s", "edit": "ctrl+s"}),
    ActionDef("save_as", "另存为", "both", "文件", "另存为新文件（Ctrl+Shift+S），保存后切换到新路径。",
              {"browse": "ctrl+shift+s", "edit": "ctrl+shift+s"}),
    ActionDef("open", "打开", "browse", "文件", "打开 Markdown 文件。",
              {"browse": "ctrl+o"}),
    ActionDef("open_folder", "打开文件夹", "browse", "文件", "打开文件夹作为工作区，锚定侧边栏文件树根目录。",
              {"browse": "ctrl+shift+o"}),
    ActionDef("new", "新建", "browse", "文件", "创建空白文档。",
              {"browse": "ctrl+n"}),
    ActionDef("undo", "撤销", "both", "编辑", "回退上一笔编辑。",
              {"browse": "ctrl+z", "edit": "ctrl+z"}),
    ActionDef("redo", "重做", "both", "编辑", "恢复最近撤销的编辑。",
              {"browse": "ctrl+y", "edit": "ctrl+y"}),
    ActionDef("redo_alt", "重做（备用）", "both", "编辑", "兼容 VS Code 风格的重做键位。",
              {"browse": "ctrl+shift+z", "edit": "ctrl+shift+z"}),
    ActionDef("toggle_sidebar", "切换侧边栏", "both", "视图", "显示或隐藏侧边栏。",
              {"browse": "ctrl+shift+b", "edit": "ctrl+shift+b"}),
    ActionDef("toggle_theme", "切换主题", "browse", "视图", "在亮色与暗色主题间切换。",
              {"browse": "alt+t"}),
    ActionDef("toggle_raw", "原文模式", "both", "写作", "在可视化编辑与原始 Markdown 间切换。",
              {"browse": "ctrl+/", "edit": "ctrl+/"}),
    ActionDef("open_settings", "打开设置", "browse", "设置", "进入设置中心。",
              {"browse": "ctrl+comma"}),
    ActionDef("focus_mode", "聚焦模式", "both", "视图", "切换窗口全屏聚焦写作。",
              {"browse": "ctrl+shift+k", "edit": "ctrl+shift+k"}),
    ActionDef("toggle_word_wrap", "自动换行", "both", "视图",
              "切换文档长行是否自动换行（VSCode 风格 Alt+Z）。",
              {"browse": "alt+z", "edit": "alt+z"}),
    ActionDef("toggle_split_editor", "拆分编辑器", "both", "视图", "向右拆分编辑器，多视口查看同一文档（VSCode 风格 Ctrl+\\）。",
              {"browse": "ctrl+\\", "edit": "ctrl+\\"}),
    ActionDef("close_tab", "关闭标签", "browse", "视图", "关闭当前标签（全局生效，脏标签走确认）。",
              {"browse": "ctrl+w"}),
    ActionDef("reopen_closed_tab", "重新打开关闭的标签页", "browse", "文件",
              "按关闭顺序恢复最近关闭的标签（Ctrl+Shift+T，可连续按多次）。",
              {"browse": "ctrl+shift+t"}),
    ActionDef("next_tab", "下一个标签", "browse", "视图", "切换到右侧标签（循环）。",
              {"browse": "ctrl+tab"}),
    ActionDef("prev_tab", "上一个标签", "browse", "视图", "切换到左侧标签（循环）。",
              {"browse": "ctrl+shift+tab"}),
    ActionDef("format_list", "无序列表", "both", "格式", "将当前行切换为无序列表。",
              {"browse": "ctrl+l", "edit": "ctrl+l"}),
    ActionDef("format_task", "任务列表", "both", "格式", "将当前行切换为任务列表项（- [ ]）。",
              {"browse": "ctrl+shift+l", "edit": "ctrl+shift+l"}),
    ActionDef("toggle_task", "切换任务状态", "both", "编辑", "勾选/取消勾选当前任务列表项。",
              {"browse": "alt+c", "edit": "alt+c"}),
    ActionDef("format_quote", "引用", "both", "格式", "将当前行切换为引用块（> content）。",
              {"browse": "ctrl+q", "edit": "ctrl+q"}),
    ActionDef("format_code_block", "代码块", "both", "格式",
              "将当前行切换为代码块（默认语法 Python）。",
              {"browse": "ctrl+r", "edit": "ctrl+r"}),
    ActionDef("format_math_block", "公式块", "both", "格式", "将当前行切换为块级公式（$$...$$），并进入编辑态。",
              {"browse": "ctrl+shift+m", "edit": "ctrl+shift+m"}),
    ActionDef("format_hr", "分隔线", "both", "格式", "将当前行切换为分隔线。",
              {"browse": "ctrl+shift+u", "edit": "ctrl+shift+u"}),
    ActionDef("format_table", "表格", "both", "格式",
              "将当前行切换为 2×2 表格（1 表头 + 1 数据行），并进入表格编辑态。",
              {"browse": "ctrl+t", "edit": "ctrl+t"}),
    ActionDef("format_bold", "加粗", "edit", "行内格式", "选中文本包裹 **，无选中插入空标记。", {"edit": "ctrl+b"}),
    ActionDef("format_italic", "斜体", "edit", "行内格式", "选中文本包裹 *，无选中插入空标记。", {"edit": "ctrl+i"}),
    ActionDef("format_highlight", "高亮", "edit", "行内格式", "选中文本包裹 ==，无选中插入空标记（Ctrl+Alt+H）。", {"edit": "ctrl+alt+h"}),
    ActionDef("format_code", "行内代码", "edit", "行内格式", "选中文本包裹 `，无选中插入空标记。", {"edit": "ctrl+`"}),
    ActionDef("format_link", "链接", "edit", "行内格式", "选中文本包裹为 [text](url)，无选中插入空链接。", {"edit": "ctrl+k"}),
    ActionDef("format_inline_math", "行内公式", "edit", "行内格式", "选中文本包裹 $，无选中插入空标记。", {"edit": "ctrl+m"}),
    ActionDef("format_strike", "删除线", "edit", "行内格式", "选中文本包裹 ~~，无选中插入空标记。", {"edit": "ctrl+d"}),
    ActionDef("format_align_left", "左对齐", "edit", "行内格式",
              "把当前行（或选区所在行）包进 <div align=\"left\"> 块级对齐容器。",
              {"edit": "ctrl+alt+l"}),
    ActionDef("format_align_right", "右对齐", "edit", "行内格式",
              "把当前行（或选区所在行）包进 <div align=\"right\"> 块级对齐容器。",
              {"edit": "ctrl+alt+r"}),
    ActionDef("format_align_justify", "两端对齐", "edit", "行内格式",
              "把当前行（或选区所在行）包进 <div align=\"justify\"> 块级对齐容器。",
              {"edit": "ctrl+alt+j"}),
    ActionDef("format_align_center", "居中对齐", "edit", "行内格式",
              "把当前行（或选区所在行）包进 <div align=\"center\"> 块级对齐容器。",
              {"edit": "ctrl+alt+e"}),
    ActionDef("copy", "复制", "both", "编辑", "复制选区文本到剪贴板。",
              {"browse": "ctrl+c", "edit": "ctrl+c"}),
    ActionDef("cut", "剪切", "both", "编辑", "复制选区文本到剪贴板并删除选中内容。",
              {"browse": "ctrl+x", "edit": "ctrl+x"}),
    ActionDef("paste", "粘贴", "both", "编辑", "在光标处插入剪贴板内容，多行自动拆分。",
              {"browse": "ctrl+v", "edit": "ctrl+v"}),
    ActionDef("select_all", "全选", "both", "编辑", "选中整个文档内容。",
              {"browse": "ctrl+a", "edit": "ctrl+a"}),
    ActionDef("focus_search", "文档内查找", "both", "视图",
              "在当前文档内打开搜索浮层并聚焦搜索框（Ctrl+F）。",
              {"browse": "ctrl+f", "edit": "ctrl+f"}),
    ActionDef("doc_replace", "文档内替换", "both", "视图",
              "在当前文档的搜索浮层中展开替换栏并聚焦输入框（Ctrl+H）。",
              {"browse": "ctrl+h", "edit": "ctrl+h"}),
    ActionDef("toggle_replace_bar", "切换全局替换栏", "both", "视图",
              "展开/收起侧边栏全局搜索的替换栏（Ctrl+Shift+H），自动切到搜索面板。",
              {"browse": "ctrl+shift+h", "edit": "ctrl+shift+h"}),
    ActionDef("replace_current", "替换当前匹配", "both", "编辑",
              "替换当前匹配项并跳到下一个匹配。",
              {"browse": "alt+enter", "edit": "alt+enter"}),
    ActionDef("replace_all", "全部替换", "both", "编辑",
              "替换当前文档/工作区内所有匹配项。",
              {"browse": "ctrl+alt+enter", "edit": "ctrl+alt+enter"}),
    ActionDef("insert_date", "插入日期", "both", "插入",
              "在光标处插入当前日期（YYYY-MM-DD），浏览态在当前行末尾插入。",
              {"browse": "ctrl+;", "edit": "ctrl+;"}),
    ActionDef("insert_datetime", "插入日期时间", "both", "插入",
              "在光标处插入当前日期时间（YYYY-MM-DD HH:mm:ss），浏览态在当前行末尾插入。",
              {"browse": "ctrl+shift+;", "edit": "ctrl+shift+;"}),
    ActionDef("format_markdown", "格式化文档", "both", "编辑",
              "按规范格式化整篇 Markdown：行尾空格/末尾换行、行内代码、任务列表、引用、中英文混排空格。",
              {"browse": "shift+alt+f", "edit": "shift+alt+f"}),
    # MarkText 风格扩展快捷键
    ActionDef("paste_plain", "纯文本粘贴", "both", "编辑",
              "粘贴剪贴板内容并剥离 Markdown 语法（Ctrl+Shift+V）。",
              {"browse": "ctrl+shift+v", "edit": "ctrl+shift+v"}),
    ActionDef("global_find", "全局查找", "both", "视图", "在侧边栏搜索面板中跨文件查找。",
              {"browse": "ctrl+shift+f", "edit": "ctrl+shift+f"}),
    ActionDef("zoom_in", "放大", "both", "视图", "放大界面（Ctrl+Shift+=），每次 +10%。",
              {"browse": "ctrl+shift+=", "edit": "ctrl+shift+="}),
    ActionDef("zoom_out", "缩小", "both", "视图", "缩小界面（Ctrl+Shift+-），每次 -10%。",
              {"browse": "ctrl+shift+-", "edit": "ctrl+shift+-"}),
    ActionDef("zoom_reset", "实际大小", "both", "视图", "重置缩放为 100%（Ctrl+Shift+0）。",
              {"browse": "ctrl+shift+0", "edit": "ctrl+shift+0"}),
    # ---- Git（源代码管理）----
    # VSCode 兼容：Ctrl+Shift+G 打开源代码管理视图（workbench.view.scm）。
    ActionDef("git_panel", "源代码管理面板", "both", "Git",
              "展开侧边栏并打开源代码管理面板（VSCode 的 Ctrl+Shift+G）。",
              {"browse": "ctrl+shift+g", "edit": "ctrl+shift+g"}),
    # 提交两个动作**不设默认键位**：VSCode 的 Ctrl+Enter 只在源代码管理的提交
    # 输入框内生效（编辑器里不再绑这一组合键）。默认键由 KeyDispatcher 在
    # 「提交框焦点域」内解析（见 views/key_bindings.py），这里留空是为了不把
    # Ctrl+Enter 变成窗口级全局键（会从搜索框/设置等其它焦点域抢走）；用户在
    # 设置面板自定义的键位会覆盖该默认值。
    ActionDef("git_commit", "提交（暂存区）", "both", "Git",
              "提交已暂存的更改（提交框内默认 Ctrl+Enter，VSCode 同款）。",
              {}),
    ActionDef("git_commit_all", "提交所有更改", "both", "Git",
              "提交所有更改，含未暂存（提交框内默认 Ctrl+Shift+Enter）。",
              {}),
    # 文件树行（焦点在文件 / 文件夹上）原位重命名（VSCode 风格 F2）：
    # 不弹对话框，直接在原行把名称改成全选输入框。
    ActionDef("rename", "重命名", "both", "文件",
              "重命名当前编辑的文件，或侧边栏中聚焦的文件/文件夹（F2，原位编辑并全选原名）。",
              {"browse": "f2", "edit": "f2"}),
]

_LAYERS = ("browse", "edit")

# 行内格式动作 id 列表（与 ACTION_REGISTRY 中 format_* 对应）。
# 用于动态构建 combo→fmt_name 映射，替代 key_bindings.py 的硬编码 _INLINE_COMBO_MAP。
# fmt_name = action_id[len("format_"):]，与 EditorActions.apply_inline_format 入参一致。
_INLINE_FORMAT_ACTIONS: tuple[str, ...] = (
    "format_bold",
    "format_italic",
    "format_highlight",
    "format_strike",
    "format_code",
    "format_link",
    "format_inline_math",
    "format_align_left",
    "format_align_right",
    "format_align_justify",
    "format_align_center",
)


# 键别名词典：把用户/系统多种写法归一化为 _combo 输出的规范形式。
# - escape ↔ esc：_combo 把 KeyboardEvent.key="escape" 映射为 "esc"。
#   Escape 仍用于多光标清空 / 取消捕获 / 清除外向选区（不参与 toggle_sidebar）。
# - comma ↔ ,：open_settings 默认 "ctrl+comma"，_combo 把 "," 保持为 ","，
#   归一化后 "ctrl+comma" 与 "ctrl+," 等价。
# - period ↔ .：toggle_theme 默认 "ctrl+."，_combo 把 "period" 映射为 "."，
#   归一化后 "ctrl+period" 与 "ctrl+." 等价。
# - : ↔ ;：Shift+; 在 US 键盘产生 ":"，Ctrl+Shift+; 的 _combo 输出为 "ctrl+shift+:"，
#   归一化后与 "ctrl+shift+;" 等价，保证 insert_datetime 快捷键匹配。
# - + ↔ =：Shift+= 在 US 键盘产生 "+"，_combo 中映射 "+" → "="（不用 _KEY_ALIASES，
#   因 "+" 是组合键分隔符，normalize 的 split("+") 会破坏含 "+" 的组合键）。
_KEY_ALIASES: dict[str, str] = {"escape": "esc", "comma": ",", "period": ".", ":": ";"}


def normalize(combo: str) -> str:
    """规范化快捷键字符串：去空格、小写、按 '+' 拆分后逐段应用键别名。

    例：ctrl+comma → ctrl+,；escape → esc；Ctrl+Shift+Z → ctrl+shift+z。
    使 _combo（KeyboardEvent 规范化）输出与 settings 中的多种写法可比较，
    matches 据此实现对称匹配。
    """
    combo = (combo or "").strip().lower().replace(" ", "")
    if not combo:
        return ""
    parts = [_KEY_ALIASES.get(p, p) for p in combo.split("+")]
    return "+".join(parts)


def matches(combo: str, target: str) -> bool:
    """判断 combo 是否匹配 target（双侧规范化后比较，对称且兼容别名写法）。"""
    return normalize(combo) == normalize(target)


class ShortcutManager:
    """快捷键管理器：读取/更新/重置/冲突检测。

    main.py 持有实例，SettingsDialog 通过实例方法渲染动作行，KeyDispatcher
    通过 get(layer) 读取当前键位。
    """

    def __init__(self, settings: dict[str, Any], update_setting: Callable[[str, object], None]):
        self._settings = settings
        self._update_setting = update_setting
        self._inline_cache_key: tuple[str, ...] | None = None
        self._inline_cache_val: dict[str, str] = {}

    # ---- 读取 ----
    def raw_layer(self, layer: str) -> dict[str, str]:
        """内部只读视图：直接返回该层配置字典（**不拷贝**）。

        KeyDispatcher 每个按键都会读当前层键位与全局目标；若走 ``get()`` 每次
        复制 50 项 dict，每秒几十次按键会平白增加分配/GC 噪声。调用方只读，
        不得修改返回值（外部需要修改请走 ``get()`` 的副本或 update/reset）。
        """
        shortcuts = self._settings.get("shortcuts", DEFAULT_SHORTCUTS)
        if not isinstance(shortcuts, dict):
            shortcuts = DEFAULT_SHORTCUTS
        layer_map = shortcuts.get(layer, {})
        return layer_map if isinstance(layer_map, dict) else {}

    def get(self, layer: str) -> dict[str, str]:
        """返回某层的 {action_id: combo} 字典（副本，外部修改不影响内部）。"""
        return dict(self.raw_layer(layer))

    def shortcut(self, layer: str, action_id: str) -> str:
        """读取单个动作的当前键位（不复制整层 dict）。"""
        return self.raw_layer(layer).get(action_id, "")

    def action_def(self, action_id: str) -> ActionDef | None:
        for a in ACTION_REGISTRY:
            if a.id == action_id:
                return a
        return None

    def layers(self) -> tuple[str, ...]:
        return _LAYERS

    def actions_for_layer(self, layer: str) -> list[ActionDef]:
        return [a for a in ACTION_REGISTRY if a.scope in ("both", layer)]

    def inline_format_combos(self) -> dict[str, str]:
        """返回 {normalize(combo): fmt_name}，从 edit 层配置动态构建。

        替代 key_bindings.py 中硬编码的 _INLINE_COMBO_MAP：用户在设置页修改
        format_bold 等键位后，此处读取最新配置，行内格式快捷键随之生效。
        fmt_name = action_id[len("format_"):]（如 "format_bold" → "bold"），
        与 EditorActions.apply_inline_format 入参一致。未绑定的动作不包含在结果中。

        缓存：KeyDispatcher 每个按键都会查一次；按 7 个行内动作的键位元组做
        指纹缓存（不拷贝整层 dict），按键热路径零分配。设置变更后指纹变化即重建。
        """
        edit = self.raw_layer("edit")
        raw = tuple(edit.get(action_id, "") for action_id in _INLINE_FORMAT_ACTIONS)
        if raw == self._inline_cache_key:
            return self._inline_cache_val
        result: dict[str, str] = {}
        for action_id, combo in zip(_INLINE_FORMAT_ACTIONS, raw, strict=True):
            if combo:
                result[normalize(combo)] = action_id[len("format_"):]
        self._inline_cache_key = raw
        self._inline_cache_val = result
        return result

    # ---- 修改 ----
    def update(self, layer: str, action: str, combo: str):
        shortcuts = dict(self._settings.get("shortcuts", DEFAULT_SHORTCUTS))
        layer_map = dict(shortcuts.get(layer, {}))
        layer_map[action] = combo
        shortcuts[layer] = layer_map
        self._update_setting("shortcuts", shortcuts)

    def reset(self, layer: str, action_id: str):
        action = self.action_def(action_id)
        if action is None:
            return
        shortcuts = dict(self._settings.get("shortcuts", DEFAULT_SHORTCUTS))
        layer_map = dict(shortcuts.get(layer, {}))
        layer_map[action_id] = action.default.get(layer, "")
        shortcuts[layer] = layer_map
        self._update_setting("shortcuts", shortcuts)

    def reset_all(self):
        """恢复全部快捷键到默认。"""
        self._update_setting("shortcuts", {k: dict(v) for k, v in DEFAULT_SHORTCUTS.items()})

    # ---- 冲突检测 ----
    def conflicts(self, layer: str) -> list[tuple[str, str, str]]:
        """返回 [(combo, action_a, action_b), ...]。"""
        items = list(self.get(layer).items())
        seen: dict[str, str] = {}
        conflicts: list[tuple[str, str, str]] = []
        for action, combo in items:
            norm = normalize(combo)
            if not norm:
                continue
            if norm in seen:
                conflicts.append((norm, seen[norm], action))
            else:
                seen[norm] = action
        return conflicts

    def conflict_map(self, layer: str) -> dict[str, list[str]]:
        cmap: dict[str, list[str]] = {}
        for combo, a, b in self.conflicts(layer):
            cmap.setdefault(combo, []).extend([a, b])
        return cmap

    def conflict_summary(self, layer: str) -> str | None:
        conflicts = self.conflicts(layer)
        if not conflicts:
            return None
        parts = [f"{combo}({a}/{b})" for combo, a, b in conflicts[:3]]
        extra = f" 等{len(conflicts) - 3}项" if len(conflicts) > 3 else ""
        return f"检测到冲突：{'、'.join(parts)}{extra}"

    def first_conflict_target(self) -> tuple[str | None, str | None]:
        """返回 (layer, action_id) 或 (None, None)，用于设置面板定位第一个冲突。"""
        for layer in self.layers():
            cmap = self.conflict_map(layer)
            if cmap:
                combo = next(iter(cmap))
                return layer, cmap[combo][0]
        return None, None
