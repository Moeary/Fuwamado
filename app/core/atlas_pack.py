"""Build straight-alpha Spine texture atlases from loose artwork or untrimmed regions."""
from __future__ import annotations

import hashlib
import math
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

from ..studio.animation_editing import AnimationEditingError, _relative, _rename_directory
from ..studio.frame_packages import paste_extruded
from ..studio.paths import RUNTIME_TEMP_DIR
from ..studio.spine_sequence import Sequence
from .spine_geometry import skins

MAX_IMAGES = 8192
MAX_PIXELS = 128_000_000
FORMATS = (".png", ".webp", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".tga")


class ArtworkError(AnimationEditingError):
    """The referenced loose artwork could not be packed."""


def name_of(path):
    if (not isinstance(path, str) or ":" in path or path != path.strip() or not path
            or any(c in path for c in "\0\r\n\t") or len(path) > 1024):
        raise AnimationEditingError(f"Unsafe atlas region name: {path!r}")
    return path


def required(document):
    """Use paths, not attachment placeholders. A sequence needs all frames."""
    names = {}
    version = document["skeleton"]["spine"]
    for slots in skins(document).values():
        for entries in slots.values():
            for name, cell in entries.items():
                if cell.get("type", "region") not in ("region", "mesh", "linkedmesh", "weightedmesh", "skinnedmesh"):
                    continue
                if "sequence" in cell:
                    seq = Sequence.read(cell, name, version)
                    if seq.count > MAX_IMAGES:
                        raise AnimationEditingError("Too many sequence frames.")
                    for i in range(seq.count):
                        names[name_of(seq.path(i))] = None
                else:
                    names[name_of(cell.get("path") or cell.get("name") or name)] = None
                if len(names) > MAX_IMAGES:
                    raise AnimationEditingError("Too many atlas regions.")
    return tuple(names)


@dataclass(frozen=True)
class Item:
    name: str
    size: tuple[int, int]
    box: tuple[int, int, int, int]
    index: int = -1

    @property
    def dimensions(self):
        x, y, x1, y1 = self.box
        return x1 - x, y1 - y

    @classmethod
    def image(cls, name, image, trim=False, index=-1):
        rect = (0, 0, *image.size)
        if trim:
            rect = image.getchannel("A").getbbox() or (0, 0, 1, 1)
        return cls(name_of(name), image.size, rect, index)


@dataclass
class Page:
    width: int = 0
    height: int = 0
    entries: list = field(default_factory=list)
    shelves: list = field(default_factory=list)

    def place(self, item, limit, padding):
        w, h = item.dimensions
        w, h = w + 2 * padding, h + 2 * padding
        rows = [row for row in self.shelves if row[0] + w <= limit and row[2] >= h]
        if rows:
            row = min(rows, key=lambda r: (r[2], -r[0]))
        elif self.height + h <= limit and w <= limit:
            row = [0, self.height, h]
            self.shelves.append(row)
            self.height += h
        else:
            return False
        self.entries.append((item, row[0] + padding, row[1] + padding))
        row[0] += w
        self.width = max(self.width, row[0])
        return True

    def compose(self, fetch, padding):
        canvas = Image.new("RGBA", (self.width, self.height))
        for item, x, y in self.entries:
            image = fetch(item.name)
            if image.size != item.size:
                raise AnimationEditingError(f"Artwork changed while packing: {item.name}")
            paste_extruded(canvas, image.crop(item.box), x, y, padding)
        return canvas

    def text(self, name):
        # The original atlas spelling is accepted by the 3.8 and 4.x readers.
        parts = [name, f"size: {self.width}, {self.height}", "format: RGBA8888", "filter: Linear, Linear", "repeat: none"]
        for item, x, y in self.entries:
            w, h = item.dimensions
            left, _, _, bottom = item.box
            parts.extend([item.name, "  rotate: false", f"  xy: {x}, {y}", f"  size: {w}, {h}",
                          f"  orig: {item.size[0]}, {item.size[1]}", f"  offset: {left}, {item.size[1] - bottom}",
                          f"  index: {item.index}"])
        return "\n".join(parts)


@dataclass(frozen=True)
class Layout:
    pages: tuple[Page, ...]
    padding: int

    @classmethod
    def arrange(cls, items, *, limit=4096, padding=2):
        if (type(limit) is not int or type(padding) is not int or not 16 <= limit <= 8192 or not 0 <= padding <= 64
                or not 0 < len(items) <= MAX_IMAGES):
            raise AnimationEditingError("Invalid atlas dimensions or region count.")
        if len({item.name for item in items}) != len(items):
            raise AnimationEditingError("Cannot safely repack duplicate region names.")
        block = max(max(item.dimensions) for item in items) + 2 * padding
        if block > limit:
            raise AnimationEditingError(f"At least one region needs {block} px including padding.")
        area = sum((item.dimensions[0] + 2 * padding) * (item.dimensions[1] + 2 * padding) for item in items)
        if area > MAX_PIXELS:
            raise AnimationEditingError("The atlas would exceed 128 megapixels.")
        side = min(limit, max(block, math.ceil(math.sqrt(area) * 1.25)))
        order = sorted(items, key=lambda i: (-i.dimensions[1], -i.dimensions[0], i.name))
        pages = []
        for item in order:
            if not any(page.place(item, side, padding) for page in pages):
                page = Page()
                page.place(item, side, padding)
                pages.append(page)
        if len(pages) > 128 or sum(p.width * p.height for p in pages) > MAX_PIXELS:
            raise AnimationEditingError("The atlas would exceed 128 pages or 128 megapixels.")
        return cls(tuple(pages), padding)

    def write(self, root, stem, fetch, *, cancelled=lambda: False, progress=lambda _: None):
        _relative(stem)
        if Path(stem).name != stem or "\\" in stem:
            raise AnimationEditingError("Expected an atlas filename.")
        parts, pages = [], []
        for i, page in enumerate(self.pages):
            if cancelled():
                raise InterruptedError
            path = root / f"{stem}-{i + 1}.png"
            canvas = page.compose(fetch, self.padding)
            with path.open("xb") as stream:
                canvas.save(stream, "PNG", compress_level=4)
            parts.append(page.text(path.name))
            pages.append(path)
            progress((i + 1) / len(self.pages))
        atlas = root / f"{stem}.atlas"
        with atlas.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write("\n\n".join(parts) + "\n")
        return (atlas, *pages)

def _roots(skeleton, metadata):
    anchor = skeleton.resolve().parent
    # A common layout places the exported skeleton and source images in sibling directories.
    roots = [anchor]
    if anchor.name.casefold() in ("export", "exports") and anchor.parent != anchor:
        roots.append(anchor.parent)
    try:
        declared = _relative(metadata.get("images"))
    except AnimationEditingError:
        declared = ""
    for root in roots:
        for value in dict.fromkeys((declared, "images", "")):
            if not value and root != anchor:
                continue
            here = (root / value).resolve()
            if here.is_relative_to(root) and here.is_dir():
                yield here


def find_images(skeleton, document):
    names = required(document)
    found = {}
    if not names:
        return found
    relative = {name: _relative(name) for name in names}
    def normalized(text):
        return unicodedata.normalize("NFC", text).casefold()

    for root in _roots(skeleton, document["skeleton"]):
        proposed, listings = {}, {}
        for name, rel in relative.items():
            source = root / rel
            parent = source.parent.resolve()
            if not parent.is_relative_to(root) or not parent.is_dir():
                continue
            if parent not in listings:
                entries = {}
                for file in parent.iterdir():
                    if file.suffix.lower() in FORMATS and file.is_file():
                        entries.setdefault(normalized(file.name), []).append(file)
                listings[parent] = entries
            options = listings[parent]
            basename = normalized(source.name)
            files = options.get(basename) or [f for ext in FORMATS for f in options.get(basename + ext, ())]
            files = list(dict.fromkeys(p.resolve() for p in files if p.resolve().is_relative_to(root)))
            if len(files) > 1:
                raise AnimationEditingError(f"More than one image matches {name!r} in {root.name}.")
            if files:
                proposed[name] = files[0]
        if len(proposed) == len(names):
            return proposed
        if len(proposed) > len(found):
            found = proposed
    missing = [name for name in names if name not in found]
    raise AnimationEditingError("Missing texture atlas or loose images: " + ", ".join(missing[:10]))


def artwork(path, *, size_only=False):
    try:
        with Image.open(path) as image:
            if image.width * image.height > 32_000_000 or max(image.size) > 8192:
                raise AnimationEditingError(f"Image too large for an atlas: {path.name}")
            if size_only and image.getexif().get(274, 1) in (1, 2, 3, 4):
                return image.size
            result = ImageOps.exif_transpose(image)
            return result.size if size_only else result.convert("RGBA")
    except (Image.DecompressionBombError, OSError) as exc:
        raise AnimationEditingError(f"Cannot read artwork {path.name}: {exc}") from exc


def _fingerprint(sources):
    def stamp(path):
        status = path.stat()
        return str(path), status.st_mtime_ns, status.st_size, status.st_ino
    inventory = [(key, stamp(value)) for key, value in sorted(sources.items())]
    return hashlib.sha256(repr(("loose-v1", inventory)).encode()).hexdigest()[:24]


def temporary(skeleton, document):
    """Build an isolated, content-versioned copy shared by preview, editing and thumbnails."""
    try:
        return _pack(find_images(skeleton, document))
    except (AnimationEditingError, OSError) as exc:
        raise ArtworkError(str(exc)) from exc


def _pack(sources):
    token = _fingerprint(sources)
    stem = "parts-" + token[:10]
    root = RUNTIME_TEMP_DIR / "loose" / token

    def files():
        return (root / (stem + ".atlas"), *sorted(root.glob("*.png")))

    if root.is_dir():
        return files()
    items = []
    for key, source in sources.items():
        size = artwork(source, size_only=True)
        items.append(Item(key, size, (0, 0, *size)))
    if not items:
        # A bones-only document still needs a valid, empty texture for the renderer.
        items.append(Item("empty", (1, 1), (0, 0, 1, 1)))
    longest = max(max(item.size) for item in items)
    layout = Layout.arrange(items, limit=8192 if longest > 4092 else 4096, padding=min(2, (8192 - longest) // 2))
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as scratch:
        package = Path(scratch) / "packed"
        package.mkdir()
        layout.write(package, stem, lambda key: artwork(sources[key]) if sources else Image.new("RGBA", (1, 1)))
        if token != _fingerprint(sources):
            raise AnimationEditingError("The images changed while packing. Please open the model again.")
        try:
            _rename_directory(package, root)
        except (FileExistsError, AnimationEditingError):
            if not root.is_dir():
                raise
    return files()
