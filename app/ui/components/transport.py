"""The speed and in/out controls shared by the preview and the editor."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ...presentation.playback import SPEEDS
from ..theme import text_style
from ..tokens import TYPE, Space
from .form import hint
from .range_dialog import show_range


def speed_menu(store, *, disabled: bool = False, brief: bool = False) -> ft.Control:
    state = store.state
    items = [ft.PopupMenuItem(content=f"{s:g}×", checked=s == state.speed, on_click=lambda _e, s=s: store.set_speed(s))
             for s in SPEEDS]
    items += [
        ft.PopupMenuItem(),
        ft.PopupMenuItem(content=hint(tr("Set an exact range", "精确选段", "範囲を指定"), "edit_range"),
                         disabled=not store.seekable, on_click=lambda _e: show_range(store)),
        ft.PopupMenuItem(content=hint(tr("Range starts here", "区间从此处开始", "ここから再生"), "mark_in"),
                         disabled=not store.seekable, on_click=lambda _e: store.mark_range(True)),
        ft.PopupMenuItem(content=hint(tr("Range ends here", "区间到此处结束", "ここまで再生"), "mark_out"),
                         disabled=not store.seekable, on_click=lambda _e: store.mark_range(False)),
        ft.PopupMenuItem(content=hint(tr("Clear range", "取消区间", "範囲を解除"), "clear_range"),
                         disabled=state.play_range is None, on_click=lambda _e: store.clear_range())]
    label = f"{state.speed:g}×"
    tip = tr("Speed and range", "播放速度与区间", "速度と範囲")
    if state.play_range:
        marks = f"{state.play_range[0]:.2f}–{state.play_range[1]:.2f}"
        tip += " · " + marks
        items.insert(0, ft.PopupMenuItem(disabled=True, content="I – O    " + marks + " s"))
        label += " •" if brief else "  " + marks
    return ft.PopupMenuButton(disabled=disabled, tooltip=tip,
                              items=items, content=ft.Container(padding=Space.SM, content=ft.Text(label, style=text_style(TYPE.label))))
