"""Fonts for the browser editions: Flutter draws text itself and cannot use the system's.

    pixi run web-fonts

Flutter asks for the pieces of Noto it needs while text appears.  Their
names are in its engine; this fetches the Chinese, Japanese, Korean and
symbol families from Google Fonts into ``.native/webfonts`` (about 8 MB,
SIL Open Font License), so the pages need no other site.
"""
from __future__ import annotations

import re
import sys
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


def fetch(name: str) -> int:
    with urllib.request.urlopen(SOURCE + name, timeout=30) as response:
        data = response.read()
    if data[:4] not in (b"wOF2", b"\0\1\0\0", b"OTTO"):
        raise SystemExit(f"{name} is not a font")
    target = FONTS / name
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    part.write_bytes(data)
    part.replace(target)
    return len(data)


def ensure() -> Path:
    if missing := [name for name in names() if not (FONTS / name).is_file()]:
        print(f"Fetching {len(missing)} pieces of Noto fonts…", flush=True)
        with ThreadPoolExecutor(12) as pool:
            print(f"{sum(pool.map(fetch, missing)) / 1e6:.0f} MB in {FONTS.relative_to(ROOT)}")
    return FONTS


if __name__ == "__main__":
    try:
        ensure()
    except OSError as error:
        # Without them only Latin text is drawn.
        print(f"The fonts could not be fetched: {error}", file=sys.stderr)
        raise SystemExit(1) from None
