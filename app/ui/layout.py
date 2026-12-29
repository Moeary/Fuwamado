"""Shell layout from the window size, without a UI framework.

Components read ``LayoutState`` and never ``page.width`` or breakpoints of
their own.
"""
from __future__ import annotations

from dataclasses import dataclass

from .tokens import Size, Space

COMPACT_BELOW = 600  # a phone upright: navigation at the bottom, buttons as icons
SHORT_BELOW = 560  # a phone on its side, or a low window: what can wait is folded
SIDE_PANEL_FROM = 760  # content width that fits a stage and its panel side by side
TOOLBAR_FROM = 720  # content width that fits all of the editor's buttons
INSPECTOR_RANGE = (260, 480)
MIN_STAGE = 360
SHORT_MIN_STAGE = 280
SHORT_INSPECTOR = 224
# A landscape Android WebView can have only 604 logical pixels between the
# system bars. Leave room for the rail, the actual splitter and both panes.
SHORT_SIDE_PANEL_FROM = SHORT_MIN_STAGE + Space.SM + SHORT_INSPECTOR
NARROW_STAGE = 480  # below it the bars of the stage keep to what is used most
ARRANGEMENT_SHELF_FROM = 920  # arranger width that fits takes, picture and inspector in a row
SHEET_MIN = 140
STAGE_ABOVE_SHEET = 200  # height that is left to the picture itself
# Posters of a small library: how many columns to try, the best first. More models than that make a grid.
POSTER_COLUMNS = {1: (1,), 2: (2, 1), 3: (3, 2, 1), 4: (2, 4), 5: (3, 2, 5), 6: (3, 2, 6)}
POSTER_MIN = (240, 264)  # smaller than that the picture is no larger than in the grid
POSTER_MAX = (640, 720)
POSTER_INFO = 84  # the lines below the picture
POSTER_PICTURE = 512  # a thumbnail drawn larger than that gets blurred
POSTER_LABEL_FROM = 300  # width that fits a labelled button beside the heart
FEATURE_MIN = (600, 300)  # a single model with its details at the right
FEATURE_MAX = (1280, 720)
UPRIGHT_BELOW = 840  # a window higher than wide and narrower than that is a tablet held upright
UPRIGHT_FEATURE_MIN = 640  # height that fits a picture with the facts of a single model below it
UPRIGHT_FACTS = 380  # the usual height of those facts and their buttons
PHONE_POSTER_MIN = 240  # each of two posters above one another on a phone
PHONE_FEATURE_MIN = 320  # a single model on a phone; a lower page scrolls
PHONE_ACTION = Size.TOUCH_TARGET + Space.LG  # the button below its caption


@dataclass(frozen=True, slots=True)
class PosterSpace:
    """How the few models of a small library share the page. The sizes are limits: a lower page makes the rows lower."""
    columns: int
    rows: int
    width: float  # of all posters together
    height: float
    labels: bool  # the button on the picture says what it does
    details: float = 0.  # width of the pane beside the picture of a single model
    picture: float = POSTER_PICTURE
    margin: float = Space.LG  # around the picture
    action: bool = False  # a button of the full width below the caption
    facts: bool = False  # the details of a single model stand below its picture
    scroll: bool = False  # the page is lower than ``height``, which is then exact


@dataclass(frozen=True, slots=True)
class StageSpace:
    """The available row width after dragging the side inspector."""
    width: float

    @property
    def minimal(self) -> bool:
        return self.width < 388

    @property
    def narrow(self) -> bool:
        return self.width < 540

    @property
    def tight(self) -> bool:
        return self.width < 685

    @property
    def roomy(self) -> bool:
        return self.width >= 968

    @property
    def motion_width(self) -> float:
        if self.minimal:
            return min(170, max(96, self.width - 176))
        if self.narrow:
            return min(171, max(84, self.width - 268))
        if self.tight:
            return min(175, max(118, self.width - 410))
        return 206 if self.roomy else min(196, max(130, self.width - 542))


@dataclass(frozen=True, slots=True)
class ArrangementSpace:
    """Sizes inside the full-page arranger. ``top``, ``deck`` and ``shelf`` are 0 without a studio layout."""
    stage: float  # width of the preview's pane
    picture: float  # width and height that the picture may fill
    height: float
    fields: float  # width of the inspector's content
    top: float = 0.  # height of the preview and inspector above the timeline
    deck: float = 0.  # content width of the timeline
    shelf: float = 0.  # width of the list of takes at the left

    @property
    def track_head(self) -> float:
        return min(240., max(148., round(self.deck * .18)))

    @property
    def tall_inspector(self) -> bool:
        """Room for the placement fields below those of the layer."""
        return self.top >= 800


@dataclass(frozen=True, slots=True)
class LayoutState:
    width: float
    height: float

    @property
    def compact(self) -> bool:
        return self.width < COMPACT_BELOW

    @property
    def minimal_bar(self) -> bool:
        return StageSpace(self.content_width).minimal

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
    def small_inspector(self) -> bool:
        return self.short or not self.side_panel

    def inspector_list_height(self) -> float:
        return max(144, min(256, self.content_height * 0.43))

    @property
    def toolbar(self) -> bool:
        return self.content_width >= TOOLBAR_FROM

    @property
    def wide_page(self) -> bool:
        """Two form columns, independent of the stage's short-landscape exception."""
        return self.content_width >= SIDE_PANEL_FROM

    @property
    def tool_width(self) -> float:
        """Space inside the main card, after the page margin and optional settings pane."""
        sidebar = Size.SMALL_DIALOG + Space.LG if self.wide_page else 0
        return self.content_width - 2 * (self.page_padding + Space.LG) - sidebar

    @property
    def narrow_tool(self) -> bool:
        return self.tool_width < 520

    @property
    def tool_height(self) -> float:
        return min(470, max(340, self.content_height * .52))

    @property
    def action_labels(self) -> bool:
        return self.content_width >= 940

    @property
    def tight_header(self) -> bool:
        return self.content_width < 520

    @property
    def preview_height(self) -> float:
        return min(340, max(140, min(self.content_height * .4, self.content_width * .46)))

    @property
    def desktop_map_size(self) -> tuple[float, float]:
        pane = Size.SMALL_DIALOG + Space.XL if self.wide_page else 0
        width = max(1, min(self.content_width, Size.FORM_MAX_WIDTH + Size.INSPECTOR) - 2 * self.page_padding - pane)
        return width, min(455, max(140, min(self.content_height * .55, width * .68)))

    @property
    def arrangement_padding(self) -> float:
        if self.arrangement_studio:
            return Space.MD
        return Space.SM if self.short else self.page_padding

    @property
    def arrangement_studio(self) -> bool:
        """Preview and inspector above a timeline of the full width."""
        return self.side_panel and not self.short

    @property
    def fold_preview(self) -> bool:
        """A portrait keyboard may leave space only for the fields being edited."""
        return not self.side_panel and self.content_height < 400

    @property
    def arrangement_size(self) -> tuple[float, float, float]:
        """Preview width, inspector width and preview height inside the full-page arranger."""
        space = self.arrangement()
        return space.picture, space.fields, space.height

    def arrangement(self, lanes: float = 2 * Size.TRACK, *, ratio: float = 16 / 9, shelf: bool = False) -> ArrangementSpace:
        """Divide the arranger for lanes of this total height and a picture of this ratio.

        ``shelf`` asks for a list at the left, which is given where the picture keeps enough width.
        """
        width = max(100., self.content_width - 2 * self.arrangement_padding)
        if not self.arrangement_studio:
            left = right = width
            if self.side_panel:
                right = min(450., max(SHORT_INSPECTOR, round(width * .42)))
                left = width - Space.MD - right
            available = self.content_height - 2 * Size.STAGE_BAR - 2 * self.arrangement_padding
            ceiling = min(available - 100, available * .55) if self.side_panel else available * .33
            return ArrangementSpace(left, left, max(56., min(left * .72, ceiling)), right)

        room = self.content_height - Size.STAGE_BAR - 1 - 2 * self.arrangement_padding
        inspector = min(400., max(Size.INSPECTOR, round(width * .27)))
        listing = min(300., max(208., round(width * .21))) if shelf and width >= ARRANGEMENT_SHELF_FROM else 0.
        stage = width - inspector - Space.SM - (listing + Space.SM if listing else 0.)
        picture = stage - 2 * Space.SM - 2
        # Borders and paddings of the panes, with the bar at the top of each.
        frame = Size.TOUCH_TARGET + Size.RULER + 2 * Space.XS + 2
        chrome = Size.TOUCH_TARGET + Space.SM + 2
        timeline = min(frame + lanes, room * .42)
        # On an upright monitor a wide picture leaves the rest to the timeline.
        top = min(room - Space.SM - timeline, max(560., picture / ratio + chrome))
        return ArrangementSpace(stage, picture, top - chrome, inspector - 2 * Space.MD - 2, top,
                                width - 2 * Space.SM - 2, listing)

    @property
    def page_padding(self) -> float:
        return 16 if self.content_width < 600 else 24

    @property
    def page_height(self) -> float:
        """What a page has below its title, with a margin at the bottom."""
        return max(0., self.content_height - Size.TOUCH_TARGET - 2 * Space.LG - Space.MD)

    @property
    def welcome_height(self) -> float:
        """The sample model of an empty library: the whole pane beside the tasks, or only its picture above them."""
        if self.tight_header:
            return min(180, max(88, self.page_height * .24))
        return max(160, min(600, self.page_height, self.content_width * .52))  # lower than that the page scrolls

    def posters(self, count: int, *, notes: int = 0) -> PosterSpace | None:
        """Room for ``count`` large models, or None where the grid serves them better.

        ``notes`` is how many messages stand between the filters and the models.
        """
        if count not in POSTER_COLUMNS or self.compact and count > 2:
            return None
        upright = not self.compact and self.width < UPRIGHT_BELOW and self.height > self.width
        width = min(self.content_width, Size.GRID_MAX_WIDTH) - 2 * self.page_padding
        height = self.page_height - (1 + notes) * (Size.TOUCH_TARGET + Space.MD)
        if not self.action_labels and not self.short:
            height -= Space.XL  # the count has a line of its own
        if self.compact:
            height -= Size.TOUCH_TARGET + Space.SM  # the formats have a row below the search
            if count == 1:
                tallest = min(POSTER_MAX[1], width * 1.25 + POSTER_INFO + PHONE_ACTION)
                return PosterSpace(1, 1, width, max(PHONE_FEATURE_MIN, min(height, tallest)), width >= POSTER_LABEL_FROM,
                                   margin=Space.SM, action=True, scroll=height < PHONE_FEATURE_MIN)
        if count == 1 and upright and height >= UPRIGHT_FEATURE_MIN:
            return PosterSpace(1, 1, width, min(height, min(POSTER_MAX[1], width * 1.1) + UPRIGHT_FACTS), True, facts=True)
        if count == 1 and width >= FEATURE_MIN[0] and height >= FEATURE_MIN[1]:
            whole = min(width, FEATURE_MAX[0])
            details = min(360., max(264., round(whole * .34)))
            return PosterSpace(1, 1, whole, min(FEATURE_MAX[1], (whole - details) * 1.6), True, details)
        choices = POSTER_COLUMNS[count]
        if count == 2 and (self.compact or upright):  # above one another they fill a page that is higher than wide
            choices = (1,) if self.compact else (1, 2)
        lowest = PHONE_POSTER_MIN if self.compact else POSTER_MIN[1]
        for columns in choices:
            rows = -(-count // columns)
            across, down = (columns - 1) * Space.LG, (rows - 1) * Space.LG
            each = min(POSTER_MAX[0], (width - across) / columns)
            if each >= POSTER_MIN[0] and (height - down) / rows >= lowest:
                tallest = min(POSTER_MAX[1], each * 1.6 + POSTER_INFO)
                return PosterSpace(columns, rows, columns * each + across, rows * tallest + down, each >= POSTER_LABEL_FROM,
                                   margin=Space.SM if self.compact else Space.LG)
        return None

    def inspector_width(self, wanted: float) -> float:
        low, high = INSPECTOR_RANGE
        if self.short:
            room = self.content_width - SHORT_MIN_STAGE - Space.SM
            return max(SHORT_INSPECTOR, min(high, room, max(low, wanted)))
        return max(low, min(high, self.content_width - MIN_STAGE, wanted))

    def sheet_height(self, wanted: float) -> float:
        """Below the stage, which keeps its bars and some of the picture."""
        room = self.content_height - Size.STAGE_BAR - Size.SHEET_HANDLE - 2 * Size.STAGE_BAR - STAGE_ABOVE_SHEET
        return max(SHEET_MIN, min(room, wanted))

    def dialog_width(self, wanted: float) -> float:
        # Flutter's standard dialog has 40 px of horizontal inset and 24 px internal padding per side.
        return max(100., min(wanted, self.width - 128))

    def form_height(self, wanted: float) -> float:
        return max(144., min(wanted, self.height - 166))

    def curve_height(self) -> float:
        return max(90.0, min(170.0, round(self.height * 0.21)))
