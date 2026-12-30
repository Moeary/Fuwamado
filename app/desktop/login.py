"""Opt-in login items for this user. Never infer login consent from a restored config.json."""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path

from ..paths import ROOT, is_packaged, windows_portable

LABEL = "io.github.moeary.Fuwamado"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
FLAG = "--fuwamado-login"


def command() -> list[str]:
    if windows_portable():
        return [str(ROOT.parent / "Fuwamado.exe"), FLAG]
    if is_packaged():
        # Flet's native runner treats the first argument as a page URL. launchd
        # can set the environment directly. The XDG entry can use env. The
        # Windows Run key starts the normal app and leaves its manager visible.
        if sys.platform == "linux":
            return ["/usr/bin/env", "FUWAMADO_LOGIN=1", sys.executable]
        return [sys.executable]
    return [sys.executable, str(ROOT / "main.py"), FLAG]


def launched() -> bool:
    # The embedded interpreter may receive no process arguments.
    if FLAG in sys.argv or os.environ.get("FUWAMADO_LOGIN") == "1":
        return True
    return False


def _quoted(value: str) -> str:
    """Escape both the Desktop Entry string and the Exec argument. No shell is involved."""
    if any(ord(c) < 32 for c in value):
        raise ValueError("Invalid startup path")
    escaped = "".join(("\\" if c in '"\x60$\\' else "") + c for c in value)
    return '"' + escaped.replace("\\", "\\\\").replace("%", "%%") + '"'


def _entry() -> tuple[Path, bytes]:
    args = command()
    if sys.platform == "darwin":
        path = Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")
        data = plistlib.dumps(dict(Label=LABEL, ProgramArguments=args, RunAtLoad=True, LimitLoadToSessionType="Aqua",
                                   EnvironmentVariables={"FUWAMADO_LOGIN": "1"}))
        return path, data
    if sys.platform != "linux":
        raise OSError("Login items are unavailable on this system")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not config.is_absolute():
        config = Path.home() / ".config"
    path = config / "autostart" / (LABEL + ".desktop")
    line = " ".join(_quoted(arg) for arg in args)
    return path, ("[Desktop Entry]\nType=Application\nName=Fuwamado\nTerminal=false\nExec=" + line + "\n").encode()


def _registry(change: bool | None) -> bool:
    import winreg

    value = subprocess.list2cmdline(command())
    if len(value) > 260:
        raise OSError("The Windows startup command exceeds 260 characters")
    access = winreg.KEY_QUERY_VALUE | (winreg.KEY_SET_VALUE if change is not None else 0)
    try:
        opened = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, access)
    except FileNotFoundError:
        if not change:
            return False
        opened = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, access)
    with opened as key:
        try:
            existing, kind = winreg.QueryValueEx(key, LABEL)
        except FileNotFoundError:
            if change:
                winreg.SetValueEx(key, LABEL, 0, winreg.REG_SZ, value)
            return bool(change)
        if kind != winreg.REG_SZ or existing != value:
            raise FileExistsError("A different login item already uses this name")
        if change is False:
            winreg.DeleteValue(key, LABEL)
            return False
        return True


def configure(change: bool | None = None) -> bool:
    """Read by default. Only the switch in desktop settings can request a write."""
    if sys.platform == "win32":
        return _registry(change)
    path, data = _entry()
    if path.is_symlink():
        raise FileExistsError("Login item is a symbolic link")
    if path.exists():
        if not path.is_file() or path.read_bytes() != data:
            raise FileExistsError("A different login item already uses this name")
        if change is False:
            path.unlink()
            return False
        return True
    if not change:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    # No overwrite, even if another process created the target after the initial check.
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        part = Path(folder) / path.name
        part.write_bytes(data)
        part.chmod(0o600)
        os.link(part, path)
    return True
