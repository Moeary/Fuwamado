"""Plan and publish a complete, portable folder of independent animation exports."""
from __future__ import annotations

import asyncio
import json
import math
import shutil
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from .. import edition
from ..studio.animation_export import MAX_MEMORY_BYTES, SUFFIXES, estimated_memory
from .animation_render import ExportOptions, safe_name


@dataclass(frozen=True, slots=True)
class Clip:
    key: str
    label: str
    duration: float
    motion: str | tuple[str, int] | None = None  # runtime motion in the viewer, document key in the editor

    sound: str = ""

    def full(self, options: ExportOptions) -> ExportOptions:
        return replace(options, start=0.0, end=self.duration, audio_path=self.sound if options.audio_motion else options.audio_path)


def problem(clips: tuple[Clip, ...], options: ExportOptions) -> str:
    if not clips or options.format == "pose":
        return "range"
    total = 0
    for clip in clips:
        if not math.isfinite(clip.duration) or clip.duration <= 0:
            return "range"
        item = clip.full(options)
        if issue := item.problem():
            return issue
        total += item.frames
    if edition.in_browser() and estimated_memory(total, options.width, options.height) > MAX_MEMORY_BYTES:
        return "memory"
    return ""


def _base(index: int, key: str) -> str:
    # An ordinal also disambiguates names differing only in case or stripped punctuation.
    shortened = safe_name(key).encode("utf-8")[:150].decode("utf-8", "ignore").rstrip(" .")
    return f"{index:03d}_{shortened}"


async def write_batch(target: Path, clips: tuple[Clip, ...], options: ExportOptions, render, *, progress, cancelled) -> Path:
    """Render serially, weighting progress by frames. No published file until all clips pass."""
    if error := problem(clips, options):
        raise ValueError(f"Invalid batch: {error}")
    if cancelled():
        raise InterruptedError
    original = target
    target.parent.mkdir(parents=True, exist_ok=True)
    number = 1
    while target.exists() or target.is_symlink():
        number += 1
        target = original.with_name(f"{original.name} {number}")
    folder = Path(tempfile.mkdtemp(prefix=".fuwamado-batch-", dir=target.parent))
    total = sum(c.full(options).frames for c in clips)
    done, manifest = 0, []
    try:
        for index, clip in enumerate(clips, 1):
            if cancelled():
                raise InterruptedError
            item = clip.full(options)
            path = folder / (_base(index, clip.key) + SUFFIXES[item.format])

            def report(fraction: float, before=done, count=item.frames):
                progress(.99 * (before + fraction * count) / total)

            try:
                output = await render(clip, path, item, report)
            except InterruptedError:
                raise
            except Exception as exc:
                raise RuntimeError(f"{clip.label} · {exc}") from exc
            if cancelled() or output is None:
                raise InterruptedError
            if output.parent != folder or not output.exists():
                raise ValueError(f"Incomplete result for {clip.label}")
            done += item.frames
            manifest.append({"key": clip.key, "label": clip.label, "path": output.name, "sourceSeconds": clip.duration,
                             "frames": item.frames, "seconds": item.output_seconds, "audio": bool(item.audio)})
        details = {"version": 1, "format": options.format, "requestedFps": options.fps,
                   "speed": options.speed, "animations": manifest}
        (folder / "animations.json").write_text(json.dumps(details, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        if cancelled():
            raise InterruptedError
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        folder.rename(target)
    finally:
        if folder.exists():
            await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)
    progress(1.0)
    return target
