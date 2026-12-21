"""The tools page: which tool is shown, and the store of each."""
from __future__ import annotations

from dataclasses import dataclass

import flet as ft

from .convert import ConvertStore
from .mcp import McpStore
from .mod import ModStore
from .psd_files import PsdStore

CONVERT, MOD, PSD, MCP = "convert", "mod", "psd", "mcp"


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

    async def close(self) -> None:
        for store in (self.convert, self.mod, self.psd):
            store.cancel()
        await self.mcp.stop()
