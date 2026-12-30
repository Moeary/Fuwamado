"""Give AppKit and GTK a main thread in a packaged Flet application.

Flutter owns the GUI thread in a build. The Python interpreter runs on a
different thread, even though Python calls it MainThread. Keep the model,
clock and event handlers in DesktopPet. Only its native wallpaper surfaces
live in one helper, with an acknowledged RGBA buffer per window.
"""
from __future__ import annotations

import asyncio
import itertools
import multiprocessing
import signal
import sys
from contextlib import suppress
from multiprocessing.shared_memory import SharedMemory

from flet_anim import pet
from flet_anim.core.session import Frame
from flet_anim.pet import _surface as native_surface
from flet_anim.pet._flet import FletWindow


def _mac_menu(managed: bool):
    # FletAnim 0.9.0 adds its own status item for a wallpaper. Avoid two
    # independent pause controls. Preserve any override set in the old menu.
    if sys.platform == "darwin":
        with suppress(ImportError, AttributeError, RuntimeError):
            from flet_anim.pet import _mac_wallpaper

            if host := _mac_wallpaper._host:
                host.item.setVisible_(not managed or host.paused or host.index != 0)


def manage_menu(managed: bool):
    """Restore the original menu as soon as the application tray goes away."""
    if sys.platform != "darwin":
        return
    host = _host
    if host is None:
        _mac_menu(managed)
        return

    async def send():
        with suppress(OSError, RuntimeError, TimeoutError):
            await host.call(0, "menu", managed)

    host.loop.create_task(send())


def _run(pipe) -> None:
    try:
        asyncio.run(_serve(pipe))
    finally:
        pipe.close()


async def _serve(pipe) -> None:
    loop = asyncio.get_running_loop()
    incoming = asyncio.Event()
    windows, buffers = {}, {}
    loop.add_reader(pipe.fileno(), incoming.set)

    async def handle(number, action, value):
        if action == "menu":
            _mac_menu(value)
            return
        if action == "open":
            size, settings = value

            def notify(kind, x=0, y=0):
                pipe.send((0, number, (kind, x, y)))

            window = windows[number] = native_surface("wallpaper", size, notify)
            resolved = await window.open(settings)
            return resolved, window.name, window.workarea
        if action == "close":
            if memory := buffers.pop(number, None):
                memory.close()
            if window := windows.pop(number, None):
                await window.close()
            return
        window = windows[number]
        if action == "apply":
            return await window.apply(value)
        if action == "draw":
            name, width, height = value
            memory = buffers.get(number)
            if memory is None or memory.name != name:
                if memory is not None:
                    memory.close()
                memory = buffers[number] = SharedMemory(name=name, track=False)
            pixels = bytes(memory.buf[:width * height * 4])
            await window.draw(Frame(width, height, pixels, {}, []))
            return
        raise ValueError(action)

    try:
        while True:
            await incoming.wait()
            incoming.clear()
            while pipe.poll():
                request, number, action, value = pipe.recv()
                try:
                    result = await handle(number, action, value)
                except Exception as exc:
                    pipe.send((request, False, f"{type(exc).__name__}: {exc}"))
                else:
                    pipe.send((request, True, result))
    except (OSError, EOFError):
        pass  # the owner exited
    finally:
        loop.remove_reader(pipe.fileno())
        for number in tuple(windows):
            with suppress(Exception):
                await handle(number, "close", None)


class _Host:
    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.windows = {}
        self.replies = {}
        self.serial = itertools.count(1)
        context = multiprocessing.get_context("spawn")
        self.pipe, other = context.Pipe()
        self.process = context.Process(target=_run, args=(other,), daemon=True, name="Fuwamado wallpaper")
        try:
            self.process.start()
            self.loop.add_reader(self.pipe.fileno(), self._read)
        except BaseException:
            self.pipe.close()
            raise
        finally:
            other.close()

    def _read(self):
        try:
            request, key, value = self.pipe.recv()
        except (OSError, EOFError):
            self.disconnect()
            return
        if not request:
            if window := self.windows.get(key):
                if value[0] == "suspend":
                    window.suspended = bool(value[1])
                window.notify(*value)
        elif (reply := self.replies.get(request)) is not None and not reply.done():
            if key:
                reply.set_result(value)
            else:
                reply.set_exception(RuntimeError(value))

    def disconnect(self):
        if self.pipe.closed:
            return
        self.loop.remove_reader(self.pipe.fileno())
        self.pipe.close()
        for reply in self.replies.values():
            if not reply.done():
                reply.set_exception(RuntimeError("Wallpaper helper stopped"))
        for window in self.windows.values():
            window.notify("exit", 1, 0)

    async def call(self, number, action, value=None):
        request = next(self.serial)
        reply = self.replies[request] = self.loop.create_future()
        try:
            self.pipe.send((request, number, action, value))
            return await asyncio.wait_for(reply, timeout=20 if action == "open" else 5)
        finally:
            self.replies.pop(request, None)

    async def stop(self):
        self.disconnect()
        await asyncio.to_thread(self.process.join, 3)
        if self.process.is_alive():
            self.process.terminate()
            await asyncio.to_thread(self.process.join, 2)
        if self.process.is_alive():
            self.process.kill()
            await asyncio.to_thread(self.process.join)
        self.process.close()


_host: _Host | None = None


class _Wallpaper:
    name = "wallpaper"
    suspended = False
    memory: SharedMemory | None = None
    host: _Host | None = None

    def __init__(self, logical, notify):
        self.logical, self.notify = logical, notify

    async def open(self, settings):
        global _host
        if _host is None or _host.pipe.closed:
            _host = _Host()
        self.host = _host
        self.number = next(self.host.serial)
        self.host.windows[self.number] = self
        resolved, self.name, self.workarea = await self.host.call(self.number, "open", (self.logical, settings))
        return resolved

    async def mac_corner(self):
        return self.workarea[2:]

    async def apply(self, settings):
        return await self.host.call(self.number, "apply", settings)

    def _release(self):
        if self.memory is not None:
            self.memory.close()
            self.memory.unlink()
            self.memory = None

    async def draw(self, frame):
        # DesktopPet serializes draws and changes. Reuse the buffer after acknowledgement.
        size = len(frame.pixels)
        if self.memory is None or self.memory.size < size:
            self._release()
            self.memory = SharedMemory(create=True, size=size)
        self.memory.buf[:size] = frame.pixels
        await self.host.call(self.number, "draw", (self.memory.name, frame.width, frame.height))

    async def close(self):
        global _host
        if self.host is None:
            return
        host, self.host = self.host, None
        try:
            if not host.pipe.closed:
                await host.call(self.number, "close")
        finally:
            self._release()
            host.windows.pop(self.number, None)
            if not host.windows:
                if _host is host:
                    _host = None
                await host.stop()


class _MacWindow(FletWindow):
    async def _apply_mac(self, settings):
        # FletWindow.apply holds its presentation lock here. Let outstanding Flutter raster
        # work settle before replacing a drawable, then wait for the new size before the
        # next upload. Moving or changing opacity alone needs no pause.
        resizing = self._shown and settings.size(self._logical) != self._options.size(self._logical)
        if resizing:
            await self._settle(quiet=.05, limit=.25)
        result = await super()._apply_mac(settings)
        if resizing:
            await self._settle(quiet=.05, limit=.25)
        return result


class _LinuxWindow(FletWindow):
    async def close(self) -> None:
        # Each floating pet owns a stateless Linux client process. Destroying
        # Flutter's implicit GTK view can crash its raster thread on unmap.
        # Let the runner handle SIGTERM instead. The parent owns the player,
        # layout and IPC. Always leave their normal cleanup to FletWindow.
        child = self._process
        requested = False
        try:
            if child is not None and child.returncode is None:
                with suppress(OSError):
                    child.terminate()
                    requested = True
                    with suppress(TimeoutError):
                        await asyncio.wait_for(child.wait(), timeout=2)
        finally:
            await super().close()
        # Only a signal we requested is an expected exit. Report crashes.
        if requested and self.exit_code == -signal.SIGTERM:
            self.exit_code = 0

    def _set(self, page, opts, *, place=True):
        # window_manager 0.5.2 has no Linux shadow API. Sending shadow=False
        # aborts the remaining Flet update, including frameless and always_on_top.
        # Omit the property so the client never queries the missing method.
        page.window.shadow = None
        if not self._shown:
            # GTK must map the transparent window to acknowledge its first frame.
            page.window.visible = True
        super()._set(page, opts, place=place)
        if not opts.visible:
            # X11 drops the ABOVE hint on unmap. Release it in the client too
            # so showing a pinned window sends a fresh request to GTK.
            page.window.always_on_top = False


class _LinuxPet:
    """Keep the player and its last pose, with a GTK client only while shown.

    Unmapping a live Flutter view can strand its next frame on X11 or crash
    the raster thread on Wayland. A transparent window would still occupy
    a tile or intercept input. DesktopPet serializes apply, draw and close.
    """

    name = FletWindow.name

    def __init__(self, logical, notify):
        self.logical, self.notify = logical, notify
        self.client: _LinuxWindow | None = None
        self.last: Frame | None = None
        self.exit_code = None

    async def open(self, settings):
        return await self.apply(settings)

    async def apply(self, settings):
        if not settings.visible:
            await self._withdraw()
            return settings
        if self.client is not None:
            return await self.client.apply(settings)

        def forward(*event):
            # A retired window must never close its replacement.
            if self.client is client:
                self.notify(*event)

        client = _LinuxWindow(self.logical, forward)
        try:
            async with asyncio.timeout(30):
                resolved = await client.open(settings)
                if self.last is not None:
                    await client.draw(self.last)
                if client.exit_code is not None:
                    raise RuntimeError(f"Desktop client exited during startup ({client.exit_code})")
        except BaseException:
            await client.close()
            raise
        self.client = client
        self.exit_code = None
        return resolved

    async def draw(self, frame):
        if self.client is not None:
            await self.client.draw(frame)
        self.last = frame

    async def _withdraw(self):
        client, self.client = self.client, None
        if client is not None:
            await client.close()
            self.exit_code = client.exit_code

    async def close(self):
        self.last = None
        await self._withdraw()


def _surface(backend, logical, notify):
    if sys.platform == "linux" and backend in ("auto", "flet"):
        return _LinuxPet(logical, notify)
    if sys.platform == "darwin" and backend in ("auto", "flet"):
        return _MacWindow(logical, notify)
    return native_surface(backend, logical, notify)


def _packaged_surface(backend, logical, notify):
    if backend == "wallpaper":
        return _Wallpaper(logical, notify)
    return _surface(backend, logical, notify)


def use(*, packaged: bool) -> None:
    # The factory also runs on an existing pet when it switches layers.
    pet._surface = _packaged_surface if packaged else _surface
