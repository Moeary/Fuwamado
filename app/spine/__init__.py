"""The Spine player of the editor: takes a changed skeleton without starting again, reports bones, draws a skeleton to grab.

The second part of the renderer's module name tells flet-anim which engine to
start, so this package must stay named ``spine``.
"""
from __future__ import annotations

import base64
import zlib
from collections.abc import Iterable, Mapping
from pathlib import Path

import flet_anim as anim
from flet_anim.spine.source import resolve_source

from ..core import spine_mix
from ..core.play_window import WindowPlayer


class EditorSpine(WindowPlayer, anim.Spine):
    # Preserve hidden slots and the setup pose in a copy, never editing guides.
    _LOOK = anim.Spine._LOOK | {"hide_slots", "setup_pose", "motion_layers", "camera_tracks"}

    def __init__(self, src: str | Path, *, inspect_pose: bool = True, **options):
        super().__init__(src, **options)
        self._module = "app.spine.renderer"
        self._options["inspect_pose"] = inspect_pose

    def setup_pose(self) -> None:
        """Drop the animation without inserting a synthetic action into the user's catalog."""
        self._send("setup_pose")

    def set_mixer(self, layers: tuple[spine_mix.Overlay, ...]) -> None:
        """An ordered stack whose local clocks follow the base playhead."""
        self._send("motion_layers", spine_mix.data(layers), key="motion_layers")

    def load_document(self, textures: Iterable[str] = ()) -> None:
        """Pair each queued animation command with its own skeleton revision.

        The editor can perform several undo/redo operations before the worker
        reads even one frame. The mutable preview path then points at the last
        edit. Only the skeleton varies, so keep atlas files out of the queue.
        """
        source = resolve_source(self.src, self._options.get("atlas"), self._options.get("family"))
        snapshot = base64.b64encode(zlib.compress(source.skeleton, level=1)).decode("ascii")
        self._options["animation"] = None  # a remount must not request a renamed or deleted startup motion
        self._send("document", sorted(textures), snapshot)

    def hide_slots(self, names: Iterable[str]) -> None:
        self._send("hide_slots", sorted(names), key="hide_slots")

    def mark_mesh(self, shape: Mapping | None) -> None:
        """Request indexed on-stage editing handles. Deliberately absent from export clones."""
        self._send("mesh_edit", shape, key="mesh_edit")

    def outline_slots(self, names: Iterable[str]) -> None:
        self._send("outline", list(names), key="outline")

    def draw_skeleton(self, look: Mapping | None) -> None:
        """``shown``: {bone: kind}, ``links``: [(chain end, target)], ``selected`` and ``names``; None draws nothing."""
        self._send("skeleton", dict(look) if look else None, key="skeleton")

    def pose_bone(self, name: str, values: Mapping[str, float] | None) -> None:
        """Hold local values of one bone on top of the animation; None lets go."""
        self._send("bone", name, dict(values) if values else None, key=("bone", name))

    async def slots_at(self, x: float, y: float) -> list[str]:
        """The slots drawn at a point (0…1 from the top left), the topmost first."""
        model = self._current_model()
        if not (0 <= x < 1 and 0 <= y < 1):
            return []
        return (await self.hit_test(x * model.width, y * model.height))["slots"]

    def _remember(self, held, command) -> None:
        name, *args = command
        if name in ("animation", "one_shot"):
            held.pop("setup_pose", None)
        if name == "setup_pose":
            held.pop("animation", None)
            held[name] = command
        elif name == "document":  # a renderer started again reads the file itself
            for key in [k for k in held if isinstance(k, tuple) and k[0] == "bone"]:
                held.pop(key)
        elif name in ("hide_slots", "outline", "skeleton", "motion_layers", "mesh_edit"):
            held.pop(name, None)
            if args[0]:
                held[name] = command
        else:
            super()._remember(held, command)
