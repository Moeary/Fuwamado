"""Tools: Spine conversion, ViewerEX packages, PSDs without the editor, and the MCP server for AI assistants."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...i18n import tr
from ..components.form import choice
from ..components.page_frame import page_frame
from ..stores.app_state import use_shell
from ..stores.tools import CONVERT, MCP, MOD, PSD
from ..tokens import Space
from .tools_convert import ConvertTool
from .tools_mcp import McpTool
from .tools_mod import ModTool
from .tools_psd import PsdTool

TOOLS = {CONVERT: ConvertTool, MOD: ModTool, PSD: PsdTool, MCP: McpTool}


@ft.component
def ToolsPage():
    shell = use_shell()
    state, _ = ft.use_state(shell.tools.state)
    ft.use_effect(shell.tools.mod.refresh, [])
    names = {
        CONVERT: tr("Convert Spine", "Spine 转换", "Spine 変換"), MOD: tr("Click-to-change", "ViewerEX 换装", "ViewerEX 着せ替え"),
        PSD: tr("PSD to textures", "PSD 回写", "PSD 書き戻し"), MCP: tr("AI assistant", "AI 助手 (MCP)", "AI (MCP)")}
    if edition.remote():  # it serves an assistant on the same computer
        del names[MCP]
    tabs = choice(state.tool, names, shell.tools.show)
    return page_frame(shell, tr("Tools", "工具", "ツール"), ft.Container(
        key=state.tool, expand=True, padding=ft.Padding.only(bottom=Space.LG), content=TOOLS[state.tool]()), below=ft.Row(controls=[tabs], scroll=ft.ScrollMode.AUTO))
