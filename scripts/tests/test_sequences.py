"""Spine 4.1–4.3 sequences: compare authored clocks with actual native pixels."""
import json
import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

import flet_anim as anim
from PIL import Image

from app.core import motion_edit, spine_motion
from app.core.animation_render import checked_frame
from app.core.spine_geometry import Attachment
from app.presentation import clip_edit, skeleton
from app.presentation.spine_images import Binding
from app.spine import EditorSpine
from app.studio.editor_session import SpineEditorSession
from app.studio.spine_sequence import MODES, Sequence, frame_at, frames

COLORS = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]


def numbered(folder, family):
    folder.mkdir()
    sheet = Image.new("RGB", (96, 32))
    lines = ["lights.png", "size: 96,32", "format: RGBA8888", "filter: Linear,Linear", "repeat: none"]
    for i, color in enumerate(COLORS):
        sheet.paste(color, (32 * i, 0, 32 * (i + 1), 32))
        lines.extend((f"led0{i + 1}", f"  xy: {32 * i + 2},2", "  size: 28,28", "  orig: 28,28", "  index: -1"))
    sheet.save(folder / "lights.png")
    (folder / "lights.atlas").write_text("\n".join(lines) + "\n")
    data = {"skeleton": {"spine": family + (".02" if family == "4.3" else ".20")},
            "bones": [{"name": "root"}], "slots": [{"name": "lamp", "bone": "root", "attachment": "led"}],
            "skins": [{"name": "default", "attachments": {"lamp": {"led": {"path": "led02", "width": 28, "height": 28}}}}],
            "animations": {"lights": {"bones": {"root": {"rotate": [{"time": 1.}]}}}}}
    path = folder / "lights.json"
    path.write_text(json.dumps(data))
    if family == "3.8":
        atlas = path.with_suffix(".atlas")
        atlas.write_text(atlas.read_text().replace("  xy:", "  rotate: false\n  xy:").replace(
            "  index:", "  offset: 0,0\n  index:"))
    return path


class SequenceTest(unittest.IsolatedAsyncioTestCase):
    def test_delays_and_limits(self):
        self.assertEqual(Sequence.detect("led02", {"led01", "led02", "led03", "led05"}), Sequence("led", 3, 1, 2, 1))
        seq = Sequence.detect("led2", {"led1", "led2", "led03"})
        self.assertEqual(seq.count, 2)
        self.assertFalse(seq.contains("led01"))
        self.assertIsNone(Sequence.detect("led", {"led1"}))
        for key in [{"mode": "loop"}, {"index": 3}, {"mode": "pingpong", "index": 1 << 20, "delay": .1}]:
            with self.assertRaises(ValueError):
                frames([key], 3)
        keys = frames([{"index": 2, "delay": .1}, {"time": .2, "mode": "pingpongReverse", "index": 3}], 3)
        self.assertEqual(keys[1]["delay"], .1)
        self.assertEqual(frame_at(Sequence("led", 3), keys, .3, "4.2.26"), 2)

    async def test_seven_modes_trim_stretch_reopen(self):
        tested = []
        for family in ("4.1", "4.2", "4.3"):
            if not anim.available("spine", family=family):
                continue
            with self.subTest(version=family), tempfile.TemporaryDirectory() as tmp:
                tested.append(family)
                root = Path(tmp)
                doc = SpineEditorSession.open(numbered(root / "source", family))
                self.addCleanup(doc.close)
                ref = Attachment("default", "lamp", "led")
                binding = Binding.find(doc, ref)
                self.assertFalse(binding.existing)
                binding.change(doc, "", 0., 2).commit(doc)
                self.assertTrue(Binding.find(doc, ref).existing)
                doc.undo()
                self.assertFalse(Binding.find(doc, ref).existing)
                doc.redo()
                binding = Binding.find(doc, ref)
                self.assertEqual(skeleton.region_users(doc.document, "led03"), [("lamp", "led")])
                for mode in MODES:
                    doc.clone_animation("lights", mode)
                    binding.change(doc, mode, .1, 1, mode=mode, delay=.1).commit(doc)
                clip_edit.extract(doc, "pingpongReverse", "cut", .335, .83)
                motion_edit.configure(doc, "loop", motion_edit.Timing(2., 30, False), stretch=True)
                self.assertEqual(binding.keys(doc, "loop")[0]["delay"], .2)
                self.assertEqual(binding.keys(doc, "cut")[0]["index"], 3)
                spine_motion.validate(doc.project, doc.project._animation("cut"), {})
                binding.change(doc, "once", .6, 2).commit(doc)
                binding.change(doc, "once", .6, 0, remove=True).commit(doc)
                self.assertEqual(len(binding.keys(doc, "once")), 1)
                model = doc.save_copy(root / "out")["model_path"]
                saved = SpineEditorSession.open(model)
                self.addCleanup(saved.close)
                again = Binding.find(saved, ref)
                self.assertEqual(again, binding)
                player = EditorSpine(model, animation="hold", loop=False, width=64, height=64, pixel_ratio=1)
                async with player.session() as session:
                    for name in (*MODES, "cut"):
                        keys = again.keys(saved, name)
                        for t in (0., .073, .132, .245, .323, .407, .477, .715, .949):
                            if t >= saved.duration(name):
                                continue
                            frame = await checked_frame(session, 0, ("animation", name, False), ("seek", t))
                            expected = frame_at(again.spec, keys, t, saved.project.version)
                            if name == "cut":
                                self.assertEqual(expected, frame_at(again.spec, again.keys(saved, "pingpongReverse"),
                                                                    t + .335, saved.project.version))
                            self.assertEqual(frame.image().getpixel((32, 32))[:3], COLORS[expected], (name, t))
        if not tested:
            self.skipTest("Spine 4.1–4.3 runtime not installed")
