"""Cubism expression editing. Never write through a shared source expression file."""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .animation_editing import AnimationEditingError, _name, _number, _read_json, _relative

BLENDS = ("Overwrite", "Add", "Multiply")


@dataclass(frozen=True)
class Operand:
    identifier: str
    value: float
    blend: str = "Overwrite"


@dataclass(frozen=True)
class Expression:
    rows: tuple[Operand, ...] = ()
    fade_in: float = .3
    fade_out: float = .3

    def data(self) -> dict:
        ids = set()
        for row in self.rows:
            if not isinstance(row.identifier, str) or not row.identifier or "\0" in row.identifier or row.identifier in ids:
                raise AnimationEditingError("An expression needs unique parameter IDs.")
            ids.add(row.identifier)
            if row.blend not in BLENDS:
                raise AnimationEditingError(f"Invalid expression blend: {row.blend}")
            _number(row.value, row.identifier)
        for fade in (self.fade_in, self.fade_out):
            if not 0 <= _number(fade, "fade") <= 3600:
                raise AnimationEditingError("Expression fades must be between 0 and 3600 seconds.")
        return {"Type": "Live2D Expression", "FadeInTime": self.fade_in, "FadeOutTime": self.fade_out,
                "Parameters": [{"Id": row.identifier, "Value": row.value, "Blend": row.blend} for row in self.rows]}

    @classmethod
    def parse(cls, data: dict):
        rows = data.get("Parameters")
        if (data.get("Type", "Live2D Expression") != "Live2D Expression" or not isinstance(rows, list)
                or not all(isinstance(row, dict) for row in rows)):
            raise AnimationEditingError("Select a valid Cubism exp3.json expression.")
        result = cls(tuple(Operand(row.get("Id"), row.get("Value"), row.get("Blend", "Add")) for row in rows),
                     data.get("FadeInTime", 1.0), data.get("FadeOutTime", 1.0))
        result.data()
        return result

    @classmethod
    def read(cls, path):
        return cls.parse(_read_json(Path(path)))


def _label(row):
    if isinstance(row, dict) and isinstance(row.get("File"), str):
        return row.get("Name") or Path(row["File"]).name.split(".exp3.")[0]


def _originals(session):
    rows = session.original_document["FileReferences"].get("Expressions") or []
    return {key: row for row in rows if isinstance(key := _label(row), str) and key}


def names(session) -> tuple[str, ...]:
    merged = {**_originals(session), **session.project.expression_edits}
    return tuple(name for name, data in merged.items() if data is not None)


def get(session, name: str) -> Expression:
    if name in session.project.expression_edits:
        if data := session.project.expression_edits[name]:
            return Expression.parse(data)
    elif row := _originals(session).get(name):
        relative = _relative(row["File"])
        if source := session.project.references.get(relative):
            return Expression.read(source)
    raise AnimationEditingError(f"Unknown expression: {name}")


def put(session, name: str, expression: Expression, *, replace=False) -> None:
    existing = name in names(session)
    if existing and not replace:
        raise AnimationEditingError(f"Expression already exists: {name}")
    if not existing:
        _name(name)
    if not expression.rows:
        raise AnimationEditingError("Add one or more expression parameters.")
    data = expression.data()
    known = {p["id"] for p in session.project.parameters}
    if missing := [r.identifier for r in expression.rows if r.identifier not in known]:
        raise AnimationEditingError("Unknown parameters: " + ", ".join(missing[:8]))
    session._record(lambda: session.project.expression_edits.update({name: data}))


def remove(session, name: str) -> None:
    if name not in names(session):
        raise AnimationEditingError(f"Unknown expression: {name}")

    def apply():
        if name in _originals(session):
            session.project.expression_edits[name] = None
        else:
            session.project.expression_edits.pop(name, None)
    session._record(apply)


def _encoded(face: dict) -> bytes:
    return (json.dumps(face, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")


def preview_file(session, face: dict) -> Path:
    """Immutable, session-owned files also let a new renderer reopen an edited face."""
    blob = _encoded(face)
    path = session.root.parent / "expressions" / (hashlib.sha256(blob).hexdigest() + ".exp3.json")
    if not path.is_file():
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(blob)
    return path


def materialize_expressions(project, document: dict, reserved: set[str]) -> dict:
    """Update the detached model JSON, returning new files for the staging area."""
    if not project.expression_edits:
        return {}
    refs = document["FileReferences"]
    rows = list(refs.get("Expressions") or [])
    files = {}
    for name, face in project.expression_edits.items():
        if face is None:
            rows = [row for row in rows if _label(row) != name]
            continue
        stem = "edited_expressions/" + hashlib.sha256(name.encode()).hexdigest()[:16]
        relative, count = stem + ".exp3.json", 1
        while relative.casefold() in reserved:
            count += 1
            relative = f"{stem}-{count}.exp3.json"
        reserved.add(relative.casefold())
        files[relative] = copy.deepcopy(face)
        matches = [row for row in rows if _label(row) == name]
        if matches:
            for row in matches:
                row["File"] = relative
                row["Name"] = name
        else:
            rows.append({"Name": name, "File": relative})
    refs["Expressions"] = rows
    return files
