"""Destinations of the shell, without a UI framework."""
from __future__ import annotations

from ..i18n import tr

LIBRARY = "library"
VIEWER = "viewer"
EDITOR = "editor"
EXTRACT = "extract"
TOOLS = "tools"
SETTINGS = "settings"

PRIMARY = (LIBRARY, VIEWER, EDITOR, EXTRACT, TOOLS)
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
        EDITOR: tr("Edit", "编辑", "編集"),
        EXTRACT: tr("Extract", "解包", "展開"),
        TOOLS: tr("Tools", "工具", "ツール"),
        SETTINGS: tr("Settings", "设置", "設定"),
    }[destination]
