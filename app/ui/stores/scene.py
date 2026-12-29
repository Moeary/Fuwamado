"""The viewer and editor share one optional, session-local set of image layers."""
from __future__ import annotations

from dataclasses import dataclass

import flet as ft

from ...core.scene import Scene


@ft.observable
@dataclass
class Scenery:
    layout: Scene = Scene()
    visible: bool = True

    @property
    def current(self):
        return self.layout if self.visible else Scene()
