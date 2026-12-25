"""行级渲染小工具（纯函数 / 只读判断，无状态）。

从 views/rendered_line.py 迁出：这些判断与样式选择被行渲染组件复用，
与组件状态无关，独立后可单独推理与测试。
"""

import sys

import ui

from cs_markdown_editor.models.document import Line, SegType
from cs_markdown_editor.styles import FONT_MAIN, _current_colors

# ---- 修饰键物理查询（Ctrl+左键打开超链接的判定源）----
# page.on_keyboard_event 的 Ctrl 状态（ctrl_pressed_ref）有两个已知缺口：
# 1. 窗口失焦 / 控件重建的焦点空档里 KeyUp 会丢 → ref 残留 True，之后普通左键
#    点链接会被误判成 Ctrl+Click 直接打开浏览器；
# 2. 拆分 / 对比模式下每侧编辑器各持一份 ref，KeyDispatcher 只同步「焦点侧」，
#    在另一侧 Ctrl+Click 读到的仍是 False。
# 点击当下直接问操作系统「Ctrl 物理上还按着吗」可同时避开两者（Windows
# GetAsyncKeyState，同 views.key_bindings._arrow_key_still_down 的做法）。
_IS_WIN = sys.platform == "win32"
_VK_CONTROL = 0x11  # Windows 虚拟键码：Ctrl（左右通用）
_VK_SHIFT = 0x10  # Windows 虚拟键码：Shift（左右通用）


def _ctrl_key_down() -> bool | None:
    """物理 Ctrl 键此刻是否按着。非 Windows / 查询失败返回 None（未知）。"""
    if not _IS_WIN:
        return None
    try:
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(_VK_CONTROL) & 0x8000)
    except Exception:
        return None


def _shift_key_down() -> bool | None:
    """物理 Shift 键此刻是否按着。非 Windows / 查询失败返回 None（未知）。"""
    if not _IS_WIN:
        return None
    try:
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(_VK_SHIFT) & 0x8000)
    except Exception:
        return None


def shift_held() -> bool:
    """交互时刻 Shift 是否按着（物理键查询；非 Windows 查不到时按未按下处理）。

    文件树 Shift 连选与 Ctrl+左键开链接同一套口径：直接问操作系统物理键状态，
    不依赖键盘事件 ref（避免焦点空档丢 KeyUp 残留 / 拆分两侧不同步）。
    """
    return bool(_shift_key_down())


def ctrl_held(ctrl_pressed_ref: ui.Ref | None) -> bool:
    """交互时刻 Ctrl 是否按着：物理键优先，查不到时回退 ref（非 Windows）。"""
    state = _ctrl_key_down()
    if state is not None:
        return state
    return ctrl_pressed_ref is not None and bool(ctrl_pressed_ref.current)


def _has_visible_text(line: Line) -> bool:
    """是否有可见内容（文本/前缀/行内格式骨架）。

    空链接 []()、空图片 ![]()、空加粗 ** 等骨架段虽 text 为空，渲染层仍产生
    可见内容（编辑态显示语法标记，浏览态显示 '链接'/'图片' 等占位符），不应被
    误判为空行而只渲染单空格占位。任何非 TEXT 段都是格式段或前缀段，其 raw 骨架
    非空，必有可见渲染。
    """
    return any(s.text or s.seg_type != SegType.TEXT for s in line.segments)


def _has_inline_math(line: Line) -> bool:
    """行内是否含 INLINE_MATH 段（需 LaTeX 渲染）。"""
    return any(s.seg_type == SegType.INLINE_MATH for s in line.segments)


def _image_seg_indices(line: Line) -> list[int]:
    """返回行内 IMAGE 段索引。

    若行内含 IMAGE 以外的非空文本段（混合行），返回空列表——此类行
    仍按普通文本渲染，避免图片与文字混排时布局错乱。
    """
    idxs: list[int] = []
    for i, s in enumerate(line.segments):
        if s.seg_type == SegType.IMAGE:
            idxs.append(i)
        elif s.seg_type == SegType.TEXT and not s.text.strip():
            continue
        else:
            return []
    return idxs


def _line_style(base: int, weight: ui.FontWeight, line_height: float) -> ui.TextStyle:
    """渲染层 Text 基础样式（与 cursor_text_field 的 strut 参数对齐）。"""
    c = _current_colors()
    return ui.TextStyle(
        size=base, weight=weight, color=c.text, font_family=FONT_MAIN, height=line_height
    )


def _line_raw_len(line: Line) -> int:
    """整行 raw 长度。"""
    return len(line.raw) if line.raw else sum(len(s.raw) for s in line.segments)


def _open_link_if_ctrl(e: ui.TapEvent, line: Line, raw_off: int,
                       ctrl_pressed_ref: ui.Ref | None) -> bool:
    """Ctrl+左键点击链接段 → 系统浏览器打开。返回是否消费了事件。

    Typora 式交互：普通左键定位编辑光标（不打开），Ctrl+左键打开链接。
    Ctrl 判定走 ``ctrl_held``（物理键优先，见上）。
    """
    if not ctrl_held(ctrl_pressed_ref):
        return False
    # 定位 raw_off 落在哪个段
    acc = 0
    for seg in line.segments:
        n = len(seg.raw)
        if acc <= raw_off < acc + n or (acc + n == raw_off and seg is line.segments[-1]):
            if seg.seg_type == SegType.LINK and seg.url:
                from cs_markdown_editor.views.segment_view import _open_link_url
                _open_link_url(seg.url)
                return True
            return False
        acc += n
    return False
