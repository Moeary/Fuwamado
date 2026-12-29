"""Local defaults for a library model, independent of any particular desktop window."""
from __future__ import annotations

from dataclasses import dataclass

from ..core import spine_mix
from .playback import look_choice, restore_range


def capture(state, look):
    """The action key is stable across catalog reordering. Never store a playback clock or a file path."""
    return dict(kind=state.kind, action=state.actions[state.action].key if state.action is not None else "",
                look=look, speed=state.speed, mirrored=state.mirrored, mode=state.play_mode,
                playlist=[state.actions[i].key for i in state.playlist], span=state.play_range,
                mixer=spine_mix.data(state.mixer))


@dataclass(frozen=True)
class Choices:
    action: int | None
    look: str | tuple[str, ...]
    speed: float
    mirrored: bool
    mode: str
    playlist: tuple[int, ...]
    span: tuple[float, float] | None
    mixer: tuple[spine_mix.Overlay, ...]


def restore(data, kind, actions, looks, family=""):
    if not isinstance(data, dict) or data.get("kind") != kind:
        return None
    current = {a.key: a for a in actions}
    key = data.get("action")
    action = current.get(key) if isinstance(key, str) else None
    speed = data.get("speed")
    mode = data.get("mode")
    queue = data.get("playlist")
    ordered = queue if isinstance(queue, (list, tuple)) else ()
    return Choices(action.index if action else None,
                   look_choice(data.get("look"), looks),
                   speed if type(speed) in (float, int) and .1 <= speed <= 4 else 1.,
                   data.get("mirrored") is True,
                   mode if mode in ("repeat", "once", "sequence", "shuffle") else "repeat",
                   tuple(dict.fromkeys(current[k].index for k in ordered if isinstance(k, str) and k in current)),
                   restore_range(data.get("span"), action.duration or 86400.) if action else None,
                   spine_mix.restore(data.get("mixer"), {a.motion for a in actions}, family or ""))
