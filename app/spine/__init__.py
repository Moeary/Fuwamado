"""The Spine player of the editor: takes a changed skeleton without starting again, reports bones, draws a skeleton to grab.

The second part of the renderer's module name tells flet-anim which engine to
start, so this package must stay named ``spine``.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

import flet_anim as anim


class EditorSpine(anim.Spine):
    def __init__(self, src: str | Path, **options):
        super().__init__(src, **options)
        self._module = "app.spine.renderer"

    def load_document(self, textures: Iterable[str] = ()) -> None:
        """Read the skeleton file again, and these pages of the atlas (by file name). Bones moved by hand go back."""
        self._send("document", sorted(textures))

    def hide_slots(self, names: Iterable[str]) -> None:
        self._send("hide_slots", sorted(names), key="hide_slots")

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
        if name == "document":  # a renderer started again reads the file itself
            for key in [k for k in held if isinstance(k, tuple) and k[0] == "bone"]:
                held.pop(key)
        elif name in ("hide_slots", "outline", "skeleton"):
            held.pop(name, None)
            if args[0]:
                held[name] = command
        else:
            super()._remember(held, command)
