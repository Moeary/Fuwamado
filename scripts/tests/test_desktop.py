"""Models on the desktop, with the window replaced: what is asked of it, and what is left when it goes."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from isolation import isolate

isolate()

from pages import PageCase
from PIL import Image

from app.bootstrap import temp_dir
from app.i18n import tr
from app.ui.components.desktop_dialog import show_desktop
from app.ui.services import own_client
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
        image.paste((255, 0, 0, 255), box)
        return image

    async def flush(self, timeout=0):
        pass


class Window:
    def __init__(self, player, on_close, **settings):
        self.player, self.on_close, self.settings, self.last_error = player, on_close, settings, None

    async def configure(self, **changes):
        self.settings.update(changes)

    async def recover(self):
        self.settings.update(click_through=False)

    def pause(self):
        self.player.paused = True

    def play(self):
        self.player.paused = False

    async def close(self):
        self.on_close(self)


async def summon(player, **settings):
    return Window(player, **settings)


class DesktopTest(PageCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        patcher = patch("flet_anim.pet.summon", summon)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store, viewer = self.shell.desktop, self.shell.viewer
        viewer.player = Player()
        viewer.state.name, viewer.state.kind, viewer.state.path, viewer.state.phase = "hero", "live2d", "/models/hero.model3.json", READY

    async def test_put_change_dismiss(self):
        store = self.store
        self.assertTrue(store.offered())
        await store.put()
        await store.put()
        first, second = (p.number for p in store.state.pets)
        window = store._windows[first]
        self.assertEqual(window.settings["opacity"], 1.0)  # seen once it fits
        self.assertLess(window.player.options["width"], window.player.options["height"])  # as narrow as the figure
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


class OwnClientTest(unittest.TestCase):
    def test_command(self):
        with patch.object(sys, "platform", "darwin"):
            self.assertEqual(own_client.command("tcp://x", "/tmp/pid", "/Applications/Fuwamado.app/Contents/MacOS/Fuwamado"),
                             ["open", str(Path("/Applications/Fuwamado.app")), "-n", "-W", "--args", "tcp://x", "/tmp/pid"])
        with patch.object(sys, "platform", "win32"):
            self.assertEqual(own_client.command("tcp://x", "pid", "Fuwamado.exe"), ["Fuwamado.exe", "tcp://x", "pid"])


if __name__ == "__main__":
    unittest.main()
