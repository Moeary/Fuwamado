"""Pending color edits and portable per-model palettes."""
from __future__ import annotations

from ..studio import live2d_colors as paint
from ..studio.animation_editing import AnimationEditingError

FORMAT = "Fuwamado.Live2DColors"


def hex_color(rgb):
    return "#" + "".join(f"{round(min(1., max(0., x)) * 255):02X}" for x in rgb)


class Draft:
    def __init__(self, base, tracks, targets, seconds=0., duration=0.):
        self.base, self.tracks = base, tracks
        self.initial = base, tracks
        self.targets = targets
        self.seconds, self.duration = seconds, duration
        self.motion = bool(duration and self.track(targets[0]))
        self.ease = "linear"
        self.history, self.future = [], []
        self.group = ""
        self.sync()

    def sync(self):
        if self.key:
            self.ease = self.key.ease

    @property
    def changed(self):
        return (self.base, self.tracks) != self.initial

    def track(self, target):
        return next((row for row in self.tracks if row.target == target), None)

    def value(self, target):
        if self.motion and (track := self.track(target)):
            return track.at(self.seconds)
        return next((row.keys[0].value for row in self.base if row.target == target), paint.NEUTRAL)

    @property
    def keys(self):
        return next((row.keys for row in self.tracks if row.target == self.targets[0]), ())

    @property
    def key(self):
        return next((key for key in self.keys if abs(key.time - self.seconds) <= 1e-6), None)

    def choose(self, targets):
        self.targets = targets
        self.sync()
        self.group = ""

    def jump(self, t):
        self.seconds = min(self.duration, max(0., t))
        self.sync()
        self.group = ""

    def commit(self, base, tracks, group=""):
        if (base, tracks) != (self.base, self.tracks):
            if not group or group != self.group:
                self.history = [*self.history[-39:], (self.base, self.tracks)]
            self.future.clear()
            self.base, self.tracks = base, tracks
        self.group = group

    def undo(self, redo=False):
        past, future = (self.future, self.history) if redo else (self.history, self.future)
        if past:
            future.append((self.base, self.tracks))
            self.base, self.tracks = past.pop()
            self.group = ""
            self.sync()

    def put(self, value=None, *, group="", reset=False, delete=False):
        """Update only the chosen channels of each target, preserving mixed selections."""
        t = self.seconds if self.motion else 0.
        changes = {}
        for target in self.targets:
            channels = list(self.value(target))
            for channel, amount in (value or {}).items():
                channels[channel] = amount
            key = None if reset or delete else paint.Key(t, tuple(channels), self.ease if self.motion else "linear").checked(self.duration)
            changes.setdefault(key, []).append(target)
        result = self.tracks if self.motion else self.base
        for key, targets in changes.items():
            result = paint.change(result, targets, t, key, remove=reset)
        if self.motion:
            self.commit(self.base, result, group)
        else:
            self.commit(result, self.tracks, group)

    def preset(self):
        return {"format": FORMAT, "version": 1, "base": paint.data(self.base), "tracks": paint.data(self.tracks)}

    def load(self, data, valid):
        if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != 1:
            raise AnimationEditingError("Expected a Fuwamado .colors.json preset.")
        base = paint.read(data.get("base"), 0.)
        tracks = paint.read(data.get("tracks"), self.duration)
        if any(row.target not in valid for row in (*base, *tracks)):
            raise AnimationEditingError("The model has no matching part or ArtMesh.")
        if tracks and not self.duration:
            raise AnimationEditingError("Apply this keyed palette to an editable motion.")
        self.commit(base, tracks)
        self.sync()
