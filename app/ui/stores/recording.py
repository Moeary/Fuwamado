"""Capture one Live2D pose gesture or Spine bone drag against the editor clock."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from ...core.models import LIVE2D
from ...i18n import tr
from ...presentation import curves, playback
from ...presentation.performance import Lane, resample
from ...studio.live2d_pose import model_values
from .jobs import REFUSED
from .tasks import MOTION


@dataclass
class Take:
    store: object
    doc: object
    name: str
    revision: int
    start: float
    end: float
    fps: float
    live: bool
    bone: str
    initial: dict
    raw: list

    def valid(self):
        store = self.store
        return (store.doc is self.doc and store.state.animation == self.name and self.revision == store.state.revision
                and store.time == self.start and not store.state.busy and not store.state.playing)

    def sample(self, seconds, values):
        if self.raw and seconds <= self.raw[-1][0]:
            return
        data = {**self.initial, **values}
        if not self.live and self.raw and "rotation" in data:
            previous = self.raw[-1][1]["rotation"]
            data["rotation"] = previous + (data["rotation"] - previous + 180) % 360 - 180
        self.raw.append((seconds, data))

    def lanes(self):
        doc = self.doc
        if len(self.raw) < 2 or self.raw[-1][0] < self.start + .001:
            return []
        sampled = resample(self.raw, self.fps)
        if self.live:
            results = []
            motion = doc.session.project.motions[self.name]
            effects = [model_values(motion, t) for t, _ in sampled]
            for key, initial in self.initial.items():
                if all(abs(values[key] - initial) < 1e-6 for _, values in sampled):
                    continue
                track = doc.curve_track(key)
                frames = doc.frames(self.name, track)
                points = [{"time": t, "value": doc._authored_value(self.name, t, key, data[key], linked)}
                          for (t, data), linked in zip(sampled, effects, strict=True)]
                rest = doc.session._parameters_by_id[key]["default"]
                results.append(Lane(track, frames, points, {"value": rest}))
            return results
        channels = {}
        for t, data in sampled:
            for channel, values in doc.drag_channels(self.name, self.bone, data).items():
                channels.setdefault(channel, []).append({"time": t, **values})
        results = []
        for channel, points in channels.items():
            track = doc.curve_track((self.bone, channel))
            if any(abs(point[c] - points[0][c]) > 1e-6 for c in track.channels for point in points):
                results.append(Lane(track, doc.frames(self.name, track), points, dict.fromkeys(track.channels, 0.), spine=True))
        return results

    def inspect(self, updates, seconds):
        if not self.valid():
            return
        doc = self.doc
        values = {track.key: {c: curves.value_at(keys, c, seconds) for c in track.channels}
                  for track, keys in updates}
        self.store._show_time(seconds)
        doc.show(self.name, seconds, playing=False)
        if self.live:
            raw = {k: v["value"] for k, v in values.items()}
            pose = doc.session.pose_at(self.name, seconds, parameter_preview=raw)
            pose.update({k: v for k, v in doc.active_values().items() if k not in raw})
            doc.player.set_pose(pose)
        else:
            setup, pose = doc.session.bone(self.bone), {}
            for (_, channel), row in values.items():
                if channel == "rotate":
                    pose["rotation"] = setup.get("rotation", 0.) + row["angle"]
                else:
                    for key, value in row.items():
                        axis = channel[-1] if key == "value" else key
                        pose[axis] = setup.get(axis, 0.) + value
            doc._preview_bone = self.bone
            doc.player.pose_bone(self.bone, pose)

    def restore(self):
        if self.valid():
            self.store.show_pose()

    def apply(self, updates):
        if not self.valid() or not updates:
            raise ValueError("The motion changed while the recording was open.")
        doc = self.doc
        if self.live:
            tracks = {track.key: keys for track, keys in updates}
            doc.session.set_parameter_tracks(self.name, tracks, held_before=doc._held_before(tracks))
            for key in tracks:
                doc._manual.pop(key, None)
                doc._preview_values.pop(key, None)
        else:
            doc.set_tracks(self.name, updates)
        doc.focus_track(updates[0][0])
        self.store.state.key = None
        self.store.changed()


class Recorder:
    def __init__(self, store):
        self.store = store
        self.take: Take | None = None
        self.now = self._started = self._speed = 0.
        self._task = None

    def toggle(self):
        store, state = self.store, self.store.state
        if state.recording:
            store.drag_cancel()
            self.stop()
            return
        if not state.animation or not store.duration or state.busy:
            store.refused(tr("Choose a motion first.", "请先选择动作。", "モーションを選択してください。"))
            return
        store.pause()
        store.set_task(MOTION)
        low, high = playback.clip(state.play_range, store.duration)
        if store.time < low or store.time >= high - .001:
            store.locate(low)
        if state.kind == LIVE2D:
            store.doc.set_tool("pose")
        elif not store.doc.state.bones or store.doc.state.mesh:
            store.doc.set_tool(store.doc.state.tool)
        state.recording = "armed"

    def begin(self):
        store, state = self.store, self.store.state
        if state.recording != "armed" or state.busy:
            return
        doc = store.doc
        bone = ""
        live = state.kind == LIVE2D
        if live:
            drag = doc.posing.drag
            if not drag:
                return
            initial = {d.name: d.initial for d in drag.drivers}
        else:
            if not doc._drag:
                return
            source = doc._drag["bone"]
            bone = source.name
            initial = {"x": source.x, "y": source.y} if doc._drag["moving"] else {"rotation": source.rotation}
        _, end = playback.clip(state.play_range, store.duration)
        self.take = Take(store, doc, state.animation, state.revision, store.time, end,
                         min(120., max(1., store.frame_rate)), live, bone, initial, [])
        self._speed, self._started, self.now = state.speed, time.perf_counter(), store.time
        self.take.sample(store.time, {})
        state.recording = "capturing"
        self._task = asyncio.create_task(self._tick(self.take))

    def values(self):
        if not self.take:
            return None
        doc = self.take.doc
        if self.take.live:
            return doc.posing.drag.values if doc.posing.drag else None
        return (doc._drag["values"] or {}) if doc._drag else None

    def update(self):
        take = self.take
        values = self.values()
        if not take or values is None or not take.valid():
            self.store.drag_cancel()
            return
        self.now = min(take.end, take.start + (time.perf_counter() - self._started) * self._speed)
        take.sample(self.now, values)

    async def _tick(self, take):
        try:
            while self.take is take:
                await asyncio.sleep(1 / 30)
                self.update()
                if self.take is not take:
                    break
                self.store._show_time(self.now, follow=False)
                take.doc.show(take.name, self.now, playing=True)
                if self.now >= take.end:
                    self.store.drag_end(automatic=True)
                    break
        except REFUSED as exc:
            self.store.drag_cancel()
            self.store.refused(str(exc))

    def stop(self):
        self.store.state.recording = ""
        self.take = None
        task, self._task = self._task, None
        if task and task is not asyncio.current_task():
            task.cancel()

    def finish(self):
        from ..components.recording_dialog import review
        self.update()
        take = self.take
        self.stop()
        if not take:
            return
        take.doc.drag_cancel()
        self.store.show_pose()
        try:
            lanes = take.lanes()
            if lanes:
                review(self.store.shell, take, lanes)
        except REFUSED as exc:
            self.store.refused(str(exc))
