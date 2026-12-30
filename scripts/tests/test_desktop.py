"""Models on the desktop, with the window replaced: what is asked of it, and what is left when it goes."""
import asyncio
import signal
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from isolation import isolate

isolate()

import flet_anim as anim
from flet_anim import PetSettings
from pages import PageCase, walk
from PIL import Image

from app.bootstrap import temp_dir
from app.config import app_config
from app.core.library import Library
from app.core.runtimes import demo_model
from app.i18n import tr
from app.paths import received_dir
from app.ui import routes
from app.ui.components.desktop_dialog import show_desktop
from app.ui.services import own_client, wallpaper
from app.ui.stores.desktop import MEASURE_ZOOM, DesktopStore, _figure, _framing
from app.ui.stores.desktop_layout import Layer
from app.ui.stores.viewer import READY


class Player:
    """A figure of 100 × 400 in the middle of an 800 × 600 picture, or at the foot of its own window."""

    def __init__(self, **options):
        self.options, self.views, self.paused, self.played = options, [], False, []
        self._options = {}

    def clone(self, **options):
        return Player(**options)

    def set_view(self, *view):
        self.views.append(view)

    async def capture(self):
        size = (self.options["width"], self.options["height"]) if self.options else (800, 600)
        image = Image.new("RGBA", size)
        box = (size[0] // 2 - 50, 280, size[0] // 2 + 50, 480) if self.options else (350, 100, 450, 500)
        if self.views and self.views[-1]:
            zoom = self.views[-1][0]
            box = tuple(round((v - n / 2) * zoom + n / 2) for v, n in zip(box, size * 2, strict=True))
        image.paste((255, 0, 0, 255), box)
        return image

    async def flush(self, timeout=0):
        pass


class Window:
    def __init__(self, player, on_close, page, **settings):
        self.player, self.on_close, self.last_error = player, on_close, None
        self.closed = False
        self.settings = PetSettings(x=800, y=450, **settings)
        self._surface = SimpleNamespace(workarea=(0, 0, 1200, 950))
        self.size = (player.options["width"], player.options["height"])
        self._clicks = False

    async def configure(self, **changes):
        if self.settings.mode == "wallpaper" and changes.get("mode", "wallpaper") != "wallpaper":
            changes.setdefault("click_through", self._clicks)
        elif self.settings.mode != "wallpaper":
            self._clicks = self.settings.click_through
        self.settings = replace(self.settings, **changes)

    async def recover(self):
        self.settings = PetSettings()

    def pause(self):
        self.player.paused = True

    def play(self):
        self.player.paused = False

    async def close(self):
        self.closed = True
        self.on_close(self)


async def summon(player, **settings):
    return Window(player, **settings)


class FramingTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_queue_and_marked_end_with_a_headless_window(self):
        from app.spine import EditorSpine

        model = demo_model()
        if model is None or not anim.available("spine", family="4.2"):
            self.skipTest("Lumi and Spine 4.2 required")
        player = EditorSpine(model, animation="idle", width=120, height=128, pixel_ratio=1, speed=2.)
        queue = dict(kind="spine", motion="idle", playlist=["idle", "wave"], mode="sequence", span=[.1, .4])
        output = SimpleNamespace(loop=asyncio.get_running_loop(), showing=asyncio.Event(),
                                 present=AsyncMock(), playback_ended=lambda _error: None)
        output.showing.set()
        player._attach_output(output)
        try:
            await player.flush(timeout=15)
            store = DesktopStore(None)
            store._bind_playback(1, SimpleNamespace(player=player, closed=False), Layer(None, "@lumi", queue))
            async with asyncio.timeout(10):
                while queue["motion"] != "wave":
                    await asyncio.sleep(.01)
            self.assertIsNone(queue["span"])
            self.assertFalse(player.paused)
        finally:
            player._detach_output(output)
            await player.wait_closed()

    def test_motion_stays_inside_the_frame(self):
        # Lumi's first idle pose and the union of a whole idle/wave cycle at the measurement scale.
        width, height = 665, 480
        zoom, x, y = _framing((width, height), (175, 116, 489, 391))
        for px, py in ((158, 86), (503, 394)):
            self.assertLess(abs((2 * px / width - 1) * zoom / MEASURE_ZOOM + x), 0.99)
            self.assertLess(abs((1 - 2 * py / height) * zoom / MEASURE_ZOOM + y), 0.99)

    def test_empty_and_one_pixel_poses_are_valid_views(self):
        self.assertEqual(_framing((800, 600), None), (1, 0, 0))
        self.assertLessEqual(_framing((800, 600), (10, 20, 11, 21))[0], 100)

    async def test_lumi_motion_clears_the_window_edges(self):
        model = demo_model()
        if model is None or not anim.available("spine", family="4.2"):
            self.skipTest("The packaged Lumi and Spine 4.2 are needed")
        for name, duration in (("idle", 3.2), ("wave", 1.6)):
            actor = anim.Spine(model, animation=name, width=332, height=240, pixel_ratio=1)
            with self.subTest(name=name):
                async with actor.session() as session:
                    first = (await session.frame(0, ("view", MEASURE_ZOOM, 0, 0))).image()
                    view = _framing(first.size, _figure(first))
                    for i in range(16):
                        image = (await session.frame(0, ("view", *view), ("seek", i * duration / 16))).image()
                        left, top, right, bottom = _figure(image)
                        self.assertGreater(min(left, top, image.width - right, image.height - bottom), 0)


class DesktopTest(PageCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        patcher = patch("flet_anim.pet.summon", summon)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store, viewer = self.shell.desktop, self.shell.viewer
        viewer.player = Player()
        viewer.state.name, viewer.state.kind, viewer.state.phase = "hero", "live2d", READY
        viewer.state.path = str(received_dir().resolve() / "hero.model3.json")

    async def test_group_controls_compose_with_power_and_do_not_corrupt_saved_intent(self):
        store = self.store
        db = Library(":memory:")
        self.addCleanup(db.close)
        self.shell.library.library = db
        first, second = await store.put(), await store.put("wallpaper")
        one, two = store._windows.values()
        store.toggle_play(first)
        await store.configure(second, visible=False)
        store.power(fullscreen=True, on_battery=True)
        self.assertTrue(one.player.paused and two.player.paused)
        self.assertEqual((one.player.fps, two.player.fps), (15, 15))
        store.pause_all()
        store.power(fullscreen=False, on_battery=False)
        self.assertTrue(one.player.paused and two.player.paused)
        self.assertEqual(two.player.fps, app_config.get("render_fps"))
        await store.hide_all()
        self.assertFalse(one.settings.visible or two.settings.visible)
        await store.save_layout("Mixed")
        saved = db.desktop("Mixed")
        self.assertEqual([path for path, _ in saved], [self.shell.viewer.state.path] * 2)
        first_saved, second_saved = (row for _, row in saved)
        self.assertTrue(first_saved["window"]["visible"] and first_saved["paused"])
        self.assertFalse(second_saved["window"]["visible"] or second_saved["paused"])
        await store.hide_all()
        store.pause_all()
        self.assertTrue(one.settings.visible and one.player.paused)
        self.assertFalse(two.settings.visible or two.player.paused)
        await store.dismiss()

    async def test_hide_retries_failures_and_handles_new_and_closed_windows(self):
        store = self.store
        first = await store.put()
        await store.hide_all()
        second = await store.put()
        self.assertTrue(store.state.all_hidden)
        self.assertFalse(any(p.visible for p in store.state.pets))
        with (patch.object(store._windows[second], "configure", side_effect=OSError("busy")),
              patch.object(self.shell, "failed") as failed):
            await store.hide_all()
            failed.assert_called_once()
        self.assertTrue(store.state.all_hidden)
        self.assertEqual(store._hidden, {second})
        self.assertTrue(store._windows[first].settings.visible)
        await store.hide_all()
        self.assertTrue(all(p.visible for p in store.state.pets))
        await store.configure(first, visible=False)
        await store.hide_all()
        await store.dismiss(second)
        self.assertFalse(store.state.all_hidden)
        await store.configure(first, visible=True)
        self.assertTrue(store._windows[first].settings.visible)
        await store.dismiss()

    async def test_new_windows_join_an_existing_hold_and_hidden_group(self):
        store = self.store
        await store.put()
        await store.hide_all()
        store.pause_all()
        store.power(fullscreen=True, on_battery=True)
        second = await store.put("wallpaper")
        added = store._windows[second]
        self.assertTrue(added.player.paused)
        self.assertFalse(added.settings.visible)
        self.assertEqual(added.player.fps, 15)
        store.pause_all()
        self.assertTrue(added.player.paused)
        store.power(fullscreen=False, on_battery=True)
        self.assertFalse(added.player.paused)
        await store.dismiss()
        self.assertFalse(store.state.all_paused or store.state.all_hidden)

    async def test_put_binds_window_and_keeps_an_independent_playlist(self):
        viewer = self.shell.viewer
        actions = tuple(SimpleNamespace(index=i, motion=("Idle", i), key=key, label=key, duration=2.)
                        for i, key in enumerate(("a", "b", "c")))
        state = viewer.state
        state.actions, state.action, state.play_range = actions, 0, (.2, .6)
        state.play_mode, state.playlist = "sequence", (0, 2)
        calls = []
        player = Player(width=300, height=480)
        player.actions, player.duration = actions, 2.
        player.set_play_window = lambda span, loop: calls.append((span, loop))
        player.seek = lambda t: calls.append(t)
        player.play_action = lambda i, loop: calls.append(actions[i].key)
        player.subscribe = lambda _event, cb: setattr(player, "complete", cb)
        with patch.object(viewer.player, "clone", return_value=player):
            number = await self.store.put("wallpaper")
        self.assertEqual(calls, [((.2, .6), False), .2])
        self.assertEqual(self.store.state.pets[0].playlist, (0, 2))
        player.complete(SimpleNamespace(control=player, data={"motion": ["Idle", 0]}))
        self.assertEqual(calls[2:], ["c", ((0., 2.), False)])
        self.assertEqual(self.store.state.pets[0].motion, 2)
        player.complete(SimpleNamespace(control=player, data={"motion": ["Idle", 0]}))
        self.assertEqual(len(calls), 4)  # a stale completion must not skip another motion
        self.store.playback(number, toggle=1, mode="shuffle")
        self.assertEqual(self.store.state.pets[0].playlist, (0, 2, 1))
        self.assertEqual((state.play_mode, state.playlist, state.action), ("sequence", (0, 2), 0))
        self.store.playback(number, mode="repeat")
        self.assertEqual(calls[-1], (None, True))
        await self.store.dismiss()

    async def test_replacement_is_all_or_nothing_even_after_preflight(self):
        store = self.store
        await store.put()
        original = dict(store._windows)
        db = Library(":memory:")
        self.addCleanup(db.close)
        db.save_desktop([(None, "@lumi", {"playback": {"name": "new"}, "window": {}})] * 2, "Pair", create=True)
        db.save_desktop([(None, "@lumi", {})])
        self.shell.library.library = db
        await store._read_layouts()
        windows = []

        async def launch(player, on_close, page, **opts):
            if len(windows) == 1:
                raise OSError("backend unavailable after preflight")
            for k in ("x", "y"):
                opts.pop(k)
            window = Window(player, on_close, page, **opts)
            windows.append(window)
            return window

        with (patch("app.ui.services.dialogs.confirm", return_value=True),
              patch("app.ui.stores.desktop_layout.prepare", return_value=(PetSettings(), None, None)),
              patch("app.ui.stores.desktop_layout.make_player", side_effect=lambda *_: Player(width=240, height=480)),
              patch("app.ui.stores.desktop_layout.after_first_frame"), patch("flet_anim.pet.summon", launch),
              patch.object(self.shell, "failed") as failed):
            await store.restore_layout("Pair")
            failed.assert_called_once()
            self.assertEqual(store._windows, original)
            self.assertTrue(windows[0].closed)
            self.assertEqual(db.layouts()[0], "")
            self.assertFalse(store.state.incomplete)
            windows.append(None)
            await store.restore_layout("Pair")
        self.assertTrue(all(w.closed for w in original.values()))
        self.assertEqual((db.layouts()[0], len(store.state.pets)), ("Pair", 2))
        await store.dismiss()

    async def test_put_change_dismiss(self):
        store = self.store
        self.assertTrue(store.offered())
        await store.put()
        await store.put()
        first, second = (p.number for p in store.state.pets)
        window = store._windows[first]
        self.assertEqual(window.settings.opacity, 1.0)  # seen once it fits
        self.assertLess(self.store._windows[second].settings.x, window.settings.x)
        self.assertLess(window.player.options["width"], window.player.options["height"])  # as narrow as the figure
        self.assertEqual(window.player.views[0], (MEASURE_ZOOM,))
        zoom, x, y = window.player.views[-1]
        self.assertGreater(zoom, 1)
        self.assertAlmostEqual(x, 0, places=2)
        self.assertGreater(y, 0)  # up: the figure stood at the foot
        await store.configure(first, click_through=True, opacity=0.5)
        self.assertTrue(store.state.pets[0].click_through)
        store.toggle_play(first)
        self.assertTrue(store.state.pets[0].paused)
        show_desktop(self.shell)
        self.assertTrue({"hero", tr("Opacity", "不透明度", "")} <= {c for c in await self.dialog_texts()})
        await store.recover(first)
        self.assertFalse(store.state.pets[0].click_through)
        await store.dismiss(first)
        self.assertEqual([p.number for p in store.state.pets], [second])
        await store.dismiss()
        self.assertEqual((store.state.pets, store._windows), ((), {}))

    async def test_desktop_page_keeps_selection_and_releases_portraits(self):
        store = self.store
        first = await store.put("wallpaper")
        second = await store.put("desktop")
        self.assertEqual(set(store.portraits), {first, second})
        self.shell.enter(routes.DESKTOP)

        async def find(key):
            await self.texts()
            return next(c for c in walk(self.page.views[0]) if getattr(c, "key", None) == key)

        self.assertEqual(store.state.selected, second)
        (await find(f"pet-{first}")).on_click(None)
        self.assertEqual(store.state.selected, first)
        (await find(f"pet-play-{first}")).on_click(None)
        self.assertTrue(store.state.pets[0].paused)
        self.assertFalse(store.state.pets[1].paused)
        await store.dismiss(first)
        self.assertEqual(store.state.selected, second)
        self.assertEqual(set(store.portraits), {second})
        self.assertEqual((await find(f"pet-layer-{second}")).selected, ["desktop"])
        await store.dismiss()
        self.assertEqual((store.state.selected, store.portraits), (0, {}))
        await find("desktop-add")

    async def dialog_texts(self):
        import flet as ft
        from pages import walk

        await self.texts()
        return [c.value for c in walk(self.page._dialogs.controls) if isinstance(c, ft.Text)]

    async def test_files_that_would_go(self):
        folder = temp_dir() / "stage-x"
        folder.mkdir(parents=True)
        (folder / "hero.model3.json").write_text("{}", "utf-8")
        state = self.shell.viewer.state
        state.path, state.edited = str(folder / "hero.model3.json"), True
        dressed = []
        self.shell.viewer._dress = dressed.append
        await self.store.put()
        self.assertEqual(dressed, [self.store._windows[1].player])  # hidden parts stay hidden
        source = Path(self.store._windows[1].player.options["src"])
        self.assertTrue(source.is_file())
        self.assertNotEqual(source.parent, folder)
        await self.store.dismiss()
        self.assertFalse(source.parent.exists())

    async def test_failure(self):
        async def broken(player, **settings):
            raise RuntimeError("no display")

        with patch("flet_anim.pet.summon", broken), self.assertLogs("app.ui.stores.desktop", "WARNING"):
            await self.store.put()
        self.assertEqual((self.store.state.pets, self.store.state.opening), ((), False))

    async def test_wallpaper_layer_move_switch_and_recover(self):
        store = self.store
        await store.put("wallpaper")
        window = store._windows[1]
        self.assertTrue(store.state.pets[0].click_through)
        self.assertFalse(window.settings.pinned)
        await store.move(1, -32, 0)
        self.assertEqual(window.settings.x, 768)
        await store.configure(1, click_through=False, scale=0.6, visible=False)
        self.assertTrue(store.state.pets[0].click_through)
        self.assertEqual(store.state.pets[0].scale, 0.6)
        await store.configure(1, mode="desktop")
        self.assertFalse(store.state.pets[0].click_through)
        self.assertFalse(window.settings.pinned)
        await store.configure(1, mode="wallpaper")
        await store.recover(1)
        self.assertIs(store._windows[1], window)
        self.assertTrue(window.settings.pinned and store.state.pets[0].visible)
        self.assertEqual((store.state.pets[0].mode, store.state.pets[0].scale), ("floating", 1))
        await store.shutdown()
        await store.put()
        self.assertFalse(store.state.pets)

    async def test_failed_layer_change_keeps_original_window(self):
        await self.store.put("desktop")
        original = self.store.state.pets
        with patch.object(self.store._windows[1], "configure", side_effect=RuntimeError("no wallpaper")), patch.object(self.shell, "failed") as failed:
            await self.store.configure(1, mode="wallpaper")
        self.assertEqual(self.store.state.pets, original)
        failed.assert_called_once()
        await self.store.dismiss()

    async def test_failed_fitting_closes_unregistered_window(self):
        opened = []

        async def track(player, **options):
            opened.append(await summon(player, **options))
            return opened[0]

        with (patch("flet_anim.pet.summon", track), patch.object(DesktopStore, "_fit", side_effect=RuntimeError("no picture")),
              self.assertLogs("app.ui.stores.desktop", "WARNING")):
            await self.store.put("wallpaper")
        self.assertTrue(opened[0].closed)
        self.assertFalse(self.store._windows or self.store.state.opening)

    async def test_remote_and_stale_players_cannot_create_windows(self):
        with patch("app.edition.remote", return_value=True):
            self.assertFalse(self.store.offered())
            await self.store.put("wallpaper")
        first = self.shell.viewer.player
        picture = await first.capture()
        with patch.object(first, "capture", AsyncMock(return_value=picture)):
            async def switch():
                self.shell.viewer.player = Player()
                return picture
            first.capture.side_effect = switch
            await self.store.put()
        self.assertFalse(self.store.state.pets or self.store._windows)

    async def test_exit_while_waiting_to_switch_layouts(self):
        await self.store.put()
        modal = asyncio.Event()

        async def pending(*args, **kwargs):
            modal.set()
            await asyncio.Future()

        self.store.state.layouts = (("other", 1),)
        db = SimpleNamespace(desktop=lambda name: (("path", {}),))
        with patch.object(self.shell.library, "library", db), \
                patch("app.ui.stores.desktop_layout.prepare", return_value=()), \
                patch("app.ui.services.dialogs.confirm", pending):
            switch = asyncio.create_task(self.store.restore_layout("other"))
            await asyncio.wait_for(modal.wait(), 5)
            await asyncio.wait_for(asyncio.gather(self.store.shutdown(), switch), 5)
        self.assertFalse(self.store.state.opening or self.store._windows or self.store.state.pets)

    async def test_exit_during_open(self):
        fitting = asyncio.Event()
        finish = asyncio.Event()

        async def fit(player):
            fitting.set()
            await finish.wait()

        with patch.object(self.store, "_fit", fit):
            opening = asyncio.create_task(self.store.put())
            await asyncio.wait_for(fitting.wait(), timeout=5)
            shutdown = asyncio.create_task(self.store.shutdown())
            await asyncio.sleep(0)
            finish.set()
            await asyncio.gather(opening, shutdown)
        self.assertFalse(self.store.state.pets or self.store._windows)


class MacWindowTest(unittest.IsolatedAsyncioTestCase):
    async def test_let_in_flight_frames_finish_only_around_native_resize(self):
        with patch.object(sys, "platform", "darwin"):
            for factory in (wallpaper._packaged_surface, wallpaper._surface):
                window = factory("auto", (320, 400), lambda *_: None)
                window._shown = True
                window._options = PetSettings(x=150, y=240)
                timeline = []

                async def settling(window=window, timeline=timeline, **_):
                    self.assertTrue(window._presentation.locked())
                    timeline.append("settle")

                async def apply(_window, settings, timeline=timeline):
                    timeline.append("apply")
                    return settings

                with (patch.object(window, "_settle", settling),
                      patch.object(wallpaper.FletWindow, "_apply_mac", apply)):
                    moved = replace(window._options, x=320, opacity=.4)
                    self.assertEqual(await window.apply(moved), moved)
                    self.assertEqual(timeline, ["apply"])
                    timeline.clear()
                    enlarged = replace(moved, scale=1.25)
                    self.assertEqual(await window.apply(enlarged), enlarged)
                    self.assertEqual(timeline, ["settle", "apply", "settle"])


class LinuxWindowTest(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def client():
        return SimpleNamespace(open=AsyncMock(side_effect=lambda settings: settings),
                               apply=AsyncMock(side_effect=lambda settings: settings),
                               draw=AsyncMock(), close=AsyncMock(), exit_code=None)

    async def test_hidden_linux_pet_releases_gtk_and_replays_paused_frame(self):
        shown = PetSettings(mode="floating", x=64, y=125)
        hidden = replace(shown, visible=False)
        resized = replace(shown, scale=.75)
        for factory in (wallpaper._surface, wallpaper._packaged_surface):
            notify = Mock()
            first, next_window = self.client(), self.client()
            with (self.subTest(factory=factory), patch.object(sys, "platform", "linux"),
                  patch.object(wallpaper, "_LinuxWindow", side_effect=[first, next_window]) as make):
                pet = factory("auto", (320, 400), notify)
                await pet.open(hidden)
                await pet.draw(b"initial")
                make.assert_not_called()
                await pet.apply(shown)
                first.draw.assert_awaited_once_with(b"initial")
                old_event = make.call_args.args[1]
                await pet.apply(resized)
                first.apply.assert_awaited_once_with(resized)
                await pet.draw(b"paused")
                await pet.apply(hidden)
                await pet.apply(hidden)
                first.close.assert_awaited_once()
                self.assertIsNone(pet.client)
                await pet.apply(resized)
                next_window.open.assert_awaited_once_with(resized)
                next_window.draw.assert_awaited_once_with(b"paused")
                old_event("exit", -signal.SIGTERM, 0)
                notify.assert_not_called()
                make.call_args.args[1]("pause", 0, 0)
                notify.assert_called_once_with("pause", 0, 0)
                await pet.close()
                next_window.close.assert_awaited_once()
                self.assertIsNone(pet.last)

    async def test_failed_linux_show_can_be_retried_without_losing_the_pose(self):
        broken, working = self.client(), self.client()
        broken.draw.side_effect = RuntimeError("frame unavailable")
        with (patch.object(sys, "platform", "linux"),
              patch.object(wallpaper, "_LinuxWindow", side_effect=[broken, working])):
            pet = wallpaper._surface("flet", (320, 400), Mock())
            await pet.open(PetSettings(visible=False))
            await pet.draw(b"held")
            with self.assertRaisesRegex(RuntimeError, "frame unavailable"):
                await pet.apply(PetSettings())
            broken.close.assert_awaited_once()
            self.assertIsNone(pet.client)
            await pet.apply(PetSettings())
            working.draw.assert_awaited_once_with(b"held")
            await pet.close()

    async def test_only_the_requested_linux_client_exit_is_expected(self):
        for code, active, wanted in ((-signal.SIGTERM, True, 0), (-signal.SIGTERM, False, -signal.SIGTERM),
                                     (-11, True, -11), (0, False, 0)):
            with self.subTest(code=code, active=active), patch.object(sys, "platform", "linux"):
                window = wallpaper._LinuxWindow((320, 400), lambda *_: None)
                child = window._process = SimpleNamespace(returncode=None if active else code)
                child.terminate = Mock(side_effect=lambda p=child, c=code: setattr(p, "returncode", c))
                child.wait = AsyncMock(return_value=code)
                window._ready.set_result(None)
                window._wait = asyncio.create_task(window._wait_for_exit())
                server = window._server = SimpleNamespace(session=object(), close=AsyncMock())
                page = window._page = SimpleNamespace(window=SimpleNamespace(destroy=AsyncMock()))

                await window.close()

                self.assertEqual(child.terminate.call_count, int(active))
                self.assertEqual(window.exit_code, wanted)
                page.window.destroy.assert_not_awaited()
                server.close.assert_awaited_once()
                self.assertIsNone(window._server)

    async def test_unavailable_or_slow_child_falls_back_to_normal_cleanup(self):
        for error in (ProcessLookupError, TimeoutError):
            with self.subTest(error=error), patch.object(sys, "platform", "linux"):
                window = wallpaper._LinuxWindow((320, 400), lambda *_: None)
                child = window._process = SimpleNamespace(returncode=None, wait=AsyncMock(), terminate=Mock())
                if error is ProcessLookupError:
                    child.terminate.side_effect = error
                else:
                    child.wait.side_effect = error
                with patch.object(wallpaper.FletWindow, "close", new_callable=AsyncMock) as finish:
                    await window.close()
                    finish.assert_awaited_once()
                    self.assertIsNone(window.exit_code)

    async def test_packaged_linux_quits_gtk_after_the_players(self):
        page = SimpleNamespace(window=SimpleNamespace(destroy=AsyncMock()))
        player = object()
        with (patch.object(sys, "platform", "linux"),
              patch.object(own_client, "is_packaged", return_value=True),
              patch.object(anim, "close_desktop", new_callable=AsyncMock) as finish,
              patch.object(own_client, "_quit_gtk") as quit_gtk):
            def quit_after_cleanup():
                finish.assert_awaited_once_with(page, player, destroy=False)
                return True

            quit_gtk.side_effect = quit_after_cleanup
            await own_client.close(page, player)
            quit_gtk.assert_called_once()
            page.window.destroy.assert_not_awaited()

    async def test_linux_without_a_native_quit_still_closes_the_window(self):
        page = SimpleNamespace(window=SimpleNamespace(destroy=AsyncMock()))
        with (patch.object(sys, "platform", "linux"),
              patch.object(own_client, "is_packaged", return_value=True),
              patch.object(anim, "close_desktop", side_effect=RuntimeError("cleanup failed")),
              patch.object(own_client, "_quit_gtk", return_value=False)):
            with self.assertRaisesRegex(RuntimeError, "cleanup failed"):
                await own_client.close(page, None)
            page.window.destroy.assert_awaited_once()

    async def test_external_client_and_other_systems_keep_flet_close(self):
        for system, packaged in (("linux", False), ("darwin", True), ("win32", True)):
            page = object()
            with (self.subTest(system=system), patch.object(sys, "platform", system),
                  patch.object(own_client, "is_packaged", return_value=packaged),
                  patch.object(anim, "close_desktop", new_callable=AsyncMock) as finish,
                  patch.object(own_client, "_quit_gtk") as quit_gtk):
                await own_client.close(page, None)
                finish.assert_awaited_once_with(page, None)
                quit_gtk.assert_not_called()

    async def test_linux_maps_the_first_frame_without_the_shadow_plugin(self):
        with patch.object(sys, "platform", "linux"):
            for factory in (wallpaper._surface, wallpaper._packaged_surface):
                with self.subTest(factory=factory):
                    page = SimpleNamespace(window=SimpleNamespace(shadow=False, visible=False, opacity=0))
                    self.assertIsInstance(factory("auto", (320, 400), lambda *_: None), wallpaper._LinuxPet)
                    window = wallpaper._LinuxWindow((320, 400), lambda *_: None)
                    window._set(page, PetSettings(mode="floating", x=40, y=20))
                    self.assertIsNone(page.window.shadow)
                    self.assertTrue(page.window.visible and page.window.always_on_top)
                    self.assertEqual(page.window.opacity, 0)
                    window._shown = True
                    window._set(page, PetSettings(mode="floating", visible=False))
                    self.assertFalse(page.window.visible)
                    self.assertFalse(page.window.always_on_top)
                    window._set(page, PetSettings(mode="floating"))
                    self.assertTrue(page.window.visible and page.window.always_on_top)
                    window._set(page, PetSettings(mode="desktop"))
                    self.assertFalse(page.window.always_on_top)
            surface = wallpaper._packaged_surface("wallpaper", (320, 400), lambda *_: None)
            self.assertIsInstance(surface, wallpaper._Wallpaper)


class OwnClientTest(unittest.TestCase):
    def test_command(self):
        with patch.object(sys, "platform", "darwin"):
            self.assertEqual(own_client.command("tcp://x", "/tmp/pid", "/Applications/Fuwamado.app/Contents/MacOS/Fuwamado"),
                             ["/Applications/Fuwamado.app/Contents/MacOS/Fuwamado", "tcp://x", "/tmp/pid"])
        with patch.object(sys, "platform", "win32"):
            self.assertEqual(own_client.command("tcp://x", "pid", "Fuwamado.exe"), ["Fuwamado.exe", "tcp://x", "pid"])


if __name__ == "__main__":
    unittest.main()
