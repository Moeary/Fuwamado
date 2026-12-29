"""Edit rigid Spine images in the pose shown on stage, including mirrored and sheared bones."""
from __future__ import annotations

import time
from dataclasses import dataclass

from ...core.spine_geometry import skins
from ...i18n import tr
from ...presentation.spine_region import Matrix, Placement
from .jobs import REFUSED


@dataclass
class Drag:
    cursor: tuple
    original: Placement
    bone: Matrix
    stage: object
    projection: tuple
    start: tuple
    pending: Placement | None = None
    shown: float = 0.

    def relative(self, px, py):
        x, y = self.stage.point(px, py)
        sx, sy, tx, ty = self.projection
        return self.original.local(self.bone, ((x - tx) / sx, (y - ty) / sy))


class PlaceTool:
    def __init__(self, doc):
        self.doc, self.store, self.state = doc, doc.store, doc.state
        self.drag: Drag | None = None

    def current(self):
        ref = self.doc.mesh.attachment()
        if ref and ref.data(skins(self.doc.session.document)).get("type", "region") == "region":
            return Placement.read(self.doc.session.document, ref)
        return None

    def open(self, mode="move"):
        self.store.pause()
        self.cancel()
        self.doc.mesh.close()
        self.state.placement, self.state.bones = mode, False
        self.store.state.key = None
        self.doc.preview_mixer()
        self.doc._show_marks()
        self.store.show_track()

    def close(self):
        if self.state.placement:
            self.cancel()
            self.state.placement = ""
            self.doc.preview_mixer()
            self.store.show_track()

    def _cursor(self):
        state, store = self.state, self.store
        return (store.state.revision, store.state.animation, store.time, self.doc.player, state.skin, state.name,
                state.placement, state.mirrored, store.stage, store.view)

    def matrix(self):
        slot = self.doc.session.slot(self.state.name)
        matrices = self.doc.player.state.get("bones", ())
        for row, matrix in zip(self.doc.session.document["bones"], matrices, strict=False):
            if row["name"] == slot["bone"] and matrix[6]:
                return Matrix(*matrix[:6])
        return None

    def begin(self, px, py):
        self.cancel()
        if self.store.state.busy or not self.store.stage or self.state.name in self.state.hidden:
            return False
        self.store.pause()
        placement = self.current()
        matrix = self.matrix()
        projection = self.doc.player.state.get("projection")
        if not placement or not matrix or not projection or not all(projection[:2]):
            return False
        drag = Drag(self._cursor(), placement, matrix, self.store.stage, tuple(projection), ())
        try:
            drag.start = drag.relative(px, py)
        except REFUSED as exc:
            self.store.refused(str(exc))
            return False
        if self.state.placement == "move" and not placement.contains(drag.start):
            return False
        self.drag = drag
        return True

    def move(self, px, py):
        drag = self.drag
        if not drag:
            return
        if self._cursor() != drag.cursor or self.store.state.busy:
            self.cancel()
            return
        try:
            dest = drag.relative(px, py)
            drag.pending = drag.original.gesture(self.state.placement, drag.start, dest) if drag.start != dest else None
            if time.monotonic() - drag.shown >= .06:
                self.doc.preview_slot(drag.pending)
                drag.shown = time.monotonic()
        except REFUSED as exc:
            self.cancel()
            self.store.refused(str(exc))

    def end(self):
        drag = self.drag
        if drag and drag.pending and self._cursor() == drag.cursor and not self.store.state.busy:
            self.drag = None
            if self.store.edit(drag.pending.commit, self.doc.session):
                return
            self.doc.preview_slot()
        else:
            self.cancel()

    def cancel(self):
        drag, self.drag = self.drag, None
        if drag and drag.shown:
            self.doc.preview_slot()

    def change(self, original, **fields):
        self.cancel()
        self.store.pause()
        if self.current() != original:
            self.store.refused(tr("The attachment changed.", "附件已切换，请重新调整。", "アタッチメントが変わりました。"))
            return
        self.store.edit(lambda: original.change(**fields).commit(self.doc.session))

    def duplicate(self, original, name, image, original_size):
        self.cancel()
        self.store.pause()
        if self.current() != original:
            return False
        return self.store.edit(original.duplicate, self.doc.session, name, image=image, original_size=original_size,
                               **self.doc._when())
