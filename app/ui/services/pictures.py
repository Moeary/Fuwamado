"""What ``ft.Image`` gets for a picture file: its path on the desktop, its data where the page is elsewhere."""
from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image

from ... import edition

REDUCED = 2048  # px of the longer side of a texture on screen


@lru_cache(maxsize=256)
def _data(path: str, _stamp: int) -> bytes:
    return Path(path).read_bytes()


def reduced(data: bytes) -> bytes:
    """A picture file as it is, or made smaller when it is larger than any screen shows."""
    with Image.open(io.BytesIO(data)) as image:
        if max(image.size) <= REDUCED and image.format in ("PNG", "WEBP", "JPEG"):
            return data
        small = image.convert("RGBA")
    small.thumbnail((REDUCED, REDUCED))
    out = io.BytesIO()
    small.save(out, "PNG", compress_level=1)
    return out.getvalue()


def export_preview(image: Image.Image, side: int) -> bytes:
    """A small PNG for the dialog. Keep alpha, including a GIF's transparent palette entry."""
    if image.mode == "P":
        image = image.convert("RGBA")
    image.thumbnail((side, side), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=1)
    return out.getvalue()


def preview_loop(frames: list[Image.Image], seconds: float) -> bytes:
    """One in-memory loop for the client, including soft edges and the final frame delay."""
    if not 2 <= len(frames) <= 60:
        raise ValueError("Preview needs 2 to 60 frames")
    total = round(seconds * 1000)
    ends = [round(i * total / len(frames)) for i in range(len(frames) + 1)]
    delays = [b - a for a, b in zip(ends[:-1], ends[1:], strict=True)]
    images = [f if f.mode == "RGBA" else f.convert("RGBA") for f in frames]
    out = io.BytesIO()
    images[0].save(out, format="WEBP", save_all=True, append_images=images[1:], duration=delays, loop=0,
                   lossless=True, method=2, kmax=1, background=(0, 0, 0, 0))
    return out.getvalue()


def source(path: str | Path) -> str | bytes:
    if not edition.remote():
        return str(path)
    try:
        return _data(str(path), Path(path).stat().st_mtime_ns)
    except OSError:
        return str(path)  # shows the image's error_content
