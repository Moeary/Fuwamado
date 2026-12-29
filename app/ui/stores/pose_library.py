"""Base-pose capture, offscreen previews and transactional key insertion."""
from __future__ import annotations

from dataclasses import dataclass

from ...core.animation_render import ExportOptions
from ...core.models import LIVE2D
from ...core.pose_library import Book, Pose, location
from ...i18n import tr
from ...paths import app_data_dir
from ...presentation import pose_apply
from ...studio.live2d_pose import model_values


@dataclass(frozen=True)
class Tween:
    start: float
    end: float
    easing: str
    changes: tuple
    conflicts: int

    def updates(self):
        return [(track, pose_apply.insert(keys, self.start, self.end, a, b, self.easing)) for track, keys, a, b in self.changes]


class Trial:
    def __init__(self, store, *, setup=False):
        self.setup = setup
        self.store, self.doc, self.player = store, store.doc, store.player
        self.session = self.doc.session
        self.kind = store.state.kind
        self.live = self.kind == LIVE2D
        self.time, self.motion, self.revision = store.time, store.state.animation, store.state.revision
        self.file = location(app_data_dir(), self.kind, store.state.path)
        self.db = getattr(getattr(store.shell, "library", None), "library", None)
        self.model = (self.db.model_id(store.state.path) if self.db else None) or store.state.path
        self.saved = self._read()
        if self.saved.kind != self.kind:
            raise ValueError("Incompatible pose library.")
        self.book, self.history, self.redo = self.saved, [], []
        self.closed = False
        self.cache = {}
        if self.live:
            values = self.doc.pose(self.motion, self.time)
            self.base = Pose("", tuple((k, (values[k],)) for k in self.doc.limits))
            self.active = set(self.doc.keyed(self.motion) if self.motion else ()) | self.doc.active_values().keys()
            self.picked = self.doc.state.parameter
            self.limits = self.doc.limits
            self.defaults = {p["id"]: (p["default"],) for p in self.session.parameters}
        else:
            self.base = pose_apply.spine_pose(self.session, self.motion, self.time)
            self.active = {name for name, _ in self.doc.tracks(self.motion)} if self.motion else set()
            self.picked = self.doc.selected_bone()
            self.limits = None
            self.defaults = {k: pose_apply.REST for k, _ in self.base.rows}
        self.keys = set(self.defaults)
        self.neutral = Pose("", tuple(self.defaults.items()))

    def valid(self):
        return (not self.closed and self.store.doc is self.doc and self.store.player is self.player
                and self.store.time == self.time and self.store.state.animation == self.motion
                and self.store.state.revision == self.revision and not self.store.state.busy)

    def update(self, book):
        self.history = [*self.history[-39:], self.book]
        self.redo.clear()
        self.book = book

    def undo(self, forward=False):
        source, target = (self.redo, self.history) if forward else (self.history, self.redo)
        if source:
            target.append(self.book)
            self.book = source.pop()

    def _read(self):
        if self.setup:
            return Book(self.kind)
        if self.db is not None and (data := self.db.record(self.model, "poses")) is not None:
            return Book.read(data)
        if not self.file.exists():
            return Book(self.kind)
        book = Book.load(self.file)
        if self.db is not None:
            self.db.put_record(self.model, "poses", book.data())
        return book

    def save(self):
        if self.book != self.saved:
            # A second workbench may have edited this model while the dialog was open.
            current = self._read()
            if current != self.saved:
                raise ValueError(tr("Pose library changed in another window. Export your copy before reopening.",
                                    "其他窗口已修改姿态库。请先导出本次副本，再重新打开。", "別のウィンドウで変更されました。コピーを保存し、開き直してください。"))
            if self.db is not None:
                self.db.put_record(self.model, "poses", self.book.data())
            else:
                library = getattr(self.store.shell, "library", None)
                if library and library.state.problem:
                    raise OSError(library.state.problem)
                self.file.parent.mkdir(parents=True, exist_ok=True)
                self.book.save(self.file)
            self.saved = self.book

    def blend(self, target, amount, selected, source=None):
        base = self.base
        if source:
            base = Pose("", tuple({**dict(base.rows), **dict(source.rows)}.items()))
        return pose_apply.mix(self.kind, base, target.subset(selected), amount, limits=self.limits)

    def _frames(self, key):
        if key not in self.cache:
            track = self.doc.curve_track(key)
            self.cache[key] = track, self.doc.frames(self.motion, track)
        return self.cache[key]

    def plan(self, goal, duration, easing, source=None):
        if not self.motion:
            raise ValueError(tr("Choose a motion first.", "请先选择动作。", "モーションを選択してください。"))
        end = self.time + duration
        if not self.time <= end <= self.store.duration + 1e-7:
            raise ValueError(tr("The transition exceeds this motion.", "过渡超出动作时长。", "モーションの長さを超えます。"))
        end = min(end, self.store.duration)
        base = dict(self.base.rows)
        if source and duration:
            base.update(dict(source.rows))
        changes = []
        if self.live:
            motion = self.session.project.motions[self.motion]
            left, right = model_values(motion, self.time), model_values(motion, end)
            for key, (value,) in goal.rows:
                b = self.doc._authored_value(self.motion, end, key, value, right)
                a = self.doc._authored_value(self.motion, self.time, key, base[key][0], left) if duration else b
                changes.append((*self._frames(key), {"value": a}, {"value": b}))
        else:
            bones = self.session.project._animation(self.motion).get("bones", {})
            for key, row in goal.rows:
                for channel, (a, b) in pose_apply.channels(bones.get(key, {}), base[key], row):
                    changes.append((*self._frames((key, channel)), a, b))
        conflicts = sum(pose_apply.collisions(keys, self.time, end, a) for _, keys, a, _ in changes)
        return Tween(self.time, end, easing, tuple(changes), conflicts)

    def apply(self, plan, overwrite):
        if not self.valid() or not plan.changes or (plan.conflicts and not overwrite):
            return False
        doc = self.doc

        def write():
            updates = plan.updates()
            if self.live:
                tracks = {track.key: keys for track, keys in updates}
                held = doc._held_before(tracks)
                self.session.set_parameter_tracks(self.motion, tracks, held_before=held if held.manual or held.preview else None)
                for key in tracks:
                    doc._manual.pop(key, None)
                    doc._preview_values.pop(key, None)
            else:
                doc.set_tracks(self.motion, updates)
        before = self.store._location(include_look=self.live) if plan.end != self.time else None
        if not self.store.edit(write):
            return False
        if before:
            # Move to the new key without releasing unrelated manual or borrowed values.
            self.store.time = plan.end
            self.store.state.key = None
            self.store.show_track()
            self.store.show_pose()
            self.store._remember_motion(before)
        return True

    async def preview(self, goal, *, scrub=None):
        w, h = (getattr(self.player, "render_size", None) or getattr(self.player, "_size", None)
                or (self.player.width or 400, self.player.height or 560))
        scale = min(1., 768 / max(w, h))
        extras, values = ({"motion_name": ""} if self.setup else {}), ()
        if self.live:
            rows = {**(self.defaults if self.setup else dict(self.base.rows)), **dict(goal.rows)}
            values = tuple((k, v[0]) for k, v in rows.items())
        else:
            setup = {row["name"]: row for row in self.session.document["bones"]}
            extras["pose_bones"] = {k: pose_apply.bone_values(setup[k], v) for k, v in goal.rows}
        options = ExportOptions("pose", max(16, round(w * scale)), max(16, round(h * scale)),
                                start=self.time, end=self.time + .001, pose_values=values)
        return await self.doc.export_animation(None, options, keep_view=True, progress=lambda _: None,
                                               cancelled=lambda: not self.valid(), scrub=scrub, **extras)
