"""Render explicit endpoint poses or outlined hit meshes without borrowing the stage."""
from __future__ import annotations

from PIL import ImageChops

from ..core.animation_render import checked_frame
from ..presentation.viewport import Viewport
from . import EditorLive2D


async def compare(doc, draft, *, cancelled=lambda: False):
    state, position = doc.store.state, doc.store.time
    pose = doc.displayed_pose()
    parts = doc.part_opacities(state.animation, position)
    selected = draft.selected
    base = [("drawables", doc.multipliers()), ("pose", pose)]
    commands = []
    if draft.tab in ("EyeBlink", "LipSync"):
        for i in (0, 1):
            values = {**pose, **{name: doc.limits[name][i] for name in selected}}
            commands.append([("pose", values)])
    elif draft.tab == "HitAreas":
        commands.append([("outlines", selected, [])])
    elif draft.group:
        for index in dict.fromkeys([0, draft.link if draft.link >= 0 else len(draft.group) - 1]):
            switched = []
            for i, member in enumerate(draft.group):
                switched.extend(("part", k, float(i == index)) for k in (member["Id"], *member.get("Link", [])))
            commands.append(switched)
    if not commands:
        return []
    base.extend(("part", part, value) for part, value in parts.items())
    side = 416
    actor = EditorLive2D(doc.runtime_model, width=side, height=side,
                          pixel_ratio=1, motion=None, auto_blink=False, auto_breath=False, mirrored=doc.state.mirrored,
                          physics=False)
    images = []
    async with actor.session() as renderer:
        baseline = (await checked_frame(renderer, 0., *base)).image()

        async def draw(view):
            images.clear()
            for step in commands:
                if cancelled():
                    raise InterruptedError
                frame = await checked_frame(renderer, 0., ("view", view.zoom, view.x, view.y), *step)
                images.append(frame.image())

        await draw(Viewport())
        # Find the actual changing pixels, then re-render at detail scale.
        # Transparent texels must not enlarge the box or hide RGB-only changes.
        before, after = (images[0] if len(images) > 1 else baseline), images[-1]
        diff = ImageChops.difference(before.convert("RGBa"), after.convert("RGBa"))
        left, top, right, bottom = diff.getbbox(alpha_only=False) or after.getbbox() or (0, 0, side, side)
        points = [(2 * x / side - 1., 1. - 2 * y / side) for x, y in ((left, top), (right, bottom))]
        focused = Viewport().frame(points, fill=.52 if draft.tab == "EyeBlink" else .68)
        if focused and focused.zoom > 1.15:
            await draw(focused)
    return images
