"""Encode tracked frame times and stream Pillow images independently of the renderer."""

from __future__ import annotations

import functools
import math
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable

from PIL import Image

from .frame_packages import SheetGrid, apng_writer, sheet_writer
from .raster_streams import gif_writer, webp_writer
from .soundtrack import Mix, Soundtrack

FORMATS = ("gif", "webp", "apng", "png", "sheet", "webm", "mp4", "mov")
FOLDERS = ("png", "sheet")
VIDEO_FORMATS = ("webm", "mp4", "mov")
STREAMED = ("pose", *FORMATS)
SUFFIXES = {"pose": ".png", "gif": ".gif", "webp": ".webp", "apng": ".apng", "png": "", "sheet": "", "webm": ".webm", "mp4": ".mp4", "mov": ".mov"}
# Preferred ffmpeg encoders per video format, best first:
# (name, options, keeps transparency).  Only VP8/VP9 in WebM carry alpha.
_VIDEO_ENCODERS = {
    "mp4": (
        ("libx264", ["-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"], False),
        ("h264_mf", ["-b:v", "12M", "-pix_fmt", "nv12"], False),
        ("libopenh264", ["-b:v", "12M", "-pix_fmt", "yuv420p"], False),
        ("mpeg4", ["-q:v", "2", "-pix_fmt", "yuv420p"], False),
    ),
    "mov": (
        ("prores_ks", ["-profile:v", "4444", "-vf", "scale=out_color_matrix=bt709:out_range=tv",
                       "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "iec61966-2-1"], True),
    ),
    "webm": (
        ("libvpx-vp9", ["-crf", "28", "-b:v", "0", "-row-mt", "1", "-deadline", "good"], True),
        ("libvpx", ["-crf", "8", "-b:v", "8M", "-auto-alt-ref", "0"], True),
    ),
}
VIDEO_QUALITY = ("small", "standard", "high")


def video_settings(encoder, quality):
    """Choose a preset without mutating the probed encoder's shared defaults."""
    if quality not in VIDEO_QUALITY:
        raise ValueError("Unknown video quality")
    name, base, keeps_alpha = encoder
    options = list(base)
    if quality != "standard":
        high = quality == "high"
        settings = {
            "libx264": {"-crf": "14" if high else "24"},
            "libvpx-vp9": {"-crf": "18" if high else "38"},
            "libvpx": {"-crf": "4" if high else "16", "-b:v": "18M" if high else "4M"},
            "h264_mf": {"-b:v": "25M" if high else "5M"},
            "libopenh264": {"-b:v": "25M" if high else "5M"},
            "mpeg4": {"-q:v": "1" if high else "6"},
        }
        for flag, value in settings.get(name, {}).items():
            options[options.index(flag) + 1] = value
    return name, options, keeps_alpha


# The browser edition's virtual filesystem shares its heap with the renderer.
MAX_MEMORY_BYTES = 2 * 1024 ** 3
_GIF_ALPHA_THRESHOLD = 128


def frame_count(start: float, end: float, fps: float, speed: float = 1.0) -> int:
    """Count frames without allocating the timeline while editing export settings."""
    fps, speed = float(fps), float(speed)
    if not (math.isfinite(fps) and fps > 0 and math.isfinite(speed) and speed > 0):
        raise ValueError("Frame rate and speed must be positive")
    span = float(end) - float(start)
    step = speed / fps
    if not math.isfinite(span) or not math.isfinite(step) or not step or not math.isfinite(span / step):
        raise ValueError("Unrepresentable animation range or frame interval")
    # A partial frame used to be discarded even when it covered almost
    # another full interval. Round once, before allocating or encoding.
    return max(1, round(round(span / step, 9)))


def frame_times(start: float, end: float, fps: float, speed: float = 1.0, *, fit_to_range: bool = False) -> list[float]:
    """Animation times of the frames for ``start``..``end`` (end excluded,
    so a looping export does not show the seam frame twice).

    ``speed`` is the playback speed: at 2× each output frame advances twice
    as much animation time, so the file plays twice as fast. Animated image
    formats can fit their timestamps to the exact duration of the selection.
    """
    count = frame_count(start, end, fps, speed)
    step = (float(end) - float(start)) / count if fit_to_range else float(speed) / float(fps)
    return [float(start) + index * step for index in range(count)]


def frame_duration_ms(fps: float) -> int:
    return max(1, round(1000.0 / float(fps)))


def estimated_memory(frame_count: int, width: int, height: int) -> int:
    """Worst-case raw frame volume, used to budget in-browser storage."""
    return int(frame_count) * int(width) * int(height) * 4


def output_path(path: str | Path, fmt: str) -> Path:
    """``path`` with the format's suffix (a folder for a PNG sequence)."""
    path = Path(path)
    suffix = SUFFIXES[fmt]
    if fmt == "sheet":
        return path
    if fmt == "png":
        return path.with_suffix("") if path.suffix.lower() == ".png" else path
    return path if path.suffix.lower() == suffix else path.with_suffix(suffix)


def _flatten(image: Image.Image, background: tuple[int, int, int]) -> Image.Image:
    canvas = Image.new("RGB", image.size, tuple(background))
    canvas.paste(image, mask=image.getchannel("A"))
    return canvas


def _gif_frame(image: Image.Image, transparent: bool, background: tuple[int, int, int], threshold, colors) -> Image.Image:
    """A palette frame; with transparency, index 255 marks clear pixels.

    Reserve the last color for transparency. Keep invisible RGB out of the visible palette.
    """
    if not 2 <= colors <= 256 or not 1 <= threshold <= 255:
        raise ValueError("Invalid GIF palette or alpha threshold.")
    if not transparent:
        return _flatten(image, background).quantize(colors=colors, method=Image.Quantize.MEDIANCUT)
    clear = image.getchannel("A").point(lambda alpha: 255 if alpha < threshold else 0)
    rgb = image.convert("RGB")
    rgb.paste((0, 0, 0), mask=clear)
    frame = rgb.quantize(colors=colors - 1, method=Image.Quantize.MEDIANCUT)
    frame.paste(255, mask=clear)
    frame.info["transparency"] = 255
    return frame


def video_size(size, fmt):
    """4:2:0 needs even dimensions. Keep the exact requested size for 4:4:4:4."""
    w, h = size
    return (w + w % 2, h + h % 2) if fmt in ("mp4", "webm") else size


def output_frame(image: Image.Image, fmt: str, *, transparent: bool, background: tuple[int, int, int],
                 gif_threshold=_GIF_ALPHA_THRESHOLD, gif_colors=256) -> Image.Image:
    """Apply the output palette, background and video padding before encoding or previewing."""
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    if fmt == "gif":
        return _gif_frame(image, transparent, background, gif_threshold, gif_colors)
    alpha = transparent and fmt != "mp4"
    frame = image if alpha else _flatten(image, background)
    even = video_size(frame.size, fmt)
    if even != frame.size:
        padded = Image.new(frame.mode, even, (0, 0, 0, 0) if alpha else tuple(background))
        padded.paste(frame, (0, 0))
        return padded
    return frame


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


@functools.lru_cache(maxsize=8)
def _ffmpeg_encoders(ffmpeg: str) -> frozenset[str]:
    result = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=30, creationflags=_no_window())
    names = set()
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] == "V":
            names.add(parts[1])
    return frozenset(names)


def video_encoder(ffmpeg: str | None, fmt: str):
    """(name, options, keeps_alpha) of the best encoder ffmpeg offers, else None."""
    if not ffmpeg or fmt not in _VIDEO_ENCODERS:
        return None
    try:
        available = _ffmpeg_encoders(str(ffmpeg))
    except (OSError, subprocess.SubprocessError):
        return None
    return next((encoder for encoder in _VIDEO_ENCODERS[fmt] if encoder[0] in available), None)


@contextmanager
def _write_video(size: tuple[int, int], target: Path, fmt: str, fps: float, *, transparent: bool,
                 background: tuple[int, int, int], ffmpeg: str | None, soundtrack: Soundtrack | Mix | None = None,
                 video_quality: str = "standard"):
    encoder = video_encoder(ffmpeg, fmt)
    if encoder is None:
        raise RuntimeError(f"ffmpeg with a {fmt.upper()} encoder is required")
    name, options, keeps_alpha = video_settings(encoder, video_quality)
    alpha = transparent and keeps_alpha
    even = video_size(size, fmt)
    pixel_format = "rgba" if alpha else "rgb24"
    if fmt == "mov":
        options = options + (["-pix_fmt", "yuva444p10le", "-alpha_bits", "16"] if alpha else ["-pix_fmt", "yuv444p10le"])
    elif alpha:
        options = options + ["-pix_fmt", "yuva420p"]
    elif fmt == "webm":
        options = options + ["-pix_fmt", "yuv420p"]
    command = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", pixel_format, "-s", f"{even[0]}x{even[1]}", "-framerate", f"{fps:.12g}",
               "-i", "-", *(soundtrack.args(fmt) if soundtrack else ["-an"]), "-c:v", name, *options]
    if fmt in ("mp4", "mov"):
        command += ["-movflags", "+faststart"]
    command.append(str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors,
                                   creationflags=_no_window())

        def push(image):
            if image.size != size:
                raise ValueError("All video frames must have the same size")
            frame = output_frame(image, fmt, transparent=alpha, background=background)
            process.stdin.write(frame.tobytes())

        try:
            yield push
            process.stdin.close()
            code = process.wait()
        except BaseException as error:
            process.kill()
            code = process.wait()
            try:
                process.stdin.close()
            except OSError:
                pass
            if not isinstance(error, BrokenPipeError) or not code:
                raise
        if code != 0:
            errors.seek(0)
            detail = errors.read().decode("utf-8", "replace").strip().splitlines()[-3:]
            raise RuntimeError(f"ffmpeg ({name}) failed: " + " ".join(detail))


@contextmanager
def stream_writer(target, fmt, fps, size, *, transparent, background, ffmpeg, cancelled=None, grid=None, count=None, soundtrack=None,
                  plays=0, quality=90, lossless=False, gif_threshold=_GIF_ALPHA_THRESHOLD, gif_colors=256, video_quality="standard"):
    """Accept one image at a time. Only publish a complete sequence or file."""
    if ((fmt in ("gif", "webp", "apng") and (type(plays) is not int or not 0 <= plays <= 65535))
            or (fmt == "webp" and (type(quality) is not int or not 0 <= quality <= 100))):
        raise ValueError("Invalid playback count or WebP quality.")
    target = output_path(target, fmt)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fuwamado-", dir=target.parent) as folder:
        staged = Path(folder) / ("frames" if fmt in FOLDERS else "output" + SUFFIXES[fmt])
        if fmt in FOLDERS:
            staged.mkdir()
            original = target
            number = 1
            while target.exists() or target.is_symlink():
                number += 1
                target = original.with_name(f"{original.name} {number}")
        if fmt in VIDEO_FORMATS:
            with _write_video(size, staged, fmt, fps, transparent=transparent, background=background, ffmpeg=ffmpeg,
                              soundtrack=soundtrack, video_quality=video_quality) as push:
                yield target, push
        elif fmt in ("gif", "webp", "apng", "sheet"):
            if fmt == "gif":
                writer = gif_writer(staged, size, fps, alpha=transparent, plays=plays)
            elif fmt == "webp":
                writer = webp_writer(staged, size, fps, alpha=transparent, background=background, plays=plays,
                                     quality=quality, lossless=lossless)
            elif fmt == "apng":
                writer = apng_writer(staged, size, fps, alpha=transparent, plays=plays)
            else:
                writer = sheet_writer(staged, grid or SheetGrid(size), fps, count=count)
            with writer as accept:
                def push(image):
                    accept(output_frame(image, fmt, transparent=transparent, background=background,
                                        gif_threshold=gif_threshold, gif_colors=gif_colors))

                yield target, push
        elif fmt in ("png", "pose"):
            count = 0

            def push(image):
                nonlocal count
                if fmt == "pose" and count:
                    raise ValueError("A single pose needs exactly one frame")
                count += 1
                frame = output_frame(image, fmt, transparent=transparent, background=background)
                file = staged if fmt == "pose" else staged / f"frame_{count:04d}.png"
                frame.save(file, format="PNG")

            yield target, push
            if not count:
                raise ValueError("No frames to export")
        else:
            raise ValueError(f"Not a streaming format: {fmt}")
        if cancelled is not None and cancelled():
            raise InterruptedError("Animation export cancelled")
        if fmt in FOLDERS and (target.exists() or target.is_symlink()):
            raise FileExistsError(target)
        staged.replace(target)


def write_animation(frames: Iterable[Image.Image], output: str | Path, fmt: str, fps: float, *,
                    transparent: bool = True, background: tuple[int, int, int] = (255, 255, 255),
                    quality: int = 90, lossless: bool = False, progress=None, cancelled=None, ffmpeg: str | None = None,
                    grid: SheetGrid | None = None, plays: int = 0, gif_threshold: int = 128, gif_colors: int = 256,
                    video_quality: str = "standard") -> Path:
    """Write RGBA ``frames`` and return the file (or PNG folder) written.

    ``progress(index)`` is called after each frame is taken; ``cancelled()``
    returning true discards the staged result. Existing PNG folders are kept.  WebM and MP4 need
    ``ffmpeg``; MP4 has no alpha, so it is always flattened on ``background``.
    ``lossless`` keeps the exact visible colors of a WebP animation.
    """
    if fmt not in SUFFIXES:
        raise ValueError(f"Unknown animation format: {fmt}")
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("Frame rate must be positive")
    from itertools import chain
    iterator = iter(frames)
    first = next(iterator, None)
    if first is None:
        raise ValueError("No frames to export")
    count = len(frames) if hasattr(frames, "__len__") else None
    with stream_writer(output, fmt, fps, first.size, transparent=transparent, background=background, ffmpeg=ffmpeg,
                       cancelled=cancelled, grid=grid, count=count, plays=plays, quality=quality, lossless=lossless,
                       gif_threshold=gif_threshold, gif_colors=gif_colors, video_quality=video_quality) as (target, push):
        for index, frame in enumerate(chain((first,), iterator)):
            if cancelled is not None and cancelled():
                raise InterruptedError("Animation export cancelled")
            push(frame)
            if progress is not None:
                progress(index)
    return target


__all__ = [
    "FORMATS", "FOLDERS", "MAX_MEMORY_BYTES", "VIDEO_FORMATS", "estimated_memory", "frame_count", "frame_duration_ms", "frame_times",
    "output_path", "output_frame", "video_encoder", "write_animation", "STREAMED", "stream_writer",
]
