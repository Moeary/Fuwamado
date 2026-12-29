"""Find model entry files below a folder (``flet_anim.find_models`` reads no textures or runtimes)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import flet_anim as anim

from .models import ScannedModel, ScanResult


def describe(file: anim.ModelFile) -> ScannedModel | None:
    try:
        stat = file.path.stat()
        if file.path.is_symlink() or not file.path.is_file():
            return None
        with file.path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError:
        return None  # removed since the scan listed it
    return ScannedModel(str(file.path), file.kind, file.format, file.name, stat.st_mtime_ns, stat.st_size, digest)


def count_legacy(folder: Path) -> int:
    """Cubism 2 models: a ``.moc`` file, where Cubism 3 and later use ``.moc3``."""
    found = 0
    for _base, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        found += sum(name.lower().endswith(".moc") and not name.startswith(".") for name in files)
    return found


def scan(folder: str | Path) -> ScanResult:
    """Blocking; the interface calls it with ``asyncio.to_thread``. Raises ``OSError`` for a missing folder."""
    root = Path(folder).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    models = tuple(m for m in map(describe, anim.find_models(root)) if m and Path(m.path).is_relative_to(root))
    return ScanResult(str(root), models, count_legacy(root))
