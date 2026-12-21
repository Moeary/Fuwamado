"""Shell layout from the window size, without a UI framework.

Components read ``LayoutState`` and never ``page.width`` or breakpoints of
their own.
"""
from __future__ import annotations

from dataclasses import dataclass

from .tokens import Size

RAIL_EXTENDED_FROM = 1100  # narrower windows show the labelled rail
SIDE_PANEL_FROM = 760  # content width that fits the viewer's stage and its panel side by side
INSPECTOR_RANGE = (260, 480)
MIN_STAGE = 360


@dataclass(frozen=True, slots=True)
class LayoutState:
    width: float
    height: float
    rail_preference: bool = True

    @property
    def can_extend(self) -> bool:
        return self.width >= RAIL_EXTENDED_FROM

    @property
    def rail_extended(self) -> bool:
        return self.can_extend and self.rail_preference

    @property
    def nav_width(self) -> float:
        return Size.NAV_RAIL_EXTENDED if self.rail_extended else Size.NAV_RAIL

    @property
    def content_width(self) -> float:
        return max(0.0, self.width - self.nav_width - 1)

    @property
    def side_panel(self) -> bool:
        return self.content_width >= SIDE_PANEL_FROM

    @property
    def page_padding(self) -> float:
        return 16 if self.content_width < 600 else 24

    def inspector_width(self, wanted: float) -> float:
        low, high = INSPECTOR_RANGE
        return max(low, min(high, self.content_width - MIN_STAGE, wanted))
