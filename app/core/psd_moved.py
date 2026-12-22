"""PSD projects that came from another computer.

A PSD's ``.lpkpsd.json`` names the unchanged model by its absolute path.  When
the whole project folder was sent, that model is in it, only somewhere else.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

SUFFIX = ".lpkpsd.json"


def _path(text: str) -> PurePath:
    windows = PureWindowsPath(text)
    return windows if windows.drive else PurePosixPath(text)


def _replace(value, change: Callable[[str], str]):
    if isinstance(value, dict):
        return {key: _replace(item, change) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace(item, change) for item in value]
    return change(value) if isinstance(value, str) else value


def _new_place(metadata: Path, model: PurePath, root: Path) -> tuple[PurePath, Path] | None:
    """The old folder and the received one that hold the same path to ``model``; the longest such path counts."""
    around = [p for p in metadata.parents if p.is_relative_to(root)]
    for length in range(len(model.parts) - 1, 0, -1):
        for folder in around:
            if folder.joinpath(*model.parts[-length:]).is_file():
                return type(model)(*model.parts[:-length]), folder
    return None


def relocate(metadata: Path, root: Path) -> bool:
    """Point a description at the model inside ``root``; False when the model was not sent."""
    data = json.loads(metadata.read_text(encoding="utf-8"))
    source = data.get("source_model") if isinstance(data, dict) else None
    if not isinstance(source, str) or not source:
        return False
    found = _new_place(metadata, _path(source), root)
    if found is None:
        return False
    old, new = found

    def change(text: str) -> str:
        path = _path(text)
        return str(new.joinpath(*path.relative_to(old).parts)) if path.is_absolute() and path.is_relative_to(old) else text

    metadata.write_text(json.dumps(_replace(data, change), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True


def receive(root: Path) -> tuple[list[Path], list[Path]]:
    """The PSDs of a sent folder that can be written back, and those whose model or description is missing."""
    good, bad = [], []
    for psd in sorted(root.rglob("*.psd")):
        metadata = psd.with_suffix(SUFFIX)
        try:
            usable = metadata.is_file() and relocate(metadata, root)
        except (OSError, ValueError):
            usable = False
        (good if usable else bad).append(psd)
    return good, bad
