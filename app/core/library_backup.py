"""Offline-ready copies of a local library. External model folders stay linked."""
from __future__ import annotations

import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .library import Library, LibraryError
from .library_schema import LINKED


@dataclass(frozen=True)
class Backup:
    folder: Path
    copies: int
    links: int
    files: int
    size: int


def _files(folder: Path):
    """Do not follow a link or junction that could lead out of a private copy."""
    if folder.resolve(strict=True) != folder or not folder.is_dir():
        raise LibraryError(f"Invalid backup source: {folder.name}")
    for path in folder.iterdir():
        if path.is_symlink() or path.is_junction():
            raise LibraryError(f"Unexpected link in private storage: {path.name}")
        if path.is_dir():
            yield from _files(path)
        elif path.is_file():
            yield path
        else:
            raise LibraryError(f"Unexpected file in private storage: {path.name}")


def backup(db: Library, parent: Path) -> Backup:
    """Publish a fresh data folder only after SQLite and all the private files have been copied."""
    parent = parent.expanduser().resolve(strict=True)
    if parent.is_relative_to(db.data):
        raise LibraryError("Choose a destination outside the data directory")
    base = datetime.now().strftime("Fuwamado-%Y%m%d-%H%M%S")
    destination = parent / f"{base}-{uuid.uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory(dir=parent, prefix=".fuwamado-backup-") as temporary:
        stage = Path(temporary) / "data"
        stage.mkdir(mode=0o700)
        dbfile = stage / "library.db"
        roots = db.snapshot(dbfile)
        files, copies, links = 1, 0, 0
        size = dbfile.stat().st_size

        def copy(path):
            nonlocal files, size
            if path.resolve(strict=True) != path or not path.is_file():
                raise LibraryError(f"Invalid backup file: {path.name}")
            target = stage / path.relative_to(db.data)
            target.parent.mkdir(parents=True, exist_ok=True)
            before = path.stat()
            shutil.copy2(path, target)
            after = path.stat()
            if before.st_size != target.stat().st_size or before.st_mtime_ns != after.st_mtime_ns or before.st_ino != after.st_ino:
                raise LibraryError(f"File changed during backup: {path.name}")
            size += before.st_size
            files += 1

        for root in roots:
            path = Path(root.path)
            if root.storage == LINKED:
                if parent.is_relative_to(path):
                    raise LibraryError("Choose a destination outside linked model folders")
                links += 1
                continue
            for file in _files(path):
                copy(file)
            (stage / path.relative_to(db.data)).mkdir(parents=True, exist_ok=True)
            copies += 1

        config = db.data / "config.json"
        if config.exists():
            copy(config)
        # Old pose/click JSON migrates lazily when its model first opens.
        for kind in ("clicks", "poses"):
            source = db.data / kind
            if source.is_dir() and source.resolve() == source:
                for file in source.iterdir():
                    if re.fullmatch(r"[0-9a-f]{64}\.json", file.name):
                        copy(file)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        stage.rename(destination)
    return Backup(destination, copies, links, files, size)
