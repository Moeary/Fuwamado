"""Cache recent clean poses for onion skins and share a renderer between missing neighbors."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import aclosing

from ...core.animation_render import ExportOptions
from ...presentation import onion
from ..services import pictures
from ..tokens import ONION

SIDE = 896


class Onion:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.reset()

    def reset(self):
        self.identity = None
        self.frames = OrderedDict()

    def request(self, store):
        doc, state, g = store.doc, store.state, store.guides
        if (not g.onion or not doc or not store.player or not g.stage or not store.duration
                or state.busy or state.playing or state.recording or g.split and g.visible):
            return None
        w, h = getattr(store.player, "render_size", None) or getattr(store.player, "_size", None) or g.stage.picture
        ratio = min(1., SIDE / max(w, h))
        size = max(16, round(w * ratio)), max(16, round(h * ratio))
        keys = None
        if g.ghost_keys:
            keys = store.mesh.times if store.mesh else [f["time"] for f in store.frames()]
        items = onion.neighbors(store.time, store.duration, store.frame_rate, earlier=g.earlier, later=g.later,
                                stride=g.stride, keys=keys)
        if not items:
            return None
        look = tuple(getattr(doc.state, name, None) for name in (
            "skin", "mixer", "hidden", "mirrored", "mesh", "placement", "dynamics", "isolated", "selection"))
        return ((id(store.player), state.revision, state.animation, size, store.view, look), items, g.ghost_style)

    async def render(self, doc, request, stopped, *, scrub=None):
        identity, items, style = request
        async with self.lock:
            if stopped():
                raise InterruptedError
            if identity != self.identity:
                self.reset()
                self.identity = identity
            cache = self.frames
            needed = tuple(k.time for k in items if k.time not in cache)
            if needed:
                width, height = identity[3]
                options = ExportOptions("png", width, height, include_manual=False)
                stream = await doc.export_animation(None, options, keep_view=True, progress=lambda _: None,
                                                    cancelled=stopped, samples=needed, guides=True, scrub=scrub)
                async with aclosing(stream):
                    index = 0
                    async for frame in stream:
                        if stopped():
                            raise InterruptedError
                        cache[needed[index]] = frame.convert("RGBA") if frame.mode != "RGBA" else frame
                        index += 1
                    if index != len(needed):
                        raise ValueError("Incomplete onion skin sampling.")
            samples = []
            for k in items:
                samples.append((k, cache[k.time]))
                cache.move_to_end(k.time)
            while len(cache) > 10:
                cache.popitem(last=False)
            return await asyncio.to_thread(lambda: pictures.export_preview(onion.paint(samples, style, ONION), SIDE))
