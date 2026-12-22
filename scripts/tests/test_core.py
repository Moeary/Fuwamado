import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

from app.config import DEFAULTS, Settings
from app.core import scanner
from app.core.library import Library, LibraryError
from app.core.models import ScannedModel, ScanResult
from app.core.schemes import Scheme, Schemes
from app.core.thumbnails import ThumbnailQueue, cache_file


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()


class SettingsTest(TempCase):
    def test_round_trip_keeps_unknown_keys(self):
        path = self.folder / "settings.json"
        path.write_text('{"future": 1, "theme_mode": "dark"}', encoding="utf-8")
        settings = Settings(path)
        self.assertEqual(settings.get("theme_mode"), "dark")
        settings.set("render_fps", 30)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"future": 1, "theme_mode": "dark", "render_fps": 30})
        self.assertEqual(Settings(path).get("render_fps"), 30)

    def test_damaged_files_and_values_fall_back(self):
        path = self.folder / "settings.json"
        for text in ("{", "[]", '{"theme_mode": "pink", "render_fps": "60", "recovery": 1}'):
            path.write_text(text, encoding="utf-8")
            settings = Settings(path)
            for key in ("theme_mode", "render_fps", "recovery"):
                self.assertEqual(settings.get(key), DEFAULTS[key], (text, key))

    def test_rejects_values_outside_the_choices(self):
        with self.assertRaises(ValueError):
            Settings(self.folder / "s.json").set("theme_mode", "pink")


def model(path: Path, name="hero", mtime=1) -> ScannedModel:
    return ScannedModel(str(path), "spine", "spine-json", name, mtime, 10)


class LibraryTest(TempCase):
    def setUp(self):
        super().setUp()
        self.library = Library(self.folder / "library.db")
        self.addCleanup(self.library.close)
        self.root = self.folder / "models"
        self.root.mkdir()

    def scan(self, *models):
        self.library.apply_scan(ScanResult(str(self.root), models))

    def test_rescan_updates_removes_and_keeps_favorites(self):
        self.library.add_folder(self.root)
        a, b = self.root / "a.json", self.root / "b.json"
        self.scan(model(a, "A"), model(b, "B"))
        first = self.library.entries()[0]
        self.library.set_favorite(first.id, True)
        self.library.mark_opened(a)
        self.scan(model(a, "A2", mtime=2))
        (entry,) = self.library.entries()
        self.assertEqual((entry.id, entry.name, entry.mtime_ns, entry.favorite), (first.id, "A2", 2, True))
        self.assertGreater(entry.opened_at, 0)

    def test_nested_folders_collapse(self):
        inner = self.root / "inner"
        inner.mkdir()
        self.library.add_folder(inner)
        self.assertEqual(self.library.add_folder(self.root), str(self.root))
        self.assertEqual(self.library.folders(), (str(self.root),))
        self.assertEqual(self.library.add_folder(inner), str(self.root))
        self.assertEqual(self.library.folders(), (str(self.root),))

    def test_removing_a_folder_leaves_similar_names_alone(self):
        other = self.folder / "models-2"
        other.mkdir()
        self.library.add_folder(self.root)
        self.library.add_folder(other)
        self.scan(model(self.root / "a.json"))
        self.library.apply_scan(ScanResult(str(other), (model(other / "b.json"),)))
        self.assertEqual(self.library.remove_folder(str(self.root)), 1)
        self.assertEqual([e.path for e in self.library.entries()], [str(other / "b.json")])

    def test_scan_of_a_removed_folder_is_dropped(self):
        self.scan(model(self.root / "a.json"))
        self.assertEqual(self.library.entries(), ())

    def test_newer_schema_is_refused(self):
        path = self.folder / "newer.db"
        db = sqlite3.connect(path)
        db.execute("PRAGMA user_version = 99")
        db.close()
        with self.assertRaises(LibraryError):
            Library(path)


class ScannerTest(TempCase):
    def test_finds_models_and_counts_cubism_2(self):
        (self.folder / "hero").mkdir()
        (self.folder / "hero" / "hero.model3.json").write_text(json.dumps(
            {"Version": 3, "FileReferences": {"Moc": "hero.moc3", "Textures": ["t.png"]}}), encoding="utf-8")
        (self.folder / "bones.json").write_text(json.dumps(
            {"skeleton": {"spine": "4.2.0"}, "bones": [{"name": "root"}]}), encoding="utf-8")
        (self.folder / "old.moc").write_bytes(b"moc")
        (self.folder / "other.json").write_text("{}", encoding="utf-8")
        result = scanner.scan(self.folder)
        self.assertEqual({(m.name, m.kind) for m in result.models}, {("hero", "live2d"), ("bones", "spine")})
        self.assertEqual(result.legacy, 1)

    def test_missing_folder_raises(self):
        with self.assertRaises(OSError):
            scanner.scan(self.folder / "gone")


class ThumbnailTest(unittest.IsolatedAsyncioTestCase):
    async def test_queue_reports_caches_and_skips_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            library = Library(":memory:")
            self.addCleanup(library.close)
            library.add_folder(folder)
            root = folder.resolve()
            library.apply_scan(ScanResult(str(root), (model(root / "bad.json", "bad"), model(root / "ok.json", "ok"))))
            bad, ok = library.entries()
            calls, done = [], []

            async def render(entry, target):
                calls.append(entry.name)
                if entry is bad:
                    raise RuntimeError("broken")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"x")

            queue = ThumbnailQueue(folder / "thumbs", lambda e, p: done.append((e.name, p)), renderer=render)
            for _ in range(2):
                queue.want([bad, ok])
                await asyncio.wait_for(queue._task, 5)
            self.assertEqual(calls, ["bad", "ok"])
            self.assertEqual(done[:2], [("bad", None), ("ok", cache_file(folder / "thumbs", ok))])
            self.assertTrue(queue.failed(bad))
            self.assertIsNotNone(queue.cached(ok))
            await queue.close()


class SchemesTest(TempCase):
    def test_saved_by_model(self):
        path = self.folder / "schemes.json"
        schemes, smile = Schemes(path), Scheme("smile", {"ParamMouth": 1.0}, "F01")
        schemes.save("/a", Scheme("smile"))
        schemes.save("/a", smile)
        schemes.save("/b", Scheme("shy", {"ParamCheek": 0.5}))
        self.assertEqual(Schemes(path).of("/a"), (smile,))
        schemes.remove("/a", "smile")
        self.assertEqual((schemes.of("/a"), len(schemes.of("/b"))), ((), 1))

    def test_damaged_entries_are_left_out(self):
        path = self.folder / "schemes.json"
        path.write_text('{"/a": {"x": {"parameters": {"P": "high"}}, "y": 3, "ok": {"parameters": {"P": 1}}}, "/b": []}', encoding="utf-8")
        self.assertEqual([s.name for s in Schemes(path).of("/a")], ["ok"])
        self.assertEqual(Schemes(path).of("/b"), ())
        path.write_text("{", encoding="utf-8")
        self.assertEqual(Schemes(path).of("/a"), ())


if __name__ == "__main__":
    unittest.main()
