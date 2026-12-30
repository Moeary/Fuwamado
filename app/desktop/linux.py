"""GTK 3 tray with host detection. X11 features stay off in a native Wayland session."""
from __future__ import annotations

import ctypes as c
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

Ptr, Int, Atom, Text = c.c_void_p, c.c_int, c.c_ulong, c.c_char_p


def _fn(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.argtypes, fn.restype = args, result
    return fn


def wayland_window():
    backend = os.environ.get("GDK_BACKEND", "").split(",")[0].strip()
    if backend in ("x11", "wayland"):
        return backend == "wayland"
    return bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland")


def _manager(node, owner):
    """The installed app owns its window. In development Flet runs a separate client."""
    pid = node.get("pid")
    if type(pid) is not int or pid <= 0 or type(node.get("id")) is not int:
        return False
    if pid == owner:
        return True
    if node.get("name") == "Fuwamado":
        try:
            return f"PPid:\t{owner}" in Path(f"/proc/{pid}/status").read_text().splitlines()
        except OSError:
            pass
    return False


@dataclass(frozen=True)
class SwayWindow:
    """Sway ignores iconify. Move only our manager, never the focused window or a pet."""

    pid: int
    container: int
    tiled: bool

    @classmethod
    def find(cls):
        if not os.environ.get("SWAYSOCK"):
            return None
        try:
            tree = subprocess.run(["swaymsg", "-rt", "get_tree"], capture_output=True, check=True, timeout=1)
            pending = [json.loads(tree.stdout)]
            while pending:
                node = pending.pop()
                if not isinstance(node, dict):
                    continue
                if _manager(node, os.getpid()):
                    return cls(node["pid"], node["id"], node.get("type") != "floating_con")
                for key in ("nodes", "floating_nodes"):
                    if isinstance(node.get(key), list):
                        pending.extend(node[key])
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return None

    def move(self, *, hide):
        action = "move scratchpad" if hide else (
            "move container to workspace current" + (", floating disable" if self.tiled else "") + ", focus")
        try:
            subprocess.run(["swaymsg", "-q", f"[pid={self.pid} con_id={self.container}] {action}"],
                           capture_output=True, timeout=1, check=True)
            return True
        except (OSError, subprocess.SubprocessError):
            return False


def on_battery(root=Path("/sys/class/power_supply")):
    """Ignore peripheral batteries, e.g. a discharging wireless mouse on a desktop."""
    try:
        for folder in root.iterdir():
            try:
                if (folder / "type").read_text().strip() != "Battery":
                    continue
                if (folder / "scope").is_file() and (folder / "scope").read_text().strip() == "Device":
                    continue
                if (folder / "status").read_text().strip() == "Discharging":
                    return True
            except OSError:
                continue
        return False
    except OSError:
        return None


class _X11:
    def __init__(self, hotkey, emit, owner):
        lib = c.CDLL("libX11.so.6")
        self.display = d = _fn(lib, "XOpenDisplay", Ptr, Text)(None)
        if not d:
            raise OSError("No X11 display")
        self.owner, self.emit = owner, emit
        self.last_press = 0.
        self.root = _fn(lib, "XDefaultRootWindow", Atom, Ptr)(d)
        self.shutdown = _fn(lib, "XCloseDisplay", Int, Ptr)
        self.error = False
        # X properties can disappear between focus changes. Catch BadWindow and BadAccess
        # in this isolated process instead of letting Xlib abort the menu.
        @c.CFUNCTYPE(Int, Ptr, Ptr)
        def problem(_d, _e):
            self.error = True
            return 0
        self.handler = problem
        self.set_handler = _fn(lib, "XSetErrorHandler", Ptr, Ptr)
        self.previous = self.set_handler(self.handler)
        self.get_property = _fn(lib, "XGetWindowProperty", Int, Ptr, Atom, Atom, c.c_long, c.c_long, Int, Atom,
                                Ptr, Ptr, Ptr, Ptr, Ptr)
        self.free = _fn(lib, "XFree", Int, Ptr)
        intern = _fn(lib, "XInternAtom", Atom, Ptr, Text, Int)
        self.active, self.pid, self.state, self.full = (
            intern(d, name, 0) for name in (b"_NET_ACTIVE_WINDOW", b"_NET_WM_PID", b"_NET_WM_STATE", b"_NET_WM_STATE_FULLSCREEN"))
        self.hotkey = False
        if hotkey:
            self.pending = _fn(lib, "XPending", Int, Ptr)
            self.next = _fn(lib, "XNextEvent", Int, Ptr, Ptr)
            code = _fn(lib, "XKeysymToKeycode", c.c_ubyte, Ptr, Atom)(d, ord("h"))
            if not code:
                return
            grab = _fn(lib, "XGrabKey", Int, Ptr, Int, c.c_uint, Atom, Int, Int, Int)
            self.error = False
            for lock in (0, 2, 16, 18):  # Caps Lock and Num Lock
                grab(d, code, 4 | 8 | lock, self.root, 0, 1, 1)
            _fn(lib, "XSync", Int, Ptr, Int)(d, 0)
            self.hotkey = not self.error
            if not self.hotkey:
                _fn(lib, "XUngrabKey", Int, Ptr, Int, c.c_uint, Atom)(d, code, 1 << 15, self.root)

    def values(self, window, prop):
        actual, fmt, count, rest, ptr = Atom(), Int(), Atom(), Atom(), Ptr()
        try:
            result = self.get_property(self.display, window, prop, 0, 128, 0, 0,
                                       c.byref(actual), c.byref(fmt), c.byref(count), c.byref(rest), c.byref(ptr))
            if result or not ptr or fmt.value != 32:
                return ()
            return tuple(c.cast(ptr, c.POINTER(Atom))[:count.value])
        finally:
            if ptr:
                self.free(ptr)

    def fullscreen(self):
        active = self.values(self.root, self.active)
        if not active:
            return None
        win = active[0]
        return bool(win and self.owner not in self.values(win, self.pid) and self.full in self.values(win, self.state))

    def pump(self):
        event = (c.c_long * 24)()
        while self.hotkey and self.pending(self.display):
            self.next(self.display, event)
            if c.cast(event, c.POINTER(Int))[0] == 2:  # KeyPress
                now = time.monotonic()
                if now - self.last_press > .35:
                    self.emit("visibility")
                self.last_press = now

    def close(self):
        self.set_handler(self.previous)
        self.shutdown(self.display)


class _Menu:
    def __init__(self, icon, emit, x11):
        self.gtk = g = c.CDLL("libgtk-3.so.0")
        if not _fn(g, "gtk_init_check", Int, Ptr, Ptr)(None, None):
            raise OSError("GTK could not connect to the desktop")
        self.callbacks = []
        self.emit = emit
        self.menu = self.indicator = self.status_icon = None
        obj = c.CDLL("libgobject-2.0.so.0")
        self.signal = _fn(obj, "g_signal_connect_data", Atom, Ptr, Text, Ptr, Ptr, Ptr, Int)
        self.sink = _fn(obj, "g_object_ref_sink", Ptr, Ptr)
        self.unref = _fn(obj, "g_object_unref", None, Ptr)
        self.get = _fn(obj, "g_object_get", None, Ptr, Text, Ptr, Ptr)
        self.iterate = _fn(g, "gtk_main_iteration_do", Int, Int)
        self.pending = _fn(g, "gtk_events_pending", Int)
        self.destroy = _fn(g, "gtk_widget_destroy", None, Ptr)
        self.indicator_active = False
        # AppIndicator itself falls back to XEmbed when no watcher is present.
        # Prefer our own GTK icon on X11 so its host can be checked on every pump.
        if x11:
            self.status_icon = _fn(g, "gtk_status_icon_new_from_file", Ptr, Text)(os.fsencode(icon))
            _fn(g, "gtk_status_icon_set_tooltip_text", None, Ptr, Text)(self.status_icon, b"Fuwamado")
            self.embedded_now = _fn(g, "gtk_status_icon_is_embedded", Int, Ptr)
            self.set_visible = _fn(g, "gtk_status_icon_set_visible", None, Ptr, Int)
            self.show = _fn(g, "gtk_menu_popup", None, Ptr, Ptr, Ptr, Ptr, Ptr, c.c_uint, c.c_uint)
            self.activate = c.CFUNCTYPE(None, Ptr, Ptr)(lambda *_: emit("show"))
            self.popup = c.CFUNCTYPE(None, Ptr, c.c_uint, c.c_uint, Ptr)(
                lambda _, button, stamp, _data: self.show(self.menu, None, None, None, None, button, stamp))
            self.signal(self.status_icon, b"activate", self.activate, None, None, 0)
            self.signal(self.status_icon, b"popup-menu", self.popup, None, None, 0)
            self.set_visible(self.status_icon, 1)
        for name in ("libayatana-appindicator3.so.1", "libappindicator3.so.1"):
            try:
                lib = c.CDLL(name)
            except OSError:
                continue
            self.indicator = _fn(lib, "app_indicator_new", Ptr, Text, Text, Int)(b"fuwamado", os.fsencode(icon), 0)
            self.set_menu = _fn(lib, "app_indicator_set_menu", None, Ptr, Ptr)
            self.set_status = _fn(lib, "app_indicator_set_status", None, Ptr, Int)
            break

    def update(self, rows):
        g = self.gtk
        new = self.sink(_fn(g, "gtk_menu_new", Ptr)())
        add = _fn(g, "gtk_menu_shell_append", None, Ptr, Ptr)
        label = _fn(g, "gtk_menu_item_new_with_label", Ptr, Text)
        separator = _fn(g, "gtk_separator_menu_item_new", Ptr)
        callbacks = []
        for action, title in rows:
            item = label(title.encode()) if action else separator()
            if action:
                callback = c.CFUNCTYPE(None, Ptr, Ptr)(lambda *_args, key=action: self.emit(key))
                self.signal(item, b"activate", callback, None, None, 0)
                callbacks.append(callback)
            add(new, item)
        _fn(g, "gtk_widget_show_all", None, Ptr)(new)
        previous, self.menu = self.menu, new
        if self.indicator:
            self.set_menu(self.indicator, new)
        if previous:
            self.destroy(previous)
            self.unref(previous)
        self.callbacks = callbacks

    def pump(self):
        for _ in range(32):
            if not self.pending():
                break
            self.iterate(0)
        embedded = bool(self.status_icon and self.embedded_now(self.status_icon))
        if not self.indicator:
            return embedded
        active = not embedded
        if active != self.indicator_active:
            self.set_status(self.indicator, int(active))
            self.indicator_active = active
        if embedded:
            return True
        connected = Int()
        self.get(self.indicator, b"connected", c.byref(connected), None)
        return bool(connected.value)

    def close(self):
        if self.indicator:
            self.set_status(self.indicator, 0)
            self.unref(self.indicator)
        if self.status_icon:
            self.set_visible(self.status_icon, 0)
            self.unref(self.status_icon)
        if self.menu:
            self.destroy(self.menu)
            self.unref(self.menu)


class Native:
    def __init__(self, options, emit, icon, owner):
        self.tray = self.hotkey = False
        self.menu = self.display = None
        x11 = bool(os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")
                   and os.environ.get("XDG_SESSION_TYPE") != "wayland")
        if options.tray:
            try:
                self.menu = _Menu(icon, emit, x11)
            except (AttributeError, OSError):
                pass
        if x11 and (options.fullscreen or options.hotkey):
            try:
                self.display = _X11(options.hotkey, emit, owner)
                self.hotkey = self.display.hotkey
            except (AttributeError, OSError):
                pass

    def pump(self):
        if self.menu:
            self.tray = self.menu.pump()
        if self.display:
            self.display.pump()

    def update(self, rows):
        if self.menu:
            self.menu.update(rows)

    def fullscreen(self):
        return self.display.fullscreen() if self.display else None

    battery = staticmethod(on_battery)

    def close(self):
        if self.display:
            self.display.close()
        if self.menu:
            self.menu.close()
