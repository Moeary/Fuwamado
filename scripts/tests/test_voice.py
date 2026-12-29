"""Local voice analysis, insertion, immutable assets and model round trips."""
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path

from isolation import isolate

isolate()

from studio.test_live2d_editor_session import make_model
from test_soundtrack import signal

from app.core import motion_edit, voice
from app.presentation.clip_edit import extract
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_recovery import capture_recovery
from app.studio.live2d_editor_session import Live2DEditorSession

KEY = "ParamAngleY"


class VoiceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = signal(self.root / "录音.wav")
        self.clip = voice.read(self.source)
        self.settings = voice.Settings(offset=.25, fps=30)
        self.model = make_model(self.root / "source")
        self.session = self.open(self.model)

    def open(self, path):
        session = Live2DEditorSession(path)
        self.addCleanup(session.close)
        return session

    def write(self, *, create=True, attach=True, overwrite=False):
        voice.write(self.session, self.clip, self.settings, "Talk", KEY, 0, 20,
                    create=create, attach=attach, replace=overwrite)

    def test_clip_sound_and_undo(self):
        self.write()
        start, end = .35, .95
        track = voice.read(self.session.sound("Talk"))
        data = track.clip(start, end)
        extract(self.session, "Talk", "cut", start, end, sound=data)
        cut = voice.read(self.session.sound("cut"))
        self.assertEqual(cut.duration, .6)
        unit = track.channels * track.width
        self.assertEqual(cut.pcm, track.pcm[round(start * track.rate) * unit:round(end * track.rate) * unit])
        self.assertIsNone(track.clip(2, 3))
        self.session.undo()
        self.assertEqual(self.session.sound("cut"), "")
        self.session.redo()
        self.assertEqual(Path(self.session.sound("cut")).read_bytes(), data)
        output = self.session.save_copy(self.root / "cut")
        reopened = self.open(output["model_path"])
        self.assertEqual(Path(reopened.sound("cut[0]")).read_bytes(), data)
        self.assertEqual(voice.read(reopened.sound("Talk[0]")).pcm, track.pcm)

    def test_envelope_tolerance_and_trim(self):
        self.assertEqual(self.clip.duration, 1.5)
        for offset in (.1, 0, -.25):
            with self.subTest(offset=offset):
                settings = replace(self.settings, offset=offset)
                keys = voice.samples(self.clip, settings)
                self.assertLess(len(keys), 30)
                self.assertEqual(keys[-1], (1.5 + offset, 0.0))
                self.assertGreater(max(v for _, v in keys), .85)
                dense = voice.samples(self.clip, replace(settings, tolerance=0))
                for t, value in dense:
                    for (a, x), (b, y) in zip(keys, keys[1:], strict=False):
                        if a <= t <= b:
                            self.assertAlmostEqual(value, x + (y - x) * (t - a) / (b - a), delta=.0150001)
                            break
                    else:
                        self.fail(f"Missing sample at {t}")
                with wave.open(io.BytesIO(self.clip.aligned(offset))) as reader:
                    self.assertAlmostEqual(reader.getnframes() / reader.getframerate(), self.clip.duration + offset)
        for item in (replace(self.settings, fps=0), replace(self.settings, gate=1), replace(self.settings, smooth_ms=-1),
                     replace(self.settings, gain=float("nan")), replace(self.settings, offset=-2)):
            with self.assertRaises(ValueError):
                voice.samples(self.clip, item)

    def test_raw_compressed_and_truncated(self):
        payload = self.source.read_bytes()
        self.source.write_bytes(payload[:-8])
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            voice.read(self.source)
        self.source.write_bytes(payload)
        if tool := shutil.which("ffmpeg"):
            compressed = self.root / "track.flac"
            subprocess.run([tool, "-v", "error", "-i", str(self.source), str(compressed)], check=True)
            decoded = voice.read(compressed)
            self.assertEqual(self.clip.pcm, decoded.pcm)
            self.assertEqual(self.clip.levels, decoded.levels)

    def test_voice_history_and_snapshot(self):
        self.write()
        session = self.session
        ref = Path(session.sound("Talk"))
        self.assertTrue(ref.is_file())
        self.assertEqual(ref.read_bytes(), self.clip.aligned(.25))
        self.assertGreater(session.pose_at("Talk", .99)[KEY], 16)
        self.assertEqual(session.pose_at("Talk", .1)[KEY], 0)
        self.assertTrue(session.undo())
        self.assertFalse(session.dirty)
        self.assertNotIn("Talk", session.project.motions)
        self.assertNotIn(ref, session.project.references.values())
        session.redo()
        self.assertEqual(session.sound("Talk"), str(ref))
        self.source.unlink()
        session.clone_motion("Talk", "Clone")
        session.move_motion("Talk", "Moved")
        expected = voice.samples(self.clip, self.settings)
        snapshot = session.capture_export_snapshot()
        recovery = capture_recovery(session, "live2d")
        direct = session.save_copy(self.root / "saved")["model_path"]
        session.detach_sound("Moved")
        session.delete_motion("Clone")
        self.assertNotIn(ref, session.project.references.values())
        try:
            recover = recovery.write(self.root / "recovered")
        finally:
            recovery.close()
        for path in (direct, recover, snapshot.write(self.root / "snapshot")):
            again = self.open(path)
            for name in ("Clone[0]", "Moved[0]"):
                self.assertEqual(Path(again.sound(name)).read_bytes(), ref.read_bytes())
                self.assertEqual(len(again.keyframes(name, KEY)), len(expected))
        detached = self.open(session.save_copy(self.root / "detached")["model_path"])
        self.assertIn("Moved[0]", detached.project.motions)
        self.assertFalse(detached.sound("Moved[0]"))
        self.assertFalse(list((self.root / "detached").rglob("*.wav")))

    def test_collision_and_trim(self):
        s = self.session
        s.create_motion("Talk", 2.5)
        s.set_keyframes("Talk", KEY, [{"time": .24, "value": 2}, {"time": 1., "value": 3}, {"time": 2., "value": 4}])
        original = s.keyframes("Talk", KEY)
        with self.assertRaises(AnimationEditingError):
            self.write(create=False)
        self.assertEqual(s.keyframes("Talk", KEY), original)
        self.write(create=False, overwrite=True)
        self.assertEqual(s.keyframes("Talk", KEY)[::len(s.keyframes("Talk", KEY)) - 1], [original[0], original[-1]])
        self.assertEqual(s.project.motions["Talk"]["Meta"]["Duration"], 2.5)
        s.undo()
        self.assertFalse(s.sound("Talk"))
        self.assertEqual(s.keyframes("Talk", KEY), original)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs FFmpeg")
    def test_attached_recording_stretches_with_one_undo(self):
        self.write()
        s = self.session
        old = motion_edit.timing(s, "Talk")
        original = s.sound("Talk")
        for duration in (.73, 3.01, 5.5):
            blob = voice.retime(original, old.duration, duration)
            motion_edit.configure(s, "Talk", motion_edit.Timing(duration, 24., False), stretch=True, sound=blob)
            adjusted = voice.read(s.sound("Talk"))
            self.assertAlmostEqual(adjusted.duration, duration)
            self.assertGreater(max(adjusted.levels), .01)
            self.assertEqual(s.keyframes("Talk", KEY)[-1]["time"], duration)
            s.undo()
            self.assertEqual(s.sound("Talk"), original)
            self.assertEqual(motion_edit.timing(s, "Talk"), old)
        for bad in (0., 1000., float("nan")):
            with self.assertRaises(ValueError):
                voice.retime(original, 1., bad)

    def test_existing_model_and_commands(self):
        self.write(attach=False)
        model = Path(self.session.save_copy(self.root / "base")["model_path"])
        doc = json.loads(model.read_text())
        entries = doc["FileReferences"]["Motions"]["Talk"]
        entries[0].update({"Code": "unchanged", "Sound": "old.wav"})
        entries.insert(0, {"Command": "opaque"})
        entries.append(dict(entries[1]))
        shutil.copyfile(self.source, model.parent / "old.wav")
        doc["Groups"] = [{"Name": "LipSync", "Ids": ["Unknown", KEY]}]
        model.write_text(json.dumps(doc))
        s = self.open(model)
        self.assertEqual(voice.target_id(s), KEY)
        first, second = s.project.motions
        self.assertTrue(s.sound(first))
        off = replace(self.settings, offset=-.15)
        with self.assertRaises(AnimationEditingError):
            voice.write(s, self.clip, off, second, "", 0, 0, create=False, attach=True)
        voice.write(s, self.clip, off, second, "", 0, 0, create=False, attach=True, replace=True)
        s.delete_motion(first)
        saved = self.open(s.save_copy(self.root / "new")["model_path"])
        group = saved.original_document["FileReferences"]["Motions"]["Talk"]
        self.assertEqual(len(group), 2)
        self.assertEqual(group[0], {"Command": "opaque"})
        self.assertEqual(group[1]["Code"], "unchanged")
        self.assertEqual(Path(saved.sound(next(iter(saved.project.motions)))).read_bytes(), self.clip.aligned(-.15))
        self.assertEqual((model.parent / "old.wav").read_bytes(), self.source.read_bytes())
        motion_edit.configure(s, second, motion_edit.timing(s, second), stretch=False, fades={"FadeInTime": .12})
        s.move_motion(second, "Moved")
        moved = self.open(s.save_copy(self.root / "moved")["model_path"])
        self.assertEqual(Path(moved.sound("Moved[0]")).read_bytes(), self.clip.aligned(-.15))
        entry = moved.original_document["FileReferences"]["Motions"]["Moved"][0]
        self.assertEqual((entry["FadeInTime"], entry["Code"]), (.12, "unchanged"))
        s.undo()
        s.detach_sound(second)
        s.move_motion(second, "Silent")
        self.assertEqual(s.sound("Silent"), "")
