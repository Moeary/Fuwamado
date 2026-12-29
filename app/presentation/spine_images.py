"""Author animations on an existing or consecutive, numbered set of atlas regions."""
from __future__ import annotations

from dataclasses import dataclass

from ..core.spine_geometry import Attachment, skins
from ..studio.animation_editing import AnimationEditingError, _number
from ..studio.editor_session import clone_json
from ..studio.spine_sequence import Sequence, frames, setup_key
from .spine_mesh import EPSILON, Change, timeline


@dataclass(frozen=True)
class Binding:
    ref: Attachment
    spec: Sequence
    existing: bool

    @classmethod
    def find(cls, session, ref):
        version = session.project.version
        if not ref or not version.startswith(("4.1.", "4.2.", "4.3.")):
            return None
        row = ref.data(skins(session.document))
        if row.get("type", "region") not in ("region", "mesh", "linkedmesh"):
            return None
        if "sequence" in row:
            return cls(ref, Sequence.read(row, ref.name, version), True)
        path = row.get("path") or row.get("name") or ref.name
        if not isinstance(path, str) or not path or not path[-1].isdigit():
            return None
        spec = Sequence.detect(path, {r["name"] for r in session.atlas_regions()})
        return cls(ref, spec, False) if spec else None

    def keys(self, session, name):
        return frames(timeline(session, name, self.ref, "sequence"), self.spec.count)

    def change(self, session, name, seconds, index, *, mode="hold", delay=0., remove=False):
        version = session.project.version
        if not name:
            if remove or type(index) is not int or not 0 <= index < self.spec.count:
                raise AnimationEditingError("Choose a valid sequence setup frame.")
            return Edit(self, version, index)
        if not 0 <= _number(seconds, "time") <= session.duration(name):
            raise AnimationEditingError("Sequence key is outside the motion.")
        original = self.keys(session, name)
        old = next((k for k in original if abs(k["time"] - seconds) <= EPSILON), None)
        keys = [k for k in original if k is not old]
        if remove:
            if not old:
                raise AnimationEditingError("No sequence key at this time.")
        else:
            keys.append(dict(old or {}, time=old["time"] if old else seconds, index=index, mode=mode, delay=delay))
            keys = frames(sorted(keys, key=lambda k: k["time"]), self.spec.count)
        return Edit(self, version, self.spec.setup, Change(self.ref, name, version, keys, "sequence"))


@dataclass(frozen=True)
class Edit:
    binding: Binding
    version: str
    setup: int
    timeline: Change | None = None

    def _apply(self, document):
        row = self.binding.ref.data(skins(document))
        if not self.binding.existing:
            seq = self.binding.spec
            row.update(path=seq.prefix, sequence={"count": seq.count, "start": seq.start, "digits": seq.digits})
        row["sequence"][setup_key(self.version)] = self.setup
        if self.timeline:
            self.timeline.apply(document)

    def preview(self, session):
        draft = clone_json(session.document)
        self._apply(draft)
        return draft

    def commit(self, session):
        def apply():
            self._apply(session.document)
            if self.timeline:
                session.project.modified.add(self.timeline.animation)
        session._change(apply)
