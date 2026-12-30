"""Declarative desktop layers. Persist model IDs and playback options, never a player or a temporary path."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import flet as ft

from ...config import app_config
from ...core import reactions, spine_mix
from ...core.loading import load_model
from ...core.models import LIVE2D
from ...core.runtimes import demo_model
from ...live2d import EditorLive2D
from ...paths import app_data_dir, temp_dir
from ...presentation import playback_memory
from ...presentation.playback import PLAY_MODES, look_choice, next_action, resolve_playlist, restore_range
from ...spine import EditorSpine
from ...studio import live2d_colors
from .viewer import EFFECTS, react

DEMO = "@lumi"


@dataclass(frozen=True)
class Layer:
    model_id: int | None
    source: str
    playback: dict

    @classmethod
    def from_stage(cls, db, viewer, width: int):
        state = viewer.state
        key = db.model_id(state.path) if db else None
        path = Path(state.path)
        source = str(path) if path.is_absolute() else ""
        if state.temporary or state.edited or path.is_relative_to(temp_dir()):
            source, key = "", None
        elif path == demo_model():
            source = DEMO
        motion = state.actions[state.action].motion if state.action is not None else None
        look = viewer.current_look() if viewer.panels or hasattr(viewer.player, "state") else ""
        data = dict(name=state.name, kind=state.kind, width=width, speed=state.speed, mirrored=state.mirrored,
                    motion=motion, look=look, effects=sorted(state.effects), clicks=viewer.reactions.profile.data(),
                    span=state.play_range, mode=state.play_mode, playlist=[state.actions[i].key for i in state.playlist])
        if state.kind == LIVE2D:
            data.update(held=dict(viewer.held), colors=live2d_colors.data(viewer.colors))
        else:
            data.update(mixer=spine_mix.data(state.mixer), setup=bool(state.actions and motion is None))
        return cls(key, source, data)

    def snapshot(self, db, pet, *, temporarily_hidden=False, temporarily_paused=False):
        identity = self.model_id or (db.model_id(self.source) if self.source and self.source != DEMO else None)
        window = asdict(pet.settings)
        if temporarily_hidden:
            window["visible"] = True
        return identity, self.source, dict(playback=dict(self.playback), window=window,
                                           paused=pet.player.paused and not temporarily_paused)


def prepare(path: str, raw: dict, model=None):
    """Read files on a worker, then let the UI thread create an independently controlled player."""
    from flet_anim.pet import PetSettings

    entry = demo_model() if path == DEMO else Path(path)
    if not entry or not entry.is_absolute() or not entry.is_file():
        raise FileNotFoundError(path)
    window = PetSettings(**raw["window"])
    data = raw["playback"]
    width = data.get("width", 480)
    if type(width) is not int or not 1 <= width <= 800:
        raise ValueError("Invalid model width")
    if not isinstance(data.get("name"), str) or not data["name"].strip():
        raise ValueError("Invalid desktop model name")
    model = model or load_model(entry)
    report = model.validate(check_runtime=True)
    if report.errors:
        raise ValueError(report.errors[0].message)
    if report.runtime and not report.runtime.ready:
        raise ValueError(report.runtime.message)
    if model.kind != data["kind"]:
        raise ValueError("The model type changed")
    palette = live2d_colors.catalog(entry) if model.kind == LIVE2D else ((), {})
    return window, model, palette


def make_player(model, palette, data, height):
    """Only declared settings reach the player. A saved layout cannot inject backend options."""
    effects = set(data.get("effects", ())) & set(EFFECTS)
    width = data.get("width", height)
    if type(width) is not int or not 1 <= width <= 800:
        raise ValueError("Invalid model width")
    motion = data.get("motion")
    if isinstance(motion, list):
        motion = tuple(motion)
    dispatcher = reactions.Dispatcher(reactions.Profile.read(data["clicks"]))

    def hit(event):
        if "react_to_clicks" in effects:
            actions = tuple(player.actions)
            active = data.get("motion")
            current = next((a.index for a in actions if a.motion == (tuple(active) if isinstance(active, list) else active)), None)
            react(player, actions, current, event.data, dispatcher)

    opts = dict(width=width, height=height, fps=app_config.get("render_fps"), speed=data.get("speed", 1.0),
                pixel_ratio=max(2., app_config.get("render_scale")), loop=True, alignment=ft.Alignment.CENTER, on_hit=hit)
    look = look_choice(data.get("look")) or None
    if model.kind == LIVE2D:
        player = EditorLive2D(model.path, motion=motion, expression=look, mouse_tracking="follow_pointer" in effects,
                              **{k: k in effects for k in ("auto_blink", "auto_breath", "physics")}, **opts)
        colors, tracks = palette
        if "colors" in data:
            colors = live2d_colors.read(data["colors"], 0.)
        if colors or tracks:
            player.set_palette(colors, tracks)
        if held := data.get("held"):
            player.set_parameters(held)
    else:
        player = EditorSpine(model.path, atlas=list(model.atlas) or None, inspect_pose=False,
                             animation=motion, skin=look, **opts)
        if data.get("setup"):
            player.setup_pose()
    if data.get("mirrored"):
        player.set_mirrored(True)
    return player


def after_first_frame(player, data, model):
    actions = tuple(player.actions)
    if data.get("mixer"):
        player.set_mixer(spine_mix.restore(data["mixer"], {a.motion for a in actions}, model.family or ""))


def current_action(data, actions):
    motion = data.get("motion")
    if isinstance(motion, list):
        motion = tuple(motion)
    return next((a for a in actions if a.motion == motion), None)


def set_transport(player, data, *, reset=False):
    """Apply the same clock bounds on first placement, quick placement and restore.

    The renderer runs a loop internally. For a one-shot or queue it emits a completion
    at the marked end so we can advance without guessing based on wall time.
    """
    actions = tuple(player.actions)
    if data.get("mode") not in PLAY_MODES:
        data["mode"] = "repeat"
    action = current_action(data, actions)
    duration = (action.duration or player.duration) if action else None
    span = restore_range(data.get("span"), duration or 0.)
    repeat = data["mode"] == "repeat"
    data["span"] = span
    bounds = span or ((0., duration) if not repeat and duration else None)
    player.set_play_window(bounds, loop=repeat)
    if reset and span:
        player.seek(span[0])


def play_motion(player, data, index):
    action = next((a for a in player.actions if a.index == index), None)
    if action is None:
        return
    if action != current_action(data, player.actions):
        data["span"] = None
    player.play_action(index, loop=True)
    data.update(motion=action.motion, setup=False)
    set_transport(player, data, reset=True)


def advance(player, data, *, event=None):
    actions = tuple(player.actions)
    current = current_action(data, actions)
    mode = data.get("mode", "repeat")
    if event is not None:
        motion = tuple(event.get("motion") or ()) if data["kind"] == LIVE2D else event.get("animation")
        if not current or current.motion != motion or mode not in ("sequence", "shuffle"):
            return
    index = next_action(actions, resolve_playlist(data.get("playlist"), actions),
                        current.index if current else None, mode, automatic=event is not None)
    if index is not None:
        play_motion(player, data, index)


def for_card(db, entry, mode):
    """Quick placement from the gallery. Respect the saved click bindings and choose an idle action."""
    path = Path(entry.path)
    model = load_model(path)
    actions = tuple(model.actions)
    idle = next((a for a in actions if "idle" in a.label.casefold()), actions[0] if actions else None)
    try:
        clicks = reactions.load_profile(db, entry.id, actions, reactions.location(app_data_dir(), entry.path, actions))
    except (OSError, ValueError):
        clicks = reactions.Profile()
    data = dict(name=entry.title, kind=entry.kind, motion=idle.motion if idle else None,
                effects=[k for k in EFFECTS if app_config.get(k)], clicks=clicks.data())
    if db and app_config.get("remember_playback"):
        looks = model.expressions if model.kind == LIVE2D else model.skins
        remembered = playback_memory.restore(db.record(entry.id, "playback"), entry.kind, actions, looks, model.family)
        if remembered:
            if remembered.action is not None:
                data["motion"] = actions[remembered.action].motion
            data.update(speed=remembered.speed, mirrored=remembered.mirrored, look=remembered.look,
                        span=remembered.span, mixer=spine_mix.data(remembered.mixer),
                        mode=remembered.mode, playlist=[actions[i].key for i in remembered.playlist])
    raw = dict(playback=data, window={"mode": mode}, paused=False)
    return raw, prepare(entry.path, raw, model)
