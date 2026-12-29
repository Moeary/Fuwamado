"""Versioned SQLite schema. Keep a readable snapshot and migrate the live DB atomically."""
from __future__ import annotations

import json
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath

from .. import edition

SCHEMA_VERSION = 3
LINKED, MANAGED, RECEIVED = "linked", "managed", "received"
_PRIVATE = {MANAGED: "vault", RECEIVED: "models"}
_COLLECTIONS = "CREATE TABLE IF NOT EXISTS collections (name TEXT PRIMARY KEY, payload TEXT NOT NULL) WITHOUT ROWID"
_DESKTOP = """CREATE TABLE desktop (
    layout TEXT NOT NULL, slot INTEGER NOT NULL, model_id INTEGER REFERENCES models(id) ON DELETE SET NULL,
    source TEXT NOT NULL, settings TEXT NOT NULL, PRIMARY KEY(layout, slot)) WITHOUT ROWID"""

_TABLES = (
    _COLLECTIONS,
    """CREATE TABLE folders (
        id INTEGER PRIMARY KEY AUTOINCREMENT, storage TEXT NOT NULL CHECK(storage IN ('linked','managed','received')),
        location TEXT NOT NULL, label TEXT NOT NULL, added_at REAL NOT NULL,
        digest TEXT, archived INTEGER NOT NULL DEFAULT 0,
        UNIQUE(storage, location), UNIQUE(storage, digest))""",
    """CREATE TABLE models (
        id INTEGER PRIMARY KEY AUTOINCREMENT, folder_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
        relative TEXT NOT NULL, kind TEXT NOT NULL, format TEXT NOT NULL, name TEXT NOT NULL,
        mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, added_at REAL NOT NULL,
        opened_at REAL NOT NULL DEFAULT 0, favorite INTEGER NOT NULL DEFAULT 0,
        digest TEXT NOT NULL DEFAULT '', missing INTEGER NOT NULL DEFAULT 0, alias TEXT NOT NULL DEFAULT '',
        tags TEXT NOT NULL DEFAULT '[]', opens INTEGER NOT NULL DEFAULT 0,
        UNIQUE(folder_id, relative))""",
    "CREATE INDEX recent_models ON models(opened_at DESC)",
    """CREATE TABLE model_data (
        model_id INTEGER NOT NULL REFERENCES models(id) ON DELETE CASCADE,
        section TEXT NOT NULL, name TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(model_id, section, name)) WITHOUT ROWID""",
    """CREATE TABLE file_data (
        file_key TEXT NOT NULL, section TEXT NOT NULL, name TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(file_key, section, name)) WITHOUT ROWID""",
    _DESKTOP,
)


class LibraryError(Exception):
    pass


@contextmanager
def transaction(db):
    # Take a write lock before looking up the old state. A server may have multiple tabs.
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def local_name(name: str) -> Path:
    """Only relative, portable components are ever joined onto a root from the database."""
    if (not name or "\x00" in name or "\\" in name or PureWindowsPath(name).drive
            or any(s in ("", ".", "..") or PureWindowsPath(s).drive for s in name.split("/"))):
        raise LibraryError(f"Invalid relative model path: {name!r}")
    return Path(*name.split("/"))


def location(root: Path, storage: str, data: Path) -> str:
    if storage == LINKED:
        return str(root)
    if storage not in _PRIVATE or root.parent != data / _PRIVATE[storage]:
        raise LibraryError("Invalid private library folder")
    value = root.relative_to(data).as_posix()
    local_name(value)
    return value


def resolve(location: str, storage: str, data: Path) -> Path:
    if storage == LINKED:
        return Path(location)
    relative = local_name(location)
    if storage not in _PRIVATE or len(relative.parts) != 2 or relative.parts[0] != _PRIVATE[storage]:
        raise LibraryError("Invalid private library folder")
    return data / relative


def private_root(path: Path, data: Path) -> tuple[str, str] | None:
    """The first two components locate a private source even if its files are currently offline."""
    if path.is_relative_to(data):
        parts = path.relative_to(data).parts
        if len(parts) >= 3:
            for storage, prefix in _PRIVATE.items():
                if Path(parts[0]) == Path(prefix):
                    return storage, f"{prefix}/{parts[1]}"
    return None


def _backup(db: sqlite3.Connection, path: Path, version: int) -> None:
    # Use SQLite's snapshot, including committed journal pages, without overwriting an older backup.
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".migration-") as folder:
        target = Path(folder) / "snapshot.db"
        copy = sqlite3.connect(target)
        try:
            db.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise LibraryError("The library backup did not pass SQLite's integrity check")
        finally:
            copy.close()
        name = path.with_suffix(f".v{version}.db")
        if name.exists():
            name = path.with_suffix(f".v{version}-{Path(folder).name[-8:]}.db")
        target.replace(name)


def _upgrade(db, data: Path) -> None:
    roots = {}
    for path, added in db.execute("SELECT path, added_at FROM old_folders ORDER BY added_at, path"):
        root = PureWindowsPath(path) if PureWindowsPath(path).drive else PurePosixPath(path)
        mode = RECEIVED if edition.remote() and Path(path).parent == data / "models" else LINKED
        stored = location(Path(path), mode, data)
        result = db.execute("INSERT INTO folders(storage, location, label, added_at) VALUES (?,?,?,?)",
                            (mode, stored, root.name, added))
        roots[root] = result.lastrowid
    # A damaged/overlapping v1 library must not cause a model to point at another root.
    for row in db.execute("SELECT id,path,kind,format,name,mtime_ns,size,added_at,opened_at,favorite FROM old_models"):
        old = row[1]
        model = PureWindowsPath(old) if PureWindowsPath(old).drive else PurePosixPath(old)
        root = next((p for p in model.parents if p in roots), None)
        if root is None:
            raise LibraryError("A model has no matching folder in the old library")
        rel = model.relative_to(root).as_posix()
        local_name(rel)
        db.execute("""INSERT INTO models(id,folder_id,relative,kind,format,name,mtime_ns,size,added_at,opened_at,favorite,opens)
                      VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (row[0], roots[root], rel, *row[2:], int(row[8] > 0)))
    db.execute("DROP TABLE old_models")
    db.execute("DROP TABLE old_folders")


def migrate(db: sqlite3.Connection, path: Path | None) -> None:
    def version():
        return db.execute("PRAGMA user_version").fetchone()[0]

    db.execute("PRAGMA foreign_keys=ON")
    first = version()
    if first == SCHEMA_VERSION:
        return
    if first in (1, 2) and path is not None:
        _backup(db, path, first)
    with transaction(db):
        old = version()
        if old == SCHEMA_VERSION:
            return
        if old > SCHEMA_VERSION:
            raise LibraryError(f"library.db was written by a newer version (schema {old})")
        if old == 1:
            db.execute("ALTER TABLE models RENAME TO old_models")
            db.execute("ALTER TABLE folders RENAME TO old_folders")
        if old == 2:
            db.execute(_COLLECTIONS)
            db.execute("ALTER TABLE desktop RENAME TO old_desktop")
            db.execute(_DESKTOP)
            db.execute("INSERT INTO desktop SELECT '', slot, model_id, source, settings FROM old_desktop")
            db.execute("DROP TABLE old_desktop")
        else:
            for statement in _TABLES:
                db.execute(statement)
        if old == 1:
            _upgrade(db, path.parent)
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise LibraryError("Invalid library links")
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


def encode(data) -> str:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
