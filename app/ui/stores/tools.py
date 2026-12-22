"""Which tool is shown, and the store of each; the MCP server is in the settings."""
from __future__ import annotations

from dataclasses import dataclass

import flet as ft

from ...config import app_config
from ...core.results import results_dir
from .convert import ConvertStore
from .mcp import McpStore
from .mod import ModStore
from .psd_files import PsdStore

CONVERT, MOD, PSD = "convert", "mod", "psd"


@ft.observable
@dataclass
class ToolsState:
    tool: str = CONVERT


class ToolsStore:
    def __init__(self, shell):
        self.state = ToolsState()
        self.convert = ConvertStore(shell)
        self.mod = ModStore(shell)
        self.psd = PsdStore(shell)
        self.mcp = McpStore(shell)

    def show(self, tool: str) -> None:
        self.state.tool = tool
        if tool == MOD:
            self.mod.refresh()

    def follow_output(self, settings) -> None:
        """The folder for results changed."""
        self.psd.state.output = results_dir("psd")
        if not app_config.get("mcp_workspace") and not self.mcp.active:
            self.mcp.state.workspace = settings.get_output_dir("animations")
        self.mod.refresh()

    async def close(self) -> None:
        for store in (self.convert, self.mod, self.psd):
            store.cancel()
        await self.mcp.stop()
