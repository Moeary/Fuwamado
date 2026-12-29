"""Turn a clocked Spine stack into independent, editable keys on a new motion."""
from __future__ import annotations

import copy
import math
from array import array
from collections import defaultdict

from ..core import spine_motion
from ..core.motion_edit import timing
from ..core.samples import simplify
from ..core.spine_geometry import Attachment, active, skins
from ..spine import baking
from ..studio import spine_order
from ..studio.animation_editing import AnimationEditingError, _name
from ..studio.editor_session import BONE_FIELDS, clone_json, encode_bone_track
from ..studio.spine_sequence import Sequence
from . import slot_colors, spine_constraints, spine_mesh

LIMIT = 250_000


def _events(session, layers, end):
    """Use unrounded event positions, including repeated cycles and per-track speed."""
    events = []
    for layer in layers:
        # Spine suppresses events during reverse playback and stationary holds.
        if layer.muted or layer.reverse or not layer.speed:
            continue
        duration = session.duration(layer.name)
        for key in session.project._animation(layer.name).get("events", ()):
            position = key.get("time", 0.) - layer.offset
            first = max(0, math.ceil((-position - 1e-8) / duration)) if layer.loop else 0
            last = math.floor((end * layer.speed - position + 1e-8) / duration) if layer.loop else 0
            if len(events) + last - first + 1 > 10_000:
                raise AnimationEditingError("Too many repeated events in this mix.")
            for cycle in range(first, last + 1):
                t = (position + cycle * duration) / layer.speed
                if -1e-7 <= t <= end + 1e-7:
                    events.append(dict(key, time=min(max(0., t), end)))
    return events


def _attachments(motions):
    for motion in motions:
        for field in ("deform", "attachments"):
            for skin, slots in motion.get(field, {}).items():
                for slot, names in slots.items():
                    for name, timelines in names.items():
                        for key in (("deform",) if field == "deform" else timelines):
                            yield Attachment(skin, slot, name), key


def _changes(rows, t, values):
    if not rows or any(rows[-1].get(k) != v for k, v in values.items()):
        rows.append(dict(values, time=t))


def _constraint(ref, version, values):
    if ref.fields(version) == ("value",):
        if ref.property == "mass":
            return {"value": 1 / values["mass_inverse"]}
        return {"value": values[ref.property]}
    result = {field: values[spine_constraints.NATIVE.get(field, field)] for field in ref.fields(version)}
    if ref.kind == "ik":
        result.update(bendPositive=values["bend"] > 0, stretch=bool(values["stretch"]), compress=bool(values["compress"]))
    return result


def _channels(points, series, tolerance, *, angular=False):
    if not tolerance:
        return range(len(points))
    keep = {0, len(points) - 1}
    for axis in series:
        precision = tolerance * max(1e-5, max(axis) - min(axis))
        for i, _ in simplify(list(enumerate(axis)), precision):
            keep.add(i)
        if angular:
            # On 3.8 a rotation key pair follows the short arc.
            anchor = 0
            for i, value in enumerate(axis):
                if i in keep:
                    anchor = i
                elif abs(value - axis[anchor]) >= 125:
                    keep.add(i)
                    anchor = i
    return sorted(keep)


class Bake:
    """The primary animation is the template. Replace only channels touched by overlays."""

    def __init__(self, doc, source, fps, times, layers, events):
        self.source, self.fps, self.times = source, fps, times
        session = doc.session
        self.version, self.skin = session.project.version, doc.state.skin
        self.groups, motions = baking.targets(session, layers)
        self.values = {g: [array("d") for _ in BONE_FIELDS[g[1]]] for g in self.groups}
        if len(times) * sum(map(len, self.values.values())) > 6_000_000:
            raise AnimationEditingError("Choose a shorter motion or a lower sample rate.")
        self.events = _events(session, layers, times[-1]) if events else []
        self.native = False
        self.omitted = {k for m in motions for k in m if k not in ("bones", "events")}
        if any("inherit" in channels for m in motions for channels in m.get("bones", {}).values()):
            self.omitted.add("inherit")
        self.targets = {ref for ref in spine_constraints.all_tracks(session.document) if any(ref.raw(m) for m in motions)}
        self.table = skins(session.document)
        self.setup = [slot["name"] for slot in session.document.get("slots", ())]
        self.with_order = bool(set(spine_order.TRACKS) & self.omitted)
        self.channels = defaultdict(set)
        for m in motions:
            for slot, fields in m.get("slots", {}).items():
                self.channels[slot].update(fields)
        self.references = set(_attachments(motions))
        self.constraints = defaultdict(list)
        self.slots = defaultdict(list)
        self.meshes = defaultdict(list)
        self.order = []
        self.total = 0
        self.invalid = set()
        self.ids = {}
        self.special = {k for m in motions for k, v in m.get("physics", {}).items() if "reset" in v or not k}
        self._seen = set()

    def _key(self, slot, raw):
        if not raw:
            return None
        if (slot, raw) not in self.ids:
            # A runtime attachment name can differ from the skin placeholder.
            candidates = {}
            for key in {k for side in self.table.values() for k in side.get(slot, {})}:
                ref = active(self.table, self.skin, slot, key)
                if ref and (ref.data(self.table).get("name") or key) == raw:
                    candidates[key] = ref
            self.ids[slot, raw] = next(iter(candidates.values())) if len(candidates) == 1 else None
        return self.ids[slot, raw]

    def _sample_attachment(self, t, row, ref):
        source, binding = ref.sources(self.table)
        if (binding, "deform") in self.references:
            self._seen.add((binding, "deform"))
            base = source.data(self.table)
            values = row.deform
            vertices = base["vertices"]
            unweighted = (len(base.get("uvs", [])) or 2 * base.get("vertexCount", 0)) == len(vertices)
            if values and unweighted:
                if len(values) != len(vertices):
                    raise AnimationEditingError("Inconsistent Spine deformation length.")
                values = tuple(v - original for v, original in zip(values, vertices, strict=True))
            key = {"time": t}
            spine_mesh._pack(key, list(values))
            self.meshes[binding, "deform"].append(key)
            self.total += len(key.get("vertices", ()))
        if (ref, "sequence") in self.references:
            self._seen.add((ref, "sequence"))
            sequence = Sequence.read(ref.data(self.table), ref.name, self.version)
            index = row.sequence if 0 <= row.sequence < sequence.count else sequence.setup
            _changes(self.meshes[ref, "sequence"], t, {"mode": "hold", "index": index, "delay": 0.})

    def _extras(self, t, pose):
        native = {(c.kind, c.name): dict(c.values) for c in pose.constraints}
        for ref in self.targets:
            try:
                props = _constraint(ref, self.version, native[ref.kind, ref.name])
            except (KeyError, ZeroDivisionError):
                self.invalid.add(ref.kind + "/" + ref.name)
            else:
                self.constraints[ref].append(dict(props, time=t))
        if self.with_order:
            _changes(self.order, t, {"offsets": spine_order.encode_draw_order([s.name for s in pose.slots], self.setup)})
        for row in pose.slots:
            slot = row.name
            keys = self.channels.get(slot, set())
            ref = self._key(slot, row.attachment) if self.references or "attachment" in keys else None
            if self.references and ref:
                self._sample_attachment(t, row, ref)
            if "attachment" in keys:
                if row.attachment and not ref:
                    self.invalid.add(slot + "/attachment")
                else:
                    _changes(self.slots[slot, "attachment"], t, {"name": ref.name if ref else None})
            if keys & slot_colors.FIELDS.keys():
                channels = slot_colors.RGBA
                if row.dark is not None:
                    channels = (*channels, *slot_colors.DARK)
                self.slots[slot, "color"].append(dict(zip(channels, (*row.color, *(row.dark or ())), strict=True), time=t))
        self.total += len(self.constraints) + len(self.slots)
        if self.total > 2_000_000:
            raise AnimationEditingError("Too much deformation data. Lower the sample rate.")

    def collect(self, t, values, pose):
        for pair, parts in zip(self.groups, values, strict=True):
            for points, value in zip(self.values[pair], parts, strict=True):
                if not math.isfinite(value):
                    raise AnimationEditingError("A sampled bone transform is invalid.")
                if points and pair[1] in ("rotate", "shear"):
                    value += round((points[-1] - value) / 360) * 360
                points.append(value)
        if pose is not None:
            self._extras(t, pose)

    def finish(self, native):
        self.native = native
        if native:
            self.omitted -= {*spine_order.TRACKS, "deform", "attachments", *spine_constraints.KINDS, "slots"}
            if self.special:
                self.omitted.add("physics/reset")
            self.omitted.update(self.invalid)
            self.omitted.update(f"{ref.slot}/{ref.name}/{kind}" for ref, kind in self.references - self._seen)
        self.events.sort(key=lambda e: e["time"])
        return self

    @property
    def extras(self):
        return (sum(len(v) for v in (*self.slots.values(), *self.constraints.values(), *self.meshes.values()))
                + len(self.events) + len(self.order))

    def curves(self, tolerance):
        if not 0 <= tolerance <= .1:
            raise AnimationEditingError("Invalid simplification tolerance.")
        result, count = {}, self.extras
        for key, axes in self.values.items():
            fields = BONE_FIELDS[key[1]]
            indices = _channels(self.times, axes, tolerance, angular=key[1] in ("rotate", "shear"))
            count += len(indices)
            if count > LIMIT:
                raise AnimationEditingError("Too many baked keys. Lower the sample rate or increase the tolerance.")
            result[key] = [dict(zip(fields, (axis[i] for axis in axes), strict=True), time=self.times[i]) for i in indices]
        return result

    def motion(self, session, tracks):
        if tracks.keys() != self.values.keys():
            raise AnimationEditingError("Incomplete Spine mix.")
        motion = clone_json(session.project._animation(self.source))
        end = self.times[-1]
        for (bone, group), frames in tracks.items():
            channels = motion.setdefault("bones", {}).setdefault(bone, {})
            for name in (group + "x", group + "y"):
                channels.pop(name, None)
            channels[group] = encode_bone_track(frames, group, self.version, end)
        for (slot, field), rows in self.slots.items():
            if slot + "/" + field in self.invalid:
                continue
            channels = motion.setdefault("slots", {}).setdefault(slot, {})
            if field == "attachment":
                channels[field] = rows
            else:
                for key in slot_colors.FIELDS:
                    channels.pop(key, None)
                dual = "r2" in rows[0]
                kind = ("twoColor" if dual else "color") if self.version.startswith("3.") else ("rgba2" if dual else "rgba")
                channels[kind] = slot_colors.encode(kind, rows, self.version, end)
        for ref, rows in self.constraints.items():
            if len(rows) == len(self.times):
                ref.prepare(session, self.source, rows)(motion)
        if self.order:
            for key in spine_order.TRACKS:
                motion.pop(key, None)
            motion["drawOrder"] = self.order
        for (ref, kind), rows in self.meshes.items():
            spine_mesh._assign(motion, ref.path(self.version, kind), rows)
        if self.events:
            motion["events"] = sorted([*motion.get("events", []), *self.events], key=lambda key: key.get("time", 0))
        return copy.deepcopy(motion)

    def payload(self, session, tracks, name):
        name = _name(name)
        motion = self.motion(session, tracks)
        events = {e["name"] for e in motion.get("events", [])}
        return {"skeleton": {"spine": self.version, "fps": self.fps}, "animations": {name: motion},
                "events": {k: v for k, v in session.document.get("events", {}).items() if k in events},
                "fuwamado": {name: {"duration": self.times[-1], "fps": self.fps, "loop": timing(session, self.source).loop}}}

    def commit(self, session, name, tracks):
        result = self.motion(session, tracks)
        project = session.project
        spine_motion.validate(project, result, session.document.get("events", {}))

        def write():
            project.clone_animation(self.source, name)
            project.document["animations"][name] = result
            project.settings[name].update(fps=self.fps, duration=self.times[-1])
            project.modified.add(name)
        session._change(write)


async def sample(doc, source, *, fps, events=True, cancelled=lambda: False, progress=lambda part: None):
    if not 1 <= fps <= 120:
        raise AnimationEditingError("Choose a sample rate between 1 and 120 fps.")
    duration = doc.session.duration(source)
    count = math.ceil(round(duration * fps, 9))
    if not 1 <= count < 10_000:
        raise AnimationEditingError("Choose a shorter motion or a lower sample rate.")
    times = (*[i / fps for i in range(count)], duration)
    layers = doc.state.mixer
    if not any(not layer.muted for layer in layers):
        raise AnimationEditingError("Enable an overlay track first.")
    result = Bake(doc, source, fps, times, layers, events)
    native = await baking.read(doc, source, layers, result.groups, times, collect=result.collect, cancelled=cancelled, progress=progress)
    return result.finish(native)
