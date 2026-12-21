"""The MCP server that lets an AI assistant read models and write animations: how to reach it, and the local HTTP one."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import flet as ft

from ...config import app_config
from ...studio import mcp_launch
from ...studio.settings_manager import SettingsManager

_log = logging.getLogger(__name__)

HTTP, STDIO = "streamable-http", "stdio"
STOPPED, STARTING, RUNNING, STOPPING, FAILED = "stopped", "starting", "running", "stopping", "failed"
READY_LINE = "LPK_MCP_READY"
LOG_LINES = 200


@ft.observable
@dataclass
class McpState:
    transport: str = HTTP
    port: int = mcp_launch.DEFAULT_MCP_PORT
    workspace: str = ""
    phase: str = STOPPED
    error: str = ""
    log: tuple[str, ...] = ()


class McpStore:
    def __init__(self, shell):
        self.shell = shell
        self.state = McpState(
            transport=app_config.get("mcp_transport"), port=app_config.get("mcp_port"),
            workspace=app_config.get("mcp_workspace") or SettingsManager().get_output_dir("animations"))
        self._process: asyncio.subprocess.Process | None = None
        self._watch: asyncio.Task | None = None

    @property
    def active(self) -> bool:
        return self.state.phase in (STARTING, RUNNING, STOPPING)

    @property
    def endpoint(self) -> str:
        return mcp_launch.animation_mcp_endpoint(self.state.port)

    def set_transport(self, value: str) -> None:
        self.state.transport = value
        app_config.set("mcp_transport", value)

    def set_port(self, value: float) -> None:
        port = int(value)
        mcp_launch.validate_mcp_port(port)
        self.state.port = port
        app_config.set("mcp_port", port)

    def set_workspace(self, folder: str) -> None:
        self.state.workspace = folder.strip()
        app_config.set("mcp_workspace", self.state.workspace)

    def _options(self) -> dict:
        folder = Path(self.state.workspace).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        return {"workspace": folder, "transport": self.state.transport, "port": self.state.port}

    def config(self) -> str:
        """What an MCP client's configuration file needs."""
        return json.dumps(mcp_launch.animation_mcp_config(**self._options()), ensure_ascii=False, indent=2)

    async def guide(self) -> str:
        """Instructions for the assistant, with this connection and the tools' schemas."""
        return await asyncio.to_thread(lambda: mcp_launch.animation_mcp_guide(**self._options()))

    # ── the HTTP server ──────────────────────────────────────────────────────

    async def start(self) -> None:
        if self.active:
            return
        state = self.state
        state.phase, state.error, state.log = STARTING, "", ()
        try:
            launch = mcp_launch.animation_mcp_launch(**self._options(), managed=True)
            self._process = await asyncio.create_subprocess_exec(
                launch["command"], *launch["args"], cwd=state.workspace,
                env={**os.environ, **launch["env"], "PYTHONUNBUFFERED": "1"},
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}))
        except (OSError, ValueError) as exc:
            state.phase, state.error = FAILED, str(exc)
            return
        self._watch = asyncio.create_task(self._follow(self._process))

    async def _follow(self, process) -> None:
        state = self.state
        async for raw in process.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            if READY_LINE in line:
                if state.phase == STARTING:
                    state.phase = RUNNING
            elif line:
                state.log = (*state.log, line)[-LOG_LINES:]
        code = await process.wait()
        self._process = None
        if code and state.phase != STOPPING:
            _log.warning("The MCP server ended with %s: %s", code, state.log[-3:])
            state.phase, state.error = FAILED, state.log[-1] if state.log else str(code)
        else:
            state.phase = STOPPED

    async def stop(self) -> None:
        """The server ends when its input does."""
        process = self._process
        if process is None:
            return
        self.state.phase = STOPPING
        process.stdin.close()
        for end in (lambda: None, process.terminate, process.kill):
            end()
            try:
                await asyncio.wait_for(asyncio.shield(self._watch), 3)
                return
            except TimeoutError:
                continue
