"""Read portable motion files and attach compatible clips in a single undo step."""
from __future__ import annotations

import copy
import json
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from ..studio.animation_editing import AnimationEditingError, _duration, _motion_meta, _name, _playable_copy, _read_json
from ..studio.editor_session import playback_document, remove_playback_hold
from ..studio.spine_preview import spine_version_family
from . import spine_motion
from .animation_render import SourceFileError
from .motion_edit import FADES, Timing, _commit, fade_times, timing


@dataclass(frozen=True)
class Clip:
    name: str
    family: str  # 'live2d' or a Spine runtime family
    motion: dict
    settings: Timing
    events: dict


def read(path: Path) -> tuple[Clip, ...]:
    raw = _read_json(path)
    if "Curves" in raw:
        _motion_meta(raw)
        meta = raw["Meta"]
        label = path.name[:-13] if path.name.lower().endswith(".motion3.json") else path.stem
        return (Clip(label, "live2d", raw, Timing(meta["Duration"], meta["Fps"], bool(meta.get("Loop"))), {}),)
    header, items = raw.get("skeleton"), raw.get("animations")
    if not isinstance(header, dict) or not isinstance(items, dict) or not items:
        raise AnimationEditingError("Select a motion3.json file or Spine JSON with animations.")
    family = spine_version_family(header.get("spine"))
    definitions, saved = raw.get("events", {}), raw.get("fuwamado", {})
    if not family or not isinstance(definitions, dict) or not isinstance(saved, dict):
        raise AnimationEditingError("Invalid Spine motion header.")
    clips = []
    for name, motion in items.items():
        options = saved.get(name, {})
        if not isinstance(motion, dict) or not isinstance(options, dict):
            raise AnimationEditingError(f"Invalid Spine motion: {name}")
        duration = options.get("duration", max(.001, _duration(motion)))
        rate = options.get("fps", header.get("fps") or 30)
        if "hold" in options:
            remove_playback_hold(motion, options["hold"], duration)
        clips.append(Clip(name, family, motion, Timing(duration, rate, options.get("loop", False)), definitions))
    return tuple(clips)


def payload(session, name: str) -> dict:
    project = session.project
    motion = project._animation(name)
    if project.kind == "live2d":
        result = _playable_copy(motion)
        for key, value in zip(FADES, fade_times(session, name), strict=True):
            if value is not None:
                result["Meta"][key] = value
        return result
    settings = timing(session, name)
    timed, holds = playback_document({"bones": project.document["bones"], "animations": {name: motion}}, project.settings)
    options = asdict(settings)
    if name in holds:
        options["hold"] = holds[name]
    data = {"skeleton": {"spine": project.version, "fps": settings.fps}, "animations": copy.deepcopy(timed["animations"]),
            "fuwamado": {name: options}}
    events = {e["name"] for e in motion.get("events", ())}
    if events:
        data["events"] = {key: copy.deepcopy(value) for key, value in project.document.get("events", {}).items() if key in events}
    return data


def unmatched(session, clip: Clip) -> tuple[str, ...]:
    if clip.family != "live2d" or session.project.kind != "live2d":
        return ()
    parameters = {p["id"] for p in session.project.parameters}
    return tuple(c["Id"] for c in clip.motion["Curves"] if c["Target"] == "Parameter" and c["Id"] not in parameters)


def attach(session, jobs: tuple[tuple[Clip, str], ...], *, only_matching: bool = False) -> None:
    project = session.project
    live = project.kind == "live2d"
    family = "live2d" if live else spine_version_family(project.version)
    motions, definitions = {}, {}
    groups = session.original_document["FileReferences"].get("Motions", {}) if live else {}
    for clip, name in jobs:
        _name(name)
        if name in motions or name in groups or name in (project.motions if live else project.document.get("animations", {})):
            raise AnimationEditingError(f"Animation/group already exists: {name}")
        if clip.family != family:
            raise AnimationEditingError(f"Choose a matching motion file ({family}).")
        clip.settings.validate()
        motion = copy.deepcopy(clip.motion)
        if live:
            missing = set(unmatched(session, clip))
            if missing:
                if not only_matching:
                    raise AnimationEditingError("Unknown parameters: " + ", ".join(sorted(missing)[:8]))
                motion["Curves"] = [c for c in motion["Curves"] if c["Target"] != "Parameter" or c["Id"] not in missing]
                if not motion["Curves"]:
                    raise AnimationEditingError("The model has none of the requested parameters.")
            _motion_meta(motion)
            _playable_copy(motion)
        else:
            if _duration(motion) > clip.settings.duration:
                raise AnimationEditingError("Imported keys exceed the animation duration.")
            for event, values in spine_motion.validate(project, motion, clip.events).items():
                if event in definitions and definitions[event] != values:
                    raise AnimationEditingError(f"Conflicting event definitions: {event}")
                definitions[event] = values
        motions[name] = (motion, clip.settings)

    def apply():
        if definitions:
            project.document.setdefault("events", {}).update(definitions)
        for name, (motion, settings) in motions.items():
            project.create_animation(name, **asdict(settings))
            if live:
                project.motions[name] = motion
                transitions = {key: motion["Meta"][key] for key in FADES if key in motion["Meta"]}
                if transitions:
                    entry = session._motion_entry(name, create=True)
                    entry.update({key: transitions.get(key, -1.) for key in FADES})
            else:
                project.document["animations"][name] = motion

    if motions:
        _commit(session, apply)


def protect_target(session, target: Path, *, source: Path | None = None) -> None:
    """Protect the working model, its originals and sidecars, even through aliases."""
    project = session.project
    if target.is_symlink():
        raise SourceFileError(str(target))
    if target.exists():
        original = session.source_path if project.kind == "live2d" else session.original_source
        roots = {original.parent, project.source_root}
        paths = {original, project.source_path, project.model_path}
        if source is not None:
            paths.add(source)
            roots.add(source.parent if source.is_file() else source)
        files = {"lpk_spine_editor.json", "lpk_live2d_editor.json", "lpk_animation_project.json",
                 "live2d_parameter_inventory.json", "drawables.json", *project.references}
        paths.update(root / item for root in roots for item in files)
        if any(path.is_file() and target.samefile(path) for path in paths):
            raise SourceFileError(str(target))


def write_json(session, target: Path, data: dict, *, source: Path | None = None) -> None:
    if target.suffix.lower() != ".json":
        raise AnimationEditingError("Select a JSON file.")
    protect_target(session, target, source=source)
    text = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".fuwamado-") as folder:
        pending = Path(folder) / "export.json"
        pending.write_text(text, encoding="utf-8")
        pending.replace(target)
