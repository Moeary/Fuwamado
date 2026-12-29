"""Motion exchange and whole-clip editing, independent of either native runtime."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

from studio.test_live2d_editor_session import make_model

from app.core import motion_files as files
from app.core.animation_render import SourceFileError
from app.core.motion_edit import Marker, Timing, configure, edit_marker, fade_times, markers, rename, timing
from app.presentation import clip_edit, curves, spine_attachments
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession
from app.studio.live2d_editor_session import Live2DEditorSession


class MotionTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "source"
        self.source.mkdir()

    def live(self, *, extra=False):
        model = make_model(self.source)
        curves = [{"Target": "Parameter", "Id": "ParamAngleY", "Segments": [0, 1, 1, .2, 4, .8, 8, 1, 10, 3, 2, 7]},
                  {"Target": "PartOpacity", "Id": "PartFace", "Segments": [0, .8, 2, 2, .4]}]
        motion = {"Version": 3, "Meta": {"Fps": 29.97, "Duration": 2.0, "Loop": True}, "Curves": curves,
                  "UserData": [{"Time": .5, "Value": "你好"}]}
        (self.source / "take.motion3.json").write_text(json.dumps(motion))
        data = json.loads(model.read_text())
        entry = {"File": "take.motion3.json", "FadeInTime": .7, "Name": "Demo"}
        data["FileReferences"]["Motions"] = {"Idle": [entry, {"Name": "cmd"}, {**entry, "Name": "Original"}] if extra else [entry]}
        model.write_text(json.dumps(data))
        doc = Live2DEditorSession(model)
        self.addCleanup(doc.close)
        return doc

    def spine(self, version="4.2.22"):
        curve = [.2, 2, .7, 8, .3, 1, .5, 14] if version.startswith("4") else .25
        motion = {"bones": {"time": {"translate": [{"curve": curve}, {"time": 1, "x": 12, "y": 10}]}},
                  "slots": {"eye": {"attachment": [{"time": .4, "name": None}]}},
                  "drawOrder": [{"time": .75, "offsets": []}], "events": [{"time": .75, "name": "tick", "int": 8}]}
        model = self.source / "sample.json"
        model.write_text(json.dumps({"skeleton": {"spine": version, "fps": 24}, "bones": [{"name": "time"}],
                                     "slots": [{"name": "eye", "bone": "time"}],
                                     "events": {"tick": {"int": 2}}, "animations": {"Idle": motion}}))
        doc = SpineEditorSession.open(model)
        self.addCleanup(doc.close)
        return doc

    def test_spine_holds_survive_preview_export_and_reopen_without_ghost_keys(self):
        for version in ("3.8.75", "4.2.22"):
            session = self.spine(version)
            session.set_duration("Idle", 2.5)
            session.create_animation("Empty", 1.25)
            source = copy.deepcopy(session.document["animations"])
            preview, _ = session.write_preview()
            timed = json.loads(preview.read_text())["animations"]
            self.assertEqual(timed["Idle"]["bones"]["time"]["translate"][-1], {"x": 12, "y": 10, "time": 2.5})
            self.assertEqual(timed["Empty"]["bones"]["time"]["rotate"], [{"time": 1.25}])
            portable = files.payload(session, "Idle")
            self.assertEqual(timed["Idle"], portable["animations"]["Idle"])
            clip = self.root / "clip.json"
            clip.write_text(json.dumps(portable))
            self.assertEqual(files.read(clip)[0].motion, source["Idle"])
            output = session.save_copy(self.root / version)
            target = Path(output["model_path"])
            self.assertEqual(json.loads(target.read_text())["animations"], timed)
            self.assertEqual(session.document["animations"], source)
            reopened = SpineEditorSession.open(target)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.document["animations"], source)
            self.assertEqual(reopened.duration("Idle"), 2.5)
            edited = json.loads(target.read_text())
            edited["animations"]["Idle"]["bones"]["time"]["translate"][-1]["x"] = 14
            target.write_text(json.dumps(edited))
            reopened = SpineEditorSession.open(target)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.document["animations"]["Idle"]["bones"]["time"]["translate"][-1]["x"], 14)

    def test_live_extract_retains_model_part_and_events(self):
        doc = self.live()
        name = "Idle[0]"
        source = doc.project.motions[name]
        source["Curves"].append({"Target": "Model", "Id": "EyeBlink", "Segments": [.8, .9, 0, 2, .4]})
        source["Curves"][0]["FadeInTime"] = .5
        source["UserData"].append({"Time": 1.5, "Value": "end"})
        before = copy.deepcopy(source)
        clip_edit.extract(doc, name, "take", .5, 1.5)
        data = doc.project.motions["take"]
        self.assertEqual(data["Meta"]["Duration"], 1.)
        self.assertEqual(data["Meta"]["TotalUserDataSize"], 9)
        self.assertEqual(data["Curves"][0]["FadeInTime"], 0.)
        self.assertEqual(markers(doc, "take"), (Marker(0, "你好"), Marker(1, "end")))
        self.assertEqual(data["Curves"][1]["Segments"], [0., .8, 2, 1., .8])
        for key in (("EyeBlink", "Model"), "ParamAngleY", ("PartFace", "PartOpacity")):
            a, b = doc.keyframes(name, key), doc.keyframes("take", key)
            for i in range(101):
                self.assertAlmostEqual(curves.value_at(a, "value", .5 + i / 100),
                                       curves.value_at(b, "value", i / 100), places=6)
        self.assertEqual(source, before)
        doc.undo()
        self.assertNotIn("take", doc.project.motions)
        doc.redo()
        self.assertEqual(doc.project.motions["take"], data)
        self.assertEqual(doc.project.motions[name], before)

    def test_cut_spine_and_keep_discrete_pose_without_earlier_events(self):
        for version in ("3.8.55", "4.3.75-beta"):
            doc = self.spine(version)
            motion = doc.project._animation("Idle")
            motion["events"].insert(0, {"name": "tick", "time": .1})
            motion["ik"] = {"arm": [{"mix": .25, "stretch": True, "bendPositive": False}, {"mix": .75, "time": 1}]}
            motion["physics"] = {"": {"reset": [{"time": .1}, {"time": .6}]}}
            motion["slots"]["eye"]["color" if version.startswith("3") else "rgba"] = [
                {"color": "ffff00ff"}, {"time": 1, "color": "ffffffff"}]
            original = copy.deepcopy(motion)
            clip_edit.extract(doc, "Idle", "cut", .5, .75)
            data = doc.project._animation("cut")
            self.assertEqual(data["ik"]["arm"][0]["mix"], .5)
            self.assertTrue(data["ik"]["arm"][0]["stretch"])
            self.assertFalse(data["ik"]["arm"][0]["bendPositive"])
            reset, = data["physics"][""]["reset"]
            self.assertAlmostEqual(reset["time"], .1)
            self.assertEqual(data["events"], [{"name": "tick", "int": 8, "time": .25}])
            self.assertEqual(data["drawOrder"], [{"time": .25, "offsets": []}])
            self.assertEqual(data["slots"]["eye"]["attachment"], [{"time": 0., "name": None}])
            self.assertEqual(data["slots"]["eye"]["color" if version.startswith("3") else "rgba"][0]["color"], "ffff80ff")
            a, b = [doc.get_bone_track(n, "time", "translate")["keyframes"] for n in ("Idle", "cut")]
            for key in ("x", "y"):
                for i in range(51):
                    self.assertAlmostEqual(curves.value_at(a, key, .5 + i / 200), curves.value_at(b, key, i / 200), places=6)
            self.assertEqual(motion, original)
            doc.undo()
            self.assertNotIn("cut", doc.animation_names)
            for bounds in ((-.5, .75), (0, 1.1), (.5, .5), (float("nan"), .4)):
                with self.assertRaises(AnimationEditingError):
                    clip_edit.extract(doc, "Idle", "bad", *bounds)
            self.assertFalse(doc.can_undo)

    def test_spine_sparse_deform_and_sequence_phase(self):
        for version in ("3.8.99", "4.2.22"):
            ease = {"curve": .25, "c2": .1, "c3": .75, "c4": .9} if version.startswith("3") else {"curve": [.25, .1, .75, .9]}
            raw = [{"vertices": [2, -2], "offset": 1, **ease}, {"time": 1, "vertices": [2, 4], "offset": 2}]
            left, right = spine_attachments.trim_deform(raw, .25, .75, version)
            self.assertEqual((left["time"], right["time"]), (0., .5))
            self.assertAlmostEqual(left["vertices"][0] + right["vertices"][0], 2.)
            self.assertAlmostEqual(left["vertices"][1] + right["vertices"][1], 0.)
            self.assertAlmostEqual(left["vertices"][2] + right["vertices"][2], 4.)
            self.assertEqual(len(raw), 2)
            self.assertIn("curve", left)
            self.assertNotIn("curve", right)
        sequence = [{"mode": "pingpong", "delay": .1}, {"time": .6, "mode": "loop", "index": 1}]
        a, b, c = spine_attachments.trim_sequence(sequence, .225, .75)
        self.assertEqual((a["index"], b["index"], c["index"]), (2, 3, 1))
        self.assertAlmostEqual(b["time"], .075)
        self.assertEqual(c["delay"], .1)

    def test_live_timing_and_marker_round_trip(self):
        doc = self.live()
        name = "Idle[0]"
        original = files.payload(doc, name)
        with self.assertRaises(AnimationEditingError):
            configure(doc, name, Timing(1, 30, True), stretch=False)
        self.assertFalse(doc.can_undo)
        configure(doc, name, Timing(4, 48, False), stretch=True)
        self.assertEqual(markers(doc, name), (Marker(1, "你好"),))
        motion = files.payload(doc, name)
        self.assertEqual(motion["Curves"][0]["Segments"], [0, 1, 1, .4, 4, 1.6, 8, 2, 10, 3, 4, 7])
        self.assertEqual(motion["Curves"][1]["Segments"][-2], 4)
        self.assertEqual(motion["Meta"]["Fps"], 48)
        doc.undo()
        self.assertEqual(files.payload(doc, name), original)
        doc.redo()
        edit_marker(doc, name, None, Marker(1, "✅"))
        edit_marker(doc, name, 0, Marker(3, "晚安"))
        self.assertEqual(markers(doc, name), (Marker(1, "✅"), Marker(3, "晚安")))
        payload = files.payload(doc, name)
        self.assertEqual(payload["Meta"]["TotalUserDataSize"], 9)
        edit_marker(doc, name, 0, None)
        self.assertEqual(files.payload(doc, name)["Meta"]["UserDataCount"], 1)
        target = self.root / "notes.motion3.json"
        files.write_json(doc, target, payload)
        clip, = files.read(target)
        self.assertEqual(clip.name, "notes")
        files.attach(doc, ((clip, "New"), (clip, "Other")))
        self.assertEqual(files.payload(doc, "Other"), payload)
        self.assertIsNot(doc.project.motions["New"], doc.project.motions["Other"])
        doc.undo()
        self.assertEqual(list(doc.project.motions), [name])

    def test_live_matching_and_source_protection(self):
        doc = self.live()
        original = self.source / "take.motion3.json"
        clip, = files.read(original)
        clip.motion["Curves"].append({"Target": "Parameter", "Id": "Other", "Segments": [0, 0, 0, 1, .9]})
        self.assertEqual(files.unmatched(doc, clip), ("Other",))
        with self.assertRaises(AnimationEditingError):
            files.attach(doc, ((clip, "New"),))
        self.assertFalse(doc.can_undo)
        files.attach(doc, ((clip, "New"),), only_matching=True)
        self.assertEqual(files.payload(doc, "New")["Meta"]["CurveCount"], 2)
        alias = self.root / "alias.json"
        alias.hardlink_to(original)
        for path in (alias, original, doc.source_path, self.source / "live2d_parameter_inventory.json"):
            with self.assertRaises(SourceFileError):
                files.write_json(doc, path, {})
        self.assertEqual(files.read(original)[0].settings.duration, 2)

    def test_fades_round_trip_with_mixed_groups_and_export(self):
        doc = self.live(extra=True)
        name = "Idle[0]"
        self.assertEqual(fade_times(doc, name), (.7, None))
        old = timing(doc, name)
        with self.assertRaises(AnimationEditingError):
            configure(doc, name, old, stretch=False, fades={"FadeOutTime": float("nan")})
        self.assertFalse(doc.can_undo)
        configure(doc, name, old, stretch=False, fades={"FadeInTime": 0., "FadeOutTime": .35})
        self.assertEqual(fade_times(doc, name), (0., .35))
        self.assertEqual(fade_times(doc, "Idle[1]"), (.7, None))
        doc.undo()
        self.assertEqual(fade_times(doc, name), (.7, None))
        doc.redo()
        target = self.root / "take.motion3.json"
        files.write_json(doc, target, files.payload(doc, name))
        files.attach(doc, ((files.read(target)[0], "Other"),))
        self.assertEqual(fade_times(doc, "Other"), (0., .35))
        for path in (doc.export_snapshot(self.root / "model"), doc.capture_export_snapshot().write(self.root / "recovery")):
            motions = json.loads(path.read_text())["FileReferences"]["Motions"]
            self.assertEqual(motions["Idle"][0]["FadeInTime"], 0.)
            self.assertEqual(motions["Idle"][0]["FadeOutTime"], .35)
            self.assertEqual(motions["Idle"][1], {"Name": "cmd"})
            self.assertEqual(motions["Idle"][2]["FadeInTime"], .7)
            self.assertEqual(motions["Other"][0]["FadeOutTime"], .35)

    def test_move_from_group_keeps_commands_and_fades(self):
        doc = self.live(extra=True)
        before = doc.motion_catalog()
        rename(doc, "Idle[0]", "Custom")
        self.assertEqual([m["group"] for m in doc.motion_catalog()], ["Idle", "Idle", "Custom"])
        doc.undo()
        self.assertEqual(doc.motion_catalog(), before)
        doc.redo()
        for model in (doc.export_snapshot(self.root / "saved"), doc.capture_export_snapshot().write(self.root / "preview")):
            groups = json.loads(model.read_text())["FileReferences"]["Motions"]
            self.assertEqual([m["Name"] for m in groups["Idle"]], ["cmd", "Original"])
            self.assertEqual(groups["Custom"][0]["FadeInTime"], .7)
            self.assertTrue((model.parent / groups["Custom"][0]["File"]).is_file())

    def test_camera_tracks_follow_binding_changes_history_and_recovery(self):
        from app.core.motion_edit import set_camera
        from app.studio.camera import Key, Track, read_catalog, track
        from app.studio.editor_recovery import capture_recovery

        doc = self.live(extra=True)
        shot = Track((Key(0., 1.), Key(1., 2., -.8, .2)), enabled=False)
        set_camera(doc, "Idle[1]", shot)
        self.assertTrue(doc.dirty)
        doc.undo()
        self.assertFalse(doc.dirty)
        doc.redo()
        self.assertEqual(track(doc.project, "Idle[1]"), shot)
        doc.clone_motion("Idle[1]", "Other")
        rename(doc, "Other", "Moved")
        doc.delete_motion("Idle[0]")
        capture = capture_recovery(doc, "live2d")
        try:
            models = [doc.save_copy(self.root / "save")["model_path"], capture.write(self.root / "recovery")]
        finally:
            capture.close()
        for path in models:
            again = Live2DEditorSession(path)
            self.addCleanup(again.close)
            self.assertEqual(track(again.project, "Idle[0]"), shot)
            self.assertEqual(track(again.project, "Moved[0]"), shot)
            self.assertEqual(read_catalog(path, live=True), {})  # both are muted
            self.assertNotIn("camera", again.project._animation("Moved[0]"))

    def test_spine_camera_timing_and_trimming(self):
        from app.core.motion_edit import set_camera
        from app.studio.camera import Key, Track, read_catalog, track

        session = self.spine()
        shot = Track((Key(0., 1.), Key(.5, 1.75, -.25, .5, "in"), Key(1., 2., .4, -.4)))
        set_camera(session, "Idle", shot)
        configure(session, "Idle", Timing(2., 24, False), stretch=True)
        grown = track(session.project, "Idle")
        for i in range(101):
            self.assertEqual(grown.at(i / 50), shot.at(i / 100))
        clip_edit.extract(session, "Idle", "take", .25, 1.75)
        rename(session, "take", "new")
        saved = session.save_copy(self.root / "save")["model_path"]
        again = SpineEditorSession.open(saved)
        self.addCleanup(again.close)
        result = track(again.project, "new")
        self.assertEqual(track(again.project, "Idle"), grown)
        self.assertEqual(read_catalog(saved, live=False), {"Idle": grown, "new": result})
        self.assertEqual(len(result.keys), 3)
        for i in range(150):
            for a, b in zip(result.at(i / 100), grown.at(i / 100 + .25), strict=True):
                self.assertAlmostEqual(a, b, places=9)

    def test_spine_retime_and_import(self):
        for version in ("3.8.75", "4.2.22", "4.3.75-beta"):
            with self.subTest(version=version):
                doc = self.spine(version)
                self.assertEqual(timing(doc, "Idle"), Timing(1, 24, False))
                chosen = Timing(2, 60, True)
                configure(doc, "Idle", chosen, stretch=True)
                raw = doc.project._animation("Idle")
                expected = [.4, 2, 1.4, 8, .6, 1, 1., 14] if version.startswith("4") else .25
                self.assertEqual(raw["bones"]["time"]["translate"][0]["curve"], expected)
                self.assertEqual(raw["slots"]["eye"]["attachment"][0]["time"], .8)
                self.assertEqual(raw["drawOrder"][0]["time"], 1.5)
                self.assertEqual(markers(doc, "Idle"), (Marker(1.5, "tick", 8),))
                edit_marker(doc, "Idle", None, Marker(0, "music", -7, .23, "hello"))
                self.assertEqual(doc.document["events"]["music"], {})
                target = self.root / "new.animation.json"
                files.write_json(doc, target, files.payload(doc, "Idle"))
                doc.undo()
                self.assertNotIn("music", doc.document["events"])
                files.attach(doc, ((files.read(target)[0], "New"),))
                self.assertEqual(timing(doc, "New"), chosen)
                self.assertIn("music", doc.document["events"])
                rename(doc, "New", "Different")
                saved = doc.save_copy(self.root / version)
                again = SpineEditorSession.open(saved["model_path"])
                self.addCleanup(again.close)
                self.assertEqual(timing(again, "Different"), chosen)
                self.assertEqual(markers(again, "Different")[0], Marker(0, "music", -7, .23, "hello"))

    def test_invalid_import_is_atomic(self):
        doc = self.spine()
        clip, = files.read(doc.original_source)
        invalid = [{"bones": {"oops": {"rotate": [{}]}}}, {"slots": {"eye": {"attachment": [{"name": "unknown"}]}}},
                   {"slots": {"eye": {"rgba": [{"color": "zzzzzzzz"}]}}}, {"ik": {"missing": [{}]}},
                   {"drawOrder": [{"offsets": [{"slot": "eye", "offset": 10}]}]}, {"events": [{"name": "a", "int": 1e40}]},
                   {"attachments": {"default": {"eye": {"unknown": {"deform": [{}]}}}}},
                   {"bones": {"time": {"scale": [{"curve": [0] * 4}, {"time": 1}]}}}]
        for data in invalid:
            bad = copy.deepcopy(clip)
            bad.motion.update(data)
            with self.subTest(data=data), self.assertRaises(AnimationEditingError):
                files.attach(doc, ((clip, "Good"), (bad, "Bad")))
            self.assertFalse(doc.can_undo or doc.dirty)
        for bad in (Marker(-.1, "a"), Marker(2, "a"), Marker(.2, "a", 1 << 35), Marker(0, "", 1)):
            with self.assertRaises(AnimationEditingError):
                edit_marker(doc, "Idle", None, bad)
        self.assertFalse(doc.can_undo)

    def test_inheritance_versions_and_constraint_channels(self):
        for version in ("3.8.99", "4.0.60", "4.1.23", "4.2.22", "4.3.0"):
            doc = self.spine(version)
            doc.document["bones"].append({"name": "hand", "parent": "time"})
            doc.set_inheritance("hand", "noScale")
            self.assertEqual(doc.inheritance_at("hand"), "noScale")
            with self.assertRaises(AnimationEditingError):
                doc.set_inheritance("time", "normal")
            if not doc.keyed_inheritance:
                with self.assertRaises(AnimationEditingError):
                    doc.set_inheritance("hand", "normal", animation="Idle")
                continue
            doc.set_inheritance("hand", "onlyTranslation", animation="Idle", seconds=.25)
            doc.set_inheritance("hand", "normal", animation="Idle", seconds=.75)
            self.assertEqual(doc.inheritance_at("hand", "Idle", .2), "noScale")
            self.assertEqual(doc.inheritance_at("hand", "Idle", .3), "onlyTranslation")
            doc.set_inheritance("hand", None, animation="Idle", seconds=.25)
            self.assertEqual(doc.inheritance_at("hand", "Idle", .3), "noScale")
            doc.undo()
            clip_edit.extract(doc, "Idle", "cut", .5, 1.)
            self.assertEqual(doc.inheritance_at("hand", "cut", 0.), "onlyTranslation")
            self.assertEqual(doc.inheritance_at("hand", "cut", .25), "normal")
            clip, = files.read(doc.original_source)
            doc.document["constraints"] = [{"type": "slider", "name": "throttle"}, {"type": "ik", "name": "arm"}]
            clip.motion.update(doc.project._animation("cut"))
            clip.motion["slider"] = {"throttle": {"mix": [{"value": .25}], "time": [{"value": 1}]}}
            if version.startswith("4.2."):
                with self.assertRaises(AnimationEditingError):
                    files.attach(doc, ((clip, "import"),))
                del clip.motion["slider"]
            files.attach(doc, ((clip, "import"),))
            self.assertEqual(doc.inheritance_at("hand", "import", 0.), "onlyTranslation")
            for invalid in ({"bones": {"hand": {"inherit": [{"inherit": "wrong"}]}}},
                            {"bones": {"hand": {"inherit": [{"inherit": "normal", "curve": "stepped"}]}}},
                            {"physics": {"": {"other": [{}]}}}, {"physics": {"": {"mass": [{"value": 0}]}}},
                            {"ik": {"arm": {"mix": [{}]}}}, {"ik": {"arm": [{"curve": [0] * 4}]}},
                            {"ik": {"arm": [{"stretch": "true"}]}}, {"slider": {"throttle": {"weight": [{}]}}}):
                bad = copy.deepcopy(clip)
                bad.motion.update(invalid)
                with self.subTest(data=invalid), self.assertRaises(AnimationEditingError):
                    files.attach(doc, ((clip, "Tentative"), (bad, "Invalid")))
                self.assertNotIn("Tentative", doc.animation_names)

    def test_all_local_spine_samples(self):
        models = sorted((ROOT / ".models" / "spine").glob("*/*/*.json"))
        if not models:
            self.skipTest("requires local Spine sample packs")
        for path in models:
            with self.subTest(source=path):
                doc = SpineEditorSession.open(path)
                try:
                    clips = files.read(path)
                    jobs = tuple((c, f"copy{i}") for i, c in enumerate(clips))
                    files.attach(doc, jobs)
                    for clip, name in jobs:
                        self.assertEqual(clip.motion, doc.project._animation(name))
                    doc.undo()
                    self.assertFalse(doc.dirty)
                finally:
                    doc.close()
