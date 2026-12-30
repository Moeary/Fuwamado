"""Catalog compatibility, real dependency copies, moves and failure paths. No user library or native SDK."""
import json
import shutil
import sqlite3
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from isolation import isolate

isolate()

import flet_anim as anim

from app.config import Settings
from app.core import reactions, scanner
from app.core.animation_render import ExportOptions
from app.core.export_profiles import Profile, Profiles
from app.core.library import Library, LibraryError
from app.core.library_backup import backup
from app.core.library_schema import LINKED, MANAGED, RECEIVED, SCHEMA_VERSION, local_name, resolve
from app.core.models import ScanResult
from app.core.pose_library import Book, Pose
from app.core.schemes import Scheme, Schemes
from app.core.vault import import_models
from app.presentation.library_view import Query, apply
from app.ui.components.model_details import tags_from
from app.ui.stores.library import LibraryStore


def write_model(root: Path, name="sora", *, texture="textures/blue.png"):
    root.mkdir(parents=True, exist_ok=True)
    settings = root / (name + ".model3.json")
    settings.write_text(json.dumps({"Version": 3, "FileReferences": {
        "Moc": name + ".moc3", "Textures": [texture],
        "Expressions": [{"Name": "Smile", "File": "smile.exp3.json"}],
        "Motions": {"Idle": [{"File": "idle.motion3.json", "Sound": "voice.wav"}]},
    }}), encoding="utf-8")
    (root / (name + ".moc3")).write_bytes(b"MOC3")  # header only, we never render the fixture
    (root / "textures").mkdir(exist_ok=True)
    (root / "textures/blue.png").write_bytes(b"blue")
    (root / "idle.motion3.json").write_text("{}", encoding="utf-8")
    (root / "smile.exp3.json").write_text("{}", encoding="utf-8")
    (root / "voice.wav").write_bytes(b"sample")
    return settings


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name).resolve()
        self.data = folder / "data"
        self.data.mkdir()
        self.path = self.data / "library.db"
        self.root = folder / "模型 & sprites"
        self.file = write_model(self.root)

    def library(self, path=None):
        db = Library(path or self.path)
        self.addCleanup(db.close)
        return db

    def linked(self):
        db = self.library()
        db.add_folder(self.root)
        db.apply_scan(scanner.scan(self.root))
        return db

    def version_one(self):
        db = sqlite3.connect(self.path)
        db.executescript("""
            CREATE TABLE folders (path TEXT PRIMARY KEY, added_at REAL NOT NULL);
            CREATE TABLE models (id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
                format TEXT NOT NULL, name TEXT NOT NULL, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL,
                added_at REAL NOT NULL, opened_at REAL NOT NULL DEFAULT 0, favorite INTEGER NOT NULL DEFAULT 0);
            PRAGMA user_version=1;
        """)
        db.execute("INSERT INTO folders VALUES (?, 11.25)", (str(self.root),))
        db.execute("INSERT INTO models VALUES (42,?,'live2d','model3','sora',16,22,12,99,1)", (str(self.file),))
        db.commit()
        db.close()


class Migration(Case):
    def test_v2_single_layout_becomes_default_and_keeps_links(self):
        db = self.linked()
        old, = db.entries()
        with db._db:
            db._db.executescript("""
                DROP TABLE desktop;
                DROP TABLE collections;
                CREATE TABLE desktop (slot INTEGER PRIMARY KEY, model_id INTEGER REFERENCES models(id) ON DELETE SET NULL,
                    source TEXT NOT NULL, settings TEXT NOT NULL);
                PRAGMA user_version=2;
            """)
            db._db.execute("INSERT INTO desktop VALUES (0, ?, '', ?)", (old.id, json.dumps({"speed": 1.75})))
        db.close()
        current = self.library()
        self.assertEqual(current.layouts(), ("", (("", 1),)))
        self.assertEqual(current.desktop(), ((old.path, {"speed": 1.75}),))
        self.assertTrue((self.data / "library.v2.db").is_file())

    def test_rename_after_upgrading_without_a_manual_scan(self):
        self.version_one()
        db = self.library()
        stat = self.file.stat()
        with db._db:
            db._db.execute("UPDATE models SET size=?,mtime_ns=?", (stat.st_size, stat.st_mtime_ns))
        db.reconcile()
        moved = self.file.rename(self.root / "renamed.model3.json")
        db.reconcile()
        self.assertEqual(db.model_id(moved), 42)
        with patch("app.core.scanner.scan", side_effect=AssertionError("Unchanged folder was scanned")):
            db.reconcile()

    def test_presets_are_not_reimported_after_removing_a_model(self):
        db = self.linked()
        path = self.data / "schemes.json"
        legacy = Schemes(path)
        legacy.save(str(self.file), Scheme("夜晚"))
        legacy.migrate(db)
        db.remove_folder(str(self.root))
        legacy.migrate(db)
        self.assertIsNone(db.record(self.file, "schemes"))

    def test_profiles_preserve_legacy_file_and_detect_other_sessions(self):
        path = self.data / "export_profiles.json"
        first = Profiles().add(Profile.capture("夜", ExportOptions(), True, True))
        first.save(path)
        db = self.library()
        self.assertEqual(Profiles.local(db, path), first)
        other = self.library()
        self.assertTrue(other.put_collection("export_profiles", Profiles().data(), expected=first.data()))
        self.assertFalse(db.put_collection("export_profiles", first.data(), expected=first.data()))
        self.assertEqual(Profiles.local(db, path), Profiles())
        self.assertEqual(Profiles.load(path), first)

    def test_v1_preserves_identity_schemes_and_snapshot(self):
        self.version_one()
        profiles = self.data / "schemes.json"
        original = Scheme("微笑", {"Param": .8}, ("smile",))
        Schemes(profiles).save(str(self.file), original)
        old = profiles.read_bytes()
        db = self.library()
        saved = Schemes(profiles, lambda: db)
        saved.migrate(db)
        item, = db.entries()
        self.assertEqual((item.id, item.favorite, item.opened_at, item.added_at, item.opens), (42, True, 99, 12, 1))
        self.assertEqual(saved.of(item.path), (original,))
        saved.remove(item.path, "微笑")
        saved.migrate(db)
        self.assertEqual(saved.of(item.path), ())
        self.assertEqual(profiles.read_bytes(), old)
        db.apply_scan(scanner.scan(self.root))
        self.assertEqual(db.model_id(self.file), 42)
        snapshot = sqlite3.connect(self.data / "library.v1.db")
        self.addCleanup(snapshot.close)
        self.assertEqual(snapshot.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(snapshot.execute("SELECT path FROM models").fetchone()[0], str(self.file))
        self.assertEqual(db._db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        self.assertEqual(db._db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(db._db.execute("SELECT relative FROM models").fetchone()[0], self.file.name)

    def test_invalid_v1_rolls_back_without_overwriting_a_previous_backup(self):
        self.version_one()
        old = self.data / "library.v1.db"
        old.write_bytes(b"previous")
        connection = sqlite3.connect(self.path)
        connection.execute("DELETE FROM folders")
        connection.commit()
        with self.assertRaises(LibraryError):
            Library(self.path)
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(connection.execute("SELECT id FROM models").fetchone()[0], 42)
        self.assertEqual(old.read_bytes(), b"previous")
        connection.close()

    def test_config_migrates_only_if_needed(self):
        legacy = self.data / "settings.json"
        config = self.data / "config.json"
        legacy.write_text('{"theme_mode":"dark","other":50}', encoding="utf-8")
        self.assertEqual(Settings(config).get("theme_mode"), "dark")
        self.assertTrue(config.exists())
        self.assertEqual(json.loads(config.read_bytes())["other"], 50)
        Settings(config).set("theme_mode", "light")
        self.assertEqual(Settings(config).get("theme_mode"), "light")
        self.assertEqual(json.loads(legacy.read_bytes())["theme_mode"], "dark")
        self.assertFalse(Settings(config).get("restore_desktop"))


class Links(Case):
    def test_startup_file_loss_and_return_preserves_metadata(self):
        db = self.linked()
        first, = db.entries()
        db.set_favorite(first.id, True)
        saved = self.file.read_bytes()
        self.file.unlink()
        db.reconcile()
        self.assertTrue(db.inventory()[1][0].missing)
        self.file.write_bytes(saved)
        db.reconcile()
        self.assertTrue(db.entries()[0].favorite)
        self.assertEqual(db.entries()[0].id, first.id)

    def test_rename_then_unplug_and_relink_keeps_all_personal_data(self):
        db = self.linked()
        entry, = db.entries()
        db.set_favorite(entry.id, True)
        db.mark_opened(entry.path)
        db.put_record(entry.id, "poses", Book("live2d", (Pose("m", (("p", (2.,)),)),)).data())
        db.annotate(entry.id, "  星星 ", tags_from(" 日常，#Blue , 日常、蓝色 \n AI "))
        db.save_desktop([(entry.id, "/never/save", {"mode": "wallpaper"})])
        self.file.rename(self.root / "renamed.model3.json")
        db.apply_scan(scanner.scan(self.root))
        self.assertEqual(db.entries()[0].id, entry.id)
        target = self.root.rename(self.root.parent / "moved")
        self.assertTrue(db.inventory()[1][0].missing)
        self.assertTrue(db.inventory()[0][0].offline)
        db.relink(entry.folder_id, scanner.scan(target))
        new, = db.entries()
        self.assertEqual((new.id, new.favorite, new.opens, new.title), (entry.id, True, 1, "星星"))
        self.assertEqual(new.tags, ("日常", "Blue", "蓝色", "AI"))
        self.assertEqual(apply([new], Query(text="星星 ＢLUE 日常", storage="linked")), (new,))
        self.assertEqual(apply([new], Query(text="renamed", sort="frequent")), (new,))
        self.assertEqual(apply([new], Query(storage="missing")), ())
        self.assertEqual(Book.read(db.record(new.path, "poses")).poses[0].name, "m")
        self.assertEqual(db.desktop(), ((new.path, {"mode": "wallpaper"}),))
        self.assertNotIn("never/save", str(db._db.execute("SELECT * FROM desktop").fetchall()))
        self.assertTrue(Path(new.path).is_file())

    def test_wrong_or_overlapping_relink_and_escaping_scan_are_atomic(self):
        db = self.linked()
        old = db.entries()
        wrong = write_model(self.root.parent / "another", "other")
        with self.assertRaises(LibraryError):
            db.relink(old[0].folder_id, scanner.scan(wrong.parent))
        scan = scanner.scan(self.root)
        with self.assertRaises(LibraryError):
            db.apply_scan(ScanResult(scan.folder, (replace(scan.models[0], path=str(self.root / ".." / "x")),)))
        self.assertEqual(db.entries(), old)
        with self.assertRaises(LibraryError):
            db.add_folder(self.data / "vault" / "my-folder")
        self.assertEqual(db.folders(), (str(self.root),))

    def test_ambiguous_rename_keeps_history_apart(self):
        db = self.linked()
        original, = db.entries()
        db.set_favorite(original.id, True)
        other = self.root / "two.model3.json"
        shutil.copyfile(self.file, other)
        db.apply_scan(scanner.scan(self.root))
        self.file.rename(self.root / "renamed.model3.json")
        db.apply_scan(scanner.scan(self.root))
        self.assertFalse(any(e.favorite for e in db.entries()))
        missing, = apply(db.entries(include_missing=True), Query(storage="missing"))
        self.assertTrue(missing.favorite)
        self.assertEqual(missing.id, original.id)
        (self.root / "renamed.model3.json").rename(self.file)
        db.apply_scan(scanner.scan(self.root))
        self.assertEqual(db.model_id(self.file), original.id)

    def test_presets_for_a_loose_file_attach_on_link(self):
        db = self.library()
        profile = reactions.Profile(automatic=False)
        actions = (SimpleNamespace(key="a"),)
        profile.save(self.root / "profile.json")
        loaded = reactions.load_profile(db, str(self.file), actions, self.root / "profile.json")
        self.assertEqual(loaded, profile)
        db.add_folder(self.root)
        db.apply_scan(scanner.scan(self.root))
        second = self.file.rename(self.root / "new.model3.json")
        db.apply_scan(scanner.scan(self.root))
        self.assertEqual(reactions.load_profile(db, second, actions, self.root / "absent"), profile)
        self.assertIsNone(db.record(second, "clicks", reactions.catalog(())))
        db.remove_folder(str(self.root))
        self.assertTrue(second.exists())
        self.assertEqual(db._db.execute("SELECT count(*) FROM model_data").fetchone()[0], 0)

    def test_nested_link_coalesces_and_stale_scan_is_dropped(self):
        inner = self.root / "nested"
        write_model(inner, "nested")
        db = self.library()
        db.add_folder(inner)
        previous = scanner.scan(inner)
        db.apply_scan(previous)
        first, = db.entries()
        db.add_folder(self.root)
        db.apply_scan(scanner.scan(self.root))
        self.assertEqual(db.model_id(first.path), first.id)
        db.apply_scan(ScanResult(str(inner), ()))
        self.assertEqual(len(db.entries()), 1)
        db.remove_folder(str(self.root))
        db.apply_scan(previous)
        self.assertEqual(db.entries(include_missing=True), ())

    def test_window_layout_write_rollback(self):
        db = self.linked()
        old, = db.entries()
        db.save_desktop([(old.id, "", {"x": -120}), (None, "@lumi", {"mode": "floating"})])
        with self.assertRaises(ValueError):
            db.save_desktop([(old.id, "", {"opacity": float("nan")})])
        self.assertEqual(db.desktop(), ((old.path, {"x": -120}), ("@lumi", {"mode": "floating"})))
        db.remove_folder(str(self.root))
        self.assertEqual(db.desktop()[0][0], "")

    def test_named_layout_race_and_independent_removal(self):
        db, other = self.linked(), self.library()
        model, = db.entries()
        db.save_desktop([(model.id, "", {"speed": 1})])
        db.save_desktop([(model.id, "", {"speed": 2}), (None, "@lumi", {})], "Day", create=True)
        for name in ("DAY", "", "  too long  ", "a" * 49):
            with self.assertRaises(LibraryError):
                other.save_desktop([(None, "@lumi", {})], name, create=True)
        self.assertEqual(other.layouts(), ("Day", (("", 1), ("Day", 2))))
        with self.assertRaises(ValueError):
            other.save_desktop([(None, "@lumi", {"fps": float("nan")})], "Day")
        self.assertEqual(db.desktop("Day")[0][1]["speed"], 2)
        other.select_desktop("")
        db.save_desktop([], "Day")
        self.assertEqual(other.layouts(), ("", (("", 1),)))
        self.assertEqual(other.desktop(), ((model.path, {"speed": 1}),))
        with self.assertRaises(LibraryError):
            other.select_desktop("Day")


class Copies(Case):
    def test_move_only_confirmed_links_and_fallbacks_then_restore_offline(self):
        db = self.linked()
        linked, = db.entries()
        db.save_desktop([(linked.id, "", {"x": 7}), (None, "@lumi", {"x": 33})])
        db.save_desktop([(None, str(self.file), {"speed": .75})], "Night", create=True)
        copied = import_models(db, self.file)
        self.assertEqual(db.desktop()[0][0], str(self.file))  # declining the offer leaves both layouts alone
        repeated = import_models(db, self.file)
        self.assertFalse(repeated.created)
        self.assertEqual(copied.copies, repeated.copies)
        moves = db.desktop_moves(copied.copies)
        self.assertEqual([(m.layout, m.slot) for m in moves], [("", 0), ("Night", 0)])
        db.move_desktop(moves)
        self.assertFalse(db.desktop_moves(copied.copies))
        db.remove_folder(str(self.root))
        self.root.rename(self.root.with_name("unplugged"))
        snap = backup(db, self.root.parent)
        other = self.library(snap.folder / "library.db")
        private, = other.entries()
        self.assertTrue(Path(private.path).is_file())
        self.assertEqual(other.desktop(), ((private.path, {"x": 7}), ("@lumi", {"x": 33})))
        self.assertEqual(other.desktop("Night"), ((private.path, {"speed": .75}),))
        self.assertEqual(other.layouts()[0], "Night")

    def test_move_rolls_back_if_another_window_changes_a_later_slot(self):
        db = self.linked()
        linked, = db.entries()
        db.save_desktop([(linked.id, "", {"x": 1}), (linked.id, "", {"x": 2})])
        copied = import_models(db, self.file)
        moves = db.desktop_moves(copied.copies)
        self.library().save_desktop([(linked.id, "", {"x": 1}), (linked.id, "", {"x": 3})])
        with self.assertRaises(LibraryError):
            db.move_desktop(moves)
        self.assertEqual(db.desktop(), ((linked.path, {"x": 1}), (linked.path, {"x": 3})))
        db.remove_folder(copied.path)
        with self.assertRaises(LibraryError):
            db.move_desktop(moves)

    def test_inherit_settings_once_keep_personal_copy_independent(self):
        db = self.linked()
        original, = db.entries()
        db.set_favorite(original.id, True)
        db.annotate(original.id, "早晨", ("露水",))
        db.put_record(original.id, "clicks", {"rules": [1]}, "catalog")
        import_models(db, self.file)
        copy = next(e for e in db.entries() if e.storage == MANAGED)
        self.assertEqual((copy.favorite, copy.alias, copy.tags), (True, "早晨", ("露水",)))
        self.assertEqual(db.record(copy.path, "clicks", "catalog"), {"rules": [1]})
        db.annotate(copy.id, "蓝色", ())
        db.put_record(copy.id, "clicks", {"rules": [2]}, "catalog")
        self.assertFalse(import_models(db, self.file).created)
        db.remove_folder(str(self.root))
        self.assertEqual(db.entries()[0].title, "蓝色")
        self.assertEqual(db.record(copy.path, "clicks", "catalog"), {"rules": [2]})

    def test_copy_keeps_presets_for_unlinked_files(self):
        db = self.library()
        db.put_record(self.file, "schemes", {"night": {}})
        import_models(db, self.file)
        item, = db.entries()
        self.assertEqual(db.record(item.id, "schemes"), db.record(self.file, "schemes"))

    def test_restore_a_missing_entry_from_an_identical_import(self):
        db = self.library()
        result = import_models(db, self.file)
        original, = db.entries()
        db.apply_scan(ScanResult(result.path, ()))
        self.assertFalse(db.entries())
        self.assertFalse(import_models(db, self.file).created)
        self.assertEqual(db.entries()[0].id, original.id)

    def test_live_dependencies_only_deduplicate_and_follow_the_database(self):
        db = self.library()
        (self.root / "private.txt").write_bytes(b"user data")
        first = import_models(db, self.file)
        self.assertTrue(first.created)
        self.assertEqual((first.count, first.files), (1, 6))
        self.assertFalse((Path(first.path) / "private.txt").exists())
        self.assertFalse(import_models(db, self.root).created)
        entry, = db.entries()
        db.set_favorite(entry.id, True)
        db.save_desktop([(entry.id, "", {"mode": "desktop"})])
        db.put_record(entry.path, "favorite_pose", {"id": 3})
        stored, = db._db.execute("SELECT location FROM folders").fetchone()
        self.assertTrue(stored.startswith("vault/"))
        self.assertNotIn(str(self.root), stored)
        db.close()
        shutil.rmtree(self.root)
        moved = self.data.rename(self.data.parent / "new home")
        db = self.library(moved / "library.db")
        item, = db.entries()
        self.assertEqual((item.id, item.storage, item.favorite), (entry.id, MANAGED, True))
        self.assertTrue(anim.validate_model(item.path, check_images=False).valid)
        self.assertEqual(db.desktop()[0][0], item.path)
        self.assertEqual(db.record(item.path, "favorite_pose"), {"id": 3})

    def test_archive_restore_and_damaged_copy(self):
        db = self.library()
        folder = import_models(db, self.root)
        first, = db.entries()
        db.remove_folder(folder.path)
        self.assertEqual(db.entries(), ())
        self.assertTrue(Path(first.path).is_file())
        self.assertTrue(db.inventory()[0][0].archived)
        db.unarchive(first.folder_id)
        self.assertEqual(db.entries(), (first,))
        db.remove_folder(folder.path)
        self.assertFalse(import_models(db, self.root).created)
        self.assertEqual(db.entries(), (first,))
        (Path(folder.path) / "voice.wav").write_bytes(b"edited copy")
        imported = import_models(db, self.root)
        self.assertTrue(imported.created)
        self.assertNotEqual(imported.path, folder.path)
        self.assertEqual((Path(folder.path) / "voice.wav").read_bytes(), b"edited copy")

    def test_spine_zip_copied_independently(self):
        db = self.library()
        try:
            lumi = anim.sample("spine")
        except FileNotFoundError:
            self.skipTest("The installed platform package has no Lumi sample")
        archive = self.root / "lumi.zip"
        with zipfile.ZipFile(archive, "w") as target:
            for path in lumi.parent.iterdir():
                if path.is_file():
                    target.write(path, "sub/" + path.name)
            target.writestr("sub/unused.txt", b"unused")
        result = import_models(db, archive)
        self.assertEqual(result.copies, ())
        archive.unlink()
        self.assertEqual(result.files, 3)
        entry, = db.entries()
        self.assertEqual(entry.kind, "spine")
        self.assertTrue(anim.validate_model(entry.path).valid)
        self.assertEqual(len(anim.Model.load(entry.path).resources), 3)
        self.assertFalse(import_models(db, lumi).created)
        self.assertEqual(len(db.entries()), 1)

    def test_copy_a_cast_rebinds_model_ids(self):
        second = write_model(self.root / "actor2", "moon")
        db = self.linked()
        cast = {"models": [db.model_id(second), "@lumi"]}
        db.put_record(self.file, "cast", cast, "viewer")
        result = import_models(db, self.root)
        copied = Path(result.path)
        db.remove_folder(str(self.root))
        new = db.record(copied / self.file.name, "cast", "viewer")
        self.assertEqual(new["models"], [db.model_id(copied / "actor2" / second.name), "@lumi"])
        self.assertNotEqual(new, cast)

    def test_missing_or_outside_the_root_never_registers_a_partial_copy(self):
        db = self.library()
        (self.root / "sora.moc3").unlink()
        with self.assertRaises(LibraryError):
            import_models(db, self.file)
        outside = self.root.parent / "outside.png"
        outside.write_bytes(b"out")
        for texture in ("../outside.png", str(self.root / "textures/blue.png")):
            write_model(self.root, texture=texture)
            with self.assertRaises(LibraryError):
                import_models(db, self.file)
        self.assertEqual(db.folders(), ())
        self.assertEqual(tuple((self.data / "vault").iterdir()), ())

    def test_io_error_removes_staging_files(self):
        db = self.library()
        with patch("app.core.vault.shutil.copyfile", side_effect=OSError("out of space")), self.assertRaises(OSError):
            import_models(db, self.root)
        self.assertEqual(tuple((self.data / "vault").iterdir()), ())
        self.assertEqual(db.entries(), ())
        self.assertTrue(self.file.exists())

    def test_lookup_by_path_does_not_materialize_the_library(self):
        db = self.linked()
        private = Path(import_models(db, self.root).path) / self.file.name
        uploaded = self.data / "models" / "incoming"
        received = write_model(uploaded)
        db.add_folder(uploaded, storage=RECEIVED)
        db.apply_scan(scanner.scan(uploaded))
        expected = {Path(e.path): e.id for e in db.entries()}
        self.assertEqual(set(expected), {self.file, private, received})
        with patch.object(db, "_roots", side_effect=AssertionError("enumerated all folders")):
            for path, key in expected.items():
                self.assertEqual(db.model_id(path), key)
                self.assertIsNone(db.model_id(path.with_suffix(".absent")))
        db.remove_folder(str(private.parent))
        self.assertIsNone(db.model_id(private))
        self.assertEqual(db.model_id(self.file), expected[self.file])

    def test_private_names_stay_relative_and_cannot_escape(self):
        for name in ("", ".", "..", "/test", "a/../test", r"..\file", "C:/folder", r"Z:path", "folder//a", "a/C:/x"):
            with self.assertRaises(LibraryError, msg=name):
                local_name(name)
        with self.assertRaises(LibraryError):
            resolve("models/sub/dir", RECEIVED, self.data)
        db = self.library()
        uploaded = self.data / "models" / "incoming"
        write_model(uploaded)
        db.add_folder(uploaded, storage=RECEIVED)
        db.apply_scan(scanner.scan(uploaded))
        item, = db.entries()
        self.assertEqual(item.storage, RECEIVED)
        self.assertEqual(db._db.execute("SELECT location FROM folders").fetchone()[0], "models/incoming")
        with self.assertRaises(LibraryError):
            db.add_folder(uploaded, storage=LINKED)
        with self.assertRaises(LibraryError):
            db.add_folder(self.root, storage=RECEIVED)


class LocalBackup(Case):
    def test_snapshot_restores_archived_files_and_settings_without_copying_a_link(self):
        db = self.linked()
        private = import_models(db, self.root)
        item = next(e for e in db.entries() if e.storage == MANAGED)
        db.set_favorite(item.id, True)
        db.remove_folder(private.path)
        (self.data / "config.json").write_text('{"theme_mode":"dark"}')
        (self.data / "my-password.txt").write_text("unrelated")
        (self.root / "private-file").write_text("external")
        (self.data / "thumbnails").mkdir()
        result = backup(db, self.root.parent)
        self.assertEqual((result.copies, result.links, result.files), (1, 1, 8))
        for name in ("private-file", "my-password.txt", "thumbnails", self.root.name):
            self.assertFalse((result.folder / name).exists())
        new = self.library(result.folder / "library.db")
        self.assertTrue(any(r.archived for r in new.inventory()[0]))
        self.assertEqual(Settings(result.folder / "config.json").get("theme_mode"), "dark")
        new.unarchive(item.folder_id)
        saved = next(e for e in new.entries() if e.id == item.id)
        self.assertTrue(saved.favorite and Path(saved.path).is_relative_to(result.folder) and Path(saved.path).exists())
        self.assertNotEqual(backup(db, self.root.parent).folder, result.folder)
        self.assertEqual(len(db.entries()), 1)

    def test_failed_backup_publishes_nothing_and_refuses_symlinks(self):
        db = self.linked()
        source = import_models(db, self.file)
        target = self.data.parent / "backups"
        target.mkdir()
        for directory in (self.data, self.root):
            with self.assertRaises(LibraryError):
                backup(db, directory)
        with patch("app.core.library_backup.shutil.copy2", side_effect=OSError("full")), self.assertRaises(OSError):
            backup(db, target)
        self.assertEqual(list(target.iterdir()), [])
        shortcut = Path(source.path) / "redirect"
        try:
            shortcut.symlink_to(self.file)
        except OSError:
            self.skipTest("Cannot create symlinks here")
        with self.assertRaises(LibraryError):
            backup(db, target)
        self.assertEqual(list(target.iterdir()), [])
        self.assertTrue(self.file.exists())


class Fallback(unittest.IsolatedAsyncioTestCase):
    async def test_damaged_or_newer_db_is_not_replaced_and_can_retry(self):
        shell = SimpleNamespace(state=SimpleNamespace(runtimes=None), notify=Mock(), desktop=SimpleNamespace(start=AsyncMock()))
        with tempfile.TemporaryDirectory() as directory, patch("app.ui.stores.library.app_data_dir", return_value=Path(directory)):
            dbfile = Path(directory) / "library.db"
            for future in (False, True):
                if future:
                    conn = sqlite3.connect(dbfile)
                    conn.execute("PRAGMA user_version=999")
                    conn.close()
                else:
                    dbfile.write_bytes(b"invalid" * 512)
                snapshot = dbfile.read_bytes()
                store = LibraryStore(shell)
                with self.assertLogs("app.ui.stores.library", level="WARNING"):
                    await store.start()
                self.assertTrue(store.state.loaded and store.state.problem)
                self.assertFalse(store.available())
                self.assertIsNone(store.library)
                self.assertEqual(dbfile.read_bytes(), snapshot)
                dbfile.unlink()
                await store.retry()
                self.assertTrue(store.available())
                self.assertFalse(store.state.problem)
                await store.close()
                await store.close()
                dbfile.unlink()
