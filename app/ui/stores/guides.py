"""A private reference image and framing guides per workbench, outside the renderer."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import flet as ft
from PIL import Image, ImageOps

from ...core.animation_render import ExportOptions
from ...i18n import tr
from ...presentation import playback
from ...presentation.viewport import Stage, Viewport
from ..services import pickers, pictures


@dataclass(frozen=True, slots=True, eq=False)
class Reference:
    title: str
    size: tuple[int, int]
    data: bytes = field(repr=False)
    view: Viewport = Viewport()
    mirrored: bool = False


def load_image(path: Path) -> Reference:
    with Image.open(path) as source:
        if source.width * source.height > 48_000_000:
            raise ValueError(tr("Choose an image up to 48 MP.", "请选择 4800 万像素以内的参考图。", "4800 万画素以下の画像を選んでください。"))
        image = ImageOps.exif_transpose(source).convert("RGBA")
        return Reference(path.name, image.size, pictures.export_preview(image, pictures.REDUCED))


@ft.observable
@dataclass
class Guides:
    stage: Stage | None = None
    view: Viewport = Viewport()
    paper: Reference | None = None
    visible: bool = False
    busy: bool = False
    grid: str = ""
    onion: bool = False
    ghost_keys: bool = False
    ghost_style: str = "line"
    ghost_alpha: float = .66
    earlier: int = 1
    later: int = 1
    stride: int = 3
    cursor: float = 0.
    split: bool = False
    opacity: float = .4
    divider: float = .5
    follow: bool = True
    zoom: float = 1.0
    dx: float = 0.0
    dy: float = 0.0
    serial: int = 0

    def clear(self):
        self.serial += 1
        self.busy = False
        self.paper, self.visible = None, False

    def reset_alignment(self):
        self.zoom, self.dx, self.dy = 1.0, 0.0, 0.0

    def set_picture(self, ref: Reference, *, follow: bool):
        self.reset_alignment()
        self.paper, self.follow, self.visible = ref, follow, True

    def toggle(self, store):
        if self.paper:
            self.visible = not self.visible
        elif store.player is not None:
            store.shell.page.run_task(self.pin, store)

    def position(self, mirrored: bool):
        ref = self.paper
        if ref is None or not self.stage:
            return None
        flip = self.follow and mirrored != ref.mirrored
        current, previous = (self.view, ref.view) if self.follow else (Viewport(), Viewport())
        left, top, w, h = self.stage.reference(ref.size, current, previous, reflected=flip)
        sw, sh = self.stage.shown
        return (left + w * (1 - self.zoom) / 2 + self.dx * sw, top + h * (1 - self.zoom) / 2 + self.dy * sh,
                w * self.zoom, h * self.zoom, flip)

    async def pin(self, store, step: int = 0, *, external=False):
        """A reference capture never moves the playhead or changes the keys."""
        player = store.player
        if player is None or self.busy:
            return
        self.serial += 1
        ticket = self.serial
        self.busy = True
        doc = getattr(store, "doc", None)
        revision = getattr(store.state, "revision", None)

        def cancelled():
            return ticket != self.serial or player is not store.player or getattr(store.state, "revision", None) != revision

        try:
            if external:
                paths = await pickers.pick_files(tr("Reference image", "选择参考图", "参照画像を選択"),
                                                 ["png", "jpg", "jpeg", "webp", "bmp", "tga", "gif"], multiple=False)
                if paths and not cancelled():
                    ref = await asyncio.to_thread(load_image, Path(paths[0]))
                    if not cancelled():
                        self.set_picture(ref, follow=False)
                return
            view = store.view
            mirrored = bool(player.mirrored)
            if doc:
                if store.state.busy:
                    return
                store.pause()
                name, time = store.state.animation, store.time
                if step:
                    if store.duration <= 0:
                        return
                    time = playback.step_frame(time, step, store.frame_rate, store.duration)
                w, h = getattr(player, "render_size", None) or player._size
                scale = min(1, pictures.REDUCED / max(w, h))
                # Neighboring frames always use the animation, without manual pose holds.
                form = "png" if step else "pose"
                if step:
                    time = min(time, max(0., store.duration - .000001))
                    if shot := store.camera.track():
                        view = Viewport(*shot.at(time))
                options = ExportOptions(form, max(16, round(w * scale)), max(16, round(h * scale)),
                                        start=time, end=time + .001, include_manual=not step)
                image = await doc.export_animation(None, options, keep_view=True, progress=lambda _: None, cancelled=cancelled)
            else:
                if step:
                    return
                if player.paused:
                    await player.flush()
                image = await player.capture()
                time = player.current_time
                name = player.state.get("animation") or (store.state.actions[store.state.action].key if store.state.action is not None else "")
            size = image.size
            data = await asyncio.to_thread(pictures.export_preview, image, pictures.REDUCED)
            if not cancelled():
                title = f"{name} · {time:.3f} s" if name else store.state.name
                self.set_picture(Reference(title, size, data, view, mirrored), follow=True)
        except InterruptedError:
            pass
        except (OSError, ValueError, RuntimeError, Image.DecompressionBombError) as exc:
            if not cancelled():
                store.shell.notify("error", tr("Could not pin this reference", "无法固定参考图", "参照画像を固定できません"), str(exc))
        finally:
            if ticket == self.serial:
                self.busy = False
