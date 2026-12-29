"""A small cast of independently timed models. A recipe holds no model, texture or audio paths."""
from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, replace
from operator import attrgetter

from ..studio import camera
from ..studio.animation_editing import _number
from ..studio.soundtrack import Cue
from . import recipes
from .animation_batch import Clip
from .models import LIVE2D, SPINE
from .montage import Take

FORMAT = "Fuwamado.Cast"
MAX_LAYERS = 12
MAX_ACTIVE = 4
MAX_KEYS = 1000
MAX_PLAYS = 16
EPSILON = 1e-7
BLENDS = ("normal", "add", "multiply", "screen")
FIELDS = ("x", "y", "scale", "angle", "alpha")


@dataclass(frozen=True, eq=False)
class Source:
    name: str
    kind: str
    clips: tuple[Clip, ...]
    looks: tuple[str, ...] = ()
    # The primary source is supplied by the live viewer or editor. Additional models are explicitly opened.
    model: object | None = None
    path: str = ""
    colors: tuple = ()

    @property
    def primary(self):
        return self.model is None

    @property
    def preferred(self):
        return next((c for c in self.clips if c.key and c.key.rsplit("/", 1)[-1].casefold().startswith(
            ("idle", "stand", "wait", "待机", "待機"))), self.clips[0])

    def motion(self, key):
        for item in self.clips:
            if item.key == key:
                return item
        raise ValueError(f"Missing motion: {self.name} / {key}")

    @property
    def label(self):
        return self.kind, self.name


@dataclass(frozen=True, slots=True)
class Mark:
    """Position relative to the center of the canvas. Time is a fraction of the track duration."""
    time: float = 0.
    x: float = 0.
    y: float = 0.
    scale: float = 1.
    angle: float = 0.
    alpha: float = 1.
    ease: str = "smooth"

    def check(self):
        if (not 0. <= _number(self.time, "time") <= 1. or abs(_number(self.x, "x")) > 8. or abs(_number(self.y, "y")) > 8.
                or not .01 <= _number(self.scale, "scale") <= 10. or abs(_number(self.angle, "angle")) > 7200.
                or not 0. <= _number(self.alpha, "alpha") <= 1.
                or not isinstance(self.ease, str) or self.ease not in (*camera.EASES, "hold")):
            raise ValueError("Invalid placement or opacity.")
        return self

    def mix(self, other, at):
        if self.ease == "hold" or at <= self.time:
            return replace(self, time=at)
        u = camera._progress(camera.EASES[self.ease], (at - self.time) / (other.time - self.time))
        return Mark(at, *(getattr(self, k) * (1 - u) + getattr(other, k) * u for k in FIELDS), self.ease)


@dataclass(frozen=True, slots=True)
class Layer:
    source: Source
    take: Take
    marks: tuple[Mark, ...] = (Mark(),)
    delay: float = 0.
    plays: int = 1
    hold: float = 0.
    intro: float = 0.
    outro: float = 0.
    mirror: bool = False
    visible: bool = True
    blend: str = "normal"
    look: str = ""

    def checked(self):
        self.take.validate()
        if self.take.clip not in self.source.clips or self.take.transition != "cut":
            raise ValueError("Select an action from this model.")
        if (type(self.plays) is not int or not 1 <= self.plays <= MAX_PLAYS or type(self.mirror) is not bool or
                type(self.visible) is not bool or self.blend not in BLENDS or self.look not in ("", *self.source.looks)
                or not 0. <= _number(self.delay, "delay") <= 86400 or not 0. <= _number(self.hold, "hold") <= 86400
                or min(_number(self.intro, "intro"), _number(self.outro, "outro")) < 0.
                or self.intro + self.outro > self.duration + EPSILON or self.end > 86400):
            raise ValueError("Check layer timing, appearance and transitions.")
        if not 1 <= len(self.marks) <= MAX_KEYS:
            raise ValueError("Use 1–1,000 placement keys per layer.")
        last = -1.
        for mark in self.marks:
            if mark.check().time - last <= EPSILON:
                raise ValueError("Placement keys must have distinct, increasing times.")
            last = mark.time
        return self

    @property
    def duration(self):
        return self.take.duration * self.plays + self.hold

    @property
    def end(self):
        return self.delay + self.duration

    def sample(self, t):
        if not self.take.clip.key:
            return 0.
        elapsed = max(0., t - self.delay)
        one = self.take.duration
        if elapsed >= one * self.plays - 1e-10:
            return self.take.sample(one)
        iteration = min(self.plays - 1, math.floor((elapsed + 1e-10) / one))
        return self.take.sample(elapsed - iteration * one)

    def fraction(self, t):
        return min(1., max(0., (t - self.delay) / self.duration))

    def at(self, t):
        at = self.fraction(t)
        i = bisect_right(self.marks, at + EPSILON, key=attrgetter("time")) - 1
        if i < 0 or i == len(self.marks) - 1:
            return replace(self.marks[max(0, i)], time=at)
        return self.marks[i].mix(self.marks[i + 1], at)

    def pose(self, t):
        key = self.at(t)
        w = min(1., (t - self.delay) / self.intro if self.intro else 1., (self.end - t) / self.outro if self.outro else 1.)
        return replace(key, alpha=key.alpha * max(0., w))

    def edit(self, seconds, *, remove=False, **fields):
        point = self.at(seconds)
        marks = [m for m in self.marks if abs(m.time - point.time) > EPSILON]
        if not remove:
            marks.append(replace(point, **fields))
        return replace(self, marks=tuple(sorted(marks, key=attrgetter("time"))) or (Mark(),)).checked()

    def change(self, **fields):
        """Retiming preserves normalized placement and keeps fade lengths within the new track."""
        take = {k: fields.pop(k) for k in list(fields) if k in ("start", "end", "speed", "reverse", "gain", "mute")}
        if "clip" in fields:
            clip = fields.pop("clip")
            take.update(clip=clip, start=0., end=clip.duration)
            fields["look"] = fields.get("look", "") if "source" in fields else self.look
        new = replace(self, take=replace(self.take, **take), **fields)
        if not {"intro", "outro"}.intersection(fields):
            new.take.validate()
            if new.intro + new.outro > new.duration:
                scale = new.duration / (new.intro + new.outro)
                new = replace(new, intro=new.intro * scale, outro=new.outro * scale)
        return new.checked()

    def data(self, source):
        return {"source": source, "clip": self.take.clip.key, "in": self.take.start, "out": self.take.end,
                "speed": self.take.speed, "reverse": self.take.reverse, "gain": self.take.gain, "mute": self.take.mute,
                "delay": self.delay, "plays": self.plays, "hold": self.hold, "fadeIn": self.intro, "fadeOut": self.outro,
                "mirror": self.mirror, "visible": self.visible, "blend": self.blend, "look": self.look,
                "keys": [[m.time, *(getattr(m, k) for k in FIELDS), m.ease] for m in self.marks]}

    @classmethod
    def read(cls, raw, sources):
        if (not isinstance(raw, dict) or type(raw.get("source")) is not int or not 0 <= raw["source"] < len(sources)
                or not isinstance(raw.get("clip"), str) or not isinstance(raw.get("keys"), list)
                or not 1 <= len(raw["keys"]) <= MAX_KEYS
                or any(not isinstance(key, list) or len(key) != 7 for key in raw["keys"])):
            raise ValueError("Invalid cast layer.")
        source = sources[raw["source"]]
        clip = source.motion(raw["clip"])
        take = Take(clip, raw.get("in", 0.), raw.get("out", clip.duration), raw.get("speed", 1.), raw.get("reverse", False),
                    mute=raw.get("mute", False), gain=raw.get("gain", 1.))
        return cls(source, take, tuple(Mark(*key) for key in raw["keys"]), raw.get("delay", 0.), raw.get("plays", 1),
                   raw.get("hold", 0.), raw.get("fadeIn", 0.), raw.get("fadeOut", 0.), raw.get("mirror", False),
                   raw.get("visible", True), raw.get("blend", "normal"), raw.get("look", "")).checked()


@dataclass(frozen=True, slots=True)
class Cast:
    layers: tuple[Layer, ...]
    size: tuple[int, int]

    def checked(self, *, visible=True):
        if len(self.size) != 2 or any(type(n) is not int or not 16 <= n <= 4096 for n in self.size):
            raise ValueError("Choose a canvas between 16 and 4096 pixels per side.")
        if not 1 <= len(self.layers) <= MAX_LAYERS:
            raise ValueError("Use 1–12 layers.")
        events = []
        for layer in self.layers:
            layer.checked()
            if layer.visible:
                events.extend(((layer.delay, 1), (layer.end, -1)))
        if visible and not events:
            raise ValueError("Show at least one layer.")
        active = 0
        for _, delta in sorted(events):
            active += delta
            if active > MAX_ACTIVE:
                raise ValueError("At most four models can overlap. Move the track or hide another one.")
        return self

    @property
    def duration(self):
        return max(layer.end for layer in self.layers)

    @property
    def sounds(self):
        cues = []
        for layer in self.layers:
            take = layer.take
            if layer.visible and take.clip.sound and take.gain and not take.mute:
                for i in range(layer.plays):
                    # A loop restarts the original voice. A held final image is silent.
                    intro = min(layer.intro, take.duration) if i == 0 else 0.
                    outro = min(take.duration - intro, max(0., layer.outro - layer.hold)) if i == layer.plays - 1 else 0.
                    cues.append(Cue(take.clip.sound, layer.delay + i * take.duration, take.start, take.end, take.speed,
                                    take.reverse, take.gain, intro, outro))
        return tuple(cues)

    @property
    def extras(self):
        return tuple(dict.fromkeys(layer.source for layer in self.layers if not layer.source.primary))

    def data(self):
        links = self.extras
        return {"format": FORMAT, "version": 1, "size": list(self.size),
                "sources": [{"kind": s.kind, "name": s.name} for s in links],
                "layers": [layer.data(0 if layer.source.primary else links.index(layer.source) + 1) for layer in self.layers]}

    @staticmethod
    def references(raw):
        if (not isinstance(raw, dict) or raw.get("format") != FORMAT or raw.get("version") != 1 or
                not isinstance(raw.get("layers"), list) or not 1 <= len(raw["layers"]) <= MAX_LAYERS or
                not isinstance(raw.get("sources"), list) or len(raw["sources"]) > MAX_LAYERS or
                not isinstance(raw.get("size"), list)):
            raise ValueError("Expected a Fuwamado cast.")
        links = []
        for ref in raw["sources"]:
            if (not isinstance(ref, dict) or ref.get("kind") not in (LIVE2D, SPINE) or
                    not isinstance(ref.get("name"), str) or not 0 < len(ref["name"]) <= 512):
                raise ValueError("Invalid cast reference.")
            links.append((ref["kind"], ref["name"]))
        return tuple(links)

    @classmethod
    def read(cls, raw, primary, extras=()):
        refs = cls.references(raw)
        if (not primary.primary or len(refs) != len(extras) or
                any(s.kind != kind or s.primary for s, (kind, _) in zip(extras, refs, strict=True))):
            raise ValueError("Select matching models for the cast.")
        sources = (primary, *extras)
        return cls(tuple(Layer.read(data, sources) for data in raw["layers"]), tuple(raw["size"])).checked(visible=False)

    def save(self, path):
        recipes.save(path, self.checked(visible=False).data())

    def problem(self, options):
        if options.start > self.duration or options.format != "pose" and options.end > self.duration + EPSILON:
            return "range"
        return options.problem(duration=self.duration)

    async def export(self, player, target, options, **kwargs):
        from .cast_render import export
        return await export(self, player, target, options, **kwargs)
