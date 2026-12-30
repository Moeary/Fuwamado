"""Win32 notification icon. Re-add it after Explorer restarts."""
from __future__ import annotations

import ctypes as c
import errno
import os
import site
import tempfile
from pathlib import Path


def lock_instance(stream):
    """Hold the first byte until close, including when the lock file is empty."""
    import msvcrt

    # msvcrt.locking can lose the Win32 error on contention (errno 0).
    # Keep the actual error to distinguish another owner from an I/O failure.
    lock = c.WinDLL("kernel32", use_last_error=True).LockFile
    lock.argtypes = (c.c_void_p, c.c_uint32, c.c_uint32, c.c_uint32, c.c_uint32)
    lock.restype = c.c_int
    if not lock(msvcrt.get_osfhandle(stream.fileno()), 0, 0, 1, 0):
        code = c.get_last_error()
        if code == 33:  # ERROR_LOCK_VIOLATION
            raise BlockingIOError(errno.EAGAIN, "The library already has a background manager")
        raise c.WinError(code)


class _Power(c.Structure):
    _fields_ = [("ac", c.c_ubyte), ("flags", c.c_ubyte), ("percent", c.c_ubyte), ("saver", c.c_ubyte),
                ("seconds", c.c_uint32), ("full", c.c_uint32)]


class Native:
    def __init__(self, options, emit, icon, owner):
        # Embedded multiprocessing children do not always process pywin32.pth.
        if os.environ.get("FLET_PLATFORM"):
            for folder in os.environ.get("PYTHONPATH", "").split(os.pathsep):
                if folder.endswith("site-packages"):
                    site.addsitedir(folder)
        import win32api
        import win32con
        import win32gui

        self.api, self.con, self.gui = win32api, win32con, win32gui
        self.owner, self.emit = owner, emit
        self.rows = ()
        self.hotkey = self.tray = False
        self.icon = self.window = None
        if not options.tray and not options.hotkey:
            return
        self.message = win32con.WM_USER + 42
        self.restart = win32gui.RegisterWindowMessage("TaskbarCreated")
        cls = win32gui.WNDCLASS()
        cls.hInstance = win32api.GetModuleHandle(None)
        cls.lpszClassName = "FuwamadoDesktopControls"
        cls.lpfnWndProc = self._message
        atom = win32gui.RegisterClass(cls)
        self.window = win32gui.CreateWindow(atom, "Fuwamado", 0, 0, 0, 0, 0, 0, 0, cls.hInstance, None)
        # A null HWND can still register a thread hotkey and a tray icon.
        # Neither would deliver events to our window procedure.
        if not self.window:
            return
        if options.tray:
            from PIL import Image

            with tempfile.TemporaryDirectory() as tmp, Image.open(icon) as bitmap:
                path = Path(tmp) / "Fuwamado.ico"
                bitmap.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48)])
                self.icon = win32gui.LoadImage(0, str(path), win32con.IMAGE_ICON, 0, 0,
                                               win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE)
            if self.icon:
                self._add()
        if options.hotkey:
            self.hotkey = bool(c.windll.user32.RegisterHotKey(c.c_void_p(self.window), 1,
                                                               win32con.MOD_CONTROL | win32con.MOD_ALT | 0x4000, ord("H")))

    def _add(self):
        gui = self.gui
        try:
            gui.Shell_NotifyIcon(gui.NIM_ADD, (self.window, 1, gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP,
                                              self.message, self.icon, "Fuwamado"))
            self.tray = True
        except gui.error:
            self.tray = False

    def _menu(self):
        gui, con = self.gui, self.con
        menu = gui.CreatePopupMenu()
        try:
            for i, (action, title) in enumerate(self.rows, 1):
                gui.AppendMenu(menu, con.MF_STRING if action else con.MF_SEPARATOR, i, title.replace("&", "&&"))
            x, y = gui.GetCursorPos()
            gui.SetForegroundWindow(self.window)
            chosen = gui.TrackPopupMenu(menu, con.TPM_RETURNCMD | con.TPM_RIGHTBUTTON, x, y, 0, self.window, None)
            gui.PostMessage(self.window, con.WM_NULL, 0, 0)
            if chosen:
                self.emit(self.rows[chosen - 1][0])
        finally:
            gui.DestroyMenu(menu)

    def _message(self, hwnd, msg, wparam, lparam):
        if msg == self.restart and self.icon:
            self._add()
        elif msg == self.message:
            if lparam == self.con.WM_LBUTTONUP:
                self.emit("show")
            elif lparam == self.con.WM_RBUTTONUP:
                self._menu()
        elif msg == self.con.WM_HOTKEY and wparam == 1:
            self.emit("visibility")
        else:
            return self.gui.DefWindowProc(hwnd, msg, wparam, lparam)
        return 0

    def update(self, rows):
        self.rows = rows

    def pump(self):
        self.gui.PumpWaitingMessages()

    def fullscreen(self):
        import win32process

        hwnd = self.gui.GetForegroundWindow()
        if not hwnd or hwnd == self.gui.GetDesktopWindow():
            return False
        try:
            if self.gui.GetClassName(hwnd) in ("Progman", "WorkerW", "Shell_TrayWnd"):
                return False
            if win32process.GetWindowThreadProcessId(hwnd)[1] == self.owner:
                return False
            monitor = self.api.MonitorFromWindow(hwnd, self.con.MONITOR_DEFAULTTONEAREST)
            x, y, r, b = self.api.GetMonitorInfo(monitor)["Monitor"]
            left, top, right, bottom = self.gui.GetWindowRect(hwnd)
            return left <= x and top <= y and right >= r and bottom >= b
        except self.gui.error:
            return False  # window was closed during the query

    @staticmethod
    def battery():
        power = _Power()
        if c.windll.kernel32.GetSystemPowerStatus(c.byref(power)) and power.ac != 255:
            return power.ac == 0 and power.flags != 128
        return None

    def close(self):
        if self.hotkey:
            c.windll.user32.UnregisterHotKey(c.c_void_p(self.window), 1)
        if self.tray:
            self.gui.Shell_NotifyIcon(self.gui.NIM_DELETE, (self.window, 1))
        if self.icon:
            self.gui.DestroyIcon(self.icon)
        if self.window:
            self.gui.DestroyWindow(self.window)
