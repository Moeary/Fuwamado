"""An opt-in phone session in a separate process, with its own library and temporary files."""
from __future__ import annotations

import asyncio
import io
import os
import sys
from dataclasses import dataclass
from importlib.util import find_spec

import flet as ft

from ... import edition
from ...i18n import tr
from ...paths import ROOT, app_data_dir


@ft.observable
@dataclass
class PhoneState:
    running: bool = False
    busy: bool = False


class PhoneStore:
    def __init__(self, shell):
        self.shell = shell
        self.state = PhoneState()
        self._lock = asyncio.Lock()
        self._process = None
        self._watch = None
        self._closing = False
        self.url = ""

    @staticmethod
    def available() -> bool:
        return not edition.remote() and find_spec("flet_web") is not None and find_spec("segno") is not None

    def qr(self) -> bytes:
        import segno

        image = io.BytesIO()
        segno.make_qr(self.url).save(image, kind="png", scale=6, border=4)
        return image.getvalue()

    async def start(self, *, local_only: bool = False) -> bool:
        if not self.available() or self._closing or self.state.busy:
            return False
        import secrets
        import subprocess

        from ...server.__main__ import access_url, private_address
        from ...studio.paths import app_command

        async with self._lock:
            if self._closing or self._process is not None:
                return False
            self.state.busy = True
            try:
                host = "127.0.0.1" if local_only else await asyncio.to_thread(private_address)
                if not host:
                    raise RuntimeError(tr("Connect this computer to a private Wi-Fi or LAN.", "请先连接家庭或其他可信局域网。",
                                          "信頼できる Wi-Fi または LAN に接続してください。"))
                env = {k: v for k, v in os.environ.items() if not k.startswith("FUWAMADO_")}
                env.update(FUWAMADO_DATA_DIR=str(app_data_dir() / "phone"), FUWAMADO_EDITION="server", PYTHONUNBUFFERED="1")
                process = self._process = await asyncio.create_subprocess_exec(
                    *app_command("app.server.__main__", "--managed", "--host", host), env=env, cwd=ROOT, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                    **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}))
                token = secrets.token_urlsafe(24)
                process.stdin.write((token + "\n").encode("ascii"))
                await process.stdin.drain()
                async with asyncio.timeout(30):
                    while line := await process.stdout.readline():
                        if line.startswith(b"FUWAMADO_READY "):
                            self.url = access_url(host, int(line.split()[1]), token)
                            self.state.running = True
                            self._watch = asyncio.create_task(self._follow(process))
                            return True
                raise RuntimeError(tr("The phone service exited during startup.", "手机连接服务启动失败。", "接続サービスが終了しました。"))
            except Exception as exc:
                self.shell.failed(tr("Could not connect a phone", "无法开启手机连接", "スマートフォン接続を開始できません"), exc)
                return False
            finally:
                if not self.state.running:
                    await self._stop()
                self.state.busy = False

    async def _follow(self, process) -> None:
        async for _ in process.stdout:
            pass
        await process.wait()
        if self._process is process:
            self._process = None
            self.url = ""
            self.state.running = False
            self.shell.notify("warning", tr("Phone connection ended", "手机连接已中断", "スマートフォン接続が切れました"))

    async def _stop(self) -> None:
        process, self._process = self._process, None
        self.url = ""
        self.state.running = False
        if process is not None:
            process.stdin.close()
            for end, timeout in ((None, 12), (process.terminate, 3), (process.kill, 3)):
                if process.returncode is not None:
                    break
                if end:
                    end()
                try:
                    await asyncio.wait_for(process.wait(), timeout)
                    break
                except TimeoutError:
                    continue
            if self._watch is not None:
                await self._watch
                self._watch = None

    async def stop(self, *, closing: bool = False) -> None:
        self._closing |= closing
        async with self._lock:
            self.state.busy = True
            try:
                await self._stop()
            finally:
                self.state.busy = False
