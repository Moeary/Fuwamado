"""Image layers in front of or behind the model. Static layers render once per export."""
from __future__ import annotations

import io
import json
import math
import tempfile
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image, ImageOps

from .recipes import SourceFileError

FORMAT = "Fuwamado.Scene"
FITS = ("cover", "contain", "stretch")
MAX_LAYERS = 16
MAX_BYTES = 160 * 1024 * 1024
MAX_PIXELS = 48_000_000


@dataclass(frozen=True, slots=True, eq=False)
class Asset:
    name: str
    size: tuple[int, int]
    png: bytes
    source: Path | None = None

    @classmethod
    def load(cls, path):
        path = Path(path).resolve()
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("Image file exceeds 160 MiB.")
        return cls.read(path.name, path, source=path)

    @classmethod
    def read(cls, name, resource, *, source=None):
        """Keep an oriented, self-contained PNG. No source path is stored in a shared scene."""
        if not isinstance(name, str) or len(name) > 512 or not name or any(c in name for c in "\x00/\\"):
            raise ValueError("Invalid image name.")
        try:
            with Image.open(resource, formats=["PNG", "JPEG", "WEBP", "BMP", "TIFF"]) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise ValueError("Choose an image up to 48 MP.")
                raw = ImageOps.exif_transpose(image).convert("RGBA")
                raw.info.clear()
                out = io.BytesIO()
                raw.save(out, format="PNG", compress_level=3)
        except Image.DecompressionBombError as exc:
            raise ValueError("Choose an image up to 48 MP.") from exc
        return cls(name, raw.size, out.getvalue(), source)


@dataclass(frozen=True, slots=True)
class Layer:
    asset: Asset
    front: bool = False
    fit: str = "cover"
    scale: float = 1.
    x: float = 0.
    y: float = 0.
    opacity: float = 1.
    flip: bool = False
    visible: bool = True

    def validate(self):
        if self.fit not in FITS or not all(type(v) is bool for v in (self.front, self.flip, self.visible)):
            raise ValueError("Invalid layer settings.")
        for value, lo, hi in ((self.x, -2, 2), (self.y, -2, 2), (self.opacity, 0, 1), (self.scale, .01, 8)):
            if type(value) not in (int, float) or not lo <= value <= hi:
                raise ValueError(f"Choose a layer value between {lo:g} and {hi:g}.")

    def moved(self, x, y):
        return replace(self, x=max(-2., min(2., self.x + x)), y=max(-2., min(2., self.y + y)))

    def draw(self, target):
        """Map the visible intersection back to source pixels before allocating a resized image."""
        self.validate()
        if not self.visible or self.opacity == 0:
            return
        width, height = target.size
        w, h = self.asset.size
        if self.fit == "stretch":
            sx, sy = width / w, height / h
        else:
            sx = sy = (max if self.fit == "cover" else min)(width / w, height / h)
        dw, dh = max(1, round(w * sx * self.scale)), max(1, round(h * sy * self.scale))
        left, top = round((width - dw) / 2 + self.x * width), round((height - dh) / 2 + self.y * height)
        x0, y0, x1, y1 = max(0, left), max(0, top), min(width, left + dw), min(height, top + dh)
        if x1 <= x0 or y1 <= y0:
            return
        box = (w * (x0 - left) / dw, h * (y0 - top) / dh, w * (x1 - left) / dw, h * (y1 - top) / dh)
        with Image.open(io.BytesIO(self.asset.png)) as original:
            image = ImageOps.mirror(original) if self.flip else original
            layer = image.resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS, box=box)
        if self.opacity < 1:
            layer.putalpha(layer.getchannel("A").point([round(i * self.opacity) for i in range(256)]))
        target.alpha_composite(layer, (x0, y0))


@dataclass(frozen=True, slots=True)
class Scene:
    layers: tuple[Layer, ...] = ()

    def check(self):
        if len(self.layers) > MAX_LAYERS:
            raise ValueError(f"A scene can hold {MAX_LAYERS} layers.")
        for layer in self.layers:
            layer.validate()
        assets = {layer.asset for layer in self.layers}
        if sum(len(a.png) for a in assets) > MAX_BYTES or sum(math.prod(a.size) for a in assets) > MAX_PIXELS * 2:
            raise ValueError("Combined scene exceeds 96 MP or 160 MiB.")
        return self

    def update(self, index, **settings):
        layers = list(self.layers)
        layers[index] = replace(layers[index], **settings)
        return Scene(tuple(layers)).check()

    @property
    def active(self):
        return any(layer.visible and layer.opacity for layer in self.layers)

    def protect(self, target):
        for layer in self.layers:
            path = layer.asset.source
            if path and (target.resolve() == path or target.exists() and path.exists() and target.samefile(path)):
                raise SourceFileError(path)

    def render(self, size, *, front):
        result = None
        for layer in self.layers:
            if layer.front == front and layer.visible and layer.opacity:
                if result is None:
                    result = Image.new("RGBA", size)
                layer.draw(result)
        return result

    def prepare(self, size):
        self.check()
        return Planes(self.render(size, front=False), self.render(size, front=True))

    def save(self, path):
        self.check()
        self.protect(path)
        if path.suffix.lower() != ".zip":
            raise ValueError("Choose a .zip file.")
        if path.exists() or path.is_symlink():
            try:
                if path.is_symlink():
                    raise ValueError
                with zipfile.ZipFile(path) as z:
                    self._manifest(z)
            except (OSError, ValueError, zipfile.BadZipFile, RecursionError, RuntimeError) as exc:
                raise SourceFileError(str(path)) from exc
        assets = list(dict.fromkeys(row.asset for row in self.layers))
        rows = [{"asset": assets.index(row.asset), "front": row.front, "fit": row.fit, "x": row.x, "y": row.y,
                 "scale": row.scale, "opacity": row.opacity, "flip": row.flip, "visible": row.visible} for row in self.layers]
        data = {"format": FORMAT, "version": 1, "names": [item.name for item in assets], "layers": rows}
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".fuwamado-scene-") as folder:
            temp = Path(folder) / "scene.zip"
            with zipfile.ZipFile(temp, "w") as archive:
                archive.writestr("scene.json", json.dumps(data, ensure_ascii=False, allow_nan=False))
                for i, item in enumerate(assets):
                    archive.writestr(f"{i}.png", item.png)
            temp.replace(path)

    @staticmethod
    def _manifest(archive):
        if len(archive.infolist()) > MAX_LAYERS + 1 or "scene.json" not in archive.namelist():
            raise ValueError("Not a Fuwamado scene.")
        if (archive.getinfo("scene.json").file_size > 128 * 1024
                or sum(item.file_size for item in archive.infolist()) > MAX_BYTES + 128 * 1024):
            raise ValueError("Scene package is too large.")
        data = json.loads(archive.read("scene.json").decode("utf-8-sig"))
        if (not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != 1
                or not isinstance(data.get("names"), list) or not isinstance(data.get("layers"), list)
                or len(data["layers"]) > MAX_LAYERS or len(data["names"]) > MAX_LAYERS):
            raise ValueError("Invalid Fuwamado scene.")
        expected = ["scene.json", *(f"{i}.png" for i in range(len(data["names"])))]
        if sorted(archive.namelist()) != sorted(expected):
            raise ValueError("Unexpected scene file list.")
        return data

    @classmethod
    def load(cls, path):
        """Read only the expected entries into memory. Never extract archive paths."""
        if path.stat().st_size > MAX_BYTES + 256 * 1024:
            raise ValueError("Scene package is too large.")
        try:
            with zipfile.ZipFile(path) as archive:
                data = cls._manifest(archive)
                assets = []
                for i, name in enumerate(data["names"]):
                    assets.append(Asset.read(name, io.BytesIO(archive.read(f"{i}.png"))))
                    if sum(math.prod(a.size) for a in assets) > 2 * MAX_PIXELS or sum(len(a.png) for a in assets) > MAX_BYTES:
                        raise ValueError("Combined scene exceeds 96 MP or 160 MiB.")
        except (zipfile.BadZipFile, RecursionError, EOFError) as exc:
            raise ValueError("Cannot read this scene.") from exc
        layers = []
        for row in data["layers"]:
            if not isinstance(row, dict) or type(row.get("asset")) is not int or not 0 <= row["asset"] < len(assets):
                raise ValueError("Missing scene asset.")
            fields = {k: row[k] for k in ("fit", "front", "scale", "x", "y", "opacity", "flip", "visible") if k in row}
            layers.append(Layer(assets[row["asset"]], **fields))
        return cls(tuple(layers)).check()


@dataclass(frozen=True, slots=True)
class Planes:
    behind: Image.Image | None
    front: Image.Image | None

    def render(self, image):
        if self.behind is not None:
            image = Image.alpha_composite(self.behind, image.convert("RGBA"))
        if self.front is not None:
            image = Image.alpha_composite(image.convert("RGBA"), self.front)
        return image
