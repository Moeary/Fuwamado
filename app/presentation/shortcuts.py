"""The stage's keyboard shortcuts as text such as ``Mod+Shift+Z``; "Mod" is Command on a Mac, Ctrl elsewhere."""
from __future__ import annotations

import sys
from collections.abc import Mapping

DEFAULTS: dict[str, str] = {
    "commands": "Mod+Shift+P",
    "undo": "Mod+Z",
    "redo": "Mod+Shift+Z",
    "save": "Mod+S",
    "play": "Space",
    "previous_frame": ",",
    "next_frame": ".",
    "previous_key": "[",
    "next_key": "]",
    "jump_time": "Mod+J",
    "camera": "C",
    "camera_key": "Shift+C",
    "record": "R",
    "pose_library": "P",
    "guides": "G",
    "onion": "Shift+O",
    "pin_reference": "Shift+G",
    "show_reference": "Alt+G",
    "mark_in": "I",
    "mark_out": "O",
    "clear_range": "Alt+X",
    "edit_range": "Alt+R",
    "next_action": "Shift+Arrow Right",
    "previous_action": "Shift+Arrow Left",
    "add_key": "K",
    "key_overview": "D",
    "event_list": "E",
    "previous_event": "Alt+[",
    "next_event": "Alt+]",
    "motion_settings": "Mod+T",
    "import_motion": "Mod+I",
    "copy_keys": "Mod+C",
    "cut_keys": "Mod+X",
    "paste_keys": "Mod+V",
    "nudge_left": "Alt+Arrow Left",
    "nudge_right": "Alt+Arrow Right",
    "snap": "S",
    "key_manual": "Mod+K",
    "delete_key": "Delete",
    "new_animation": "Mod+N",
    "copy_animation": "Mod+D",
    "export_animation": "Mod+E",
    "hide": "H",
    "isolate": "Shift+H",
    "show_all": "Alt+H",
    "tool_move": "M",
    "tool_pick": "V",
    "tool_box": "B",
    "clear_selection": "Escape",
    "undo_selection": "Mod+Alt+Z",
    "redo_selection": "Mod+Alt+Shift+Z",
    "save_selection": "Mod+Alt+S",
    "shared": "U",
    "key_slot": "Shift+K",
    "clear_slot_key": "Mod+Delete",
    "raise_slot": "Alt+Arrow Up",
    "lower_slot": "Alt+Arrow Down",
    "export_selection": "Mod+Shift+E",
    "tab_1": "1",
    "tab_2": "2",
    "tab_3": "3",
    "zoom_in": "Mod+=",
    "zoom_out": "Mod+-",
    "zoom_fit": "Mod+0",
    "zoom_focus": "Shift+F",
    "next_model": "Arrow Right",
    "previous_model": "Arrow Left",
    "immersive": "F",
}
PREVIEW = ("next_model", "previous_model", "immersive", "next_action", "previous_action")  # only while looking at a model
MODIFIERS = ("Mod", "Alt", "Shift")
_NAMES = {" ": "Space", "Backspace": "Delete", "Numpad Enter": "Enter"}  # a Mac's Delete key is Backspace


def spell(key: str, *, shift: bool = False, ctrl: bool = False, alt: bool = False, meta: bool = False,
          platform: str = sys.platform) -> str:
    """The text of a pressed key."""
    mod = meta if platform == "darwin" else ctrl
    name = _NAMES.get(key, key.upper() if len(key) == 1 else key)
    return "+".join([m for m, on in zip(MODIFIERS, (mod, alt, shift), strict=True) if on] + [name])


def table(custom: Mapping[str, str]) -> dict[str, str]:
    """Every action's shortcut; an empty one is off."""
    return {action: str(custom.get(action, default)) for action, default in DEFAULTS.items()}


def changed(custom: Mapping[str, str], action: str, keys: str) -> dict[str, str]:
    """``custom`` with one action's shortcut set, without what equals the default."""
    return {a: k for a, k in {**custom, action: keys}.items() if a in DEFAULTS and k != DEFAULTS[a]}


def find(pressed: str, custom: Mapping[str, str]) -> str:
    """The action of a shortcut, or empty."""
    return next((action for action, keys in table(custom).items() if keys and keys == pressed), "")


def conflicts(custom: Mapping[str, str]) -> set[str]:
    """The actions that share their shortcut with another one."""
    keys = [k for k in table(custom).values() if k]
    return {action for action, k in table(custom).items() if k and keys.count(k) > 1}


def pretty(shortcut: str, platform: str = sys.platform) -> str:
    """``Mod+Shift+Z`` → ``⇧⌘Z`` on a Mac, ``Ctrl+Shift+Z`` elsewhere."""
    if platform != "darwin":
        return shortcut.replace("Mod", "Ctrl").replace("Arrow ", "")
    *held, key = shortcut.split("+")
    signs = {"Alt": "⌥", "Shift": "⇧", "Mod": "⌘"}
    key = {"Arrow Up": "↑", "Arrow Down": "↓", "Arrow Left": "←", "Arrow Right": "→", "Delete": "⌫", "Escape": "esc"}.get(key, key)
    return "".join(sign for name, sign in signs.items() if name in held) + key
