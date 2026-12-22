"""Shell layout from the window size, without a UI framework.

Components read ``LayoutState`` and never ``page.width`` or breakpoints of
their own.
"""
from __future__ import annotations

from dataclasses import dataclass

from .tokens import Size

COMPACT_BELOW = 600  # a phone upright: navigation at the bottom, buttons as icons
SHORT_BELOW = 560  # a phone on its side, or a low window: what can wait is folded
SIDE_PANEL_FROM = 760  # content width that fits a stage and its panel side by side
SHORT_SIDE_PANEL_FROM = 560  # where the height is scarcer still
TOOLBAR_FROM = 720  # content width that fits all of the editor's buttons
INSPECTOR_RANGE = (260, 480)
MIN_STAGE = 360
SHORT_MIN_STAGE = 280
NARROW_STAGE = 480  # below it the bars of the stage keep to what is used most
SHEET_MIN = 140
STAGE_ABOVE_SHEET = 200  # height that is left to the picture itself


@dataclass(frozen=True, slots=True)
class LayoutState:
    width: float
    height: float

    @property
    def compact(self) -> bool:
        return self.width < COMPACT_BELOW

    @property
    def short(self) -> bool:
        return self.height < SHORT_BELOW

    @property
    def content_width(self) -> float:
        return max(0.0, self.width if self.compact else self.width - Size.NAV_RAIL - 1)

    @property
    def content_height(self) -> float:
        return max(0.0, self.height - Size.NAV_BAR if self.compact else self.height)

    @property
    def side_panel(self) -> bool:
        """The panel stands at the right of the stage; otherwise it is a sheet below."""
        return self.content_width >= (SHORT_SIDE_PANEL_FROM if self.short else SIDE_PANEL_FROM)

    @property
    def narrow_stage(self) -> bool:
        return self.content_width - (Size.INSPECTOR if self.side_panel else 0) < NARROW_STAGE

    @property
    def toolbar(self) -> bool:
        return self.content_width >= TOOLBAR_FROM

    @property
    def page_padding(self) -> float:
        return 16 if self.content_width < 600 else 24

    def inspector_width(self, wanted: float) -> float:
        low, high = INSPECTOR_RANGE
        return max(low, min(high, self.content_width - (SHORT_MIN_STAGE if self.short else MIN_STAGE), wanted))

    def sheet_height(self, wanted: float) -> float:
        """Below the stage, which keeps its bars and some of the picture."""
        room = self.content_height - Size.STAGE_BAR - Size.SHEET_HANDLE - 2 * Size.STAGE_BAR - STAGE_ABOVE_SHEET
        return max(SHEET_MIN, min(room, wanted))

    def dialog_width(self, wanted: float) -> float:
        return min(wanted, self.width - 80)

    def curve_height(self) -> float:
        return max(90.0, min(170.0, round(self.height * 0.21)))
