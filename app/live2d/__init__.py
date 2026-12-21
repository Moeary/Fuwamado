"""The Live2D player of the editor: single ArtMeshes can fade, several can be outlined and textures replaced live.

The second part of the renderer's module name tells flet-anim which engine to
start, so this package must stay named ``live2d``.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

import flet_anim as anim


class EditorLive2D(anim.Live2D):
    def __init__(self, src: str | Path, **options):
        super().__init__(src, **options)
        self._module = "app.live2d.renderer"

    def set_pose(self, values: Mapping[str, float]) -> None:
        """Base values of the parameters, the others at their default; effects still act on top of them."""
        self._send("pose", dict(values), key="pose")

    def set_drawables(self, opacities: Mapping[str, float]) -> None:
        """Multiply the opacity of these ArtMeshes; all others are shown as the model says."""
        self._send("drawables", dict(opacities), key="drawables")

    def set_outlines(self, selected: Iterable[str], related: Iterable[str] = ()) -> None:
        """Outline ArtMeshes: a solid line for ``selected``, a dashed one for ``related``."""
        self._send("outlines", list(selected), list(related), key="outlines")

    def replace_texture(self, index: int, path: str | Path) -> None:
        self._send("texture", int(index), str(Path(path).resolve()), key=("texture", index))

    def _remember(self, held, command) -> None:
        name, *args = command
        if name == "pose":
            held[name] = command
        elif name in ("drawables", "outlines"):
            held.pop(name, None)
            if any(args):
                held[name] = command
        elif name == "texture":  # a renderer started again reads the file itself
            pass
        else:
            super()._remember(held, command)
