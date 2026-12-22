"""What ``ft.Image`` gets for a picture file: its path on the desktop, its data where the page is elsewhere."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from ... import edition


@lru_cache(maxsize=256)
def _data(path: str, _stamp: int) -> bytes:
    return Path(path).read_bytes()


def source(path: str | Path) -> str | bytes:
    if not edition.remote():
        return str(path)
    try:
        return _data(str(path), Path(path).stat().st_mtime_ns)
    except OSError:
        return str(path)  # shows the image's error_content
