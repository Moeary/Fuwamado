"""Spine vertex editing on the rendered stage. An entire gesture is one undo step."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from ...core.animation_render import checked_frame
from ...core.spine_geometry import Surface, active, skins
from ...i18n import tr
from ...presentation import spine_mesh
from ...presentation.spine_weights import Brush
from ...spine import EditorSpine
from .jobs import REFUSED


@dataclass
class Drag:
    cursor: tuple
    bones: list
    x: float
    y: float
    scale: tuple[float, float]
    weights: dict
    previewed: float = 0.
    pending: spine_mesh.Change | None = None


class MeshTool:
    def __init__(self, doc):
        self.doc = doc
        self.state, self.store = doc.state, doc.store
        self.surface: Surface | None = None
        self.drag: Drag | None = None
        self._cached = None
        self._shown = None
        self._token = 0

    def attachment(self, slot=None):
        slot = slot or self.state.name
        if name := self.doc.attachment(slot):
            table = skins(self.doc.session.document)
            return active(table, self.state.skin, slot, name)
        return None

    def available(self):
        ref = self.attachment()
        return ref and ref.data(skins(self.doc.session.document)).get("type") in ("mesh", "linkedmesh")

    def open(self):
        self.store.pause()
        self.state.mesh, self.state.bones = True, False
        self.store.state.key = None
        self.doc.preview_mixer()
        self.doc._show_marks()
        self.store.show_track()

    def close(self):
        if not self.state.mesh:
            return
        self.cancel()
        self.state.mesh = False
        self.state.vertices = ()
        self.surface, self._cached = None, None
        self.doc.preview_mixer()
        self.doc._show_marks()
        self.store.show_track()

    def sync(self):
        """A change of skin or keyed attachment can replace the entire surface."""
        if self.state.mesh:
            ref = self.attachment()
            cached = ref, self.doc.session._revision
            if self._cached != cached:
                old = self.surface
                self._cached = cached
                try:
                    self.surface = Surface.read(self.doc.session.document, ref) if ref and self.available() else None
                except REFUSED as exc:
                    self.surface = None
                    self.store.refused(str(exc))
                if old != self.surface:
                    self.state.vertices = ()
                    self._token += 1
                    self.state.view += 1
                    self.store.show_track()
        self.mark()

    async def brush(self, setup):
        """The setup pose includes constraints and custom bone inheritance. Sample it in isolation."""
        surface = self.surface
        actor = EditorSpine(self.doc.src, atlas=self.doc.atlas, animation=setup, loop=False, inspect_pose=True,
                            width=64, height=64, pixel_ratio=1)
        look = [("skin", self.state.skin)] if self.state.skin else []
        async with actor.session() as player:
            frame = await checked_frame(player, 0., *look, ("seek", 0.))
        return Brush(self.doc.session, surface, frame.state["bones"])

    def weights(self, values=None):
        self._shown = None
        if self.doc.player and self.surface:
            if values is None:
                self.mark()
            else:
                self.doc.player.mark_mesh({**self.surface.overlay(), "selected": list(self.state.vertices),
                                           "token": self._token, "weights": values})

    def mark(self):
        player = self.doc.player
        if player is None:
            return
        stamp = (player, self._token, self.state.vertices) if self.surface else None
        if stamp != self._shown:
            self._shown = stamp
            player.mark_mesh({**self.surface.overlay(), "selected": list(self.state.vertices),
                              "token": self._token} if self.surface else None)

    @property
    def keys(self):
        if self.surface:
            return spine_mesh.timeline(self.doc.session, self.store.state.animation, self.surface.timeline)
        return []

    @property
    def times(self):
        return tuple(row.get("time", 0.) for row in self.keys)

    @property
    def current(self):
        return next((i for i, t in enumerate(self.times) if abs(t - self.store.time) <= spine_mesh.EPSILON), None)

    def _edit(self, **changes):
        return spine_mesh.edit(self.doc.session, self.surface, self.store.state.animation, self.store.time, **changes)

    def key(self, **changes):
        if self.surface and self.store.state.animation and not self.store.state.busy:
            self.cancel()
            self.store.pause()
            self.store.edit(lambda: self._edit(**changes).commit(self.doc.session))

    def select(self, indices):
        self.state.vertices = tuple(sorted(indices))
        self.mark()

    def points(self):
        player, stage = self.doc.player, self.store.stage
        if not player or not stage or not self.surface:
            return []
        data = player.state
        mesh = data.get("mesh") or {}
        if mesh.get("token") != self._token or not data.get("projection"):
            return []
        w, h = stage.shown
        sx, sy, tx, ty = data["projection"]
        return [((stage.width + (x * sx + tx) * w) / 2, (stage.height - (y * sy + ty) * h) / 2)
                for x, y in mesh.get("points", ())]

    @staticmethod
    def _nearest(points, x, y):
        distance, index = min((((a - x) ** 2 + (b - y) ** 2, i) for i, (a, b) in enumerate(points)),
                              default=(math.inf, None))
        return index if distance < 12 ** 2 else None

    def click(self, x, y):
        self.store.pause()
        index = self._nearest(self.points(), x, y)
        if index is None:
            if not self.state.multi:
                self.select(())
        elif self.state.multi:
            self.select(set(self.state.vertices) ^ {index})
        else:
            self.select((index,))

    def _cursor(self):
        return (self.store.state.revision, self.store.state.animation, self.store.time, self.doc.player,
                self.state.vertices, self.state.skin, self.state.mirrored, self.state.mixer, self._token)

    def _scale(self):
        sx, sy, *_ = self.doc.player.state["projection"]
        w, h = self.store.stage.shown
        return 2 / (sx * w), -2 / (sy * h)

    def begin(self, x, y):
        self.cancel()
        points = self.points()
        index = self._nearest(points, x, y)
        if index is None or self.store.state.busy:
            return False
        self.store.pause()
        if index not in self.state.vertices:
            self.select((*self.state.vertices, index) if self.state.multi else (index,))
        weights = spine_mesh.displacement(points, set(self.state.vertices), 1., 1., self.state.radius)
        self.drag = Drag(self._cursor(), self.doc.player.state["bones"], x, y, self._scale(), weights)
        return True

    def move(self, x, y):
        drag = self.drag
        if drag is None:
            return
        if drag.cursor != self._cursor() or self.store.state.busy:
            self.cancel()
            return
        dx, dy = (x - drag.x) * drag.scale[0], (y - drag.y) * drag.scale[1]
        try:
            if dx or dy:
                shifts = {i: (dx * k, dy * k) for i, (k, _) in drag.weights.items()}
                changes = self.surface.move(drag.bones, shifts, setup=not self.store.state.animation)
                drag.pending = self._edit(moves=changes)
            else:
                drag.pending = None
            # Native document reload and hit-test data are deliberately batched.
            if time.monotonic() - drag.previewed >= .075:
                self.doc.preview_slot(drag.pending)
                drag.previewed = time.monotonic()
        except REFUSED as exc:
            self.cancel()
            self.store.refused(str(exc))

    def cancel(self):
        drag, self.drag = self.drag, None
        if drag and drag.previewed and self.store.doc is self.doc:
            self.doc.preview_slot()

    def end(self):
        drag = self.drag
        if drag and drag.pending and drag.cursor == self._cursor() and not self.store.state.busy:
            self.drag = None
            self.store.edit(drag.pending.commit, self.doc.session)
        else:
            self.cancel()

    def transform(self, field: str, value: float):
        """Numeric transforms use visible pixels, clockwise degrees and percent."""
        self.cancel()
        self.store.pause()
        points, selected = self.points(), set(self.state.vertices)
        if not points or not selected or self.store.state.busy:
            return
        if not math.isfinite(value) or abs(value) > 1e5:
            self.store.refused(tr("Invalid mesh transform.", "网格变换数值无效。", "変形値が無効です。"))
            return
        sx, sy = self._scale()
        cx, cy = (sum(points[i][axis] for i in selected) / len(selected) for axis in (0, 1))
        angle = math.radians(value) if field == "angle" else 0.
        scale = value / 100 if field == "scale" else 1.
        a, b = math.cos(angle) * scale - 1, math.sin(angle) * scale
        dx, dy = value if field == "x" else 0., value if field == "y" else 0.
        shifts = {}
        for i, (weight, _) in spine_mesh.displacement(points, selected, 1., 1., self.state.radius).items():
            x, y = points[i][0] - cx, points[i][1] - cy
            shifts[i] = ((dx + a * x - b * y) * sx * weight, (dy + b * x + a * y) * sy * weight)

        def commit():
            moves = self.surface.move(self.doc.player.state["bones"], shifts, setup=not self.store.state.animation)
            self._edit(moves=moves).commit(self.doc.session)
        self.store.edit(commit)
