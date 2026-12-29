"""Loose images, atlas rebuilds, imported artwork, edge extrusion and rollback."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from PIL import Image, ImageChops, ImageStat

from app.core import atlas_pack
from app.core.animation_render import checked_frame
from app.core.loading import load_model
from app.core.spine_repack import Insert, Regions, Settings
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession
from app.studio.spine_atlas import parse_atlas


class AtlasPackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "actor"
        self.images = self.source / "images" / "眉"
        self.images.mkdir(parents=True)
        self.skeleton = self.source / "export" / "hero.json"
        self.skeleton.parent.mkdir()
        self.data = {
            "skeleton": {"spine": "4.3.75-beta", "images": "./images/", "width": 12, "height": 12},
            "bones": [{"name": "root"}],
            "slots": [{"name": "top", "bone": "root", "attachment": "eye"}],
            "skins": [{"name": "default", "attachments": {"top": {
                "eye": {"path": "眉/eye", "width": 12, "height": 12,
                        "sequence": {"count": 3, "start": 1, "digits": 2, "setup": 1}}}}}],
            "animations": {"Loop": {"bones": {"root": {"rotate": [{"value": 0}, {"time": 1, "value": 90}]}}}}}
        self.skeleton.write_text(json.dumps(self.data))
        for index in range(1, 4):
            image = Image.new("RGBA", (12, 12))
            image.paste((50 * index, 90, 10, 255), (0, 2, 11, 9))
            image.save(self.images / f"eye{index:02}.png")
        Image.new("RGBA", (2, 2), "red").save(self.images / "unused.png")

    def open(self, path):
        session = SpineEditorSession.open(path)
        self.addCleanup(session.close)
        return session

    def test_asset_cache_filtered_and_versioned(self):
        model = load_model(self.skeleton)
        self.assertFalse(model.validate().errors)
        self.assertEqual(model.atlas, load_model(self.skeleton).atlas)
        self.assertEqual([r.name for r in parse_atlas(model.atlas[0]).regions], [f"眉/eye0{i}" for i in range(1, 4)])
        self.assertEqual(list(self.source.rglob("*.atlas")), [])
        before = self.open(self.skeleton)
        Image.new("RGBA", (13, 12), "white").save(self.images / "eye03.png")
        self.assertNotEqual(model.atlas, load_model(self.skeleton).atlas)
        self.assertEqual(before.atlas_regions()[2]["size"], (12, 12))
        self.assertEqual(Regions(self.open(self.skeleton)).size("眉/eye03"), (13, 12))

    def test_scope_missing_symlink_and_collision(self):
        key = self.data["skins"][0]["attachments"]["top"]["eye"]
        for path in ("../eyes", "/tmp/eyes", "ok\nsecond.png", "c:/eyes"):
            key["path"] = path
            with self.assertRaises(AnimationEditingError):
                atlas_pack.find_images(self.skeleton, self.data)
        key["path"] = "眉/eye"
        source = self.images / "eye01.png"
        source.rename(self.root / "private.png")
        with self.assertRaises(AnimationEditingError):
            self.open(self.skeleton)
        try:
            source.symlink_to(self.root / "private.png")
        except OSError:
            pass
        else:
            with self.assertRaises(AnimationEditingError):
                self.open(self.skeleton)
            source.unlink()
        (self.root / "private.png").rename(source)
        Image.new("RGB", (2, 2)).save(source.with_suffix(".jpg"))
        with self.assertRaises(AnimationEditingError):
            self.open(self.skeleton)

    def test_multiple_pages_and_inserted_artwork(self):
        session = self.open(self.skeleton)
        session.set_bone_transform("root", {"x": 3})
        raw = self.images / "unused.png"
        updates = (Insert.read("眉/eye02", raw), Insert.read("New", raw))
        sources = Regions(session, updates)
        before = session._signature()
        with self.assertRaisesRegex(AnimationEditingError, "Expected"):
            sources.plan(Settings())
        settings = Settings(limit=16, padding=2, fit="stretch")
        layout = sources.plan(settings)
        self.assertGreaterEqual(len(layout.pages), 3)
        target = self.root / "exported"
        with self.assertRaises(InterruptedError):
            sources.save(target, settings, cancelled=lambda: True)
        self.assertFalse(target.exists())
        path = sources.save(target, settings, timeline={"motion": "Loop", "time": .5})
        self.assertEqual(before, session._signature())
        self.assertTrue(session.dirty)
        self.assertIsNone(session.last_saved_path)
        self.assertTrue(session.can_undo)
        again = self.open(path)
        self.assertEqual(again.document["bones"][0]["x"], 3)
        self.assertEqual(again.editor_timeline, {"motion": "Loop", "time": .5})
        rebuilt = Regions(again)
        self.assertEqual(set(rebuilt.originals), {"New", "眉/eye01", "眉/eye02", "眉/eye03"})
        self.assertEqual(rebuilt.fetch("眉/eye02", "exact").getpixel((2, 0)), (255, 0, 0, 255))
        old = Regions(session).fetch("眉/eye02", "exact")
        self.assertIsNone(old.crop((0, 0, 12, 2)).getbbox())
        self.assertEqual(rebuilt.fetch("眉/eye01", "exact").tobytes(), Regions(session).fetch("眉/eye01", "exact").tobytes())
        self.assertFalse(load_model(path).validate().errors)

    def test_trim_box_and_edge_extrusion(self):
        session = self.open(self.skeleton)
        sources = Regions(session)
        settings = Settings(trim="tight", padding=3)
        plan = sources.plan(settings)
        page = plan.pages[0]
        first, x, y = page.entries[0]
        self.assertEqual(first.box, (0, 2, 11, 9))
        preview = sources.preview(plan, settings, 0)
        self.assertEqual(preview.getpixel((x - 3, y - 3)), (50, 90, 10, 255))
        reduced = self.open(sources.save(self.root / "tight", settings))
        new = self.images / "expanded.png"
        Image.new("RGBA", (12, 12), (55, 44, 33, 99)).save(new)
        original = reduced.atlas_regions()[0]
        with self.assertRaisesRegex(AnimationEditingError, "trim"):
            reduced.replace_atlas_region(original["atlas"], original["id"], new)
        updated = Regions(reduced, [Insert.read(original["name"], new)])
        restored = self.open(updated.save(self.root / "full", Settings(trim="full")))
        with Image.open(new) as painted:
            self.assertEqual(Regions(restored).fetch(original["name"], "exact").tobytes(), painted.tobytes())

    async def test_spine_pixels_repacked_poses(self):
        fired = False
        for family in ("3.8", "4.3"):
            source = ROOT / ".models/spine" / family / "spineboy/spineboy-pro.json"
            if not source.exists() or not anim.available("spine", family=family):
                continue
            fired = True
            doc = self.open(source)
            version = doc.project.version
            output = Regions(doc).save(self.root / family, Settings())
            self.assertEqual(self.open(output).project.version, version)
            images = []
            for path in (source, output):
                actor = EditorSpine(path, atlas=list(load_model(path).atlas) or None, animation="walk",
                                    loop=False, width=200, height=250, pixel_ratio=1, inspect_pose=False)
                async with actor.session() as session:
                    images.append((await checked_frame(session, 0, ("seek", .4))).image().convert("RGBA"))
            self.assertLess(sum(ImageStat.Stat(ImageChops.difference(*images)).mean) / 4, .12)
        if not fired:
            self.skipTest("No local Spine model")
