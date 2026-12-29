"""The system's file manager and the programs files open with."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from ...presentation.desktop_map import Box


def workarea(window) -> Box | None:
    """Monitor work area as reported by the native wallpaper or Windows backend."""
    if area := getattr(getattr(window, "_surface", None), "workarea", None):
        return Box.edges(*area)
    return None


def displays() -> tuple[Box, ...]:
    """Read only work areas, in the coordinates used by the native player."""
    if sys.platform == "win32":
        try:
            import win32api
        except ImportError:
            return ()  # portable environments can still report the active pet's own work area
        try:
            return tuple(Box.edges(*win32api.GetMonitorInfo(monitor)["Work"])
                         for monitor, _, _ in win32api.EnumDisplayMonitors())
        except (win32api.error, OSError, ValueError, KeyError):
            return ()  # a monitor may have disconnected during enumeration
    if sys.platform == "darwin":
        try:
            from flet_anim.pet._macos import _api

            return tuple(Box.edges(*area) for area in _api().screens())
        except (ImportError, AttributeError, RuntimeError, OSError):
            pass
    return ()


def reveal(path: Path) -> None:
    """Open a folder, or the folder of a file with the file selected where the system can."""
    path = path.expanduser()
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist")
    if sys.platform == "darwin":
        subprocess.Popen(["open", *([] if path.is_dir() else ["-R"]), str(path)])
    elif sys.platform == "win32":
        subprocess.Popen(["explorer", str(path)] if path.is_dir() else ["explorer", "/select,", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])


def open_with(path: Path, program: str | Path | None = None) -> None:
    """Open a file with ``program`` or with what the system uses for it."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", *(["-a", str(program)] if program else []), str(path)])
    elif program:
        subprocess.Popen([str(program), str(path)])
    elif sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(path)])
