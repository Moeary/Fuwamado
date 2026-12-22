"""Shell layout from the window size, without a UI framework.

Components read ``LayoutState`` and never ``page.width`` or breakpoints of
their own.
"""
from __future__ import annotations

from dataclasses import dataclass

from .tokens import Size

SIDE_PANEL_FROM = 760  # content width that fits the viewer's stage and its panel side by side
INSPECTOR_RANGE = (260, 480)
MIN_STAGE = 360


@dataclass(frozen=True, slots=True)
class LayoutState:
    width: float
    height: float

    @property
    def content_width(self) -> float:
        return max(0.0, self.width - Size.NAV_RAIL - 1)

    @property
    def side_panel(self) -> bool:
        return self.content_width >= SIDE_PANEL_FROM

    @property
    def page_padding(self) -> float:
        return 16 if self.content_width < 600 else 24

    def inspector_width(self, wanted: float) -> float:
        low, high = INSPECTOR_RANGE
        return max(low, min(high, self.content_width - MIN_STAGE, wanted))
