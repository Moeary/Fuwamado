"""Paused-frame sampling and onion skin compositing. No changes to the underlying pixels."""
from __future__ import annotations

import math
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageFilter


@dataclass(frozen=True)
class Neighbor:
    time: float
    distance: int  # negative in the past


def neighbors(now, duration, fps, *, earlier, later, stride=1, keys=None):
    if duration <= 0 or not 0 <= now <= duration or fps <= 0 or not math.isfinite(fps):
        return ()
    if not (0 <= earlier <= 3 and 0 <= later <= 3 and 1 <= stride <= 24):
        raise ValueError("Invalid onion skin spacing.")
    if keys is not None:
        marks = sorted({t for t in keys if 0 <= t <= duration and abs(now - t) > 1e-5})
        left, right = [t for t in marks if t < now], [t for t in marks if t > now]
        return tuple([Neighbor(t, -n) for n, t in reversed(list(enumerate(left[::-1][:earlier], 1)))] +
                     [Neighbor(t, n) for n, t in enumerate(right[:later], 1)])
    result = []
    for i in range(-earlier, later + 1):
        t = now + i * stride / fps
        if i and -1e-7 <= t <= duration + 1e-7:
            result.append(Neighbor(min(duration, max(0., round(t, 8))), i))
    return tuple(result)


def paint(samples, style, colors):
    """Far neighbors recede. Contours use only shape alpha, including cutouts."""
    result = None
    if style not in ("line", "tint", "natural"):
        raise ValueError("Invalid onion skin style.")
    for item, image in sorted(samples, key=lambda pair: -abs(pair[0].distance)):
        if result is None:
            result = Image.new("RGBA", image.size)
        alpha = image.getchannel("A")
        layer = Image.new("RGBA", image.size, colors[item.distance > 0])
        if style == "line":
            size = 5 if max(image.size) >= 480 else 3
            alpha = ImageChops.subtract(alpha.filter(ImageFilter.MaxFilter(size)), alpha.filter(ImageFilter.MinFilter(size)))
        elif style == "natural":
            layer = image.copy()
        else:
            layer = Image.blend(layer, image, .29)
        dim = 1 / (1 + .72 * (abs(item.distance) - 1))
        layer.putalpha(alpha.point([round(i * dim) for i in range(256)]))
        result.alpha_composite(layer)
    return result
