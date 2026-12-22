"""One tool on a page of its own, opened from the library's import menu, the stage or the editor."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ..components.page_frame import page_frame
from ..stores.app_state import use_shell
from ..stores.tools import CONVERT, MOD, PSD
from ..tokens import Space
from .tools_convert import ConvertTool
from .tools_mod import ModTool
from .tools_psd import PsdTool

TOOLS = {CONVERT: ConvertTool, MOD: ModTool, PSD: PsdTool}


@ft.component
def ToolsPage():
    shell = use_shell()
    state, _ = ft.use_state(shell.tools.state)
    ft.use_effect(shell.tools.mod.refresh, [])
    title = {CONVERT: tr("Convert Spine", "Spine 版本转换", "Spine 変換"), MOD: tr("Click-to-change packages", "ViewerEX 换装工程", "ViewerEX 着せ替え"),
             PSD: tr("PSD to textures", "PSD 回写", "PSD 書き戻し")}[state.tool]
    return page_frame(shell, title, ft.Container(
        key=state.tool, expand=True, padding=ft.Padding.only(bottom=Space.LG), content=TOOLS[state.tool]()), back=True)
