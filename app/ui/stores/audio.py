"""Per-window, opt-in audio preview. No subprocess or sound on remote hosts."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

import flet as ft

from ... import edition
from ...core.models import LIVE2D
from ...core.monitor_audio import Monitor, Position, find_player
from ...i18n import tr
from ...studio.soundtrack import bundled_sound
from .. import routes


@ft.observable
@dataclass
class AudioState:
    enabled: bool = False
    gain: int = 70
    advance: int = 0  # ms of output latency to compensate
    revision: int = 0


class PreviewAudio:
    def __init__(self, shell):
        self.shell = shell
        self.state = AudioState()
        self._task = None
        self._wake = asyncio.Event()
        self._transition = asyncio.Lock()
        self._cached = None
        self._path = ""
        self._files = {}

    def _key(self, store, motion):
        return (store is self.shell.editor, store._generation, motion)

    def override(self, store, motion, path):
        """A temporary file belongs to only this model and motion, never to the project."""
        key = self._key(store, motion)
        self._files = {k: v for k, v in self._files.items() if k[0] != key[0] or k[1] == key[1]}
        if path:
            self._files[key] = path
        else:
            self._files.pop(key, None)
        self.state.revision += 1

    def external(self, store, motion):
        return self._files.get(self._key(store, motion), "")

    def source(self, store, motion):
        if path := self.external(store, motion):
            return path
        if store is self.shell.editor:
            return store.doc.session.sound(motion) if store.state.kind == LIVE2D else ""
        return bundled_sound(store.player, motion)

    def position(self) -> Position | None:
        destination = self.shell.state.destination
        if destination not in routes.STAGE or not self.state.gain:
            return None
        editing = destination == routes.EDITOR
        store = self.shell.editor if editing else self.shell.viewer
        state, player = store.state, store.player
        if state.phase != "ready" or player is None or not player.mounted:
            return None
        if editing:
            recording = getattr(state, "recording", "") == "capturing"
            if not (state.playing or recording) or not state.animation or not store.doc:
                return None
            seconds, motion = store.recorder.now if recording else store.time, state.animation
        else:
            if player.paused or state.paused:
                return None
            frame = player.state
            motion = tuple(frame.get("motion") or ()) if state.kind == LIVE2D else frame.get("animation")
            if not motion:
                return None
            seconds = player.current_time
        seconds += self.state.advance * state.speed / 1000
        if seconds < 0:
            return None
        token = (*self._key(store, motion), getattr(state, "revision", 0), self.state.revision)
        if token != self._cached:
            self._path = self.source(store, motion)
            self._cached = token
        return Position(token, self._path, seconds, state.speed, self.state.gain / 100) if self._path else None

    async def enable(self, on: bool):
        async with self._transition:
            if on and not edition.remote():
                self._start()
            else:
                await self._stop()

    def _start(self):
        if self._task and not self._task.done():
            return
        program = find_player()
        if not program:
            self.shell.notify("warning", tr("Audio preview needs ffplay", "试听需要 ffplay", "音声プレビューには ffplay が必要です"),
                              tr("Place ffplay next to FFmpeg or on PATH.", "将 ffplay 放在 FFmpeg 旁或加入 PATH。",
                                 "ffplay を FFmpeg と同じフォルダーか PATH に置いてください。"))
            return
        self.state.enabled = True
        self._wake.clear()
        self._task = asyncio.create_task(self._follow(Monitor(program)))

    async def _follow(self, monitor):
        try:
            while self.state.enabled:
                position = self.position()
                await monitor.follow(position, asyncio.get_running_loop().time())
                if not self.state.enabled:
                    break
                try:
                    async with asyncio.timeout(1 / 30 if position else .08):
                        await self._wake.wait()
                except TimeoutError:
                    pass
        except (ValueError, OSError, RuntimeError) as exc:
            self.shell.failed(tr("Audio preview stopped", "试听已停止", "音声プレビューを停止しました"), exc)
        finally:
            self.state.enabled = False
            await monitor.stop()

    async def close(self):
        await self.enable(False)

    async def _stop(self):
        self.state.enabled = False
        self._wake.set()
        if self._task:
            await self._task
            self._task = None
