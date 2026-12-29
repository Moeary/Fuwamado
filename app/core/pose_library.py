"""Portable base poses. Numbers and rig IDs only, no model files or render programs."""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

from . import recipes
from .models import LIVE2D, SPINE

FORMAT = "Fuwamado.Poses"
MAX_POSES = 128
MAX_ITEMS = 4096


def location(folder, kind, origin):
    name = hashlib.sha256(f"{kind}/{origin}".encode()).hexdigest()
    return folder / "poses" / (name + ".json")


def _label(text, length):
    return isinstance(text, str) and text.strip() and len(text) <= length and all(ord(c) >= 32 for c in text)


@dataclass(frozen=True)
class Pose:
    name: str
    rows: tuple[tuple[str, tuple[float, ...]], ...]

    def check(self, kind):
        if not _label(self.name, 128) or not 0 < len(self.rows) <= MAX_ITEMS or len(dict(self.rows)) != len(self.rows):
            raise ValueError("Invalid or empty pose.")
        for name, values in self.rows:
            if not _label(name, 512) or len(values) != (1 if kind == LIVE2D else 7):
                raise ValueError("Invalid pose channel.")
            if any(type(v) not in (int, float) or abs(v) > 1e7 or not math.isfinite(v) for v in values):
                raise ValueError("Pose values must be finite.")
        return self

    def subset(self, identifiers):
        return Pose(self.name, tuple((k, v) for k, v in self.rows if k in identifiers))


@dataclass(frozen=True)
class Book:
    kind: str
    poses: tuple[Pose, ...] = ()

    def check(self):
        if self.kind not in (LIVE2D, SPINE) or len(self.poses) > MAX_POSES:
            raise ValueError("Invalid pose library.")
        for pose in self.poses:
            pose.check(self.kind)
        if len(set(p.name for p in self.poses)) != len(self.poses):
            raise ValueError("Duplicate pose name.")
        return self

    def add(self, pose):
        return Book(self.kind, (*self.poses, pose)).check()

    def without(self, index):
        return Book(self.kind, self.poses[:index] + self.poses[index + 1:])

    def merge(self, other):
        if other.kind != self.kind:
            raise ValueError("Import a pose library for the same model type.")
        result = self
        for p in other.poses:
            name = p.name
            names = {pose.name for pose in result.poses}
            if name in names:
                name = next(f"{name[:120]} ({i})" for i in range(2, len(names) + 3) if f"{name[:120]} ({i})" not in names)
            result = result.add(Pose(name, p.rows))
        return result

    def data(self):
        self.check()
        return {"format": FORMAT, "version": 1, "kind": self.kind,
                "poses": [{"name": p.name, "rows": [[k, list(v)] for k, v in p.rows]} for p in self.poses]}

    def save(self, path):
        recipes.save(path, self.data())

    @classmethod
    def load(cls, path):
        return cls.read(recipes.read(path))

    @classmethod
    def read(cls, data):
        try:
            if (not isinstance(data, dict) or data["format"] != FORMAT or type(data["version"]) is not int
                    or data["version"] != 1 or not isinstance(data["poses"], list)):
                raise ValueError("Not a pose library.")
            poses = []
            for row in data["poses"]:
                if not isinstance(row["rows"], list):
                    raise ValueError("Invalid pose data.")
                poses.append(Pose(row["name"], tuple((k, tuple(v)) for k, v in row["rows"])))
            return cls(data["kind"], tuple(poses)).check()
        except (KeyError, TypeError, RecursionError, OverflowError) as exc:
            raise ValueError("Invalid pose library.") from exc
