"""Streaming GIF89a and animated WebP. Pillow encodes individual images, not a list of frames.

Container layouts: https://www.w3.org/Graphics/GIF/spec-gif89a.txt
and https://www.rfc-editor.org/rfc/rfc9649.html#section-2.7.1.1
"""
from __future__ import annotations

import io
import struct
from contextlib import contextmanager

from PIL import ImageChops


def _delay(index, fps, unit):
    def end(i):
        return max(i, round(round(i * unit / fps, 9)))

    return end(index + 1) - end(index)


def _gif_image(frame):
    """Take only the descriptor and LZW stream. Each frame already carries its own palette."""
    buffer = io.BytesIO()
    plain = frame.copy()
    plain.info.clear()
    plain.putpalette(bytes((frame.getpalette() or [])[:768]).ljust(768, b"\0"))
    plain.save(buffer, format="GIF", optimize=False, interlace=False)
    raw = buffer.getvalue()
    if raw[:3] != b"GIF" or not raw[10] & 128 or raw[-1:] != b";":
        raise ValueError("Invalid GIF still.")
    pos = 13 + (3 << (1 + (raw[10] & 7)))
    if raw[pos] != 44 or raw[pos + 9] & 128:
        raise ValueError("Unexpected GIF image descriptor.")
    return raw[13:pos], raw[pos:-1]


@contextmanager
def gif_writer(path, size, fps, *, alpha, plays):
    """One full-screen image per tick. Clearing the whole canvas prevents transparent trails."""
    count = 0
    if not 0 < fps <= 100:
        raise ValueError("GIF supports at most 100 fps.")
    with path.open("wb") as output:
        def push(frame):
            nonlocal count
            if frame.size != size:
                raise ValueError("All GIF frames must have the same size")
            ticks = _delay(count, fps, 100)
            if not 1 <= ticks <= 65535:
                raise ValueError("Unsupported GIF frame duration.")
            palette, data = _gif_image(frame)
            if count == 0:
                output.write(b"GIF89a" + struct.pack("<HHBBB", *size, 0xf7, 255 if alpha else 0, 0))
                output.write(palette)
                if plays != 1:
                    output.write(b"!\xff\x0bNETSCAPE2.0\x03\x01" + struct.pack("<H", max(0, plays - 1)) + b"\0")
            output.write(b"!\xf9\x04" + struct.pack("<BHBB", 9 if alpha else 4, ticks, 255 if alpha else 0, 0))
            if not count:
                output.write(data)
            else:
                output.write(data[:9] + bytes([data[9] | 0x87]) + palette)
                output.write(data[10:])
            count += 1

        yield push
        if not count:
            raise ValueError("No frames to export")
        output.write(b";")


def _chunk(tag, data):
    return tag + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")


def _u24(x):
    if not 0 <= x < 1 << 24:
        raise ValueError("WebP field exceeds 24 bits.")
    return x.to_bytes(3, "little")


def _webp_image(frame, lossless, quality):
    """A VP8L image or the ALPH/VP8 chunks from a still WebP, including RIFF padding."""
    dst = io.BytesIO()
    frame.save(dst, format="WEBP", lossless=lossless, quality=quality, method=4, exact=True)
    raw = dst.getvalue()
    if raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
        raise ValueError("Invalid WebP still.")
    chunks = []
    pos = 12
    while pos + 8 <= len(raw):
        tag = raw[pos:pos + 4]
        length, = struct.unpack_from("<I", raw, pos + 4)
        end = pos + 8 + length + length % 2
        if end > len(raw):
            raise ValueError("Truncated WebP chunk.")
        if tag in (b"ALPH", b"VP8 ", b"VP8L"):
            chunks.append(raw[pos:end])
        pos = end
    if not chunks or chunks[-1][:4] not in (b"VP8 ", b"VP8L"):
        raise ValueError("Missing WebP pixels.")
    return b"".join(chunks)


def _replace_box(previous, frame):
    if previous is None:
        return 0, 0, *frame.size
    rect = ImageChops.difference(previous, frame).getbbox(alpha_only=False)
    if not rect:
        return 0, 0, 1, 1
    x, y, right, bottom = rect
    # WebP stores x and y in units of two pixels. Keep the right and bottom edges exact.
    return x & ~1, y & ~1, right, bottom


@contextmanager
def webp_writer(path, size, fps, *, alpha, background, plays, quality, lossless):
    """Single-pass muxing. Lossless mode can replace only the rectangle changed since the last frame."""
    if not 0 < fps <= 1000:
        raise ValueError("Animated WebP supports at most 1000 fps.")
    count, previous = 0, None
    with path.open("wb") as output:
        output.write(b"RIFF\0\0\0\0WEBP")
        output.write(_chunk(b"VP8X", bytes([0x12 if alpha else 2, 0, 0, 0]) + _u24(size[0] - 1) + _u24(size[1] - 1)))
        canvas = b"\0" * 4 if alpha else bytes((*reversed(background), 255))
        output.write(_chunk(b"ANIM", canvas + struct.pack("<H", plays)))

        def push(frame):
            nonlocal count, previous
            if frame.size != size:
                raise ValueError("All WebP frames must have the same size")
            delay = _delay(count, fps, 1000)
            x, y, x1, y1 = _replace_box(previous, frame)
            area = frame if (x, y, x1, y1) == (0, 0, *size) else frame.crop((x, y, x1, y1))
            pixels = _webp_image(area, lossless, quality)
            # No alpha blending. Newly transparent pixels must also replace the old canvas.
            descriptor = b"".join(_u24(n) for n in (x // 2, y // 2, x1 - x - 1, y1 - y - 1, delay)) + b"\x02"
            if output.tell() + len(pixels) + 24 > 0xfffffffe:
                raise ValueError("WebP exceeds the RIFF file limit. Shorten the clip or export a PNG sequence.")
            output.write(_chunk(b"ANMF", descriptor + pixels))
            if lossless:
                previous = frame.copy()  # a renderer may reuse its buffer on the next sample
            count += 1

        yield push
        if not count:
            raise ValueError("No frames to export")
        length = output.tell() - 8
        output.seek(4)
        output.write(struct.pack("<I", length))
