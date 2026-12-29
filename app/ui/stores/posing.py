"""Direct Live2D posing on the stage, with a private draft for the duration of a drag."""
from __future__ import annotations

from dataclasses import dataclass

from ...i18n import tr
from ...presentation import posing
from ...studio.live2d_grab import Anchor
from .jobs import REFUSED


@dataclass
class Drag:
    anchor: Anchor
    pose: dict
    drivers: list
    start: tuple
    cursor: tuple
    values: dict


class PoseTool:
    def __init__(self, doc):
        self.doc, self.store = doc, doc.store
        self.drag: Drag | None = None

    def _cursor(self):
        state = self.doc.state
        return (self.store.state.revision, self.store.state.animation, self.store.time, self.store.view, self.doc.player,
                state.mirrored, state.dynamics, state.pose_mode, state.auto_key)

    def begin(self, x, y):
        self.cancel()
        doc, state = self.doc, self.doc.state
        if self.store.state.busy or not doc.session._core_model:
            return False
        self.store.pause()
        try:
            point = doc.canvas_point(x, y)
            anchor = Anchor.pick(doc.scene(), point)
            if not anchor:
                return False  # drag empty space to pan
            pose = doc.pose(self.store.state.animation, self.store.time)
            locked = state.pose_mode == "single"
            with anchor.probe(doc.session._core_model, pose) as measure:
                drivers = posing.candidates(measure, doc.limits, pose, focus=state.parameter if locked else "",
                                            local=state.pose_mode == "local")
            if not drivers:
                self.store.refused(tr("The selected parameters cannot move this point. Try another part or mode.",
                                      "所选参数无法移动此处，请换一个部位或摆姿方式。",
                                      "この点は動かせません。別の場所かモードをお試しください。"))
                return True
            state.picked = anchor.drawable
            state.related = tuple(driver.name for driver in drivers)
            state.search = ""
            state.only_keyed = state.only_manual = False
            state.only_related = True
            doc.select_parameter(drivers[0].name)
            doc._show_outlines()
            self.drag = Drag(anchor, pose, drivers, point, self._cursor(), {})
            doc.overlay.grip((x, y), (x, y))
        except REFUSED as exc:
            self.store.refused(str(exc))
        return True

    def move(self, x, y):
        doc, drag = self.doc, self.drag
        if not drag:
            return
        if self._cursor() != drag.cursor or self.store.state.busy:
            self.cancel()
            return
        try:
            px, py = doc.canvas_point(x, y)
            with drag.anchor.probe(doc.session._core_model, drag.pose) as measure:
                drag.values = posing.fit(measure, drag.drivers, (px - drag.start[0], py - drag.start[1]))
                origin, reached = measure({}), measure(drag.values)
            actual = tuple(a + b - c for a, b, c in zip(drag.start, reached, origin, strict=True))
            doc.overlay.grip(doc.stage_point(*actual), (x, y))
            pose = {**drag.pose, **drag.values}
            doc.player.set_pose(pose)
            doc.parameters.set_values(pose)
            doc.readout.value = pose[doc.state.parameter]
        except REFUSED as exc:
            self.cancel()
            self.store.refused(str(exc))

    def cancel(self):
        drag, self.drag = self.drag, None
        if drag and self.store.doc is self.doc:
            self.doc.overlay.grip()
            self.store.show_pose()

    def end(self):
        drag, doc = self.drag, self.doc
        if not drag or not drag.values or self._cursor() != drag.cursor or self.store.state.busy:
            self.cancel()
            return
        self.drag = None
        doc.overlay.grip()
        if doc.state.auto_key and self.store.state.animation:
            doc.key_values(drag.values)
        else:
            doc.hold_values(drag.values)
