"""The stage's keyboard shortcuts as text such as ``Mod+Shift+Z``; "Mod" is Command on a Mac, Ctrl elsewhere."""
from __future__ import annotations

import sys
from collections.abc import Mapping

DEFAULTS: dict[str, str] = {
    "undo": "Mod+Z",
    "redo": "Mod+Shift+Z",
    "save": "Mod+S",
    "play": "Space",
    "add_key": "K",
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
    "next_model": "Arrow Right",
    "previous_model": "Arrow Left",
    "immersive": "F",
}
PREVIEW = ("next_model", "previous_model", "immersive")  # only while looking at a model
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
