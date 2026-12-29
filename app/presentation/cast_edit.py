"""Non-destructive timeline and layer layout for mixed-model shots."""
from __future__ import annotations

from dataclasses import replace

from ..core.cast import EPSILON, Layer, Mark
from ..core.montage import Take


class Draft:
    def __init__(self, cast, index=0, time=0.):
        self.cast = cast.checked(visible=False)
        self.index = min(len(cast.layers) - 1, max(0, index))
        self.time = min(cast.duration, max(0., time))
        self.group = ""
        self.history, self.future = [], []

    @property
    def layer(self):
        return self.cast.layers[self.index]

    @property
    def snapshot(self):
        return self.cast, self.index, self.time

    @property
    def times(self):
        return tuple(self.layer.delay + k.time * self.layer.duration for k in self.layer.marks)

    @property
    def at_key(self):
        return any(abs(t - self.time) <= self.layer.duration * EPSILON for t in self.times)

    def apply(self, cast, index=0, t=0., group=""):
        cast.checked(visible=False)
        if cast != self.cast:
            if not group or group != self.group:
                self.history = [*self.history[-59:], self.snapshot]
            self.future.clear()
        self.cast, self.index, self.time = cast, index, max(0., min(cast.duration, t))
        self.group = group

    def undo(self, redo=False):
        before, after = (self.future, self.history) if redo else (self.history, self.future)
        if before:
            after.append(self.snapshot)
            self.cast, self.index, self.time = before.pop()
        self.group = ""

    def seek(self, t):
        self.time = max(0., min(self.cast.duration, t))
        self.group = ""

    def select(self, index):
        self.index = index
        if self.time < self.layer.delay or self.time >= self.layer.end:
            self.seek(self.layer.delay)
        self.group = ""

    def assign(self, layer, group="", *, follow=False):
        rows = list(self.cast.layers)
        rows[self.index] = layer
        elapsed = self.layer.fraction(self.time)
        time = layer.delay + elapsed * layer.duration if follow else self.time
        self.apply(replace(self.cast, layers=tuple(rows)), self.index, time, group)

    def edit(self, group="", **fields):
        layer = self.layer.change(**fields)
        timing = {"clip", "start", "end", "delay", "plays", "speed", "hold"}.intersection(fields)
        self.assign(layer, group, follow=bool(timing))

    def add(self, source, clip=None):
        clip = clip or source.preferred
        layers = self.cast.layers
        x = min(.36, .18 + .07 * (len(layers) - 1)) * (1 if len(layers) % 2 else -1)
        item = Layer(source, Take.full(clip), (Mark(x=x, scale=.86),))
        if len(layers) == 1 and layers[0].marks == (Mark(),):
            layers = (replace(layers[0], marks=(Mark(x=-x, scale=.86),)),)
        self.apply(replace(self.cast, layers=(*layers, item)), len(layers), min(self.time, item.duration * .5))

    def duplicate(self, *, after=False):
        layers = list(self.cast.layers)
        item = self.layer
        if after:
            item = replace(item, delay=item.end)
        else:
            item = replace(item, marks=tuple(replace(m, x=m.x + (.09 if m.x <= 0 else -.09)) for m in item.marks))
        layers.insert(self.index + 1, item)
        self.apply(replace(self.cast, layers=tuple(layers)), self.index + 1, item.delay if after else self.time)

    def reorder(self, delta):
        layers = list(self.cast.layers)
        i = self.index + delta
        if 0 <= i < len(layers):
            layers.insert(i, layers.pop(self.index))
            self.apply(replace(self.cast, layers=tuple(layers)), i, self.time)

    def remove(self):
        if len(self.cast.layers) > 1:
            layers = list(self.cast.layers)
            layers.pop(self.index)
            self.apply(replace(self.cast, layers=tuple(layers)), min(self.index, len(layers) - 1), self.time)

    def canvas(self, width, height):
        self.apply(replace(self.cast, size=(width, height)), self.index, self.time)

    def arrange(self):
        """Distribute visible models evenly while preserving their keyed movement around the current pose."""
        layers = list(self.cast.layers)
        visible = [i for i, layer in enumerate(layers) if layer.visible]
        if not visible:
            return
        count = len(visible)
        fit = min(1., 1.4 * self.cast.size[0] / self.cast.size[1] / count)
        for ordinal, i in enumerate(visible):
            layer = layers[i]
            pose = layer.at(self.time)
            x = (ordinal + .5) / count - .5
            gain = min(1., fit / pose.scale)
            layers[i] = replace(layer, marks=tuple(
                replace(m, x=m.x + x - pose.x, scale=max(.01, m.scale * gain)) for m in layer.marks))
        self.apply(replace(self.cast, layers=tuple(layers)), self.index, self.time)

    def place(self, group="", *, static=False, **fields):
        """A single mark acts as constant placement until Auto key or a second mark is used."""
        layer = self.layer
        if static and len(layer.marks) == 1:
            layer = replace(layer, marks=(replace(layer.marks[0], **fields),))
        else:
            if not layer.delay <= self.time <= layer.end + EPSILON:
                raise ValueError("Move the playhead onto this layer.")
            layer = layer.edit(self.time, **fields)
        self.assign(layer, group)

    def pan(self, dx, dy, *, static=False):
        pose = self.layer.at(self.time)
        self.place("pan", x=pose.x + dx, y=pose.y + dy, static=static)

    def reset(self):
        self.assign(replace(self.layer, marks=(Mark(),)))
