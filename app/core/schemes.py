"""Saved Live2D looks. Import the old schemes.json without changing it."""
from __future__ import annotations

import json
import logging
import math
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

from ..studio import live2d_colors

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Scheme:
    name: str
    parameters: dict[str, float] = field(default_factory=dict)
    expression: str | tuple[str, ...] = ""
    colors: tuple = ()


def _scheme(name: str, data) -> Scheme | None:
    try:
        values = {str(k): float(v) for k, v in data["parameters"].items()}
        if not all(map(math.isfinite, values.values())):
            return None
        look = data.get("expression") or ""
        if isinstance(look, list) and all(isinstance(s, str) for s in look):
            look = tuple(look)
        if not isinstance(look, (str, tuple)):
            return None
        return Scheme(name, values, look, live2d_colors.read(data.get("colors", []), 0.))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _data(scheme: Scheme) -> dict:
    return {"parameters": scheme.parameters, "expression": scheme.expression,
            **({"colors": live2d_colors.data(scheme.colors)} if scheme.colors else {})}


class Schemes:
    """The application uses SQLite. A standalone schemes file still supports interchange."""

    def __init__(self, path: Path, database=None):
        self._path = path
        self._database = database
        self._lock = threading.Lock()

    def migrate(self, db):
        rows = []
        for path, entries in self._read().items():
            if isinstance(entries, dict):
                rows.append((path, "schemes", {name: _data(s) for name, raw in entries.items()
                                               if (s := _scheme(name, raw)) is not None}))
        if rows:
            db.migrate_presets(rows)

    def _db(self):
        return self._database() if self._database else None

    def _read(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            _log.warning("Could not read %s", self._path, exc_info=True)
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        part = self._path.with_name(self._path.name + ".tmp")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        part.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(part, self._path)

    def of(self, model: str) -> tuple[Scheme, ...]:
        with self._lock:
            db = self._db()
            entries = db.record(model, "schemes") if db is not None else self._read().get(model)
        if not isinstance(entries, dict):
            return ()
        return tuple(s for name, data in entries.items() if (s := _scheme(name, data)) is not None)

    def save(self, model: str, scheme: Scheme) -> None:
        """One with the same name is replaced."""
        with self._lock:
            if (db := self._db()) is not None:
                db.edit_preset(model, "schemes", scheme.name, _data(scheme))
                return
            data = self._read()
            entries = data.get(model)
            data[model] = {**(entries if isinstance(entries, dict) else {}), scheme.name: _data(scheme)}
            self._write(data)

    def remove(self, model: str, name: str) -> None:
        with self._lock:
            if (db := self._db()) is not None:
                db.edit_preset(model, "schemes", name, None)
                return
            data = self._read()
            if isinstance(data.get(model), dict) and data[model].pop(name, None) is not None:
                if not data[model]:
                    del data[model]
                self._write(data)
