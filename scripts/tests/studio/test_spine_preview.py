import json
import shutil
import tempfile
import unittest
from pathlib import Path

from app.studio.preview.sources import is_spine_preview_source
from app.studio.spine_preview import _atlas_page_names, _match_skeleton_atlases, load_spine_asset


class SpinePreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="spine-preview-test-"))
        self.asset_dir = self.temp / "asset"
        self.asset_dir.mkdir()
        (self.asset_dir / "page.png").write_bytes(b"png-placeholder")
        (self.asset_dir / "page2.png").write_bytes(b"png-placeholder")
        (self.asset_dir / "sample.atlas").write_text(
            "page.png\n"
            "  size: 64,64\n"
            "  format: RGBA8888\n"
            "region-a\n"
            "  xy: 0,0\n"
            "  size: 8,8\n"
            "\n"
            "page2.png\n"
            "  size: 32,32\n"
            "region-b\n"
            "  bounds: 1,2,3,4\n",
            encoding="utf-8",
        )
        (self.asset_dir / "skeleton.json").write_text(
            json.dumps(
                {
                    "skeleton": {"spine": "3.8.75", "width": 10, "height": 12},
                    "bones": [{"name": "root"}],
                    "slots": [{"name": "slot", "bone": "root", "attachment": "region-a"}],
                    "skins": {"default": {"slot": {"region-a": {"type": "region", "path": "region-a"}}}},
                    "animations": {"idle": {}, "walk": {}},
                }
            ),
            encoding="utf-8",
        )
        (self.asset_dir / "model0.json").write_text(
            json.dumps(
                {
                    "skeleton": "skeleton.json",
                    "atlases": [{"atlas": "sample.atlas", "textures": ["page.png", "page2.png"]}],
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_adjacent_models_select_atlas_by_attachment_path(self):
        wrong = self.asset_dir / "aaa.atlas"
        wrong.write_text("page.png\nsize: 64,64\nwrong-region\n  xy: 0,0\n  size: 8,8\n", encoding="utf-8")
        skeleton = self.asset_dir / "skeleton.json"
        data = json.loads(skeleton.read_text(encoding="utf-8"))
        for skins in (
            {"default": {"slot": {"display-name": {"path": "region-a"}}}},
            [{"name": "default", "attachments": {"slot": {"display-name": {"path": "region-a"}}}}],
        ):
            with self.subTest(skins=type(skins).__name__):
                data["skins"] = skins
                skeleton.write_text(json.dumps(data), encoding="utf-8")
                asset = load_spine_asset(skeleton)
                self.assertEqual(list(asset.atlas_paths), [self.asset_dir / "sample.atlas"])

    def test_binary_atlas_selection_uses_export_suffixes(self):
        expected = self.asset_dir / "spineboy-pma.atlas"
        result = _match_skeleton_atlases(self.asset_dir / "spineboy-pro.skel", None,
                                         [self.asset_dir / "coin.atlas", expected])
        self.assertEqual(result, [expected])

    def test_unity_suffixes_and_exact_match(self):
        skeleton = self.asset_dir / "Hero-ess.skel.bytes"
        plain = self.asset_dir / "hero.atlas.txt"
        pma = self.asset_dir / "hero-pma.atlas.bytes"
        exact = self.asset_dir / "hero-ess.atlas"
        self.assertEqual(_match_skeleton_atlases(skeleton, None, [pma, plain]), [plain])
        self.assertEqual(_match_skeleton_atlases(skeleton, None, [pma, plain, exact]), [exact])

    def test_asset_version_and_metadata_are_resolved(self):
        asset = load_spine_asset(self.asset_dir)
        self.assertEqual(asset.spine_version, "3.8.75")
        self.assertEqual(asset.family, "3.8")
        self.assertEqual([path.name for path in asset.atlas_paths], ["sample.atlas"])
        self.assertEqual({path.name for path in asset.texture_paths}, {"page.png", "page2.png"})
        self.assertEqual(asset.skin_names, ("default",))
        self.assertEqual(asset.animation_names, ("idle", "walk"))
        self.assertIn("region-a", asset.attachment_names)
        self.assertTrue(is_spine_preview_source(self.asset_dir))
        self.assertTrue(is_spine_preview_source(self.asset_dir / "model0.json"))

    def test_spine_text_suffixes_are_accepted(self):
        self.assertTrue(is_spine_preview_source(self.asset_dir / "sample.atlas"))
        atlas_txt = self.asset_dir / "sample.atlas.txt"
        atlas_txt.write_text((self.asset_dir / "sample.atlas").read_text(encoding="utf-8"), encoding="utf-8")
        self.assertTrue(is_spine_preview_source(atlas_txt))

    def test_atlas_page_names_do_not_include_region_names(self):
        self.assertEqual(_atlas_page_names(self.asset_dir / "sample.atlas"), ["page.png", "page2.png"])


if __name__ == "__main__":
    unittest.main()
