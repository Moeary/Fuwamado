"""Create editable Spine JSON and a compact atlas from artwork or an image sequence.

Input and pivot coordinates use the upper-left origin of the image canvas.
The skeleton uses an upward Y axis and an origin at the bottom center.
"""
from __future__ import annotations

import io
import json
import re
import tempfile
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image

from ..studio.animation_editing import AnimationEditingError, _number, _relative, _rename_directory
from ..studio.editor_session import SPINE_EDITOR_MANIFEST
from .atlas_pack import FORMATS, Item, Layout, artwork

VERSIONS = ("3.8.99", "4.0.64", "4.1.24", "4.2.11", "4.3.75-beta")
EXTENSIONS = tuple(s[1:] for s in FORMATS) + ("psd", "gif", "apng")
MAX_ART = 1024
ORIGIN = "root"
FRAME_SLOT = "frames"
CANVAS = "canvas"


def _safe(raw):
    name = unicodedata.normalize("NFC", raw)
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name[:100]).strip(" .") or "piece"


def _unique(raw, taken):
    base = name = _safe(raw)
    i = 2
    while name.casefold() in taken:
        name = f"{base}-{i}"
        i += 1
    taken.add(name.casefold())
    return name


def _natural(name):
    return tuple((1, int(p)) if p.isdecimal() else (0, p.casefold()) for p in re.split(r"(\d+)", name))


def _check(size):
    w, h = size
    if w < 1 or h < 1 or max(size) > 8192 or w * h > 32_000_000:
        raise AnimationEditingError("Each source canvas must fit within 8192 px and 32 megapixels.")


@dataclass(frozen=True)
class Art:
    name: str
    size: tuple[int, int]
    left: int
    top: int
    png: bytes
    pivot: tuple[float, float]
    parent: str = ORIGIN
    delay: float = 0.
    included: bool = True

    @property
    def center(self):
        return self.left + self.size[0] / 2, self.top + self.size[1] / 2

    def image(self):
        with Image.open(io.BytesIO(self.png)) as source:
            return source.convert("RGBA")

    def move(self, dx, dy):
        return replace(self, left=self.left + dx, top=self.top + dy, pivot=(self.pivot[0] + dx, self.pivot[1] + dy))


def _psd(path, split, check):
    try:
        from psd_tools import PSDImage

        source = PSDImage.open(path)
        _check(source.size)
        layers = source.descendants() if split else source
        for layer in layers:
            check()
            if not layer.is_visible() or split and layer.is_group() or layer.clipping:
                continue
            if layer.width <= 0 or layer.height <= 0:
                continue
            _check(layer.size)
            x, y, r, b = layer.bbox
            box = max(0, x), max(0, y), min(source.width, r), min(source.height, b)
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            image = layer.composite(viewport=box)
            if image is not None:
                yield layer.name, source.size, box[:2], image.convert("RGBA"), 0.
    except (InterruptedError, AnimationEditingError):
        raise
    except Exception as exc:
        raise AnimationEditingError(f"Could not composite {path.name}: {exc}") from exc


def _images(path, split, check):
    suffix = path.suffix.lower()
    if suffix == ".psd":
        yield from _psd(path, split, check)
        return
    if suffix in (".gif", ".webp", ".apng", ".png"):
        try:
            with Image.open(path) as image:
                _check(image.size)
                if getattr(image, "is_animated", False):
                    start = int(bool(image.info.get("default_image")))
                    if image.n_frames - start > MAX_ART:
                        raise AnimationEditingError("Too many frames.")
                    for index in range(start, image.n_frames):
                        check()
                        image.seek(index)
                        delay = float(image.info.get("duration", 0.) or 0.) / 1000
                        yield f"{path.stem}-{index - start + 1:03d}", image.size, (0, 0), image.convert("RGBA"), delay
                    return
        except (Image.DecompressionBombError, OSError, EOFError) as exc:
            raise AnimationEditingError(f"Could not decode {path.name}: {exc}") from exc
    image = artwork(path)
    yield path.stem, image.size, (0, 0), image, 0.


@dataclass(frozen=True)
class Board:
    size: tuple[int, int]
    pieces: tuple[Art, ...]
    layered: bool = False
    animated: bool = False

    @classmethod
    def read(cls, files, *, split=False, cancelled=lambda: False):
        def check():
            if cancelled():
                raise InterruptedError

        names = {ORIGIN, CANVAS, FRAME_SLOT}
        rows, pixels, weight = [], 0, 0
        files = list(map(Path, files))
        if len(files) > MAX_ART:
            raise AnimationEditingError("Too many image files.")
        width = height = 0
        layered = animated = False
        for path in sorted(files, key=lambda p: _natural(p.name)):
            check()
            is_psd = path.suffix.lower() == ".psd"
            layered |= is_psd
            for i, (raw, size, offset, image, delay) in enumerate(_images(path, split, check)):
                _check(size)
                animated |= not is_psd and i > 0
                width, height = max(width, size[0]), max(height, size[1])
                rect = image.getchannel("A").getbbox()
                # Even a fully transparent frame can carry timing or clear a prior image.
                if not rect and is_psd:
                    continue
                rect = rect or (0, 0, 1, 1)
                crop = image.crop(rect)
                left, top = offset[0] + rect[0], offset[1] + rect[1]
                pivot = left + crop.width / 2., top + crop.height / 2.
                pixels += crop.width * crop.height
                if len(rows) >= MAX_ART or pixels > 96_000_000:
                    raise AnimationEditingError("Artwork exceeds 1024 layers or 96 megapixels of trimmed data.")
                output = io.BytesIO()
                crop.save(output, "PNG", compress_level=2)
                data = output.getvalue()
                weight += len(data)
                if weight > 160 * 1024 * 1024:
                    raise AnimationEditingError("Artwork exceeds 160 MiB of compressed data.")
                delay = delay if .001 <= delay <= 600 else 0.
                rows.append((size, Art(_unique(raw, names), crop.size, left, top, data, pivot, delay=delay)))
        if not rows:
            raise AnimationEditingError("No visible layers or images.")
        _check((width, height))
        return cls((width, height), tuple(art.move((width - w) // 2, (height - h) // 2) for (w, h), art in rows), layered, animated)

    def ordered(self):
        """Parents precede their children independently of the draw order."""
        included = {art.name: art for art in self.pieces if art.included}
        if not included:
            raise AnimationEditingError("Select one or more layers.")
        result, done = [], {ORIGIN}
        while included:
            n = len(included)
            for name, art in tuple(included.items()):
                if art.parent in done:
                    result.append(art)
                    done.add(name)
                    del included[name]
            if n == len(included):
                raise AnimationEditingError("Choose an included parent and avoid circular links.")
        return result

    def change(self, index, **fields):
        rows = list(self.pieces)
        old = rows[index]
        if "name" in fields:
            used = {ORIGIN, FRAME_SLOT, CANVAS} | {p.name.casefold() for p in rows if p is not old}
            fields["name"] = _unique(fields["name"], used)
        if "pivot" in fields and (len(fields["pivot"]) != 2 or any(abs(_number(v, "pivot")) > 1e6 for v in fields["pivot"])):
            raise AnimationEditingError("Invalid layer pivot.")
        rows[index] = new = replace(old, **fields)
        if new.name != old.name or not new.included:
            rows = [replace(art, parent=new.name if new.included else ORIGIN) if art.parent == old.name else art for art in rows]
        board = replace(self, pieces=tuple(rows))
        board.ordered()
        return board

    def position(self, index, left, top):
        row = self.pieces[index]
        left = min(max(0, round(left)), self.size[0] - row.size[0])
        top = min(max(0, round(top)), self.size[1] - row.size[1])
        art = row.move(left - row.left, top - row.top)
        return self.change(index, left=left, top=top, pivot=art.pivot)

    def resize(self, width, height):
        _check((width, height))
        if any(p.size[0] > width or p.size[1] > height for p in self.pieces):
            raise AnimationEditingError("A layer is larger than this canvas.")
        dx, dy = (width - self.size[0]) // 2, (height - self.size[1]) // 2
        def offset(p):
            x = min(max(0, p.left + dx), width - p.size[0])
            y = min(max(0, p.top + dy), height - p.size[1])
            return p.move(x - p.left, y - p.top)
        return replace(self, size=(width, height), pieces=tuple(offset(p) for p in self.pieces))

    def move(self, index, to):
        rows = list(self.pieces)
        rows.insert(to, rows.pop(index))
        return replace(self, pieces=tuple(rows))

    def preview(self, index, size, *, frames=False, solo=False):
        """Fit the original canvas. Decode only the layers needed by the preview."""
        result = Image.new("RGBA", size)
        sx, sy = size[0] / self.size[0], size[1] / self.size[1]
        for i, art in enumerate(self.pieces):
            if (frames or solo) and i != index or not art.included:
                continue
            piece = art.image()
            left, top = round(art.left * sx), round(art.top * sy)
            w = max(1, round((art.left + art.size[0]) * sx) - left)
            h = max(1, round((art.top + art.size[1]) * sy) - top)
            if (w, h) != piece.size:
                piece = piece.resize((w, h), Image.Resampling.LANCZOS)
            result.alpha_composite(piece, (left, top))
        return result

@dataclass(frozen=True)
class Settings:
    version: str = "4.2.11"
    frames: bool = False
    fps: float = 30.
    delays: bool = True
    duration: float = 2.
    limit: int = 4096
    padding: int = 2
    keep_canvas: bool = True

    def plan(self, board):
        if self.version not in VERSIONS or not 1 <= _number(self.fps, "fps") <= 240:
            raise AnimationEditingError("Use 1 to 240 frames per second and a supported Spine version.")
        if not self.frames and not .001 <= _number(self.duration, "duration") <= 3600:
            raise AnimationEditingError("Choose a duration from 0.001 to 3600 seconds.")
        width, height = board.size
        layers = [art for art in board.pieces if art.included]
        if not layers:
            raise AnimationEditingError("Select at least one layer.")
        root_x, root_y = width / 2., float(height)
        pivots = {ORIGIN: (root_x, root_y)}
        bones = [{"name": ORIGIN}]
        if not self.frames:
            for art in board.ordered():
                a, b = pivots[art.parent]
                x, y = pivots[art.name] = art.pivot
                bones.append(dict(name=art.name, parent=art.parent, x=x - a, y=b - y, length=max(1., max(art.size) / 3)))
        slots, attachments, images = [], {}, {}
        if self.keep_canvas:
            # One invisible pixel stretched to the canvas keeps geometry-based
            # viewers framed even if the first frame is tiny or transparent.
            slots.append(dict(name=CANVAS, bone=ORIGIN, attachment=CANVAS))
            attachments[CANVAS] = {CANVAS: dict(width=width, height=height, y=height / 2)}
            images[CANVAS] = Image.new("RGBA", (1, 1))
        if self.frames:
            slots.append(dict(name=FRAME_SLOT, bone=ORIGIN, attachment=layers[0].name))
        for art in layers:
            key = FRAME_SLOT if self.frames else art.name
            if not self.frames:
                slots.append(dict(name=key, bone=art.name, attachment=art.name))
            x, y = art.center
            px, py = pivots[ORIGIN] if self.frames else art.pivot
            w, h = art.size
            attachments.setdefault(key, {})[art.name] = dict(width=w, height=h, x=x - px, y=py - y)
            images[art.name] = art
        if self.frames:
            keys, t = [], 0.
            for art in layers:
                keys.append({"name": art.name, "time": round(t, 7)})
                t += art.delay if self.delays and art.delay else 1 / self.fps
            if t > 3600:
                raise AnimationEditingError("The sequence exceeds one hour.")
            duration = round(t, 7)
            keys.append({"name": layers[-1].name, "time": duration})
            motion = {"slots": {FRAME_SLOT: {"attachment": keys}}}
        else:
            duration = self.duration
            motion = {"bones": {ORIGIN: {"rotate": [{"time": 0.}, {"time": duration}]}}}
        doc = {"skeleton": {"spine": self.version, "x": -root_x, "y": 0, "width": width, "height": height, "fps": self.fps},
               "bones": bones, "slots": slots, "skins": [{"name": "default", "attachments": attachments}],
               "animations": {"idle": motion}}
        settings = dict(duration=duration, fps=self.fps, loop=True)
        manifest = {"format": "LpkUnpacker.SpineEditor", "version": 1, "animations": {"idle": settings}}
        layout = Layout.arrange([Item(k, v.size, (0, 0, *v.size)) for k, v in images.items()], limit=self.limit, padding=self.padding)
        return Project(doc, manifest, layout, images)


@dataclass(frozen=True)
class Project:
    document: dict
    manifest: dict
    layout: Layout
    images: dict

    def fetch(self, key):
        art = self.images[key]
        return art.image() if isinstance(art, Art) else art

    def save(self, destination, name, *, cancelled=lambda: False, progress=lambda _: None):
        root = Path(destination)
        if root.exists() or root.is_symlink():
            raise AnimationEditingError("The destination already exists.")
        stem = _safe(name)[:64].strip(". ")
        if not stem or _relative(stem) != stem or stem.casefold() == Path(SPINE_EDITOR_MANIFEST).stem.casefold():
            raise AnimationEditingError("Choose a different model name.")
        root.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root.parent, prefix=".fuwamado-create-") as folder:
            package = Path(folder) / "package"
            package.mkdir()
            self.layout.write(package, stem, self.fetch, cancelled=cancelled, progress=progress)
            for path, data in ((stem + ".json", self.document), (SPINE_EDITOR_MANIFEST, self.manifest)):
                with (package / path).open("x", encoding="utf-8", newline="\n") as stream:
                    json.dump(data, stream, allow_nan=False, ensure_ascii=False, indent=2)
                    stream.write("\n")
            if cancelled():
                raise InterruptedError
            _rename_directory(package, root)
        return root / (stem + ".json")
