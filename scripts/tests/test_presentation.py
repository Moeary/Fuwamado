import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from isolation import ROOT, isolate

isolate()

from app.core.models import LibraryEntry
from app.i18n import tr
from app.presentation import curves, motions, playback, shortcuts
from app.presentation.fonts import cjk_fallback
from app.presentation.library_view import Query, apply
from app.presentation.sheet import Cycle, loops, meshes_at
from app.presentation.viewport import ZOOM_MAX, Stage, Viewport
from app.ui import icons, routes, tokens
from app.ui.layout import LayoutState


def entry(i, name, kind="spine", **extra):
    return LibraryEntry(i, f"/models/{name}/{name}.json", kind, "spine-json", name, 0, 0, **{"added_at": i, **extra})


class LibraryViewTest(unittest.TestCase):
    entries = (entry(1, "Beta", opened_at=5), entry(2, "alpha", "live2d", favorite=True), entry(3, "Ｇａｍｍａ"))

    def names(self, **query):
        return [e.name for e in apply(self.entries, Query(**query))]

    def test_sorts(self):
        self.assertEqual(self.names(), ["alpha", "Beta", "Ｇａｍｍａ"])
        self.assertEqual(self.names(sort="added"), ["Ｇａｍｍａ", "alpha", "Beta"])
        self.assertEqual(self.names(sort="recent")[0], "Beta")

    def test_filters(self):
        self.assertEqual(self.names(text="gamma"), ["Ｇａｍｍａ"])
        self.assertEqual(self.names(text="models BETA"), ["Beta"])
        self.assertEqual(self.names(kind="live2d"), ["alpha"])
        self.assertEqual(self.names(favorites=True), ["alpha"])


def action(index, group, title=""):
    return SimpleNamespace(index=index, group=group, label=f"{group}[{index}] · {title}" if group is not None else title)


class MotionsTest(unittest.TestCase):
    def test_words(self):
        self.assertEqual(motions.words("TapBody"), ["tap", "body"])
        self.assertEqual(motions.words("touch_head2"), ["touch", "head", "2"])
        self.assertEqual(motions.readable("haru_g_m15"), "haru g m15")  # not all known: as the author wrote it

    def test_titles(self):
        idle, tap = tr("Idle", "待机", "待機"), tr("Tap Body", "点击身体", "タップ体")
        found = motions.titles([action(0, "Idle"), action(1, "Idle"), action(2, "TapBody"), action(3, "", "wave"), action(4, None, "walk")])
        self.assertEqual([t.text for t in found], [f"{idle} 1", f"{idle} 2", tap, "wave", "walk"])
        self.assertEqual(found[0].detail, "Idle[0] · ")

    def test_answers_to_a_click(self):
        actions = [action(0, "Idle"), action(1, "TapBody"), action(2, "TapHead"), action(3, "TapBody"), action(4, "Flick")]
        self.assertEqual(motions.answers(actions, ["HitAreaHead"]), (2,))
        self.assertEqual(motions.answers(actions, ["Body"], current=1), (3,))
        self.assertEqual(motions.answers(actions, []), (1, 3, 4))
        self.assertEqual(motions.answers(actions[:1], ["Head"]), ())


class SheetTest(unittest.TestCase):
    square = {"id": "square", "uvs": [(0, 1), (1, 1), (1, 0), (0, 0)], "indices": [0, 1, 2, 0, 2, 3]}
    small = {"id": "small", "uvs": [(0, 1), (0.5, 1), (0, 0.5)], "indices": [0, 1, 2]}

    def test_outline(self):
        (row,) = loops(self.square["indices"])
        self.assertEqual((len(row), set(row)), (4, {0, 1, 2, 3}))  # without the diagonal
        self.assertEqual(sorted(len(r) for r in loops([0, 1, 2, 5, 6, 7])), [3, 3])

    def test_click(self):
        both = [self.square, self.small]
        self.assertEqual(meshes_at(0.1, 0.1, both), ["small", "square"])
        self.assertEqual(meshes_at(0.9, 0.9, both), ["square"])
        self.assertEqual(meshes_at(1.1, 0.5, both), [])
        cycle = Cycle(0.01)
        self.assertEqual([cycle.pick((0.1, 0.1), "ab") for _ in range(3)], ["a", "b", "a"])
        self.assertEqual(cycle.pick((0.5, 0.1), "ab"), "a")


class ViewportTest(unittest.TestCase):
    def test_reference_follows_camera_relative_to_capture(self):
        stage = Stage(700, 400, (400, 400))
        before = Viewport(1.5, .2, -.3)
        self.assertEqual(stage.reference((800, 800), before, before), (150, 0, 400, 400))
        after = Viewport(3, .2, .3)
        self.assertEqual(stage.reference((800, 800), after, before), (-90, -380, 800, 800))
        self.assertEqual(stage.reference((800, 800), after, before, reflected=True), (70, -380, 800, 800))
        self.assertEqual(stage.reference((800, 400), Viewport(), Viewport()), (150, 100, 400, 200))

    def test_zoom_keeps_the_point_under_the_pointer(self):
        view, at = Viewport(1.5, 0.2, -0.1), (0.4, 0.3)
        before = ((at[0] - view.x) / view.zoom, (at[1] - view.y) / view.zoom)
        zoomed = view.zoomed(1.7, at)
        after = ((at[0] - zoomed.x) / zoomed.zoom, (at[1] - zoomed.y) / zoomed.zoom)
        for a, b in zip(before, after, strict=True):
            self.assertAlmostEqual(a, b)

    def test_framing_is_idempotent_even_when_mirrored_and_panned(self):
        view = Viewport(2., .1, -.4)
        src = ((.55, .8), (.2, .72))

        def points():
            return [(-x * view.zoom + view.x, y * view.zoom + view.y) for x, y in src]
        self.assertIsNone(view.frame([]))
        self.assertIsNone(view.frame([(float("nan"), 0.)]))
        view = view.frame(points())
        self.assertAlmostEqual(view.zoom * .35, 1.56)
        self.assertAlmostEqual(view.frame(points()).zoom, view.zoom)
        for a, b in zip(*points(), strict=True):
            self.assertAlmostEqual(a + b, 0.)
        single = Viewport().frame([(3., -.4)])
        self.assertAlmostEqual(single.x, -20.)
        self.assertAlmostEqual(single.zoom * 3 + single.x, 0.)

    def test_scale_transitions_cancel_the_tool_without_emitting_a_drag_end(self):
        from app.ui.stores.stage import StageGesture

        events = []
        view = Viewport(1.3, .3, -.25)
        stage = Stage(700, 400, (400, 400))
        store = SimpleNamespace(view=view, stage=stage, player=object(),
                                drag_start=lambda *_: events.append("start"), drag_move=lambda *_: events.append("move"),
                                drag_cancel=lambda: events.append("cancel"), drag_end=lambda: events.append("end"),
                                _adjust=lambda v: setattr(store, "view", v))
        gesture = StageGesture(store)
        gesture.start(301, 142, 1)
        gesture.move(301, 143, 1, 1.)
        gesture.end(2)
        gesture.start(300, 140, 2)
        gesture.move(310, 160, 2, 1.2)
        gesture.move(330, 170, 2, 1.4)
        self.assertEqual(store.view, view.zoomed(1.4, stage.point(300, 140)).moved(*stage.delta(30, 30)))
        gesture.end(1)
        gesture.start(230, 200, 1)
        gesture.move(232, 202, 1, 1.)
        gesture.end(0)
        self.assertEqual(events, ["start", "move", "cancel"])
        gesture.start(400, 200, 1)
        gesture.end(0)
        self.assertEqual(events[-2:], ["start", "end"])

    def test_zoom_is_limited(self):
        self.assertEqual(Viewport().zoomed(1000).zoom, ZOOM_MAX)

    def test_stage_letterbox(self):
        stage = Stage(400, 200, (100, 100))  # shown 200 × 200 in the middle
        self.assertEqual(stage.point(200, 100), (0, 0))
        self.assertEqual(stage.point(300, 0), (1, 1))
        self.assertEqual(stage.fraction(100, 0), (0, 0))
        self.assertEqual(stage.fraction(0, 200), (0, 1))
        self.assertEqual(stage.delta(100, 100), (1, -1))
        self.assertEqual(stage.stretch, 2)
        self.assertEqual(Stage(400, 50, (100, 100)).stretch, 1)
        self.assertFalse(Stage(200, 200, (400, 400)).misfit)  # made smaller it stays sharp
        self.assertTrue(Stage(400, 400, (200, 200)).misfit)
        self.assertTrue(Stage(400, 200, (400, 400)).misfit)


class FontsTest(unittest.TestCase):
    def test_macos_is_asked_only_for_fonts_every_mac_has(self):
        """For others the system stops the app and offers a download."""
        for language in ("zh", "ja", "en"):
            self.assertLessEqual({*cjk_fallback("macos", language)}, {
                "PingFang SC", "Hiragino Sans GB", "Heiti SC", "Hiragino Sans", "Hiragino Kaku Gothic ProN"})


class ShellRulesTest(unittest.TestCase):
    def test_routes(self):
        self.assertEqual(routes.parse("/viewer/x"), routes.VIEWER)
        self.assertEqual(routes.parse("nonsense"), routes.LIBRARY)
        for destination in routes.DESTINATIONS:
            self.assertIn(routes.entry(destination), (*routes.PRIMARY, *routes.FOOT))
            self.assertTrue(routes.label(destination))

    def test_layout(self):
        wide, upright, phone, lying = LayoutState(1280, 800), LayoutState(768, 1024), LayoutState(390, 844), LayoutState(844, 390)
        self.assertEqual([v.side_panel for v in (wide, upright, phone, lying)], [True, False, False, True])
        self.assertEqual([v.compact for v in (wide, upright, phone, lying)], [False, False, True, False])
        self.assertEqual([v.toolbar for v in (wide, upright, phone, lying)], [True, False, False, True])
        self.assertEqual(phone.content_width, 390)  # the navigation is below
        self.assertLess(phone.content_height, 844)
        self.assertGreaterEqual(LayoutState(840, 600).inspector_width(9999), 260)

    def test_stage_keeps_room(self):
        for width in range(360, 2000, 40):
            for height in range(360, 1200, 40):
                view = LayoutState(width, height)
                if view.side_panel:
                    self.assertGreaterEqual(view.content_width - view.inspector_width(9999), 280, view)
                else:
                    self.assertGreaterEqual(view.sheet_height(0), 140, view)
                    self.assertLess(view.sheet_height(9999), view.content_height / 1.5, view)
                self.assertLess(view.dialog_width(9999), width)

    def test_landscape_phone_with_system_bars(self):
        for width in (512, 568, 600, 604, 640, 844):
            view = LayoutState(width, 336)
            self.assertTrue(view.side_panel)
            panel = view.inspector_width(320)
            self.assertGreaterEqual(panel, 224)
            self.assertGreaterEqual(view.content_width - panel - tokens.Space.SM, 280)
        self.assertFalse(LayoutState(390, 680).side_panel)
        self.assertTrue(LayoutState(360, 604).minimal_bar)
        self.assertFalse(LayoutState(604, 360).minimal_bar)

    def test_text_contrast(self):
        for mode in ("light", "dark"):
            p = tokens.palette(mode)
            pairs = [(p.on_surface, p.surface), (p.on_surface_variant, p.surface), (p.on_primary, p.primary),
                     (p.on_primary_container, p.primary_container), (p.on_inverse_surface, p.inverse_surface),
                     *((s.fg, s.bg) for s in (p.success, p.warning, p.danger, p.info))]
            for fg, bg in pairs:
                self.assertGreaterEqual(tokens.contrast_ratio(fg, bg), 4.5, (mode, fg, bg))


class CurvesTest(unittest.TestCase):
    FRAMES = [{"time": 0.0, "value": 0.0, "interpolation": "bezier"}, {"time": 1.0, "value": 5.0, "interpolation": "stepped"},
              {"time": 2.0, "value": -5.0, "interpolation": "linear"}]

    def test_values(self):
        at = [curves.value_at(self.FRAMES, "value", t) for t in (-1, 0, 0.5, 1, 1.9, 2, 9)]
        self.assertEqual([round(v, 3) for v in at], [0, 0, 2.5, 5, 5, -5, -5])
        self.assertIsNone(curves.value_at([], "value", 0))

    def test_inverse_step_takes_effect_at_the_left_key_as_in_cubism(self):
        frames = curves.interpolate(self.FRAMES, 1, curves.INVERSE_STEPPED)
        self.assertEqual([curves.value_at(frames, "value", t) for t in (1 - 1e-14, 1, 1.0001)], [-5, -5, -5])

    def test_inserting_the_current_value_preserves_the_curve_including_flat_endpoints(self):
        for end, handles in ((26, [.21, 1.3, .81, .6]), (-10, [.23, 17, .61, -6]), (4, [0, 0, 1, 1])):
            with self.subTest(end=end):
                frames = [{"time": 2, "value": -10, "interpolation": "bezier", "bezier": {"value": handles}},
                          {"time": 3, "value": end}]
                divided = frames
                for t in (2.43, 2.15, 2.86):
                    divided, index = curves.put(divided, t, {"value": curves.value_at(divided, "value", t)})
                    self.assertEqual(divided[index]["time"], t)
                self.assertEqual(len(frames), 2)
                for j in range(101):
                    t = 2 + j / 100
                    self.assertAlmostEqual(curves.value_at(frames, "value", t), curves.value_at(divided, "value", t), places=6)

    def test_both_tangents_follow_a_key_inserted_off_the_curve(self):
        frames, index = curves.put(self.FRAMES, 0.5, {"value": 0.0})
        left = curves.handles(frames[index - 1], frames[index], "value")
        right = curves.handles(frames[index], frames[index + 1], "value")
        self.assertEqual(left[0][1], 0.0)
        self.assertEqual(right[1][1], 5.0)
        self.assertLess(left[1][1], 0.0)
        self.assertAlmostEqual(left[1][1], -right[0][1])

    def test_keys(self):
        frames, index = curves.put(self.FRAMES, 1.5, {"value": 1.0})
        self.assertEqual((index, frames[2]["interpolation"]), (2, "stepped"))
        frames, index = curves.put(self.FRAMES, 1.0, {"value": 1.0})
        self.assertEqual((index, len(frames), frames[1]["value"]), (1, 3, 1.0))
        self.assertEqual(self.FRAMES[1]["value"], 5.0)  # what was passed stays
        moved = curves.move(self.FRAMES, 1, time=9.0, values={"value": 99.0}, duration=3.0, limits=(-10, 10))
        self.assertTrue(1.9 < moved[1]["time"] < 2.0)
        self.assertEqual(moved[1]["value"], 10)
        self.assertEqual(len(curves.remove(self.FRAMES, 0)), 2)

    def test_handles(self):
        frames = curves.move_handle(self.FRAMES, 0, "value", 0, 0.9, 5.0)
        self.assertEqual(frames[0]["bezier"]["value"], [0.75, 1.0, 0.75, 1.0])  # never past the second one
        flat = curves.interpolate([{"time": 0.0, "value": 1.0}, {"time": 1.0, "value": 1.0}], 0, curves.BEZIER)
        flat = curves.move_handle(flat, 0, "value", 0, 0.2, 3.0)
        self.assertEqual(curves.handles(flat[0], flat[1], "value")[0], (0.2, 3.0))

    def test_playhead(self):
        self.assertEqual(playback.advance(1.9, 0.2, 0.0, 2.0, False), (2.0, False))
        time, going = playback.advance(1.9, 0.2, 1.0, 2.0, True)
        self.assertAlmostEqual(time, 1.1)
        self.assertTrue(going)
        self.assertEqual(playback.clip((3.0, 9.0), 2.0), (0.0, 2.0))

    def test_step_frames_is_reversible_on_grid_and_clamps_at_the_ends(self):
        for fps in (24, 29.97, 30, 60):
            t = 8 / fps
            self.assertAlmostEqual(playback.step_frame(t, 1, fps, 2), 9 / fps)
            self.assertAlmostEqual(playback.step_frame(t, -1, fps, 2), 7 / fps)
        self.assertEqual(playback.step_frame(0, -1, 24, 1.45), 0)
        self.assertEqual(playback.step_frame(1.45, 1, 24, 1.45), 1.45)
        self.assertAlmostEqual(playback.step_frame(1.45, -1, 24, 1.45), 34 / 24)

    def test_shortcuts(self):
        self.assertEqual(shortcuts.spell("Z", shift=True, meta=True, platform="darwin"), "Mod+Shift+Z")
        self.assertEqual(shortcuts.spell("Z", meta=True, platform="win32"), "Z")
        self.assertEqual(shortcuts.find("Mod+Shift+Z", {}), "redo")
        self.assertEqual(shortcuts.find("K", {"add_key": ""}), "")
        self.assertEqual(shortcuts.conflicts({}), set())
        self.assertEqual(shortcuts.conflicts({"redo": "Mod+Z"}), {"undo", "redo"})
        self.assertEqual(shortcuts.pretty("Mod+Shift+Z", "darwin"), "⇧⌘Z")
        custom = shortcuts.changed({"gone": "X"}, "play", "P")
        self.assertEqual(custom, {"play": "P"})
        self.assertEqual(shortcuts.changed(custom, "play", "Space"), {})


class ArchitectureTest(unittest.TestCase):
    """core ← presentation ← ui, icons and colors in one place."""

    def files(self, folder):
        return [(p, p.read_text(encoding="utf-8")) for p in Path(ROOT, "app", folder).rglob("*.py")]

    def test_layers(self):
        for path, text in self.files("core"):
            self.assertNotRegex(text, r"import flet as|from \.\.+(ui|presentation)", path)
        for path, text in self.files("presentation"):
            self.assertNotRegex(text, r"import flet|from \.\.+ui", path)

    def test_icons_exist(self):
        """A missing one would only show when its part of a page is drawn."""
        for path, text in self.files("ui"):
            for group, name in re.findall(r"\b(AppIcon|StateIcon|NavIcon)\.([A-Z_0-9]+)", text):
                self.assertTrue(hasattr(getattr(icons, group), name), f"{path}: {group}.{name}")

    def test_icons_and_colors(self):
        for path, text in self.files("ui"):
            if path.name != "icons.py":
                self.assertNotIn("ft.Icons.", text, path)
            if path.name != "tokens.py":
                self.assertIsNone(re.search(r'"#[0-9A-Fa-f]{6,8}"', text), path)


if __name__ == "__main__":
    unittest.main()
