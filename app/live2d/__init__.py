"""The Live2D player of the editor: single ArtMeshes can fade, several can be outlined and textures replaced live.

The second part of the renderer's module name tells flet-anim which engine to
start, so this package must stay named ``live2d``.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path

import flet_anim as anim

from ..core.play_window import WindowPlayer
from ..studio import live2d_colors


class EditorLive2D(WindowPlayer, anim.Live2D):
    # Copies for the desktop and export keep the edited appearance, never selection outlines.
    _LOOK = anim.Live2D._LOOK | {"drawables", "pose", "model_opacity", "camera_tracks", "physics_rig", "palette", "swatches"}

    def __init__(self, src: str | Path, **options):
        super().__init__(src, **options)
        self._module = "app.live2d.renderer"

    def set_palette(self, base=(), tracks=None) -> None:
        self._send("palette", live2d_colors.data(base), {key: live2d_colors.data(rows) for key, rows in (tracks or {}).items()},
                   key="palette")

    def set_swatches(self, rows=()) -> None:
        self._send("swatches", list(rows), key="swatches")

    def set_expression_library(self, changes: Mapping[str, str | None]) -> None:
        """Override expression files for this editor only. Follow with the desired selection."""
        self._send("expression_library", dict(changes))

    def set_rig(self, data: dict | None) -> None:
        """Swap validated physics settings on this renderer without reloading the artwork."""
        self._send("physics_rig", json.dumps(data, ensure_ascii=False, allow_nan=False) if data else None, key="physics_rig")

    def set_pose(self, values: Mapping[str, float]) -> None:
        """Base values of the parameters, the others at their default; effects still act on top of them."""
        self._send("pose", dict(values), key="pose")

    def set_model_opacity(self, value: float) -> None:
        self._send("model_opacity", value, key="model_opacity")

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
        if name == "expression_library":
            held.pop("expression", None)
            held.pop(name, None)
            if args[0]:
                held[name] = command
        elif name in ("pose", "model_opacity"):
            held[name] = command
        elif name in ("drawables", "outlines", "palette", "swatches"):
            held.pop(name, None)
            if any(args):
                held[name] = command
        elif name == "texture":  # a renderer started again reads the file itself
            pass
        else:
            super()._remember(held, command)
