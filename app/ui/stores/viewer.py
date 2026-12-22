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
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import flet as ft
import flet_anim as anim

from ...bootstrap import temp_dir
from ...config import app_config
from ...core import animation_render
from ...core.loading import load_model, old_family
from ...core.models import IMAGE, LIVE2D, SPINE
from ...core.schemes import Scheme, Schemes
from ...core.sources import Item, Source, SourceError, open_source
from ...i18n import current_language, tr
from ...live2d import EditorLive2D
from ...paths import app_data_dir
from ...presentation import motions
from ...presentation.viewport import Viewport
from ...spine import EditorSpine
from ..components.parameter_list import ParameterList
from .stage import StageStore, runtime_message

_log = logging.getLogger(__name__)

EMPTY, LOADING, READY, FAILED = "empty", "loading", "ready", "failed"
EFFECTS = ("follow_pointer", "react_to_clicks", "auto_blink", "auto_breath", "physics")  # settings that act on the player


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
    action: int | None = None
    skins: tuple[str, ...] = ()
    paused: bool = False
    speed: float = 1.0
    mirrored: bool = False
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
    schemes: tuple[Scheme, ...] = ()  # saved for this model


def react(player, actions: tuple[anim.Action, ...], action: int | None, hit: dict) -> bool:
    """Answer a click on the model with a motion made for it, if it has one; then ``action`` goes on."""
    if not (hit.get("drawables") or hit.get("slot")):
        return False
    places = [*hit.get("areas", ()), *hit.get("boxes", ()), *filter(None, (hit.get("slot"), hit.get("bone")))]
    fitting = motions.answers(actions, places, action)
    if fitting:
        motion = actions[random.choice(fitting)].motion
        player.play_once(*(motion if isinstance(motion, tuple) else (motion,)), then=actions[action].motion if action is not None else None)
    return bool(fitting)


class Carried(NamedTuple):
    """What a model goes on with when it moves between the preview and the editor."""

    motion: str  # the action's key
    view: Viewport
    skin: str = ""  # Spine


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
        self.schemes = Schemes(app_data_dir() / "schemes.json")
        self.held: dict[str, float] = {}
        self._carried: Carried | None = None
        self._dress: Callable | None = None  # gives a player the look of an edited model
        self.panels: Panels | None = None
        self._generation = 0
        self._source: Source | None = None
        self._cancel_export = False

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
            await self.open(item.path, item.name, carried=carried)
            return
        self._generation += 1
        self._drop_player()
        state = self.state
        self.preparing(str(item.path), item.name)
        state.kind = IMAGE
        state.phase = READY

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

    def adopt(self, motion: str, view: Viewport, skin: str = "") -> None:
        """Go on with the motion and view the same model has in the editor."""
        action = next((a.index for a in self.state.actions if a.key == motion), None)
        if action is not None and action != self.state.action:
            self.play_action(action)
        self._wear(skin)
        self._show(view)

    def _wear(self, skin: str) -> None:
        if self.state.kind == SPINE and skin in self.state.skins and self.player.state.get("skin") != skin:
            self._pick(skin)

    def _pick(self, name: str | None) -> None:
        """An expression or a skin, shown in the list too."""
        self.panels.look.refresh()
        try:
            self.panels.look.select(name)
        except ValueError:  # the renderer starts again and has told nothing yet; the list follows it then
            (self.player.set_skin if self.state.kind == SPINE else self.player.set_expression)(name)

    def preparing(self, path: str, name: str) -> None:
        """Nothing of the last model stays in the state."""
        state = self.state
        state.phase, state.path, state.origin, state.name = LOADING, path, path, name
        state.kind = state.version = state.error = state.parameter_search = ""
        state.needs_live2d = state.edited = False
        state.actions, state.titles, state.skins, state.problems, state.schemes = (), (), (), (), ()
        state.action, state.held = None, 0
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
            return model, model.validate(check_runtime=True), old_family(path)

        try:
            model, report, old = await asyncio.to_thread(load)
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
        if self._dress is None:
            player = model.player(**options)
        elif model.kind == LIVE2D:
            player = EditorLive2D(model.path, **options)
        else:
            player = EditorSpine(model.path, atlas=list(model.atlas) or None, **options)
        self.dress(player)
        language = "zh" if current_language() == "zh" else "en"
        self.view = Viewport()
        self.player = player
        self.panels = Panels(
            timeline=anim.AnimationTimeline(player, expand=True),
            look=anim.SkinSelector(player, language=language, expand=True),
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

    def _drop_player(self) -> None:
        if self.player is not None:
            self.player = self.panels = None
            self.state.player += 1  # the page takes the old player out, which ends its renderer

    def _ready(self, event: anim.AnimationEvent, generation: int) -> None:
        """The first frame shows (again after a return to the page)."""
        if generation != self._generation or event.control is not self.player:
            return
        state = self.state
        state.actions = tuple(self.player.actions)
        state.titles = motions.titles(state.actions)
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
        if first_time:
            wanted = next((a.index for a in state.actions if self._carried and a.key == self._carried.motion), None)
            if wanted is not None:
                self.play_action(wanted)
            elif state.kind == LIVE2D and state.actions and state.action is None:  # Spine starts with a motion by itself
                self.play_action(next((a.index for a in state.actions if "idle" in a.label.casefold()), state.actions[0].index))
            if self._carried:
                self._wear(self._carried.skin)
            if not state.temporary and not state.edited:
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

    def play_action(self, index: int) -> None:
        if self.player is None or self.state.phase != READY:
            return
        self.player.play_action(index, loop=True)
        self.state.action, self.state.paused = index, False

    def toggle_play(self) -> None:
        if self.player is None:
            return
        if self.player.paused:
            self.player.play()
        else:
            self.player.pause()
        self.state.paused = self.player.paused

    def restart(self) -> None:
        if self.player is not None:
            self.player.restart()
            self.state.paused = self.player.paused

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

    def _hit(self, event: anim.AnimationEvent, generation: int) -> None:
        """A click on the model plays a motion made for it once, then the chosen one goes on."""
        state = self.state
        if generation == self._generation and "react_to_clicks" in state.effects and react(self.player, state.actions, state.action, event.data):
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
            on_drag=self._hold, on_drop=lambda: setattr(self.state, "held", len(self.held)), on_pick=lambda _identifier: None)

    def _hold(self, identifier: str, value: float) -> None:
        self.held[identifier] = value
        self.player.set_parameter(identifier, value)

    def search_parameters(self, text: str) -> None:
        self.state.parameter_search = text
        self.panels.parameters.show(search=text)

    def _set_look(self, held: dict[str, float], expression: str | None) -> None:
        known = self.player.info.get("parameters", {})
        held = {i: v for i, v in held.items() if i in known}
        self.player.set_parameters({**dict.fromkeys(self.held), **held})
        self.panels.parameters.set_values({**{i: known[i][2] for i in self.held}, **held})
        self.held, self.state.held = held, len(held)
        if expression is not None:
            self._pick(expression if expression in self.state.skins else None)

    def release_parameters(self) -> None:
        """The motion moves everything again."""
        if self.panels is not None and self.panels.parameters is not None:
            self._set_look({}, None)

    def apply_scheme(self, scheme: Scheme) -> None:
        if self.panels is not None and self.panels.parameters is not None:
            self._set_look(scheme.parameters, scheme.expression)

    def save_scheme(self, name: str) -> None:
        expression = self.player.state.get("expression")
        self.schemes.save(self.state.origin, Scheme(name, dict(self.held), expression if isinstance(expression, str) else ""))
        self.state.schemes = self.schemes.of(self.state.origin)

    def remove_scheme(self, name: str) -> None:
        self.schemes.remove(self.state.origin, name)
        self.state.schemes = self.schemes.of(self.state.origin)

    async def save_picture(self, target: Path) -> None:
        """The frame on screen as a PNG with transparency."""
        image = await self.player.capture()
        await asyncio.to_thread(image.save, target, "PNG")

    # ── animation export ─────────────────────────────────────────────────────

    async def export(self, target: Path, options: animation_render.ExportOptions, *, keep_view: bool) -> Path | None:
        """None when it was cancelled."""
        self._cancel_export = False
        self.state.exporting = 0.0

        def progress(part: float) -> None:
            if self.state.exporting is not None and (part - self.state.exporting >= 0.01 or part >= 1):
                self.state.exporting = part

        try:
            return await animation_render.export(self.player, target, options, keep_view=keep_view, progress=progress,
                                                 cancelled=lambda: self._cancel_export)
        except InterruptedError:
            return None
        finally:
            self.state.exporting = None

    def cancel_export(self) -> None:
        self._cancel_export = True

    async def close(self) -> anim.Spine | anim.Live2D | None:
        """Stop following events; the caller ends the returned player with the window."""
        self._generation += 1
        self._cancel_export = True
        if self._source is not None:
            await asyncio.to_thread(self._source.dispose)
        return self.player
