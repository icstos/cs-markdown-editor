"""文本编辑器入口。

应用启动入口（逻辑实现；仓库根 main.py 只做 sys.path 引导后调用 run()）

- 字体与主题全部交给 cs-ui（`ui.apply_fonts` / `ui.Theme`），本应用不自带字体文件
- 声明式渲染：page.render(App)
- App 组件已拆分到 app/ 包（AppContext + 控制器模式）：
  - app.App：根组件（hooks + ctx + 装配 + render）
  - app._context.AppContext：状态容器
  - app._tab_management / _file_io_ops / _file_dialogs / _diff_controller /
    _settings_controller / _split_editor / _focus_router / _keyboard：控制器
  - app._render：渲染树构造
  - app._tab_helpers / autosave / diff_scroll_sync：已抽取的纯函数/状态机
- 文档状态上抛到 App 层，便于 New / Open / Save
- 段级编辑、Typora 式实时渲染由 views/editor 负责

日志（异常取证）：应用启动的第一件事就是安装日志（早于 `flet` / `app` 的导入），
并在 `main()` 里挂上「全局异常钩子 + 主线程心跳 + 卡顿看门狗」。日志落在项目内
`logs/`（开发态）或平台标准目录（打包态），详见 utils/log.py 与 AGENT.md
「异常排查」一节。
"""

import asyncio
import ctypes
import logging
import os

from cs_text_editor.utils import diagnostics, event_guard
from cs_text_editor.utils.log import (
    attach_asyncio,
    attach_flet,
    session_header,
    setup,
)

# 日志必须最先安装：早于 `import ui` / `import cs_text_editor.app`，否则 UI 框架与 app 在导入期、
# 启动期抛出的异常只能表现为「窗口没出来」，没有任何可供定位的痕迹。
setup()

import ui  # noqa: E402

from cs_text_editor._paths import assets_dir  # noqa: E402
from cs_text_editor.app import App  # noqa: E402
from cs_text_editor.config import app_meta  # noqa: E402

log = logging.getLogger(__name__)


# 初始窗口 / 允许缩到的最小窗口尺寸（逻辑像素；写进 page.window 前按系统 DPI
# 放大成物理像素）。最小尺寸必须低于常见屏幕的半屏可用尺寸，否则 Windows 分屏
# 会被最小宽度卡住、贴不上半屏：例如 2560×1600@200%（逻辑 1280×800 → 半屏
# 640×400）与 1920×1080@150%（逻辑 1280×720 → 半屏 640×360）。原值 720×480
# 比 640 半屏更宽，高分屏上无法左右半屏。600×320 覆盖上述场景并留出余量。
INITIAL_WINDOW_SIZE: tuple[int, int] = (1200, 720)
MIN_WINDOW_SIZE: tuple[int, int] = (600, 320)


# Flet 桌面客户端在 Windows 高分屏（DPI > 100%）下的已知问题：
# window_manager 以物理像素创建窗口，而 Flutter 视口按设备像素比(DPR)换算逻辑
# 尺寸 —— 若按逻辑像素设窗口大小，实际逻辑布局会被压缩到 物理宽度/DPR，
# 导致界面整体被放大、右侧大纲/底部状态栏/滚动条偏离窗口边缘。
# 修复：按系统 DPI 缩放系数放大窗口尺寸，使 物理尺寸 / DPR = 期望逻辑尺寸。
# 100% 缩放下系数为 1.0，行为不变。
def _dpi_scale() -> float:
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Control Panel\Desktop\WindowMetrics",
            ) as key:
                dpi, _ = winreg.QueryValueEx(key, "AppliedDPI")
                if isinstance(dpi, int) and dpi > 0:
                    return dpi / 96.0
        except Exception:
            pass
        try:
            dpi = ctypes.windll.user32.GetDpiForSystem()
            if dpi > 0:
                return dpi / 96.0
        except Exception:
            pass
    return 1.0


async def _heartbeat() -> None:
    """主线程心跳。

    事件循环被同步长任务占住时，这个协程就排不上队 —— 看门狗据此判定「界面
    未响应」并抓栈。反过来，主线程空闲时它会稳定每秒跑一次，所以空闲不会误报。

    `arm()` 放在第一拍里而不是 `main()` 里：只有心跳真的跑起来了才允许看门狗
    判定，否则启动早期（心跳尚未就绪）会满屏误报。
    """
    first = True
    while True:
        diagnostics.beat()
        if first:
            diagnostics.arm()
            first = False
            log.debug("心跳任务已就绪，看门狗进入判定状态")
        await asyncio.sleep(1.0)


async def main(page: ui.Page):
    # ---- 诊断接线：会话头 → 异常钩子 → 看门狗 → 心跳 ----
    log.info(session_header())
    attach_flet(page)
    try:
        attach_asyncio(asyncio.get_running_loop())
    except RuntimeError:  # 理论上不会发生（main 已在事件循环内）
        log.warning("拿不到事件循环，asyncio 异常钩子未挂载", exc_info=True)
    diagnostics.install()
    diagnostics.start_watchdog()
    # 事件护栏必须早于首次渲染：客户端从第一帧起就可能上报已卸载控件的事件，
    # 而每个失效事件都要 O(整棵控件树) 扫一遍（实测单次 15.7ms、每事件两次）。
    if event_guard.install(page):
        diagnostics.mark("事件护栏已就绪")
    page.run_task(_heartbeat)
    diagnostics.mark("启动 · 主入口")

    with diagnostics.timed("启动 · 页面配置", slow_ms=500):
        # 窗口标题与设置面板「关于」页共用 app_meta.APP_NAME，避免名称漂移
        page.title = app_meta.APP_NAME
        # 字体：整套用 cs-ui 的（随包阿里巴巴普惠体 Regular/Bold + JetBrains Mono），
        # 本应用既不携带字体文件，也不写任何字体族名。apply_fonts 做三件事：
        # 登记字体清单、装「按字重选族」钩子（粗体落到真 Bold 字面）、返回正文字体族。
        # Web 端浏览器读不到服务端文件系统，随包字体得先铺进 assets 目录再按相对
        # 路径取（桌面端直接用绝对路径，不复制）；静态资源是按请求读目录的，
        # 启动后补进去同样生效。
        if getattr(page, "web", False):
            ui.stage_fonts(assets_dir())
        font_family = ui.apply_fonts(page)
        # 亮/暗两套主题，由 App 的 theme_mode state 切换
        # 背景色由 App.apply_theme 通过 page.bgcolor 单独设置，不放在 ColorScheme
        # ColorScheme 由 styles.cs_color_scheme 从 app 调色板映射：
        # - surface/on_surface/primary 与文档画布同色，保证 Flet 原生控件与画布无色块错位；
        # - surface_container_low / outline_variant / on_surface_variant /
        #   surface_container_lowest 等角色同源映射，cs-ui 组件（AdvancedTabs 等）的
        #   底色 / 边线 / 次要文字与全应用同一套色（只填 3 个角色会落回 Material
        #   默认基色，与本应用冷灰调性打架）。
        # 滚动条统一走主题里的 ScrollbarTheme（单一来源，文档区 / 大纲列 / 表格
        # 内的滚动条同一副长相）：静止时不可见，滚动或移到滚动条上时可见。
        # 具体口径见 styles.scrollbar_theme。
        from cs_text_editor.styles import (
            cs_color_scheme,
            popup_menu_theme,
            scrollbar_theme,
        )

        # popup_menu_theme：原生右键菜单（Flet ContextMenu / PopupMenuButton）与
        # 标签右键菜单（cs-ui AdvancedTabs 自绘浮层）同一套浮层语言——近白底 +
        # 1px 发丝边 + 圆角 + 轻阴影 + 4px 内边距。不给就会落回 Material 默认灰底
        # 方角菜单，两套菜单并排像两个软件（见 styles.popup_menu_theme）。
        page.theme = ui.Theme(
            font_family=font_family,
            color_scheme=cs_color_scheme(ui.ThemeMode.LIGHT),
            scrollbar_theme=scrollbar_theme(ui.ThemeMode.LIGHT),
            popup_menu_theme=popup_menu_theme(),
        )
        page.dark_theme = ui.Theme(
            font_family=font_family,
            color_scheme=cs_color_scheme(ui.ThemeMode.DARK),
            scrollbar_theme=scrollbar_theme(ui.ThemeMode.DARK),
            popup_menu_theme=popup_menu_theme(),
        )
        page.theme_mode = ui.ThemeMode.LIGHT
        # 去四周边缘留白：Flet 根视图默认 padding/spacing 各 10px，会在窗口四周留下
        # 空白带——最左活动栏不贴左、顶栏与窗口框架之间有空隙、大纲列右侧与窗口
        # 边缘分离、状态栏下方悬空。置 0 后四列布局与窗口四边严格贴合（VSCode /
        # Obsidian 式整窗布局，紧凑、专业）。
        page.padding = 0
        page.spacing = 0
        _dpr = _dpi_scale()
        page.window.width = round(INITIAL_WINDOW_SIZE[0] * _dpr)
        page.window.height = round(INITIAL_WINDOW_SIZE[1] * _dpr)
        page.window.min_width = round(MIN_WINDOW_SIZE[0] * _dpr)
        page.window.min_height = round(MIN_WINDOW_SIZE[1] * _dpr)
        # Web 模式下无原生窗口，跳过居中（避免 invoke_method 超时）
        if not getattr(page, "web", False):
            await page.window.center()
        page.render(App)

    log.debug("首次渲染已提交，等待 App 挂载")


def run() -> None:
    """同步启动入口（console_scripts 与 main.py 共用）。"""
    try:
        ui.run(main)
    except BaseException:
        # `ui.run` 自身抛错（端口占用、Flutter 客户端缺失等）也要留下记录：
        # 此时 sys.excepthook 尚未被 Python 调用到，得在这里主动记一笔。
        log.critical("应用启动失败", exc_info=True)
        raise
