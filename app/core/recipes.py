"""Small, typed JSON presets. Never replace unrelated model or media files."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path


class SourceFileError(FileExistsError):
    """The chosen target would replace a model, a source asset or another document."""


LIMIT = 2 * 1024 * 1024


def read(path: Path):
    if path.stat().st_size > LIMIT:
        raise ValueError("Preset exceeds 2 MiB.")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path: Path, data: dict):
    if path.suffix.lower() != ".json":
        raise ValueError("Choose a JSON file for the preset.")
    if path.exists() or path.is_symlink():
        try:
            if path.is_symlink():
                raise ValueError
            previous = read(path)
            if not isinstance(previous, dict) or previous.get("format") != data["format"]:
                raise ValueError
        except (OSError, ValueError, RecursionError) as exc:
            raise SourceFileError(str(path)) from exc
    encoded = (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    if len(encoded) > LIMIT:
        raise ValueError("Preset exceeds 2 MiB.")
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".fuwamado-preset-") as folder:
        pending = Path(folder) / "recipe.json"
        pending.write_bytes(encoded)
        pending.replace(path)
