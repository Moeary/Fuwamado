"""A Spine model in the editor: bones, slots and the atlas.

``SpineEditorSession`` holds the edited copy.  The player reads a private
render copy that is written again after every change; a bone being dragged is
only held by the player until it is let go.
"""
from __future__ import annotations

import io
import json
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import flet as ft
from PIL import Image

from ...bootstrap import temp_dir
from ...core import animation_render, spine_mix
from ...i18n import tr
from ...presentation import curves, skeleton, spine_constraints
from ...presentation.playback import SPEEDS, SpinePlayback, look_choice, restore_range
from ...presentation.sheet import Cycle, Sheet, rectangle
from ...presentation.spine_constraints import Binding
from ...presentation.spine_images import Binding as SequenceBinding
from ...spine import EditorSpine
from ...studio.editor_session import BONE_FIELDS, SPINE_EDITOR_MANIFEST, SpineEditorSession
from ...studio.spine_converter import convert_spine
from ...studio.spine_pose import SpineBone, parent_of, pick_bone, rotate_bone, translate_bone
from ...studio.spine_preview import load_spine_asset, spine_version_family
from ...studio.spine_sequence import frame_at
from ..components.curve_editor import Track
from ..components.kept import Kept
from .jobs import REFUSED
from .mesh import MeshTool
from .placement import PlaceTool
from .tasks import MOTION, TASKS, TEXTURES

BONE, SLOT, REGION = skeleton.BONE, skeleton.SLOT, "region"
ROTATE, TRANSLATE = "rotate", "translate"
SETUP = "fuwamado:setup"  # an empty animation of the render copy: it shows the setup pose
SETUP_FIELDS = ("x", "y", "rotation", "scaleX", "scaleY", "shearX", "shearY", "length")
EDITABLE, CONVERTIBLE = ("3.8", "4.0", "4.1", "4.2", "4.3"), ("3.5", "3.6", "3.7")
CONVERTED_TO = "3.8.75"
SAME_SPOT = 6  # pixels; another click there takes the slot below


def channel_label(channel: str) -> str:
    return {"rotate": tr("Rotate", "旋转", "回転"), "translate": tr("Move", "位移", "移動"), "scale": tr("Scale", "缩放", "拡大縮小"),
            "shear": tr("Shear", "斜切", "せん断")}.get(channel, channel)


class _Nothing(Kept, ft.Container):
    pass


@ft.observable
@dataclass
class SpineState:
    kind: str = BONE  # what is selected: BONE, SLOT or REGION
    name: str = ""  # of a region: its atlas and ID as JSON
    channel: str = ROTATE
    constraint: Binding | None = None
    inspected: float = 0.
    search: str = ""
    atlas_search: str = ""
    page: int = 0  # of the atlas
    closed: tuple[str, ...] = ()  # bones whose children the tree hides
    hidden: tuple[str, ...] = ()  # slots taken out of the picture only
    skin: str | tuple[str, ...] = ""
    mixer: tuple[spine_mix.Overlay, ...] = ()
    mirrored: bool = False
    mesh: bool = False
    placement: str = ""
    multi: bool = False
    radius: int = 0
    vertices: tuple[int, ...] = ()
    bones: bool = False  # draw the skeleton and grab bones
    tool: str = ROTATE
    shown: str = skeleton.ALL
    names: bool = False
    converted: str = ""  # the version this was converted from
    reveal: int = 0  # raised to scroll the list to the selection
    view: int = 0  # raised when only this document's own view changes


class SpineDocument:
    interpolations = (curves.LINEAR, curves.STEPPED, curves.BEZIER)

    def __init__(self, store, path: Path):
        self.store = store
        self.state = SpineState()
        self.mesh = MeshTool(self)
        self.art = PlaceTool(self)
        self.preview_paused = True
        self.session = self._open(Path(path))
        self.player: EditorSpine | None = None
        self.overlay = _Nothing(width=0, height=0)  # the renderer draws everything itself
        self._written = -1  # the session's revision in the render copy
        self._animation = ""  # what the player shows
        self._mixed = False
        # Hiding slots belongs to the same history as the edits, though the session does not know of it.
        self._steps: list[tuple] = []
        self._undone: list[tuple] = []
        self._top = None
        self._drag: dict | None = None
        self._preview_bone = ""
        self._preview_constraint = None
        self._clicks, self._sheet_clicks = Cycle(SAME_SPOT), Cycle(0.01)
        self._page_files: dict[Path, bytes] = {}
        self.constraints = spine_constraints.all_tracks(self.session.document)
        self.state.name = self.session.document["bones"][0]["name"]
        self.src, _changed = self.session.write_preview({SETUP: {}})
        self._written = self.session._revision
        atlases = load_spine_asset(self.src).atlas_paths
        self.atlas = atlases[0] if len(atlases) == 1 else None

    def _open(self, path: Path) -> SpineEditorSession:
        asset = load_spine_asset(path)
        family = spine_version_family(asset.spine_version)
        if family in EDITABLE:
            return SpineEditorSession.open(path)
        if family not in CONVERTIBLE:
            raise ValueError(tr(f"Spine {family or '?'} models can only be previewed. The editor takes 3.5 to 4.3.",
                                f"Spine {family or '?'} 模型目前只能预览，编辑器支持 3.5～4.3。",
                                f"Spine {family or '?'} はプレビューのみです。編集できるのは 3.5～4.3 です。"))
        temp_dir().mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="spine-", dir=temp_dir()) as folder:
            session = SpineEditorSession.open(convert_spine(path, folder, CONVERTED_TO).skeleton_path)
        self.state.converted = family
        return session

    # ── what the editor store asks ───────────────────────────────────────────

    @property
    def dirty(self) -> bool:
        return self.session.dirty

    @property
    def can_undo(self) -> bool:
        return self.session.can_undo or any(s[0] == "hidden" for s in self._steps)

    @property
    def can_redo(self) -> bool:
        return bool(self._undone)

    def mark_unsaved(self) -> None:
        self.session._saved = b"recovered-unsaved"

    def signature(self):
        return self.session._signature()

    def close(self) -> None:
        self.session.close()

    def undo(self) -> None:
        step = self._steps.pop() if self._steps else ("edit",)  # an older step than this list knows
        while step[0] != "hidden" and not self.session.can_undo and self._steps:  # the session forgot its oldest steps
            step = self._steps.pop()
        if step[0] == "hidden":
            self.state.hidden = step[1]
        else:
            self.session.undo()
            if step[0] == "rig":
                self._rig_restore(step[1])
            self._top = self._newest()
        self._undone.append(step)
        self._show_hidden()

    def redo(self) -> None:
        step = self._undone.pop()
        if step[0] == "hidden":
            self.state.hidden = step[2]
        else:
            self.session.redo()
            if step[0] == "rig":
                self._rig_restore(step[2])
            self._top = self._newest()
        self._steps.append(step)
        self._show_hidden()

    def _rig_context(self):
        s = self.state
        return s.kind, s.name, s.constraint, s.hidden, s.closed, s.search

    def _rig_restore(self, saved):
        self.mesh.close()
        self.art.close()
        s = self.state
        s.kind, s.name, s.constraint, s.hidden, s.closed, s.search = saved
        s.reveal += 1
        self.store.state.key = None

    def apply_rig(self, rig):
        """Commit a proposal with its selection and hidden-slot mapping as one history step."""
        before = self._rig_context()
        rig.commit(self.session)
        self._top = self._newest()
        kind, name = rig.focus
        constraint = None
        if kind == "ik":
            constraint = Binding("ik", name)
            kind, name = BONE, constraint.setup(self.session)["bones"][-1]
        hidden = tuple(rig.slot_names[s] for s in self.state.hidden if s in rig.slot_names)
        closed = tuple(rig.bone_names[b] for b in self.state.closed if b in rig.bone_names)
        self._rig_restore((kind, name, constraint, hidden, closed, ""))
        self.reveal(self.selected_bone())
        self._step(("rig", before, self._rig_context()))

    def preview_rig(self, rig=None):
        self._load(draft=rig.document if rig else None)
        if self.player is not None:
            if rig:
                self.player.hide_slots(tuple(rig.slot_names[s] for s in self.state.hidden if s in rig.slot_names))
                kind, name = rig.focus
                self.player.outline_slots([name] if kind == SLOT else [])
                self.player.draw_skeleton({
                    "shown": skeleton.bone_kinds(rig.document), "selected": name if kind == BONE else "",
                    "links": skeleton.ik_links(rig.document), "names": self.state.names,
                } if kind in (BONE, "ik") else None)
            else:
                self._show_hidden()
        self.store.show_pose()

    def _newest(self):
        return self.session._undo[-1] if self.session._undo else None

    def _step(self, step: tuple) -> None:
        self._steps = [*self._steps[-199:], step]
        self._undone.clear()

    def preview_state(self) -> SpinePlayback:
        store = self.store
        return SpinePlayback(store.time, store.state.speed, self.preview_paused and not store.state.playing,
                             self.state.mirrored, store.state.play_range, store.state.looping, not store.state.animation, self.state.mixer)

    def adopt_preview(self, spine: SpinePlayback) -> None:
        self.preview_paused = spine.paused
        self.set_mirrored(spine.mirrored)
        self.set_mixer(spine.mixer)

    def timeline_state(self) -> dict:
        state = self.store.state
        ref = self.state.constraint
        return {"constraint": [ref.kind, ref.name, ref.property] if ref else None,
                "motion": state.animation, "time": self.store.time, "speed": state.speed, "loop": state.looping,
                "range": list(state.play_range) if state.play_range else None, "selected": state.key is not None,
                "kind": self.state.kind, "name": self.state.name, "channel": self.state.channel, "skin": self.state.skin,
                "mixer": spine_mix.data(self.state.mixer)}

    def restore_timeline(self) -> bool:
        """Attach a remembered cursor only to the original animation and track."""
        saved = self.session.editor_timeline
        if not saved or not isinstance(saved.get("motion"), str) or saved["motion"] not in self.animations():
            return False
        store = self.store
        store.state.animation = saved["motion"]
        speed = saved.get("speed")
        if type(speed) in (float, int) and speed in SPEEDS:
            store.state.speed = float(speed)
        store.state.looping = saved.get("loop") is not False
        store.state.play_range = restore_range(saved.get("range"), store.duration)
        self.state.skin = look_choice(saved.get("skin"), self.session.skin_names)
        self.state.mixer = spine_mix.restore(saved.get("mixer"), self.animations(), self.session.project.version)
        kind, name = saved.get("kind"), saved.get("name")
        if kind in (BONE, SLOT) and any(item["name"] == name for item in self.session.document.get(kind + "s", ())):
            self.state.kind, self.state.name = kind, name
        else:
            self.animation_selected(store.state.animation)
        if saved.get("channel") in self.channels:
            self.state.channel = saved["channel"]
        self.state.constraint = next((ref for ref in self.constraints
                                      if [ref.kind, ref.name, ref.property] == saved.get("constraint")), None)
        seconds = saved.get("time")
        if type(seconds) in (float, int) and 0 <= seconds <= store.duration:
            store.time = float(seconds)
            if saved.get("selected") is True and self.state.kind == kind and self.state.name == name and self.state.channel == saved.get("channel"):
                store.state.key = curves.index_at(store.frames(), store.time)
        return True

    def save_copy(self, target: Path, *, editor_timeline: dict | None = None) -> str:
        return self.session.save_copy(target, editor_timeline=editor_timeline)["model_path"]

    def export_model(self, target: Path) -> Path:
        """A plain model without the editor's data; what is unsaved stays so."""
        session = self.session
        before = session._saved, session.last_saved_path
        try:
            model = Path(session.save_copy(target)["model_path"])
        finally:
            session._saved, session.last_saved_path = before
        (target / SPINE_EDITOR_MANIFEST).unlink(missing_ok=True)
        return model

    def unsaved_look(self) -> tuple:
        """What the file cannot hold: the slots taken out of the picture. For ``dress``."""
        return tuple(sorted(self.state.hidden))

    @staticmethod
    def dress(player: EditorSpine, look: tuple) -> None:
        player.hide_slots(look)

    def shortcut(self, action: str) -> None:
        """Single keys that mean something only for Spine, or something else than for Live2D."""
        state = self.state
        known = {
            "hide": self.toggle_hidden, "isolate": self.solo, "show_all": self.show_all,
            "tool_move": lambda: self.set_tool(TRANSLATE), "tool_pick": lambda: self.set_tool(ROTATE), "tool_box": self.toggle_bones,
            **{f"tab_{n}": partial(self.store.set_task, task) for n, task in enumerate(TASKS, 1)},
            "key_slot": self.key_slot, "clear_slot_key": self.clear_slot_key, "raise_slot": lambda: self.move_slot(1), "lower_slot": lambda: self.move_slot(-1),
        }
        if action in known and not ("_slot" in action and state.kind != SLOT):
            known[action]()

    def animations(self) -> dict[str, str]:
        """The setup pose is the entry without a name."""
        return {"": tr("Setup pose", "初始姿态", "セットアップポーズ"), **{n: n for n in self.session.animation_names}}

    def named(self, name: str) -> str:
        return name

    def duration(self, name: str) -> float:
        return self.session.duration(name) if name in self.session.animation_names else 0.0

    def set_duration(self, seconds: float) -> None:
        if name := self.store.state.animation:
            self.store.edit(self.session.set_duration, name, seconds)

    def create_animation(self, name: str, duration: float) -> None:
        self.session.create_animation(name, duration)

    def clone_animation(self, source: str, name: str) -> None:
        self.session.clone_animation(source, name)

    def delete_animation(self, name: str) -> None:
        self.session.delete_animation(name)

    def tracks(self, name: str) -> list[tuple[str, str]]:
        """(bone, channel) of everything an animation moves."""
        bones = self.session.document.get("animations", {}).get(name, {}).get("bones", {})
        return [(bone, channel) for bone, channels in bones.items() for channel in channels if channel in BONE_FIELDS]

    def animation_selected(self, name: str) -> None:
        if self.state.constraint or self.state.mesh or self.state.placement:
            return
        tracks = self.tracks(name)
        if tracks and not (self.state.kind == BONE and any(b == self.state.name for b, _c in tracks)):
            self.select_track(*tracks[0])

    @property
    def channels(self) -> tuple[str, ...]:
        return skeleton.CHANNELS + (skeleton.SINGLE_CHANNELS if self.session.project.version.startswith("4.") else ())

    def track(self, _name: str) -> Track | None:
        state = self.state
        if state.mesh or state.placement:
            return None
        if state.constraint:
            return self.curve_track(state.constraint)
        bone = self.selected_bone()
        if not bone or state.kind == REGION:
            return None
        return self.curve_track((bone, state.channel))

    def curve_tracks(self, name: str) -> tuple[Track, ...]:
        motion = self.session.project._animation(name)
        keys = [*self.tracks(name), *(ref for ref in self.constraints if ref.raw(motion))]
        return tuple(self.curve_track(key) for key in keys)

    def curve_track(self, key: tuple[str, str] | Binding) -> Track:
        if isinstance(key, Binding):
            fields = key.fields(self.session.project.version)
            label = "  ·  ".join(filter(None, (key.kind.upper(), key.name, key.property)))
            defaults = key.setup_values(self.session)
            return Track(key, label, fields, defaults=tuple(defaults[k] for k in fields))
        bone, channel = key
        return Track(key, f"{bone}  ·  {channel_label(channel)}", tuple(BONE_FIELDS[channel]))

    def focus_track(self, track: Track) -> None:
        if isinstance(track.key, Binding):
            self.select_constraint(track.key)
        else:
            self.select_track(*track.key)

    def set_tracks(self, name: str, updates) -> None:
        encoded, additional = {}, []
        for track, frames in updates:
            if self.session.project.version.startswith("3.8."):
                frames = skeleton.shared_curves(frames, self.frames(name, track))
            complete = [_complete(f, track.channels) for f in frames]
            if isinstance(track.key, Binding):
                additional.append(track.key.prepare(self.session, name, complete))
            else:
                encoded[track.key] = complete
        self.session.set_bone_tracks(name, encoded, additional=additional)

    def frames(self, name: str, track: Track) -> list[dict]:
        if isinstance(track.key, Binding):
            frames = track.key.frames(self.session, name)
        else:
            frames = self.session.get_bone_track(name, *track.key)["keyframes"]
        if self.session.project.version.startswith("3.8."):
            for frame in frames:
                frame["bezier_shared"] = True
        return frames

    def set_frames(self, name: str, track: Track, frames: list[dict]) -> None:
        self.set_tracks(name, [(track, frames)])

    def values(self, name: str, track: Track, seconds: float) -> dict[str, float]:
        if isinstance(track.key, Binding):
            return track.key.values(self.session, name, seconds, flags=False)
        frames = self.frames(name, track)
        rest = 1.0 if track.key[1].startswith("scale") else 0.0
        # Before the first Spine key the skeleton is still in setup pose.
        return {c: curves.value_at(frames, c, seconds) if frames and seconds >= frames[0]["time"] else rest for c in track.channels}

    def released(self) -> None:
        self.mesh.cancel()
        self.art.cancel()

    def refreshed(self) -> None:
        if (top := self._newest()) is not self._top:
            self._top = top
            if top is not None:
                self._step(("edit",))
        state = self.state
        document = self.session.document
        self.constraints = spine_constraints.all_tracks(document)
        if state.constraint and state.constraint not in self.constraints:
            state.constraint = None
        if state.kind in (BONE, SLOT) and not self.selected_bone():
            state.kind, state.name = BONE, document["bones"][0]["name"]
            self.store.state.key = None
        slots = {s["name"] for s in document.get("slots", ())}
        if any(s not in slots for s in state.hidden):
            state.hidden = tuple(s for s in state.hidden if s in slots)
        self.state.mixer = spine_mix.restore(self.state.mixer, self.animations(), self.session.project.version)
        self._load()

    # ── the player ───────────────────────────────────────────────────────────

    def make_player(self, **options) -> EditorSpine:
        self.player = EditorSpine(self.src, atlas=self.atlas, animation=self.store.state.animation or SETUP, loop=False,
                                  autoplay=False, mirrored=self.state.mirrored, **options)
        self._animation = self.store.state.animation or SETUP
        self._mixed = False
        return self.player

    def player_ready(self, info: dict) -> None:
        self.player.pause()
        state = self.state
        if not state.skin:
            state.skin = look_choice(self.player.state.get("skin"), self.session.skin_names) or next(iter(self.session.skin_names), "")
        else:  # a player of another size took over
            self.player.set_skin(state.skin)
        self._animation = ""
        self._show_hidden()
        self._show_marks()

    def _load(self, *, draft=None) -> None:
        """Hand the changed document over to the player."""
        if draft is None and self.session._revision == self._written:
            return
        self.src, changed = self.session.write_preview({SETUP: {}}, document=draft)
        self._written = self.session._revision if draft is None else -1
        if self.player is not None:
            self.player.load_document(changed)
            self._show_hidden()
            self._animation = ""
            self._show_marks()

    def show(self, name: str, seconds: float, *, playing: bool, preview: dict | None = None) -> None:
        if not playing and (self.state.constraint or self.state.kind in (BONE, SLOT)):
            self.state.inspected = seconds
        if self._preview_constraint:
            ref = self._preview_constraint
            self.player._send("constraint", ref.name, None, ref.kind)
            self._preview_constraint = None
        if self._preview_bone:
            self.player.pose_bone(self._preview_bone, None)
            self._preview_bone = ""
        if (name or SETUP) != self._animation:
            self._animation = name or SETUP
            self.player.set_animation(self._animation, loop=False, mix=0)
            if self.state.mixer or self._mixed:
                self.preview_mixer()
        self.player._send("seek", seconds, key="seek")
        if self.state.mesh:
            self.mesh.sync()
        if preview is not None and (track := self.track(name)):
            if isinstance(track.key, Binding):
                ref = self._preview_constraint = track.key
                self.player.set_constraint(ref.name, kind=ref.kind, **ref.preview(self.session.project.version, preview))
                return
            bone, channel = track.key
            setup = self.session.bone(bone)
            if channel == ROTATE:
                values = {"rotation": setup.get("rotation", 0.0) + preview["angle"]}
            else:
                values = {}
                for field in track.channels:
                    axis = field if field != "value" else channel[-1]
                    if channel.startswith("scale"):
                        values["scale_" + axis] = setup.get("scale" + axis.upper(), 1.0) * preview[field]
                    elif channel.startswith("shear"):
                        values["shear_" + axis] = setup.get("shear" + axis.upper(), 0.0) + preview[field]
                    else:
                        values[axis] = setup.get(axis, 0.0) + preview[field]
            self.player.pose_bone(bone, values)
            self._preview_bone = bone

    def bake_context(self):
        state = self.state
        return state.mixer, state.kind, state.name, state.channel, state.constraint

    def restore_bake_context(self, look):
        if look is None:
            self.set_mixer(())
        else:
            state = self.state
            layers, state.kind, state.name, state.channel, state.constraint = look
            self.set_mixer(layers)
            self._show_marks()

    def set_mixer(self, layers) -> None:
        self.state.mixer = spine_mix.restore(layers, self.animations(), self.session.project.version)
        self.preview_mixer()

    def preview_mixer(self) -> None:
        if self.player is None:
            return
        layers = self.state.mixer if self.store.state.animation and not (self.state.mesh or self.state.placement) else ()
        if self._mixed or layers:
            self.player.set_mixer(layers)
            self._mixed = bool(layers)

    def set_mirrored(self, enabled: bool) -> None:
        if self.state.mirrored != enabled:
            self.state.mirrored = enabled
            if self.player is not None:
                self.player.set_mirrored(enabled)

    def set_skin(self, name: str | tuple[str, ...]) -> None:
        name = look_choice(name, self.session.skin_names)
        if not name:
            return
        self.state.skin = name
        if self.player is not None:
            self.player.set_skin(name)
        self._show_marks()

    def _show_marks(self) -> None:
        """The selected slots' outline and the skeleton."""
        if self.player is None:
            return
        state = self.state
        self.mesh.sync()
        self.player.outline_slots(self.targets() if state.kind != BONE and not state.mesh else ())
        document = self.session.document
        kinds = skeleton.bone_kinds(document)
        self.player.draw_skeleton({
            "shown": skeleton.shown_bones(kinds, state.shown), "selected": self.selected_bone(), "names": state.names,
            "links": skeleton.ik_links(document) if state.shown in (skeleton.ALL, skeleton.IK) else [],
        } if state.bones else None)

    # ── selecting ────────────────────────────────────────────────────────────

    def select(self, kind: str, name: str) -> None:
        state = self.state
        if (kind, name) == (state.kind, state.name) and not state.constraint:
            return
        self.mesh.close()
        self.art.close()
        track = self.track("")
        state.constraint = None
        state.kind, state.name = kind, name
        if (region := self.region()) is not None:
            state.page = next(n for n, (a, i, _r) in enumerate(self._pages()) if (a, i) == (region["atlas"], region["region"].page_index))
        self._show_marks()
        if self.track("") != track:
            self.store.state.key = None
            self.store.show_track()

    def selected_bone(self) -> str:
        """The selected bone, or the one that carries the selected slot."""
        state = self.state
        if state.kind == BONE:
            return state.name if any(b["name"] == state.name for b in self.session.document["bones"]) else ""
        if state.kind == SLOT:
            return next((s["bone"] for s in self.session.document.get("slots", ()) if s["name"] == state.name), "")
        return ""

    def select_constraint(self, ref: Binding | None) -> None:
        self.store.pause()
        self.mesh.close()
        self.art.close()
        self.state.constraint = ref
        self.state.inspected = self.store.time
        self.store.state.key = None
        self.store.show_track()

    def change_constraint(self, field: str, value) -> None:
        store, ref = self.store, self.state.constraint
        if not ref or store.state.busy:
            return
        store.pause()
        name = store.state.animation
        if not name:
            store.edit(ref.change_setup, self.session, {field: value})
            return
        values = ref.values(self.session, name, store.time)
        values[field] = value
        frames, index = curves.put(store.frames(), store.time, {k: values[k] for k in store.track.channels})
        if ref.kind == "ik":
            frames[index].update({k: values[k] for k in spine_constraints.FLAGS})
        store.set_frames(frames, index)

    def select_track(self, bone: str, channel: str) -> None:
        self.state.channel = channel
        self.select(BONE, bone)
        self.reveal(bone)
        self.store.state.key = None
        self.store.show_track()

    def set_channel(self, channel: str) -> None:
        self.state.channel = channel
        self.store.state.key = None
        self.store.show_track()

    def reveal(self, bone: str) -> None:
        """Open the tree down to a bone."""
        above = set(skeleton.parents(self.session.document, bone))
        self.state.closed = tuple(b for b in self.state.closed if b not in above)
        self.state.reveal += 1

    def toggle_closed(self, bone: str) -> None:
        closed = self.state.closed
        self.state.closed = tuple(b for b in closed if b != bone) if bone in closed else (*closed, bone)

    def task_changed(self) -> None:
        """The slot chosen for one task is the region to paint in the next, and back."""
        self.mesh.close()
        self.art.close()
        state, task = self.state, self.store.state.task
        if task != MOTION and state.constraint:
            self.select_constraint(None)
        if task == TEXTURES and state.kind == SLOT and (region := self.region_of(state.name)) is not None:
            self.select(REGION, self.region_key(region))
            state.reveal += 1
        elif task != TEXTURES and state.kind == REGION and (slots := self.targets()):
            self.select(SLOT, slots[0])
            self.reveal(self.selected_bone())

    # ── the atlas beside the model ───────────────────────────────────────────

    def _pages(self) -> list[tuple[str, int, dict]]:
        """(atlas, page, one of its regions)"""
        found: dict[tuple[str, int], dict] = {}
        for region in self.session.atlas_regions():
            found.setdefault((region["atlas"], region["region"].page_index), region)
        return [(*key, region) for key, region in found.items()]

    def sheet(self) -> Sheet:
        pages = self._pages()
        page = min(self.state.page, len(pages) - 1)
        atlas, index, sample = pages[page]
        width, height = self._page_size(sample)
        chosen, region = (), self.region()
        if region is not None and (region["atlas"], region["region"].page_index) == (atlas, index):
            box = region["region"]
            chosen = (rectangle(box.x / width, box.y / height, box.packed_width / width, box.packed_height / height),)
        return Sheet(tuple(r["parsed"].pages[i].name for _a, i, r in pages), page, width, height, chosen)

    def sheet_data(self) -> tuple[object, bytes]:
        pages = self._pages()
        page = min(self.state.page, len(pages) - 1)
        data = self._page_data(pages[page][2])
        return (page, id(data)), data

    def _page_data(self, region: dict) -> bytes:
        """The picture file of the page a region is on."""
        path = (region["parsed"].atlas_path.parent / region["parsed"].pages[region["region"].page_index].name).resolve()
        relative = path.relative_to(self.session.project.source_root).as_posix()
        if (edited := self.session._textures.get(relative)) is not None:
            return edited
        if path not in self._page_files:
            self._page_files[path] = path.read_bytes()
        return self._page_files[path]

    def _page_size(self, region: dict) -> tuple[int, int]:
        size = region["parsed"].pages[region["region"].page_index].size
        if size is None:
            with Image.open(io.BytesIO(self._page_data(region))) as image:
                size = image.size
        return size

    def show_page(self, page: int) -> None:
        self.state.page = page

    def click_sheet(self, x: float, y: float) -> None:
        pages = self._pages()
        atlas, index, sample = pages[min(self.state.page, len(pages) - 1)]
        width, height = self._page_size(sample)
        x, y = x * width, y * height
        found = [r for r in self.session.atlas_regions() if (r["atlas"], r["region"].page_index) == (atlas, index)
                 and r["region"].x <= x <= r["region"].x + r["region"].packed_width and r["region"].y <= y <= r["region"].y + r["region"].packed_height]
        if found:
            self.state.atlas_search = ""
            self.select(REGION, self.region_key(self._sheet_clicks.pick((x / width, y / height), found)))
            self.state.reveal += 1

    def region(self) -> dict | None:
        """The selected atlas region."""
        if self.state.kind != REGION:
            return None
        atlas, identifier = json.loads(self.state.name)
        return next((r for r in self.session.atlas_regions() if (r["atlas"], r["id"]) == (atlas, identifier)), None)

    def region_key(self, region: dict) -> str:
        return json.dumps([region["atlas"], region["id"]])

    def targets(self) -> list[str]:
        """The slots the selection stands for."""
        state, document = self.state, self.session.document
        if state.kind == SLOT:
            return [state.name]
        if state.kind == BONE:
            return skeleton.slots_below(document, state.name)
        region = self.region()
        return list(dict.fromkeys(s for s, _a in skeleton.region_users(document, region["name"], state.skin))) if region else []

    # ── the pointer ──────────────────────────────────────────────────────────

    def focus_points(self):
        state, frame = self.state, self.player.state
        projection = frame.get("projection")
        if not projection:
            return []
        sx, sy, tx, ty = projection
        if state.mesh:
            points = self.mesh.points()
            subset = set(state.vertices)
            return [self.store.stage.point(*p) for i, p in enumerate(points) if not subset or i in subset]
        box = frame.get("outline_bounds")
        if state.kind != BONE and box and box[0] == self.targets():
            return [(x * sx + tx, y * sy + ty) for x, y in box[1:]]
        name = self.selected_bone()
        for bone, matrix in zip(self.session.document["bones"], frame.get("bones", ()), strict=False):
            if bone["name"] == name and matrix[6]:
                x, y, a, _, c, *_ = matrix
                length = bone.get("length", 0.)
                return [(x * sx + tx, y * sy + ty), ((x + a * length) * sx + tx, (y + c * length) * sy + ty)]
        return []

    def _skeleton_point(self, px: float, py: float) -> tuple[float, float] | None:
        """A position in the stage in the skeleton's units."""
        projection = self.player.state.get("projection")
        if not projection:
            return None
        (x, y), (sx, sy, tx, ty) = self.store.stage.point(px, py), projection
        return (x - tx) / sx, (y - ty) / sy

    def _bone_at(self, px: float, py: float) -> tuple[SpineBone | None, list[SpineBone]]:
        store, state = self.store, self.state
        shown = self.player.state
        projection = shown.get("projection")
        if not projection or store.stage is None:
            return None, []
        sx, sy, tx, ty = projection
        width, height = store.stage.shown

        def to_view(x: float, y: float) -> tuple[float, float]:
            return (store.stage.width + (x * sx + tx) * width) / 2, (store.stage.height - (y * sy + ty) * height) / 2

        document = self.session.document
        bones = skeleton.posed_bones(document, shown.get("bones", ()), self._local_offsets())
        wanted = skeleton.shown_bones(skeleton.bone_kinds(document), state.shown)
        return pick_bone([b for b in bones if b.name in wanted], (px, py), to_view), bones

    def _local_offsets(self) -> dict[str, dict[str, float]]:
        """What the animation adds to the setup pose's rotation and position at the playhead."""
        name, seconds = self.store.state.animation, self.store.time
        found: dict[str, dict[str, float]] = {}
        for bone, channel in self.tracks(name) if name else ():
            if channel not in ("rotate", "translate", "translatex", "translatey"):
                continue
            frames = self.session.get_bone_track(name, bone, channel)["keyframes"]
            if not frames or seconds < frames[0]["time"]:
                continue
            values = {f: curves.value_at(frames, f, seconds) or 0.0 for f in BONE_FIELDS[channel]}
            into = found.setdefault(bone, {})
            if channel == "rotate":
                into["rotation"] = values["angle"]
            elif channel == "translate":
                into.update(values)
            else:
                into[channel[-1]] = values["value"]
        return found

    def drag_start(self, x: float, y: float) -> bool:
        """Take hold of a bone; elsewhere the drag moves the view."""
        if self.state.placement:
            return self.art.begin(x, y)
        if self.state.mesh:
            return self.mesh.begin(x, y)
        if not self.state.bones:
            return False
        bone, bones = self._bone_at(x, y)
        if bone is None:
            return False
        self.store.pause()
        self._pick_bone(bone.name)
        moving = self.state.tool == TRANSLATE or bone.is_ik_target
        self._drag = {"bone": bone, "parent": parent_of(bone, bones), "moving": moving, "from": self._skeleton_point(x, y), "values": None}
        return True

    def drag_move(self, x: float, y: float) -> None:
        if self.state.placement:
            self.art.move(x, y)
            return
        if self.state.mesh:
            self.mesh.move(x, y)
            return
        drag = self._drag
        if drag is None or (point := self._skeleton_point(x, y)) is None:
            return
        if drag["moving"]:
            values = dict(zip("xy", translate_bone(drag["bone"], drag["parent"], drag["from"], point), strict=True))
        else:
            values = {"rotation": rotate_bone(drag["bone"], drag["parent"], drag["from"], point)}
        drag["values"] = values
        self.player.pose_bone(drag["bone"].name, values)

    def drag_cancel(self) -> None:
        self.mesh.cancel()
        self.art.cancel()
        if self._drag:
            self.player.pose_bone(self._drag["bone"].name, None)
            self._drag = None

    def drag_end(self) -> None:
        if self.state.placement:
            self.art.end()
            return
        if self.state.mesh:
            self.mesh.end()
            return
        drag, self._drag = self._drag, None
        if drag is None or not drag["values"]:
            return
        name, values = drag["bone"].name, {k: round(v, 4) for k, v in drag["values"].items()}
        self.state.channel = TRANSLATE if drag["moving"] else ROTATE
        animation = self.store.state.animation
        if animation:
            done = self.store.edit(self._key_drag, animation, name, self.store.time, values)
        else:
            done = self.store.edit(self.session.set_bone_transform, name, values)
        if not done:
            self.player.pose_bone(name, None)

    def drag_channels(self, animation, name, values):
        """Keep the existing curve and use separate x/y tracks when the skeleton already uses them."""
        from ...studio.spine_pose import animation_offsets

        offsets = animation_offsets(self.session.bone(name), values)
        if "angle" in offsets:
            changes = {"rotate": {"angle": offsets["angle"]}}
        elif any(bone == name and channel in ("translatex", "translatey") for bone, channel in self.tracks(animation)):
            changes = {"translate" + axis: {"value": value} for axis, value in offsets.items()}
        else:
            changes = {"translate": offsets}
        return changes

    def _key_drag(self, animation, name, seconds, values):
        changes = self.drag_channels(animation, name, values)
        updates = []
        for channel, keyed in changes.items():
            track = self.curve_track((name, channel))
            frames, _ = curves.put(self.frames(animation, track), seconds, keyed)
            updates.append((track, frames))
        self.state.channel = next(iter(changes))
        self.set_tracks(animation, updates)
        self.store.state.key = curves.index_at(updates[0][1], seconds)

    def _pick_bone(self, name: str) -> None:
        self.state.search = ""
        self.store.set_task(MOTION)
        self.select(BONE, name)
        self.reveal(name)

    def click(self, px: float, py: float) -> None:
        if self.state.placement:
            return
        if self.state.mesh:
            self.mesh.click(px, py)
            return
        if self.state.bones:
            bone, _bones = self._bone_at(px, py)
            if bone is not None:
                self._pick_bone(bone.name)
                return
        x, y = self.store.stage.point(px, py)
        self.store.shell.page.run_task(self._pick_slot, (x + 1) / 2, (1 - y) / 2, (px, py))

    async def _pick_slot(self, x: float, y: float, at: tuple[float, float]) -> None:
        player = self.player
        try:
            slots = await player.slots_at(x, y)
        except (RuntimeError, ValueError):  # the model was closed meanwhile
            return
        if not slots or player is not self.player:
            return
        slot, state = self._clicks.pick(at, slots), self.state
        if self.store.state.task == TEXTURES and (region := self.region_of(slot)) is not None:
            state.atlas_search = ""
            self.select(REGION, self.region_key(region))
            state.reveal += 1
            return
        state.search = ""
        if state.bones:
            self._pick_bone(next(s["bone"] for s in self.session.document["slots"] if s["name"] == slot))
            return
        self.select(SLOT, slot)
        self.reveal(self.selected_bone())
        self.state.closed = tuple(b for b in self.state.closed if b != self.selected_bone())

    # ── bones ────────────────────────────────────────────────────────────────

    def toggle_bones(self) -> None:
        self.mesh.close()
        self.art.close()
        self.state.bones = not self.state.bones
        self._show_marks()

    def set_tool(self, tool: str) -> None:
        self.mesh.close()
        self.art.close()
        self.state.tool, self.state.bones = tool, True
        self._show_marks()

    def set_shown(self, kind: str) -> None:
        self.state.shown = kind
        self._show_marks()

    def toggle_names(self) -> None:
        self.state.names = not self.state.names
        self._show_marks()

    def set_setup(self, field: str, value: float) -> None:
        self.store.edit(self.session.set_bone_transform, self.state.name, {field: value})

    def set_inheritance(self, mode: str | None) -> None:
        self.store.pause()
        self.store.edit(self.session.set_inheritance, self.state.name, mode, **self._when())

    # ── slots ────────────────────────────────────────────────────────────────

    def preview_slot(self, edit=None) -> None:
        self._load(draft=edit.preview(self.session) if edit else None)
        self.store.show_pose()

    def _when(self) -> dict:
        """Where a change of a slot goes: a key at the playhead, or the setup pose."""
        animation = self.store.state.animation
        return {"animation": animation, "seconds": min(self.store.duration, round(self.store.time, 6))} if animation else {}

    def attachment(self, slot: str) -> str | None:
        return self.session.attachment_at(slot, self.store.state.animation or None, self.store.time)

    def set_attachment(self, attachment: str | None) -> None:
        self.store.pause()
        self.store.edit(self.session.set_slot_attachment, self.state.name, attachment, **self._when())

    def key_slot(self) -> None:
        """Key what the slot shows now."""
        if self.store.state.animation:
            self.set_attachment(self.attachment(self.state.name))

    def slot_keys(self, slot: str) -> list[dict]:
        animation = self.session.document.get("animations", {}).get(self.store.state.animation, {})
        return animation.get("slots", {}).get(slot, {}).get("attachment", [])

    def delete_slot_key(self, seconds: float) -> None:
        self.store.edit(self.session.delete_slot_key, self.state.name, self.store.state.animation, seconds)

    def clear_slot_key(self) -> None:
        """Delete the key at the present time."""
        now = self.store.time
        for key in self.slot_keys(self.state.name):
            if abs(float(key.get("time", 0.0)) - now) < 1e-3:
                self.delete_slot_key(float(key.get("time", 0.0)))
                return

    def draw_order(self) -> list[str]:
        """The slots from back to front."""
        return self.session.draw_order_at(self.store.state.animation or None, self.store.time)

    def move_slot(self, steps: int) -> None:
        """Towards the front (positive) or the back."""
        order, name = self.draw_order(), self.state.name
        index = order.index(name)
        target = max(0, min(len(order) - 1, index + steps))
        if target != index:
            order.insert(target, order.pop(index))
            self.store.pause()
            self.store.edit(self.session.set_draw_order, order, **self._when())

    # ── what the picture leaves out ──────────────────────────────────────────

    def _hide(self, names: Iterable[str]) -> None:
        wanted = set(names)
        after = tuple(s["name"] for s in self.session.document.get("slots", ()) if s["name"] in wanted)
        if after != self.state.hidden:
            self._step(("hidden", self.state.hidden, after))
            self.state.hidden = after
            self._show_hidden()
            state = self.store.state
            state.can_undo, state.can_redo = self.can_undo, self.can_redo

    def _show_hidden(self) -> None:
        if self.player is not None:
            self.player.hide_slots(self.state.hidden)

    def toggle_hidden(self, slots: Iterable[str] | None = None) -> None:
        targets, hidden = set(self.targets() if slots is None else slots), set(self.state.hidden)
        self._hide(hidden - targets if targets <= hidden else hidden | targets)

    def solo(self) -> None:
        """Only the selection; again brings everything back."""
        targets = set(self.targets())
        others = {s["name"] for s in self.session.document.get("slots", ())} - targets
        if targets:
            self._hide(() if set(self.state.hidden) == others else others)

    def show_all(self) -> None:
        self._hide(())

    # ── the atlas ────────────────────────────────────────────────────────────

    def sequence(self, slot):
        try:
            return SequenceBinding.find(self.session, self.mesh.attachment(slot))
        except REFUSED:
            return None

    def region_of(self, slot: str) -> dict | None:
        attachment = self.attachment(slot)
        if (sequence := self.sequence(slot)) and sequence.existing:
            try:
                keys = sequence.keys(self.session, self.store.state.animation)
                i = frame_at(sequence.spec, keys, self.store.time, self.session.project.version)
                path = sequence.spec.path(i)
                return next((r for r in self.session.atlas_regions() if r["name"] == path), None)
            except REFUSED:
                return None
        return next((r for r in self.session.atlas_regions()
                     if (slot, attachment) in skeleton.region_users(self.session.document, r["name"], self.state.skin)), None)

    def region_image(self, region: dict):
        return self.session.region_image(region["atlas"], region["id"])

    def replace_region(self, region: dict, picture: Path) -> bool:
        return self.store.edit(self.session.replace_atlas_region, region["atlas"], region["id"], picture)

    async def export_psd(self, folder: Path) -> list[Path]:
        return await self.store.run(tr("Exporting the atlas as PSD", "正在导出图集 PSD", "アトラスを PSD に書き出し中"),
                                    lambda _progress, _cancelled: self.session.export_atlas_psd(folder))

    async def import_psd(self, psd: Path) -> list[str]:
        """The names of the regions that were painted over."""
        updates, names = await self.store.run(tr("Reading the PSD", "正在读取 PSD", "PSD を読み込み中"),
                                              lambda _progress, _cancelled: self.session.read_atlas_psd(psd))
        if self.store.doc is self and updates:
            self.store.edit(self.session.apply_texture_edits, updates)
        return names

    def watch(self) -> None:
        pass

    # ── exporting the animation ──────────────────────────────────────────────

    async def export_animation(self, target: Path | None, options, *, keep_view: bool, progress, cancelled,
                               on_frame=None, motion_name: str | None = None, samples=None, pose_bones=None, guides=False, scrub=None) -> Path | Image.Image | animation_render.FrameStream:
        """Frame by frame from the render copy, as it looks now."""
        animation = self.store.state.animation if motion_name is None else motion_name
        copy = EditorSpine(self.src, atlas=self.atlas, animation=animation or SETUP, loop=False, inspect_pose=False,
                           mirrored=self.state.mirrored, width=options.width, height=options.height, pixel_ratio=1)
        look: list[tuple] = [("hide_slots", list(self.state.hidden))]
        overrides = [("bone", name, values) for name, values in (pose_bones or {}).items()]
        if pose_bones is None and animation and self.state.mixer and not (guides and (self.state.mesh or self.state.placement)):
            look.append(("motion_layers", spine_mix.data(self.state.mixer)))
        if self.state.skin:
            look.append(("skin", self.state.skin))
        view, shot = self.store.camera.export_view(animation, enabled=keep_view, still=guides or options.format == "pose")
        if view:
            look.append(("view", *view))

        def pose(seconds):
            return [*overrides, ("seek", seconds), *([("view", *shot.at(seconds))] if shot else [])]

        return await animation_render.export_poses(copy, target, options, pose, look,
                                                   progress=progress, cancelled=cancelled, on_frame=on_frame, duration=self.duration(animation),
                                                   origin=self.store.state.path, samples=samples, scrub=scrub)


def _complete(frame: dict, channels: tuple[str, ...]) -> dict:
    """A Bezier key with handles for every channel, as the curve view shows them."""
    if frame.get("interpolation") != curves.BEZIER:
        return frame
    return {**frame, "bezier": {c: frame.get("bezier", {}).get(c, list(curves.EASE)) for c in channels}}

