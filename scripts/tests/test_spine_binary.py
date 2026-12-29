"""Same-version 4.3 binary editing, with no native converter or downgraded rig."""
from __future__ import annotations

import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from render_checks import assert_render

from app.core import spine_binary
from app.core.animation_render import checked_frame
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession

MODEL = ROOT / ".models/spine/4.3/spineboy/spineboy-pro.skel"


def text(value):
    raw = value.encode()
    return bytes((len(raw) + 1,)) + raw


def floats(*values):
    return struct.pack(f">{len(values)}f", *values)


def minimal():
    # Essential data only. One bone, no textures, a rotation with a free Bezier.
    head = bytes(8) + text("4.3.75-beta") + floats(0, 0, 1, 1, 100) + bytes((0, 0, 1))
    root = text("基") + floats(0, 0, 0, 1, 1, 0, 0) + bytes(1) + floats(0) + bytes(1)
    empty = bytes(5)
    action = bytes((1,)) + text("Turn") + bytes((1, 0, 1, 0, 1, 0, 2, 1))
    frames = floats(0, -15, 1, 35) + bytes((2,)) + floats(.25, 20, .75, 30)
    return head + root + empty + action + frames + bytes(9)


class BinaryTest(unittest.IsolatedAsyncioTestCase):
    def test_essential_only(self):
        document = spine_binary.decode(minimal())
        self.assertEqual(document["skeleton"]["spine"], "4.3.75-beta")
        self.assertEqual(document["bones"][0]["name"], "基")
        keys = document["animations"]["Turn"]["bones"]["基"]["rotate"]
        self.assertEqual(keys, [{"time": 0., "value": -15., "curve": [.25, 20., .75, 30.]}, {"time": 1., "value": 35.}])

    def test_truncation_counts_revision_and_nonfinite(self):
        data = minimal()
        for bad in (data + b"x", data.replace(b"4.3.", b"4.2."), data.replace(floats(100.), floats(float("nan"))),
                    data.replace(text("基"), b"\xff" * 5), *(data[:i] for i in range(len(data)))):
            with self.assertRaises(AnimationEditingError):
                spine_binary.decode(bad)

    @unittest.skipUnless(MODEL.exists(), "requires local 4.3 skeleton")
    async def test_original_and_editable_pose_match_then_survive_a_save(self):
        if not anim.available("spine", family="4.3"):
            self.skipTest("requires a local 4.3 runtime")
        digest = hashlib.sha256(MODEL.read_bytes()).digest()
        with patch("app.studio.spine_converter.discover_native_converter", return_value=None):
            doc = SpineEditorSession.open(MODEL)
        self.addCleanup(doc.close)
        self.assertEqual(doc.project.version, spine_binary.read(MODEL)["skeleton"]["spine"])

        async def frames(path, atlas=None):
            player = EditorSpine(path, atlas=atlas, width=160, height=210, pixel_ratio=1, animation="walk", loop=False,
                                 inspect_pose=False)
            async with player.session() as conn:
                await checked_frame(conn, 0)
                return [(await checked_frame(conn, 0, ("seek", t))).image() for t in (0., .25, .47)]

        original = await frames(MODEL, MODEL.with_name("spineboy.atlas"))
        for expected, actual in zip(original, await frames(doc.write_preview()[0]), strict=True):
            assert_render(self, expected, actual)
        assert_render(self, original[0], original[-1], changed=True)
        doc.key_bone_pose("walk", "head", .25, {"rotation": 83.})
        edited = await frames(doc.write_preview()[0])
        assert_render(self, edited[1], original[1], changed=True)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(doc.save_copy(Path(folder) / "copy")["model_path"])
            self.assertEqual(path.suffix, ".json")
            for expected, actual in zip(edited, await frames(path), strict=True):
                assert_render(self, expected, actual)
            again = SpineEditorSession.open(path)
            self.addCleanup(again.close)
            self.assertEqual(again.project.version, doc.project.version)
            self.assertEqual(doc.get_bone_track("walk", "head", "rotate"), again.get_bone_track("walk", "head", "rotate"))
        self.assertEqual(hashlib.sha256(MODEL.read_bytes()).digest(), digest)
