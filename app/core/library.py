"""The model library: ``library.db`` (SQLite) in the data folder.

It stores where models are plus what the user added to them (favorites, last
opened).  Model files are never copied, changed or deleted.  Every call
blocks briefly and is safe from any thread.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path

from .models import LibraryEntry, ScannedModel, ScanResult

SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE folders (path TEXT PRIMARY KEY, added_at REAL NOT NULL);
CREATE TABLE models (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    format TEXT NOT NULL,
    name TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    added_at REAL NOT NULL,
    opened_at REAL NOT NULL DEFAULT 0,
    favorite INTEGER NOT NULL DEFAULT 0
);
"""
_COLUMNS = "id, path, kind, format, name, mtime_ns, size, added_at, opened_at, favorite"


def _inside(path: str, folder: str) -> bool:
    return Path(path).is_relative_to(folder)


class LibraryError(Exception):
    pass


class Library:
    def __init__(self, path: str | Path):
        self._lock = threading.RLock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        try:
            self._migrate()
        except BaseException:
            self._db.close()
            raise

    def _migrate(self) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise LibraryError(f"library.db was written by a newer version (schema {version})")
        if version == 0:
            self._db.executescript(f"BEGIN;{_SCHEMA}PRAGMA user_version = {SCHEMA_VERSION};COMMIT;")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ── folders ──────────────────────────────────────────────────────────────

    def folders(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(row[0] for row in self._db.execute("SELECT path FROM folders ORDER BY added_at, path"))

    def add_folder(self, folder: str | Path) -> str:
        """Remember a folder. One inside a known folder is already covered, one around it replaces it."""
        path = str(Path(folder).expanduser().resolve())
        with self._lock, self._db:
            known = self.folders()
            for other in known:
                if _inside(path, other):
                    return other
            self._db.executemany("DELETE FROM folders WHERE path = ?", [(o,) for o in known if _inside(o, path)])
            self._db.execute("INSERT INTO folders VALUES (?, ?)", (path, time.time()))
        return path

    def remove_folder(self, folder: str) -> int:
        """Forget a folder and its models; returns how many. The files stay on disk."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM folders WHERE path = ?", (folder,))
            return self._delete(e.id for e in self.entries() if _inside(e.path, folder))

    def _delete(self, ids: Iterable[int]) -> int:
        rows = [(i,) for i in ids]
        self._db.executemany("DELETE FROM models WHERE id = ?", rows)
        return len(rows)

    # ── models ───────────────────────────────────────────────────────────────

    def entries(self) -> tuple[LibraryEntry, ...]:
        with self._lock:
            rows = self._db.execute(f"SELECT {_COLUMNS} FROM models ORDER BY name COLLATE NOCASE, path").fetchall()
        return tuple(LibraryEntry(*row[:-1], bool(row[-1])) for row in rows)

    def _upsert(self, model: ScannedModel) -> None:
        self._db.execute(
            "INSERT INTO models (path, kind, format, name, mtime_ns, size, added_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(path) DO UPDATE SET kind = excluded.kind, format = excluded.format, name = excluded.name, "
            "mtime_ns = excluded.mtime_ns, size = excluded.size",
            (model.path, model.kind, model.format, model.name, model.mtime_ns, model.size, time.time()),
        )

    def apply_scan(self, result: ScanResult) -> None:
        """Make the models below the scanned folder exactly those found, keeping favorites and history."""
        found = {m.path for m in result.models}
        with self._lock, self._db:
            if not any(_inside(result.folder, known) for known in self.folders()):
                return  # removed while the scan ran
            for model in result.models:
                self._upsert(model)
            self._delete(e.id for e in self.entries() if _inside(e.path, result.folder) and e.path not in found)

    def set_favorite(self, entry_id: int, favorite: bool) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE models SET favorite = ? WHERE id = ?", (int(favorite), entry_id))

    def mark_opened(self, path: str | os.PathLike[str]) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE models SET opened_at = ? WHERE path = ?", (time.time(), str(path)))
