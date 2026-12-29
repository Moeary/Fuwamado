"""Small, model-independent delivery presets for the two export dialogs."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from pathlib import Path

from ..studio.animation_export import SUFFIXES, VIDEO_QUALITY
from . import recipes
from .animation_render import ExportOptions

FORMAT = "Fuwamado.ExportProfiles"
_COMMON = ("format", "width", "height", "background", "include_scene")
_FORMAT = {
    "pose": ("trim_pose",),
    "sheet": ("sheet_columns", "sheet_padding", "sheet_size"),
    "gif": ("plays", "gif_colors", "gif_threshold"),
    "webp": ("plays", "lossless_webp", "quality"),
    "apng": ("plays",),
    "mp4": ("video_quality",),
    "webm": ("video_quality",),
}


def _fields(fmt):
    if not isinstance(fmt, str) or fmt not in SUFFIXES:
        raise ValueError("Unknown preset format.")
    return (*_COMMON, *(() if fmt == "pose" else ("fps",)), *_FORMAT.get(fmt, ()))


def _check(values):
    if not isinstance(values, dict) or set(values) != set(_fields(values.get("format"))):
        raise ValueError("Invalid preset fields.")
    defaults = ExportOptions()
    for name, value in values.items():
        if name == "fps":
            if type(value) not in (float, int) or not 0 < value <= 1e9 or not math.isfinite(value):
                raise ValueError("Invalid preset frame rate.")
        elif type(value) is not type(getattr(defaults, name)):
            raise ValueError("Invalid preset data type.")
    settings = replace(defaults, **values)
    if (not 16 <= settings.width <= 4096 or not 16 <= settings.height <= 4096
            or settings.background and not re.fullmatch("#[a-fA-F0-9]{6}", settings.background)
            or not 0 <= settings.plays <= 65535 or settings.video_quality not in VIDEO_QUALITY
            or not 2 <= settings.gif_colors <= 256 or not 1 <= settings.gif_threshold <= 255
            or not 0 <= settings.quality <= 100 or settings.sheet_size not in (1024, 2048, 4096, 8192)
            or not 0 <= settings.sheet_padding <= 64 or not 0 <= settings.sheet_columns <= 512):
        raise ValueError("Unsupported preset value.")
    if settings.format == "sheet":
        _ = settings.grid
    return settings


@dataclass(frozen=True)
class Profile:
    name: str
    options: ExportOptions
    keep_view: bool
    linked: bool

    @classmethod
    def capture(cls, name, options, keep_view, linked):
        if (not isinstance(name, str) or not 0 < len(name.strip()) <= 80 or not name.isprintable()
                or type(keep_view) is not bool or type(linked) is not bool):
            raise ValueError("Invalid preset name or flags.")
        values = {k: getattr(options, k) for k in _fields(options.format)}
        return cls(name.strip(), _check(values), keep_view, linked)

    @property
    def still(self):
        return self.options.format == "pose"

    def data(self):
        return {"name": self.name, "keep_view": self.keep_view, "linked": self.linked,
                "options": {k: getattr(self.options, k) for k in _fields(self.options.format)}}

    @classmethod
    def read(cls, data):
        if not isinstance(data, dict) or set(data) != {"name", "keep_view", "linked", "options"}:
            raise ValueError("Invalid export preset.")
        return cls.capture(data["name"], _check(data["options"]), data["keep_view"], data["linked"])

    def apply(self, previous, aspect):
        """Preserve the current motion, play rate, audio, scene assets and pose."""
        if self.still != (previous.format == "pose"):
            raise ValueError("Choose a preset for this export type.")
        values = self.data()["options"]
        if self.linked:
            if not math.isfinite(aspect) or aspect <= 0:
                raise ValueError("Invalid stage aspect ratio.")
            side = max(values["width"], values["height"])
            if aspect >= 1:
                values.update(width=side, height=round(side / aspect))
            else:
                values.update(height=side, width=round(side * aspect))
        return replace(previous, **values)


@dataclass(frozen=True)
class Profiles:
    entries: tuple[Profile, ...] = ()

    def add(self, item):
        if len(self.entries) >= 128:
            raise ValueError("Keep up to 128 export presets.")
        names = {p.name.casefold() for p in self.entries if p.still == item.still}
        label = item.name
        n = 1
        while label.casefold() in names:
            n += 1
            label = f"{item.name[:72]} ({n})"
        return Profiles((*self.entries, replace(item, name=label)))

    def merge(self, other):
        result = self
        for item in other.entries:
            if item not in result.entries:
                result = result.add(item)
        return result

    @classmethod
    def load(cls, path: Path):
        return cls.read(recipes.read(path))

    @classmethod
    def read(cls, data):
        if (not isinstance(data, dict) or data.get("format") != FORMAT or type(data.get("version")) is not int
                or data["version"] != 1 or not isinstance(data.get("profiles"), list)):
            raise ValueError("Invalid export preset library.")
        result = cls()
        for item in data["profiles"]:
            result = result.add(Profile.read(item))
        return result

    def data(self):
        return {"format": FORMAT, "version": 1, "profiles": [p.data() for p in self.entries]}

    def save(self, path):
        recipes.save(path, self.data())

    @classmethod
    def local(cls, db, path):
        if db is None:
            return cls.load(path) if path.exists() else cls()
        if (data := db.collection("export_profiles")) is not None:
            return cls.read(data)
        book = cls.load(path) if path.exists() else cls()
        if db.put_collection("export_profiles", book.data(), expected=None):
            return book
        return cls.read(db.collection("export_profiles"))
