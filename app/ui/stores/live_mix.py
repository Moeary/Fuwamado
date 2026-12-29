"""One detached Live2D composition, including local history and a cancellable render."""
from __future__ import annotations

import asyncio
from contextlib import aclosing
from dataclasses import replace

from ...core.animation_render import ExportOptions
from ...live2d.mixing import Layer, Mix
from ..services import pictures


class Draft:
    def __init__(self, doc, source):
        self.doc = doc
        self.mix = Mix(doc.session, source, ())
        self.history, self.future = [], []
        self.group = ""
        self.index = 0
        self.time = min(doc.store.time, self.mix.duration)
        self.alternates = [k for k in doc.animations() if k != source
                           and Layer("motion", k).targets(doc.session)]
        if source and Layer("motion", source).targets(doc.session):
            self.alternates.append(source)
        self.kinds = {kind for kind in ("blink", "gaze", "breath") if Layer(kind).targets(doc.session)}
        if self.alternates:
            self.kinds.add("motion")
        if doc.limits:
            self.kinds.add("wave")

    @property
    def layer(self):
        if self.mix.layers:
            return self.mix.layers[self.index]

    def select(self, index):
        self.index = max(0, min(index, len(self.mix.layers) - 1))
        self.time = min(self.time, self.mix.duration)
        self.group = ""

    def commit(self, mix, index, group=""):
        if mix.layers == self.mix.layers and mix.duration == self.mix.duration:
            return
        if not group or self.group != group:
            self.history.append((self.mix, self.index))
            del self.history[:-80]
        self.mix = mix
        self.select(index)
        self.group = group
        self.future.clear()

    def update(self, layers, index=None, group="", duration=None):
        self.commit(Mix(self.doc.session, self.mix.source, layers, self.mix.duration if duration is None else duration),
                    self.index if index is None else index, group)

    def undo(self, redo=False):
        src, dst = (self.future, self.history) if redo else (self.history, self.future)
        if src:
            dst.append((self.mix, self.index))
            self.mix, index = src.pop()
            self.select(index)

    def edit(self, group="", **fields):
        layers = list(self.mix.layers)
        layers[self.index] = replace(self.layer, **fields)
        self.update(layers, group=group)

    def move(self, step):
        layers = list(self.mix.layers)
        index = self.index + step
        if 0 <= index < len(layers):
            layers.insert(index, layers.pop(self.index))
            self.update(layers, index)

    def remove(self):
        layers = list(self.mix.layers)
        layers.pop(self.index)
        self.update(layers)

    def add(self, kind):
        source = ""
        duration = self.mix.duration
        if kind == "motion":
            source = self.alternates[0]
        elif kind == "wave":
            state = self.doc.state
            source = state.parameter if state.parameter in self.doc.limits else next(iter(self.doc.limits))
        cycle = max(.05, min(600., duration / max(1, round(duration / (3.5 if kind != "wave" else 2.)))))
        layer = Layer(kind, source=source, period=cycle, weight=.5 if kind in ("motion", "wave") else 1.)
        self.update((*self.mix.layers, layer), len(self.mix.layers))

    def point(self, x=None, y=None):
        points = [p for p in self.layer.points if abs(p[0] - self.time) > 1e-6]
        if x is not None:
            points.append((self.time, max(-1., min(1., x)), max(-1., min(1., y))))
        self.edit(points=tuple(sorted(points)))

    def flow(self):
        span = min(self.mix.duration, 4.)
        start = min(self.time, self.mix.duration - span)
        return start, span

    async def preview(self, mix, t, playing, aspect, cancelled, *, scrub=None):
        if playing:
            start, span = self.flow()
            count = max(2, round(span * 15))
            times = tuple(start + span * i / count for i in range(count))
        else:
            times = (t,)
        side = 320 if playing else 568
        options = ExportOptions("png", round(side * min(1., aspect)), round(side * min(1., 1. / aspect)),
                                fps=15, end=mix.duration)
        stream = await self.doc.export_animation(None, options, keep_view=True, composition=mix.pose,
                      samples=times, motion_name=mix.source, progress=lambda _p: None, cancelled=cancelled, scrub=scrub)
        async with aclosing(stream):
            frames = [frame async for frame in stream]
        if cancelled():
            raise InterruptedError
        if playing:
            return await asyncio.to_thread(pictures.preview_loop, frames, span)
        return await asyncio.to_thread(pictures.export_preview, frames[0], side)
