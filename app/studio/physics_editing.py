"""Detached Cubism physics3 editing, validation and project materialization."""
from __future__ import annotations

import copy
import hashlib
import json

from .animation_editing import AnimationEditingError, _asset, _number

AXES = ("X", "Y", "Angle")
VERTEX_FIELDS = ("Mobility", "Delay", "Acceleration", "Radius")


def _object(value, label):
    if not isinstance(value, dict):
        raise AnimationEditingError(f"Expected a physics {label}.")
    return value


def _rows(value, label, minimum=1):
    if not isinstance(value, list) or not minimum <= len(value) <= 4096 or not all(isinstance(v, dict) for v in value):
        raise AnimationEditingError(f"Check physics {label}.")
    return value


def _field(item, key, low=-100000, high=100000):
    value = _number(item.get(key), key)
    if not low <= value <= high:
        raise AnimationEditingError(f"{key} must be between {low} and {high}.")
    return value


def _xy(item, name):
    point = _object(item.get(name), name)
    for key in ("X", "Y"):
        _field(point, key)


def _check_group(group, parameters):
    vertices = _rows(group.get("Vertices"), "particles", 2)
    for i, particle in enumerate(vertices):
        _xy(particle, "Position")
        _field(particle, "Mobility", 0, 1)
        _field(particle, "Delay", 0, 100)
        _field(particle, "Acceleration", -1000, 1000)
        _field(particle, "Radius", 1e-7 if i else 0)
    normalization = _object(group.get("Normalization"), "normalization")
    for key in ("Position", "Angle"):
        bounds = _object(normalization.get(key), key)
        low, default, high = (_field(bounds, k) for k in ("Minimum", "Default", "Maximum"))
        if not low <= default <= high or low == high:
            raise AnimationEditingError(f"Invalid {key} normalization range.")
    for kind, target in (("Input", "Source"), ("Output", "Destination")):
        for row in _rows(group.get(kind), kind):
            source = _object(row.get(target), target)
            identifier = source.get("Id")
            if (source.get("Target") != "Parameter" or not isinstance(identifier, str) or not identifier
                    or parameters is not None and identifier not in parameters):
                raise AnimationEditingError(f"Unknown physics parameter: {identifier}")
            if row.get("Type") not in AXES or type(row.get("Reflect")) is not bool:
                raise AnimationEditingError(f"Check axis and reflection for {identifier}.")
            _field(row, "Weight", 0., 100.)
            if kind == "Output":
                _field(row, "Scale")
                i = row.get("VertexIndex")
                if type(i) is not int or not 1 <= i < len(vertices):
                    raise AnimationEditingError(f"Select a particle from 1 to {len(vertices) - 1} for {identifier}.")


def validate(data, parameters=None):
    """Recount arrays before a native SDK load. Preserve extensions in a private copy."""
    doc = copy.deepcopy(_object(data, "document"))
    if doc.get("Version") != 3:
        raise AnimationEditingError("Choose a Cubism physics3.json file.")
    meta = _object(doc.get("Meta"), "metadata")
    settings = _rows(doc.get("PhysicsSettings"), "groups")
    if "Fps" in meta and meta["Fps"] != 0:
        _field(meta, "Fps", 1., 1000.)
    forces = _object(meta.get("EffectiveForces"), "forces")
    _xy(forces, "Gravity")
    _xy(forces, "Wind")
    ids = set()
    for group in settings:
        name = group.get("Id")
        if not isinstance(name, str) or not name or name in ids:
            raise AnimationEditingError("Physics groups need unique IDs.")
        ids.add(name)
        _check_group(group, parameters)
    if "PhysicsDictionary" in meta:
        _rows(meta["PhysicsDictionary"], "group labels", 0)
    meta.update(PhysicsSettingCount=len(settings), TotalInputCount=sum(len(g["Input"]) for g in settings),
                TotalOutputCount=sum(len(g["Output"]) for g in settings), VertexCount=sum(len(g["Vertices"]) for g in settings))
    json.dumps(doc, allow_nan=False)
    return doc


def labels(data):
    return {row["Id"]: row["Name"] for row in data["Meta"].get("PhysicsDictionary", ())
            if isinstance(row.get("Id"), str) and isinstance(row.get("Name"), str)}


def label(data, identifier, name):
    items = data["Meta"].setdefault("PhysicsDictionary", [])
    if not name:
        items[:] = [row for row in items if row.get("Id") != identifier]
    else:
        for item in items:
            if item.get("Id") == identifier:
                item["Name"] = name
                return
        items.append({"Id": identifier, "Name": name})


def particle(y=8.):
    return {"Position": {"X": 0., "Y": y}, "Mobility": .9, "Delay": .8,
            "Acceleration": 1., "Radius": 8. if y else 0.}


def add_group(data, identifiers):
    setting = data["PhysicsSettings"]
    existing = {item["Id"] for item in setting}
    name = next(f"PhysicsSetting{i}" for i in range(1, len(setting) + 2) if f"PhysicsSetting{i}" not in existing)
    source = "ParamAngleX" if "ParamAngleX" in identifiers else next(iter(identifiers))
    target = next((k for k in identifiers if "hair" in k.lower()), next((k for k in identifiers if k != source), source))
    setting.append({"Id": name,
                    "Input": [{"Source": {"Target": "Parameter", "Id": source}, "Type": "X", "Weight": 100., "Reflect": False}],
                    "Output": [{"Destination": {"Target": "Parameter", "Id": target}, "Type": "Angle", "Weight": 100.,
                                "Scale": 1., "VertexIndex": 1, "Reflect": False}],
                    "Vertices": [particle(0.), particle()],
                    "Normalization": {k: {"Minimum": -10., "Maximum": 10., "Default": 0.} for k in ("Position", "Angle")}})


def original(session):
    relative = session.original_document["FileReferences"].get("Physics")
    if not relative:
        return None
    return json.loads(_asset(session.root, relative).read_text(encoding="utf-8-sig"))


def draft(session):
    data = session.project.physics_edit or original(session)
    if not data:
        data = {"Version": 3, "Meta": {"Fps": 60, "EffectiveForces": {"Gravity": {"X": 0., "Y": -1.},
                "Wind": {"X": 0., "Y": 0.}}}, "PhysicsSettings": []}
        add_group(data, session._parameters_by_id)
    return validate(data, session._parameters_by_id)


def save(session, data):
    edited = validate(data, session._parameters_by_id)
    if edited == original(session):
        edited = {}
    session._record(lambda: setattr(session.project, "physics_edit", edited))


def materialize_physics(project, document, reserved):
    if not project.physics_edit:
        return {}
    data = validate(project.physics_edit)
    digest = hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()[:16]
    stem = "edited_physics/" + digest
    relative, count = stem + ".physics3.json", 1
    while relative.casefold() in reserved:
        count += 1
        relative = f"{stem}-{count}.physics3.json"
    reserved.add(relative.casefold())
    document["FileReferences"]["Physics"] = relative
    return {relative: data}
