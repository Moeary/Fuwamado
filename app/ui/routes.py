"""Destinations of the shell, without a UI framework.

The rail has three: the library, the stage and the settings.  The stage is one
model, looked at (``VIEWER``) or changed (``EDITOR``).  Extraction and the
tools are opened from where they are needed and lead back there.
"""
from __future__ import annotations

from ..i18n import tr

LIBRARY = "library"
VIEWER = "viewer"
EDITOR = "editor"
EXTRACT = "extract"
TOOLS = "tools"
SETTINGS = "settings"

PRIMARY = (LIBRARY, VIEWER)
FOOT = (SETTINGS,)
STAGE = (VIEWER, EDITOR)
SECONDARY = (EXTRACT, TOOLS)
DESTINATIONS = (LIBRARY, *STAGE, *SECONDARY, SETTINGS)


def parse(path: str) -> str:
    """``/settings`` or ``settings`` → the destination; anything unknown is the library."""
    name = str(path or "").strip("/").split("/", 1)[0]
    return name if name in DESTINATIONS else LIBRARY


def entry(destination: str) -> str:
    """The entry of the rail a destination belongs to."""
    return VIEWER if destination in STAGE else LIBRARY if destination in SECONDARY else destination


def label(destination: str) -> str:
    return {
        LIBRARY: tr("Library", "资源库", "ライブラリ"),
        VIEWER: tr("Stage", "舞台", "ステージ"),
        SETTINGS: tr("Settings", "设置", "設定"),
    }[entry(destination)]
