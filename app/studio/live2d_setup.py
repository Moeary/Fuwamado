"""Editable model3 group membership, named hit areas and linked pose3 parts."""
from __future__ import annotations

import copy
import hashlib
import json

from .animation_editing import AnimationEditingError, _asset, _number, _read_json
from .live2d_pose import STANDARD, effect_groups

FIELDS = ("Groups", "HitAreas")


def original_pose(session):
    relative = session.original_document["FileReferences"].get("Pose")
    return _read_json(_asset(session.root, relative)) if relative else {}


def check_pose(data, parts=None):
    """Each driven part belongs to exactly one switch or one link."""
    if data == {}:
        return
    if not isinstance(data, dict) or not isinstance(data.get("Groups"), list) or not data["Groups"]:
        raise AnimationEditingError("A pose file needs at least one group.")
    if not 0 <= _number(data.get("FadeInTime", .5), "FadeInTime") <= 60:
        raise AnimationEditingError("Choose a pose fade between 0 and 60 seconds.")
    used = set()
    for group in data["Groups"]:
        if not isinstance(group, list) or not group:
            raise AnimationEditingError("A pose group must contain at least one part.")
        for row in group:
            if not isinstance(row, dict) or not isinstance(row.get("Link", []), list):
                raise AnimationEditingError("Invalid pose part or links.")
            for identifier in [row.get("Id"), *row.get("Link", [])]:
                if not isinstance(identifier, str) or not identifier or parts is not None and identifier not in parts:
                    raise AnimationEditingError(f"Unknown pose part: {identifier}")
                if identifier in used:
                    raise AnimationEditingError(f"Part already assigned: {identifier}")
                used.add(identifier)


def _group(row, kind):
    return isinstance(row, dict) and row.get("Target") == "Parameter" and row.get("Name") == kind


def _area(row):
    return (isinstance(row, dict) and isinstance(row.get("Name"), str) and isinstance(row.get("Id"), str)
            and bool(row["Name"]) and bool(row["Id"]))


class Setup:
    def __init__(self, session):
        self.session = session
        project = session.project
        self.parameters = tuple(session._parameters_by_id)
        mesh = session.mesh_data or {}
        self.parts = tuple(row["id"] for row in mesh.get("parts", []))
        self.drawables = tuple(row["id"] for row in mesh.get("drawables", []))
        # ViewerEX may have added triggers to the source descriptor. Only an
        # explicit edit to that section should replace the source's fields.
        current = {**session.original_document, **{k: project.document[k] for k in project.setup_fields}}
        self.fields = copy.deepcopy({k: current[k] for k in FIELDS if k in current})
        self.pose = copy.deepcopy(project.pose_edit) if project.pose_edit is not None else original_pose(session)
        self.before = self.snapshot()

    def snapshot(self):
        return copy.deepcopy((self.fields, self.pose))

    def restore(self, snapshot):
        self.fields, self.pose = copy.deepcopy(snapshot)

    @property
    def dirty(self):
        return (self.fields, self.pose) != self.before

    def members(self, name):
        return effect_groups(self.fields, self.parameters)[name]

    def group(self, kind, members):
        if kind not in STANDARD:
            raise AnimationEditingError("Unknown Cubism effect group.")
        rows = self.fields.get("Groups", [])
        if not isinstance(rows, list):
            raise AnimationEditingError("Invalid model groups.")
        before = [row for row in rows if _group(row, kind)]
        others = [row for row in rows if not _group(row, kind)]
        if members is not None:
            if (len(members) > 64 or any(v not in self.parameters for v in members)
                    or len(set(members)) != len(members)):
                raise AnimationEditingError("Choose up to 64 distinct model parameters.")
            data = before[0] if before else {"Target": "Parameter", "Name": kind}
            others.insert(rows.index(before[0]) if before else len(rows), {**data, "Ids": list(members)})
        self.fields["Groups"] = others

    @property
    def areas(self):
        areas = {}
        for row in self.fields.get("HitAreas", []) or []:
            if _area(row):
                areas.setdefault(row["Name"], []).append(row["Id"])
        return areas

    def area(self, original, name, members):
        """Update one named area. Retain third-party fields of surviving rows."""
        rows = self.fields.get("HitAreas", [])
        if not isinstance(rows, list) or original and original not in self.areas:
            raise AnimationEditingError("Invalid hit area.")
        if name is not None:
            if not name.strip() or name != name.strip() or any(ord(c) < 32 for c in name):
                raise AnimationEditingError("Enter a hit area name.")
            if name != original and name in self.areas:
                raise AnimationEditingError(f"Area already exists: {name}")
            if not members or any(k not in self.drawables for k in members):
                raise AnimationEditingError("Choose at least one model ArtMesh.")
        selected = [row for row in rows if _area(row) and row["Name"] == original]
        keep = [row for row in rows if row not in selected]
        if name is not None:
            known = {r["Id"]: r for r in selected}
            i = rows.index(selected[0]) if selected else len(rows)
            keep[i:i] = [{**known.get(k, {}), "Id": k, "Name": name} for k in dict.fromkeys(members)]
        self.fields["HitAreas"] = keep

    def switch(self, index, members):
        """Assign an ordered set of primary parts. The first is the default pose."""
        data = copy.deepcopy(self.pose) or {"Type": "Live2D Pose", "Groups": []}
        groups = data["Groups"]
        old = {} if index is None else {r["Id"]: r for r in groups[index]}
        row = [old.get(k, {"Id": k, "Link": []}) for k in members]
        if index is None:
            groups.append(row)
        elif row:
            groups[index] = row
        else:
            groups.pop(index)
        self.replace_pose(data if groups else {})

    def link(self, group, member, links):
        data = copy.deepcopy(self.pose)
        data["Groups"][group][member]["Link"] = list(links)
        self.replace_pose(data)

    def replace_pose(self, data):
        check_pose(data, self.parts)
        self.pose = copy.deepcopy(data)

    def save(self):
        session = self.session
        if self.pose != self.before[1]:
            check_pose(self.pose, self.parts)
        if not self.dirty:
            return

        def apply():
            project = session.project
            changed = set(project.setup_fields)
            for key in FIELDS:
                if self.fields.get(key) != self.before[0].get(key):
                    project.document[key] = copy.deepcopy(self.fields[key])
                    if self.fields.get(key) != session.original_document.get(key):
                        changed.add(key)
                    else:
                        changed.discard(key)
            project.setup_fields = tuple(sorted(changed))
            if self.pose != self.before[1]:
                project.pose_edit = None if self.pose == original_pose(session) else copy.deepcopy(self.pose)
            session.effect_groups = effect_groups(project.document, self.parameters)
        session._record(apply)


def _digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, allow_nan=False).encode()).hexdigest()[:20]


def materialize_setup(project, document, reserved):
    for key in project.setup_fields:
        document[key] = copy.deepcopy(project.document[key])
    if project.pose_edit is None:
        return {}
    if not project.pose_edit:
        document["FileReferences"].pop("Pose", None)
        return {}
    check_pose(project.pose_edit)
    stem = "edited_poses/" + _digest(project.pose_edit)
    path, index = f"{stem}.pose3.json", 1
    while path.casefold() in reserved:
        index += 1
        path = f"{stem}-{index}.pose3.json"
    reserved.add(path.casefold())
    document["FileReferences"]["Pose"] = path
    return {path: project.pose_edit}


def descriptor(session):
    """Use an immutable descriptor per setup. Old SDK processes may still be reading it."""
    project = session.project
    if project.pose_edit is None and not project.setup_fields:
        return session.model_path
    document = _read_json(session.model_path)
    reserved = {k.casefold() for k in project.references}
    for path, data in materialize_setup(project, document, reserved).items():
        target = session.root / path
        if not target.exists():
            session._write_json(target, data)
    target = session.root / f".preview_{_digest(document)}.model3.json"
    if not target.exists():
        session._write_json(target, document)
    return target
