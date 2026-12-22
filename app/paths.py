"""Where the app reads its own files and writes the user's.

``FUWAMADO_DATA_DIR`` overrides the data folder (tests, screenshots, smoke runs, the server edition).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Fuwamado"
ROOT = Path(__file__).resolve().parent.parent  # the project, or the unpacked app in a build


def app_data_dir() -> Path:
    override = os.environ.get("FUWAMADO_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_NAME


def temp_dir() -> Path:
    """Emptied when the app starts. In the browser edition it is not written to the browser's storage."""
    return Path(os.environ.get("FUWAMADO_TEMP_DIR") or app_data_dir() / "temp")


def received_dir() -> Path:
    """Model folders the user sent to a server or browser edition; they stay until removed from the library."""
    return app_data_dir() / "models"


def is_packaged() -> bool:
    """True inside an app made by ``flet build`` (its runtime sets ``FLET_PLATFORM``) and in the browser edition."""
    return bool(os.environ.get("FLET_PLATFORM")) or sys.platform == "emscripten"


def bundled_spine_home() -> Path:
    """The Spine runtimes ``scripts/tools/build.py`` puts into a build."""
    return ROOT / "native" / "spine"


def live2d_home() -> Path:
    """Where a packaged app looks for the Live2D runtime its user installed.

    It lives in the user's data, not in the app: every user accepts Live2D's
    agreements personally, so a build never contains it.
    """
    return app_data_dir() / "live2d"
