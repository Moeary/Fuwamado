"""Which models this installation can play (``flet_anim`` checks files only, no OpenGL)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import flet_anim as anim
from flet_anim.spine.runtime import PINS

from .. import edition
from ..paths import ROOT, is_packaged
from .models import LIVE2D, SPINE

SPINE_VERSIONS = tuple(PINS)
LICENSE_REQUIRED = "live2d_license_required"
LEFT_OUT = "live2d_left_out"  # a browser edition built without the Live2D bridge


def demo_model() -> Path | None:
    """Resolve Lumi locally, including on a first launch without network access."""
    try:
        return anim.sample(SPINE, root=ROOT / "native/examples" if is_packaged() else None)
    except FileNotFoundError:
        return None


@dataclass(frozen=True, slots=True)
class RuntimeStatus:
    spine: tuple[str, ...]  # the versions that can play
    live2d: bool
    live2d_code: str = ""
    live2d_message: str = ""

    def plays(self, kind: str) -> bool:
        return self.live2d if kind == LIVE2D else bool(self.spine)

    @property
    def live2d_offered(self) -> bool:
        """Only a source install can compile the bridge. The Web trial accepts a user-supplied Core."""
        if edition.in_browser():
            return self.live2d_code != LEFT_OUT
        return not edition.remote() and not is_packaged()


def status() -> RuntimeStatus:
    live2d = anim.check_backend(LIVE2D)
    return RuntimeStatus(
        tuple(v for v in SPINE_VERSIONS if anim.check_backend(SPINE, family=v).ready),
        live2d.ready, live2d.code, live2d.message,
    )
