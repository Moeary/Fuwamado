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


def source(path: str | Path) -> str | bytes:
    if not edition.remote():
        return str(path)
    try:
        return _data(str(path), Path(path).stat().st_mtime_ns)
    except OSError:
        return str(path)  # shows the image's error_content
