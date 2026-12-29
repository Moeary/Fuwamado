"""A stage and its panel: beside it, or as a sheet below where there is no room.

Both are placed by position in the same ``Stack``.  A player that moved to
another part of the page would start again, so crossing a breakpoint must only
change numbers.
"""
from __future__ import annotations

from collections.abc import Callable

import flet as ft

from ...config import app_config
from ...i18n import tr
from ..layout import StageSpace
from ..stores.app_state import use_shell
from ..theme import palette_for
from ..tokens import Radius, Size, Space
from .split_handle import SplitHandle


def use_workbench() -> tuple[Callable[[ft.Control, ft.Control, bool], ft.Control], StageSpace]:
    """``workbench(stage, panel, visible)``; a hook, so call it on every render of the page."""
    shell = use_shell()
    width, set_width = ft.use_state(float(app_config.get("inspector_width")))
    height, set_height = ft.use_state(float(app_config.get("sheet_height")))
    dragged = ft.use_ref((width, height))

    def build(stage: ft.Control, panel: ft.Control, visible: bool = True) -> ft.Control:
        view = shell.state.layout
        if view.side_panel:
            wide = view.inspector_width(width)

            def drag(dx: float) -> None:
                dragged.current = view.inspector_width(dragged.current[0] - dx), dragged.current[1]
                set_width(dragged.current[0])

            places = ({"right": wide + Space.SM if visible else 0, "bottom": 0},
                      {"right": wide, "top": 0, "bottom": 0, "width": Space.SM}, {"right": 0, "top": 0, "bottom": 0, "width": wide})
            handle: ft.Control = SplitHandle(drag, lambda: app_config.set("inspector_width", int(dragged.current[0])), width=Space.SM)
            opened = visible
        else:
            tall = view.sheet_height(height) if shell.state.panel_open else 0.0
            opened = visible and tall > 0

            def pull(dy: float) -> None:
                dragged.current = dragged.current[0], view.sheet_height((dragged.current[1] if tall else 0) - dy)
                set_height(dragged.current[1])

            places = ({"right": 0, "bottom": tall + Size.SHEET_HANDLE if visible else 0},
                      {"left": 0, "right": 0, "bottom": tall, "height": Size.SHEET_HANDLE}, {"left": 0, "right": 0, "bottom": 0, "height": tall})
            handle = _sheet_handle(shell, pull, lambda: app_config.set("sheet_height", int(dragged.current[1])))
        return ft.Stack(expand=True, controls=[
            ft.Container(left=0, top=0, content=stage, **places[0]),
            ft.Container(content=handle, visible=visible, **places[1]),
            ft.Container(content=panel, visible=opened, **places[2])])

    view = shell.state.layout
    occupied = view.inspector_width(width) + Space.SM if view.side_panel else 0
    return build, StageSpace(view.content_width - occupied)


def _sheet_handle(shell, on_pull: Callable[[float], None], on_end: Callable[[], None]) -> ft.Control:
    palette = palette_for(shell.page)
    opened = shell.state.panel_open
    return ft.GestureDetector(
        mouse_cursor=ft.MouseCursor.RESIZE_UP_DOWN, drag_interval=16, on_tap=lambda _e: shell.show_panel(not opened),
        on_vertical_drag_update=lambda e: on_pull(e.local_delta.y if e.local_delta else 0.0) if opened else None,
        on_vertical_drag_end=lambda _e: on_end() if opened else shell.show_panel(True),
        content=ft.Container(
            bgcolor=palette.surface, border=ft.Border.only(top=ft.BorderSide(1, palette.outline_variant)), alignment=ft.Alignment.CENTER,
            tooltip=tr("Hide the panel, or drag to resize it", "收起面板，或拖动调整高度", "パネルを閉じる／ドラッグで高さを変更") if opened else
            tr("Show the panel", "展开面板", "パネルを表示"),
            content=ft.Container(width=40, height=4, border_radius=Radius.FULL, bgcolor=palette.outline)))


@ft.component
def Pair(first: ft.Control, second: ft.Control | None):
    """The model and its texture: side by side, or one above the other in an upright space.

    This component also renders on its own, with the same ``first``: that has to
    stand in a list of controls, or Flet loses its parent and the player's page.
    """
    size, set_size = ft.use_state((0.0, 0.0))
    width, height = size
    upright = height > width
    half = (height if upright else width) / 2 if second is not None else 0
    controls: list[ft.Control] = [ft.Column([first], spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, left=0, top=0,
                                            right=0 if upright else half, bottom=half if upright else 0)]
    if second is not None and half:
        controls.append(ft.Container(right=0, bottom=0, content=second, **({"left": 0, "height": half} if upright else {"top": 0, "width": half - 1})))
    return ft.Stack(expand=True, controls=controls, on_size_change=lambda e: set_size((e.width, e.height)))
