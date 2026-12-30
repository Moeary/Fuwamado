"""Exercise background playback without touching actual login items or the system tray."""
import asyncio
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from isolation import isolate

isolate()

from pages import PageCase, walk

from app import edition
from app.config import Settings
from app.desktop import linux, login, windows
from app.desktop.host import Options, Status
from app.desktop.instance import Instance
from app.ui import routes
from app.ui.stores import resident
from app.ui.stores.desktop import Pet


class LoginTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.args = [str(self.home / "Fuwamado 100% $test"), login.FLAG]
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(login, "command", return_value=self.args))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name))

    def test_read_is_passive_and_mac_login_is_per_user(self):
        with patch.object(sys, "platform", "darwin"):
            path, _ = login._entry()
            self.assertFalse(login.configure())
            self.assertFalse(path.parent.exists())
            self.assertTrue(login.configure(True))
            self.assertTrue(login.configure())
            item = plistlib.loads(path.read_bytes())
            self.assertEqual(item["ProgramArguments"], self.args)
            self.assertEqual(item["LimitLoadToSessionType"], "Aqua")
            self.assertTrue(item["RunAtLoad"])
            self.assertEqual(item["EnvironmentVariables"]["FUWAMADO_LOGIN"], "1")
            self.assertFalse(login.configure(False))
            self.assertFalse(path.exists())

    def test_xdg_escaping_and_collision(self):
        with patch.object(sys, "platform", "linux"):
            path, _ = login._entry()
            self.assertEqual(path.parent, self.home / "autostart")
            self.assertTrue(login.configure(True))
            self.assertIn('100%% \\\\$test" "--fuwamado-login"', path.read_text(encoding="utf-8"))
            self.assertTrue(login.configure(True))
            self.assertFalse(login.configure(False))
            path.write_bytes(b"other login item")
            for action in (True, False, None):
                with self.assertRaises(FileExistsError):
                    login.configure(action)
            self.assertEqual(path.read_bytes(), b"other login item")
            self.args[0] = "not\nan argument"
            with self.assertRaises(ValueError):
                login.configure(True)

    @unittest.skipIf(sys.platform == "win32", "Making symbolic links may require administrator access")
    def test_no_follow_or_delete_of_a_symlink(self):
        with patch.object(sys, "platform", "linux"):
            path, data = login._entry()
            path.parent.mkdir()
            target = self.home / "original"
            target.write_bytes(data)
            path.symlink_to(target)
            with self.assertRaises(FileExistsError):
                login.configure(False)
            self.assertTrue(path.is_symlink())
            self.assertEqual(target.read_bytes(), data)

    def test_windows_run_key_quoting_and_ownership(self):
        registry = MagicMock(KEY_QUERY_VALUE=1, KEY_SET_VALUE=2, REG_SZ=1)
        registry.QueryValueEx.side_effect = FileNotFoundError()
        with patch.dict(sys.modules, winreg=registry), patch.object(sys, "platform", "win32"):
            self.assertFalse(login.configure())
            registry.SetValueEx.assert_not_called()
            self.assertTrue(login.configure(True))
            key = registry.OpenKey.return_value.__enter__.return_value
            value = subprocess.list2cmdline(self.args)
            registry.SetValueEx.assert_called_once_with(key, login.LABEL, 0, 1, value)
            self.assertEqual(registry.OpenKey.call_args.args[0], registry.HKEY_CURRENT_USER)
            registry.QueryValueEx.side_effect = None
            registry.QueryValueEx.return_value = ("different", 1)
            with self.assertRaises(FileExistsError):
                login.configure(False)
            registry.DeleteValue.assert_not_called()
            registry.QueryValueEx.return_value = (value, 1)
            self.assertFalse(login.configure(False))
            registry.DeleteValue.assert_called_once_with(key, login.LABEL)


class PlatformTest(unittest.TestCase):
    def test_windows_lock_preserves_native_errors_and_reports_real_contention(self):
        stream, crt, kernel = Mock(), Mock(), Mock()
        stream.fileno.return_value = 9
        crt.get_osfhandle.return_value = 2**34
        failure = PermissionError("denied")
        with (patch.dict(sys.modules, msvcrt=crt),
              patch.object(windows.c, "WinDLL", create=True, return_value=kernel),
              patch.object(windows.c, "get_last_error", create=True, side_effect=[33, 5]),
              patch.object(windows.c, "WinError", create=True, return_value=failure) as win_error):
            kernel.LockFile.return_value = 1
            windows.lock_instance(stream)
            crt.get_osfhandle.assert_called_once_with(9)
            kernel.LockFile.assert_called_once_with(2**34, 0, 0, 1, 0)
            kernel.LockFile.return_value = 0
            with self.assertRaises(BlockingIOError):
                windows.lock_instance(stream)
            with self.assertRaisesRegex(PermissionError, "denied"):
                windows.lock_instance(stream)
            win_error.assert_called_once_with(5)

    def test_failed_win32_window_never_claims_a_working_tray_or_shortcut(self):
        api, gui, con = MagicMock(), MagicMock(), MagicMock()
        gui.CreateWindow.return_value = 0
        with (patch.dict(sys.modules, win32api=api, win32gui=gui, win32con=con),
              patch.dict(os.environ, FLET_PLATFORM="")):
            native = windows.Native(Options(tray=True, hotkey=True), Mock(), None, 42)
            self.assertFalse(native.tray or native.hotkey)
            gui.Shell_NotifyIcon.assert_not_called()
            native.close()
            gui.DestroyWindow.assert_not_called()

    def test_one_owner_per_data_directory_coalesces_reopen_signals(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            first = Instance.claim(folder)
            try:
                self.assertIsNone(Instance.claim(folder))
                self.assertFalse(first.requested())
                for _ in range(2):
                    self.assertIsNone(Instance.claim(folder, notify=True))
                self.assertTrue(first.requested())
                self.assertFalse(first.requested())
                other = Instance.claim(folder / "second-library")
                other.close()
            finally:
                first.close()
            after = Instance.claim(folder)
            self.assertFalse(after.requested())
            after.close()

    def test_flet_runner_never_receives_a_login_flag_as_a_page_url(self):
        with (patch.object(login, "is_packaged", return_value=True),
              patch.object(login, "windows_portable", return_value=False)):
            for platform in ("darwin", "win32", "linux"):
                with patch.object(sys, "platform", platform):
                    command = login.command()
                    self.assertEqual(command[-1], sys.executable)
                    self.assertNotIn(login.FLAG, command)
                    if platform == "linux":
                        self.assertEqual(command[:2], ["/usr/bin/env", "FUWAMADO_LOGIN=1"])
        with patch.object(login, "windows_portable", return_value=True):
            self.assertEqual(login.command()[1], login.FLAG)

    def test_ignore_peripheral_batteries(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            mouse = root / "mouse"
            mouse.mkdir()
            (mouse / "type").write_text("Battery\n")
            (mouse / "status").write_text("Discharging\n")
            (mouse / "scope").write_text("Device\n")
            self.assertFalse(linux.on_battery(root))
            (mouse / "scope").write_text("System\n")
            self.assertTrue(linux.on_battery(root))
            (mouse / "status").write_text("Charging\n")
            self.assertFalse(linux.on_battery(root))
            self.assertIsNone(linux.on_battery(root / "missing"))

    def test_xembed_suppresses_the_appindicator_fallback_icon(self):
        menu = linux._Menu.__new__(linux._Menu)
        menu.status_icon, menu.indicator, menu.indicator_active = 10, 20, False
        menu.pending, menu.set_status, menu.get = Mock(return_value=False), Mock(), Mock()
        menu.embedded_now = Mock(side_effect=[True, True, False, False, True])
        self.assertTrue(menu.pump())
        self.assertTrue(menu.pump())
        menu.set_status.assert_not_called()
        self.assertFalse(menu.pump())
        self.assertFalse(menu.pump())
        menu.set_status.assert_called_once_with(20, 1)
        self.assertTrue(menu.pump())
        menu.set_status.assert_called_with(20, 0)
        self.assertEqual(menu.set_status.call_count, 2)

    def test_wayland_does_not_claim_an_xwayland_shortcut(self):
        with (patch.dict(os.environ, DISPLAY=":0", XDG_SESSION_TYPE="wayland"),
              patch.object(linux, "_X11") as factory):
            native = linux.Native(Options(fullscreen=True, hotkey=True), Mock(), None, 123)
            self.assertFalse(native.hotkey)
            self.assertIsNone(native.fullscreen())
            factory.assert_not_called()
            native.close()

    def test_sway_targets_only_our_own_manager_and_preserves_tiling(self):
        for kind, restore in (("con", ", floating disable"), ("floating_con", "")):
            tree = {"nodes": [{"floating_nodes": [{"pid": os.getpid(), "id": 64, "type": kind},
                                                   {"pid": 2, "id": 32, "name": "FletAnim · Pet"}]}]}
            with (patch.dict(os.environ, SWAYSOCK="/tmp/test"),
                  patch.object(linux.subprocess, "run", return_value=Mock(stdout=json.dumps(tree))) as run):
                manager = linux.SwayWindow.find()
                self.assertTrue(manager.move(hide=True))
                self.assertTrue(manager.move(hide=False))
                scope = f"[pid={os.getpid()} con_id=64] "
                self.assertEqual(run.call_args_list[1].args[0][-1], scope + "move scratchpad")
                self.assertEqual(run.call_args_list[2].args[0][-1], scope + "move container to workspace current" + restore + ", focus")
                run.side_effect = FileNotFoundError
                self.assertFalse(manager.move(hide=True))
                self.assertIsNone(linux.SwayWindow.find())

    def test_sway_distinguishes_a_development_client_from_another_library(self):
        node = {"name": "Fuwamado", "pid": 123, "id": 55}
        with patch.object(Path, "read_text", return_value="Name:\tflet\nPPid:\t321\n"):
            self.assertTrue(linux._manager(node, 321))
            self.assertFalse(linux._manager(node, 32))
            self.assertFalse(linux._manager(dict(node, name="FletAnim · Pet"), 321))
            self.assertFalse(linux._manager(dict(node, id="55"), 321))

    def test_windows_fullscreen_excludes_desktop_and_our_own_windows(self):
        native = windows.Native.__new__(windows.Native)
        native.owner = 111
        native.gui = Mock()
        native.gui.GetClassName.return_value = "SomeGame"
        native.gui.GetWindowRect.return_value = (-2000, 0, 0, 1080)
        native.api, native.con = Mock(), Mock()
        native.api.GetMonitorInfo.return_value = {"Monitor": (-1920, 0, 0, 1080)}
        process = Mock()
        process.GetWindowThreadProcessId.return_value = (1, 222)
        with patch.dict(sys.modules, win32process=process):
            self.assertTrue(native.fullscreen())
            native.gui.GetWindowRect.return_value = (-1920, 0, 0, 1032)
            self.assertFalse(native.fullscreen())
            native.gui.GetWindowRect.return_value = (-1920, 0, 0, 1080)
            process.GetWindowThreadProcessId.return_value = (1, native.owner)
            self.assertFalse(native.fullscreen())
            process.GetWindowThreadProcessId.return_value = (1, 222)
            native.gui.GetClassName.return_value = "WorkerW"
            self.assertFalse(native.fullscreen())


class FakeHost:
    def __init__(self, options, rows):
        self.options, self.rows = options, rows
        self.events = [("status", Status(tray=options.tray, hotkey=options.hotkey))]
        self.closes = 0

    def update(self, rows):
        self.rows = rows

    def messages(self):
        current, self.events = self.events, []
        return current

    def close(self):
        self.closes += 1


class ResidentTest(PageCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.cfg = Settings(Path(os.environ["FUWAMADO_DATA_DIR"]) / f"{self._testMethodName}.json")
        self.store = self.shell.resident
        self.enterContext(patch.object(resident, "app_config", self.cfg))
        self.enterContext(patch.object(resident, "Host", FakeHost))
        self.enterContext(patch.object(type(self.page.window), "to_front", new_callable=AsyncMock))
        self.addAsyncCleanup(self.store.shutdown)

    async def wait(self, condition):
        async with asyncio.timeout(3):
            while not condition():
                await asyncio.sleep(.03)

    async def test_disabled_is_default_and_remote_settings_are_absent(self):
        with patch.object(login, "configure", return_value=False) as configure:
            with patch.object(login, "launched", return_value=False):
                self.assertFalse(await self.store.start())
            configure.assert_called_once_with()
            self.assertIsNone(self.store._host)
            self.assertFalse(await self.store.hide())
            for remote in (edition.SERVER, edition.BROWSER):
                with patch.object(edition, "current", return_value=remote):
                    await self.store.start()
                    await self.store.apply("keep_running", True)
                    await self.store.change_login(True)
                    self.shell.enter(routes.SETTINGS)
                    await self.texts()
                    self.assertFalse(any(getattr(c, "key", None) in ("desktop-login", "keep_running")
                                         for c in walk(self.page.views[0])))
                    self.assertIsNone(self.store._host)
            configure.assert_called_once_with()

    async def test_no_tray_or_host_never_strands_a_hidden_window(self):
        await self.store.apply("keep_running", True)
        host = self.store._host
        await self.store.request_close()
        self.assertTrue(self.store.state.hidden)
        host.events.append(("status", Status(tray=False)))
        await self.wait(lambda: not self.store.state.hidden)
        self.assertTrue(self.page.window.visible)
        with patch.object(self.shell, "close", new_callable=AsyncMock) as quit_app:
            await self.store.request_close()
            quit_app.assert_awaited_once()
        host.events.append(("status", Status(tray=True)))
        await self.wait(lambda: self.store.state.status.tray)
        self.assertTrue(await self.store.hide())
        host.events.append(("error", "lost tray"))
        await self.wait(lambda: host.closes)
        self.assertFalse(self.store.state.hidden)
        self.assertIsNone(self.store._host)
        self.assertTrue(self.store.state.problem)
        await self.store.shutdown()
        self.assertEqual(host.closes, 1)

    async def test_second_window_never_replays_a_resident_layout_or_claims_a_second_tray(self):
        # A window launched with --open keeps its own workspace, even when another
        # process already owns the background controls for this data directory.
        owner = Instance.claim()
        self.assertIsNotNone(owner)
        try:
            self.cfg.set("keep_running", True)
            self.cfg.set("restore_desktop", True)
            await self.store.apply()
            self.assertIsNone(self.store._host)
            self.assertTrue(self.store.state.problem)
            self.assertFalse(await self.store.hide())
            self.shell.desktop.state.saved = 2
            with (patch.object(self.shell.library, "library", Mock()),
                  patch("app.ui.stores.desktop.app_config", self.cfg),
                  patch.object(self.shell.desktop, "_read_layouts", new_callable=AsyncMock),
                  patch.object(self.shell.desktop, "restore_layout", new_callable=AsyncMock) as restore):
                await self.shell.desktop.start(wait=True)
                restore.assert_not_awaited()
            await self.store.apply("keep_running", False)
            self.assertTrue(self.cfg.get("keep_running"))
            with patch.object(login, "configure") as configure:
                await self.store.change_login(True)
                configure.assert_not_called()
            self.assertFalse(owner.requested())
        finally:
            owner.close()
        await self.store.apply()
        self.assertFalse(self.store.state.problem)
        self.assertTrue(await self.store.hide())

    async def test_disabling_reopens_window_and_resets_power_overrides(self):
        await self.store.apply("keep_running", True)
        first = self.store._host
        await self.store.hide()
        await self.store.apply("battery_saver", True)
        self.assertFalse(self.store.state.hidden)
        self.assertEqual(first.closes, 1)
        second = self.store._host
        second.events.append(("status", Status(tray=True, battery=True)))
        await self.wait(lambda: self.shell.desktop.state.on_battery)
        await self.store.apply("battery_saver", False)
        self.assertFalse(self.shell.desktop.state.on_battery)
        await self.store.hide()
        await self.store.apply("keep_running", False)
        self.assertTrue(self.page.window.visible)
        self.assertIsNone(self.store._host)

    async def test_wayland_never_unmaps_a_live_flutter_surface(self):
        await self.store.apply("keep_running", True)
        window = self.page.window
        with (patch.object(resident.sys, "platform", "linux"),
              patch.dict(os.environ, WAYLAND_DISPLAY="wayland-0", GDK_BACKEND="", SWAYSOCK="")):
            for backend in ("", "wayland", "wayland,x11"):
                os.environ["GDK_BACKEND"] = backend
                await self.store.request_close()
                self.assertTrue(window.visible)
                self.assertTrue(window.minimized)
                await self.store.show()
                self.assertTrue(window.visible)
                self.assertFalse(self.store.state.hidden)
                self.assertFalse(window.minimized)
            os.environ["GDK_BACKEND"] = "x11"
            await self.store.request_close()
            self.assertFalse(window.visible)
            await self.store.show()
            self.assertTrue(window.focused)

    async def test_sway_restores_the_manager_if_the_tray_disappears(self):
        await self.store.apply("keep_running", True)
        target = Mock()
        with (patch.object(resident.sys, "platform", "linux"),
              patch.dict(os.environ, GDK_BACKEND="wayland"),
              patch.object(linux.SwayWindow, "find", return_value=target)):
            await self.store.request_close()
            self.assertTrue(self.store.state.hidden)
            target.move.assert_called_once_with(hide=True)
            self.store._host.events.append(("status", Status(tray=False)))
            await self.wait(lambda: not self.store.state.hidden)
            target.move.assert_called_with(hide=False)
            self.assertIsNone(self.store._sway)
            self.assertTrue(self.page.window.visible)

    async def test_close_while_mac_restore_is_animating_honors_the_last_action(self):
        await self.store.apply("keep_running", True)
        with patch.object(resident.sys, "platform", "darwin"):
            await self.store.request_close()
            await self.store.show()
            await self.store.request_close()
            self.page.window.minimized = False
            await self.store.restored()
            self.assertTrue(self.page.window.minimized)
            self.assertTrue(self.store.state.hidden)
            await self.store.show()
            await self.store.request_close()
            await self.store.show()
            await self.store.restored()
            self.assertFalse(self.page.window.minimized)
            self.assertFalse(self.store.state.hidden)

    async def test_live_menu_rebuild_and_safe_dispatch(self):
        await self.store.apply("keep_running", True)
        desktop = self.shell.desktop
        desktop.state.pets = (Pet(3, "Lumi", actions=((0, "idle"), (1, "wave"))), Pet(5, "Lumi 2", visible=False))
        desktop.state.layouts = (("Evening", 2), ("", 1))
        await self.wait(lambda: "layout:Evening" in dict(self.store._host.rows))
        self.assertIn("next:3", dict(self.store._host.rows))
        self.assertIn("role:5", dict(self.store._host.rows))
        with patch.object(desktop, "configure", new_callable=AsyncMock) as configure:
            await self.store.dispatch("role:5")
            await self.store.dispatch("role:4")
            desktop.state.all_hidden = True
            await self.store.dispatch("role:3")
            configure.assert_awaited_once_with(5, visible=True)
        with patch.object(desktop, "playback") as play:
            await self.store.dispatch("next:3")
            play.assert_called_once_with(3, advance=True)
            desktop.state.fullscreen = True
            await self.store.dispatch("next:3")
            self.assertEqual(play.call_count, 1)
        with patch.object(desktop, "restore_layout", new_callable=AsyncMock) as restore:
            await self.store.dispatch("layout:Evening")
            self.assertEqual(self.shell.state.destination, routes.DESKTOP)
            restore.assert_awaited_once_with("Evening")

    async def test_login_hides_only_after_successful_restore(self):
        shell = self.shell
        self.enterContext(patch.object(shell, "refresh_runtimes", new_callable=AsyncMock))
        self.enterContext(patch.object(shell.library, "start", new_callable=AsyncMock))
        restore = self.enterContext(patch.object(shell.desktop, "start", new_callable=AsyncMock))
        self.enterContext(patch.object(login, "launched", return_value=True))
        configure = self.enterContext(patch.object(login, "configure", return_value=True))
        self.cfg.set("keep_running", True)
        await shell.start()
        restore.assert_awaited_once_with(wait=True)
        self.assertFalse(self.store.state.hidden)
        shell.desktop.state.pets = (Pet(3, "Lumi"),)
        shell.desktop.state.incomplete = True
        await shell.start()
        self.assertFalse(self.store.state.hidden)
        shell.desktop.state.incomplete = False
        await shell.start()
        self.assertTrue(self.store.state.hidden)
        self.assertTrue(all(not call.args for call in configure.call_args_list))

    async def test_quit_honors_cancelled_unsaved_prompt(self):
        await self.store.apply("keep_running", True)
        self.shell.editor.state.dirty = True
        await self.store.hide()
        with patch.object(self.shell.editing, "leave", new_callable=AsyncMock, return_value=False):
            await self.store.dispatch("quit")
        self.assertFalse(self.store.state.hidden)
        self.assertFalse(self.shell._quitting)
        self.assertTrue(self.store.state.status.tray)
