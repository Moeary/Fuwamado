"""The texture page beside the model: what is selected in one is outlined in the other, and either can be clicked."""
from __future__ import annotations

import asyncio

import flet as ft
import flet.canvas as cv

from ...i18n import tr
from ..icons import AppIcon
from ..services import pictures
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import OUTLINE, OUTLINE_EDGE, OUTLINE_SHARED, TYPE, Space
from .stage import backdrop


@ft.component
def TextureView(doc, tools: list[ft.Control]):
    """``doc`` gives ``sheet()``, ``sheet_data()`` → (token, picture file), and takes ``show_page`` and ``click_sheet``."""
    shell = use_shell()
    store = shell.editor
    ft.use_state(store.state)
    ft.use_state(doc.state)
    area, set_area = ft.use_state((0.0, 0.0))
    picture, set_picture = ft.use_state((None, b""))
    viewer = ft.use_ref()
    gone = store.doc is not doc  # just closed; the page is about to take this out
    token, data = (None, b"") if gone else doc.sheet_data()

    async def load() -> None:
        if data:
            small = await asyncio.to_thread(pictures.reduced, data)
            set_picture((token, small))

    ft.use_effect(load, [token])
    if gone:
        return ft.Container()
    palette = palette_for(shell.page)
    sheet = doc.sheet()
    scale = min(area[0] / sheet.width, area[1] / sheet.height)
    width, height = sheet.width * scale, sheet.height * scale
    left, top = (area[0] - width) / 2, (area[1] - height) / 2

    def click(event) -> None:
        if scale:
            x, y = (event.local_position.x - left) / width, (event.local_position.y - top) / height
            if 0 <= x <= 1 and 0 <= y <= 1:
                doc.click_sheet(x, y)

    def outline(lines, color: str, stroke: float = 1.5) -> cv.Path:
        elements: list = []
        for line in lines:
            elements.append(cv.Path.MoveTo(left + line[0][0] * width, top + line[0][1] * height))
            elements += [cv.Path.LineTo(left + x * width, top + y * height) for x, y in line[1:]]
            elements.append(cv.Path.Close())
        return cv.Path(elements, paint=ft.Paint(color=color, stroke_width=stroke, style=ft.PaintingStyle.STROKE))

    layers: list[ft.Control] = []
    if scale and picture[1]:
        layers.append(ft.Image(src=picture[1], left=left, top=top, width=width, height=height, fit=ft.BoxFit.FILL, gapless_playback=True))
        layers.append(cv.Canvas(left=0, top=0, right=0, bottom=0, shapes=[
            outline(sheet.sharing, OUTLINE_SHARED), outline(sheet.chosen, OUTLINE_EDGE, 3.5), outline(sheet.chosen, OUTLINE)]))

    async def fit(_event=None) -> None:
        if viewer.current is not None:
            await viewer.current.reset()

    pages: list[ft.Control] = []
    if len(sheet.pages) > 1:
        pages.append(ft.Dropdown(key=f"page:{sheet.page}", value=str(sheet.page), dense=True, width=170 if any(len(p) > 4 for p in sheet.pages) else 90, menu_height=320,
                                 options=[ft.DropdownOption(key=str(i), text=name) for i, name in enumerate(sheet.pages)],
                                 on_select=lambda e: doc.show_page(int(e.control.value))))
    head = ft.Container(height=44, bgcolor=palette.surface, padding=ft.Padding.only(left=Space.MD), content=ft.Row(spacing=0, controls=[
        *pages,
        ft.Container(expand=True, padding=ft.Padding.symmetric(horizontal=Space.SM), content=ft.Text(
            f"{sheet.width} × {sheet.height}", max_lines=1, style=text_style(TYPE.meta, color=palette.on_surface_variant))),
        *tools,
        ft.IconButton(icon=AppIcon.FIT, tooltip=tr("Fit the texture", "贴图适应窗口", "テクスチャ全体を表示"), on_click=fit)]))
    return ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        ft.Container(
            expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE, **backdrop(shell, "checker"),
            on_size_change=lambda e: set_area((e.width, e.height)),
            content=ft.InteractiveViewer(
                ref=viewer, expand=True, max_scale=24, content=ft.GestureDetector(
                    on_tap_up=click, content=ft.Stack(width=area[0] or None, height=area[1] or None, controls=layers)))),
        head])
