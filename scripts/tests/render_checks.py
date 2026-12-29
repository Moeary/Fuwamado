"""Compare two independent renders of the same pose, including their alpha."""
from __future__ import annotations

from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from PIL import Image, ImageChops, ImageStat


def assert_render(case: TestCase, left: Image.Image, right: Image.Image, *, changed: bool = False) -> None:
    """Bound isolated OpenGL rounding and check the mean error per channel.

    The software OpenGL renderer on hosted Macs can round blended texels
    differently on a new draw. Compare in framebuffer space: unpremultiplying
    even a one-unit error near a transparent edge can magnify it considerably.
    Use the same bounds for tests that expect a visible change.
    """
    case.assertEqual(left.size, right.size)
    case.assertEqual(left.mode, right.mode)
    if left.tobytes() == right.tobytes():
        case.assertFalse(changed, "identical renders")
        return
    diff = ImageChops.difference(left.convert("RGBa"), right.convert("RGBa"))
    stats = ImageStat.Stat(diff)
    peak = max(high for _, high in stats.extrema)
    rounded = peak <= 3 and max(stats.mean) <= .01
    case.assertEqual(not rounded, changed, f"premultiplied RGBA peak={peak}, channel means={stats.mean}")


@contextmanager
def encoder_inputs():
    """Keep the real writer, recording exactly what reached it on this draw."""
    from app.core import animation_render

    frames = []
    writer = animation_render.stream_writer

    @contextmanager
    def record(*args, **kwargs):
        with writer(*args, **kwargs) as (target, push):
            def capture(image):
                frames.append(image.copy())
                push(image)

            yield target, capture

    with patch.object(animation_render, "stream_writer", record):
        yield frames
