"""Ordered look choices across picker, renderer reload, and saved looks."""
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim

from app.core.loading import load_model
from app.core.schemes import Scheme, Schemes
from app.live2d import EditorLive2D
from app.presentation import playback, skeleton
from app.spine import EditorSpine

MIX = ROOT / ".models/spine/4.2/mix-and-match/mix-and-match-pro.json"
HARU = ROOT / ".models/live2d/Haru/Haru.model3.json"


class LayersTest(unittest.IsolatedAsyncioTestCase):
    def test_choice_and_named_scheme(self):
        self.assertEqual(playback.look_choice(["a", None, "b", "a", "gone"], ("a", "b")), ("a", "b"))
        self.assertEqual(playback.look_choice(["a", "a"]), "a")
        self.assertEqual(playback.look_choice({"name": "h"}), "")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "schemes.json"
            one, many = Scheme("plain", {}, "face"), Scheme("two", {"eye": .2}, ("nose", "ear"))
            Schemes(path).save("file", one)
            Schemes(path).save("file", many)
            self.assertEqual(Schemes(path).of("file"), (one, many))

    def test_region_uses_last_layer(self):
        doc = {"skins": [{"name": skin, "attachments": {"face": {"picture": {"path": skin}}}}
                         for skin in ("default", "red", "blue")]}
        users = skeleton.region_users
        self.assertFalse(users(doc, "red", ("red", "blue")))
        self.assertEqual(users(doc, "red", ("blue", "red")), [("face", "picture")])
        self.assertEqual(users(doc, "blue", "blue"), [("face", "picture")])

    @unittest.skipUnless(MIX.is_file() and anim.available("spine", family="4.2"), "needs a mixed skin rig")
    async def test_mixed_skin_survives_document_refresh(self):
        actor = EditorSpine(MIX, atlas=list(load_model(MIX).atlas), width=210, height=260, pixel_ratio=1)
        names = ["skin-base", "clothes/dress-blue", "eyes/violet"]
        async with actor.session() as session:
            base = await session.frame(0, ("setup_pose",), ("skin", "skin-base"))
            layers = await session.frame(0, ("skin", names))
            reload = await session.frame(0, ("document", []))
            self.assertEqual(reload.state["skin"], names)
            self.assertNotEqual(layers.image().tobytes(), base.image().tobytes())
            self.assertEqual(layers.image().tobytes(), reload.image().tobytes())

    @unittest.skipUnless(HARU.is_file() and anim.available("live2d"), "needs expressions and the Live2D runtime")
    async def test_live_expression_stack(self):
        actor = EditorLive2D(HARU, width=200, height=300, pixel_ratio=1, physics=False, auto_blink=False, auto_breath=False)
        names = ["F05", "F02"]
        async with actor.session() as session:
            base = await session.frame(0)
            layers = await session.frame(0, ("expression", names), ("settle_expression",))
            self.assertEqual(layers.state["expression"], names)
            self.assertNotEqual(layers.image().tobytes(), base.image().tobytes())
