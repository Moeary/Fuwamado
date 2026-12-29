"""Render every page without a client."""
import asyncio
import gc
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from isolation import isolate

isolate()

import flet as ft
import flet_anim as anim
from pages import SIZES, PageCase, place, walk
from PIL import Image

from app.config import app_config
from app.core.models import IMAGE, LibraryEntry
from app.core.runtimes import RuntimeStatus
from app.core.sources import Item
from app.i18n import tr
from app.presentation import shortcuts
from app.ui import routes
from app.ui.components.export_dialog import ExportForm
from app.ui.components.shortcut_list import labels
from app.ui.components.timeline import timeline
from app.ui.layout import LayoutState
from app.ui.stores.viewer import EMPTY, FAILED, LOADING, READY


class PagesTest(PageCase):
    async def test_unmounted_and_still_open_previews_release_on_shutdown(self):
        closed, active = AsyncMock(), AsyncMock()
        done = self.shell.watch_preview(closed)
        self.shell.watch_preview(active)
        await done()
        await self.shell.close_previews()
        await self.shell.close_previews()
        closed.assert_awaited_once()
        active.assert_awaited_once()
        self.assertFalse(self.shell._previews)

    async def test_recent_notification_cannot_swallow_modal_buttons(self):
        from app.ui.services.dialogs import dialog_open

        first = ft.AlertDialog(title=ft.Text("editor"))
        next_tool = ft.AlertDialog(title=ft.Text("save"))
        self.page.show_dialog(first)
        self.page.show_dialog(next_tool)
        self.shell.notify("success", "Done")
        toast = self.page._dialogs.controls[-1]
        self.shell.dismiss_dialog()
        self.assertTrue(first.open and toast.open and dialog_open(self.page))
        self.assertFalse(next_tool.open)
        self.shell.dismiss_dialog()
        self.assertFalse(first.open or dialog_open(self.page))
        self.shell.dismiss_dialog()
        self.assertTrue(toast.open)

    async def test_stage_fits_both_dimensions_on_large_displays(self):
        store = self.shell.viewer
        for size, expected in [((6000, 3000), (4096, 2048)), ((3000, 6000), (2048, 4096))]:
            store.stage_resized(*size)
            settings = store._picture_options()
            self.assertEqual((settings["width"], settings["height"]), expected)
            self.assertEqual(settings["pixel_ratio"], 1.0)
            store.player = anim.Live2D("model.model3.json", **settings)
            self.assertEqual(store.stage.shown, size)
            self.assertEqual(store.stage.point(size[0] / 2, size[1] / 2), (0, 0))
        store.player = None

    async def test_library_states(self):
        library = self.shell.library.state
        library.loaded = True
        self.assertIn(tr("No models yet", "还没有模型", ""), await self.texts())
        library.folders = ("/models",)
        self.shell.state.runtimes = RuntimeStatus(("4.2",), False, "live2d_license_required", "")
        library.entries = (LibraryEntry(1, "/models/a/hero.json", "spine", "spine-json", "hero", 1, 1, 1.0),
                           LibraryEntry(2, "/models/b/koi.model3.json", "live2d", "model3", "koi", 1, 1, 1.0))
        texts = await self.texts()
        self.assertTrue({"hero", "koi"} <= texts, texts)

    async def test_viewer_and_settings(self):
        self.shell.select(routes.VIEWER)
        self.assertIn(tr("Nothing open", "尚未打开模型", ""), await self.texts())
        viewer = self.shell.viewer.state
        viewer.name, viewer.error, viewer.phase = "hero", "no atlas", FAILED
        self.assertIn("no atlas", await self.texts())
        self.shell.state.runtimes = RuntimeStatus(("4.2",), False, "live2d_license_required", "")
        self.shell.select(routes.SETTINGS)
        self.shell.state.settings_section = "programs"
        self.assertIn("Live2D Cubism 3–5", await self.texts())

    async def test_every_window_size(self):
        """Every page is drawn at every size, and the stage keeps its place: a player that moved would start again."""
        shell, stages = self.shell, set()
        shell.library.state.loaded, shell.library.state.folders = True, ("/models",)
        shell.library.state.entries = (LibraryEntry(1, "/models/a/hero.json", "spine", "spine-json", "hero", 1, 1, 1.0),)
        for size in SIZES:
            shell.state.layout = LayoutState(*size)
            for destination in routes.DESTINATIONS:
                shell.viewer.state.phase = EMPTY
                shell.select(destination)
                self.assertIn(routes.label(routes.SETTINGS), await self.texts(), (size, destination))
            shell.select(routes.VIEWER)
            shell.viewer.state.name, shell.viewer.state.phase = "hero", LOADING
            for immersive in (True, False):
                shell.state.immersive = immersive
                self.assertIn("hero", await self.texts(), size)
                stages.add(place(self.page.views[0], lambda c: isinstance(c, ft.GestureDetector) and c.on_size_change is not None))
        self.assertEqual(len(stages), 1, stages)
        self.assertNotIn(None, stages)

    async def test_settings(self):
        shell = self.shell
        shell.select(routes.SETTINGS)
        for section, text in (("general", tr("Text size", "文字大小", "")), ("general", tr("Folder for results", "输出目录", "")),
                              ("assistant", tr("Folder for results", "输出工作区", "")),
                              ("programs", "FFmpeg"), ("about", tr("Data folder", "数据文件夹", ""))):
            shell.state.settings_section = section
            self.assertIn(text, await self.texts(), section)
        shell.set_output_root("/results")
        self.assertEqual((Path(shell.extract.state.output), Path(shell.tools.psd.state.output)), (Path("/results/extracted"), Path("/results/psd")))
        shell.set_output_root("")

    async def test_recording_a_shortcut(self):
        shell = self.shell
        self.assertEqual({a for actions in labels().values() for a in actions}, set(shortcuts.DEFAULTS))
        shell.select(routes.SETTINGS)
        shell.state.settings_section = "editor"
        await self.texts()
        field = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.Container) and c.on_click and getattr(c.content, "value", "") == "Space")
        field.on_click(None)
        await self.texts()

        def press(key):
            shell.on_key(ft.KeyboardEvent(name="keyboard_event", control=self.page, key=key, shift=False, ctrl=False, alt=False, meta=False))

        press("Shift Left")
        self.assertIsNotNone(shell.key_catcher)
        press("P")
        self.assertIn("P", await self.texts())
        self.assertIsNone(shell.key_catcher)
        self.assertEqual(app_config.get("shortcuts"), {"play": "P"})
        shell.set_setting("shortcuts", {})

    async def test_player_keeps_its_page_across_renders(self):
        store = self.shell.viewer
        store.player = player = ft.Image("x.png")
        store.state.name, store.state.phase = "hero", READY
        self.shell.select(routes.VIEWER)
        for fps in (1, 2, 3):
            await asyncio.sleep(0.05)
            store.state.name = f"hero {fps}"
            await asyncio.sleep(0.05)
            gc.collect()
            self.assertIs(player.page, self.page)
        store.player = None

    async def test_output_preview_retains_form_and_cancels_an_unfinished_render_on_back(self):
        started, cancelled = asyncio.Event(), asyncio.Event()
        calls = []

        async def render(options, keep_view):
            calls.append((options, keep_view))
            if len(calls) == 1:
                return Image.new("RGBA", (112, 430), (50, 100, 255, 220))
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        def find(kind, **attrs):
            return next(c for c in walk(self.page.views[0]) if isinstance(c, kind) and
                        all(getattr(c, k, None) == v for k, v in attrs.items()))

        player = SimpleNamespace(width=320, height=240)
        export = Mock()
        self.page.render(ExportForm, player, 1.25, 1.75, 0.5, export, on_preview=render)
        await self.texts()
        preview = tr("Preview", "预览", "プレビュー")
        back = tr("Back", "返回调整", "戻る")
        find(ft.TextField, key="fps:").on_blur(SimpleNamespace(control=SimpleNamespace(value="19")))
        await self.texts()
        find(ft.TextButton, content=preview).on_click(None)
        async with asyncio.timeout(4):
            while not any("112 × 430 px" in text for text in await self.texts()):
                pass
        self.assertEqual(calls[0][0].fps, 19)
        self.assertFalse(calls[0][1])
        self.assertFalse(find(ft.FilledButton).disabled)
        find(ft.TextButton, content=back).on_click(None)
        await self.texts()
        self.assertEqual(find(ft.TextField, key="fps:").value, "19")
        find(ft.TextButton, content=preview).on_click(None)
        await asyncio.wait_for(started.wait(), timeout=3)
        self.assertTrue(find(ft.FilledButton).disabled)
        find(ft.TextButton, content=back).on_click(None)
        await asyncio.wait_for(cancelled.wait(), timeout=3)
        export.assert_not_called()

    async def test_export_form_recovers_from_invalid_rates(self):
        self.page.render(ExportForm, SimpleNamespace(width=128, height=96), 0, 1, 2, Mock())

        def field(key):
            return next(c for c in walk(self.page.views[0]) if isinstance(c, ft.TextField) and c.key == key)

        def disabled():
            return next(c for c in walk(self.page.views[0]) if isinstance(c, ft.FilledButton)).disabled

        await self.texts()
        self.assertEqual(field("speed:").value, "2")
        for value, expected in [("0", True), ("30", False), ("-1", True), ("25", False)]:
            field("fps:").on_blur(SimpleNamespace(control=SimpleNamespace(value=value)))
            await self.texts()
            self.assertEqual(disabled(), expected)
        for invalid in ("inf", "", "64.3", "abc"):
            draft = SimpleNamespace(control=SimpleNamespace(value=invalid))
            field("width:").on_change(draft)
            await self.texts()
            self.assertEqual(field("width:").value, invalid)
            self.assertTrue(disabled())
            field("width:").on_blur(draft)
            await self.texts()
            self.assertEqual(field("width:").value, "512")
            self.assertFalse(disabled())

    async def test_preview_loop_cancels_on_first_frame_and_reuses_completed_images(self):
        started, stopped = asyncio.Event(), asyncio.Event()
        samples = []

        async def render(options, keep_view, *, on_frame=None):
            still = Image.new("RGBA", (64, 48))
            if on_frame is None:
                return still
            samples.append(options)
            if len(samples) == 1:
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()
            for index in range(options.frames):
                frame = still.copy()
                frame.paste((36, 126, 180, 255), (index // 2, 2, index // 2 + 20, 32))
                frame.putpixel((1, 1), (32, index, 10, 81))
                on_frame(frame)
            return still

        def click(label):
            button = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.TextButton) and c.content == label)
            button.on_click(None)

        def picture(key):
            return next((c for c in walk(self.page.views[0]) if isinstance(c, ft.Image) and c.key == key), None)

        async def wait(key):
            async with asyncio.timeout(4):
                while not picture(key):
                    await asyncio.sleep(0.05)
            return picture(key).src

        self.page.render(ExportForm, SimpleNamespace(width=256, height=192), 1, 6, 0.5, Mock(), on_preview=render)
        await self.texts()
        click(tr("Preview", "预览", "プレビュー"))
        play, first = tr("Play sample", "试播", "試し再生"), tr("First frame", "首帧", "先頭")
        original = await wait("first")
        click(play)
        await asyncio.wait_for(started.wait(), timeout=3)
        click(first)
        await asyncio.wait_for(stopped.wait(), timeout=3)
        self.assertEqual(await wait("first"), original)
        click(play)
        data = await wait("clip")
        self.assertEqual((samples[-1].start, samples[-1].end), (1, 3))
        with Image.open(io.BytesIO(data)) as clip:
            self.assertEqual((clip.n_frames, clip.info["loop"]), (60, 0))
            self.assertEqual(clip.convert("RGBA").getpixel((0, 0))[3], 0)
            clip.seek(59)
            self.assertEqual(clip.convert("RGBA").getpixel((1, 1)), (32, 59, 10, 81))
        click(first)
        self.assertEqual(await wait("first"), original)
        click(play)
        self.assertEqual(await wait("clip"), data)
        self.assertEqual(len(samples), 2)

    async def test_pose_uses_actual_preview_pixels_and_long_edge_presets(self):
        player = SimpleNamespace(width=739, height=407, render_size=(1108, 610))
        self.page.render(ExportForm, player, 1, 0, 1, Mock(), True)
        self.assertTrue(any("1108 × 610 px" in t for t in await self.texts()))

        def preset(text):
            menu = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.PopupMenuButton))
            next(item for item in menu.items if text in item.content).on_click(None)

        preset("1024 × 564")
        self.assertTrue(any("1024 × 564 px" in t for t in await self.texts()))
        preset("1108 × 610")
        self.assertTrue(any("1108 × 610 px" in t for t in await self.texts()))
        trim = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.Checkbox) and not c.value)
        trim.on_change(SimpleNamespace(control=SimpleNamespace(value=True)))
        self.assertTrue(any(tr("Up to", "最大", "最大") in t and "1108 × 610 px" in t for t in await self.texts()))

    async def test_export_range_can_snap_to_playhead_and_restore_the_selected_interval(self):
        player = SimpleNamespace(width=256, height=128)
        self.page.render(ExportForm, player, 0.25, 1.8, 1, Mock(), False, (), 0, 1 / 3, 2.0)
        await self.texts()

        def choose(text):
            menu = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.PopupMenuButton) and
                        any(text in item.content for item in c.items))
            next(item for item in menu.items if text in item.content).on_click(None)

        def interval():
            fields = {c.key: c.value for c in walk(self.page.views[0]) if isinstance(c, ft.TextField)}
            return fields["start:"], fields["end:"]

        for choice, expected in [("0.333–2.000", ("0.333333", "2")), ("0.000–0.333", ("0", "0.333333")),
                                 ("0.000–2.000", ("0", "2")), ("0.250–1.800", ("0.25", "1.8"))]:
            choose(choice)
            await self.texts()
            self.assertEqual(interval(), expected)
        for key, value in (("end:", "3"), ("start:", "2")):
            field = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.TextField) and c.key == key)
            field.on_blur(SimpleNamespace(control=SimpleNamespace(value=value)))
            await self.texts()
        self.assertTrue(next(c for c in walk(self.page.views[0]) if isinstance(c, ft.FilledButton)).disabled)
        choose("0.000–2.000")
        await self.texts()
        self.assertFalse(next(c for c in walk(self.page.views[0]) if isinstance(c, ft.FilledButton)).disabled)

    async def test_still_has_no_timeline_and_toggles_the_aspect_ratio(self):
        self.shell.state.layout = LayoutState(420, 710)
        self.page.render(ExportForm, SimpleNamespace(width=128, height=96), 1.23456, 0, 1, Mock(), True, (("X", 0.5),))
        self.assertTrue(any("1.235 s" in t for t in await self.texts()))

        def fields():
            return {c.key: c for c in walk(self.page.views[0]) if isinstance(c, ft.TextField)}

        def click_lock():
            next(c for c in walk(self.page.views[0]) if isinstance(c, ft.IconButton)).on_click(None)

        self.assertEqual(set(fields()), {"height:", "width:"})
        self.assertTrue(next(c for c in walk(self.page.views[0]) if isinstance(c, ft.Checkbox)).value)
        fields()["height:"].on_blur(SimpleNamespace(control=SimpleNamespace(value="192")))
        await self.texts()
        self.assertEqual(fields()["width:"].value, "256")
        click_lock()
        await self.texts()
        fields()["width:"].on_blur(SimpleNamespace(control=SimpleNamespace(value="480")))
        await self.texts()
        self.assertEqual(fields()["height:"].value, "192")
        click_lock()
        await self.texts()
        self.assertEqual(fields()["height:"].value, "360")

    async def test_compact_animation_export_shows_streaming_and_manual_choice(self):
        self.shell.state.layout = LayoutState(420, 710)
        self.page.render(ExportForm, SimpleNamespace(width=128, height=96), 0, 1, 1, Mock(), False, (), 2)
        await self.texts()
        checks = [c for c in walk(self.page.views[0]) if isinstance(c, ft.Checkbox)]
        self.assertEqual([c.value for c in checks], [False, True])
        formats = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.Dropdown) and c.value == "gif")
        formats.on_select(SimpleNamespace(control=SimpleNamespace(value="webp")))
        await self.texts()
        webp = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.Checkbox) and "WebP" in c.label)
        self.assertFalse(webp.value)
        webp.on_change(SimpleNamespace(control=SimpleNamespace(value=True)))
        await self.texts()
        self.assertTrue(next(c for c in walk(self.page.views[0]) if isinstance(c, ft.Checkbox) and "WebP" in c.label).value)
        formats = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.Dropdown) and c.value == "webp")
        formats.on_select(SimpleNamespace(control=SimpleNamespace(value="png")))
        self.assertTrue(any(tr("Streamed", "逐帧写入", "逐次書き出し") in t for t in await self.texts()))
        checks = [c for c in walk(self.page.views[0]) if isinstance(c, ft.Checkbox)]
        checks[1].on_change(SimpleNamespace(control=SimpleNamespace(value=False)))
        await self.texts()
        self.assertFalse(any(c.value for c in walk(self.page.views[0]) if isinstance(c, ft.Checkbox)))

    async def test_picker_preserves_dotted_names_and_checks_the_actual_export_path(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "pose 1.250")
            png = Path(f"{path}.png")
            with patch("app.ui.shell.pickers.pick_save", AsyncMock(return_value=str(path))) as picker, \
                    patch("app.ui.shell.confirm", AsyncMock(return_value=False)) as confirm:
                self.assertEqual(await self.shell._export_file("", "pose", ".png"), png)
                confirm.assert_not_awaited()
                png.write_bytes(b"keep")
                self.assertIsNone(await self.shell._export_file("", "pose", ".png"))
                self.assertEqual(confirm.await_args.args[2], str(png))
                self.assertEqual(png.read_bytes(), b"keep")
                confirm.return_value = True
                self.assertEqual(await self.shell._export_file("", "pose", ".png"), png)
                picker.return_value = str(path) + ".PNG"
                self.assertEqual(await self.shell._export_file("", "pose", ".png"), Path(picker.return_value))
                self.assertEqual(confirm.await_count, 2)

    async def test_picture_is_captured_before_the_picker_and_keeps_alpha(self):
        viewer = self.shell.viewer
        player = SimpleNamespace(paused=False, capture=AsyncMock(return_value=Image.new("RGBA", (24, 24), (2, 3, 4, 100))))
        viewer.state.phase = READY
        viewer.player = player
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, "still.png")

            async def choose(*_args):
                player.capture.assert_awaited_once()
                return str(target)

            with patch("app.ui.shell.pickers.pick_save", choose), patch.object(self.shell, "saved", AsyncMock()), \
                    patch.object(self.shell, "_remember_folder"):
                await self.shell.save_picture()
            with Image.open(target) as pic:
                self.assertEqual(pic.getpixel((0, 0)), (2, 3, 4, 100))
        viewer.player = None

    async def test_timeline_scrubs_and_preserves_pause_on_both_player_versions(self):
        actor = anim.Live2D("model.model3.json")
        actor._state = {"motion": ["Idle", 0], "time": 0.5, "duration": 2.0}
        control = timeline(actor)
        event = SimpleNamespace(control=SimpleNamespace(value=0.25))
        for autoplay in (True, False):
            if not autoplay:
                actor.pause()
            control._slider.on_change_start(event)
            self.assertTrue(actor.paused)
            control._slider.on_change(event)
            self.assertEqual(actor._take_commands(), [("seek", 0.5)])
            control._slider.on_change_end(event)
            self.assertEqual(actor._take_commands(), [("seek", 0.5)])
            self.assertEqual(actor.paused, not autoplay)

    async def test_late_slider_release_cannot_replace_a_step_or_start_another_motion(self):
        actor = anim.Live2D("model.model3.json")
        actor._state = {"motion": ["Idle", 0], "time": 0.5, "duration": 2.0}
        control = timeline(actor)
        event = SimpleNamespace(control=SimpleNamespace(value=0.75))
        control._slider.on_change_start(event)
        control._slider.on_change(event)
        self.assertAlmostEqual(control.step(1, fps=30), 1.5 + 1 / 30)
        control._slider.on_change_end(event)
        self.assertTrue(actor.paused)
        self.assertAlmostEqual(actor._take_commands()[-1][1], 1.5 + 1 / 30)
        actor.resume()
        control._slider.on_change_start(event)
        actor._state["motion"] = ["Wave", 0]
        control._slider.on_change_end(event)
        self.assertTrue(actor.paused)
        self.assertFalse(actor._take_commands())
        actor.resume()
        control._slider.on_change_start(event)
        control.bind(None)
        self.assertFalse(actor.paused)

    async def test_viewer_steps_and_goes_to_time_without_losing_invalid_drafts(self):
        store = self.shell.viewer
        actor = anim.Live2D("model.model3.json", speed=0.25, fps=60, loop=True)
        actor._state = {"motion": ["Idle", 0], "time": 0.25, "duration": 2.0, "motion_fps": 24.0}
        store.player, store.panels = actor, SimpleNamespace(timeline=timeline(actor))
        store.state.phase = READY
        self.shell.viewing.on_key(".")
        self.shell.viewing.on_key(".")
        self.assertAlmostEqual(actor._take_commands()[-1][1], 8 / 24)
        self.assertTrue(store.state.paused and actor.paused)
        self.shell.viewing.on_key(",")
        self.assertAlmostEqual(actor._take_commands()[-1][1], 7 / 24)
        self.shell.typing = True
        self.shell.viewing.on_key(".")
        self.assertFalse(actor._take_commands())
        self.shell.typing = False
        task = asyncio.create_task(self.shell.viewing.jump_time())
        await asyncio.sleep(0.05)
        dialog = self.page._dialogs.controls[-1]
        field = dialog.content.content
        for value in ("nan", "inf", "-2", "2.1", ""):
            field.value = value
            dialog.actions[-1].on_click(None)
            self.assertFalse(task.done())
            self.assertTrue(field.error)
        field.value = "0.625"
        dialog.actions[-1].on_click(None)
        await task
        self.assertEqual(actor._take_commands(), [("seek", 0.625)])
        self.shell.viewing.on_key(".")
        self.assertAlmostEqual(actor._take_commands()[-1][1], 16 / 24)
        self.assertAlmostEqual(store.playhead, 16 / 24)
        actor._count += 1
        actor._state["time"] = 0.7
        self.assertEqual(store.playhead, 0.7)
        actor.resume()
        with patch("app.ui.viewing.prompt_time", return_value=None):
            await self.shell.viewing.jump_time()
        self.assertFalse(actor.paused or store.state.paused)
        store.player = store.panels = None
        self.shell.viewing.on_key(".")

    async def test_parameter_dialog_rejects_nonfinite_and_releases_only_one(self):
        store = self.shell.viewer
        info = {"parameters": {"X": (-30, 30, 0), "Y": (-30, 30, 0)}}
        store.player = SimpleNamespace(info=info, set_parameters=Mock(), state={})
        store.panels = SimpleNamespace(parameters=store._parameter_list(info))
        store._set_look({"X": 5, "Y": 9}, None)
        store.filter_held()
        self.shell.viewing.parameter("X")
        dialog = self.page._dialogs.controls[-1]
        dialog.content.value = "nan"
        dialog.actions[-1].on_click(None)
        self.assertTrue(dialog.content.error)
        self.assertEqual(store.held["X"], 5)
        dialog.content.value = "-2.123"
        dialog.actions[-1].on_click(None)
        self.assertEqual(store.held["X"], -2.123)
        self.shell.viewing.parameter("X")
        self.page._dialogs.controls[-1].actions[1].on_click(None)
        self.assertEqual(store.held, {"Y": 9})
        self.assertEqual([c.data for c in store.panels.parameters.controls], ["Y"])
        store.release_parameters()
        self.assertFalse(store.state.only_held)
        self.assertEqual(len(store.panels.parameters.controls), 2)
        store.player = store.panels = None

    async def test_live_parameters_only_read_new_frames_and_preserve_pins(self):
        store = self.shell.viewer
        info = {"parameters": {"X": (-30, 30, 0), "Y": (-30, 30, 0)}}
        store.player = player = SimpleNamespace(info=info, set_parameters=Mock(), frames_rendered=1,
                                               get_parameters=AsyncMock(return_value={"X": 16.0, "Y": -7.0}))
        store.panels = SimpleNamespace(parameters=store._parameter_list(info))
        store.state.phase = READY
        store._set_look({"X": 5}, None)
        job = asyncio.create_task(store.follow_parameters())
        await asyncio.sleep(0.23)
        self.assertEqual(player.get_parameters.await_count, 1)
        self.assertEqual(store.panels.parameters.value("X"), 5)
        self.assertEqual(store.panels.parameters.value("Y"), -7)
        # Small changes can be less than one slider pixel, but precise input must use them.
        store.panels.parameters.set_values({"Y": -7.023})
        self.assertEqual(store.panels.parameters.value("Y"), -7.023)
        self.assertTrue(store.panels.parameters._locks["X"].visible)
        self.assertFalse(store.panels.parameters._locks["Y"].visible)
        store.player = store.panels = None
        await asyncio.wait_for(job, 1)

    async def test_motion_search_keeps_the_original_index_and_player(self):
        shell, store = self.shell, self.shell.viewer
        store.player = player = ft.Image("x.png")
        player.play_action = Mock()
        store.panels = SimpleNamespace(timeline=ft.Container())
        state = store.state
        state.name, state.kind, state.phase = "hero", "live2d", READY
        state.actions = (anim.Action(0, "Idle[0]", ("Idle", 0), "Idle[0]"),
                         anim.Action(1, "TapBody[0]", ("TapBody", 0), "TapBody[0] · Hello"))
        previous = shell.state.language
        self.addCleanup(shell.set_language, previous)
        shell.set_language("zh")
        shell.select(routes.VIEWER)
        self.assertIn("2 / 2", await self.texts())
        shell.state.layout = LayoutState(360, 575)
        self.assertIn("待机", await self.texts())
        self.assertFalse(any(c.key == "motion-search" for c in walk(self.page.views[0])))
        next(c for c in walk(self.page.views[0]) if c.key == "find-motion").on_click(None)
        self.assertIn("2 / 2", await self.texts())
        field = next(c for c in walk(self.page.views[0]) if c.key == "motion-search")
        field.on_change(SimpleNamespace(control=SimpleNamespace(value="点击 hELLo")))
        self.assertIn("1 / 2", await self.texts())
        found = [c for c in walk(self.page.views[0]) if str(c.key).startswith("action:")]
        self.assertEqual([c.key for c in found], ["action:1"])
        found[0].on_click(None)
        player.play_action.assert_called_once_with(1, loop=True)
        shell.set_language("en")
        self.assertIn("No matching motions", await self.texts())
        state.action_search = "#1"
        self.assertIn("Tap Body", await self.texts())
        self.assertIs(player.page, self.page)
        self.assertEqual(state.action, 1)
        store.preparing("other", "other")
        self.assertEqual(state.action_search, "")
        self.assertFalse(state.searching_actions)
        store.player = store.panels = None

    async def test_only_the_model(self):
        """The panels are hidden, so the player stays where it is and does not start again."""
        shell, store = self.shell, self.shell.viewer
        store.player = player = ft.Image("x.png")
        store.state.name, store.state.path, store.state.phase = "hero", "/m/hero.json", READY
        shell.select(routes.VIEWER)
        await self.texts()

        def visible():
            return {c.value for c in walk(self.page.views[0]) if isinstance(c, ft.Text) and shown(c)}

        def shown(control):
            while isinstance(control, ft.Control):
                if not control.visible:
                    return False
                control = control.parent
            return True

        self.assertIn("hero", visible())
        key = {"name": "keyboard_event", "control": self.page, "shift": False, "ctrl": False, "alt": False, "meta": False}
        shell.on_key(ft.KeyboardEvent(key="F", **key))
        await self.texts()
        self.assertTrue(shell.state.immersive)
        self.assertNotIn("hero", visible())
        self.assertIs(player.page, self.page)
        shell.on_key(ft.KeyboardEvent(key="Escape", **key))
        self.assertFalse(shell.state.immersive)
        store.player = None

    async def test_going_through_a_source(self):
        shell, state = self.shell, self.shell.viewer.state
        pictures = tuple(Item(Path(f"/m/{n}.png"), n, IMAGE) for n in "abc")
        first, _, last = (str(item.path) for item in pictures)
        state.items, state.path, state.origin = pictures, first, first
        await shell.viewing.step(-1)
        self.assertEqual((state.origin, state.kind), (last, IMAGE))
        await shell.viewing.step(1)
        self.assertEqual(state.origin, first)

    async def test_missing_model_reports_instead_of_raising(self):
        await self.shell.open_model("/nowhere/hero.model3.json")
        self.assertEqual(self.shell.viewer.state.phase, FAILED)
        self.assertTrue(self.shell.viewer.state.error)


if __name__ == "__main__":
    unittest.main()
