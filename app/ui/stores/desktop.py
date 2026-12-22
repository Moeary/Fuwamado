"""Models that stand on the desktop, each in a small transparent window of its own.

flet-anim draws the window (``flet_anim.pet``).  A pet is a copy of the
preview's player, so the preview goes on, and it ends with the app.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

import flet as ft
import flet_anim as anim

from ... import edition
from ...bootstrap import temp_dir
from ...config import app_config
from ...core.models import IMAGE, LIVE2D
from ...i18n import tr
from .viewer import READY, react

_log = logging.getLogger(__name__)

HEIGHT = 480  # of the window; the wheel changes it
WIDTHS = (160, 800)
ROOM = 1.3  # beside the figure, for arms and hair that move
FILL = 0.94  # of the window's height
UNSEEN = 0.01  # while its size is being fitted: a hidden window draws no more frames
MOST = 6  # every one is a renderer and a window


@dataclass(frozen=True)
class Pet:
    number: int
    name: str
    visible: bool = True
    paused: bool = False
    click_through: bool = False
    opacity: float = 1.0


@ft.observable
@dataclass
class DesktopState:
    pets: tuple[Pet, ...] = ()
    opening: bool = False


def _figure(image) -> tuple[int, int, int, int] | None:
    """Left, top, right and bottom of what is not transparent."""
    return image.getchannel("A").point(lambda a: 255 if a > 16 else 0).getbbox()


class DesktopStore:
    def __init__(self, shell):
        self.shell = shell
        self.state = DesktopState()
        self._windows: dict[int, object] = {}  # flet_anim.pet.DesktopPet
        self._last = 0

    def offered(self) -> bool:
        """For the model in the preview; a browser has no desktop to put it on."""
        return not edition.remote() and self.shell.viewer.state.kind not in ("", IMAGE)

    async def put(self) -> None:
        from flet_anim.pet import summon

        viewer, state = self.shell.viewer, self.state
        if viewer.state.phase != READY or viewer.player is None or state.opening:
            return
        if len(state.pets) >= MOST:
            self.shell.notify("info", tr("The desktop is full", "桌面上的模型已满", "これ以上は置けません"),
                              tr(f"Up to {MOST} models at a time.", f"最多同时放置 {MOST} 个。", f"同時に {MOST} 体までです。"))
            return
        state.opening = True
        files = None
        try:
            self._last += 1
            number, name, gaze = self._last, viewer.state.name, "follow_pointer" in viewer.state.effects
            actions, action, clicks = viewer.state.actions, viewer.state.action, "react_to_clicks" in viewer.state.effects
            player = viewer.player
            box = await asyncio.to_thread(_figure, await player.capture())
            options = {"width": HEIGHT, "height": HEIGHT}
            if box is not None:
                shape = (box[2] - box[0]) / (box[3] - box[1])
                options["width"] = round(min(WIDTHS[1], max(WIDTHS[0], HEIGHT * shape * ROOM)))
            if viewer.state.temporary or viewer.state.edited:  # these files go when the preview shows something else
                files = await asyncio.to_thread(self._own_files, Path(viewer.state.path).parent)
                options["src"] = files / Path(viewer.state.path).name
                if viewer.state.kind != LIVE2D and (atlas := player.clone()._options.get("atlas")):
                    options["atlas"] = [files / Path(a).name for a in ([atlas] if isinstance(atlas, str | Path) else atlas)]
            if viewer.state.kind == LIVE2D:
                options["mouse_tracking"] = gaze
            copy = player.clone(pixel_ratio=max(2.0, app_config.get("render_scale")), alignment=ft.Alignment.CENTER, on_hit=lambda e: react(
                copy, actions, action, e.data) if clicks else None, **options)
            viewer.dress(copy)
            copy.set_view()
            pet = await summon(copy, page=self.shell.page, opacity=UNSEEN, on_close=lambda p: self._closed(number, p, files))
            await self._fit(copy)
            self._windows[number] = pet
            state.pets = (*state.pets, Pet(number, name))
            await pet.configure(opacity=1.0)
        except Exception as exc:
            _log.warning("Could not put a model on the desktop: %s", exc, exc_info=True)
            if files is not None:
                shutil.rmtree(files, ignore_errors=True)
            self.shell.notify("error", tr("Could not put it on the desktop", "无法放到桌面", "デスクトップに置けません"), str(exc))
            return
        finally:
            state.opening = False
        self.shell.notify("success", tr(f"{name} is on the desktop", f"{name} 已在桌面上", f"{name} をデスクトップに置きました"),
                          tr("Drag to move, wheel to resize, right-click to put it away.", "拖动可移动，滚轮调整大小，右键收回。",
                             "ドラッグで移動、ホイールで拡大縮小、右クリックで片付けます。"))

    @staticmethod
    def _own_files(folder: Path) -> Path:
        target = temp_dir() / f"desktop-{uuid.uuid4().hex}"
        shutil.copytree(folder, target)
        return target

    @staticmethod
    async def _fit(player: anim.Spine | anim.Live2D) -> None:
        """Fill the window: a model's own canvas can be much wider than the figure in it."""
        image = await player.capture()
        box = await asyncio.to_thread(_figure, image)
        if box is None:
            return
        zoom = min(image.height * FILL / (box[3] - box[1]), image.width * FILL / (box[2] - box[0]))
        middle = (box[0] + box[2]) / 2 / image.width - 0.5, (box[1] + box[3]) / 2 / image.height - 0.5
        player.set_view(zoom, -2 * zoom * middle[0], 2 * zoom * middle[1])  # half a window is 1, upwards
        await player.flush(timeout=10)

    def _closed(self, number: int, pet, files: Path | None) -> None:
        self._windows.pop(number, None)
        gone = next((p for p in self.state.pets if p.number == number), None)
        self.state.pets = tuple(p for p in self.state.pets if p.number != number)
        if files is not None:
            shutil.rmtree(files, ignore_errors=True)
        if gone is not None and pet.last_error:
            self.shell.notify("error", tr(f"{gone.name} left the desktop", f"{gone.name} 已从桌面退出", f"{gone.name} が終了しました"), pet.last_error)

    # ── the pets that are there ──────────────────────────────────────────────

    def _change(self, number: int, **changes) -> None:
        self.state.pets = tuple(replace(p, **changes) if p.number == number else p for p in self.state.pets)

    async def configure(self, number: int, **changes) -> None:
        """``visible``, ``click_through``, ``opacity``: names shared by ``Pet`` and flet-anim's window."""
        if (pet := self._windows.get(number)) is None:
            return
        try:
            await pet.configure(**changes)
        except Exception as exc:
            self.shell.failed(tr("Could not change the window", "无法调整浮窗", "ウィンドウを変更できません"), exc)
            return
        self._change(number, **changes)

    def toggle_play(self, number: int) -> None:
        if (pet := self._windows.get(number)) is not None:
            pet.play() if pet.player.paused else pet.pause()
            self._change(number, paused=pet.player.paused)

    async def recover(self, number: int) -> None:
        """Back into the corner in its first size, reachable with the mouse."""
        if (pet := self._windows.get(number)) is not None:
            await pet.recover()
            self._change(number, visible=True, click_through=False, opacity=1.0)

    async def dismiss(self, number: int | None = None) -> None:
        """One, or all of them."""
        chosen = [pet for n, pet in tuple(self._windows.items()) if number in (None, n)]
        for result in await asyncio.gather(*(pet.close() for pet in chosen), return_exceptions=True):
            if isinstance(result, Exception):
                _log.warning("A desktop window did not close well: %s", result)
