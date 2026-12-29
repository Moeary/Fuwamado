"""Pose rectangular artwork in bone-local space without resampling any atlas page."""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..core.spine_geometry import Attachment, skins
from ..core.spine_geometry import Matrix as Matrix
from ..studio.animation_editing import AnimationEditingError, _number
from ..studio.editor_session import clone_json

DEFAULTS = {"x": 0., "y": 0., "rotation": 0., "scaleX": 1., "scaleY": 1., "width": 0., "height": 0.}


def region(document, ref):
    row = ref.data(skins(document))
    if row.get("type", "region") != "region":
        raise AnimationEditingError("Only a region can be placed.")
    return row


@dataclass(frozen=True)
class Placement:
    ref: Attachment
    fields: dict

    @classmethod
    def read(cls, document, ref):
        row = region(document, ref)
        return cls(ref, {key: _number(row.get(key, default), key) for key, default in DEFAULTS.items()})

    def change(self, **fields):
        values = {}
        for key, value in fields.items():
            value = _number(value, key)
            limit = 1e3 if key.startswith("scale") else 1e6
            if key not in DEFAULTS or abs(value) > limit or (key in ("width", "height") and value <= 0):
                raise AnimationEditingError(f"Invalid artwork {key}.")
            values[key] = round(value, 6)
        return Placement(self.ref, {**self.fields, **values})

    def local(self, matrix, world):
        x, y = matrix.local(world)
        return x - self.fields["x"], y - self.fields["y"]

    def contains(self, point):
        radians = math.radians(self.fields["rotation"])
        a, b = math.cos(radians), math.sin(radians)
        x, y = point
        return (abs(x * a + y * b) <= abs(self.fields["width"] * self.fields["scaleX"] * .5) and
                abs(y * a - x * b) <= abs(self.fields["height"] * self.fields["scaleY"] * .5))

    def gesture(self, mode, start, end):
        """Use a fixed inverse throughout one drag, even if reloading changes setup bounds."""
        if mode == "move":
            return self.change(x=self.fields["x"] + end[0] - start[0], y=self.fields["y"] + end[1] - start[1])
        r = math.hypot(*start)
        if r < 1e-6 or math.hypot(*end) < 1e-6:
            return self
        if mode == "rotate":
            delta = math.atan2(start[0] * end[1] - start[1] * end[0], start[0] * end[0] + start[1] * end[1])
            return self.change(rotation=self.fields["rotation"] + math.degrees(delta))
        if mode != "scale":
            raise AnimationEditingError("Invalid artwork tool.")
        k = min(50., max(.02, math.hypot(*end) / r))
        return self.change(scaleX=self.fields["scaleX"] * k, scaleY=self.fields["scaleY"] * k)

    def _apply(self, document):
        row = region(document, self.ref)
        for key, value in self.fields.items():
            if row.get(key, DEFAULTS[key]) != value:
                row[key] = value

    def preview(self, session):
        result = clone_json(session.document)
        self._apply(result)
        return result

    def commit(self, session):
        session._change(lambda: self._apply(session.document))

    def duplicate(self, session, name, *, image="", original_size=False, **where):
        """Create a separate variant and switch to it as one setup or keyed change."""
        ref = self.ref
        name = name.strip()
        if not name or len(name) > 255 or any(ord(ch) < 32 for ch in name) or name in session.attachments(ref.slot):
            raise AnimationEditingError("Choose a new attachment name.")
        row = clone_json(region(session.document, ref))
        # A renamed atlas reference still points at the same image. For an existing
        # sequence retain its prefix and setup index unless replacing it by a still.
        row.setdefault("path", row.get("name", ref.name))
        row.pop("name", None)
        if image:
            match = next((r for r in session.atlas_regions() if r["name"] == image), None)
            if not match:
                raise AnimationEditingError("Choose an image from this atlas.")
            row["path"] = image
            row.pop("sequence", None)
            if original_size:
                row["width"], row["height"] = match["size"]
        result = Attachment(ref.skin, ref.slot, name)

        def operation():
            skins(session.document)[ref.skin][ref.slot][name] = row
            session.assign_attachment(ref.slot, name, **where)
        session._change(operation)
        return result
