"""Destinations of the shell, without a UI framework."""
from __future__ import annotations

from ..i18n import tr

LIBRARY = "library"
VIEWER = "viewer"
SETTINGS = "settings"

PRIMARY = (LIBRARY, VIEWER)
FOOT = (SETTINGS,)
DESTINATIONS = PRIMARY + FOOT


def parse(path: str) -> str:
    """``/settings`` or ``settings`` → the destination; anything unknown is the library."""
    name = str(path or "").strip("/").split("/", 1)[0]
    return name if name in DESTINATIONS else LIBRARY


def label(destination: str) -> str:
    return {
        LIBRARY: tr("Library", "资源库", "ライブラリ"),
        VIEWER: tr("Preview", "预览", "プレビュー"),
        SETTINGS: tr("Settings", "设置", "設定"),
    }[destination]
