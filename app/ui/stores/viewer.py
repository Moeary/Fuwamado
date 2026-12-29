"""The model being previewed: its player, playback and view.

The player lives here rather than in a component, so re-rendering a page never
restarts it.  Leaving the preview page unmounts it, which ends its renderer
process and frees the memory; flet-anim restores the look on return.
"""
from __future__ import annotations

import asyncio
import logging
import random
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import flet as ft
import flet_anim as anim

from ...bootstrap import temp_dir
from ...config import app_config
from ...core import animation_batch, animation_render, reactions, spine_mix
from ...core.loading import load_model, old_family
from ...core.models import IMAGE, LIVE2D, SPINE
from ...core.schemes import Scheme, Schemes
from ...core.sources import Item, Source, SourceError, open_source
from ...i18n import current_language, tr
from ...live2d import EditorLive2D
from ...paths import app_data_dir
from ...presentation import motions, playback_memory
from ...presentation.playback import LivePlayback, SpinePlayback, look_choice, restore_range
from ...presentation.viewport import Viewport
from ...spine import EditorSpine
from ...studio import camera, live2d_colors
from ..components.parameter_list import ParameterList
from ..components.timeline import timeline
from .stage import StageStore, runtime_message

_log = logging.getLogger(__name__)

EMPTY, LOADING, READY, FAILED = "empty", "loading", "ready", "failed"
EFFECTS = ("follow_pointer", "react_to_clicks", "auto_blink", "auto_breath", "physics")  # settings that act on the player


@dataclass(frozen=True)
class Fired:
    index: int | None
    motion: str
    time: float
    name: str
    values: tuple[tuple[str, str], ...]


@ft.observable
@dataclass
class EventLog:
    rows: tuple[Fired, ...] = ()


@ft.observable
@dataclass
class ViewerState:
    phase: str = EMPTY
    path: str = ""
    origin: str = ""  # the model this is: ``path``, or what the shown edited copy was made from
    edited: bool = False  # it shows the editor's present state
    name: str = ""
    kind: str = ""
    version: str = ""
    error: str = ""
    needs_live2d: bool = False  # the error is a missing Live2D runtime, which the user can install
    player: int = 0  # raised when ``ViewerStore.player`` is another one
    actions: tuple[anim.Action, ...] = ()
    titles: tuple[motions.Title, ...] = ()  # readable names of the actions
    action_search: str = ""
    searching_actions: bool = False
    action: int | None = None
    skins: tuple[str, ...] = ()
    layers: tuple[str, ...] = ()
    mixer: tuple[spine_mix.Overlay, ...] = ()
    camera_active: bool = False
    paused: bool = False
    speed: float = 1.0
    mirrored: bool = False
    play_range: tuple[float, float] | None = None
    play_mode: str = "repeat"
    playlist: tuple[int, ...] = ()
    effects: frozenset[str] = frozenset(EFFECTS)
    backdrop: str = "theme"
    tab: str = "actions"
    zoom: int = 100  # percent, for the label
    stretch: float = 1.0  # enlarges the picture after the stage grew; a player cannot change its size
    problems: tuple[str, ...] = ()
    items: tuple[Item, ...] = ()  # what the opened package, archive or folder holds
    source: str = ""  # its path
    temporary: bool = False  # the items are in a disposable folder
    exporting: float | None = None  # the animation export, 0–1
    held: int = 0  # Live2D parameters set by hand
    parameter_search: str = ""
    only_held: bool = False
    schemes: tuple[Scheme, ...] = ()  # saved for this model


def react(player, actions: tuple[anim.Action, ...], action: int | None, hit: dict,
          dispatcher: reactions.Dispatcher | None = None) -> bool:
    """Answer a click on the model with a motion made for it, if it has one; then ``action`` goes on."""
    selected = dispatcher.choose(hit, actions) if dispatcher else None
    if selected == -1:
        return False
    if selected is None:
        if not (hit.get("drawables") or hit.get("slot")):
            return False
        places = [*hit.get("areas", ()), *hit.get("boxes", ()), *filter(None, (hit.get("slot"), hit.get("bone")))]
        fitting = motions.answers(actions, places, action)
    else:
        fitting = (selected,)
    if fitting:
        motion = actions[random.choice(fitting)].motion
        player.play_once(*(motion if isinstance(motion, tuple) else (motion,)), then=actions[action].motion if action is not None else None)
    return bool(fitting)


class Carried(NamedTuple):
    """What a model goes on with when it moves between the preview and the editor."""

    motion: str  # the action's key
    view: Viewport
    skin: str | tuple[str, ...] = ""  # Spine
    live: LivePlayback | None = None
    spine: SpinePlayback | None = None
    queue: tuple[str, tuple[str, ...]] | None = None
    cameras: dict[str, camera.Track] | None = None
    clicks: reactions.Profile | None = None


@dataclass
class Panels:
    """flet-anim's own controls for one player; made once per player and kept while it lives."""

    timeline: anim.AnimationTimeline
    look: anim.SkinSelector
    parameters: ParameterList | None  # of a Live2D model, once it told its parameters
    structure: anim.ModelInspector


class ViewerStore(StageStore):
    def __init__(self, shell):
        super().__init__()
        self.shell = shell
        self.state = ViewerState(backdrop=app_config.get("backdrop"), effects=frozenset(e for e in EFFECTS if app_config.get(e)))
        self.log = EventLog()
        self.schemes = Schemes(app_data_dir() / "schemes.json", self._database)
        self.reactions = reactions.Dispatcher()
        self.hit_options = self.last_hit = ()
        self.held: dict[str, float] = {}
        self._carried: Carried | None = None
        self.cameras: dict[str, camera.Track] = {}
        self.colors, self.color_tracks = (), {}
        self._dress: Callable | None = None  # gives a player the look of an edited model
        self.panels: Panels | None = None
        self._generation = 0
        self._source: Source | None = None
        self._cancel_export = False
        self._library_id = None
        self._remembered = None

    # ── opening ──────────────────────────────────────────────────────────────

    async def open_source(self, path: str | Path, *, carried: Carried | None = None) -> None:
        """Show a model, picture, folder, package or archive; the first thing in it is shown."""
        self._generation += 1
        generation = self._generation
        self._drop_player()
        state = self.state
        self.preparing(str(path), Path(path).name)
        state.items = ()
        try:
            source = await asyncio.to_thread(open_source, path, temp_dir())
        except Exception as exc:
            if not isinstance(exc, (SourceError, OSError)):
                _log.exception("Could not open %s", path)
            if generation == self._generation:
                state.error, state.phase = str(exc) or type(exc).__name__, FAILED
            return
        if generation != self._generation:
            await asyncio.to_thread(source.dispose)
            return
        old, self._source = self._source, source
        state.items, state.source, state.temporary = source.items, str(source.path), source.temporary
        first = next((i for i in source.items if i.path == source.path), source.items[0])
        await self.show(first, carried=carried)
        if old is not None:
            await asyncio.to_thread(old.dispose)

    async def show(self, item: Item, *, carried: Carried | None = None) -> None:
        if item.kind != IMAGE:
            entry = self.shell.library.entry(item.path) if self._database() else None
            await self.open(item.path, entry.title if entry else item.name, carried=carried)
            return
        self._generation += 1
        self._drop_player()
        state = self.state
        self.preparing(str(item.path), item.name)
        state.kind = IMAGE
        state.phase = READY

    async def copy_to_library(self):
        source = self._source
        path = Path(self.state.path)
        within = source.root if source and any(item.path == path for item in source.items) else None
        self.remember()
        options = playback_memory.capture(self.state, self.current_look()) if app_config.get("remember_playback") else None
        await self.shell.library.copy_models(str(path), within, options)

    async def save_source(self, folder: Path) -> Path:
        """Copy what a package or archive holds to a folder that stays."""
        target = folder / animation_render.safe_name(Path(self.state.source).stem)
        number = 1
        while target.exists():
            number += 1
            target = folder / f"{animation_render.safe_name(Path(self.state.source).stem)} {number}"
        await asyncio.to_thread(shutil.copytree, self._source.root, target)
        return target

    def leave_source(self, path: str, name: str) -> None:
        """Something is about to be shown that is not ready yet."""
        self._generation += 1
        self._drop_player()
        self.preparing(path, name)
        if len(self.state.items) > 1 and path not in {str(i.path) for i in self.state.items}:
            self.state.items, self.state.source, self.state.temporary = (), "", False

    def live_playback(self) -> LivePlayback | None:
        """Capture before leaving the page clears the mounted player's state."""
        if self.state.kind != LIVE2D or self.player is None or self.state.phase != READY:
            return None
        state = self.state
        expression = self.current_look()
        # A one-shot click reaction has a different clock from the looping selection.
        seconds = 0.0 if self.player.state.get("return_to") else self.playhead
        return LivePlayback(seconds, state.speed, self.player.paused, expression or "",
                            "physics" in state.effects, "auto_blink" in state.effects, "auto_breath" in state.effects,
                            tuple(self.held.items()), state.mirrored, state.play_range, state.play_mode != "once", self.colors)

    def spine_playback(self) -> SpinePlayback | None:
        state = self.state
        if state.kind != SPINE or self.player is None or state.phase != READY:
            return None
        seconds = 0.0 if self.player.state.get("return_to") else self.playhead
        return SpinePlayback(seconds, state.speed, self.player.paused, state.mirrored, state.play_range,
                             state.play_mode != "once", state.action is None, state.mixer)

    def adopt(self, motion: str, view: Viewport, skin: str | tuple[str, ...] = "", live: LivePlayback | None = None,
              spine: SpinePlayback | None = None, queue: tuple[str, tuple[str, ...]] | None = None,
              cameras: dict[str, camera.Track] | None = None, clicks: reactions.Profile | None = None) -> None:
        """Go on with the motion and view the same model has in the editor."""
        if self.player is None or not self.player.frames_rendered:
            self._carried = Carried(motion, view, skin, live, spine, queue, cameras, clicks)
            return
        state = self.state
        if cameras is not None:
            changed = self.cameras != cameras
            self.cameras = cameras
            self.set_camera(bool(cameras), force=changed)
        if queue:
            state.play_mode, ordered = queue
            indexes = {a.key: a.index for a in state.actions}
            state.playlist = tuple(dict.fromkeys(indexes[k] for k in ordered if k in indexes))
        action = next((a for a in state.actions if a.key == motion), None)
        incoming = live if state.kind == LIVE2D else spine
        if spine and spine.setup and isinstance(self.player, EditorSpine):
            self.player.setup_pose()
            state.action = None
            self.clear_range()
        elif action is not None and (action.index != state.action or incoming is not None):
            self.play_action(action.index)
        self._wear(skin)
        if spine and state.kind == SPINE:
            self.set_mixer(spine.mixer)
        self._show(view)
        if live is not None and state.kind == LIVE2D:
            for name, on in (("physics", live.physics), ("auto_blink", live.blink), ("auto_breath", live.breath)):
                if on != (name in state.effects):
                    state.effects = state.effects ^ {name}
                    getattr(self.player, f"set_{name}")(on)
            self._set_look(dict(live.parameters), live.expression)
            if live.colors is not None:
                self.set_colors(live.colors, dict(live.color_tracks) if live.color_tracks is not None else self.color_tracks)
        if incoming is not None:
            self.set_speed(incoming.speed)
            if incoming.mirrored != state.mirrored:
                self.toggle_mirror()
            if not incoming.looping:
                state.play_mode = "once"
            elif state.play_mode == "once":
                state.play_mode = "repeat"
            if action is not None and action.duration:
                state.play_range = restore_range(incoming.play_range, action.duration)
                self._apply_window()
                if incoming.seconds > 0:
                    self.player.seek(min(incoming.seconds, max(0, action.duration - 1e-5)))
            if incoming.paused:
                self.player.pause()
            else:
                self.player.resume()
            state.paused = incoming.paused

    @StageStore.view.getter
    def view(self) -> Viewport:
        if self.player is not None and self.state.camera_active:
            if view := self.player.state.get("camera_view"):
                return Viewport(*view)
        return self._view

    def set_camera(self, active, *, force=False):
        if self.player is None:
            return
        active = bool(active and self.cameras)
        if force or self.state.camera_active != active:
            view = self.view
            self.state.camera_active = active
            self.player.set_cameras(self.cameras if active else {})
            if not active:
                self._show(view)

    def _adjust(self, view: Viewport) -> None:
        self.set_camera(False)
        super()._adjust(view)

    def set_mixer(self, layers) -> None:
        state = self.state
        active = spine_mix.restore(layers, {action.motion for action in state.actions}, state.version)
        if state.mixer != active:
            state.mixer = active
            if self.player is not None:
                self.player.set_mixer(active)

    def current_look(self) -> str | tuple[str, ...]:
        if self.state.layers:
            return self.state.layers
        if self.panels:
            return self.panels.look.selection or ""
        if self.player:
            return look_choice(self.player.state.get("skin" if self.state.kind == SPINE else "expression"))
        return ""

    def _wear(self, skin: str | tuple[str, ...]) -> None:
        if self.state.kind == SPINE and skin and (self.current_look() != skin or isinstance(skin, tuple)):
            self.set_layers(skin)

    def set_layers(self, value) -> None:
        if self.player is None or self.panels is None:
            return
        name = look_choice(value, self.state.skins)
        if not name and self.state.kind == SPINE:
            return
        if isinstance(name, tuple):
            self.state.layers = name
            (self.player.set_skin if self.state.kind == SPINE else self.player.set_expression)(name)
        else:
            self._pick(name or None)

    def _pick(self, name: str | None) -> None:
        """An expression or a skin, shown in the list too."""
        self.state.layers = ()
        self.panels.look.refresh()
        try:
            self.panels.look.select(name)
        except ValueError:  # the renderer starts again and has told nothing yet; the list follows it then
            (self.player.set_skin if self.state.kind == SPINE else self.player.set_expression)(name)

    def preparing(self, path: str, name: str) -> None:
        """Nothing of the last model stays in the state."""
        self.guides.clear()
        state = self.state
        state.phase, state.path, state.origin, state.name = LOADING, path, path, name
        state.kind = state.version = state.error = state.parameter_search = state.action_search = ""
        state.searching_actions = False
        state.needs_live2d = state.edited = False
        state.effects = frozenset(e for e in EFFECTS if app_config.get(e))
        state.actions, state.titles, state.skins, state.problems, state.schemes = (), (), (), (), ()
        state.action, state.held, state.only_held = None, 0, False
        self.cameras, state.camera_active = {}, False
        self.colors, self.color_tracks = (), {}
        self.reel_data = None
        self.sequence_draft = None
        self.reactions = reactions.Dispatcher()
        self.hit_options = self.last_hit = ()
        state.layers, state.mixer = (), ()
        state.play_range, state.play_mode, state.playlist = None, "repeat", ()
        self.log.rows = ()
        self.held = {}

    async def open(self, path: str | Path, name: str = "", *, edited_from: str = "", dress: Callable | None = None,
                   carried: Carried | None = None) -> None:
        """Show a model. Opening another one meanwhile wins.

        ``edited_from`` is the model an edited copy was made from, and
        ``dress(player)`` gives it the look its files cannot hold.
        """
        self._generation += 1
        generation = self._generation
        self._drop_player()
        state = self.state
        self.preparing(str(path), name or Path(path).stem)
        if edited_from:
            state.origin, state.edited = edited_from, True
        self._carried, self._dress = carried, dress

        def load():
            model = load_model(path)
            colors = live2d_colors.catalog(path) if model.kind == LIVE2D else ((), {})
            return model, model.validate(check_runtime=True), old_family(path), camera.read_catalog(path, live=model.kind == LIVE2D), colors

        try:
            model, report, old, cameras, colors = await asyncio.to_thread(load)
            if generation != self._generation:
                return
            state.name, state.kind, state.version = name or model.name, model.kind, model.family or ""
            runtime = report.runtime
            if runtime is not None and not runtime.ready:
                state.needs_live2d = model.kind == LIVE2D
                raise RuntimeError(runtime_message(model.kind, model.family, runtime.code, runtime.message))
            if report.errors:
                raise RuntimeError("\n".join(issue.message for issue in report.errors[:6]))
            state.problems = tuple(issue.message for issue in report.warnings)
            if old:
                state.problems = (tr(f"Spine {old}, shown as a converted 3.8 copy", f"Spine {old} 模型，已转换为 3.8 副本显示",
                                     f"Spine {old} を 3.8 に変換して表示しています"), *state.problems)
            await self._stage_settled()  # the picture is rendered in the stage's size
            if generation != self._generation:
                return
            self.colors, self.color_tracks = colors
            self.cameras = carried.cameras if carried and carried.cameras is not None else cameras
            self._make_player(model, generation)
        except Exception as exc:
            if generation == self._generation:
                _log.warning("Could not open %s: %s", path, exc)
                state.error, state.phase = str(exc) or type(exc).__name__, FAILED

    def _make_player(self, model: anim.Model, generation: int) -> None:
        options = dict(**self._picture_options(), fps=app_config.get("render_fps"),
                       loop=True, on_ready=lambda e: self._ready(e, generation),
                       on_error=lambda e: self._failed(e, generation), alignment=ft.Alignment.CENTER)
        if model.kind == LIVE2D:
            # The stage handles the pointer: gaze, pan and zoom. Clicks go to the player, which knows what they hit.
            options.update(mouse_tracking=False, **{e: e in self.state.effects for e in ("auto_blink", "auto_breath", "physics")})
        options["on_hit"] = lambda e: self._hit(e, generation)
        options["on_animation_event"] = lambda e: self._event(e, generation)
        options["on_complete"] = lambda e: self._complete(e, generation)
        if model.kind == LIVE2D:
            player = EditorLive2D(model.path, **options)
        else:
            player = EditorSpine(model.path, atlas=list(model.atlas) or None, inspect_pose=False, **options)
        self.dress(player)
        language = "zh" if current_language() == "zh" else "en"
        self.view = self.guides.view = Viewport()
        self.player = player
        if self.cameras:
            self.set_camera(True, force=True)
        self.panels = Panels(
            timeline=timeline(player),
            look=anim.SkinSelector(player, language=language, expand=True, on_select=lambda _e: setattr(self.state, "layers", ())),
            parameters=None,
            structure=anim.ModelInspector(language=language, expand=True),
        )
        state = self.state
        state.paused, state.mirrored, state.speed, state.zoom = False, False, 1.0, 100
        state.player += 1
        self._stretch()
        if self._carried is not None:
            self._show(self._carried.view)

    def dress(self, copy: anim.Spine | anim.Live2D) -> None:
        """Give a copy of the player what the files of an edited model cannot hold."""
        if self._dress is not None:
            self._dress(copy)
        if (self.colors or self.color_tracks) and isinstance(copy, EditorLive2D):
            copy.set_palette(self.colors, self.color_tracks)

    def set_colors(self, colors, tracks=None):
        if self.state.kind != LIVE2D:
            return
        resolved = self.color_tracks if tracks is None else tracks
        if colors != self.colors or resolved != self.color_tracks:
            self.colors, self.color_tracks = colors, resolved
            if self.player is not None:
                self.player.set_palette(colors, resolved)

    def _drop_player(self) -> None:
        if self.player is not None:
            self.remember()
            self._library_id = self._remembered = None
            self.player = self.panels = None
            self.state.player += 1  # the page takes the old player out, which ends its renderer

    def remember(self) -> None:
        state, db = self.state, self._database()
        if (not self._library_id or not db or not self.player or state.phase != READY or not app_config.get("remember_playback")
                or state.temporary or state.edited or state.kind == IMAGE):
            return
        try:
            data = playback_memory.capture(state, self.current_look())
            if self._remembered != data and db.model_id(state.origin) == self._library_id:
                db.put_record(self._library_id, "playback", data)
                self._remembered = data
                if callback := self.shell.library.on_change:
                    callback()
        except (sqlite3.Error, ValueError, IndexError, OSError) as exc:
            _log.warning("Could not save playback options: %s", exc)

    def _recall(self):
        state = self.state
        data = self._database().record(self._library_id, "playback")
        saved = playback_memory.restore(data, state.kind, state.actions, state.skins, state.version)
        if not saved:
            return
        if saved.action is not None:
            self.play_action(saved.action)
        if saved.look:
            self.set_layers(saved.look)
        if saved.mixer and state.kind == SPINE:
            self.set_mixer(saved.mixer)
        if saved.mirrored != state.mirrored:
            self.toggle_mirror()
        self.set_speed(saved.speed)
        state.playlist = saved.playlist
        if saved.span:
            state.play_range = restore_range(saved.span, self.player.duration or 0.)
        self.set_play_mode(saved.mode)
        if state.play_range:
            self.player.seek(state.play_range[0])

    def _ready(self, event: anim.AnimationEvent, generation: int) -> None:
        """The first frame shows (again after a return to the page)."""
        if generation != self._generation or event.control is not self.player:
            return
        state = self.state
        state.actions = tuple(self.player.actions)
        self.refresh_titles()
        info = event.data
        if state.kind == SPINE:
            state.skins = tuple(info.get("skins") or ())
            state.version = str(info.get("version") or state.version)
            name = event.control.state.get("animation")
            if state.action is None:
                state.action = next((a.index for a in state.actions if a.motion == name), None)
        else:
            state.skins = tuple(info.get("expressions") or ())
            if self.panels.parameters is None:
                self.panels.parameters = self._parameter_list(info)
        state.schemes = self.schemes.of(state.origin)
        self.panels.structure.bind(self.player)
        first_time = state.phase == LOADING
        state.phase = READY
        carried, self._carried = self._carried, None
        self.hit_options = reactions.options(info)
        if first_time:
            try:
                self.reactions = reactions.Dispatcher(reactions.load_profile(
                    self._database(), state.origin, state.actions, self._click_file()))
            except FileNotFoundError:
                if carried and carried.clicks:
                    self.reactions = reactions.Dispatcher(carried.clicks)
            except (OSError, ValueError, RecursionError) as exc:
                _log.warning("Could not read the click rules for %s: %s", state.origin, exc)
        if carried:
            self.adopt(*carried)
        if first_time:
            if state.kind == LIVE2D and state.actions and state.action is None:
                self.play_action(next((a.index for a in state.actions if "idle" in a.label.casefold()), state.actions[0].index))
                if carried and carried.live and carried.live.paused:
                    self.player.pause()
                    state.paused = True
            if not state.temporary and not state.edited:
                if db := self._database():
                    self._library_id = db.model_id(state.origin)
                    if self._library_id and not carried and app_config.get("remember_playback"):
                        try:
                            self._recall()
                        except (sqlite3.Error, ValueError, RuntimeError, OSError) as exc:
                            _log.warning("Could not recall model settings: %s", exc)
                self.shell.page.run_task(self.shell.library.opened, state.path)

    def _failed(self, event: anim.AnimationEvent, generation: int) -> None:
        if generation != self._generation:
            return
        _log.warning("Player error in %s: %s", self.state.path, event.data)
        if self.state.phase == LOADING:
            self.state.error, self.state.phase = str(event.data), FAILED
        else:
            self.shell.notify("error", tr("Playback problem", "播放出错", "再生エラー"), str(event.data))

    async def reopen(self) -> None:
        state = self.state
        if state.phase == FAILED and not state.kind and not state.items and state.path:
            await self.open_source(state.path)  # the package itself did not open
        elif state.path and state.kind != IMAGE:
            await self.open(state.path, state.name, edited_from=state.origin if state.edited else "", dress=self._dress)

    # ── playback ─────────────────────────────────────────────────────────────

    def refresh_titles(self) -> None:
        self.state.titles = motions.titles(self.state.actions)

    def _apply_window(self) -> None:
        state = self.state
        if self.player is None or not hasattr(self.player, "set_play_window"):
            return
        span = state.play_range
        repeat = state.play_mode == "repeat"
        if span is None and not repeat and state.action is not None:
            duration = state.actions[state.action].duration or self.player.duration
            span = (0.0, duration) if duration else None
        self.player.set_play_window(span, loop=repeat)

    def mark_range(self, start: bool) -> None:
        if not self.seekable or self.player.state.get("return_to"):
            return
        low, high = self.state.play_range or (0.0, self.player.duration)
        self.set_range(*(self.playhead, high) if start else (low, self.playhead))

    def set_range(self, start: float, end: float) -> None:
        if not self.seekable or self.player.state.get("return_to"):
            return
        span = restore_range((start, end), self.player.duration)
        if not span:
            self.shell.notify("warning", tr("Mark the start before the end.", "区间起点须早于终点。", "開始点を終了点の前にしてください。"))
            return
        self.state.play_range = span if span != (0.0, self.player.duration) else None
        self._apply_window()

    def clear_range(self) -> None:
        self.state.play_range = None
        self._apply_window()

    def set_play_mode(self, mode: str) -> None:
        if mode in ("repeat", "once", "sequence", "shuffle"):
            self.state.play_mode = mode
            self._apply_window()

    def toggle_in_list(self, index: int) -> None:
        order = self.state.playlist
        self.state.playlist = tuple(i for i in order if i != index) if index in order else (*order, index)

    def advance_action(self, direction: int, *, automatic: bool = False) -> None:
        state = self.state
        order = state.playlist or tuple(a.index for a in state.actions)
        if automatic:
            # Skip static poses in auto play. They have no clock to finish.
            order = tuple(i for i in order if state.actions[i].duration)
        if not order:
            state.paused = True
            return
        if automatic and state.play_mode == "shuffle" and len(order) > 1:
            index = random.choice([i for i in order if i != state.action])
        elif state.action in order:
            index = order[(order.index(state.action) + direction) % len(order)]
        else:
            index = order[0 if direction > 0 else -1]
        self.play_action(index)

    def _event(self, event, generation: int) -> None:
        if generation != self._generation or event.control is not self.player:
            return
        data = event.data
        motion = data.get("animation") if self.state.kind == SPINE else (data.get("group"), data.get("index"))
        action = next((a for a in self.state.actions if a.motion == motion), None)
        name = str(data.get("name") or "")
        values = tuple((k, str(data[k])) for k in ("int", "float", "string", "track", "audio", "volume", "balance")
                       if k in data and data[k] not in (None, "") and (k not in ("volume", "balance") or data.get("audio")))
        row = Fired(action.index if action else None, action.key if action else str(motion),
                    float(data.get("time", 0)), name, values)
        self.log.rows = (row, *self.log.rows[:127])

    def visit_event(self, row: Fired) -> None:
        if self.player is None or row.index is None or row not in self.log.rows:
            return
        self.play_action(row.index)
        self.player.pause()
        self.state.paused = True
        self.player.seek(max(0.0, min(row.time, self.state.actions[row.index].duration or row.time)))

    def _complete(self, event, generation: int) -> None:
        state = self.state
        if generation != self._generation or event.control is not self.player or state.action is None or state.paused:
            return
        current = event.data.get("animation") if state.kind == SPINE else tuple(event.data.get("motion") or ())
        if current != state.actions[state.action].motion:
            return
        if state.play_mode in ("sequence", "shuffle"):
            self.advance_action(1, automatic=True)
        else:
            state.paused = True

    def play_action(self, index: int) -> None:
        if self.player is None or self.state.phase != READY:
            return
        if self.state.action != index:
            self.state.play_range = None
        self.player.play_action(index, loop=True)
        self.state.action, self.state.paused = index, False
        self._apply_window()
        if self.state.play_range:
            self.player.seek(self.state.play_range[0])

    def toggle_play(self) -> None:
        if self.player is None:
            return
        if self.player.paused:
            if self.state.action is None and self.state.kind == SPINE and self.state.actions:
                self.advance_action(1)
                return
            if self.state.play_range and self.playhead >= self.state.play_range[1] - 1e-5:
                self.restart()
                return
            self.player.play()
        else:
            self.player.pause()
        self.state.paused = self.player.paused

    def restart(self) -> None:
        if self.player is not None:
            self.player.restart()
            if self.state.play_range:
                self.player.seek(self.state.play_range[0])
            self.state.paused = self.player.paused

    @property
    def seekable(self) -> bool:
        return bool(self.state.phase == READY and self.panels and getattr(self.player, "duration", None))

    @property
    def playhead(self) -> float:
        """A switch to editing or export can come before the last seek is displayed."""
        timeline = getattr(self.panels, "timeline", None)
        return getattr(timeline, "cursor_time", self.player.current_time) if self.player is not None else 0.0

    @property
    def frame_rate(self) -> float:
        return getattr(self.player, "state", {}).get("motion_fps") or 30.0

    def step_frame(self, direction: int) -> None:
        if self.seekable:
            self.panels.timeline.step(direction, fps=self.frame_rate)
            self.state.paused = True

    def locate(self, seconds: float) -> None:
        if self.seekable and 0 <= seconds <= self.player.duration:
            self.player.pause()
            self.state.paused = True
            self.panels.timeline.seek(seconds / self.player.duration)

    def set_speed(self, speed: float) -> None:
        if self.player is not None:
            self.player.speed = speed
            self.state.speed = speed

    # ── the view ─────────────────────────────────────────────────────────────

    def look_at(self, px: float, py: float) -> None:
        if "follow_pointer" in self.state.effects and isinstance(self.player, anim.Live2D) and (stage := self.stage):
            self.player.look_at(*stage.fraction(px, py))

    def toggle_effect(self, name: str) -> None:
        on = name not in self.state.effects
        app_config.set(name, on)
        self.state.effects = self.state.effects ^ {name}
        if not isinstance(self.player, anim.Live2D):
            return
        if name == "follow_pointer" and not on:
            self.player.look_at()
        elif name in ("auto_blink", "auto_breath", "physics"):
            getattr(self.player, f"set_{name}")(on)

    def _database(self):
        return getattr(getattr(self.shell, "library", None), "library", None)

    def _click_file(self):
        return reactions.location(app_data_dir(), self.state.origin, self.state.actions)

    def configure_clicks(self, profile, enabled):
        self._check_writable()
        if (db := self._database()) is not None:
            db.put_record(self.state.origin, "clicks", profile.data(), reactions.catalog(self.state.actions))
        else:
            path = self._click_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            profile.save(path)
        self.reactions = reactions.Dispatcher(profile)
        # Enabling reactions here is local to this model's active preview.
        if bool(enabled) != ("react_to_clicks" in self.state.effects):
            self.state.effects = self.state.effects ^ {"react_to_clicks"}

    def _hit(self, event: anim.AnimationEvent, generation: int) -> None:
        """A click on the model plays a motion made for it once, then the chosen one goes on."""
        state = self.state
        if generation != self._generation or event.control is not self.player:
            return
        self.last_hit = reactions.targets(event.data)
        if "react_to_clicks" in state.effects and react(self.player, state.actions, state.action, event.data, self.reactions):
            state.paused = False

    def toggle_mirror(self) -> None:
        if self.player is not None:
            self.state.mirrored = not self.state.mirrored
            self.player.set_mirrored(self.state.mirrored)

    # ── the look of a Live2D model ───────────────────────────────────────────

    def _parameter_list(self, info: dict) -> ParameterList:
        names = {p["id"]: p["name"] for p in (info.get("structure") or {}).get("parameters", ())}
        return ParameterList(
            self.shell.page, [{"id": i, "name": names.get(i), "min": low, "max": high, "default": default}
                              for i, (low, high, default) in info.get("parameters", {}).items()],
            on_drag=self._hold, on_drop=self._held_changed, on_pick=self.shell.viewing.parameter)

    async def follow_parameters(self) -> None:
        """Read the pose only while the look panel is visible, at most six times a second."""
        player, panels = self.player, self.panels
        if player is None or panels is None or panels.parameters is None:
            return
        last = 0
        while player is self.player and self.state.phase == READY:
            count = player.frames_rendered
            if count and count != last:
                try:
                    values = await player.get_parameters()
                except (RuntimeError, ValueError):
                    # A page change may already have ended this renderer.
                    return
                if player is not self.player:
                    return
                panels.parameters.set_values({**values, **self.held})
            last = count
            await asyncio.sleep(1 / 6)

    def _held_changed(self) -> None:
        self.state.held = len(self.held)
        if not self.held:
            self.state.only_held = False
        self.search_parameters(self.state.parameter_search)

    def filter_held(self) -> None:
        self.state.only_held = not self.state.only_held
        self.search_parameters(self.state.parameter_search)

    def change_parameter(self, identifier: str, value: float | None) -> None:
        held = dict(self.held)
        if value is None:
            held.pop(identifier, None)
        else:
            held[identifier] = value
        self._set_look(held, None)

    def _hold(self, identifier: str, value: float) -> None:
        self.held[identifier] = value
        self.player.set_parameter(identifier, value)

    def search_parameters(self, text: str) -> None:
        self.state.parameter_search = text
        self.panels.parameters.show(search=text, only=self.held if self.state.only_held else None, held=self.held)

    def _set_look(self, held: dict[str, float], expression: str | tuple[str, ...] | None) -> None:
        known = self.player.info.get("parameters", {})
        held = {i: v for i, v in held.items() if i in known}
        self.player.set_parameters({**dict.fromkeys(self.held), **held})
        self.panels.parameters.set_values({**{i: known[i][2] for i in self.held if i in known}, **held})
        self.held = held
        self._held_changed()
        if expression is not None:
            self.set_layers(expression)

    def release_parameters(self) -> None:
        """The motion moves everything again."""
        if self.panels is not None and self.panels.parameters is not None:
            self._set_look({}, None)

    def apply_scheme(self, scheme: Scheme) -> None:
        if self.state.kind == SPINE:
            self.set_layers(scheme.expression)
        elif self.panels is not None and self.panels.parameters is not None:
            self._set_look(scheme.parameters, scheme.expression)
            self.set_colors(scheme.colors)

    def save_scheme(self, name: str) -> None:
        self._check_writable()
        self.schemes.save(self.state.origin, Scheme(name, dict(self.held), self.current_look(), self.colors))
        self.state.schemes = self.schemes.of(self.state.origin)

    def remove_scheme(self, name: str) -> None:
        self._check_writable()
        self.schemes.remove(self.state.origin, name)
        self.state.schemes = self.schemes.of(self.state.origin)

    def _check_writable(self):
        library = getattr(self.shell, "library", None)
        if library and getattr(getattr(library, "state", None), "problem", ""):
            raise OSError(library.state.problem)

    async def picture(self):
        """Capture at the click, before the save dialog can let the clock run on."""
        player = self.player
        if player.paused:
            return (await player.flush()).image()
        return await player.capture()

    # ── animation export ─────────────────────────────────────────────────────

    async def export(self, target: Path, options: animation_render.ExportOptions, *, keep_view: bool,
                     clips: tuple[animation_batch.Clip, ...] = (), reel=None) -> Path | None:
        """None when it was cancelled."""
        if self.state.exporting is not None or self.player is None:
            return None
        generation = self._generation
        self._cancel_export = False
        self.state.exporting = 0.0

        def progress(part: float) -> None:
            if self.state.exporting is not None and (part - self.state.exporting >= 0.01 or part >= 1):
                self.state.exporting = part

        def cancelled():
            return self._cancel_export or generation != self._generation

        try:
            if reel is not None:
                return await reel.export(self.player, target, options, keep_view=keep_view, origin=self.state.origin,
                                         progress=progress, cancelled=cancelled)
            if clips:
                # Capture the look once. Playback, skin changes or panning during a batch cannot change later outputs.
                source = self.player.clone()
                if keep_view and self.player._view_transform:
                    source.set_view(*self.player._view_transform)

                async def render(clip, output, item, report):
                    return await animation_render.export(source, output, item, keep_view=keep_view, progress=report,
                                                         cancelled=cancelled, motion=clip.motion)

                return await animation_batch.write_batch(target, clips, options, render, progress=progress, cancelled=cancelled)
            return await animation_render.export(self.player, target, options, keep_view=keep_view, progress=progress,
                                                 origin=self.state.origin if self.state.edited else "", cancelled=cancelled)
        except InterruptedError:
            return None
        finally:
            self.state.exporting = None

    def cancel_export(self) -> None:
        self._cancel_export = True

    async def close(self) -> anim.Spine | anim.Live2D | None:
        """Stop following events; the caller ends the returned player with the window."""
        self.remember()
        self._generation += 1
        self._cancel_export = True
        if self._source is not None:
            await asyncio.to_thread(self._source.dispose)
        return self.player
