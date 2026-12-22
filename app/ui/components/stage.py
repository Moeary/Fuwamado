"""What the preview's and the editor's stage are made of: the background, the model and its zoom buttons."""
from __future__ import annotations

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
    def pick(name: str) -> None:
        if name == "custom":
            show_color(shell, app_config.get("backdrop_color"), lambda color: shell.set_backdrop(name, color))
        else:
            shell.set_backdrop(name)

    return ft.PopupMenuButton(
        icon=AppIcon.BACKDROP, tooltip=tr("Background", "背景", "背景"),
        items=[ft.PopupMenuItem(content=backdrop_label(b), checked=b == state.backdrop,
                                on_click=lambda _e, b=b: pick(b)) for b in BACKDROPS])


def scroll_zoom(store) -> Callable[[ft.ScrollEvent], None]:
    def on_scroll(event: ft.ScrollEvent) -> None:
        at = event.local_position
        store.zoom(math.exp(-event.scroll_delta.y * WHEEL), (at.x, at.y))

    return on_scroll


def player_layer(store) -> ft.Control:
    # In a list: for a control kept across renders Flet 1.1.4 renews the parent only there, not in
    # ``content``; with the old parent collected the player would lose its page and stop.
    return ft.Stack([store.player], expand=True, alignment=ft.Alignment.CENTER, scale=store.state.stretch)


def player_layers(store) -> list[ft.Control]:
    """Like ``player_layer`` for the editor's two places for a player."""
    return [ft.Stack([p] if p is not None else [], expand=True, alignment=ft.Alignment.CENTER, scale=store.stretch_of(p)) for p in store.players]


def zoom_buttons(store, *, disabled: bool = False) -> list[ft.Control]:
    def button(icon, tip: str, action) -> ft.Control:
        return ft.IconButton(icon=icon, tooltip=tip, disabled=disabled, on_click=lambda _e: action())

    return [
        button(AppIcon.ZOOM_OUT, tr("Zoom out", "缩小", "縮小"), lambda: store.zoom(1 / STEP)),
        ft.Text(f"{store.state.zoom}%", width=Size.TOUCH_TARGET, text_align=ft.TextAlign.CENTER, style=text_style(TYPE.meta)),
        button(AppIcon.ZOOM_IN, tr("Zoom in", "放大", "拡大"), lambda: store.zoom(STEP)),
        button(AppIcon.FIT, tr("Fit (double-click)", "复位（双击画面）", "全体表示（ダブルクリック）"), store.fit),
    ]
