"""UI 反馈工具：页面级短提示。

对外接口：show_snack(page, msg)。

通过 Flet 的 `page.show_dialog` 弹出 SnackBar，dismiss 后的移除由 Flet 管理；
page 为 None 时静默跳过，调用方无需前置判空。
"""

import ui


def show_snack(page: ui.Page, msg: str) -> None:
    """在页面底部弹出 SnackBar 提示。

    page 为 None 时静默跳过。
    """
    if page is None:
        return
    page.show_dialog(ui.SnackBar(content=ui.Text(msg)))
