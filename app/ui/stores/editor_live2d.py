"""A Live2D model in the editor: parameters, ArtMeshes, skins and textures.

``Live2DEditorSession`` holds the edited copy.  The player shows its poses
through ``set_pose``, so physics, blinking and expressions can act on top.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

import flet as ft
from PIL import Image

from ...core import animation_render, voice
from ...i18n import tr
from ...live2d import EditorLive2D
from ...presentation import curves
from ...presentation.playback import SPEEDS, LivePlayback, look_choice, restore_range
from ...presentation.sheet import Cycle, Sheet, mesh_lines, meshes_at
from ...studio import expression_editing as faces
from ...studio import live2d_colors, live2d_setup, physics_editing
from ...studio.live2d_editor_session import HeldPose, Live2DEditorSession
from ...studio.live2d_pose import MODEL_DEFAULTS, model_values, part_values, pose_groups, posed_parts
from ...studio.live2d_selection import SelectionScene, combine_selection
from ...studio.psd_selection import selection_uv_constraints
from ...studio.selection_history import SelectionHistory
from ..components.box_overlay import BoxOverlay
from ..components.curve_editor import Track
from ..components.parameter_list import ParameterList
from .appearance import Appearance
from .posing import PoseTool
from .tasks import MOTION, PARTS, TASKS

_log = logging.getLogger(__name__)

MOVE, PICK, BOX, POSE = "move", "pick", "box", "pose"
SHORTCUT_TABS = ("tab_1", "tab_2", "tab_3")
VALUES_EVERY = 0.15  # seconds between two updates of the parameter list while playing
SETTLE_SECONDS = 1.5  # physics hang still on the first pose before an export begins


def model_label(identifier):
    return {"Opacity": tr("Model opacity", "整体透明度", "モデル不透明度"),
            "EyeBlink": tr("Linked eyes", "联动眨眼", "両目の開閉"),
            "LipSync": tr("Lip sync", "联动口型", "リップシンク")}[identifier]


@dataclass(frozen=True)
class Dynamics:
    """Effects on top of the keyed pose; preview and export only, never saved."""

    physics: bool = False
    blink: bool = False
    breath: bool = False
    expression: str | tuple[str, ...] = ""

    @property
    def active(self) -> bool:
        return self.physics or self.blink or self.breath or bool(self.expression)


@ft.observable
@dataclass
class ParameterReadout:
    """Only the selected number should redraw during scrubbing."""
    value: float = 0.0


@ft.observable
@dataclass
class Live2DState:
    parameter: str = ""
    part_track: str = ""
    model_track: str = ""
    track_search: str = ""
    manual_count: int = 0
    mirrored: bool = False
    search: str = ""
    only_keyed: bool = False
    only_related: bool = False
    only_manual: bool = False
    related: tuple[str, ...] = ()  # the parameters that move the clicked ArtMesh
    picked: str = ""  # that ArtMesh
    tool: str = MOVE
    pose_mode: str = "local"
    auto_key: bool = False
    adding: bool = False  # a click or box adds to the selection
    selection: tuple[str, ...] = ()
    part_search: str = ""
    isolated: bool = False
    shared: bool = False  # look for ArtMeshes that use the same texture pixels
    sharing: tuple[str, ...] | None = None  # None until checked
    dynamics: Dynamics = Dynamics()
    expressions: tuple[str, ...] = ()
    view: int = 0  # raised when only this document's own view changes


class Live2DDocument:
    interpolations = (curves.LINEAR, curves.STEPPED, curves.INVERSE_STEPPED, curves.BEZIER)

    def __init__(self, store, path: Path):
        self.store = store
        self.session = Live2DEditorSession(path)
        self.state = Live2DState()
        self.posing = PoseTool(self)
        self.player: EditorLive2D | None = None
        self.readout = ParameterReadout()
        # Only the values touched at this playhead override the keyed pose.
        self._manual = dict(self.session.parameter_overrides)
        self._preview_values: dict[str, float] = {}
        self.preview_paused = True
        self.saved_colors = live2d_colors.read(self.session.project.colors, 0.)
        self.borrowed_colors = None
        self._color_tracks, self._swatches = {}, ()
        self._expression_files: dict[str, str | None] = {}
        self._rig: dict = {}
        self.region: dict | None = None  # the box the selection came from, while it still describes it
        self.selections = SelectionHistory()
        self.look = Appearance(self)
        self._alpha_cache: dict = {}
        self._values_at = 0.0
        self._groups = pose_groups(self.session.root, self.session.original_document)
        self._setup = self._setup_state()
        self.runtime_model = self.session.model_path
        self._parts: dict[str, float] = {}
        self._hidden_before: tuple[str, ...] = ()
        self._clicks, self._sheet_clicks = Cycle(6), Cycle(0.01)
        self._sheet: tuple = ((), None)
        self._sharing_job = 0
        self._stamps = [_stamp(p) for p in self.session.texture_paths]
        self._shown_textures = list(self.session._texture_data)
        self._attempts: dict[int, int] = {}
        self.parameters = ParameterList(store.shell.page, self.session.parameters, on_drag=self.drag_parameter,
                                        on_drop=self.drop_parameter, on_pick=self.select_parameter)
        self._box = BoxOverlay(store.shell.page)
        self.overlay = self._box  # above the model in the stage
        self.limits = {p["id"]: (float(p["min"]), float(p["max"])) for p in self.session.parameters}
        self.names = {p["id"]: p.get("name") or p["id"] for p in self.session.parameters}

    # ── what the editor store asks ───────────────────────────────────────────

    @property
    def dirty(self) -> bool:
        return self.session.dirty

    @property
    def can_undo(self) -> bool:
        return self.session.can_undo

    @property
    def can_redo(self) -> bool:
        return self.session.can_redo

    def mark_unsaved(self) -> None:
        self.session._saved_signature = "recovered-unsaved"

    def signature(self):
        return self.session._signature()

    def close(self) -> None:
        self._sharing_job += 1
        self.session.close()

    def _held_before(self, identifiers: Iterable[str]) -> HeldPose:
        keys = tuple(identifiers)
        return HeldPose(self.store.state.animation, self.store.time, keys,
                        tuple((k, self._manual[k]) for k in keys if k in self._manual),
                        tuple((k, self._preview_values[k]) for k in keys if k in self._preview_values))

    def _history(self, *, redo: bool) -> None:
        before = dict(self.session.parameter_overrides)
        if not (self.session.redo() if redo else self.session.undo()):
            return
        after = self.session.parameter_overrides
        if pose := self.session.history_pose:
            # A borrowed value can be undone without adding it to the project.
            # Never pin it on a different frame just because the curves changed.
            if self.store.state.animation == pose.motion and abs(self.store.time - pose.seconds) < 1e-6:
                for key in pose.identifiers:
                    self._manual.pop(key, None)
                    self._preview_values.pop(key, None)
                if redo:
                    self._manual.update((k, after[k]) for k in pose.identifiers if k in after)
                else:
                    self._manual.update(pose.manual)
                    self._preview_values.update(pose.preview)
                if self.state.parameter in pose.identifiers:
                    self.store.state.key = curves.index_at(self.store.frames(), self.store.time)
            return
        for key in before.keys() | after.keys():
            if before.get(key) != after.get(key):
                if key in after:
                    self._manual[key] = after[key]
                else:
                    self._manual.pop(key, None)

    def undo(self) -> None:
        self._history(redo=False)

    def redo(self) -> None:
        self._history(redo=True)

    def save_copy(self, target: Path, *, editor_timeline: dict | None = None) -> str:
        for index in range(len(self.session.texture_paths)):  # a painting program may have saved just now
            self.session.accept_texture_change(index)
        return self.session.save_copy(target, editor_timeline=editor_timeline)["model_path"]

    def export_model(self, target: Path) -> Path:
        """A plain model in its present look, without the editor's data."""
        return Path(self.session.save_copy(target, include_projects=False, include_skins=False,
                                           include_editor_metadata=False, mark_saved=False)["model_path"])

    def unsaved_look(self) -> tuple:
        """What the file cannot hold: the opacity of ArtMeshes and parts. For ``dress``."""
        return tuple(sorted(self.session.drawable_opacity_multipliers().items())), tuple(sorted(self.session.part_overrides.items()))

    @staticmethod
    def dress(player: EditorLive2D, look: tuple) -> None:
        drawables, parts = look
        player.set_drawables(dict(drawables))
        for part, value in parts:
            player.set_part_opacity(part, value)

    def shortcut(self, action: str) -> None:
        """Single keys that mean something only for Live2D."""
        state = self.state
        known = {
            "hide": lambda: self.toggle_visible(state.selection), "isolate": self.toggle_isolated,
            "show_all": self.toggle_all_visible, "tool_move": lambda: self.set_tool(MOVE),
            "tool_pick": lambda: self.set_tool(PICK), "tool_box": lambda: self.set_tool(BOX),
            "clear_selection": lambda: self.select(()), "undo_selection": self.undo_selection,
            "redo_selection": self.redo_selection, "shared": self.toggle_shared,
        }
        if action == "key_manual" and self.store.state.task == MOTION:
            self.key_manual()
        elif action in SHORTCUT_TABS:
            self.store.set_task(TASKS[SHORTCUT_TABS.index(action)])
        elif action in known and (self.store.state.task != MOTION or action.startswith("tool_")):
            known[action]()

    def animations(self) -> dict[str, str]:
        """Name → label of the motions that can be edited."""
        return {m["name"]: m["label"] for m in self.session.motion_catalog() if m["editable"]}

    def preview_keys(self, *, edited: bool) -> dict[str, str]:
        """Editor names by player key, counting read-only commands and skipped/deleted slots."""
        positions: dict[str, int] = {}
        keys = {}
        for row in self.session.motion_catalog():
            group = row["group"]
            index = positions.get(group, 0) if edited else row["original_index"]
            if index is not None:
                positions[group] = index + 1
                if row["editable"]:
                    keys[f"{group}[{index}]"] = row["name"]
        return keys

    def timeline_state(self) -> dict:
        """Remember the exported motion slot. Preview-only adjustments stay in the viewer."""
        state = self.store.state
        motion = next((key for key, name in self.preview_keys(edited=True).items() if name == state.animation), "")
        return {"motion": motion, "time": self.store.time, "parameter": self.state.parameter, "part": self.state.part_track,
                "model": self.state.model_track, "held": list(self._manual), "selected": state.key is not None, "speed": state.speed,
                "range": list(state.play_range) if state.play_range else None, "loop": state.looping}

    def restore_timeline(self) -> None:
        """Only restore a pose at its own valid cursor, including newly authored motions."""
        saved = self.session.editor_timeline
        if saved is None:  # older projects store a static pose
            return
        self._manual.clear()
        store, key = self.store, saved.get("motion")
        names = self.preview_keys(edited=False)
        if not isinstance(key, str) or key not in (names or ("",)):
            return
        store.state.animation = names.get(key, "")
        duration = store.duration

        def in_clip(value):
            return type(value) in (float, int) and 0 <= value <= duration

        speed, span = saved.get("speed"), saved.get("range")
        if type(speed) in (float, int) and speed in SPEEDS:
            store.state.speed = float(speed)
        store.state.play_range = restore_range(span, duration)
        store.state.looping = saved.get("loop") is not False
        parameter = saved.get("parameter")
        if isinstance(parameter, str) and parameter in self.limits:
            self.state.parameter = parameter
        if isinstance(saved.get("model"), str) and saved.get("model") in MODEL_DEFAULTS:
            self.state.model_track = saved["model"]
        elif any(p["id"] == saved.get("part") for p in self.parts):
            self.state.part_track = saved["part"]
        if not in_clip(saved.get("time")):
            return
        store.time = float(saved["time"])
        if isinstance(held := saved.get("held"), list):
            values = self.session.parameter_overrides
            self._manual = {k: values[k] for k in held if isinstance(k, str) and k in values}
        if saved.get("selected") is True and (self.state.parameter or self.state.part_track or self.state.model_track) and store.state.animation:
            store.state.key = curves.index_at(store.frames(), store.time)

    def adopt_preview(self, live: LivePlayback) -> None:
        self.preview_paused = live.paused
        if live.colors is not None:
            self.borrowed_colors = live.colors if live.colors != self.saved_colors else None
        # On a round trip at the same playhead, unchanged authored values are
        # still part of this project. A viewer-only replacement is transient.
        incoming = {key: value for key, value in live.parameters if key in self.limits}
        self._manual = {key: value for key, value in self._manual.items() if incoming.get(key) == value}
        self.set_mirrored(live.mirrored)
        self._preview_values = {key: value for key, value in incoming.items() if key not in self._manual}
        self.filter_parameters()
        self.set_dynamics(Dynamics(physics=live.physics, blink=live.blink, breath=live.breath, expression=live.expression))

    @property
    def colors(self):
        return self.borrowed_colors if self.borrowed_colors is not None else self.saved_colors

    def color_tracks(self, name):
        if name not in self._color_tracks:
            self._color_tracks[name] = live2d_colors.tracks(self.session.project, name)
        return self._color_tracks[name]

    def paint(self, base, tracks, seconds):
        values = live2d_colors.values(base, tracks, seconds)
        if self.player and values != self._swatches:
            self.player.set_swatches(values)
            self._swatches = values

    def save_colors(self, name, palette, tracks):
        live2d_colors.apply(self.session, name, palette, tracks)
        self.borrowed_colors = None

    def active_values(self) -> dict[str, float]:
        """Only the overrides visible at the playhead, excluding earlier released gestures."""
        return {**self._preview_values, **self._manual}

    def preview_state(self) -> LivePlayback:
        d = self.state.dynamics
        return LivePlayback(self.store.time, self.store.state.speed, self.preview_paused and not self.store.state.playing,
                            d.expression, d.physics, d.blink, d.breath, tuple(self.active_values().items()), self.state.mirrored,
                            self.store.state.play_range, self.store.state.looping, self.colors)

    def named(self, name: str) -> str:
        return name

    def duration(self, name: str) -> float:
        motion = self.session.project.motions.get(name)
        return float(motion["Meta"]["Duration"]) if motion else 0.0

    def create_animation(self, name: str, duration: float) -> None:
        self.session.create_motion(name, duration, True)

    def clone_animation(self, source: str, name: str) -> None:
        self.session.clone_motion(source, name)

    def delete_animation(self, name: str) -> None:
        self.session.delete_motion(name)

    def keyed(self, name: str) -> tuple[str, ...]:
        """The parameters an animation moves."""
        motion = self.session.project.motions.get(name)
        return tuple(c["Id"] for c in motion["Curves"] if c["Target"] == "Parameter" and c["Id"] in self.limits) if motion else ()

    def animation_selected(self, name: str) -> None:
        keyed = self.keyed(name)
        if keyed and self.state.parameter not in keyed:
            self.state.parameter = keyed[0]
        self.filter_parameters()

    def track(self, _name: str) -> Track | None:
        if self.state.model_track:
            return self.curve_track((self.state.model_track, "Model"))
        if self.state.part_track:
            return self.curve_track((self.state.part_track, "PartOpacity"))
        identifier = self.state.parameter
        return self.curve_track(identifier) if identifier else None

    def curve_tracks(self, name: str) -> tuple[Track, ...]:
        models = ((identifier, "Model") for identifier in self.keyed_models(name))
        parts = ((identifier, "PartOpacity") for identifier in self.keyed_parts(name))
        return tuple(self.curve_track(key) for key in (*models, *self.keyed(name), *parts))

    def curve_track(self, key: str | tuple[str, str]) -> Track:
        if isinstance(key, tuple):
            if key[1] == "Model" and key[0] in MODEL_DEFAULTS:
                return Track(key, model_label(key[0]), ("value",), (0., 1.), (MODEL_DEFAULTS[key[0]],))
            if key[1] != "PartOpacity" or not any(part["id"] == key[0] for part in self.parts):
                raise ValueError(f"Unknown part: {key[0]}")
            return Track(key, f"{key[0]} · α", ("value",), (0.0, 1.0))
        return Track(key, self.names[key], ("value",), self.limits[key])

    def focus_track(self, track: Track) -> None:
        if isinstance(track.key, tuple):
            if track.key[1] == "Model":
                self.select_model_track(track.key[0])
            else:
                self.select_part_track(track.key[0])
        else:
            self.select_parameter(track.key)

    def set_tracks(self, name: str, updates) -> None:
        self.session.set_parameter_tracks(name, {track.key: frames for track, frames in updates})

    def frames(self, name: str, track: Track) -> list[dict]:
        return self.session.keyframes(name, track.key)

    def set_frames(self, name: str, track: Track, frames: list[dict]) -> None:
        self.session.set_keyframes(name, track.key, frames)

    def values(self, name: str, track: Track, seconds: float) -> dict[str, float]:
        if isinstance(track.key, tuple):
            read = self.model_value if track.key[1] == "Model" else self.part_value
            return {"value": read(track.key[0], name, seconds)}
        return {"value": self.pose(name, seconds)[track.key]}

    def released(self) -> None:
        """The playhead moves: the animation's values show again."""
        self.posing.cancel()
        if not self._manual and not self._preview_values:
            return
        self._manual.clear()
        self._preview_values.clear()
        self.filter_parameters()

    def _setup_state(self):
        # Setup transactions replace the metadata lists. Motion edits keep their identity.
        project = self.session.project
        return project.document.get("Groups"), project.document.get("HitAreas"), project.pose_edit

    def _sync_model(self):
        if self._setup == self._setup_state():
            return
        import json

        path = live2d_setup.descriptor(self.session)
        self._groups = pose_groups(self.session.root, json.loads(path.read_text(encoding="utf-8-sig")))
        self.runtime_model = path
        self._setup = self._setup_state()
        self._parts = {}
        if self.player is not None:
            # The SDK binds group IDs once at model creation. Rebuild the
            # private renderer without changing the playhead or undo history.
            self.player.reload(path)
            view = self.store.view
            self.player.set_view(view.zoom, view.x, view.y)
            self.player.set_mirrored(self.state.mirrored)
            self.player.set_auto_blink(self.state.dynamics.blink)
            self.player.set_auto_breath(self.state.dynamics.breath)
            self.player.set_physics(self.state.dynamics.physics)

    def refreshed(self) -> None:
        self.saved_colors = live2d_colors.read(self.session.project.colors, 0.)
        self._color_tracks.clear()
        self._sync_model()
        if not self.state.parameter:
            keyed = self.keyed(self.store.state.animation)
            self.state.parameter = (keyed or tuple(self.limits) or ("",))[0]
        known = {d["id"] for d in self.drawables}
        if any(i not in known for i in self.state.selection):
            self.select([i for i in self.state.selection if i in known])
        self.filter_parameters()
        self._show_textures()
        self._refresh_expressions()
        rig = self.session.project.physics_edit
        if self._rig != rig:
            self._rig = rig
            if self.player is not None:
                self.player.set_rig(rig or physics_editing.original(self.session))

    # ── the player ───────────────────────────────────────────────────────────

    def make_player(self, **options) -> EditorLive2D:
        dynamics = self.state.dynamics
        self.player = EditorLive2D(self.runtime_model, motion=None, mouse_tracking=False, mirrored=self.state.mirrored, auto_blink=dynamics.blink,
                                   auto_breath=dynamics.breath, physics=dynamics.physics, **options)
        self._parts = {}
        self.filter_parameters()
        return self.player

    def player_ready(self, info: dict) -> None:
        self._swatches = ()
        self.state.expressions = faces.names(self.session) if self._expression_files else tuple(info.get("expressions") or ())
        if self._rig:
            self.player.set_rig(self._rig)
        if self._expression_files:
            self.player.set_expression_library(self._expression_files)
        if self.state.dynamics.expression:  # a player of another size took over
            self.player.set_expression(self.state.dynamics.expression)
        self._show_outlines()
        self._run_player()

    def _run_player(self) -> None:
        """Without effects a still model needs no frames."""
        if self.player is not None:
            dynamics = self.state.dynamics
            if dynamics.blink or dynamics.breath or dynamics.physics:
                self.player.play()
            else:
                self.player.pause()

    def pose(self, name: str, seconds: float) -> dict[str, float]:
        return {**self.session.pose_at(name or None, seconds), **self._preview_values, **self._manual}

    def keyed_models(self, name: str) -> tuple[str, ...]:
        motion = self.session.project.motions.get(name, {})
        return tuple(c["Id"] for c in motion.get("Curves", ()) if c["Target"] == "Model" and c["Id"] in MODEL_DEFAULTS)

    def model_value(self, identifier: str, name: str, seconds: float) -> float:
        effects = self.session.motion_index(name).values("Model", seconds) if name in self.session.project.motions else {}
        return max(0., min(1., effects.get(identifier, MODEL_DEFAULTS[identifier])))

    def select_model_track(self, identifier="Opacity") -> None:
        if identifier not in MODEL_DEFAULTS:
            return
        self.store.pause()
        self.store.set_task(MOTION)
        self.state.part_track, self.state.model_track = "", identifier
        self.store.state.key = None
        self.store.show_track()
        self.store.show_pose()

    def key_model(self, value: float) -> None:
        store, identifier = self.store, self.state.model_track
        if store.state.animation and identifier:
            track = self.curve_track((identifier, "Model"))
            frames, _ = curves.put(self.frames(store.state.animation, track), store.time, {"value": value})
            store.keys.commit([(track, frames)])

    def keyed_parts(self, name: str) -> tuple[str, ...]:
        motion = self.session.project.motions.get(name)
        known = {p["id"] for p in self.parts}
        return tuple(c["Id"] for c in motion["Curves"] if c["Target"] == "PartOpacity" and c["Id"] in known) if motion else ()

    def part_value(self, identifier: str, name: str, seconds: float) -> float:
        default = next((p.get("opacity", 1.) for p in self.parts if p["id"] == identifier), 1.)
        raw = part_values(self.session.project.motions.get(name), seconds)
        return self.session.part_overrides.get(identifier, raw.get(identifier, default))

    def select_part_track(self, identifier="") -> None:
        if not self.parts:
            return
        self.store.pause()
        self.store.set_task(MOTION)
        self.state.model_track = ""
        self.state.part_track = identifier or self.state.part_track or next(iter(self.keyed_parts(self.store.state.animation)), self.parts[0]["id"])
        self.store.state.key = None
        self.store.show_track()
        self.store.show_pose()

    def key_part(self, value: float, *, group=False) -> None:
        store, identifier = self.store, self.state.part_track
        if not store.state.animation or not identifier:
            return
        values = {identifier: value}
        if group:
            for members in self._groups:
                if any(part == identifier for part, _links in members):
                    values.update({part: float(part == identifier) for part, _links in members if any(p["id"] == part for p in self.parts)})
                    break
        updates = []
        for part, opacity in values.items():
            track = self.curve_track((part, "PartOpacity"))
            frames, i = curves.put(self.frames(store.state.animation, track), store.time, {"value": opacity})
            if group:
                frames = curves.interpolate(frames, i, curves.STEPPED)
            updates.append((track, frames))
        store.keys.commit(updates)

    def part_opacities(self, name: str, seconds: float) -> dict[str, float]:
        """What the motion's pose groups show, below what was set by hand."""
        values = self.session.motion_index(name).values("PartOpacity", seconds) if name in self.session.project.motions else {}
        posed = posed_parts(self._groups, None, seconds, sampled=values)
        known = {p["id"] for p in self.parts}
        return {**{part: value for part, value in posed.items() if part in known}, **self.session.part_overrides}

    def show(self, name: str, seconds: float, *, playing: bool, preview: dict | None = None) -> None:
        parts = self.part_opacities(name, seconds)
        model, part = self.state.model_track, self.state.part_track
        effects = {model: preview["value"]} if preview and model else {}
        direct = {self.state.parameter: preview["value"]} if preview and not (model or part) else {}
        values = self.session.pose_at(name or None, seconds, model_preview=effects, parameter_preview=direct)
        values.update({key: value for key, value in self.active_values().items() if key not in direct})
        if self.store.recorder.take:
            values.update(self.store.recorder.take.initial)
            values.update(self.store.recorder.values() or {})
        if preview and part:
            parts[part] = preview["value"]
        opacity = effects.get("Opacity", self.model_value("Opacity", name, seconds))
        self.player.set_model_opacity(opacity)
        self.paint(self.colors, self.color_tracks(name), seconds)
        self.player.set_pose(values)
        self._show_parts(parts)
        now = time.monotonic()
        if not playing or now - self._values_at >= VALUES_EVERY:
            self._values_at = now
            self.parameters.set_values(values)
            if model:
                self.readout.value = effects.get(model, self.model_value(model, name, seconds))
            elif part:
                self.readout.value = parts[part] if preview else self.part_value(part, name, seconds)
            else:
                self.readout.value = values.get(self.state.parameter, 0.0)
        if not playing and preview is None:
            self.player.set_drawables(self.multipliers())

    def _show_parts(self, opacities: dict[str, float]) -> None:
        for part in [p for p in self._parts if p not in opacities]:
            self.player.set_part_opacity(part, None)
        for part, value in opacities.items():
            if self._parts.get(part) != value:
                self.player.set_part_opacity(part, value)
        self._parts = opacities

    def multipliers(self) -> dict[str, float]:
        """What the picture multiplies the ArtMeshes' opacity with."""
        found = self.session.drawable_opacity_multipliers()
        if self.state.isolated and self.state.selection:
            chosen = set(self.state.selection)
            found = {**found, **{d["id"]: 0.0 for d in self.drawables if d["id"] not in chosen}}
        return found

    def _show_outlines(self) -> None:
        if self.player is None:
            return
        state = self.state
        if self.store.state.task != MOTION:
            self.player.set_outlines(state.selection, state.sharing or ())
        else:
            self.player.set_outlines([state.picked] if state.picked else [])

    def task_changed(self) -> None:
        self.drag_cancel()
        self.state.tool = MOVE if self.store.state.task == MOTION else PICK
        self._show_outlines()

    # ── parameters ───────────────────────────────────────────────────────────

    def filter_parameters(self) -> None:
        state = self.state
        held = self.active_values()
        state.manual_count = len(held)
        if not held:
            state.only_manual = False
        only = None
        if state.only_manual:
            only = held
        elif state.only_related and state.related:
            only = state.related
        elif state.only_keyed:
            only = self.keyed(self.store.state.animation)
        self.parameters.show(search=state.search, only=only, selected=state.parameter, related=state.related, held=held)

    def search_parameters(self, text: str) -> None:
        self.state.search = text
        self.filter_parameters()

    def toggle_filter(self, name: str) -> None:
        enabled = not getattr(self.state, name)
        for other in ("only_manual", "only_keyed", "only_related"):
            setattr(self.state, other, enabled and other == name)
        self.filter_parameters()

    def select_parameter(self, identifier: str) -> None:
        if identifier != self.state.parameter or self.state.part_track or self.state.model_track:
            self.state.part_track = self.state.model_track = ""
            self.state.parameter = identifier
            self.readout.value = self.pose(self.store.state.animation, self.store.time).get(identifier, 0.0)
            self.store.state.key = None
        self.filter_parameters()
        self.store.show_track()

    def drag_parameter(self, identifier: str, value: float) -> None:
        self.store.pause()
        self.session.preview_parameter(identifier, value, held_before=self._held_before((identifier,)))
        self._preview_values.pop(identifier, None)
        self._manual[identifier] = value
        self.readout.value = value
        if identifier != self.state.parameter or self.state.part_track or self.state.model_track:
            self.select_parameter(identifier)
        self.player.set_pose(self.pose(self.store.state.animation, self.store.time))

    def drop_parameter(self) -> None:
        self.session.commit_parameter_preview()
        self.store.changed()

    def set_parameter(self, identifier: str, value: float) -> None:
        self.hold_values({identifier: value})

    def hold_values(self, values: dict[str, float]) -> None:
        self.store.pause()

        def apply():
            self.session.set_parameters(values, held_before=self._held_before(values))
            for key in values:
                self._preview_values.pop(key, None)
            self._manual.update(values)

        self.store.edit(apply)

    def lip_sync(self, source, settings, name, parameter, closed, opened, *, create, attach, replace) -> None:
        """Authorize only the chosen range, then focus the newly authored channel."""
        store = self.store
        held = self._held_before((parameter,)) if parameter else None
        voice.write(self.session, source, settings, name, parameter, closed, opened,
                    create=create, attach=attach, replace=replace,
                    held_before=held if held and (held.manual or held.preview) else None)
        self._manual.pop(parameter, None)
        self._preview_values.pop(parameter, None)
        store.changed()
        if create:
            store.select_animation(name)
            store.state.looping = False
        if parameter:
            self.select_parameter(parameter)
        store.locate(max(settings.offset, 0.0))

    def _authored_value(self, name, seconds, identifier, displayed, effects):
        """Solve the group operation backwards so keying a held pose preserves its appearance."""
        groups = self.session.effect_groups
        value = displayed
        if "LipSync" in effects and identifier in groups["LipSync"]:
            value -= effects["LipSync"]
        if "EyeBlink" in effects and identifier in groups["EyeBlink"]:
            amount = effects["EyeBlink"]
            if abs(amount) > 1e-8:
                value /= amount
            elif abs(value) <= 1e-8:
                prior = curves.value_at(self.session.keyframes(name, identifier), "value", seconds)
                return prior if prior is not None else self.session._parameters_by_id[identifier]["default"]
            else:
                value = float("inf")
        low, high = self.limits[identifier]
        if not low - 1e-7 <= value <= high + 1e-7:
            raise ValueError(tr(f"Adjust the linked eye or lip track before keying {identifier}.",
                                f"联动轨道限制了 {identifier} 的可用范围，请先调整联动眨眼或口型。",
                                f"{identifier} のキーを追加する前に目や口の連動トラックを調整してください。"))
        return min(high, max(low, value))

    def key_manual(self, identifier: str = "") -> None:
        """Key the selected track or every manual value without dropping any unkeyed adjustments."""
        store = self.store
        name, seconds = store.state.animation, store.time
        if not name or store.state.busy:
            return
        values = {identifier: self.pose(name, seconds)[identifier]} if identifier else self.active_values()
        self.key_values(values)

    def key_values(self, values: dict[str, float]) -> None:
        store = self.store
        name, seconds = store.state.animation, store.time
        if not values or not name or store.state.busy:
            return
        store.pause()

        def apply():
            effects = model_values(self.session.project.motions[name], seconds)
            tracks = {}
            for key, value in values.items():
                raw = self._authored_value(name, seconds, key, value, effects)
                tracks[key] = curves.put(self.session.keyframes(name, key), seconds, {"value": raw})[0]
            pose = self._held_before(values)
            self.session.set_parameter_tracks(name, tracks, held_before=pose if pose.manual or pose.preview else None)
            for key in values:
                self._manual.pop(key, None)
                self._preview_values.pop(key, None)
            self.state.part_track = self.state.model_track = ""
            if self.state.parameter not in values:
                self.state.parameter = next(iter(values))
            store.state.key = curves.index_at(store.frames(), seconds)

        store.edit(apply)

    def release_parameter(self, identifier: str) -> None:
        def apply():
            self.session.release_parameter(identifier, held_before=self._held_before((identifier,)))
            self._manual.pop(identifier, None)
            self._preview_values.pop(identifier, None)

        self.store.edit(apply)

    def reset_parameters(self) -> None:
        """Forget the values set by hand; one step of the history."""
        def apply():
            pose = self._held_before({**self.session.parameter_overrides, **self.active_values()})
            self.session.clear_parameters(held_before=pose)
            self.released()
        self.store.edit(apply)

    def find_parameters(self, identifiers: list[str]) -> None:
        """What moves the clicked ArtMesh: Core tries every parameter's extremes."""
        core = getattr(self.session, "_core_model", None)
        if core is None or not identifiers:
            return
        pose = self.pose(self.store.state.animation, self.store.time)
        picked, ranking = identifiers[0], []
        for candidate in identifiers:
            ranking = [r for r in core.parameter_influence(candidate, pose) if r["id"] in self.limits]
            if ranking:
                picked = candidate
                break
        self.state.picked, self.state.related = picked, tuple(r["id"] for r in ranking)
        self._show_outlines()
        if ranking:
            self.state.search = ""
            self.select_parameter(ranking[0]["id"])
            self.store.shell.page.run_task(self.parameters.reveal, ranking[0]["id"])
        else:
            self.filter_parameters()

    # ── effects ──────────────────────────────────────────────────────────────

    def set_mirrored(self, enabled: bool) -> None:
        if enabled != self.state.mirrored:
            self.state.mirrored = enabled
            if self.player is not None:
                self.player.set_mirrored(enabled)

    def _refresh_expressions(self) -> None:
        files = {name: str(faces.preview_file(self.session, data)) if data else None
                 for name, data in self.session.project.expression_edits.items()}
        if files == self._expression_files:
            return
        self._expression_files = files
        self.state.expressions = faces.names(self.session)
        dynamics = self.state.dynamics
        self.state.dynamics = replace(dynamics, expression=look_choice(dynamics.expression, self.state.expressions))
        self.try_expression(None)

    def try_expression(self, expression: faces.Expression | None) -> None:
        """A draft uses the actual SDK. Canceling restores the committed library and expression."""
        if self.player is None:
            return
        files = dict(self._expression_files)
        choice = self.state.dynamics.expression
        if expression is not None:
            choice = "__draft__"
            while choice in self.state.expressions:
                choice += "_"
            files[choice] = str(faces.preview_file(self.session, expression.data()))
        self.player.set_expression_library(files)
        self.player.set_expression(choice or None)
        self.player.settle_expression()

    def save_expression(self, name: str, expression: faces.Expression, *, overwrite=False) -> None:
        faces.put(self.session, name, expression, replace=overwrite)
        self.store.changed()
        self.set_dynamics(replace(self.state.dynamics, expression=name))
        if self.player is not None:
            self.player.settle_expression()

    def bake_context(self):
        return (self.state.dynamics, dict(self._manual), dict(self._preview_values),
                self.state.parameter, self.state.part_track, self.state.model_track)

    def restore_bake_context(self, look):
        if look is None:
            self.released()
            self.set_dynamics(Dynamics())
        else:
            dynamics, manual, preview, self.state.parameter, self.state.part_track, self.state.model_track = look
            self._manual, self._preview_values = dict(manual), dict(preview)
            self.set_dynamics(dynamics)
            self.filter_parameters()

    def set_dynamics(self, dynamics: Dynamics) -> None:
        self.state.dynamics = dynamics
        if self.player is not None:
            self.player.set_physics(dynamics.physics)
            self.player.set_auto_blink(dynamics.blink)
            self.player.set_auto_breath(dynamics.breath)
            self.player.set_expression(dynamics.expression or None)
            self._run_player()

    # ── ArtMeshes ────────────────────────────────────────────────────────────

    @property
    def drawables(self) -> list[dict]:
        return (self.session.mesh_data or {}).get("drawables", [])

    @property
    def parts(self) -> list[dict]:
        return (self.session.mesh_data or {}).get("parts", [])

    def select(self, identifiers: Iterable[str], *, region: dict | None = None, record: bool = True) -> None:
        state = self.state
        chosen = tuple(dict.fromkeys(identifiers))
        if chosen == state.selection:
            return
        state.selection, self.region, state.sharing = chosen, region, None
        if (first := next((d for d in self.drawables if chosen and d["id"] == chosen[0]), None)) is not None:
            self.look.state.texture = first["texture_index"]
        if record:
            self.selections.record((chosen, None))
        self._show_outlines()
        if state.isolated and self.player is not None:
            self.player.set_drawables(self.multipliers())
        if state.shared:
            self.store.shell.page.run_task(self._find_sharing)

    def toggle_selected(self, identifier: str) -> None:
        self.select(combine_selection(self.state.selection, [identifier], "toggle"))

    def undo_selection(self) -> None:
        if (previous := self.selections.undo()) is not None:
            self.select(previous[0], record=False)
        self.state.view += 1

    def redo_selection(self) -> None:
        if (following := self.selections.redo()) is not None:
            self.select(following[0], record=False)
        self.state.view += 1

    def mesh(self, pose: dict[str, float] | None = None) -> dict:
        """The ArtMeshes at the playhead, or in ``pose`` when effects moved the model further."""
        name, seconds = self.store.state.animation, self.store.time
        return self.session.exact_pose_mesh(pose or self.pose(name, seconds), self.part_opacities(name, seconds), self.multipliers())

    def displayed_pose(self) -> dict[str, float]:
        """Freeze the last rendered effects along with the pose for picking and stills."""
        pose = self.pose(self.store.state.animation, self.store.time)
        if self.player is not None and self.state.dynamics.active:
            pose.update(self.player.state.get("values") or {})
        return pose

    def scene(self) -> SelectionScene:
        """The ArtMeshes as they lie in the shown pose."""
        snapshot = self.mesh(self.displayed_pose())
        return SelectionScene(snapshot, self.session.texture_paths, alpha_cache=self._alpha_cache)

    def canvas_point(self, px: float, py: float) -> tuple[float, float]:
        """A position in the stage as a pixel of the model's canvas."""
        store = self.store
        x, y = store.stage.point(px, py)
        view = store.view
        x, y = (x - view.x) / view.zoom, (y - view.y) / view.zoom
        if self.state.mirrored:
            x = -x
        width, height = store.player.width, store.player.height
        canvas = self.session.mesh_data["canvas"]
        scale = min(width / canvas["width"], height / canvas["height"])
        return canvas["width"] / 2 + x * width / 2 / scale, canvas["height"] / 2 - y * height / 2 / scale

    def stage_point(self, x: float, y: float) -> tuple[float, float]:
        """Inverse of canvas_point, including the fitted stage and mirror."""
        stage, view = self.store.stage, self.store.view
        width, height = self.player.width, self.player.height
        canvas = self.session.mesh_data["canvas"]
        scale = min(width / canvas["width"], height / canvas["height"])
        sx = (x - canvas["width"] / 2) * scale * 2 / width
        sy = (canvas["height"] / 2 - y) * scale * 2 / height
        w, h = stage.shown
        return ((stage.width + ((-sx if self.state.mirrored else sx) * view.zoom + view.x) * w) / 2,
                (stage.height - (sy * view.zoom + view.y) * h) / 2)

    def focus_points(self):
        state = self.state
        selected = set(state.selection)
        if self.store.state.task == MOTION and state.picked:
            selected = {state.picked}
        if not selected:
            return []
        # Use the posed vertices, even for selected layers hidden by a mask.
        xs, ys = [], []
        for row in self.mesh(self.displayed_pose())["drawables"]:
            if row["id"] in selected:
                for x, y in row["vertices"]:
                    xs.append(x)
                    ys.append(y)
        if not xs:
            return []
        return [self.store.stage.point(*self.stage_point(x, y)) for x, y in ((min(xs), min(ys)), (max(xs), max(ys)))]

    def drag_start(self, x: float, y: float) -> bool:
        """True takes the drag; otherwise it moves the view."""
        if self.state.tool == POSE:
            return self.posing.begin(x, y)
        if self.state.tool != BOX:
            return False
        self._box.begin(x, y)
        return True

    def drag_move(self, x: float, y: float) -> None:
        if self.state.tool == POSE:
            self.posing.move(x, y)
        elif self.state.tool == BOX:
            self._box.reach(x, y)

    def drag_cancel(self) -> None:
        self.posing.cancel()
        if self.state.tool == BOX:
            self._box.finish()

    def drag_end(self) -> None:
        if self.state.tool == POSE:
            self.posing.end()
        elif self.state.tool == BOX and (corners := self._box.finish()) is not None:
            self.box(*corners)

    def click(self, px: float, py: float) -> None:
        state = self.state
        picking = self.store.state.task != MOTION
        if self.store.stage is None or (picking and state.tool == MOVE):
            return
        found = self.scene().hit_point(self.canvas_point(px, py))
        if not picking:
            self.store.pause()
            self.find_parameters(found)
            return
        if not found:
            if not state.adding:
                self.select(())
            return
        self._pick(self._clicks.pick((px, py), found))

    def _pick(self, identifier: str) -> None:
        self.select(combine_selection(self.state.selection, [identifier], "toggle" if self.state.adding else "replace"))

    def box(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        (x0, y0), (x1, y1) = self.canvas_point(*start), self.canvas_point(*end)
        region = {"coordinate_space": "canvas-pixels-y-down", "x": min(x0, x1), "y": min(y0, y1),
                  "width": abs(x1 - x0), "height": abs(y1 - y0)}
        found = self.scene().hit_region(region)
        adding = self.state.adding
        self.select(combine_selection(self.state.selection, found, "add" if adding else "replace"),
                    region=None if adding else region)

    def toggle_adding(self) -> None:
        self.state.adding = not self.state.adding

    def set_tool(self, tool: str) -> None:
        self.drag_cancel()
        if self.state.tool == POSE and tool != POSE:
            self.state.picked, self.state.related, self.state.only_related = "", (), False
            self._show_outlines()
            self.filter_parameters()
        if tool == POSE:
            self.store.set_task(MOTION)
            self.store.pause()
            self.select_parameter(self.state.parameter)
            self.state.tool = POSE
            return
        self.state.tool = tool
        if tool != MOVE and self.store.state.task == MOTION:
            self.store.set_task(PARTS)
            self.state.tool = tool

    def hidden(self) -> tuple[str, ...]:
        return tuple(i for i, shown in self.session.drawable_visibility_overrides.items() if not shown)

    def toggle_visible(self, identifiers: Iterable[str]) -> None:
        """Hide these ArtMeshes, or show them when all are hidden."""
        identifiers = tuple(identifiers)
        if identifiers:
            hidden = set(self.hidden())
            self._hidden_before = ()
            self.store.edit(self.session.set_drawable_visibility, identifiers, hidden.issuperset(identifiers))

    def toggle_all_visible(self) -> None:
        """Show everything hidden; the next call hides the same again."""
        if hidden := self.hidden():
            self._hidden_before = hidden
            self.store.edit(self.session.set_drawable_visibility, hidden, True)
        elif self._hidden_before:
            self.store.edit(self.session.set_drawable_visibility, self._hidden_before, False)

    def toggle_isolated(self) -> None:
        self.state.isolated = not self.state.isolated
        if self.player is not None:
            self.player.set_drawables(self.multipliers())

    def opacity(self, identifier: str) -> float:
        return float(self.session.drawable_opacity_overrides.get(identifier, 1.0))

    def set_opacity(self, value: float) -> None:
        if self.state.selection:
            self.store.edit(self.session.set_drawable_opacity, self.state.selection, value)

    def set_part_opacity(self, part: str, value: float) -> None:
        self.store.edit(self.session.set_part_opacity, part, value)

    # ── ArtMeshes on the same texture pixels ─────────────────────────────────

    def toggle_shared(self) -> None:
        self.state.shared = not self.state.shared
        self.state.sharing = None
        self._show_outlines()
        if self.state.shared:
            self.store.shell.page.run_task(self._find_sharing)

    async def _find_sharing(self) -> None:
        self._sharing_job += 1
        job, chosen = self._sharing_job, self.state.selection
        if not chosen:
            return
        drawables = [{"id": d["id"], "texture_index": d["texture_index"], "uvs": d["uvs"], "indices": d["indices"]}
                     for d in self.drawables]

        def check():
            import cv2

            return selection_uv_constraints(cv2, drawables, list(chosen), self.session.texture_sizes,
                                            cancelled=lambda: job != self._sharing_job)[1]

        try:
            shared = await asyncio.to_thread(check)
        except InterruptedError:
            return
        except (ValueError, RuntimeError) as exc:
            self.store.refused(str(exc))
            return
        if job == self._sharing_job and self.state.shared:
            self.state.sharing = tuple(dict.fromkeys(s["unselected_id"] for s in shared))
            self._show_outlines()

    def include_shared(self) -> None:
        self.select((*self.state.selection, *(self.state.sharing or ())))

    # ── the texture beside the model ─────────────────────────────────────────

    def sheet(self) -> Sheet:
        index, sizes = self.look.texture, self.session.texture_sizes
        key = index, self.state.selection, self.state.sharing, self.store.state.revision
        if self._sheet[0] != key:
            def lines(identifiers) -> tuple:
                wanted = set(identifiers)
                return tuple(line for d in self.drawables if d["id"] in wanted and d["texture_index"] == index for line in mesh_lines(d))

            self._sheet = key, Sheet(tuple(f"#{i}" for i in range(len(sizes))), index, *sizes[index],
                                     lines(self.state.selection), lines(self.state.sharing or ()))
        return self._sheet[1]

    def sheet_data(self) -> tuple[object, bytes]:
        data = self.session._texture_data[self.look.texture]
        return (self.look.texture, id(data)), data

    def show_page(self, index: int) -> None:
        self.look.state.texture = index
        self.state.view += 1

    def click_sheet(self, x: float, y: float) -> None:
        index = self.look.texture
        found = meshes_at(x, y, (d for d in self.drawables if d["texture_index"] == index))
        if found:
            self._pick(self._sheet_clicks.pick((x, y), found))
        elif not self.state.adding:
            self.select(())

    # ── textures ─────────────────────────────────────────────────────────────

    def _show_textures(self) -> None:
        """Send the pages that changed since the player last got them."""
        data = self.session._texture_data
        for index, page in enumerate(data):
            if page is not self._shown_textures[index]:
                if page != self._shown_textures[index] and self.player is not None:
                    self.player.replace_texture(index, self.session.texture_paths[index])
                self._shown_textures[index] = page
                self._stamps[index] = _stamp(self.session.texture_paths[index])

    def watch(self) -> None:
        """Take over textures that a painting program saved into the working copy, and notice edited PSDs."""
        self.look.watch()
        for index, path in enumerate(self.session.texture_paths):
            stamp = _stamp(path)
            if stamp == self._stamps[index]:
                self._attempts.pop(index, None)
                continue
            if self._attempts.get(index, (None,))[0] != stamp:
                self._attempts[index] = (stamp, 0)  # still being written: look again next time
                continue
            try:
                accepted = self.session.accept_texture_change(index)
            except (OSError, ValueError, RuntimeError) as exc:
                tries = self._attempts[index][1] + 1
                self._attempts[index] = (stamp, tries)
                if tries >= 4:
                    self.session.restore_texture(index)
                    self._stamps[index] = _stamp(path)
                    self._attempts.pop(index)
                    self.store.refused(str(exc))
                continue
            self._stamps[index] = stamp
            self._attempts.pop(index)
            if accepted:
                self.store.changed()
                self.store.shell.notify("success", tr("Texture reloaded", "贴图已重新载入", "テクスチャを再読み込みしました"), path.name)

    # ── exporting the animation ──────────────────────────────────────────────

    async def export_animation(self, target: Path | None, options, *, keep_view: bool, progress, cancelled,
                               on_frame=None, motion_name: str | None = None, samples=None, observe=None, guides=False, scrub=None,
                               composition=None) -> Path | Image.Image | animation_render.FrameStream:
        """Posed frame by frame from the keys, so the file does not depend on playback."""
        animation = self.store.state.animation if motion_name is None else motion_name
        dynamics = Dynamics(expression=self.state.dynamics.expression) if guides else self.state.dynamics
        fixed = self.active_values() if options.include_manual else {}
        snapshot = None
        if composition is not None:
            dynamics = Dynamics()
        elif options.format == "pose":
            snapshot = dict(options.pose_values) or self.displayed_pose()
            dynamics = Dynamics()  # the snapshot already contains the effects
        copy = EditorLive2D(self.runtime_model, width=options.width, height=options.height, pixel_ratio=1,
                            motion=None, mirrored=self.state.mirrored, auto_blink=dynamics.blink, auto_breath=dynamics.breath,
                            extra_expressions={name: path for name, path in self._expression_files.items() if path},
                            physics=dynamics.physics)
        look: list[tuple] = [("drawables", self.multipliers())]
        if dynamics.physics and self._rig:
            import json
            look.append(("physics_rig", json.dumps(self._rig, allow_nan=False)))
        if dynamics.expression:
            look.extend([("expression", dynamics.expression), ("settle_expression",)])
        view, shot = self.store.camera.export_view(animation, enabled=keep_view, still=guides or options.format == "pose")
        if view:
            look.append(("view", *view))

        palette, colors = self.colors, self.color_tracks(animation)

        def pose(seconds: float) -> list[tuple]:
            parts = self.part_opacities(animation, seconds)
            if composition is not None:
                values = composition(seconds)
            else:
                values = snapshot if snapshot is not None else {**self.session.pose_at(animation or None, seconds), **fixed}
            return [*([("view", *shot.at(seconds))] if shot else []),
                    *([("swatches", live2d_colors.values(palette, colors, seconds))] if palette or colors else []),
                    ("pose", values), ("model_opacity", self.model_value("Opacity", animation, seconds)),
                    *(("part", part, value) for part, value in parts.items())]

        async def settle(session, times, step: float) -> None:
            # Settle physics on the initial pose, then play through once before the loop.
            warmup_step = max(step, 1 / 120)
            warmup = round(SETTLE_SECONDS / warmup_step)
            total = warmup + len(times) - 1
            for i in range(total):
                if cancelled():
                    raise InterruptedError
                delta, seconds = (warmup_step, times[0]) if i < warmup else (step, times[i - warmup + 1])
                await animation_render.checked_frame(session, delta, *pose(seconds))
                progress(0.4 * (i + 1) / total)

        def rendered(part: float) -> None:
            progress(0.4 + 0.6 * part if dynamics.physics else part)

        return await animation_render.export_poses(
            copy, target, options, pose, look, settle=settle if dynamics.physics else None,
            animate=dynamics.blink or dynamics.breath, origin=str(self.session.source_path), progress=rendered, cancelled=cancelled,
            on_frame=on_frame, duration=self.duration(animation), samples=samples, observe=observe, scrub=scrub)


def _stamp(path: Path):
    try:
        found = path.stat()
        return found.st_mtime_ns, found.st_size, found.st_ino
    except OSError:
        return None
