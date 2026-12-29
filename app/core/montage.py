"""A non-destructive sequence of motion excerpts, sampled on one continuous output clock."""
from __future__ import annotations

import asyncio
from bisect import bisect_left
from contextlib import AsyncExitStack, aclosing
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image

from ..studio.animation_editing import _number
from ..studio.soundtrack import Cue
from . import animation_render as render
from . import recipes
from .animation_batch import Clip

TRANSITIONS = ("cut", "dissolve", "wipe", "slide", "dip")
FORMAT = "Fuwamado.Montage"
MAX_TAKES = 256


@dataclass(frozen=True, slots=True)
class Take:
    clip: Clip
    start: float
    end: float
    speed: float = 1.
    reverse: bool = False
    transition: str = "cut"  # from the previous take
    overlap: float = 0.
    mute: bool = False
    gain: float = 1.

    @classmethod
    def full(cls, clip):
        return cls(clip, 0., clip.duration)

    @property
    def duration(self):
        return (self.end - self.start) / self.speed

    def sample(self, elapsed):
        offset = max(0., min(self.end - self.start, elapsed * self.speed))
        seconds = self.end - offset if self.reverse else self.start + offset
        # The last instant of a looping clip belongs to the next iteration.
        return min(seconds, self.end - min(1e-6, (self.end - self.start) / 2))

    def validate(self):
        if (not 0 <= _number(self.start, "start") < _number(self.end, "end") <= self.clip.duration
                or not 1 / 16 <= _number(self.speed, "speed") <= 16
                or not 0 <= _number(self.gain, "gain") <= 4 or type(self.mute) is not bool or type(self.reverse) is not bool):
            raise ValueError("Invalid montage range, speed, direction or volume.")
        if self.transition not in TRANSITIONS or _number(self.overlap, "transition") < 0:
            raise ValueError("Invalid transition.")
        if self.transition != "cut" and not 0 < self.overlap <= self.duration:
            raise ValueError("The transition must fit in this take.")

    def data(self):
        return {"motion": self.clip.key, "start": self.start, "end": self.end, "speed": self.speed,
                "reverse": self.reverse, "transition": self.transition, "overlap": self.overlap,
                "mute": self.mute, "gain": self.gain}


@dataclass(frozen=True, slots=True)
class Section:
    take: Take
    start: float
    fade: float

    @property
    def end(self):
        return self.start + self.take.duration


@dataclass(frozen=True, slots=True)
class Reel:
    sections: tuple[Section, ...]

    @classmethod
    def build(cls, takes):
        if not 1 <= len(takes) <= MAX_TAKES:
            raise ValueError(f"A sequence can contain 1 to {MAX_TAKES} takes.")
        sections = []
        for take in takes:
            take.validate()
            overlap = take.overlap if sections and take.transition != "cut" else 0.
            if sections and overlap > sections[-1].take.duration - sections[-1].fade + 1e-10:
                raise ValueError("The transitions on both sides must fit in the middle take.")
            sections.append(Section(take, sections[-1].end - overlap if sections else 0., overlap))
        return cls(tuple(sections))

    @property
    def duration(self):
        return self.sections[-1].end

    @property
    def sounds(self):
        voices = []
        for i, section in enumerate(self.sections):
            take = section.take
            if take.clip.sound and not take.mute and take.gain > 0:
                out = self.sections[i + 1].fade if i + 1 < len(self.sections) else 0.
                voices.append(Cue(take.clip.sound, section.start, take.start, take.end, take.speed,
                                  take.reverse, take.gain, section.fade, out))
        return tuple(voices)

    def data(self):
        return {"format": FORMAT, "version": 1, "takes": [s.take.data() for s in self.sections]}

    @classmethod
    def read(cls, data, clips):
        if (not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != 1
                or not isinstance(data.get("takes"), list) or not 1 <= len(data["takes"]) <= MAX_TAKES):
            raise ValueError("Expected a Fuwamado sequence.")
        by_key = {c.key: c for c in clips}
        takes = []
        for item in data["takes"]:
            if not isinstance(item, dict) or not isinstance(item.get("motion"), str):
                raise ValueError("Expected a motion key.")
            name = item["motion"]
            if name not in by_key:
                raise ValueError(f"Missing motion: {name}")
            # A recipe may only select actions from the open model. Never load
            # files, audio paths or renderer settings from an imported take.
            takes.append(Take(by_key[name], item.get("start"), item.get("end"), item.get("speed", 1.),
                              item.get("reverse", False), item.get("transition", "cut"), item.get("overlap", 0.),
                              item.get("mute", False), item.get("gain", 1.)))
        return cls.build(takes)

    @classmethod
    def load(cls, path: Path, clips):
        return cls.read(recipes.read(path), clips)

    def save(self, path: Path):
        recipes.save(path, self.data())

    def problem(self, options):
        if options.format == "pose" or options.end > self.duration + 1e-7:
            return "range"
        return options.problem(duration=self.duration)

    async def export(self, player, target, options, *, keep_view, editor=None, origin="", on_frame=None,
                     progress=lambda _x: None, cancelled=lambda: False):
        options = replace(options, audio_cues=self.sounds)
        if issue := self.problem(options):
            raise ValueError(f"Invalid sequence: {issue}")
        if cancelled():
            raise InterruptedError
        if target is not None:
            await render.protect_source(player, target, options.format, origin=origin)
        if editor is None:
            source = player.clone()
            if keep_view and player._view_transform:
                source.set_view(*player._view_transform)

        async def open_take(take, times):
            if editor is not None:
                return await editor.export_animation(None, options, keep_view=keep_view, progress=lambda _x: None,
                                                     cancelled=cancelled, motion_name=take.clip.key, samples=times)
            return await render.export(source, None, options, keep_view=keep_view, cancelled=cancelled,
                                       motion=take.clip.motion, samples=times)

        frames = self.frames(options.timeline(), open_take, cancelled)
        return await render._write(frames, target, options, progress, cancelled, on_frame)

    async def frames(self, times, open_take, cancelled):
        """Keep at most two adjacent renderers. Close both on cancel or single-frame preview."""
        starts = {}
        for section in self.sections:
            first = bisect_left(times, section.start - 1e-10)
            stop = bisect_left(times, section.end - 1e-10)
            if first < stop:
                starts.setdefault(first, []).append((section, stop))
        active = []
        async with AsyncExitStack() as stack:
            for index, seconds in enumerate(times):
                if cancelled():
                    raise InterruptedError
                for section, stop in starts.get(index, ()):
                    positions = tuple(section.take.sample(t - section.start) for t in times[index:stop])
                    stream = await open_take(section.take, positions)
                    await stack.enter_async_context(aclosing(stream))
                    active.append((section, stop, stream))
                if not 1 <= len(active) <= 2:
                    raise ValueError("Invalid sequence overlap.")
                images = []
                for current, until, stream in active:
                    try:
                        images.append(await anext(stream))
                    except StopAsyncIteration as exc:
                        raise RuntimeError(f"Incomplete frames for {current.take.clip.label}") from exc
                    if index + 1 == until:
                        await stream.aclose()
                if len(images) == 1:
                    yield images[0]
                else:
                    incoming = active[-1][0]
                    weight = (seconds - incoming.start) / incoming.fade
                    yield await asyncio.to_thread(transition, *images, incoming.take.transition, weight)
                active = [a for a in active if index + 1 < a[1]]


def transition(a, b, mode, weight):
    """Blend premultiplied colors so transparent edges retain their saturation."""
    if weight <= 0:
        return a
    if weight >= 1:
        return b
    if mode == "dissolve":
        return Image.blend(a.convert("RGBa"), b.convert("RGBa"), weight).convert("RGBA")
    if mode == "dip":
        picture = a if weight < .5 else b
        return Image.blend(picture.convert("RGBa"), Image.new("RGBa", a.size), 1 - abs(1 - 2 * weight)).convert("RGBA")
    split = round(a.width * weight)
    output = Image.new("RGBA", a.size)
    if mode == "slide":
        output.paste(a, (-split, 0))
        output.paste(b, (a.width - split, 0))
    elif mode == "wipe":
        output.paste(a, (0, 0))
        if split:
            output.paste(b.crop((0, 0, split, a.height)), (0, 0))
    else:
        raise ValueError(f"Unknown transition: {mode}")
    return output
