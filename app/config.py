"""Small global preferences in ``config.json`. The library and playback data live in SQLite.

``app_config.get(key)`` returns the saved value when it has the type of the
default in ``DEFAULTS``, the default otherwise, so a damaged or older file
never breaks the start.  Unknown keys are kept for newer versions.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from . import edition
from .paths import app_data_dir

_log = logging.getLogger(__name__)

THEME_MODES = ("auto", "light", "dark")
LANGUAGES = ("zh", "en", "ja")
TEXT_SCALES = (0.9, 1.0, 1.1, 1.2)
RENDER_FPS = (24, 30, 60)
RENDER_SCALES = (1.0, 1.5, 2.0)
BACKDROPS = ("theme", "checker", "black", "white", "green", "custom")

DEFAULTS: dict[str, Any] = {
    "language": "zh",
    "theme_mode": "auto",
    "text_scale": 1.0,
    "library_sort": "name",
    "restore_desktop": False,
    "keep_running": False,
    "desktop_hotkey": False,
    "pause_fullscreen": False,
    "battery_saver": False,
    "remember_playback": True,
    "render_fps": 60,
    "render_scale": 1.5,  # 2.0 halves the frame rate of a full-size stage (measured on an M5)
    "backdrop": "theme",
    "backdrop_color": "#7F8FA6",  # the "custom" one
    "filmstrip": False,
    "react_to_clicks": True,
    "follow_pointer": True,  # Live2D, like the three below
    "auto_blink": True,
    "auto_breath": True,
    "physics": True,
    "inspector_width": 320,
    "sheet_height": 300,  # the panel below the stage in a narrow window
    "panel_open": True,  # there
    "export_dir": "",
    # the editor
    "timeline_open": True,
    "recovery": True,
    "recovery_interval": 60,  # seconds
    "recovery_keep": 3,  # points per opened model
    "shortcuts": {},  # only what the user changed
    # app/studio: results and optional programs; empty means the default place or an automatic search
    "output_root": "",
    "textures_only": False,
    "convert_after_extract": False,
    "convert_target": "3.8.75",
    "convert_format": "json",
    "convert_project": False,
    "steam_path": "",
    "mod_recent": [],  # ViewerEX projects, the last one first
    "mcp_transport": "streamable-http",
    "mcp_port": 8765,
    "mcp_workspace": "",
    "tool_archive": "",
    "tool_assetstudio": "",
    "tool_cubism_core": "",
    "tool_ffmpeg": "",
    "tool_photoshop": "",
    "tool_spine_editor": "",
    "tool_image_viewer": "",
}
if edition.current() == edition.SERVER:  # every frame is compressed and sent over the network
    DEFAULTS.update(render_fps=30, render_scale=1.0)
elif edition.in_browser():
    DEFAULTS.update(render_fps=30)

# Values a key may hold; anything else falls back to the default.
CHOICES: dict[str, tuple] = {
    "language": LANGUAGES,
    "theme_mode": THEME_MODES,
    "library_sort": ("name", "recent", "added", "frequent"),
    "text_scale": TEXT_SCALES,
    "render_fps": RENDER_FPS,
    "render_scale": RENDER_SCALES,
    "backdrop": BACKDROPS,
    "convert_format": ("json", "skel"),
    "mcp_transport": ("streamable-http", "stdio"),
}


class Settings:
    def __init__(self, path: Path | None = None):
        self._path = path
        self._lock = threading.RLock()
        self._values: dict[str, Any] | None = None

    @property
    def path(self) -> Path:
        return self._path or app_data_dir() / "config.json"

    def _load(self) -> dict[str, Any]:
        if self._values is None:
            source = self.path
            legacy = source.with_name("settings.json")
            if source.name == "config.json" and not source.exists() and legacy.is_file():
                source = legacy
            try:
                data = json.loads(source.read_text(encoding="utf-8-sig"))
                self._values = data if isinstance(data, dict) else {}
                if source != self.path and isinstance(data, dict):
                    self._save()  # the old file remains usable by the previous release
            except FileNotFoundError:
                self._values = {}
            except (OSError, ValueError):
                _log.warning("Could not read %s, using the defaults", source, exc_info=True)
                self._values = {}
        return self._values

    def get(self, key: str) -> Any:
        default = DEFAULTS[key]
        with self._lock:
            value = self._load().get(key, default)
        if isinstance(default, float) and type(value) is int:
            value = float(value)
        if type(value) is not type(default) or (key in CHOICES and value not in CHOICES[key]):
            return default
        return value

    def set(self, key: str, value: Any) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        if key in CHOICES and value not in CHOICES[key]:
            raise ValueError(f"{key} cannot be {value!r}")
        with self._lock:
            values = self._load()
            if values.get(key, DEFAULTS[key]) == value:
                return
            values[key] = value
            self._save()

    def migrated(self, key: str, expected) -> None:
        """Remove a legacy preference only after the same content has been committed to SQLite."""
        with self._lock:
            values = self._load()
            if key in values and values[key] == expected:
                del values[key]
                self._save()

    def _save(self) -> None:
        """Written beside the file and moved over it, so a crash never leaves half a file."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.path.parent, prefix=".config-") as folder:
                part = Path(folder) / "config.json"
                part.write_text(json.dumps(self._values, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                os.replace(part, self.path)
        except OSError:
            _log.warning("Could not save %s", self.path, exc_info=True)


app_config = Settings()
