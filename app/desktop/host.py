"""One optional main-thread event pump for the native menu, shortcut and power signals."""
from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Options:
    tray: bool = False
    hotkey: bool = False
    fullscreen: bool = False
    battery: bool = False

    @property
    def enabled(self):
        return self.tray or self.hotkey or self.fullscreen or self.battery


@dataclass(frozen=True)
class Status:
    tray: bool = False
    hotkey: bool = False
    fullscreen: bool | None = None
    battery: bool | None = None


def _platform():
    if sys.platform == "darwin":
        from .macos import Native
    elif sys.platform == "win32":
        from .windows import Native
    elif sys.platform == "linux":
        from .linux import Native
    else:
        raise OSError("No native desktop integration")
    return Native


def _read(probe):
    try:
        return probe()
    except (OSError, RuntimeError, ValueError, AttributeError):
        return None


def _run(pipe, options, menu, owner):
    """The child holds no models, preferences, credentials or loopback ports."""
    service = None
    try:
        icon = Path(__file__).resolve().parents[1] / "icon.png"
        service = _platform()(options, lambda name: pipe.send(("action", name)), icon, owner)
        service.update(menu)
        last = None
        power = screen = None
        sample_at = 0.
        while True:
            service.pump()
            now = time.monotonic()
            if now >= sample_at:
                sample_at = now + 2.
                screen = _read(service.fullscreen) if options.fullscreen else None
                power = _read(service.battery) if options.battery else None
            current = Status(service.tray, service.hotkey, screen, power)
            if last != current:
                pipe.send(("status", current))
                last = current
            if pipe.poll(.06 if options.tray or options.hotkey else 1.):
                message = pipe.recv()
                if message is None:
                    return
                service.update(message)
    except (BrokenPipeError, EOFError):
        pass
    except Exception as exc:
        try:
            pipe.send(("error", str(exc)))
        except OSError:
            pass
    finally:
        if service is not None:
            service.close()
        pipe.close()


class Host:
    def __init__(self, options, menu):
        from multiprocessing import get_context

        context = get_context("spawn")
        self.pipe, child = context.Pipe()
        self.process = context.Process(target=_run, args=(child, options, menu, os.getpid()),
                                       name="Fuwamado controls", daemon=True)
        try:
            self.process.start()
        except BaseException:
            self.pipe.close()
            raise
        finally:
            child.close()

    def messages(self):
        while self.pipe.poll():
            yield self.pipe.recv()
        if not self.process.is_alive():
            raise OSError("Desktop controls stopped")

    def update(self, menu):
        self.pipe.send(menu)

    def close(self):
        # Closing the pipe also releases the helper if the parent quits unexpectedly.
        self.pipe.close()
        self.process.join(2)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(2)
        if self.process.is_alive():
            self.process.kill()
            self.process.join()
        self.process.close()
