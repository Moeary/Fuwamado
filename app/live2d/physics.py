"""An isolated impulse preview. It never takes over the interactive player."""
from __future__ import annotations

import asyncio
import io
import json
import math
from dataclasses import dataclass

from ..core.animation_render import checked_frame
from . import EditorLive2D


@dataclass(frozen=True)
class Preview:
    image: bytes
    output: str
    values: tuple[float, ...]


def _encode(images):
    data = io.BytesIO()
    images[0].save(data, format="WEBP", save_all=True, append_images=images[1:], loop=0,
                   duration=50, method=3, quality=87)
    return data.getvalue()


async def preview(doc, data, index, *, input_index=0, output_index=0, cancelled=lambda: False):
    group = data["PhysicsSettings"][index]
    source = group["Input"][input_index]["Source"]["Id"]
    output = group["Output"][output_index]["Destination"]["Id"]
    lo, hi = doc.limits[source]
    pose, state = doc.displayed_pose(), doc.state
    actor = EditorLive2D(doc.runtime_model, width=288, height=288, pixel_ratio=1, motion=None,
                         physics=True, auto_blink=False, auto_breath=False, mirrored=state.mirrored)
    view = doc.store.view
    setup = [("physics_rig", json.dumps(data, allow_nan=False)), ("drawables", doc.multipliers()),
             ("view", view.zoom, view.x, view.y),
             *(("part", key, value) for key, value in doc.part_opacities(doc.store.state.animation, doc.store.time).items())]
    images, results = [], []
    async with actor.session() as session:
        # Only return a complete cycle once the first swing has reached the last particle.
        for i in range(80):
            if cancelled():
                raise InterruptedError
            phase = math.sin(math.tau * i / 40)
            value = (lo + hi) * .5 + (hi - lo) * .45 * phase
            frame = await checked_frame(session, .05, *(setup if not i else []), ("pose", {**pose, source: value}))
            if i >= 40:
                images.append(frame.image())
                results.append(frame.state["values"][output])
    return Preview(await asyncio.to_thread(_encode, images), output, tuple(results))
