"""Stream a result to Android's document picker without making a second in-memory copy."""
from __future__ import annotations

import asyncio
import base64
import json
import uuid
from contextvars import copy_context
from pathlib import Path

import js
from pyodide.ffi import create_proxy

from ..i18n import current_language, tr

CHUNK = 128 * 1024


def bind_back(shell):
    """Keep Android's Back gesture in step with the visible workspace, without a JS interface."""
    channel = js.BroadcastChannel.new("fuwamado-android-navigation")
    # A BroadcastChannel callback runs outside Flet's page context.
    owner = copy_context()

    def sync(_state=None, field=None):
        if field in (None, "destination", "placing", "returning", "immersive"):
            channel.postMessage("nested" if shell.nested or shell.state.immersive else "home")

    def receive(event):
        if event.data == "back":
            owner.run(shell.system_back)
            sync()

    listener = create_proxy(receive)
    channel.onmessage = listener
    unsubscribe = shell.state.subscribe(sync)
    sync()

    def close():
        unsubscribe()
        channel.close()
        listener.destroy()

    return close


async def save(path: Path) -> bool:
    return await _send("create", path)


async def preview(path: Path | None = None) -> bool:
    """With no new model, reopen native playback and its Live2D / Spine ZIP picker."""
    return await _send("wallpaper" if path else "open", path)


async def _send(action: str, path: Path | None) -> bool:
    """Android supplies the destination and acknowledges each chunk."""
    ticket = uuid.uuid4().hex
    channel = js.BroadcastChannel.new("fuwamado-android-save")
    replies = asyncio.Queue()

    def reply(event):
        message = json.loads(str(event.data))
        if message.get("id") == ticket and "result" in message:
            replies.put_nowait(message["result"])

    def send(action, **fields):
        channel.postMessage(json.dumps(dict(id=ticket, action=action, **fields), ensure_ascii=False))

    async def expect(result: str, timeout=45) -> bool:
        actual = await asyncio.wait_for(replies.get(), timeout)
        if actual == "cancelled":
            return False
        if actual != result:
            raise OSError(tr("Android could not save the file.", "Android 无法保存文件。", "Android に保存できませんでした。"))
        return True

    listener = create_proxy(reply)
    channel.onmessage = listener
    try:
        if path is None:
            send(action, language=current_language())
            return await expect("opened")
        send(action, name=path.name, size=path.stat().st_size, language=current_language())
        if action == "create":
            await expect("picker")
        if not await expect("ready", timeout=900):
            return False
        with path.open("rb") as source:
            while chunk := source.read(CHUNK):
                send("write", data=base64.b64encode(chunk).decode("ascii"))
                await expect("next")
        send("finish")
        return await expect("saved")
    finally:
        send("abort")
        channel.close()
        listener.destroy()
