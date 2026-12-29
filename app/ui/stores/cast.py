"""One arrangement session bound to the viewer or editor underneath it."""
from __future__ import annotations

import asyncio
from pathlib import Path

from ...core import cast_render, recipes
from ...core.animation_batch import Clip
from ...core.animation_render import ExportOptions, safe_name
from ...core.cast import Cast, Layer, Source
from ...core.models import LIVE2D
from ...core.montage import Take
from ...i18n import tr
from ...presentation.cast_edit import Draft
from ..services import pictures
from .drafts import Drafts
from .jobs import REFUSED


class Trial:
    def __init__(self, store, *, editor):
        self.store, self.shell, self.player = store, store.shell, store.player
        state = store.state
        self.doc = store.doc if editor else None
        self.revision = state.revision if editor else None
        self.origin = state.path if editor else state.origin
        # The same model can have different arrangements before and after editing.
        self.key = state.kind, self.origin, editor
        self.closed = False
        self.resume = state.playing if editor else not self.player.paused
        self.working = False
        self.cache = cast_render.Cache(reuse=True)
        self.lock = asyncio.Lock()
        self.notice = ""
        if editor:
            self.manual = len(self.doc.active_values()) if state.kind == LIVE2D else 0
            clips = tuple(Clip(key, label, self.doc.duration(key), sound=self.shell.audio.source(store, key))
                          for key, label in self.doc.animations().items() if key and self.doc.duration(key) > 0)
            key, now = state.animation, store.time
        else:
            self.manual = state.held
            clips = tuple(Clip(a.key, state.titles[a.index].text, a.duration, a.motion, self.shell.audio.source(store, a.motion))
                          for a in state.actions if a.duration)
            key = state.actions[state.action].key if state.action is not None else ""
            now = store.playhead
        self.clips = clips
        self.marked = (key, *state.play_range) if state.play_range and key else None
        self.selected = (tuple(state.actions[i].key for i in state.playlist if i < len(state.actions))
                         if not editor and state.playlist else (key,))
        self.primary = Source(state.name, state.kind, (*clips, Clip("", state.name, 2.)))
        clip = next((item for item in self.primary.clips if item.key == key), self.primary.preferred)
        take = Take.full(clip)
        if state.play_range and key == clip.key and state.play_range[1] <= clip.duration:
            take = Take(clip, *state.play_range)
        self.original = Cast((Layer(self.primary, take),), (960, 540))
        self.draft = Draft(self.original, time=max(0., now - take.start))
        self.drafts = Drafts(self)
        if saved := self.shell.casts.get(self.key):
            data, extras, i, t = saved
            try:
                self.draft = Draft(Cast.read(data, self.primary, extras), i, t)
            except REFUSED:
                self.notice = tr("Some saved motions have changed. Starting with the current motion.",
                                 "已保存的动作有变化，先使用当前动作。", "保存したモーションに変更があり、現在のモーションから始めます。")
        self.drafts.start()
        if editor:
            store.pause()
        elif self.resume:
            store.toggle_play()

    def current(self):
        return (self.player is self.store.player and (not self.doc or
                self.doc is self.store.doc and self.revision == self.store.state.revision))

    def valid(self):
        return not self.closed and self.current()

    def keep(self):
        if self.valid():
            cast, i, t = self.draft.snapshot
            self.shell.casts.pop(self.key, None)
            self.shell.casts[self.key] = cast.data(), cast.extras, i, t
            if len(self.shell.casts) > 8:
                del self.shell.casts[next(iter(self.shell.casts))]

    async def release(self):
        async with self.lock:
            await self.cache.close()

    def finish(self, *, resume=True):
        """Detach synchronously, before the next visit can capture a new play state."""
        self.drafts.flush()
        if self.valid() and (self.draft.cast != self.original or self.key in self.shell.casts):
            self.keep()
        if resume and self.valid() and self.resume and (not self.store.state.playing if self.doc else self.player.paused):
            self.store.toggle_play()
        self.closed = True

    async def close(self):
        self.drafts.flush()
        self.closed = True
        await self.drafts.stop()
        await self.release()

    async def resolve(self, path, choose):
        data = await asyncio.to_thread(recipes.read, path)
        labels = Cast.references(data)
        extras, available = [], list(self.draft.cast.extras)
        for kind, name in labels:
            matching = [actor for actor in available if actor.label == (kind, name)]
            if len(matching) == 1:
                actor = matching[0]
                available.remove(actor)
            else:
                selected = await choose(kind, name)
                if not selected or not self.valid():
                    return
                actor = await cast_render.open_source(Path(selected))
                if actor.kind != kind:
                    raise ValueError(tr(f"{name} requires {kind}.", f"{name} 需要 {kind} 模型。", f"{name} には {kind} が必要です。"))
            extras.append(actor)
        if self.valid():
            self.draft.apply(Cast.read(data, self.primary, extras))

    def size(self, composition):
        if isinstance(composition, Cast):
            return composition.size
        return self.player.render_size or (max(1, self.player.width or 1), max(1, self.player.height or 1))

    async def audition(self, composition, t, playing, cancelled):
        mixed = isinstance(composition, Cast)
        if mixed and not any(layer.visible for layer in composition.layers):
            return None
        if playing or not mixed:
            await self.cache.close()
        size = self.size(composition)
        span = min(composition.duration, 4.)
        start = min(t, composition.duration - span) if playing else t
        scale = min(1., (420 if playing else 800) / max(size))
        width, height = (max(16, round(k * scale)) for k in size)
        if not playing and not mixed:  # a reel needs a positive range even for a single frame
            start = min(t, max(0., composition.duration - 1e-6))
            span = min(1 / 15, composition.duration - start)
        options = ExportOptions("pose" if mixed and not playing else "webp", width, height, fps=15., start=start,
                                end=min(composition.duration, start + span), scene=self.shell.scenery.current)
        raw = []
        extra = {"cache": self.cache} if mixed else {"keep_view": True}
        frame = await composition.export(self.player, None, options, editor=self.doc, on_frame=raw.append if playing else None,
                                         cancelled=cancelled, **extra)
        if cancelled():
            raise InterruptedError
        if playing and len(raw) > 1:
            return await asyncio.to_thread(pictures.preview_loop, raw, span)
        return await asyncio.to_thread(pictures.export_preview, frame, 800)

    async def preview(self, composition, options, keep_view, *, on_frame=None):
        async with self.lock:
            if not self.valid():
                raise InterruptedError
            return await composition.export(self.player, None, options, editor=self.doc, keep_view=keep_view,
                                            on_frame=on_frame, cancelled=lambda: not self.valid())

    async def save(self, composition, options, keep_view):
        async def write(target):
            if not self.valid():
                raise InterruptedError
            export = self.store.export_animation if self.doc else self.store.export
            return await export(target, options, keep_view=keep_view, reel=composition)

        suffix = "_cast" if isinstance(composition, Cast) else "_sequence"
        self.working = True
        try:
            await self.shell.write_animation(safe_name(self.primary.name) + suffix, options, write)
        finally:
            self.working = False
