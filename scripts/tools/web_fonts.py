"""Fonts for the browser editions: Flutter draws text itself and cannot use the system's.

    pixi run web-fonts

Flutter asks for the pieces of Noto it needs while text appears.  Their
names are in its engine; this fetches the Chinese, Japanese, Korean and
symbol families from Google Fonts into ``.native/webfonts`` (about 8 MB,
SIL Open Font License), so the pages need no other site.
"""
from __future__ import annotations

import http.client
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / ".native" / "webfonts"
SOURCE = "https://fonts.gstatic.com/s/"
FAMILIES = ("notosanssc", "notosansjp", "notosanskr", "notosanssymbols", "notosanssymbols2")


def names() -> list[str]:
    engine = Path(find_spec("flet_web").origin).parent / "web" / "main.dart.js"
    found = re.findall(rf'"((?:{"|".join(FAMILIES)})/v\d+/[\w.-]+\.(?:woff2|ttf|otf))"', engine.read_text(encoding="utf-8"))
    if not found:
        raise SystemExit("No font names in Flutter's web engine: its format changed")
    return sorted(set(found))


def _valid(header: bytes, length: int) -> bool:
    if len(header) < 12:
        return False
    if header[:4] == b"wOF2":
        return length >= 48 and int.from_bytes(header[8:12], "big") == length
    return header[:4] in (b"\0\1\0\0", b"OTTO") and length >= 12 + 16 * int.from_bytes(header[4:6], "big")


def _cached(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            return _valid(stream.read(12), path.stat().st_size)
    except FileNotFoundError:
        return False


def fetch(name: str) -> int:
    for attempt in range(4):
        try:
            with urllib.request.urlopen(SOURCE + name, timeout=30) as response:
                data = response.read()
            if not _valid(data[:12], len(data)):
                raise OSError("invalid or truncated font")
            break
        except (OSError, http.client.HTTPException) as exc:
            permanent = isinstance(exc, urllib.error.HTTPError) and 400 <= exc.code < 500 and exc.code not in (408, 429)
            if permanent or attempt == 3:
                raise OSError(f"{name}: {exc}") from exc
            time.sleep(0.5 * 2**attempt)
    target = FONTS / name
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        part = Path(tmp) / "font.part"
        part.write_bytes(data)
        part.replace(target)
    return len(data)


def ensure() -> Path:
    if missing := [name for name in names() if not _cached(FONTS / name)]:
        print(f"Fetching {len(missing)} pieces of Noto fonts…", flush=True)
        with ThreadPoolExecutor(6) as pool:
            print(f"{sum(pool.map(fetch, missing)) / 1e6:.0f} MB in {FONTS.relative_to(ROOT)}")
    return FONTS


if __name__ == "__main__":
    try:
        ensure()
    except OSError as error:
        # Without them only Latin text is drawn.
        print(f"The fonts could not be fetched: {error}", file=sys.stderr)
        raise SystemExit(1) from None
