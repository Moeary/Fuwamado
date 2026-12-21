"""The one place the interface picks icons: pages ask by meaning (a test enforces it).

Outlined at rest, filled (``_ROUNDED``) while selected or on.
"""
from __future__ import annotations

from dataclasses import dataclass

import flet as ft

_I = ft.Icons


@dataclass(frozen=True)
class IconPair:
    rest: ft.IconData
    active: ft.IconData

    def pick(self, active: bool) -> ft.IconData:
        return self.active if active else self.rest


class NavIcon:
    LIBRARY = IconPair(_I.GRID_VIEW_OUTLINED, _I.GRID_VIEW_ROUNDED)
    VIEWER = IconPair(_I.ANIMATION_OUTLINED, _I.ANIMATION_ROUNDED)
    SETTINGS = IconPair(_I.SETTINGS_OUTLINED, _I.SETTINGS_ROUNDED)


class StateIcon:
    FAVORITE = IconPair(_I.FAVORITE_BORDER_ROUNDED, _I.FAVORITE_ROUNDED)
    RAIL = IconPair(_I.MENU_ROUNDED, _I.MENU_OPEN_ROUNDED)
    PLAY_PAUSE = IconPair(_I.PLAY_ARROW_ROUNDED, _I.PAUSE_ROUNDED)
    PANEL = IconPair(_I.VIEW_SIDEBAR_OUTLINED, _I.VIEW_SIDEBAR_ROUNDED)
    FOLLOW = IconPair(_I.VISIBILITY_OUTLINED, _I.VISIBILITY_ROUNDED)


class AppIcon:
    ADD_FOLDER = _I.CREATE_NEW_FOLDER_OUTLINED
    FOLDER = _I.FOLDER_OUTLINED
    OPEN_FILE = _I.FILE_OPEN_OUTLINED
    RESCAN = _I.REFRESH_ROUNDED
    REMOVE = _I.CLOSE_ROUNDED
    SEARCH = _I.SEARCH_ROUNDED
    SORT = _I.SORT_ROUNDED
    MORE = _I.MORE_VERT_ROUNDED
    REPLAY = _I.REPLAY_ROUNDED
    ZOOM_IN = _I.ZOOM_IN_ROUNDED
    ZOOM_OUT = _I.ZOOM_OUT_ROUNDED
    FIT = _I.FIT_SCREEN_OUTLINED
    MIRROR = _I.FLIP_ROUNDED
    BACKDROP = _I.WALLPAPER_ROUNDED
    CAPTURE = _I.PHOTO_CAMERA_OUTLINED
    MODEL = _I.FACE_RETOUCHING_NATURAL_OUTLINED
    NO_PICTURE = _I.HIDE_IMAGE_OUTLINED
    SUCCESS = _I.CHECK_CIRCLE_OUTLINE_ROUNDED
    WARNING = _I.WARNING_AMBER_ROUNDED
    ERROR = _I.ERROR_OUTLINE_ROUNDED
    INFO = _I.INFO_OUTLINE_ROUNDED
