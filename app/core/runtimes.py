"""Which models this installation can play (``flet_anim`` checks files only, no OpenGL)."""
from __future__ import annotations

from dataclasses import dataclass

import flet_anim as anim
from flet_anim.spine.runtime import PINS

from .models import LIVE2D, SPINE

SPINE_VERSIONS = tuple(PINS)
LICENSE_REQUIRED = "live2d_license_required"


@dataclass(frozen=True, slots=True)
class RuntimeStatus:
    spine: tuple[str, ...]  # the versions that can play
    live2d: bool
    live2d_code: str = ""
    live2d_message: str = ""

    def plays(self, kind: str) -> bool:
        return self.live2d if kind == LIVE2D else bool(self.spine)


def status() -> RuntimeStatus:
    live2d = anim.check_backend(LIVE2D)
    return RuntimeStatus(
        tuple(v for v in SPINE_VERSIONS if anim.check_backend(SPINE, family=v).ready),
        live2d.ready, live2d.code, live2d.message,
    )
