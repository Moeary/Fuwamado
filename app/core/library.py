"""Local catalog. Keep stable identities across scans, source moves and data-directory moves."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .library_schema import (
    LINKED,
    MANAGED,
    RECEIVED,
    LibraryError,
    encode,
    local_name,
    location,
    migrate,
    private_root,
    resolve,
    transaction,
)
from .library_schema import SCHEMA_VERSION as SCHEMA_VERSION
from .models import LibraryEntry, LibraryFolder, ScanResult

_ANY = object()


@dataclass(frozen=True)
class DesktopMove:
    layout: str
    slot: int
    old_id: int | None
    original: Path
    new_id: int
    copy: Path
    settings: str


def _relative(path: Path, folder: Path) -> str:
    if not folder.is_absolute() or not path.is_relative_to(folder):
        raise LibraryError("Model outside the selected folder")
    name = path.relative_to(folder).as_posix()
    local_name(name)
    return name


def _tags(value: str) -> tuple[str, ...]:
    try:
        items = json.loads(value)
    except ValueError:
        return ()
    return tuple(s for s in items if isinstance(s, str)) if isinstance(items, list) else ()


def _file_key(path) -> str:
    """Explicit presets for loose files are addressable without keeping a history of opened paths."""
    return hashlib.sha256(os.fsencode(os.path.normcase(path))).hexdigest()


class Library:
    def __init__(self, path: str | Path):
        self._lock = threading.RLock()
        file = None if str(path) == ":memory:" else Path(path).expanduser().resolve()
        self.data = file.parent if file else Path.cwd()
        if file:
            self.data.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(file or ":memory:", timeout=10, check_same_thread=False)
        try:
            migrate(self._db, file)
        except BaseException:
            self._db.close()
            raise

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def snapshot(self, path: Path) -> tuple[LibraryFolder, ...]:
        """Write a consistent snapshot for a new backup, even with other readers or a journal."""
        path.touch(exist_ok=False)
        copy = sqlite3.connect(path)
        try:
            with self._lock:
                self._db.backup(copy)
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or copy.execute("PRAGMA foreign_key_check").fetchone():
                raise LibraryError("The backup failed verification")
            return self._read_roots(copy, archived=True)
        finally:
            copy.close()

    def _roots(self, archived=False) -> tuple[LibraryFolder, ...]:
        return self._read_roots(self._db, archived)

    def _read_roots(self, db, archived=False):
        rows = db.execute("SELECT id, storage, location, label, archived FROM folders ORDER BY added_at, id")
        return tuple(LibraryFolder(i, str(resolve(name, mode, self.data)), mode, label, archived=bool(hidden))
                     for i, mode, name, label, hidden in rows if archived or not hidden)

    def folders(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(r.path for r in self._roots())

    def inventory(self) -> tuple[tuple[LibraryFolder, ...], tuple[LibraryEntry, ...]]:
        """Read off the UI thread. An unplugged volume must never erase history."""
        with self._lock:
            roots, items = self._roots(archived=True), self.entries(include_missing=True)
        offline = {r.id for r in roots if not self._available(r)}
        entries = tuple(replace(e, missing=True) if e.folder_id in offline else e for e in items)
        counts = Counter(e.folder_id for e in entries)
        missing = Counter(e.folder_id for e in entries if e.missing)
        return (tuple(replace(r, count=counts[r.id], missing=missing[r.id], offline=r.id in offline)
                      for r in roots), entries)

    @staticmethod
    def _available(root: LibraryFolder) -> bool:
        path = Path(root.path)
        try:
            return path.is_absolute() and path.is_dir() and (root.storage == LINKED or path.resolve() == path)
        except (OSError, RuntimeError):
            return False

    def reconcile(self) -> None:
        """Check entry stamps on startup. Only scan changed sources. Never scan an unplugged root."""
        from .scanner import scan

        roots, entries = self.inventory()
        online = {r.id: r for r in roots if not r.offline and not r.archived}
        with self._lock:
            # A v1 catalog knows file stamps, but has no hashes for tracking later renames.
            changed = {key for key, in self._db.execute(
                "SELECT DISTINCT folder_id FROM models WHERE digest='' AND missing=0") if key in online}
        for item in entries:
            if item.folder_id not in online or item.folder_id in changed:
                continue
            try:
                stamp = Path(item.path).stat()
                dirty = item.missing or (stamp.st_mtime_ns, stamp.st_size) != (item.mtime_ns, item.size)
            except OSError:
                dirty = not item.missing
            if dirty:
                changed.add(item.folder_id)
        for key in changed:
            try:
                result = scan(online[key].path)
            except OSError:
                continue
            if result.folder == online[key].path:
                self.apply_scan(result)

    def _insert(self, path: Path, storage: str, label: str, digest: str | None = None) -> int:
        row = self._db.execute("INSERT INTO folders(storage, location, label, added_at, digest) VALUES (?,?,?,?,?)",
                               (storage, location(path, storage, self.data), label, time.time(), digest))
        return row.lastrowid

    def _check_external(self, path: Path) -> None:
        vault = self.data / "vault"
        if path.is_relative_to(vault) or self.data.is_relative_to(path):
            raise LibraryError("Select a source outside the library's private storage")

    def add_folder(self, folder: str | Path, *, storage: str = LINKED) -> str:
        """Coalesce linked subfolders, retaining the IDs of their models."""
        path = Path(folder).expanduser().resolve()
        if storage == LINKED:
            self._check_external(path)
        elif storage != RECEIVED:
            raise LibraryError("Use import to create a private copy")
        with self._lock, transaction(self._db):
            contained = []
            for root in self._roots(archived=True):
                other = Path(root.path)
                if path.is_relative_to(other) or other.is_relative_to(path):
                    if storage != root.storage:
                        raise LibraryError("Overlapping library sources")
                    if path.is_relative_to(other):
                        return root.path
                    contained.append(root)
            parent = self._insert(path, storage, path.name)
            for root in contained:
                prefix = _relative(Path(root.path), path) + "/"
                self._db.execute("UPDATE models SET folder_id=?, relative=? || relative WHERE folder_id=?",
                                 (parent, prefix, root.id))
                self._db.execute("DELETE FROM folders WHERE id=?", (root.id,))
        return str(path)

    def remove_folder(self, folder: str) -> int:
        """Forget a known link or upload. Copies are archived, never silently deleted."""
        with self._lock, transaction(self._db):
            root = next((r for r in self._roots() if r.path == folder), None)
            if not root:
                return 0
            total = self._db.execute("SELECT count(*) FROM models WHERE folder_id=?", (root.id,)).fetchone()[0]
            if root.storage == MANAGED:
                self._db.execute("UPDATE folders SET archived=1 WHERE id=?", (root.id,))
            else:
                self._db.execute("DELETE FROM folders WHERE id=?", (root.id,))
            return total

    def unarchive(self, folder_id: int) -> None:
        with self._lock, transaction(self._db):
            self._db.execute("UPDATE folders SET archived=0 WHERE id=? AND storage=?", (folder_id, MANAGED))

    def relink(self, folder_id: int, result: ScanResult) -> None:
        """Explicitly rebind one linked root after checking for at least one matching model."""
        path = Path(result.folder)
        self._check_external(path)
        with self._lock, transaction(self._db):
            roots = self._roots(archived=True)
            if not any(r.id == folder_id and r.storage == LINKED for r in roots):
                raise LibraryError("Only linked sources can be moved")
            for r in roots:
                if r.id != folder_id and (path.is_relative_to(r.path) or Path(r.path).is_relative_to(path)):
                    raise LibraryError("This folder overlaps an existing source")
            known = self._db.execute("SELECT relative, kind, digest FROM models WHERE folder_id=?", (folder_id,)).fetchall()
            hashes = {(m.kind, m.digest) for m in result.models if m.digest}
            names = {(_relative(Path(m.path), path), m.kind) for m in result.models}
            if known and not any((kind, digest) in hashes if digest else (rel, kind) in names
                                 for rel, kind, digest in known):
                raise LibraryError("No matching model in this folder")
            self._db.execute("UPDATE folders SET location=?, label=? WHERE id=?", (str(path), path.name, folder_id))
            self._apply(folder_id, path, result)

    def install(self, result: ScanResult, label: str, digest: str, identical: Callable[[Path], bool],
                source: Path, *, playback=None) -> tuple[str, bool]:
        """Publish a fully checked, private staging tree and its catalog as a unit."""
        stage = Path(result.folder)
        if (stage.parent != self.data / "vault" or not stage.name.startswith(".import-") or stage.is_symlink()
                or not result.models or not digest):
            raise LibraryError("Invalid import")
        target = None
        try:
            with self._lock, transaction(self._db):
                existing = self._db.execute("SELECT id, location FROM folders WHERE storage=? AND digest=?",
                                            (MANAGED, digest)).fetchone()
                if existing:
                    slot, name = existing
                    destination = resolve(name, MANAGED, self.data)
                    if destination.is_dir() and not destination.is_symlink():
                        if identical(destination):
                            self._db.execute("UPDATE folders SET archived=0 WHERE id=?", (slot,))
                            if self._db.execute("SELECT 1 FROM models WHERE folder_id=? AND missing=1", (slot,)).fetchone():
                                from .scanner import scan

                                self._apply(slot, destination, scan(destination))
                            return str(destination), False
                        # A user edited the private copy externally. Don't overwrite it or lose its history.
                        self._db.execute("UPDATE folders SET digest=NULL WHERE id=?", (slot,))
                        existing = None
                    else:
                        self._db.execute("UPDATE folders SET archived=0 WHERE id=?", (slot,))
                if not existing:
                    destination = stage.parent / uuid.uuid4().hex
                    slot = self._insert(destination, MANAGED, label, digest)
                if destination.exists() or destination.is_symlink():
                    raise LibraryError("Invalid destination for the private copy")
                self._apply(slot, stage, result)
                if not existing:
                    self._inherit(slot, source)
                    if playback and len(result.models) == 1:
                        key = self._db.execute("SELECT id FROM models WHERE folder_id=?", (slot,)).fetchone()[0]
                        self._put(key, "playback", playback, "")
                stage.rename(destination)
                target = destination
        except BaseException:
            if target is not None:
                target.rename(stage)
            raise
        return str(destination), True

    def _inherit(self, folder_id, source):
        """A new private copy starts with the original's named presets, tags and favorite flag."""
        items = self._db.execute("SELECT id, relative FROM models WHERE folder_id=?", (folder_id,)).fetchall()
        rebound = {}
        for new_id, relative in items:
            original = source / local_name(relative)
            table, column, key = self._bucket(original)
            if table == "model_data" and key != new_id:
                rebound[key] = new_id
                self._db.execute("""UPDATE models SET (favorite,alias,tags)=
                    (SELECT favorite,alias,tags FROM models WHERE id=?) WHERE id=?""", (key, new_id))
            self._db.execute(f"""INSERT OR IGNORE INTO model_data
                SELECT ?,section,name,payload FROM {table} WHERE {column}=?""", (new_id, key))
        # If a cast and its extra models were copied together the draft must use the new IDs.
        for new_id in rebound.values():
            for name in ("viewer", "editor"):
                draft = self.record(new_id, "cast", name)
                if isinstance(draft, dict) and isinstance(draft.get("models"), list):
                    draft["models"] = [rebound.get(i, i) if type(i) is int else i for i in draft["models"]]
                    self._put(new_id, "cast", draft, name)

    def entries(self, *, include_missing=False) -> tuple[LibraryEntry, ...]:
        with self._lock:
            roots = {r.id: r for r in self._roots()}
            rows = self._db.execute("""
                SELECT id, folder_id, relative, kind, format, name, mtime_ns, size, added_at, opened_at,
                       favorite, missing, alias, tags, opens FROM models
                WHERE (missing=0 OR ?) ORDER BY name COLLATE NOCASE, relative""", (include_missing,)).fetchall()
        entries = []
        for row in rows:
            i, folder_id, relative = row[:3]
            favorite, missing, alias, tags, opens = row[10:]
            root = roots.get(folder_id)
            if root:
                path = Path(root.path) / local_name(relative)
                entries.append(LibraryEntry(i, str(path), *row[3:10], bool(favorite), folder_id,
                                            root.storage, bool(missing), alias, _tags(tags), opens))
        return tuple(entries)

    def _apply(self, folder_id: int, root: Path, result: ScanResult) -> None:
        """Update exact paths first. Rename by content only for a unique old/new pair."""
        scope = Path(result.folder)
        found = {_relative(Path(m.path), root): m for m in result.models}
        if any(not Path(m.path).is_relative_to(scope) for m in result.models):
            raise LibraryError("Entry outside the scanned folder")
        rows = self._db.execute("SELECT id, relative, kind, digest FROM models WHERE folder_id=?",
                                (folder_id,)).fetchall()
        old = {name: i for i, name, _, _ in rows}
        prior = Counter((kind, h) for _, _, kind, h in rows)
        current = Counter((m.kind, m.digest) for m in found.values())
        absent = {(kind, h): i for i, name, kind, h in rows if name not in found
                  and (root / local_name(name)).is_relative_to(scope) and h and prior[kind, h] == 1}
        self._db.executemany("UPDATE models SET missing=1 WHERE id=? AND missing=0",
                             [(i,) for i, name, _, _ in rows if name not in found
                              and (root / local_name(name)).is_relative_to(scope)])
        now = time.time()
        label, mode = self._db.execute("SELECT label, storage FROM folders WHERE id=?", (folder_id,)).fetchone()
        loose = self._db.execute("SELECT 1 FROM file_data LIMIT 1").fetchone()
        for name, model in found.items():
            if mode == MANAGED and model.name == root.name:
                model = replace(model, name=label)
            key = model.kind, model.digest
            if name not in old and key in absent and current[key] == 1:
                self._db.execute("UPDATE models SET relative=? WHERE id=?", (name, absent[key]))
            self._db.execute("""
                INSERT INTO models(folder_id, relative, kind, format, name, mtime_ns, size, added_at, digest)
                VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(folder_id, relative) DO UPDATE SET
                kind=excluded.kind, format=excluded.format, name=excluded.name, mtime_ns=excluded.mtime_ns,
                size=excluded.size, digest=excluded.digest, missing=0""",
                (folder_id, name, model.kind, model.format, model.name, model.mtime_ns, model.size, now, model.digest))
            if loose:
                key = _file_key(model.path)
                self._db.execute("""INSERT OR IGNORE INTO model_data
                    SELECT m.id, f.section, f.name, f.payload FROM file_data f JOIN models m
                    ON m.folder_id=? AND m.relative=? WHERE f.file_key=?""", (folder_id, name, key))
                self._db.execute("DELETE FROM file_data WHERE file_key=?", (key,))

    def apply_scan(self, result: ScanResult) -> None:
        with self._lock, transaction(self._db):
            for root in self._roots():
                if Path(result.folder).is_relative_to(root.path):
                    self._apply(root.id, Path(root.path), result)
                    return  # If removed or moved during the scan, ignore the result.

    def model_id(self, path: str | os.PathLike[str]) -> int | None:
        """Use the folder and model indexes. Runtime depends on path depth, not the number of imports."""
        p = Path(path)
        if not p.is_absolute() or not p.name:
            return None
        with self._lock:
            if private := private_root(p, self.data):
                root = self._db.execute("SELECT id FROM folders WHERE storage=? AND location=? AND archived=0",
                                        private).fetchone()
                if root:
                    folder = resolve(private[1], private[0], self.data)
                    return self._lookup(root[0], _relative(p, folder))
            for parent in p.parents:
                root = self._db.execute("SELECT id FROM folders WHERE storage=? AND location=? AND archived=0",
                                        (LINKED, str(parent))).fetchone()
                if root:
                    return self._lookup(root[0], _relative(p, parent))
            if os.name == "nt":
                # A Windows picker may change the case of the drive or folder, including non-ASCII names.
                for root in self._roots():
                    if p != Path(root.path) and p.is_relative_to(root.path):
                        return self._lookup(root.id, _relative(p, Path(root.path)))
        return None

    def _lookup(self, folder_id: int, name: str) -> int | None:
        row = self._db.execute("SELECT id FROM models WHERE folder_id=? AND relative=?", (folder_id, name)).fetchone()
        return row[0] if row else None

    def set_favorite(self, entry_id: int, favorite: bool) -> None:
        with self._lock, transaction(self._db):
            self._db.execute("UPDATE models SET favorite=? WHERE id=?", (int(favorite), entry_id))

    def annotate(self, entry_id: int, alias: str, tags) -> None:
        unique = list(dict.fromkeys(s.strip()[:40] for s in tags if s.strip()))[:16]
        with self._lock, transaction(self._db):
            self._db.execute("UPDATE models SET alias=?, tags=? WHERE id=?", (alias.strip()[:120], encode(unique), entry_id))

    def mark_opened(self, path: str | os.PathLike[str]) -> None:
        with self._lock, transaction(self._db):
            self._db.execute("UPDATE models SET opened_at=?, opens=opens+1 WHERE id=?", (time.time(), self.model_id(path)))

    def _bucket(self, model: int | str | Path):
        key = model if isinstance(model, int) else self.model_id(model)
        if key is not None:
            return "model_data", "model_id", key
        return "file_data", "file_key", _file_key(model)

    def record(self, model: int | str | Path, section: str, name: str = ""):
        with self._lock:
            table, column, key = self._bucket(model)
            row = self._db.execute(f"SELECT payload FROM {table} WHERE {column}=? AND section=? AND name=?",
                                   (key, section, name)).fetchone()
        try:
            return json.loads(row[0]) if row else None
        except (ValueError, TypeError, RecursionError):
            return None

    def _put(self, model, section, data, name):
        table, column, key = self._bucket(model)
        self._db.execute(f"""INSERT INTO {table}({column}, section, name, payload) VALUES (?,?,?,?)
            ON CONFLICT({column}, section, name) DO UPDATE SET payload=excluded.payload""",
            (key, section, name, encode(data)))

    def put_record(self, model: int | str | Path, section: str, data, name: str = "") -> None:
        with self._lock, transaction(self._db):
            self._put(model, section, data, name)

    def edit_preset(self, model: int | str | Path, section: str, name: str, data: dict | None) -> None:
        """Preserve changes to other presets made from concurrent sessions."""
        with self._lock, transaction(self._db):
            current = self.record(model, section)
            items = current if isinstance(current, dict) else {}
            if data is None:
                items.pop(name, None)
            else:
                items[name] = data
            self._put(model, section, items, "")

    def migrate_presets(self, records) -> None:
        """Never resurrect old schemes after a model has been forgotten or moved."""
        with self._lock, transaction(self._db):
            if not self._db.execute("INSERT OR IGNORE INTO collections VALUES ('import/schemes.json', 'true')").rowcount:
                return
            for model, section, payload in records:
                table, column, key = self._bucket(model)
                self._db.execute(f"INSERT OR IGNORE INTO {table}({column},section,name,payload) VALUES (?,?,?,?)",
                                 (key, section, "", encode(payload)))

    def collection(self, name: str):
        """Application-wide reusable data, as distinct from preferences in config.json."""
        with self._lock:
            row = self._db.execute("SELECT payload FROM collections WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else None

    def put_collection(self, name: str, data, *, expected=_ANY) -> bool:
        with self._lock, transaction(self._db):
            if expected is not _ANY and self.collection(name) != expected:
                return False
            self._db.execute("""INSERT INTO collections(name, payload) VALUES (?,?)
                ON CONFLICT(name) DO UPDATE SET payload=excluded.payload""", (name, encode(data)))
            return True

    def _activate(self, layout: str):
        self._db.execute("""INSERT INTO collections VALUES ('active_desktop', ?)
            ON CONFLICT(name) DO UPDATE SET payload=excluded.payload""", (encode(layout),))

    def select_desktop(self, layout: str):
        with self._lock, transaction(self._db):
            if not self._db.execute("SELECT 1 FROM desktop WHERE layout=?", (layout,)).fetchone():
                raise LibraryError("Desktop layout no longer exists")
            self._activate(layout)

    def layouts(self) -> tuple[str, tuple[tuple[str, int], ...]]:
        with self._lock:
            counts = tuple(self._db.execute("SELECT layout, count(*) FROM desktop GROUP BY layout ORDER BY layout COLLATE NOCASE"))
            try:
                current = self.collection("active_desktop")
            except (TypeError, ValueError, RecursionError):
                current = ""
            return (current if isinstance(current, str) and current in dict(counts) else ""), counts

    def save_desktop(self, layers, layout: str = "", *, create=False) -> None:
        """Each layer is (model ID or None, fallback for non-library files, playback and window settings)."""
        if (create and not layout) or layout.strip() != layout or len(layout) > 48 or any(ord(c) < 32 for c in layout):
            raise LibraryError("Invalid desktop layout name")
        rows = [(layout, i, key, "" if key else source, encode(settings))
                for i, (key, source, settings) in enumerate(layers)]
        with self._lock, transaction(self._db):
            if create and any(layout.casefold() == name.casefold() for name, _ in self.layouts()[1]):
                raise LibraryError("A desktop layout with this name already exists")
            self._db.execute("DELETE FROM desktop WHERE layout=?", (layout,))
            self._db.executemany("INSERT INTO desktop(layout,slot,model_id,source,settings) VALUES (?,?,?,?,?)", rows)
            if rows:
                self._activate(layout)
            elif self.collection("active_desktop") == layout:
                self._activate("")

    def desktop_moves(self, copies) -> tuple[DesktopMove, ...]:
        """Preview only the saved layers referencing an exact input of this import."""
        pairs = dict(copies)
        if not pairs:
            return ()
        with self._lock:
            by_id = {key: path for path in pairs if (key := self.model_id(path)) is not None}
            moves = []
            for layout, slot, old, source, settings in self._db.execute(
                    "SELECT layout,slot,model_id,source,settings FROM desktop ORDER BY layout,slot"):
                path = by_id.get(old) if old else Path(source)
                if path not in pairs:
                    continue
                copy = pairs[path]
                key = self.model_id(copy)
                if key and key != old:
                    moves.append(DesktopMove(layout, slot, old, path, key, copy, settings))
            return tuple(moves)

    def move_desktop(self, moves: tuple[DesktopMove, ...]) -> None:
        """Retarget the confirmed rows atomically. The source and each copy keep their own presets."""
        with self._lock, transaction(self._db):
            for move in moves:
                available = self._db.execute("""SELECT 1 FROM models m JOIN folders f ON f.id=m.folder_id
                    WHERE m.id=? AND m.missing=0 AND f.archived=0 AND f.storage=?""", (move.new_id, MANAGED)).fetchone()
                if (not available or self.model_id(move.copy) != move.new_id or not move.copy.is_file()
                        or move.copy.resolve() != move.copy or (move.old_id and self.model_id(move.original) != move.old_id)):
                    raise LibraryError("The copied model or its source has changed")
                changed = self._db.execute("""UPDATE desktop SET model_id=?,source=''
                    WHERE layout=? AND slot=? AND model_id IS ? AND source=? AND settings=?""",
                    (move.new_id, move.layout, move.slot, move.old_id,
                     "" if move.old_id else str(move.original), move.settings))
                if changed.rowcount != 1:
                    raise LibraryError("A desktop layout changed while you were choosing")

    def desktop(self, layout: str = "") -> tuple[tuple[str, dict], ...]:
        with self._lock:
            rows = self._db.execute("""SELECT d.source, d.settings, f.location, f.storage, m.relative
                FROM desktop d LEFT JOIN models m ON m.id=d.model_id AND m.missing=0
                LEFT JOIN folders f ON f.id=m.folder_id AND f.archived=0
                WHERE d.layout=? ORDER BY d.slot""", (layout,)).fetchall()
        layers = []
        for fallback, settings, folder, storage, relative in rows:
            source = fallback
            if folder:
                root = resolve(folder, storage, self.data)
                source = str(root / local_name(relative))
                if storage != LINKED and Path(source).resolve() != Path(source):
                    source = ""
            try:
                data = json.loads(settings)
            except ValueError:
                data = None
            layers.append((source, data if isinstance(data, dict) else {}))
        return tuple(layers)
