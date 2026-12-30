"""The editor's playhead."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from ..core.spine_mix import Overlay

SPEEDS = (0.1, 0.25, 0.5, 1.0, 1.5, 2.0, 4.0)
PLAY_MODES = ("repeat", "once", "sequence", "shuffle")


def next_action(actions, playlist, current, mode, direction=1, *, automatic=False):
    """Stage and desktop walk the same queue. Static poses never signal completion."""
    order = playlist or tuple(a.index for a in actions)
    if automatic:
        moving = {a.index for a in actions if a.duration}
        order = tuple(i for i in order if i in moving)
    if not order:
        return None
    if automatic and mode == "shuffle" and len(order) > 1:
        return random.choice([i for i in order if i != current])
    if current in order:
        return order[(order.index(current) + direction) % len(order)]
    return order[0 if direction > 0 else -1]


def resolve_playlist(keys, actions):
    """Persistent queues use motion keys so an index cannot select a different animation on reload."""
    indexes = {a.key: a.index for a in actions}
    ordered = keys if isinstance(keys, (list, tuple)) else ()
    return tuple(dict.fromkeys(indexes[k] for k in ordered if isinstance(k, str) and k in indexes))


@dataclass(frozen=True, slots=True)
class LivePlayback:
    """Transient Live2D state passed between preview and editor, outside project history."""

    seconds: float
    speed: float
    paused: bool
    expression: str | tuple[str, ...]
    physics: bool
    blink: bool
    breath: bool
    parameters: tuple[tuple[str, float], ...]
    mirrored: bool = False
    play_range: tuple[float, float] | None = None
    looping: bool = True
    colors: tuple = ()
    color_tracks: tuple | None = None


@dataclass(frozen=True, slots=True)
class SpinePlayback:
    """Clock and display choices independent of the saved skeleton."""

    seconds: float
    speed: float
    paused: bool
    mirrored: bool = False
    play_range: tuple[float, float] | None = None
    looping: bool = True
    setup: bool = False
    mixer: tuple[Overlay, ...] = ()


def look_layers(value, available=None) -> tuple[str, ...]:
    """Accept serialized arrays and old single choices, keeping layer order stable."""
    if isinstance(value, str):
        value = (value,)
    if not isinstance(value, (tuple, list)):
        return ()
    return tuple(dict.fromkeys(s for s in value if isinstance(s, str) and s and (available is None or s in available)))


def look_choice(value, available=None) -> str | tuple[str, ...]:
    names = look_layers(value, available)
    return names if len(names) > 1 else next(iter(names), "")


def restore_range(value, duration: float) -> tuple[float, float] | None:
    """Ignore incomplete or stale marks in an optional project sidecar."""
    if (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(t) in (float, int) and 0 <= t <= duration + 1e-6 for t in value)
            and value[1] - value[0] >= 0.01):
        return float(value[0]), min(duration, float(value[1]))
    return None


def advance(time: float, delta: float, start: float, end: float, loop: bool) -> tuple[float, bool]:
    """The next time inside ``start``–``end`` and whether playback goes on."""
    length = end - start
    if length <= 0:
        return start, False
    if time < start or time > end:
        time = start
    time += delta
    if time < end:
        return time, True
    return (start + math.fmod(time - start, length), True) if loop else (end, False)


def clip(play_range: tuple[float, float] | None, duration: float) -> tuple[float, float]:
    """The part of the animation that plays."""
    if play_range is None:
        return 0.0, duration
    start, end = max(0.0, play_range[0]), min(duration, play_range[1])
    return (start, end) if end - start >= 0.01 else (0.0, duration)


def step_frame(seconds: float, direction: int, fps: float, duration: float) -> float:
    """Land on the next or previous frame boundary, including from a fractional cursor."""
    frame = seconds * fps
    step = math.floor(frame + 1e-7) + 1 if direction > 0 else math.ceil(frame - 1e-7) - 1
    return max(0.0, min(duration, step / fps))
