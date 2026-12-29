"""Draw an animation off screen and write an animated image, video, PNG sequence or texture pages."""
from __future__ import annotations

import asyncio
import math
import re
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import ExitStack, aclosing, suppress
from dataclasses import dataclass, replace
from pathlib import Path

from flet_anim._sources import is_source
from PIL import Image, ImageColor

from .. import edition
from ..studio import toolchain
from ..studio.animation_export import (
    FOLDERS,
    MAX_MEMORY_BYTES,
    STREAMED,
    SUFFIXES,
    VIDEO_FORMATS,
    VIDEO_QUALITY,
    estimated_memory,
    frame_count,
    frame_times,
    output_frame,
    output_path,
    stream_writer,
    video_encoder,
)
from ..studio.frame_packages import SheetGrid
from ..studio.soundtrack import Cue, Mix, Soundtrack
from .recipes import SourceFileError
from .scene import Scene

MAX_FRAMES = 10_000
PREVIEW_FRAMES = 60
PREVIEW_PIXELS = 320 * 320 * PREVIEW_FRAMES
PreviewFrame = Callable[[Image.Image], None]
FrameStream = AsyncGenerator[Image.Image]


@dataclass(frozen=True)
class Inspection:
    """Select an output frame while keeping the export clock and warm-up intact."""
    index: int
    replay: bool = True


@dataclass(frozen=True)
class ExportOptions:
    format: str = "gif"
    width: int = 512
    height: int = 512
    fps: float = 25
    start: float = 0.0  # seconds of the animation
    end: float = 1.0
    speed: float = 1.0
    background: str = ""  # "#rrggbb", or empty for transparent

    include_manual: bool = True
    pose_values: tuple[tuple[str, float], ...] = ()  # exact editor pose captured when opening the PNG dialog
    lossless_webp: bool = False
    quality: int = 90
    plays: int = 0
    gif_threshold: int = 128
    gif_colors: int = 256
    trim_pose: bool = False
    sheet_size: int = 4096
    sheet_padding: int = 1
    sheet_columns: int = 0
    audio_path: str = ""
    audio_motion: bool = False
    audio_offset: float = 0.0
    audio_gain: float = 1.0
    audio_cues: tuple[Cue, ...] = ()
    scene: Scene = Scene()
    include_scene: bool = True
    video_quality: str = "standard"
    inspect: Inspection | None = None

    @property
    def audio(self) -> Soundtrack | Mix | None:
        if self.format in VIDEO_FORMATS and self.audio_motion and self.audio_cues:
            return Mix(self.audio_cues, self.start, self.end, self.speed, self.output_seconds, self.audio_offset, self.audio_gain)
        if self.format in VIDEO_FORMATS and self.audio_path:
            return Soundtrack(self.audio_path, self.start, self.end, self.speed, self.output_seconds, self.audio_offset, self.audio_gain)
        return None

    @property
    def grid(self) -> SheetGrid:
        return SheetGrid((self.width, self.height), self.sheet_size, self.sheet_padding, self.sheet_columns)

    @property
    def fixed_rate(self) -> bool:
        """Movies and loose frames have no per-frame duration field."""
        return self.format in ("png", "pose", *VIDEO_FORMATS)

    @property
    def streamed(self) -> bool:
        return self.format in STREAMED

    @property
    def frames(self) -> int:
        if self.format == "pose":
            return 1
        return frame_count(self.start, self.end, self.fps, self.speed)

    @property
    def output_seconds(self) -> float:
        """Duration on the output clock, rounded only to the format's time unit."""
        if self.format == "pose":
            return 0.0
        if self.fixed_rate:
            return self.frames / self.fps
        ticks = 100 if self.format == "gif" else 1000
        # Normalize subtraction noise before rounding a half-tick, e.g. 0.725 - 0.65.
        return max(self.frames, round(round((self.end - self.start) / self.speed * ticks, 9))) / ticks

    @property
    def frame_interval(self) -> float:
        """How far live effects and the encoder advance, independent of scene speed."""
        return 1 / self.fps if self.fixed_rate else self.output_seconds / self.frames

    def sample_clip(self) -> ExportOptions | None:
        """A short, reduced playback sample, bounded to 60 frames and 25 MiB of raw pixels."""
        if self.format == "pose" or self.problem() or self.frames < 2:
            return None
        seconds = min(4.0, (self.end - self.start) / self.speed)
        rate = min(self.fps, 30.0, PREVIEW_FRAMES / seconds)
        end = min(self.end, self.start + 4.0 * self.speed)
        count = frame_count(self.start, end, rate, self.speed)
        if not 2 <= count <= PREVIEW_FRAMES:
            return None
        # Preserve the aspect ratio even for very thin output, where one
        # dimension would otherwise fall below the renderer minimum.
        available = math.sqrt(PREVIEW_PIXELS / (count * self.width * self.height))
        scale = max(16 / min(self.width, self.height), min(1.0, 640 / max(self.width, self.height), available))
        sample = replace(self, width=round(self.width * scale), height=round(self.height * scale), end=end, fps=rate)
        return None if sample.problem() else sample

    def problem(self, *, duration: float | None = None) -> str:
        """Return the first validation problem, or an empty string when ready."""
        if self.format not in SUFFIXES:
            return "format"
        if not math.isfinite(self.start) or self.start < 0:
            return "range"
        if self.format != "pose" and not (math.isfinite(self.end) and self.start < self.end):
            return "range"
        if self.format != "pose" and duration is not None and duration > 0 and self.start >= duration:
            return "start"
        if not all(type(value) is int and 16 <= value <= 4096 for value in (self.width, self.height)):
            return "size"
        if not (math.isfinite(self.fps) and math.isfinite(self.speed) and self.fps > 0 and self.speed > 0):
            return "rate"
        if self.format in VIDEO_FORMATS and self.video_quality not in VIDEO_QUALITY:
            return "video_quality"
        if self.background and not re.fullmatch("#[0-9A-Fa-f]{6}", self.background):
            return "background"
        if self.format in ("gif", "webp", "apng") and (type(self.plays) is not int or not 0 <= self.plays <= 65535):
            return "plays"
        if self.format == "webp" and (type(self.quality) is not int or not 0 <= self.quality <= 100):
            return "quality"
        if self.format == "gif" and (type(self.gif_threshold) is not int or type(self.gif_colors) is not int
                                    or not 1 <= self.gif_threshold <= 255 or not 2 <= self.gif_colors <= 256):
            return "palette"
        # Both the effect clock and the animation clock have a 60 s renderer limit.
        if self.format != "pose" and (1 / self.fps > 60 or self.speed / self.fps > 60):
            return "interval"
        # GIF stores hundredths of a second and WebP stores milliseconds.
        if self.fps > {"gif": 100, "webp": 1000, "apng": 1000, "sheet": 1000}.get(self.format, math.inf):
            return "precision"
        try:
            count = self.frames
        except ValueError:
            return "frames"
        if self.inspect and (type(self.inspect.index) is not int or not 0 <= self.inspect.index < count):
            return "frames"
        if count > MAX_FRAMES:
            return "frames"
        if self.format == "sheet":
            try:
                _ = self.grid
            except ValueError:
                return "grid"
        if not self.fixed_rate and (self.frame_interval > 60 or (self.end - self.start) / count > 60):
            return "interval"
        # In Pyodide even the temporary filesystem lives in memory.
        if edition.in_browser() and estimated_memory(count, self.width, self.height) > MAX_MEMORY_BYTES:
            return "memory"
        if audio := self.audio:
            try:
                audio.args(self.format)
            except (OSError, ValueError, RuntimeError, OverflowError):
                return "audio"
        if self.format in VIDEO_FORMATS and video_encoder(str(toolchain.find_ffmpeg() or ""), self.format) is None:
            return "encoder"
        return ""

    def timeline(self, *, duration: float | None = None) -> list[float]:
        """Apply the same limits to programmatic exports as to the dialog."""
        if problem := self.problem(duration=duration):
            raise ValueError(f"Invalid animation export: {problem}")
        if self.format == "pose":
            return [self.start]
        times = frame_times(self.start, self.end, self.fps, self.speed, fit_to_range=not self.fixed_rate)
        if self.inspect and not self.inspect.replay:
            return [times[self.inspect.index]]
        return times


class EmptyPoseError(ValueError):
    """There are no visible pixels from which to crop the requested pose."""


async def protect_source(player, target: Path, fmt: str, *, origin: str = "") -> None:
    """Include the original model when the preview is showing an edited copy."""
    # Texture pages and PNG sequences always go into a new directory.
    output = output_path(target, fmt)
    if fmt in FOLDERS or not output.exists():
        return

    def belongs_to_model():
        paths = [Path(player.src)]
        if origin and Path(origin).is_file() and Path(origin) not in paths:
            paths.append(Path(origin))
        return any(is_source(output, path, player._options) for path in paths)

    if await asyncio.to_thread(belongs_to_model):
        raise SourceFileError(str(output))


async def checked_frame(session, delta, *commands):
    """Stop before encoding if any renderer frame failed, including the initial pose."""
    frame = await session.frame(delta, *commands)
    for kind, data in frame.events:
        if kind == "error":
            raise RuntimeError(str(data))
    return frame


class ScrubSession:
    """Reuse one fixed actor, framing and look while sampling poses. Close on tool exit."""

    def __init__(self):
        self._session = None
        self._lock = asyncio.Lock()
        self._seekable = False
        self._bones = set()
        self._closed = False

    async def _release(self):
        if self._session is not None:
            session, self._session = self._session, None
            await session.close()
        self._bones.clear()

    async def close(self):
        self._closed = True
        async with self._lock:
            await self._release()

    async def draw(self, actor, look, *, seconds=None, pose=()):
        async with self._lock:
            if self._closed:
                raise InterruptedError
            # A new slider event cancels its predecessor. Finish the in-flight
            # transport request so a stale reply cannot become the next pose.
            work = asyncio.create_task(self._draw(actor, look, seconds, pose))
            try:
                return await asyncio.shield(work)
            except asyncio.CancelledError:
                with suppress(Exception):
                    await work
                raise

    async def _draw(self, actor, look, seconds, pose):
        try:
            first = self._session is None
            if first:
                self._session = await actor.session().__aenter__()
                await checked_frame(self._session, 0)
            if first or seconds is None:
                selected = {c[1] for c in pose if c[0] == "bone"}
                release = [("bone", name, None) for name in self._bones - selected]
                frame = await checked_frame(self._session, 0, *(look if first else ()), *release, *pose)
                self._bones = selected
                self._seekable = bool(frame.state.get("duration"))
            if seconds is not None and (not first or seconds):
                seek = [("seek", seconds)] if self._seekable else ()
                frame = await checked_frame(self._session, 0, *seek)
            return frame.image()
        except BaseException:
            await self._release()
            raise


async def export(player, target: Path | None, options: ExportOptions, *, keep_view: bool = False, origin: str = "",
                 motion: str | tuple[str, int] | None = None, samples: tuple[float, ...] | None = None, scrub: ScrubSession | None = None,
                 progress: Callable[[float], None] = lambda _part: None,
                 cancelled: Callable[[], bool] = lambda: False, on_frame: PreviewFrame | None = None) -> Path | Image.Image | FrameStream:
    """With no file target, preview one frame or send a sample clip to on_frame."""
    if cancelled():
        raise InterruptedError
    times = options.timeline() if samples is None else samples
    if target is not None:
        await protect_source(player, target, options.format, origin=origin)
    override = {}
    if motion is not None:
        override = {"animation" if isinstance(motion, str) else "motion": motion, "loop": False}
    copy = player.clone(width=options.width, height=options.height, pixel_ratio=1, **override)
    commands = [c for c in copy._changes() if c[0] not in ("highlight", "bones", "play_window")]
    if not keep_view:
        commands = [c for c in commands if c[0] != "camera_tracks"]
    if motion is not None:
        commands = [c for c in commands if c[0] != "setup_pose"]
    if not options.include_manual:
        commands = [c for c in commands if c[0] != "parameter"]
    if copy._options.get("expression") and hasattr(copy, "settle_expression"):
        commands.append(("settle_expression",))
    if keep_view and player._view_transform:
        commands.append(("view", *player._view_transform))

    async def render():
        if scrub is not None and samples is not None and len(times) == 1:
            yield await scrub.draw(copy, commands, seconds=times[0])
            return
        async with copy.session() as session:
            await checked_frame(session, 0)  # the first pose decides the framing, as on screen
            frame = await checked_frame(session, 0, *commands)
            if times[0]:
                if frame.state.get("duration"):
                    if options.format != "pose" and times[0] >= frame.state["duration"]:
                        raise ValueError("Invalid animation export: start is outside the motion")
                    frame = await checked_frame(session, 0, ("seek", times[0]))
                else:
                    frame = await checked_frame(session, times[0])
            yield frame.image()
            for before, now in zip(times[:-1], times[1:], strict=True):
                if cancelled():
                    raise InterruptedError
                step = now - before
                if not 0 <= step <= 60:
                    yield (await checked_frame(session, 0., ("seek", now))).image()
                else:
                    yield (await checked_frame(session, step)).image()

    if samples is not None:
        return render()
    return await _write(render(), target, options, progress, cancelled, on_frame)


async def export_poses(copy, target: Path | None, options: ExportOptions, pose: Callable[[float], list[tuple]], look: list[tuple] = (), *,
                       settle: Callable[..., Awaitable[None]] | None = None, animate: bool = False, origin: str = "", duration: float | None = None,
                       progress: Callable[[float], None] = lambda _part: None,
                       cancelled: Callable[[], bool] = lambda: False, on_frame: PreviewFrame | None = None,
                       samples: tuple[float, ...] | None = None, scrub: ScrubSession | None = None,
                       observe: Callable[[float, dict], None] | None = None) -> Path | Image.Image | FrameStream:
    """Render the keyed frames, including the same warm-up in file and preview modes."""
    if cancelled():
        raise InterruptedError
    times = options.timeline(duration=duration) if samples is None else samples
    if target is not None:
        await protect_source(copy, target, options.format, origin=origin)
    step = options.frame_interval

    async def render():
        if scrub is not None and target is None and not (observe or settle or animate):
            for seconds in times:
                if cancelled():
                    raise InterruptedError
                yield await scrub.draw(copy, look, pose=pose(seconds))
            return
        async with copy.session() as session:
            await checked_frame(session, 0)
            first = await checked_frame(session, 0, *look, *pose(times[0]))
            if settle is not None:
                await settle(session, times, step)
            for index, seconds in enumerate(times):
                if cancelled():
                    raise InterruptedError
                # A keyed pose or an explicit seek already specifies the exact time.
                # Live effects such as blinking still need their own clock.
                frame = first
                if index or settle is not None:
                    frame = await checked_frame(session, step if settle or animate else 0, *pose(seconds))
                if observe:
                    observe(seconds, frame.state)
                yield frame.image()
            if observe and times[-1] < options.end and not cancelled():
                # Bake a terminal key without changing the physics warm-up or emitted frame count.
                last = await checked_frame(session, options.end - times[-1], *pose(options.end))
                observe(options.end, last.state)

    if samples is not None:
        return render()
    return await _write(render(), target, options, progress, cancelled, on_frame)


def _crop(image, options):
    if options.format != "pose" or not options.trim_pose or options.background:
        return image
    bounds = image.getchannel("A").getbbox()
    if bounds is None:
        raise EmptyPoseError("There are no visible pixels in the pose")
    return image.crop(bounds)


async def _write(frames, target: Path | None, options: ExportOptions, progress, cancelled,
                 on_frame: PreviewFrame | None = None) -> Path | Image.Image:
    """Render and encode one frame at a time, including animated GIF and WebP."""
    interrupted = False

    def stopped():
        return interrupted or cancelled()

    async def encode(function, *args, **kwargs):
        # Cancelling an await does not stop the OS thread. Let it finish the
        # current write before removing its staged file or closing its pipe.
        nonlocal interrupted
        worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            interrupted = True
            with suppress(Exception):
                await worker
            raise

    if options.inspect and (target is not None or on_frame is not None):
        raise ValueError("A frame inspection cannot be saved or played as a clip.")
    if target and options.scene.layers:
        options.scene.protect(output_path(target, options.format))
    planes = await encode(options.scene.prepare, (options.width, options.height)) if options.include_scene and options.scene.active else None

    def composite(image):
        return _crop(planes.render(image) if planes else image, options)

    background = ImageColor.getrgb(options.background)[:3] if options.background else (255, 255, 255)
    if target is None:
        def preview(image):
            return output_frame(composite(image), options.format, transparent=not options.background, background=background,
                                gif_threshold=options.gif_threshold, gif_colors=options.gif_colors)

        async with aclosing(frames):
            first = await anext(frames)
            if options.inspect and options.inspect.replay:
                for index in range(options.inspect.index):
                    if stopped():
                        raise InterruptedError
                    first = await anext(frames)
                    progress((index + 1) / (options.inspect.index + 1))
            if stopped():
                raise InterruptedError
            if on_frame is not None:
                first = await asyncio.to_thread(preview, first)
                on_frame(first)
                async for image in frames:
                    if stopped():
                        raise InterruptedError
                    on_frame(await asyncio.to_thread(preview, image))
                return first
        # Release the original-resolution renderer before converting a single still.
        return await asyncio.to_thread(preview, first)
    total = options.frames
    ffmpeg = str(toolchain.find_ffmpeg() or "") if options.format in VIDEO_FORMATS else None
    rate = options.fps if options.fixed_rate else 1 / options.frame_interval
    audio = options.audio
    if audio:
        output = output_path(target, options.format)
        for path in audio.paths:
            if output.resolve() == Path(path).resolve() or output.exists() and output.samefile(path):
                raise SourceFileError(path)
    writer = stream_writer(target, options.format, rate, (options.width, options.height), count=total,
                           grid=options.grid if options.format == "sheet" else None, soundtrack=audio,
                           transparent=not options.background, background=background, ffmpeg=ffmpeg, cancelled=stopped,
                           plays=options.plays, lossless=options.lossless_webp, quality=options.quality,
                           gif_threshold=options.gif_threshold, gif_colors=options.gif_colors, video_quality=options.video_quality)
    with ExitStack() as stack:
        written, push = stack.enter_context(writer)

        def write_frame(image):
            push(composite(image))

        async with aclosing(frames):
            count = 0
            async for image in frames:
                if cancelled():
                    raise InterruptedError
                await encode(write_frame, image)
                count += 1
                progress(0.98 * count / total)
            if count != total:
                raise RuntimeError(f"Expected {total} frames, rendered {count}")
        # FFmpeg can spend time flushing its final frames.
        await encode(stack.close)
    progress(1.0)
    return written


def safe_name(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", text).strip(" .") or "animation"
