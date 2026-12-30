"""macOS menu extra and a registered hot key, without input recording or screen capture."""
from __future__ import annotations

import ctypes as c
import os
import time

_FRAMEWORKS = "/System/Library/Frameworks"


class _Key(c.Structure):
    _fields_ = [("signature", c.c_uint32), ("id", c.c_uint32)]


class _Shortcut:
    """Register only Control-Option-H. A collision must leave the existing binding intact."""
    def __init__(self, emit):
        self.lib = lib = c.CDLL(f"{_FRAMEWORKS}/Carbon.framework/Carbon")
        self.handler, self.key = c.c_void_p(), c.c_void_p()
        callback = c.CFUNCTYPE(c.c_int32, c.c_void_p, c.c_void_p, c.c_void_p)
        lib.GetApplicationEventTarget.restype = c.c_void_p
        target = c.c_void_p(lib.GetApplicationEventTarget())
        self.last = 0.

        @callback
        def pressed(_handler, _event, _data):
            now = time.monotonic()
            if now - self.last > .35:
                emit("visibility")
            self.last = now
            return 0

        self.callback = pressed
        # EventTypeSpec{kEventClassKeyboard, kEventHotKeyPressed}.
        event = (c.c_uint32 * 2)(int.from_bytes(b"keyb", "big"), 5)
        if lib.InstallEventHandler(target, pressed, 1, event, None, c.byref(self.handler)):
            return
        code = _Key(int.from_bytes(b"Fuwa", "big"), 1)
        # Carbon takes the key id structure by value, including on Apple Silicon.
        lib.RegisterEventHotKey.argtypes = [c.c_uint32, c.c_uint32, _Key, c.c_void_p, c.c_uint32, c.c_void_p]
        if lib.RegisterEventHotKey(0x04, (1 << 12) | (1 << 11), code, target, 0, c.byref(self.key)):
            self.close()

    def close(self):
        if self.key.value:
            self.lib.UnregisterEventHotKey(self.key)
            self.key.value = None
        if self.handler.value:
            self.lib.RemoveEventHandler(self.handler)
            self.handler.value = None


class Native:
    def __init__(self, options, emit, icon, owner):
        import AppKit as kit
        import objc

        self.kit, self.pool = kit, objc.autorelease_pool
        self.owner = owner
        self.app = kit.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(kit.NSApplicationActivationPolicyAccessory)
        self.app.finishLaunching()
        self.item = self.shortcut = None
        self.tray = self.hotkey = False
        if options.tray and kit.NSScreen.screens():
            class FuwamadoActions(kit.NSObject):
                def perform_(self, sender):
                    emit(str(sender.representedObject()))

            self.target = FuwamadoActions.alloc().init()
            self.bar = kit.NSStatusBar.systemStatusBar()
            self.item = self.bar.statusItemWithLength_(kit.NSVariableStatusItemLength)
            image = kit.NSImage.alloc().initWithContentsOfFile_(str(icon))
            if image:
                image.setSize_((19., 19.))
                self.item.button().setImage_(image)
            else:
                self.item.button().setTitle_("Fuwamado")
            self.item.button().setToolTip_("Fuwamado")
            self.tray = bool(self.item.isVisible())
        if options.hotkey:
            try:
                self.shortcut = _Shortcut(emit)
                self.hotkey = bool(self.shortcut.key.value)
            except (OSError, AttributeError):
                pass

    def update(self, rows):
        if self.item is None:
            return
        with self.pool():
            menu = self.kit.NSMenu.alloc().init()
            menu.setAutoenablesItems_(False)
            for action, title in rows:
                if not action:
                    menu.addItem_(self.kit.NSMenuItem.separatorItem())
                    continue
                item = self.kit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "perform:", "")
                item.setTarget_(self.target)
                item.setRepresentedObject_(action)
                item.setEnabled_(True)
                menu.addItem_(item)
            self.item.setMenu_(menu)

    def pump(self):
        with self.pool():
            for _ in range(48):
                event = self.app.nextEventMatchingMask_untilDate_inMode_dequeue_(
                    self.kit.NSEventMaskAny, self.kit.NSDate.distantPast(), self.kit.NSDefaultRunLoopMode, True)
                if event is None:
                    break
                self.app.sendEvent_(event)
            self.app.updateWindows()
            if self.item is not None:
                self.tray = bool(self.item.isVisible())

    def fullscreen(self):
        from flet_anim.pet._macos import _api

        with self.pool():
            front = self.kit.NSWorkspace.sharedWorkspace().frontmostApplication()
            if not front or front.processIdentifier() in (os.getpid(), self.owner):
                return False
            pid = front.processIdentifier()
            api = _api()
            areas = api.screens()
            return any(w.layer == 0 and w.alpha > .9 and
                       any(w.x <= x + 1 and w.y <= y + 1 and w.x + w.width >= r - 1 and w.y + w.height >= b - 1
                           for x, y, r, b in areas)
                       for w in api.windows(pid, onscreen_only=True))

    @staticmethod
    def battery():
        io = c.CDLL(f"{_FRAMEWORKS}/IOKit.framework/IOKit")
        cf = c.CDLL(f"{_FRAMEWORKS}/CoreFoundation.framework/CoreFoundation")
        io.IOPSCopyPowerSourcesInfo.restype = c.c_void_p
        io.IOPSGetProvidingPowerSourceType.restype = c.c_void_p
        info = c.c_void_p(io.IOPSCopyPowerSourcesInfo())
        if not info.value:
            return None
        try:
            value = c.c_void_p(io.IOPSGetProvidingPowerSourceType(info))
            buf = c.create_string_buffer(64)
            if value.value and cf.CFStringGetCString(value, buf, len(buf), 0x08000100):
                return buf.value == b"Battery Power"
        finally:
            cf.CFRelease(info)
        return None

    def close(self):
        if self.shortcut:
            self.shortcut.close()
        if self.item is not None:
            self.bar.removeStatusItem_(self.item)
