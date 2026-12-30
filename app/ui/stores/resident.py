"""Desktop lifecycle. Only a confirmed tray entry may leave the main window hidden."""
from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import suppress
from dataclasses import dataclass

import flet as ft

from ... import edition
from ...config import app_config
from ...desktop.host import Host, Options, Status
from ...desktop.instance import Instance
from ...i18n import tr
from .. import routes
from ..services.dialogs import dialog_open

_log = logging.getLogger(__name__)
PREFERENCES = ("keep_running", "desktop_hotkey", "pause_fullscreen", "battery_saver")


@ft.observable
@dataclass
class ResidentState:
    busy: bool = False
    hidden: bool = False
    other_manager: bool = False
    login: bool = False
    login_issue: str = ""
    problem: str = ""
    status: Status = Status()


def options():
    return Options(*(app_config.get(key) for key in PREFERENCES))


def menu(desktop):
    rows = [("show", tr("Open Fuwamado", "打开 Fuwamado", "Fuwamado を開く")),
            ("desktop", tr("Manage desktop…", "管理桌面…", "デスクトップを管理…"))]
    if desktop.pets:
        rows.extend([
            ("", ""),
            ("visibility", tr("Show models", "恢复显示", "再表示") if desktop.all_hidden else
             tr("Hide models", "隐藏全部角色", "すべて隠す")),
            ("pause", tr("Resume playback", "继续播放", "再生を再開") if desktop.all_paused else
             tr("Pause playback", "暂停桌面播放", "再生を一時停止"))])
        for pet in desktop.pets:
            if len(desktop.pets) > 1 and not desktop.all_hidden:
                label = tr("Hide", "隐藏", "隠す") if pet.visible else tr("Show", "显示", "表示")
                rows.append((f"role:{pet.number}", f"{label} · {pet.number} {pet.name[:32]}"))
            if pet.actions and not desktop.suspended:
                rows.append((f"next:{pet.number}",
                             tr("Next motion", "下一动作", "次の動作") + f" · {pet.number} {pet.name[:32]}"))
    if desktop.layouts:
        rows.append(("", ""))
        for name, _ in desktop.layouts[:8]:
            label = name or tr("Default layout", "默认布局", "標準の配置")
            rows.append(("layout:" + name, tr("Load", "载入", "読み込む") + " · " + label + "…"))
    rows.extend([("", ""), ("quit", tr("Quit Fuwamado", "退出 Fuwamado", "Fuwamado を終了"))])
    return tuple(rows)


class ResidentStore:
    def __init__(self, shell):
        self.shell = shell
        self.state = ResidentState()
        self._lock = asyncio.Lock()
        self._window_lock = asyncio.Lock()
        self._sway = None
        self._host = self._task = None
        self._ready = False
        self._closing = False
        self._awaiting_restore = False
        self.instance: Instance | None = None
        self.reopened = False

    def _release_instance(self):
        if self.instance is not None:
            self.instance.close()
            self.instance = None

    async def start(self):
        if edition.remote():
            return False
        from ...desktop import login

        try:
            self.state.login = await asyncio.to_thread(login.configure)
        except (OSError, ValueError) as exc:
            self.state.login_issue = str(exc)
        if options().enabled:
            await self.apply()
        return login.launched()

    async def change_login(self, enable):
        if self._closing or edition.remote() or self.state.busy:
            return
        from ...desktop import login

        async with self._lock:
            if self._closing or self.state.other_manager:
                return
            self.state.busy = True
            try:
                self.state.login = await asyncio.to_thread(login.configure, enable)
                self.state.login_issue = ""
            except (OSError, ValueError) as exc:
                self.state.login_issue = str(exc)
                self.shell.failed(tr("Could not change the login item", "无法更改登录启动项", "ログイン項目を変更できません"), exc)
            finally:
                self.state.busy = False

    async def apply(self, key=None, value=False):
        if self._closing or edition.remote() or (key is not None and key not in PREFERENCES):
            return
        async with self._lock:
            if self._closing or (self.state.other_manager and key is not None):
                return
            self.state.busy = True
            try:
                # Explicit --open launches may coexist. Only the owner should
                # start background playback or overwrite its preferences.
                keep = bool(value) if key == "keep_running" else app_config.get("keep_running")
                if keep and self.instance is None:
                    self.instance = Instance.claim()
                    if self.instance is None:
                        self.state.other_manager = True
                        self.state.problem = tr("Another window manages background playback for this library.",
                                                "另一个窗口正在管理这个资源库的桌面播放。",
                                                "このライブラリのデスクトップ再生は別のウィンドウで管理中です。")
                        return
                self.state.other_manager = False
                if key is not None:
                    app_config.set(key, bool(value))
                if self.state.hidden:
                    await self.show()
                await self._stop()
                self.state.problem = ""
                requested = options()
                if not requested.tray:
                    self._release_instance()
                if not requested.enabled:
                    return
                rows = menu(self.shell.desktop.state)
                self._host = Host(requested, rows)
                self._task = asyncio.create_task(self._watch(self._host, rows))
                # Startup is asynchronous, especially with a freshly logged-in Linux panel.
                async with asyncio.timeout(12):
                    while self._host and not self._ready:
                        await asyncio.sleep(.05)
            except Exception as exc:
                await self._stop()
                self._release_instance()
                self._problem(exc)
            finally:
                self.state.busy = False

    def _problem(self, exc):
        _log.warning("Desktop controls unavailable: %s", str(exc) or type(exc).__name__)
        self.state.problem = tr("Desktop controls unavailable. Closing the window will quit.",
                                "系统控制入口不可用，关闭主窗口将退出应用。",
                                "システムメニューが使えないため、ウィンドウを閉じると終了します。")
        self.shell.notify("warning", self.state.problem)

    def _status(self, status):
        if sys.platform == "darwin" and self.state.status.tray != status.tray:
            from ..services.wallpaper import manage_menu

            manage_menu(status.tray)
        self.state.status = status
        desktop = self.shell.desktop
        if desktop.state.fullscreen != bool(status.fullscreen) or desktop.state.on_battery != bool(status.battery):
            desktop.power(fullscreen=bool(status.fullscreen), on_battery=bool(status.battery))

    async def _watch(self, host, rows):
        try:
            while host is self._host:
                for kind, data in host.messages():
                    if kind == "status":
                        self._ready = True
                        self._status(data)
                        if self.state.hidden and not data.tray:
                            await self.show()
                    elif kind == "action":
                        # A layout switch may need a confirmation. Keep processing host events meanwhile.
                        self.shell.page.run_task(self.dispatch, data)
                    else:
                        raise RuntimeError(data)
                current = menu(self.shell.desktop.state)
                if rows != current:
                    rows = current
                    host.update(rows)
                if self.instance and self.instance.requested():
                    self.reopened = True
                    await self.show()
                await asyncio.sleep(.2)
        except Exception as exc:
            if host is self._host and not self._closing:
                try:
                    self._status(Status())
                    if self.state.hidden:
                        await self.show()
                    self._problem(exc)
                finally:
                    # A concurrent shutdown takes ownership before cancelling this task.
                    if self._host is host:
                        self._host = None
                        self._ready = False
                        self._release_instance()
                        await asyncio.to_thread(host.close)

    async def hide(self):
        async with self._window_lock:
            if self._closing or not self.state.status.tray or self._host is None:
                return False
            window = self.shell.page.window
            self.state.hidden = True
            if sys.platform == "linux":
                from ...desktop.linux import SwayWindow, wayland_window

                if wayland_window():
                    # Unmapping a GTK3 Wayland surface while Flutter draws into it
                    # can crash libgdk. Let the compositor put the window away.
                    target = self._sway or await asyncio.to_thread(SwayWindow.find)
                    if target and await asyncio.to_thread(target.move, hide=True):
                        self._sway = target
                        return True
                    window.minimized = True
                else:
                    window.visible = False
            elif sys.platform == "darwin":
                # Ordering out the last normal NSWindow terminates Flet's macOS runner.
                window.skip_task_bar = True
                window.minimized = True
            else:
                window.visible = False
            self.shell.page.update()
            return True

    async def show(self):
        page = self.shell.page
        async with self._window_lock:
            if self._sway and await asyncio.to_thread(self._sway.move, hide=False):
                self._sway = None
            if sys.platform == "darwin":
                if self.state.hidden or page.window.minimized:
                    self._awaiting_restore = True
                page.window.skip_task_bar = False
            page.window.visible = True
            page.window.minimized = False
            page.window.focused = True
            page.update()
            self.state.hidden = False
        with suppress(RuntimeError, TimeoutError):
            await asyncio.wait_for(page.window.to_front(), 3)

    async def restored(self):
        # macOS can finish restoring *after* a second Close. AppKit ignores
        # minimization during that animation. Reapply only a still-current close.
        if self._awaiting_restore:
            self._awaiting_restore = False
            if self.state.hidden:
                await self.hide()
        elif sys.platform == "linux" and not self._sway:
            self.state.hidden = False

    async def request_close(self):
        if self._closing:
            return
        if app_config.get("keep_running") and await self.hide():
            return
        await self.shell.close()

    async def dispatch(self, action):
        if self._closing or edition.remote():
            return
        desktop = self.shell.desktop
        if action == "visibility":
            await desktop.hide_all()
        elif action == "pause":
            desktop.pause_all()
        elif action.startswith("role:"):
            key = action.removeprefix("role:")
            if not desktop.state.opening and not desktop.state.all_hidden:
                pet = next((p for p in desktop.state.pets if str(p.number) == key), None)
                if pet is not None:
                    await desktop.configure(pet.number, visible=not pet.visible)
        elif action.startswith("next:"):
            key = action.removeprefix("next:")
            if key.isdecimal() and not desktop.state.opening and not desktop.state.suspended:
                desktop.playback(int(key), advance=True)
        elif action == "quit":
            if self.shell.editor.state.dirty or dialog_open(self.shell.page):
                await self.show()
            await self.shell.close()
        elif action in ("show", "desktop") or action.startswith("layout:"):
            await self.show()
            if action != "show" and not dialog_open(self.shell.page):
                self.shell.enter(routes.DESKTOP)
                if action.startswith("layout:") and self.shell.state.destination == routes.DESKTOP:
                    await desktop.restore_layout(action.removeprefix("layout:"))

    async def _stop(self):
        host, self._host = self._host, None
        task, self._task = self._task, None
        self._ready = False
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if host:
            await asyncio.to_thread(host.close)
        if self.state.status != Status():
            self._status(Status())

    async def shutdown(self):
        self._closing = True
        async with self._lock:
            try:
                await self._stop()
            finally:
                self._release_instance()
