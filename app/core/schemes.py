"""Looks the user saved for a model: held Live2D parameters and an expression, in ``schemes.json``."""
from __future__ import annotations

import json
import logging
import math
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Scheme:
    name: str
    parameters: dict[str, float] = field(default_factory=dict)
    expression: str = ""


def _scheme(name: str, data) -> Scheme | None:
    try:
        values = {str(k): float(v) for k, v in data["parameters"].items()}
        if not all(map(math.isfinite, values.values())):
            return None
        return Scheme(name, values, str(data.get("expression") or ""))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


class Schemes:
    """By the model's path; a damaged file or entry is left out."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()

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
            entries = self._read().get(model)
        if not isinstance(entries, dict):
            return ()
        return tuple(s for name, data in entries.items() if (s := _scheme(name, data)) is not None)

    def save(self, model: str, scheme: Scheme) -> None:
        """One with the same name is replaced."""
        with self._lock:
            data = self._read()
            entries = data.get(model)
            data[model] = {**(entries if isinstance(entries, dict) else {}),
                           scheme.name: {"parameters": scheme.parameters, "expression": scheme.expression}}
            self._write(data)

    def remove(self, model: str, name: str) -> None:
        with self._lock:
            data = self._read()
            if isinstance(data.get(model), dict) and data[model].pop(name, None) is not None:
                if not data[model]:
                    del data[model]
                self._write(data)
