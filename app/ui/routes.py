"""Workspace destinations and the navigation entry that owns each page."""
from __future__ import annotations

from .. import edition
from ..i18n import tr

LIBRARY = "library"
VIEWER = "viewer"
EDITOR = "editor"
ARRANGE = "arrange"
DESKTOP = "desktop"
TOOLS = "tools"
TOOL = "tool"
EXTRACT = "extract"
SETTINGS = "settings"

PRIMARY = (LIBRARY, VIEWER, DESKTOP, TOOLS)
FOOT = (SETTINGS,)
STAGE = (VIEWER, EDITOR)  # the two players that can host an arrangement
SECONDARY = (EXTRACT, TOOL)
DESTINATIONS = (LIBRARY, *STAGE, ARRANGE, DESKTOP, TOOLS, *SECONDARY, SETTINGS)


def has_desktop() -> bool:
    return not edition.remote() or edition.android_wallpaper()


def primary() -> tuple[str, ...]:
    return PRIMARY if has_desktop() else (LIBRARY, VIEWER, TOOLS)


def parse(path: str) -> str:
    """Unknown and unavailable destinations go to the library."""
    name = str(path or "").strip("/").split("/")[0]
    if name == DESKTOP and not has_desktop():
        return LIBRARY
    return name if name in DESTINATIONS else LIBRARY


def entry(destination: str) -> str:
    if destination in (*STAGE, ARRANGE):
        return VIEWER
    return TOOLS if destination in SECONDARY else destination


def label(destination: str) -> str:
    return {
        LIBRARY: tr("Library", "资源库", "ライブラリ"),
        VIEWER: tr("Stage", "舞台", "ステージ"),
        DESKTOP: (tr("Wallpaper", "壁纸", "壁紙") if edition.android_wallpaper()
                  else tr("Desktop", "桌面", "デスクトップ")),
        TOOLS: tr("Tools", "工具", "ツール"),
        SETTINGS: tr("Settings", "设置", "設定"),
    }[entry(destination)]
