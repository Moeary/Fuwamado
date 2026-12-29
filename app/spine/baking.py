"""Read the mixer through a private Spine renderer, independent of the live stage."""
from __future__ import annotations

import base64
import json
import math
import zlib

from ..core.animation_render import checked_frame
from ..core.spine_mix import data
from ..studio.animation_editing import AnimationEditingError
from ..studio.editor_session import BONE_FIELDS, playback_document
from . import EditorSpine

GROUP = {name: name if name in ("rotate", "translate", "scale", "shear") else name[:-1] for name in BONE_FIELDS}


def _probe(session, source, layers, groups):
    """Older ABI 2 bridges expose matrices only.

    Give each transform family its own identity child of an unanimated root.
    A signed scale and a shear can now be read independently. All tracks still
    pass through the actual version's timeline, blend and reverse logic.
    """
    names = [source, *(row.name for row in layers if not row.muted)]
    document = playback_document(session.document, session.project.settings)[0]
    ids = {pair: f"c{i}" for i, pair in enumerate(groups)}
    skeleton = {"skeleton": {"spine": session.project.version}, "bones": [{"name": "rest"}, {"name": "clock", "parent": "rest"},
                *({"name": tag, "parent": "rest"} for tag in ids.values())], "animations": {}}
    for name in dict.fromkeys(names):
        motion = document["animations"][name]
        # A slot, event or other non-bone key can define the original end time.
        clock = session.duration(name)
        bones = {"clock": {"translate": [{"time": clock}]}}
        for key, channels in motion.get("bones", {}).items():
            for channel, keys in channels.items():
                if channel in GROUP and (key, GROUP[channel]) in ids:
                    bones.setdefault(ids[key, GROUP[channel]], {})[channel] = keys
        skeleton["animations"][name] = {"bones": bones}
    return base64.b64encode(zlib.compress(json.dumps(skeleton, allow_nan=False).encode(), 1)).decode("ascii")


def _decode(group, row):
    x, y, a, b, c, d = row[:6]
    if group == "translate":
        return x, y
    if group == "scale":
        return a, d
    if group == "rotate":
        return (math.degrees(math.atan2(c, a)),)
    return math.degrees(math.atan2(c, a)), math.degrees(math.atan2(-b, d))


def _relative(group, setup, local):
    if group == "translate":
        return local.x - setup.get("x", 0.), local.y - setup.get("y", 0.)
    if group == "rotate":
        return (local.rotation - setup.get("rotation", 0.),)
    if group == "shear":
        return local.shear_x - setup.get("shearX", 0.), local.shear_y - setup.get("shearY", 0.)
    # A zero setup scale can never be changed by an animation multiplier.
    x, y = setup.get("scaleX", 1.), setup.get("scaleY", 1.)
    return local.scale_x / x if x else 1., local.scale_y / y if y else 1.


def targets(session, layers):
    motions = [session.project._animation(row.name) for row in layers if not row.muted]
    groups = {(bone, GROUP[channel]) for motion in motions for bone, channels in motion.get("bones", {}).items()
              for channel in channels if channel in GROUP}
    return tuple(sorted(groups)), motions


async def read(doc, source, layers, groups, samples, *, collect, cancelled, progress):
    """Report one isolated pose at a time. Never advance the visible player."""
    session = doc.session
    actor = EditorSpine(doc.src, atlas=doc.atlas, animation=source, width=32, height=32, pixel_ratio=1, loop=False)
    setup = {b["name"]: b for b in session.document["bones"]}
    async with actor.session() as worker:
        native = worker.info.get("local_pose", False)
        commands = []
        if not native:
            if not groups:
                raise AnimationEditingError("This runtime can bake bone timelines only. Choose a layer with bone keys.")
            commands.extend([("document", [], _probe(session, source, layers, groups)), ("animation", source, False)])
        elif doc.state.skin:
            commands.append(("skin", doc.state.skin))
        commands.append(("motion_layers", data(layers)))
        for index, t in enumerate(samples):
            if cancelled():
                raise InterruptedError
            frame = await checked_frame(worker, 0., *commands, ("seek", t))
            commands.clear()
            if native:
                pose = await worker.get_local_pose(deform=True)
                bones = {b.name: b for b in pose.bones}
                values = [_relative(group, setup[name], bones[name]) for name, group in groups]
            else:
                pose = None
                values = [_decode(group, row) for (_, group), row in zip(groups, frame.state["bones"][2:], strict=True)]
            collect(t, values, pose)
            progress((index + 1) / len(samples))
        return native
