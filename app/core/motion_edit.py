"""Whole-motion edits shared by Live2D and Spine. Each operation owns one history step."""
from __future__ import annotations

import copy
from dataclasses import dataclass

from ..studio import camera, live2d_colors
from ..studio.animation_editing import AnimationEditingError, _duration, _motion_meta, _name, _number

FADES = ("FadeInTime", "FadeOutTime")


def fade_times(session, name: str) -> tuple[float | None, float | None]:
    """A model3 entry takes precedence. Negative or missing settings fall through to the file."""
    entry = session._motion_entry(name)
    meta = session.project._animation(name)["Meta"]
    authored = session.project.bindings[name] not in session.original_bindings

    def resolve(key):
        for row in (entry, meta):
            value = row.get(key)
            if type(value) in (int, float) and value >= 0:
                return _number(value, key)
        return 0. if authored and key not in entry else None

    return resolve(FADES[0]), resolve(FADES[1])


@dataclass(frozen=True)
class Timing:
    duration: float
    fps: float
    loop: bool

    def validate(self):
        if _number(self.duration, "duration") <= 0 or not 0 < _number(self.fps, "fps") <= 1000 or not isinstance(self.loop, bool):
            raise AnimationEditingError("Enter a positive duration and a frame rate up to 1000 fps.")


def timing(session, name: str) -> Timing:
    project = session.project
    if project.kind == "live2d":
        meta = project._animation(name)["Meta"]
        return Timing(meta["Duration"], meta["Fps"], bool(meta.get("Loop")))
    settings = project.settings.get(name, {})
    return Timing(session.duration(name), settings.get("fps", 30), bool(settings.get("loop")))


def _commit(session, action):
    return (session._record if session.project.kind == "live2d" else session._change)(action)


def set_camera(session, name: str, track: camera.Track) -> None:
    track.checked(timing(session, name).duration)
    _commit(session, lambda: camera.store(session.project, name, track))


def rename(session, name: str, new: str) -> None:
    """Spine names are action IDs. A Live2D action is a slot in a motion group."""
    if name == new:
        return
    project = session.project
    _name(new)
    if project.kind == "live2d":
        session.move_motion(name, new)
        return
    project._animation(name)
    animations = project.document["animations"]
    entries = (project.wrapper or {}).get("motions", {})
    if new in animations or new in entries:
        raise AnimationEditingError(f"Animation already exists: {new}")

    def apply():
        project.document["animations"] = {new if key == name else key: value for key, value in animations.items()}
        if name in project.settings:
            project.settings[new] = project.settings.pop(name)
        project.modified.discard(name)
        project.modified.add(new)
        if name in entries:
            entries[new] = entries.pop(name)
        for items in entries.values():
            for item in items if isinstance(items, list) else ():
                if isinstance(item, dict) and item.get("file") == name:
                    item["file"] = new
    _commit(session, apply)


def _scale_live(motion: dict, scale) -> None:
    """Leave values, segment types, authoring flags and fade settings alone."""
    for curve in motion["Curves"]:
        points = curve["Segments"]
        points[0] = scale(points[0])
        index = 2
        while index < len(points):
            stop = index + (7 if points[index] == 1 else 3)
            for j in range(index + 1, stop, 2):
                points[j] = scale(points[j])
            index = stop
    for event in motion.get("UserData", ()):
        event["Time"] = scale(event["Time"])


def _scale_spine(value, scale, absolute: bool) -> None:
    """A 3.8 curve is relative. 4.x stores a pair of absolute handles per channel."""
    if isinstance(value, list):
        for item in value:
            _scale_spine(item, scale, absolute)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in ("time", "delay") and type(item) in (int, float):
                value[key] = scale(item)
            elif key == "curve" and absolute and isinstance(item, list) and item and type(item[0]) in (int, float):
                for i in range(0, len(item), 2):
                    item[i] = scale(item[i])
            elif isinstance(item, (list, dict)):
                _scale_spine(item, scale, absolute)


def configure(session, name: str, new: Timing, *, stretch: bool, fades: dict | None = None,
              sound: bytes | None = None) -> None:
    new.validate()
    old = timing(session, name)
    if fades:
        if session.project.kind != "live2d" or set(fades) - set(FADES):
            raise AnimationEditingError("Unknown Cubism fade field.")
        for key, value in fades.items():
            if value is not None and not 0 <= _number(value, key) <= 3600:
                raise AnimationEditingError("Fade times must be between 0 and 3600 seconds.")
    if sound is not None and session.project.kind != "live2d":
        raise AnimationEditingError("This type of motion has no sound entry.")
    if new == old and not fades and sound is None:
        return
    project = session.project
    motion = copy.deepcopy(project._animation(name))
    live = project.kind == "live2d"

    def scale(time):
        # Keep a key exactly on the end mark, even for non-integral FPS.
        return _number(new.duration if time == old.duration else time / old.duration * new.duration, "time")

    shot = camera.track(project, name)
    colors = live2d_colors.tracks(project, name) if live else ()
    if stretch and old.duration and old.duration != new.duration:
        shot = shot.retimed(scale)
        colors = tuple(row.retimed(scale) for row in colors)
        if live:
            _scale_live(motion, scale)
        else:
            _scale_spine(motion, scale, project.version.startswith("4."))
    if live:
        motion["Meta"].update(Duration=new.duration, Fps=new.fps, Loop=new.loop)
        for key, value in (fades or {}).items():
            if value is None:
                motion["Meta"].pop(key, None)
            else:
                motion["Meta"][key] = value
        if any(c["Segments"][-2] > new.duration for c in motion["Curves"]):
            raise AnimationEditingError("The shorter duration would cut off keys. Enable time stretching.")
        _motion_meta(motion)
    elif _duration(motion) > new.duration:
        raise AnimationEditingError("The shorter duration would cut off keys. Enable time stretching.")
    shot.checked(new.duration)
    if colors:
        live2d_colors.read(live2d_colors.data(colors), new.duration)

    def apply():
        if live:
            project.motions[name] = motion
            if fades:
                entry = session._motion_entry(name, create=True)
                entry.update({k: -1. if v is None else v for k, v in fades.items()})
            if sound is not None:
                session._attach_voice(name, sound)
        else:
            project.document["animations"][name] = motion
            if old.loop != new.loop:
                for item in (project.wrapper or {}).get("motions", {}).get(name, ()):
                    if isinstance(item, dict) and item.get("file") == name:
                        item["wrap_mode"] = int(new.loop)
        project.settings[name] = {"duration": new.duration, "fps": new.fps, "loop": new.loop}
        camera.store(project, name, shot)
        if colors:
            live2d_colors.store(project, name, colors)
        project.modified.add(name)

    _commit(session, apply)


@dataclass(frozen=True)
class Marker:
    time: float
    value: str
    integer: int | None = None
    number: float | None = None
    text: str | None = None


def markers(session, name: str) -> tuple[Marker, ...]:
    if not name:
        return ()
    project = session.project
    motion = project._animation(name)
    if project.kind == "live2d":
        return tuple(Marker(row["Time"], row["Value"]) for row in motion.get("UserData", ()))
    return tuple(Marker(row.get("time", 0.0), row["name"], row.get("int"), row.get("float"), row.get("string"))
                 for row in motion.get("events", ()))


def check_event(fields: dict) -> None:
    integer = fields.get("int", 0)
    if type(integer) is not int or not -2147483648 <= integer <= 2147483647:
        raise AnimationEditingError("Event integer must fit in 32 bits.")
    for key in ("float", "volume", "balance"):
        if key in fields:
            _number(fields[key], key)
    text = fields.get("string", "")
    if not isinstance(text, str) or "\0" in text:
        raise AnimationEditingError("Invalid event string.")


def edit_marker(session, name: str, index: int | None, marker: Marker | None) -> None:
    """Add, update or remove a marker. Events at the same time retain their order."""
    project = session.project
    live = project.kind == "live2d"
    field, when = ("UserData", "Time") if live else ("events", "time")
    motion = project._animation(name)
    rows = copy.deepcopy(motion.get(field, []))
    if index is not None and not 0 <= index < len(rows):
        raise AnimationEditingError("This event no longer exists.")
    if marker is None:
        if index is None:
            raise AnimationEditingError("Choose an event to delete.")
        rows.pop(index)
    else:
        if not 0 <= _number(marker.time, "time") <= timing(session, name).duration:
            raise AnimationEditingError("Event time is outside the animation.")
        if not isinstance(marker.value, str) or not marker.value.strip() or "\0" in marker.value:
            raise AnimationEditingError("Enter a nonempty event name or value.")
        row = rows[index] if index is not None else {}
        if live:
            row.update(Time=marker.time, Value=marker.value)
        else:
            row.update(time=marker.time, name=marker.value)
            for key, value in (("int", marker.integer), ("float", marker.number), ("string", marker.text)):
                if value is None:
                    row.pop(key, None)
                else:
                    row[key] = value
            check_event(row)
        if index is None:
            rows.append(row)
        rows.sort(key=lambda event: event.get(when, 0))
    if rows == motion.get(field, []):
        return

    def apply():
        if rows:
            motion[field] = rows
        else:
            motion.pop(field, None)
        if live:
            _motion_meta(motion)
        elif marker is not None:
            project.document.setdefault("events", {}).setdefault(marker.value, {})
        project.modified.add(name)

    _commit(session, apply)
