"""Detached slot-order edits. A drag, retiming or folder operation is one draft step."""
from __future__ import annotations

import math

from ..studio import spine_order as order
from ..studio.animation_editing import AnimationEditingError
from ..studio.editor_session import clone_json

EPS = 1e-6


class Draft:
    def __init__(self, session, animation, seconds):
        self.animation = animation
        self.original = self.setup = session.draw_order_at(None, 0.)
        self.version = session.project.version
        self.duration = session.duration(animation) if animation else 0.
        source = session.project._animation(animation) if animation else {}
        self.data = clone_json({field: source[field] for field in order.TRACKS if field in source})
        self.start = clone_json(self.data)
        self.lane = -1
        self.time = seconds if animation else 0.
        self.undo, self.redo = [], []

    @property
    def dirty(self):
        return self.data != self.start or self.setup != self.original

    @property
    def groups(self):
        return order.folders(self.data)

    @property
    def base(self):
        return self.groups[self.lane]["slots"] if self.lane >= 0 else self.setup

    @property
    def keys(self):
        return self.groups[self.lane]["keys"] if self.lane >= 0 else self.data.get(order.field(self.data), [])

    @property
    def here(self):
        return next((k for k in self.keys if abs(k.get("time", 0.) - self.time) <= EPS), None)

    @property
    def current(self):
        return order.at(self.keys, self.base, self.time)

    def _snapshot(self):
        return self.time, self.lane, self.setup, clone_json(self.data)

    def history(self, redo=False):
        left, right = (self.redo, self.undo) if redo else (self.undo, self.redo)
        if left:
            right.append(self._snapshot())
            self.time, self.lane, self.setup, self.data = left.pop()

    def edit(self, action, *args):
        previous = self._snapshot()
        try:
            action(*args)
            order.validate(self.data, self.setup, self.version)
        except Exception:
            self.time, self.lane, self.setup, self.data = previous
            raise
        if (self.setup, self.data) != previous[2:]:
            self.undo.append(previous)
            del self.undo[:-40]
            self.redo.clear()

    def jump(self, seconds):
        if not math.isfinite(seconds) or not 0 <= seconds <= self.duration:
            raise AnimationEditingError("Choose a time within this motion.")
        self.time = next((k.get("time", 0.) for k in self.keys if abs(k.get("time", 0.) - seconds) <= EPS), seconds)

    def _store(self, frames):
        frames = sorted(frames, key=lambda k: k.get("time", 0.))
        if self.lane >= 0:
            if not frames:
                raise AnimationEditingError("A folder needs one key. Remove the folder to release its slots.")
            self.groups[self.lane]["keys"] = frames
        elif frames:
            self.data[order.field(self.data)] = frames
        else:
            self.data.pop(order.field(self.data), None)

    def key(self, slots):
        offsets = order.encode_draw_order(slots, self.base)
        if not self.animation:
            self.setup = list(slots)
            return
        target = self.here
        key = {**(target or {}), "time": self.time, "offsets": offsets}
        self._store([*(k for k in self.keys if k is not target), key])

    def move(self, selected, target):
        """Move a contiguous block or a sparse selection in front-to-back screen order."""
        sequence = self.current[::-1]
        chosen = set(selected)
        moving = [s for s in sequence if s in chosen]
        if not moving:
            return
        rest = [s for s in sequence if s not in chosen]
        target = max(0, min(len(rest), target))
        self.key((rest[:target] + moving + rest[target:])[::-1])

    def remove(self):
        selected = self.here
        if selected is not None:
            self._store([k for k in self.keys if k is not selected])

    def shift(self, seconds, copy=False):
        current = self.here
        if current is None:
            raise AnimationEditingError("Select a draw order key first.")
        if any(abs(k.get("time", 0.) - seconds) <= EPS for k in self.keys):
            raise AnimationEditingError("A draw order key already exists here.")
        self.jump(seconds)
        keys = [k for k in self.keys if copy or k is not current]
        self._store([*keys, {**clone_json(current), "time": self.time}])

    def create_folder(self, selected):
        if not self.animation or not self.version.startswith("4.3."):
            raise AnimationEditingError("Draw order folders require a Spine 4.3 animation.")
        chosen = set(selected)
        if len(chosen) < 2 or not chosen.issubset(self.setup):
            raise AnimationEditingError("Select at least two slots.")
        if any(chosen.intersection(g["slots"]) for g in self.groups):
            raise AnimationEditingError("A selected slot is already in a folder.")
        slots = [s for s in order.at(self.data.get(order.field(self.data), []), self.setup, self.time) if s in chosen]
        row = {"slots": slots, "keys": [{"time": self.time}]}
        groups = self.data.setdefault("drawOrderFolder", [])
        if isinstance(groups, dict):
            index = next(i for i in range(1, len(groups) + 2) if f"Group{i}" not in groups)
            groups[f"Group{index}"] = row
        else:
            groups.append(row)
        self.lane = len(groups) - 1

    def release_folder(self):
        if self.lane < 0:
            return
        groups = self.data["drawOrderFolder"]
        groups.pop(list(groups)[self.lane] if isinstance(groups, dict) else self.lane)
        if not groups:
            self.data.pop("drawOrderFolder")
        self.lane = -1

    def apply(self, document):
        if not self.animation:
            order.change_setup(document, self.setup)
            return
        order.validate(self.data, self.setup, self.version)
        source = document["animations"][self.animation]
        for field in order.TRACKS:
            source.pop(field, None)
        source.update(clone_json(self.data))

    def preview(self, session):
        detached = clone_json(session.document)
        self.apply(detached)
        return detached

    def commit(self, session):
        def change():
            self.apply(session.document)
            if self.animation:
                session.project.modified.add(self.animation)
        if self.dirty:
            session._change(change)
