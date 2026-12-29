"""Cross-page navigation, responsive controls and session-only tool results."""
from __future__ import annotations

import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from isolation import isolate

isolate()

import flet as ft
from pages import PageCase, walk

from app import edition
from app.core.animation_batch import Clip
from app.ui import routes
from app.ui.components.montage_dialog import _initial
from app.ui.layout import LayoutState
from app.ui.stores import convert
from app.ui.stores.drafts import Drafts
from app.ui.stores.extract import FILES
from app.ui.stores.tools import CONVERT, PSD


class LayoutTest(unittest.TestCase):
    def test_temporary_cast_warns_once_and_does_not_overwrite_a_saved_draft(self):
        db = Mock()
        db.model_id.side_effect = lambda path: 17 if path == "hero" else None
        shell = SimpleNamespace(library=SimpleNamespace(library=db), notify=Mock())
        cast = SimpleNamespace(extras=[SimpleNamespace(path="visitor")])
        trial = SimpleNamespace(origin="hero", valid=lambda: True, doc=None, shell=shell,
                                store=SimpleNamespace(reel_data=None), original=None,
                                draft=SimpleNamespace(cast=cast, snapshot=(cast, 0, 0.)))
        drafts = Drafts(trial)
        for _ in range(2):
            drafts.flush()
        shell.notify.assert_called_once()
        db.put_record.assert_not_called()
        trial.origin = "visitor"
        draft = Drafts(trial)
        draft.schedule()
        self.assertEqual(shell.notify.call_count, 2)

    def test_sequence_cursor_and_incomplete_input_stay_with_the_same_actions(self):
        store = SimpleNamespace(sequence_draft=None, reel_data=None)
        clips = (Clip("idle", "idle", 3.2), Clip("wave", "wave", 1.6))
        draft, cursor = _initial(store, clips, ("idle", "wave"), None)
        self.assertEqual(cursor, 0.)
        pending = draft.typed("start", "-")
        store.sequence_draft = (clips, pending, .85)
        restored, cursor = _initial(store, clips, ("wave",), None)
        self.assertEqual((restored.label("start"), cursor), ("-", .85))
        fresh, cursor = _initial(store, clips[1:], ("wave",), None)
        self.assertEqual((fresh.current.take.clip, fresh.fields, cursor), (clips[1], (), 0.))

    def test_controls_belong_to_the_right_destination(self):
        for route in routes.DESTINATIONS:
            self.assertEqual(routes.parse(f"/{route}/"), route)
            self.assertIn(routes.entry(route), (*routes.primary(), *routes.FOOT))
        self.assertEqual(routes.entry(routes.ARRANGE), routes.VIEWER)
        self.assertEqual(routes.entry(routes.EXTRACT), routes.TOOLS)
        self.assertEqual(routes.entry(routes.TOOL), routes.TOOLS)
        self.assertEqual(routes.parse("unknown"), routes.LIBRARY)

    def test_workbench_breakpoints(self):
        for width, height in ((320, 568), (390, 320), (604, 336), (720, 520), (844, 390), (768, 1024), (1280, 800)):
            layout = LayoutState(width, height)
            left, right, preview = layout.arrangement_size
            self.assertGreaterEqual(min(left, right), 224)
            self.assertGreaterEqual(layout.tool_width, 234)
            if layout.side_panel:
                self.assertLessEqual(left + right + layout.arrangement_padding * 2, layout.content_width)
            if not layout.fold_preview:
                self.assertGreater(layout.content_height - preview, 190)
        self.assertTrue(LayoutState(390, 330).fold_preview)
        self.assertFalse(LayoutState(604, 336).wide_page)


class WorkbenchTest(PageCase):
    def get(self, key):
        return next((c for c in walk(self.page.views[0]) if getattr(c, "key", None) == key), None)

    async def click(self, key):
        await asyncio.sleep(.06)
        control = self.get(key)
        self.assertIsNotNone(control, key)
        self.assertFalse(control.disabled, key)
        control.on_click(None)

    async def test_tools_result_and_reentry(self):
        shell = self.shell
        shell.enter(routes.TOOLS)
        await self.click("tool-convert")
        self.assertEqual((shell.state.destination, shell.tools.state.tool), (routes.TOOL, CONVERT))
        shell.show_tool(CONVERT)  # double activation must not create a back loop
        state = shell.tools.convert.state
        state.busy, state.progress = "Processing", .48
        await self.click("page-back")
        self.assertEqual(shell.state.destination, routes.TOOLS)
        self.assertIn("Processing · 48%", await self.texts())
        result = SimpleNamespace(skeleton_path=Path("out/hero.json"), output_dir=Path("out"))
        state.items = (convert.Item(Path("old.json"), status=convert.DONE, result=result),
                       convert.Item(Path("missing.skel"), status=convert.FAILED))
        state.busy = ""
        self.assertIn("hero.json", await self.texts())
        with patch.object(shell.viewer, "open_source", AsyncMock()) as play:
            await self.click("result-preview")
            await asyncio.sleep(.08)
            play.assert_awaited_once_with(result.skeleton_path)
        self.assertTrue(shell.state.returning)
        shell.system_back()
        self.assertEqual(shell.state.destination, routes.TOOLS)
        shell.tools.convert.clear()
        self.assertNotIn("hero.json", await self.texts())
        self.assertIsNone(self.get("result-preview"))

    async def test_nested_tools_keep_their_source_and_cannot_unmount_a_busy_player(self):
        shell = self.shell
        shell.enter(routes.TOOLS)
        shell.show_tool(PSD)
        shell.show_extract(FILES)
        shell.show_extract(FILES)
        shell.select(routes.VIEWER)
        self.assertTrue(shell.nested)
        shell.viewer.state.exporting = 0.0
        shell.system_back()
        shell.enter(routes.SETTINGS)
        self.assertFalse(shell.arrange())
        self.assertEqual(shell.state.destination, routes.VIEWER)
        shell.viewer.state.exporting = None
        shell.system_back()
        self.assertEqual((shell.state.destination, shell.extract.state.source), (routes.EXTRACT, FILES))
        shell.system_back()
        self.assertEqual((shell.state.destination, shell.tools.state.tool), (routes.TOOL, PSD))
        shell.system_back()
        self.assertEqual(shell.state.destination, routes.TOOLS)
        shell.system_back()
        self.assertEqual(shell.state.destination, routes.TOOLS)
        shell.select(routes.EDITOR)
        shell.editor.state.busy = "writing"
        shell.show_tool(CONVERT)
        self.assertEqual(shell.state.destination, routes.EDITOR)
        shell.editor.state.busy = ""
        shell.arrange()
        self.assertTrue(shell.nested)
        shell.system_back()
        self.assertEqual(shell.state.destination, routes.EDITOR)

    async def test_placement_retry_and_late_completion(self):
        shell = self.shell
        shell.enter(routes.DESKTOP)
        await self.click("desktop-add")
        self.assertTrue(shell.state.placing)
        await self.click("page-back")
        self.assertFalse(shell.state.placing)
        self.assertEqual(shell.state.destination, routes.DESKTOP)
        shell.choose_desktop_model()
        shell.select(routes.VIEWER)
        with patch.object(shell.desktop, "put", AsyncMock(return_value=None)):
            await shell.place_model()
        self.assertTrue(shell.state.placing)
        self.assertEqual(shell.state.destination, routes.VIEWER)

        async def delayed(_mode):
            shell.enter(routes.SETTINGS)
            shell.enter(routes.VIEWER)
            return 1

        with patch.object(shell.desktop, "put", delayed):
            await shell.place_model()
        self.assertEqual(shell.state.destination, routes.VIEWER)
        self.assertFalse(shell.nested)
        with patch.object(shell.desktop, "put", AsyncMock(return_value=2)):
            await shell.place_model()
        self.assertEqual(shell.state.destination, routes.DESKTOP)

    async def test_availability_is_per_edition(self):
        shell = self.shell
        for target in (edition.SERVER, edition.BROWSER):
            with patch.object(edition, "current", return_value=target):
                self.assertNotIn(routes.DESKTOP, routes.primary())
                self.assertEqual(routes.parse("/desktop"), routes.LIBRARY)
                shell.enter(routes.TOOLS)
                await self.texts()
                self.assertIsNone(self.get("nav-desktop"))
                self.assertIsNone(self.get("tool-workshop"))
                self.assertTrue(all(self.get(f"tool-{key}") for key in ("files", "convert", "psd", "mod")))
                shell.enter(routes.DESKTOP)
                self.assertEqual(shell.state.destination, routes.LIBRARY)
        with (patch.object(edition, "current", return_value=edition.BROWSER),
              patch.object(edition, "android", return_value=True),
              patch.object(edition, "android_wallpaper", return_value=True)):
            self.assertIn(routes.DESKTOP, routes.primary())
            shell.enter(routes.DESKTOP)
            await self.texts()
            self.assertIsNotNone(self.get("native-wallpaper"))
            self.assertIsNone(self.get("pet-1"))
            await self.click("desktop-add")
            self.assertTrue(shell.state.placing)
            shell.system_back()
            self.assertEqual(shell.state.destination, routes.DESKTOP)
            shell.enter(routes.LIBRARY)

    async def test_cancel_placement_and_keep_a_dialog_in_front(self):
        shell = self.shell
        shell.choose_desktop_model()
        shell.select(routes.VIEWER)
        shell.arrange()
        self.page.show_dialog(ft.AlertDialog(title=ft.Text("Unsaved"), modal=True))
        shell.system_back()
        self.assertEqual(shell.state.destination, routes.ARRANGE)
        shell.dismiss_dialog()
        shell.system_back()
        self.assertEqual(shell.state.destination, routes.VIEWER)
        shell.system_back()
        self.assertEqual(shell.state.destination, routes.DESKTOP)
        shell.enter(routes.LIBRARY)
        shell.show_tool(PSD)
        shell.enter(routes.SETTINGS)
        shell.system_back()
        self.assertEqual(shell.state.destination, routes.SETTINGS)
