"""Frame-clock and process lifecycle checks. No output device is opened by these tests."""
import asyncio
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from isolation import isolate

isolate()

from test_soundtrack import signal

from app.core.monitor_audio import Monitor, Position, find_player
from app.ui import routes
from app.ui.stores.audio import PreviewAudio

DUMMY = {"SDL_AUDIODRIVER": "dummy", "SDL_AUDIO_DRIVER": "dummy", "SDL_VIDEODRIVER": "dummy", "SDL_VIDEO_DRIVER": "dummy"}


class MonitorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.voice = str(signal(self.root / "配音 #1.wav"))
        self.initial = Position(("gesture", 3), self.voice, .1, 1.25, .6)

    async def test_native_decoder_seek_resume_and_cleanup(self):
        if not (program := find_player()):
            self.skipTest("needs ffplay")
        monitor = Monitor(program)
        self.addAsyncCleanup(monitor.stop)
        with patch.dict(os.environ, DUMMY):
            await monitor.follow(self.initial, 41)
            process = monitor.process
            await asyncio.sleep(.15)
            self.assertIsNone(process.returncode)
            await monitor.follow(replace(self.initial, seconds=.31), 41.15)
            self.assertIs(process, monitor.process)
            await monitor.follow(replace(self.initial, seconds=1.22), 41.18)
            self.assertIsNotNone(process.returncode)
            finished = monitor.process
            self.assertEqual(await asyncio.wait_for(finished.wait(), timeout=5), 0)
            await monitor.follow(replace(self.initial, seconds=1.50), 41.41)
            self.assertIs(finished, monitor.process)
            await monitor.follow(self.initial, 41.45)
            self.assertIsNot(finished, monitor.process)
            restarted = monitor.process
            await monitor.follow(None, 41.5)
            self.assertIsNotNone(restarted.returncode)

    async def test_stalled_clock_speed_and_end_of_shorter_voice(self):
        monitor = Monitor(Path("ffplay"))
        processes = []

        async def start(*args, **kwargs):
            p = Mock(returncode=None, wait=AsyncMock())
            processes.append(p)
            return p

        with patch("asyncio.create_subprocess_exec", side_effect=start):
            await monitor.follow(self.initial, 1)
            await monitor.follow(self.initial, 1.25)
            await monitor.follow(self.initial, 1.5)
            self.assertEqual(len(processes), 1)
            processes[0].terminate.assert_called_once()
            await monitor.follow(replace(self.initial, seconds=.125), 1.52)
            await monitor.follow(replace(self.initial, seconds=.155, speed=.25), 1.54)
            self.assertEqual(len(processes), 3)
            processes[-1].returncode = 0
            await monitor.follow(replace(self.initial, seconds=.16, speed=.25), 1.56)
            self.assertEqual(len(processes), 3)
            await monitor.stop()
            with patch.dict(os.environ, {"FUWAMADO_EDITION": "server"}):
                self.assertIsNone(find_player())
                await monitor.follow(self.initial, 2)
            self.assertEqual(len(processes), 3)
        for value in (0, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                replace(self.initial, speed=value).args()

    async def test_link_uses_actual_reaction_clock_and_document_edits(self):
        player = SimpleNamespace(current_time=.1, mounted=True, paused=False, src=self.root / "a.model3.json",
                                 sounds={("Tap", 0): self.voice}, state={"motion": ["Tap", 0]})
        store = SimpleNamespace(state=SimpleNamespace(phase="ready", kind="live2d", paused=False, speed=1.25),
                                player=player, _generation=1)
        editor = SimpleNamespace(state=SimpleNamespace(phase="ready", kind="live2d", playing=True, speed=2, animation="A", revision=0),
                                 player=player, _generation=1, time=.4, doc=SimpleNamespace(session=Mock()))
        shell = SimpleNamespace(viewer=store, editor=editor, state=SimpleNamespace(destination=routes.VIEWER))
        audio = PreviewAudio(shell)
        self.assertEqual(audio.position().path, self.voice)
        player.state["motion"] = ["Idle", 2]
        self.assertIsNone(audio.position())
        audio.override(store, ("Idle", 2), self.voice)
        self.assertEqual(audio.position().path, self.voice)
        store._generation += 1
        self.assertIsNone(audio.position())
        player.state["motion"] = ["Tap", 0]
        player.paused = True
        self.assertIsNone(audio.position())
        shell.state.destination = routes.EDITOR
        editor.doc.session.sound.return_value = self.voice
        audio.state.advance = 50
        self.assertEqual(audio.position().seconds, .5)
        editor.doc.session.sound.return_value = ""
        editor.state.revision += 1
        self.assertIsNone(audio.position())
        audio.override(editor, "A", self.voice)
        editor.state.playing = False
        self.assertIsNone(audio.position())
        editor.state.playing = True
        with patch("app.ui.stores.audio.find_player", return_value=Path("ffplay")), patch("asyncio.create_subprocess_exec",
                AsyncMock(return_value=Mock(returncode=None, wait=AsyncMock()))) as launch:
            await audio.enable(True)
            await asyncio.sleep(.05)
            self.assertTrue(audio.state.enabled)
            await asyncio.gather(audio.close(), audio.enable(True))
            await asyncio.sleep(.05)
            await audio.close()
            self.assertEqual(launch.await_count, 2)
            self.assertFalse(audio.state.enabled)
            self.assertIsNone(audio._task)
        shell.state.destination = routes.LIBRARY
        self.assertIsNone(audio.position())
