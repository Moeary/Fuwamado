"""Draw an animation off screen and write it as GIF, WebP, PNG pictures, WebM or MP4."""
from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from PIL import ImageColor

from ..studio import toolchain
from ..studio.animation_export import (
    MAX_MEMORY_BYTES,
    VIDEO_FORMATS,
    estimated_memory,
    frame_times,
    video_encoder,
    write_animation,
)

MAX_FRAMES = 10_000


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

    @property
    def frames(self) -> int:
        return len(frame_times(self.start, self.end, self.fps, self.speed))

    def problem(self) -> str:
        """Why this cannot be exported: "range", "size", "frames", "memory", "encoder" or empty."""
        if self.end <= self.start:
            return "range"
        if not (16 <= self.width <= 4096 and 16 <= self.height <= 4096):
            return "size"
        if self.frames > MAX_FRAMES:
            return "frames"
        if estimated_memory(self.frames, self.width, self.height) > MAX_MEMORY_BYTES:
            return "memory"
        if self.format in VIDEO_FORMATS and video_encoder(str(toolchain.find_ffmpeg() or ""), self.format) is None:
            return "encoder"
        return ""


async def export(player, target: Path, options: ExportOptions, *, keep_view: bool = False,
                 progress: Callable[[float], None] = lambda _part: None,
                 cancelled: Callable[[], bool] = lambda: False) -> Path:
    """Draw ``player``'s animation as it looks now in a renderer of its own. Raises InterruptedError when cancelled."""
    copy = player.clone(width=options.width, height=options.height, pixel_ratio=1)
    commands = [c for c in copy._changes() if c[0] not in ("highlight", "bones")]
    if keep_view and player._view_transform:
        commands.append(("view", *player._view_transform))
    times = frame_times(options.start, options.end, options.fps, options.speed)
    images = []
    async with copy.session() as session:
        await session.frame(0)  # the first pose decides the framing, as on screen
        frame = await session.frame(times[0], *commands)
        if errors := [data for kind, data in frame.events if kind == "error"]:
            raise RuntimeError(str(errors[0]))
        images.append(frame.image())
        for before, now in zip(times[:-1], times[1:], strict=True):
            if cancelled():
                raise InterruptedError
            images.append((await session.frame(now - before)).image())
            progress(len(images) / len(times) * 0.8)
    return await _write(images, target, options, progress, cancelled)


async def export_poses(copy, target: Path, options: ExportOptions, pose: Callable[[float], list[tuple]], look: list[tuple] = (), *,
                       settle: Callable[..., Awaitable[None]] | None = None,
                       progress: Callable[[float], None] = lambda _part: None,
                       cancelled: Callable[[], bool] = lambda: False) -> Path:
    """Draw ``copy``, an unmounted player, once for every frame with the commands ``pose(seconds)`` gives."""
    times = frame_times(options.start, options.end, options.fps, options.speed)
    step = 1 / options.fps
    images = []
    async with copy.session() as session:
        await session.frame(0)
        frame = await session.frame(0, *look, *pose(times[0]))
        if errors := [data for kind, data in frame.events if kind == "error"]:
            raise RuntimeError(str(errors[0]))
        if settle is not None:
            await settle(session, times, step)
        for index, seconds in enumerate(times):
            if cancelled():
                raise InterruptedError
            images.append((await session.frame(step if index or settle else 0, *pose(seconds))).image())
            progress(len(images) / len(times) * 0.8)
    return await _write(images, target, options, progress, cancelled)


async def _write(images: list, target: Path, options: ExportOptions, progress, cancelled) -> Path:
    background = ImageColor.getrgb(options.background)[:3] if options.background else (255, 255, 255)
    total = len(images)
    loop = asyncio.get_running_loop()
    return await asyncio.to_thread(
        write_animation, images, target, options.format, options.fps, transparent=not options.background,
        background=background, ffmpeg=str(toolchain.find_ffmpeg() or "") or None, cancelled=cancelled,
        progress=lambda index: loop.call_soon_threadsafe(progress, 0.8 + 0.2 * (index + 1) / total))


def safe_name(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", text).strip(" .") or "animation"
