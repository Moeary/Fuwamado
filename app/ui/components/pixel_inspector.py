"""Inspect a single pre-encode frame, at an integer scale, without copying it to the client in full."""
from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass, replace

import flet as ft
from PIL import Image

from ...i18n import tr
from ..icons import AppIcon
from ..services import pictures
from ..stores.app_state import use_shell
from ..theme import palette_for
from ..tokens import PICTURE_GROUNDS, Space
from .form import note
from .stage import backdrop


@dataclass(frozen=True, eq=False)
class Plate:
    image: Image.Image
    overview: bytes

    @classmethod
    def prepare(cls, frame, side):
        rgba = frame if frame.mode == "RGBA" else frame.convert("RGBA")
        # export_preview thumbnails in place. Do not resample the source for the pixel readout.
        factor = side / max(rgba.size)
        scaled = rgba.resize(tuple(max(1, round(d * factor)) for d in rgba.size), Image.Resampling.LANCZOS) if factor < 1 else rgba
        return cls(rgba, pictures.export_preview(scaled, side))

    def png(self, box, plane):
        patch = self.image.crop(box)
        if plane == "alpha":
            patch = patch.getchannel("A")
        elif plane in ("white", "black"):
            patch = Image.alpha_composite(Image.new("RGBA", patch.size, PICTURE_GROUNDS[plane]), patch)
        output = io.BytesIO()
        patch.save(output, "PNG", compress_level=1)
        return output.getvalue()


def _pointer(palette, x, y, width=12):
    return ft.Container(left=x - width / 2, top=y - width / 2, width=width, height=width, ignore_interactions=True,
                        border=ft.Border.all(1, palette.inverse_surface),
                        content=ft.Container(border=ft.Border.all(1, palette.on_inverse_surface)))


@ft.component
def Pixels(plate, position, change, width, height):
    shell = use_shell()
    palette = palette_for(shell.page)
    image = plate.image
    view = position.at(image.size, position.x, position.y)
    tile = view.tile(image.size, (width, max(46, height - 58)))
    w, h = tile.size
    x, y = view.pixel
    red, green, blue, alpha = image.getpixel((x, y))
    code = f"#{red:02X}{green:02X}{blue:02X}"
    channel = view.plane
    request = (plate, tile.box, channel)
    stamp, head = ft.use_ref(), ft.use_ref()
    stamp.current, head.current = request, view
    picture, display = ft.use_state(None)
    lock, _ = ft.use_state(lambda: asyncio.Lock())

    async def paint():
        async with lock:
            if stamp.current != request:
                return
            output = await asyncio.to_thread(plate.png, tile.box, channel)
            if stamp.current == request:
                display(output)

    ft.use_effect(paint, [request])

    def update(lens):
        head.current = lens
        change(lens)

    def drag(e):
        if e.local_delta:
            update(head.current.drag(image.size, e.local_delta.x, e.local_delta.y))

    def point(e):
        p = e.local_position
        update(view.at(image.size, *tile.locate(p.x, p.y)))

    thumb_width = min(width * .25, 120)
    ratio = min(thumb_width / image.width, 52 / image.height)
    ow, oh = image.width * ratio, image.height * ratio

    def jump(e):
        p = e.local_position
        update(view.at(image.size, int((p.x - (thumb_width - ow) / 2) / ratio), int((p.y - (52 - oh) / 2) / ratio)))

    overview = ft.GestureDetector(key="pixel-map", drag_interval=20, on_tap_down=jump, on_pan_update=jump,
        content=ft.Container(width=thumb_width, height=52, alignment=ft.Alignment.CENTER,
            content=ft.Container(width=ow, height=oh, **backdrop(shell, "checker"),
            content=ft.Stack(width=ow, height=oh, controls=[
                ft.Image(plate.overview, width=ow, height=oh, fit=ft.BoxFit.FILL, gapless_playback=True),
                ft.Container(left=tile.left * ratio, top=tile.top * ratio, ignore_interactions=True,
                             width=max(1., (tile.right - tile.left) * ratio), height=max(1., (tile.bottom - tile.top) * ratio),
                             border=ft.Border.all(1, palette.primary)),
                _pointer(palette, (x + .5) * ratio, (y + .5) * ratio, 7)]))))
    channels = {"color": tr("Color", "原色", "カラー"), "alpha": "Alpha", "white": tr("White", "白底", "白背景"),
                "black": tr("Black", "黑底", "黒背景")}
    switch = ft.PopupMenuButton(icon=AppIcon.BACKDROP, key="pixel-plane", tooltip=channels[channel], items=[
        ft.PopupMenuItem(content=label, checked=k == channel, on_click=lambda _e, k=k: update(replace(view, plane=k)))
        for k, label in channels.items()])
    pointer = _pointer(palette, *tile.pointer(x, y), max(10, view.zoom + 4))
    pixels = ft.Image(picture, key="pixel-patch", width=w, height=h, fit=ft.BoxFit.FILL,
                      filter_quality=ft.FilterQuality.NONE, gapless_playback=True) if picture else ft.ProgressRing()
    center = ft.GestureDetector(key="pixel-canvas", on_tap_up=point, on_pan_update=drag, drag_interval=15,
        on_scroll=lambda e: update(view.magnify(1 if e.scroll_delta.y < 0 else -1)),
        content=ft.Container(width=w, height=h, **backdrop(shell, "checker"), content=ft.Stack(
            alignment=ft.Alignment.CENTER, controls=[pixels, pointer])))
    readout = ft.Text(f"{view.zoom}×  ({x}, {y})\n{code}  A {alpha}", key="pixel-rgba", selectable=True,
                      tooltip=tr("Original RGBA before compression", "压缩前的原始 RGBA", "圧縮前の RGBA"))
    return ft.Column(tight=True, width=width, horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=Space.XS, controls=[
        ft.Container(width=width, height=max(46, height - 58), alignment=ft.Alignment.CENTER, content=center),
        ft.Row(width=width, spacing=Space.SM, controls=[overview, ft.Container(content=readout, expand=True), switch]),
        *([note(shell, tr("Tap a pixel to center it. Drag to pan. The small image jumps to any area.",
                          "点选像素居中，拖动平移，点击缩略图快速定位。", "タップで選択、ドラッグで移動。縮小画像で位置を指定。"))]
          if width > 410 else [])])
