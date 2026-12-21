"""The system's file manager and the programs files open with."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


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
