"""What the preview's and the editor's stage are made of: the background, the model and its zoom buttons."""
from __future__ import annotations

import asyncio
import io
import math
from collections.abc import Callable
from functools import cache

import flet as ft
from PIL import Image

from ...config import BACKDROPS, app_config
from ...i18n import tr
from ...presentation.viewport import STEP
from ..icons import AppIcon
from ..theme import palette_for, text_style
from ..tokens import CHECKER, PICTURE_GROUNDS, TYPE, Size
from .color_dialog import show_color
from .form import hint

WHEEL = 0.0015  # zoom per logical pixel scrolled
CHECK = 12  # logical pixels per square


def backdrop_label(name: str) -> str:
    return {
        "theme": tr("Theme", "跟随主题", "テーマ"),
        "checker": tr("Checkerboard", "棋盘格", "市松模様"),
        "black": tr("Black", "黑色", "黒"),
        "white": tr("White", "白色", "白"),
        "green": tr("Green screen", "绿幕", "グリーンバック"),
        "custom": tr("Own colour…", "自定义颜色…", "色を選ぶ…"),
    }[name]


@cache
def _checker_tile() -> bytes:
    light, dark = CHECKER
    tile = Image.new("RGB", (2 * CHECK, 2 * CHECK), light)
    tile.paste(dark, (0, 0, CHECK, CHECK))
    tile.paste(dark, (CHECK, CHECK, 2 * CHECK, 2 * CHECK))
    data = io.BytesIO()
    tile.save(data, "PNG")
    return data.getvalue()


def backdrop(shell, name: str) -> dict:
    if name == "checker":
        return {"image": ft.DecorationImage(src=_checker_tile(), repeat=ft.ImageRepeat.REPEAT)}
    if name == "custom":
        return {"bgcolor": app_config.get("backdrop_color")}
    return {"bgcolor": PICTURE_GROUNDS.get(name, palette_for(shell.page).lowest)}


def backdrop_menu(shell, state) -> ft.Control:
    from .scene_dialog import scene_item

    def pick(name: str) -> None:
        if name == "custom":
            show_color(shell, app_config.get("backdrop_color"), lambda color: shell.set_backdrop(name, color))
        else:
            shell.set_backdrop(name)

    return ft.PopupMenuButton(
        icon=AppIcon.BACKDROP, tooltip=tr("Background", "背景", "背景"),
        items=[ft.PopupMenuItem(content=backdrop_label(b), checked=b == state.backdrop,
                                on_click=lambda _e, b=b: pick(b)) for b in BACKDROPS]
              + ([ft.PopupMenuItem(), scene_item(shell, state)] if state is shell.viewer.state or state is shell.editor.state else []))


def scroll_zoom(store) -> Callable[[ft.ScrollEvent], None]:
    def on_scroll(event: ft.ScrollEvent) -> None:
        at = event.local_position
        store.zoom(math.exp(max(-6, min(6, -event.scroll_delta.y * WHEEL))), (at.x, at.y))

    return on_scroll


def stage_gestures(store) -> dict:
    gesture = store.gesture
    return dict(on_scroll=scroll_zoom(store),
                on_scale_start=lambda e: gesture.start(e.local_focal_point.x, e.local_focal_point.y, e.pointer_count),
                on_scale_update=lambda e: gesture.move(e.local_focal_point.x, e.local_focal_point.y, e.pointer_count, e.scale),
                on_scale_end=lambda e: gesture.end(e.pointer_count))


def player_layer(store) -> ft.Control:
    # In a list: for a control kept across renders Flet 1.1.4 renews the parent only there, not in
    # ``content``; with the old parent collected the player would lose its page and stop.
    return ft.Stack([store.player], expand=True, alignment=ft.Alignment.CENTER, scale=store.state.stretch)


def player_layers(store) -> list[ft.Control]:
    """Like ``player_layer`` for the editor's two places for a player."""
    return [ft.Stack([p] if p is not None else [], expand=True, alignment=ft.Alignment.CENTER, scale=store.stretch_of(p)) for p in store.players]


@ft.component
def _MovingZoom(store):
    value, set_value = ft.use_state(round(store.view.zoom * 100))

    async def update():
        last = value
        while store.player is not None:
            zoom = round(store.view.zoom * 100)
            if zoom != last:
                set_value(zoom)
                last = zoom
            await asyncio.sleep(.1)

    ft.use_effect(update, [store.player])
    return ft.Text(f"{value}%", width=Size.TOUCH_TARGET, text_align=ft.TextAlign.CENTER, style=text_style(TYPE.meta))


def zoom_buttons(store, *, disabled: bool = False, brief: bool = False) -> list[ft.Control]:
    def button(icon, tip: str, action) -> ft.Control:
        return ft.IconButton(icon=icon, tooltip=tip, disabled=disabled, on_click=lambda _e: action())

    moving = getattr(store.state, "camera_active", False) or (
        getattr(store.state, "playing", False) and bool(store.camera.track()))
    label = _MovingZoom(store) if moving else ft.Text(f"{store.state.zoom}%", width=Size.TOUCH_TARGET,
                                                    text_align=ft.TextAlign.CENTER, style=text_style(TYPE.meta))
    focus = hint(tr("Frame selection", "聚焦选中对象", "選択範囲を表示"), "zoom_focus")
    if brief:
        return [ft.PopupMenuButton(tooltip=tr("Zoom", "缩放", "倍率"), disabled=disabled,
                content=ft.Container(width=58, alignment=ft.Alignment.CENTER, content=label),
                items=[ft.PopupMenuItem(content=label, icon=icon, on_click=lambda _e, fn=action: fn()) for icon, label, action in [
                    (AppIcon.FOCUS, focus, store.focus_selection),
                    (AppIcon.FIT, tr("Fit", "复位", "全体表示"), store.fit),
                    (AppIcon.ZOOM_IN, tr("Zoom in", "放大", "拡大"), lambda: store.zoom(STEP)),
                    (AppIcon.ZOOM_OUT, tr("Zoom out", "缩小", "縮小"), lambda: store.zoom(1 / STEP))]])]
    return [
        button(AppIcon.ZOOM_OUT, tr("Zoom out", "缩小", "縮小"), lambda: store.zoom(1 / STEP)),
        label,
        button(AppIcon.ZOOM_IN, tr("Zoom in", "放大", "拡大"), lambda: store.zoom(STEP)),
        button(AppIcon.FIT, hint(tr("Fit", "复位", "全体表示"), "zoom_fit"), store.fit),
        button(AppIcon.FOCUS, focus, store.focus_selection),
    ]
