"""应用设置：默认值、加载、保存、深合并。

依赖项：
- services.shortcuts.DEFAULT_SHORTCUTS：快捷键默认值（深合并保留用户自定义）
- 标准库 json/os

对外接口：
- DEFAULT_SETTINGS：dict，应用级默认设置
- SETTINGS_PATH：str，settings.json 绝对路径
- session_path() -> str：会话快照（session.json）绝对路径（与 settings.json 同目录）
- load_settings() -> dict：读取并深合并用户设置
- save_settings(settings: dict) -> None：持久化设置

设计要点：
- _load_settings 实现深合并 shortcuts：保留用户自定义键位的同时补齐新增默认项
  （避免老 settings.json 缺少 close_tab/next_tab 等新键时 KeyError）
- 所有 IO 异常静默吞掉，回退到默认值（设置文件非关键路径）
"""

import json
import logging
from pathlib import Path
from typing import Any

from cs_markdown_editor._paths import settings_path
from cs_markdown_editor.services.frontmatter import DEFAULT_PRESETS, normalize_presets
from cs_markdown_editor.services.shortcuts import DEFAULT_SHORTCUTS, normalize

# PEP 695 类型别名：应用设置字典
type Settings = dict[str, Any]

log = logging.getLogger(__name__)

SETTINGS_PATH: str = str(settings_path())

# 会话快照文件名（与 settings.json 同目录）：关闭程序时记录上次打开的标签、
# 拆分布局与滚动位置，下次启动恢复（设置项 restore_session 控制开关）。
SESSION_FILENAME: str = "session.json"


def session_path() -> str:
    """会话快照文件路径（动态由 SETTINGS_PATH 派生）。

    与 settings.json 放在同一目录：测试/沙箱只需把 SETTINGS_PATH 指到临时目录，
    会话文件就随之隔离，不会读写项目根的真实会话。
    """
    return str(Path(SETTINGS_PATH).with_name(SESSION_FILENAME))

# 新建代码块（工具栏 / Ctrl+R / 正文里 ```+回车）的默认语法标识（Markdown 围栏语言）。
# 与 utils/text_formats.LANG_BY_EXT 及 cs-ui 内置语言选择器使用同一套语言键。
DEFAULT_CODE_BLOCK_LANG: str = "python"

#: 快捷键配置结构版本（落盘于 settings.json 的 ``shortcuts_schema``）。
#: v1（无此键）：编辑态「原文模式」旧默认 Ctrl+Enter；v2：两层统一 Ctrl+/。
SHORTCUTS_SCHEMA_VERSION: int = 2
#: v1 时编辑态「原文模式」的旧默认键位（v2 已移除）。
_LEGACY_EDIT_TOGGLE_RAW: str = "ctrl+enter"

DEFAULT_SETTINGS: Settings = {
    "content_max_width": 1080,
    "content_padding": 36,
    "content_padding_top": 24,
    "show_footer": True,
    "body_font_size": 16,
    "zoom": 100,  # 界面缩放百分比（Typora 式：Ctrl+Shift+= 放大 / Ctrl+Shift+- 缩小 / Ctrl+Shift+0 重置）
    "line_height": 1.6,
    # 字体不设项：正文/等宽字体由 cs-ui 统一提供（ui.core.fonts），应用只跟着走。
    "auto_save": True,
    "remember_focus_mode": False,
    "show_toolbar": True,
    "word_wrap": True,
    "show_line_numbers": False,
    "code_theme_dark": "ATOM_ONE_DARK",
    "code_theme_light": "GITHUB",
    "export_format": "html",
    "sidebar_open": False,
    "sidebar_panel": "files",
    "sidebar_width": 256,
    "outline_open": True,
    "recent_files": [],
    # 内置示例文档是否已展示过：False = 首次启动（展示 SAMPLE_MD 并立即置 True）；
    # True = 之后启动直接打开空白文档（省去 298 行示例的解析与渲染，加快启动）。
    "sample_shown": False,
    # 工作区文件夹：显式「打开文件夹」后锚定文件树根目录；为 None 时回退到当前文件所在目录
    "workspace_folder": None,
    # 侧边栏搜索选项（默认全 False，符合"搜索当前文档、不区分大小写"惯例）
    "search_folder": False,        # 开启时跨文件搜索（沿用文件树根目录）
    "search_case_sensitive": False,  # 区分大小写
    "search_whole_word": False,    # 查找整个单词（\b 边界）
    "search_regex": False,         # 正则表达式
    "search_replace_expanded": False,  # 替换栏展开状态（VSCode 风格可折叠，Ctrl+H 切换）
    # ============ 会话恢复（关闭时记住，启动时恢复）============
    # 开启时：窗口关闭（含失焦/退出）把「文件标签、拆分布局、视野中文档的滚动
    # 位置」写成 session.json，下次启动据此恢复标签/拆分/滚动；打开的文件夹由本
    # 字典 workspace_folder 持久化，下次启动同样恢复。
    # 关闭本开关时会一并清空 workspace_folder 与会话快照，使下次启动回到干净状态
    # （不会把旧会话拽回来）。
    "restore_session": True,
    # ============ 自动保存（Typora 风格间隔触发）============
    # auto_save=False 时全部失效；interval=5 表示每 5 分钟对有路径的脏文档自动写盘
    "auto_save_interval": 5,        # 自动保存间隔（分钟），范围 1-30
    "auto_save_on_blur": True,      # 窗口失焦/最小化或光标离开编辑器时立即触发一次自动保存
    "auto_save_on_switch": True,    # 切换/关闭文档时立即保存（需 auto_save 总开关开启）
    # ============ 自动备份与崩溃恢复（独立于自动保存，始终后台运行）============
    "backup_enabled": True,         # 总开关：关闭后不再生成备份，已存在备份仍可恢复
    "backup_interval": 10,          # 定时备份间隔（分钟），范围 5-60
    "backup_retention_days": 30,    # 已命名文档备份保留天数（超期自动清理）
    "recover_untitled_days": 7,     # 未命名草稿保留天数（短于已命名文档）
    "backup_dir": None,             # 自定义备份根目录；None 时使用平台默认路径
    # 外部修改检测：编辑期间监听原文件 mtime 变化，发现外部修改时弹出重载确认
    "detect_external_changes": True,
    # ============ Markdown 扩展语法 ============
    # 上标 X^2^ / 下标 H~2~O / 文本对齐 ::: center / 图片大小 ![描述|200x100](地址)
    # （键名映射唯一真相：parser.options.EXTENSION_SETTING_KEYS）。
    # 关闭后对应语法按原始文本显示与导出，行源码不变；默认开启
    # （兼容历史行为与老 settings.json 缺键）。
    "markdown_superscript": True,
    "markdown_subscript": True,
    "markdown_text_align": True,
    "markdown_image_size": True,
    # 日志级别：DEBUG / INFO / WARNING / ERROR。改动后下次启动生效，
    # 也可用环境变量 CS_MD_LOG_LEVEL 覆盖（启动最早期即生效）。
    "log_level": "INFO",
    # ============ 文档头文件（格式化时自动维护 YAML frontmatter）============
    # 开启后「格式化文档」（Shift+Alt+F）：文件无头文件时添加标准头文件；
    # 已有头文件且本次格式化改动了内容时，只把「更新时间」刷新为当前时间。
    "format_frontmatter": True,
    # 前置元数据属性卡默认收起（收起时仅显示一行紧凑摘要；可在设置里改，
    # 用户点卡片上的折叠按钮可临时展开/收起）。
    "frontmatter_collapsed": True,
    # 类型 / 标签 / 系列 三个多选字段的预置值（设置面板可增删改）。
    # 缺键/非法时回退 DEFAULT_PRESETS；用户主动删空某组时保留空列表。
    "frontmatter_presets": {k: list(v) for k, v in DEFAULT_PRESETS.items()},
    # ============ Git 版本管理 ============
    # 差异视图默认模式：unified（统一）| split（分栏）。切换后回写此项。
    "git_diff_mode": "unified",
    # 提交成功后自动推送（对标 VSCode 的 Commit & Push 开关）
    "git_commit_push": False,
    # 历史记录每页条数（服务层会裁剪到 [1, 500]，见 services/git/repository.py）
    "git_history_page_size": 50,
    "shortcuts": {k: dict(v) for k, v in DEFAULT_SHORTCUTS.items()},
    # 快捷键配置结构版本：用于一次性迁移旧版默认键位（见 _migrate_shortcuts）
    "shortcuts_schema": SHORTCUTS_SCHEMA_VERSION,
}


def _migrate_shortcuts(merged_sc: dict[str, dict[str, str]], schema: object) -> None:
    """按配置版本一次性迁移快捷键的旧默认键位（就地修正 ``merged_sc``）。

    v1 → v2：编辑态「原文模式」的旧默认 Ctrl+Enter 已移除，两层统一 Ctrl+/。
    旧版会把整层默认值落盘，所以光改 DEFAULT_SHORTCUTS 不够：仍等于旧默认的
    条目迁到新默认；用户另行自定义过的键位（不是旧默认）保持原样。
    """
    try:
        version = int(schema) if schema is not None else 1
    except (TypeError, ValueError):
        version = 1
    if version >= SHORTCUTS_SCHEMA_VERSION:
        return
    edit = merged_sc.get("edit")
    if isinstance(edit, dict) and normalize(
        str(edit.get("toggle_raw") or "")
    ) == _LEGACY_EDIT_TOGGLE_RAW:
        edit["toggle_raw"] = DEFAULT_SHORTCUTS["edit"]["toggle_raw"]


def load_settings() -> Settings:
    """读取 settings.json 并与 DEFAULT_SETTINGS 深合并。

    深合并策略：顶层键用用户值覆盖默认值；shortcuts 子键按层深合并，
    保留用户自定义键位的同时补齐新增默认项。读取失败回退到 DEFAULT_SETTINGS。
    """
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return dict(DEFAULT_SETTINGS)

        merged = dict(DEFAULT_SETTINGS)
        merged.update(data)

        user_sc = data.get("shortcuts", {})
        merged_sc: dict[str, dict[str, str]] = {}
        if isinstance(user_sc, dict):
            for layer, def_layer in DEFAULT_SETTINGS["shortcuts"].items():
                merged_sc[layer] = {**def_layer, **user_sc.get(layer, {})}
        else:
            merged_sc = {k: dict(v) for k, v in DEFAULT_SETTINGS["shortcuts"].items()}
        _migrate_shortcuts(merged_sc, data.get("shortcuts_schema"))
        merged["shortcuts_schema"] = SHORTCUTS_SCHEMA_VERSION
        merged["shortcuts"] = merged_sc
        # 文档头预置值同样按字段深合并：老 settings.json 缺该键时补默认值，
        # 已有字段保留用户配置（空列表合法，不回填默认值）。
        merged["frontmatter_presets"] = normalize_presets(data.get("frontmatter_presets"))
        return merged
    except Exception:
        # 读取失败回退默认值是对的（设置不是关键路径），但必须留痕：否则用户
        # 「改了设置不生效」时无从判断是文件损坏还是键位不对。
        log.warning("读取 settings.json 失败，已回退默认设置 path=%s", SETTINGS_PATH,
                    exc_info=True)
        return dict(DEFAULT_SETTINGS)


def save_settings(settings: Settings) -> None:
    """持久化设置到 settings.json。IO 失败静默忽略。"""
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    except Exception:
        # 保存失败意味着用户的设置、最近文件、快捷键修改都会在重启后丢失
        log.error("写入 settings.json 失败 path=%s", SETTINGS_PATH, exc_info=True)
