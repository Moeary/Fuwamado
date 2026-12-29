"""Render model tracks independently and composite each frame in cast order."""
from __future__ import annotations

import asyncio
import math
from collections import OrderedDict
from contextlib import AsyncExitStack, aclosing
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageChops

from ..live2d import EditorLive2D
from ..spine import EditorSpine
from ..studio import live2d_colors
from ..studio.soundtrack import bundled_sound
from . import animation_render as render
from .animation_batch import Clip
from .cast import MAX_ACTIVE, Source
from .loading import load_model
from .models import LIVE2D, SPINE


def _actor(source, look):
    model = source.model
    fields = dict(width=80, height=80, pixel_ratio=1, loop=False)
    if source.kind == LIVE2D:
        actor = EditorLive2D(model.path, auto_blink=False, auto_breath=False, physics=False, mouse_tracking=False,
                             expression=look or None, **fields)
        if source.colors:
            actor.set_palette(*source.colors)
        return actor
    return EditorSpine(model.path, atlas=list(model.atlas) or None, inspect_pose=False, skin=look or None, **fields)


async def open_source(path):
    """Obtain action durations and supported looks from a small detached runtime, then release it."""
    def load():
        model = load_model(path)
        if model.kind not in (LIVE2D, SPINE):
            raise ValueError("Choose a Live2D or Spine model.")
        report = model.validate(check_runtime=True)
        if report.runtime is not None and not report.runtime.ready:
            raise ValueError(report.runtime.message)
        if report.errors:
            raise ValueError("\n".join(issue.message for issue in report.errors[:6]))
        palette = live2d_colors.catalog(path) if model.kind == LIVE2D else None
        return Source(model.name or Path(path).stem, model.kind, (), model=model, path=str(path),
                      colors=palette if palette and any(palette) else ())

    source = await asyncio.to_thread(load)
    actor = _actor(source, "")
    async with actor.session() as session:
        await render.checked_frame(session, 0)
        looks = tuple(session.info.get("expressions" if source.kind == LIVE2D else "skins") or ())
        actions = tuple(session.actions)

    def clips():
        return tuple(Clip(a.key, a.label, a.duration, a.motion, bundled_sound(actor, a.motion) if source.kind == LIVE2D else "")
                     for a in actions if a.duration and a.duration > 0)
    source_clips = await asyncio.to_thread(clips)
    return replace(source, clips=(*source_clips, Clip("", source.name, 2.)), looks=looks)


def _sample_size(layer, size, preview):
    if preview:
        return size
    # Draw each actor at its largest useful size within the renderer's pixel limits.
    factor = max(16 / min(size), min(max(m.scale for m in layer.marks), 4096 / max(size)))
    return tuple(min(4096, max(16, round(k * factor))) for k in size)


def _blend(canvas, patch, origin, mode):
    if mode != "normal":
        x, y = origin
        base = canvas.crop((x, y, x + patch.width, y + patch.height))
        op = {"add": ImageChops.add, "multiply": ImageChops.multiply, "screen": ImageChops.screen}[mode]
        color = patch.convert("RGB")
        # A transparent backdrop must not tint a partially covered foreground pixel.
        merged = Image.composite(op(base.convert("RGB"), color), color, base.getchannel("A"))
        merged.putalpha(patch.getchannel("A"))
        patch = merged
    canvas.alpha_composite(patch, origin)


def place(canvas, image, layer, pose):
    """Transform into a clipped screen rectangle. Even extreme zoom never allocates an oversized intermediate."""
    if pose.alpha <= 0. or not (box := image.getbbox()):
        return
    width, height = canvas.size
    cx, cy = (.5 + pose.x) * width, (.5 + pose.y) * height
    dx, dy = image.width / 2, image.height / 2
    sx, sy = width * pose.scale / image.width * (-1 if layer.mirror else 1), height * pose.scale / image.height
    angle = math.radians(pose.angle)
    c, s = math.cos(angle), math.sin(angle)
    corners = [(cx + c * sx * (u - dx) - s * sy * (v - dy),
                cy + s * sx * (u - dx) + c * sy * (v - dy)) for u in (box[0], box[2]) for v in (box[1], box[3])]
    x, y = zip(*corners, strict=True)
    margin = math.ceil(2 * max(abs(sx), abs(sy))) + 1
    left, right = max(0, math.floor(min(x)) - margin), min(width, math.ceil(max(x)) + margin)
    top, bottom = max(0, math.floor(min(y)) - margin), min(height, math.ceil(max(y)) + margin)
    if left >= right or top >= bottom:
        return
    if (sx, sy, pose.angle, pose.x, pose.y) == (1., 1., 0., 0., 0.):
        patch = image.crop((left, top, right, bottom))
    else:
        matrix = (c / sx, s / sx, dx + (c * (left - cx) + s * (top - cy)) / sx,
                  -s / sy, c / sy, dy + (-s * (left - cx) + c * (top - cy)) / sy)
        patch = image.transform((right - left, bottom - top), Image.Transform.AFFINE, matrix, Image.Resampling.BICUBIC)
    if pose.alpha < 1.:
        patch.putalpha(patch.getchannel("A").point([round(i * pose.alpha) for i in range(256)]))
    _blend(canvas, patch, (left, top), layer.blend)


class Cache:
    """Only for scrubbing a frozen cast. Position and layer order don't invalidate model renders."""
    def __init__(self, pixels=8_000_000, *, reuse=False):
        self.sessions = OrderedDict() if reuse else None
        self.pixels = pixels
        self.rows = OrderedDict()
        self.total = 0

    async def renderer(self, key):
        if self.sessions is None:
            return None
        if key not in self.sessions:
            if len(self.sessions) >= MAX_ACTIVE:
                _, old = self.sessions.popitem(last=False)
                await old.close()
            self.sessions[key] = render.ScrubSession()
        self.sessions.move_to_end(key)
        return self.sessions[key]

    async def close(self):
        if self.sessions:
            sessions = tuple(self.sessions.values())
            self.sessions.clear()
            await asyncio.gather(*(s.close() for s in sessions))

    def get(self, key):
        if key in self.rows:
            self.rows.move_to_end(key)
            return self.rows[key]
        return None

    def put(self, key, image):
        previous = self.rows.pop(key, None)
        if previous is not None:
            self.total -= math.prod(previous.size)
        self.rows[key] = image
        self.total += math.prod(image.size)
        while self.total > self.pixels:
            self.total -= math.prod(self.rows.popitem(last=False)[1].size)


async def frames(cast, times, size, stream, cancelled, *, cache=None):
    """One raw-frame iterator per visible track. Exiting early closes all active workers."""
    times = tuple(min(t, max(0., cast.duration - 1e-9)) for t in times)
    jobs = {}
    for index, layer in enumerate(cast.layers):
        if not layer.visible:
            continue
        left = next((i for i, t in enumerate(times) if t + 1e-10 >= layer.delay), len(times))
        stop = next((i for i, t in enumerate(times) if t + 1e-10 >= layer.end), len(times))
        if stop > left:
            jobs[index] = left, stop, tuple(layer.sample(t) for t in times[left:stop])
    active = {}
    async with AsyncExitStack() as cleanup:
        for i, t in enumerate(times):
            if cancelled():
                raise InterruptedError
            canvas = Image.new("RGBA", size)
            for k, (left, stop, positions) in jobs.items():
                if not left <= i < stop:
                    continue
                if cancelled():
                    raise InterruptedError
                layer = cast.layers[k]
                key = (layer.source, layer.look, layer.take.clip.key, positions[i - left], size)
                frozen = cache is not None and len(times) == 1
                image = cache.get(key) if frozen else None
                if image is None:
                    if k not in active:
                        bound = _sample_size(layer, size, frozen)
                        active[k] = await cleanup.enter_async_context(aclosing(await stream(layer, bound, positions)))
                    try:
                        image = await anext(active[k])
                    except StopAsyncIteration as exc:
                        raise RuntimeError(f"Short render for {layer.source.name}") from exc
                    if i + 1 == stop:
                        await active.pop(k).aclose()
                    if frozen:
                        cache.put(key, image)
                await asyncio.to_thread(place, canvas, image, layer, layer.pose(t))
            yield canvas


async def export(cast, player, target, options, *, keep_view=False, editor=None, origin="", on_frame=None,
                 progress=lambda _x: None, cancelled=lambda: False, cache=None):
    cast.checked()
    options = replace(options, audio_cues=cast.sounds)
    if issue := cast.problem(options):
        raise ValueError(f"Invalid cast output: {issue}")
    if cancelled():
        raise InterruptedError
    if target is not None:
        await render.protect_source(player, target, options.format, origin=origin)
        for extra in cast.extras:
            await render.protect_source(_actor(extra, ""), target, options.format, origin=extra.path)
    source = player.clone() if editor is None else None
    if source is not None and keep_view and player._view_transform:
        source.set_view(*player._view_transform)

    async def stream(layer, size, samples):
        # An editor's standalone pose uses the visible stage snapshot. In a cast,
        # even a still must evaluate the assigned motion on that layer's clock.
        clip = layer.take.clip
        scrub = None
        if cache and options.format == "pose":
            scrub = await cache.renderer((layer.source, layer.look, clip.key, size, keep_view, options.include_manual))
        local = replace(options, width=size[0], height=size[1], start=0., end=1., speed=1., fps=1 / options.frame_interval
                        if options.format != "pose" else 30., format="png", inspect=None)
        if layer.source.primary and editor is not None:
            return await editor.export_animation(None, local, keep_view=keep_view, progress=lambda _x: None,
                                                 cancelled=cancelled, motion_name=clip.key, samples=samples, scrub=scrub)
        actor = source if layer.source.primary else _actor(layer.source, layer.look)
        if not clip.key:
            if layer.source.kind == SPINE:
                actor = actor.clone()
                actor.set_mixer(())
                actor.setup_pose()
            else:
                actor = actor.clone(motion=None, shuffle=False, auto_blink=False, auto_breath=False, physics=False)
            if layer.source.primary and keep_view and source._view_transform:
                actor.set_view(*source._view_transform)
        return await render.export(actor, None, local, keep_view=keep_view and layer.source.primary, motion=clip.motion,
                                   cancelled=cancelled, samples=samples, scrub=scrub)

    output = frames(cast, options.timeline(), (options.width, options.height), stream, cancelled, cache=cache)
    return await render._write(output, target, options, progress, cancelled, on_frame)
