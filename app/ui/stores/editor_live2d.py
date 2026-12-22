"""A Live2D model in the editor: parameters, ArtMeshes, skins and textures.

``Live2DEditorSession`` holds the edited copy.  The player shows its poses
through ``set_pose``, so physics, blinking and expressions can act on top.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import flet as ft

from ...core import animation_render
from ...i18n import tr
from ...live2d import EditorLive2D
from ...presentation import curves
from ...presentation.sheet import Cycle, Sheet, mesh_lines, meshes_at
from ...studio.live2d_editor_session import Live2DEditorSession
from ...studio.live2d_pose import pose_groups, posed_parts
from ...studio.live2d_selection import SelectionScene, combine_selection
from ...studio.psd_selection import selection_uv_constraints
from ...studio.selection_history import SelectionHistory
from ..components.box_overlay import BoxOverlay
from ..components.curve_editor import Track
from ..components.parameter_list import ParameterList
from .appearance import Appearance
from .tasks import MOTION, PARTS, TASKS

_log = logging.getLogger(__name__)

MOVE, PICK, BOX = "move", "pick", "box"
SHORTCUT_TABS = ("tab_1", "tab_2", "tab_3")
VALUES_EVERY = 0.15  # seconds between two updates of the parameter list while playing
SETTLE_SECONDS = 1.5  # physics hang still on the first pose before an export begins


@dataclass(frozen=True)
class Dynamics:
    """Effects on top of the keyed pose; preview and export only, never saved."""

    physics: bool = False
    blink: bool = False
    breath: bool = False
    expression: str = ""

    @property
    def active(self) -> bool:
        return self.physics or self.blink or self.breath or bool(self.expression)


@ft.observable
@dataclass
class Live2DState:
    parameter: str = ""
    search: str = ""
    only_keyed: bool = False
    only_related: bool = False
    related: tuple[str, ...] = ()  # the parameters that move the clicked ArtMesh
    picked: str = ""  # that ArtMesh
    tool: str = MOVE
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
        self.player: EditorLive2D | None = None
        self.manual = False  # the user moved a slider: show those values instead of the animation
        self.region: dict | None = None  # the box the selection came from, while it still describes it
        self.selections = SelectionHistory()
        self.look = Appearance(self)
        self._alpha_cache: dict = {}
        self._values_at = 0.0
        self._groups = pose_groups(self.session.root, self.session.original_document)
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

    def undo(self) -> None:
        self.session.undo()
        self.manual = bool(self.session.parameter_overrides)

    def redo(self) -> None:
        self.session.redo()
        self.manual = bool(self.session.parameter_overrides)

    def save_copy(self, target: Path) -> str:
        for index in range(len(self.session.texture_paths)):  # a painting program may have saved just now
            self.session.accept_texture_change(index)
        return self.session.save_copy(target)["model_path"]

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
        if action in SHORTCUT_TABS:
            self.store.set_task(TASKS[SHORTCUT_TABS.index(action)])
        elif action in known and (self.store.state.task != MOTION or action.startswith("tool_")):
            known[action]()

    def animations(self) -> dict[str, str]:
        """Name → label of the motions that can be edited."""
        return {m["name"]: m["label"] for m in self.session.motion_catalog() if m["editable"]}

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
        identifier = self.state.parameter
        return Track(identifier, self.names[identifier], ("value",), self.limits[identifier]) if identifier else None

    def frames(self, name: str, track: Track) -> list[dict]:
        return self.session.keyframes(name, track.key)

    def set_frames(self, name: str, track: Track, frames: list[dict]) -> None:
        self.session.set_keyframes(name, track.key, frames)

    def values(self, name: str, track: Track, seconds: float) -> dict[str, float]:
        return {"value": self.pose(name, seconds)[track.key]}

    def released(self) -> None:
        """The playhead moves: the animation's values show again."""
        self.manual = False

    def refreshed(self) -> None:
        if not self.state.parameter:
            keyed = self.keyed(self.store.state.animation)
            self.state.parameter = (keyed or tuple(self.limits) or ("",))[0]
        known = {d["id"] for d in self.drawables}
        if any(i not in known for i in self.state.selection):
            self.select([i for i in self.state.selection if i in known])
        self.filter_parameters()
        self._show_textures()

    # ── the player ───────────────────────────────────────────────────────────

    def make_player(self, **options) -> EditorLive2D:
        dynamics = self.state.dynamics
        self.player = EditorLive2D(self.session.model_path, motion=None, mouse_tracking=False, auto_blink=dynamics.blink,
                                   auto_breath=dynamics.breath, physics=dynamics.physics, **options)
        self._parts = {}
        self.filter_parameters()
        return self.player

    def player_ready(self, info: dict) -> None:
        self.state.expressions = tuple(info.get("expressions") or ())
        if self.state.dynamics.expression:  # a player of another size took over
            self.player.set_expression(self.state.dynamics.expression)
        self._show_outlines()
        self._run_player()

    def _run_player(self) -> None:
        """Without effects a still model needs no frames."""
        if self.player is not None:
            if self.state.dynamics.active:
                self.player.play()
            else:
                self.player.pause()

    def pose(self, name: str, seconds: float) -> dict[str, float]:
        return self.session.pose_at(name or None, seconds, overrides=self.manual)

    def part_opacities(self, name: str, seconds: float) -> dict[str, float]:
        """What the motion's pose groups show, below what was set by hand."""
        posed = posed_parts(self._groups, self.session.project.motions.get(name), seconds) if self._groups else {}
        known = {p["id"] for p in self.parts}
        return {**{part: value for part, value in posed.items() if part in known}, **self.session.part_overrides}

    def show(self, name: str, seconds: float, *, playing: bool) -> None:
        values = self.pose(name, seconds)
        self.player.set_pose(values)
        self._show_parts(self.part_opacities(name, seconds))
        now = time.monotonic()
        if not playing or now - self._values_at >= VALUES_EVERY:
            self._values_at = now
            self.parameters.set_values(values)
        if not playing:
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
        self.state.tool = MOVE if self.store.state.task == MOTION else PICK
        self._show_outlines()

    # ── parameters ───────────────────────────────────────────────────────────

    def filter_parameters(self) -> None:
        state = self.state
        only = None
        if state.only_related and state.related:
            only = state.related
        elif state.only_keyed:
            only = self.keyed(self.store.state.animation)
        self.parameters.show(search=state.search, only=only, selected=state.parameter, related=state.related)

    def search_parameters(self, text: str) -> None:
        self.state.search = text
        self.filter_parameters()

    def toggle_filter(self, name: str) -> None:
        setattr(self.state, name, not getattr(self.state, name))
        self.filter_parameters()

    def select_parameter(self, identifier: str) -> None:
        if identifier != self.state.parameter:
            self.state.parameter = identifier
            self.store.state.key = None
        self.filter_parameters()
        self.store.show_track()

    def drag_parameter(self, identifier: str, value: float) -> None:
        self.store.pause()
        self.session.preview_parameter(identifier, value)
        self.manual = True
        if identifier != self.state.parameter:
            self.select_parameter(identifier)
        self.player.set_pose(self.pose(self.store.state.animation, self.store.time))

    def drop_parameter(self) -> None:
        self.session.commit_parameter_preview()
        self.store.changed()

    def set_parameter(self, identifier: str, value: float) -> None:
        self.store.pause()
        self.manual = True
        self.store.edit(self.session.set_parameter, identifier, value)

    def reset_parameters(self) -> None:
        """Forget the values set by hand; one step of the history."""
        self.manual = False
        self.store.edit(self.session._record_pose, self.session.parameter_overrides.clear)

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

    def scene(self) -> SelectionScene:
        """The ArtMeshes as they lie in the shown pose."""
        store = self.store
        pose = self.pose(store.state.animation, store.time)
        if self.player is not None and self.state.dynamics.active:
            pose = {**pose, **(self.player.state.get("values") or {})}
        snapshot = self.mesh(pose)
        return SelectionScene(snapshot, self.session.texture_paths, alpha_cache=self._alpha_cache)

    def canvas_point(self, px: float, py: float) -> tuple[float, float]:
        """A position in the stage as a pixel of the model's canvas."""
        store = self.store
        x, y = store.stage.point(px, py)
        view = store.view
        x, y = (x - view.x) / view.zoom, (y - view.y) / view.zoom
        width, height = store.player.width, store.player.height
        canvas = self.session.mesh_data["canvas"]
        scale = min(width / canvas["width"], height / canvas["height"])
        return canvas["width"] / 2 + x * width / 2 / scale, canvas["height"] / 2 - y * height / 2 / scale

    def drag_start(self, x: float, y: float) -> bool:
        """True takes the drag; otherwise it moves the view."""
        if self.state.tool != BOX:
            return False
        self._box.begin(x, y)
        return True

    def drag_move(self, x: float, y: float) -> None:
        self._box.reach(x, y)

    def drag_end(self) -> None:
        if (corners := self._box.finish()) is not None:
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

    async def export_animation(self, target: Path, options, *, keep_view: bool, progress, cancelled) -> Path:
        """Posed frame by frame from the keys, so the file does not depend on playback."""
        animation, dynamics = self.store.state.animation, self.state.dynamics
        copy = EditorLive2D(self.session.model_path, width=options.width, height=options.height, pixel_ratio=1,
                            motion=None, auto_blink=dynamics.blink, auto_breath=dynamics.breath, physics=dynamics.physics)
        look: list[tuple] = [("drawables", self.multipliers())]
        if dynamics.expression:
            look.append(("expression", dynamics.expression))
        if keep_view and self.player._view_transform:
            look.append(("view", *self.player._view_transform))

        def pose(seconds: float) -> list[tuple]:
            parts = self.part_opacities(animation, seconds)
            return [("pose", self.session.pose_at(animation or None, seconds, overrides=not animation)),
                    *(("part", part, value) for part, value in parts.items())]

        async def settle(session, times, step: float) -> None:
            if dynamics.active:  # hang still, then once through, so that a loop has no seam
                for _ in range(round(SETTLE_SECONDS / step)):
                    await session.frame(step, *pose(times[0]))
                for seconds in times[1:]:
                    await session.frame(step, *pose(seconds))

        return await animation_render.export_poses(copy, target, options, pose, look, settle=settle, progress=progress,
                                                   cancelled=cancelled)


def _stamp(path: Path):
    try:
        found = path.stat()
        return found.st_mtime_ns, found.st_size, found.st_ino
    except OSError:
        return None
