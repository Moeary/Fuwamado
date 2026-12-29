"""Stream lossless PNG animations and texture pages using Pillow's own PNG encoder."""
from __future__ import annotations

import io
import json
import math
import struct
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from PIL import Image


def _timestamp(index: int, fps: float) -> int:
    """Round cumulative presentation times, never the individual intervals."""
    return round(round(1000 * index / fps, 9))


def _delay(index: int, fps: float) -> int:
    delay = _timestamp(index + 1, fps) - _timestamp(index, fps)
    if not 1 <= delay <= 65535:
        raise ValueError("Each PNG frame must last 1 to 65535 ms")
    return delay


def _chunk(output, kind: bytes, data: bytes) -> None:
    output.write(struct.pack(">I", len(data)))
    output.write(kind)
    output.write(data)
    output.write(struct.pack(">I", zlib.crc32(data, zlib.crc32(kind))))


def _png_data(image):
    """Pillow writes filtered IDAT chunks for a non-interlaced RGB or RGBA frame."""
    with io.BytesIO() as data:
        image.save(data, format="PNG", compress_level=4)
        data.seek(8)
        while True:
            length, kind = struct.unpack(">I4s", data.read(8))
            if kind == b"IEND":
                return
            block = data.read(length)
            if kind == b"IDAT":
                yield block
            data.seek(4, 1)


@contextmanager
def apng_writer(path: Path, size: tuple[int, int], fps: float, *, alpha: bool, plays: int = 0):
    """Write independent full frames. SOURCE blending also clears fully transparent pixels."""
    count = sequence = 0
    with path.open("wb") as output:
        output.write(b"\x89PNG\r\n\x1a\n")
        _chunk(output, b"IHDR", struct.pack(">IIBBBBB", *size, 8, 6 if alpha else 2, 0, 0, 0))
        header = output.tell()
        _chunk(output, b"acTL", struct.pack(">II", 0, 0))

        def push(image):
            nonlocal count, sequence
            if image.size != size or image.mode != ("RGBA" if alpha else "RGB"):
                raise ValueError("Inconsistent PNG frame size or mode")
            _chunk(output, b"fcTL", struct.pack(">IIIIIHHBB", sequence, *size, 0, 0, _delay(count, fps), 1000, 0, 0))
            sequence += 1
            for data in _png_data(image):
                if count:
                    _chunk(output, b"fdAT", struct.pack(">I", sequence) + data)
                    sequence += 1
                else:
                    _chunk(output, b"IDAT", data)
            count += 1

        yield push
        if not count:
            raise ValueError("No frames to export")
        # Strict APNG readers wait for IEND before exposing the last frame.
        _chunk(output, b"IEND", b"")
        # The frame source may be an iterator of unknown length.
        output.seek(header)
        _chunk(output, b"acTL", struct.pack(">II", count, plays))


@dataclass(frozen=True, slots=True)
class SheetGrid:
    """Fixed-size frames need stable registration, including across texture pages."""

    size: tuple[int, int]
    limit: int = 4096
    padding: int = 1
    columns: int = 0

    def __post_init__(self):
        if (type(self.limit) is not int or not 16 <= self.limit <= 8192
                or type(self.padding) is not int or not 0 <= self.padding <= 64
                or type(self.columns) is not int or self.columns < 0
                or any(type(n) is not int or n <= 0 for n in self.size)
                or max(self.cell) > self.limit or self.columns * self.cell[0] > self.limit):
            raise ValueError("Frame and padding must fit inside a texture page")

    @property
    def cell(self) -> tuple[int, int]:
        return self.size[0] + self.padding * 2, self.size[1] + self.padding * 2

    @property
    def across(self) -> int:
        return self.columns or self.limit // self.cell[0]

    @property
    def capacity(self) -> int:
        return self.across * (self.limit // self.cell[1])

    def layout(self, count: int) -> tuple[int, int]:
        """Columns and rows. Aim for a square on a short last page."""
        w, h = self.cell
        count = min(count, self.capacity)
        cols = min(self.across, count)
        if not self.columns:
            cols = min(cols, max(math.ceil(count / (self.limit // h)), math.ceil(math.sqrt(count * h / w))))
        return cols, math.ceil(count / cols)


def paste_extruded(canvas, frame, x, y, padding):
    canvas.paste(frame, (x, y))
    if not padding:
        return
    # Extrude the four edges, including corners, to avoid bleeding with linear sampling.
    w, h = frame.size
    for left, at in ((0, x - padding), (w - 1, x + w)):
        strip = frame.crop((left, 0, left + 1, h))
        canvas.paste(strip.resize((padding, h), Image.Resampling.NEAREST), (at, y))
    for top, at in ((y, y - padding), (y + h - 1, y + h)):
        strip = canvas.crop((x - padding, top, x + w + padding, top + 1))
        canvas.paste(strip.resize((strip.width, padding), Image.Resampling.NEAREST), (x - padding, at))


def _json(target, data):
    target.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")


@contextmanager
def sheet_writer(folder: Path, grid: SheetGrid, fps: float, *, count: int | None = None):
    """One bounded page in memory. Coordinates exclude the extruded margin."""
    pages, sequence = [], []
    canvas = None
    entries = {}
    cols = rows = 0
    w, h = grid.size
    cw, ch = grid.cell

    def finish_page():
        nonlocal canvas
        stem = f"sheet_{len(pages) + 1:03d}"
        page = stem + ".png"
        if count is None:
            canvas = canvas.crop((0, 0, min(cols, len(entries)) * cw, math.ceil(len(entries) / cols) * ch))
        canvas.save(folder / page, format="PNG", compress_level=4)
        meta = {"image": page, "size": {"w": canvas.width, "h": canvas.height}, "scale": "1",
                "format": "RGBA8888" if canvas.mode == "RGBA" else "RGB888"}
        _json(folder / (stem + ".json"), {"frames": entries, "meta": meta})
        pages.append({"image": page, "data": stem + ".json", "size": meta["size"]})
        entries.clear()
        canvas.close()
        canvas = None

    def push(frame):
        nonlocal canvas, cols, rows
        index = len(sequence)
        if frame.size != grid.size or (count is not None and index >= count):
            raise ValueError("Inconsistent sprite sheet frames")
        if canvas is None:
            cols, rows = grid.layout(count - index if count is not None else grid.capacity)
            canvas = Image.new(frame.mode, (cols * cw, rows * ch))
        x = len(entries) % cols * cw + grid.padding
        y = len(entries) // cols * ch + grid.padding
        paste_extruded(canvas, frame, x, y, grid.padding)
        key = f"frame_{index + 1:04d}.png"
        rect = {"x": x, "y": y, "w": w, "h": h}
        duration = _delay(index, fps)
        entries[key] = {"frame": rect, "rotated": False, "trimmed": False, "duration": duration,
                        "spriteSourceSize": {"x": 0, "y": 0, "w": w, "h": h}, "sourceSize": {"w": w, "h": h}}
        sequence.append({"name": key, "page": len(pages), "frame": rect, "duration": duration})
        if len(entries) == cols * rows:
            finish_page()

    try:
        yield push
        if not sequence or (count is not None and count != len(sequence)):
            raise ValueError("Incomplete sprite sheet")
        if entries:
            finish_page()
        _json(folder / "animation.json", {"version": 1, "pages": pages, "frames": sequence, "padding": grid.padding,
                                          "durationUnit": "ms", "duration": _timestamp(len(sequence), fps)})
    finally:
        if canvas is not None:
            canvas.close()
