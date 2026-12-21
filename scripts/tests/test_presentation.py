import re
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

from app.core.models import LibraryEntry
from app.presentation.library_view import Query, apply
from app.presentation.viewport import ZOOM_MAX, Stage, Viewport
from app.ui import routes, tokens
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


class ViewportTest(unittest.TestCase):
    def test_zoom_keeps_the_point_under_the_pointer(self):
        view, at = Viewport(1.5, 0.2, -0.1), (0.4, 0.3)
        before = ((at[0] - view.x) / view.zoom, (at[1] - view.y) / view.zoom)
        zoomed = view.zoomed(1.7, at)
        after = ((at[0] - zoomed.x) / zoomed.zoom, (at[1] - zoomed.y) / zoomed.zoom)
        for a, b in zip(before, after, strict=True):
            self.assertAlmostEqual(a, b)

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


class ShellRulesTest(unittest.TestCase):
    def test_routes(self):
        self.assertEqual(routes.parse("/viewer/x"), routes.VIEWER)
        self.assertEqual(routes.parse("nonsense"), routes.LIBRARY)

    def test_layout(self):
        wide, small = LayoutState(1280, 800), LayoutState(720, 520)
        self.assertTrue(wide.rail_extended and wide.side_panel)
        self.assertFalse(small.rail_extended or small.side_panel)
        self.assertGreaterEqual(LayoutState(840, 600).inspector_width(9999), 260)

    def test_text_contrast(self):
        for mode in ("light", "dark"):
            p = tokens.palette(mode)
            pairs = [(p.on_surface, p.surface), (p.on_surface_variant, p.surface), (p.on_primary, p.primary),
                     (p.on_primary_container, p.primary_container), (p.on_inverse_surface, p.inverse_surface),
                     *((s.fg, s.bg) for s in (p.success, p.warning, p.danger, p.info))]
            for fg, bg in pairs:
                self.assertGreaterEqual(tokens.contrast_ratio(fg, bg), 4.5, (mode, fg, bg))


class ArchitectureTest(unittest.TestCase):
    """core ← presentation ← ui, icons and colors in one place."""

    def files(self, folder):
        return [(p, p.read_text(encoding="utf-8")) for p in Path(ROOT, "app", folder).rglob("*.py")]

    def test_layers(self):
        for path, text in self.files("core"):
            self.assertNotRegex(text, r"import flet as|from \.\.+(ui|presentation)", path)
        for path, text in self.files("presentation"):
            self.assertNotRegex(text, r"import flet|from \.\.+ui", path)

    def test_icons_and_colors(self):
        for path, text in self.files("ui"):
            if path.name != "icons.py":
                self.assertNotIn("ft.Icons.", text, path)
            if path.name not in ("tokens.py", "viewer.py"):  # the viewer's backdrops are picture content
                self.assertIsNone(re.search(r'"#[0-9A-Fa-f]{6,8}"', text), path)


if __name__ == "__main__":
    unittest.main()
