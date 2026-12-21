"""Find the optional programs and libraries on this machine.

A path chosen in the settings wins; if it is gone, nothing else is taken in
its place, so a wrong choice shows instead of being papered over.
"""
from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Iterable
from pathlib import Path

from ..config import app_config
from .paths import BUNDLE_ROOT, PROJECT_ROOT, is_packaged

EXE = ".exe" if sys.platform == "win32" else ""
LIBRARY_SUFFIX = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")
TOOLS_DIR = PROJECT_ROOT / "tools"  # what the app downloads for the user
# Applications started from the Finder get a PATH without these.
EXTRA_PATHS = {
    "darwin": ("/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".dotnet"), "/usr/local/share/dotnet"),
    "win32": (r"C:\Program Files\7-Zip", r"C:\Program Files\WinRAR", r"C:\Program Files\dotnet"),
}.get(sys.platform, ("/usr/local/bin", str(Path.home() / ".dotnet"), "/usr/share/dotnet", "/usr/lib/dotnet"))
ARCHIVE_TOOLS = ("7zz", "7z", "7za", "bz", "unar", "UnRAR", "unrar", "bsdtar")


def which(name: str) -> Path | None:
    path = os.pathsep.join((os.environ.get("PATH", ""), *EXTRA_PATHS))
    found = shutil.which(name, path=path)
    return Path(found) if found else None


def _file(value: object) -> Path | None:
    text = str(value or "").strip().strip('"')
    path = Path(text).expanduser() if text else None
    return path.resolve() if path is not None and path.is_file() else None


def _find(key: str, explicit: object, names: Iterable[str], places: Iterable[Path] = (), env: str = "") -> Path | None:
    if chosen := explicit or app_config.get(key):
        path = Path(str(chosen)).expanduser()
        if path.is_dir() and path.suffix != ".app":
            return next((found for name in names for sub in ("", "bin") if (found := _file(path / sub / (name + EXE)))),
                        None)
        return path.resolve() if path.exists() else None
    if env and (found := _file(os.environ.get(env))):
        return found
    for place in places:
        if found := _file(place):
            return found
    return next((found for name in names if (found := which(name))), None)


def find_archive_extractor(explicit: object = None) -> Path | None:
    """7-Zip and its relatives, for 7Z and RAR; ZIP and TAR need none of them."""
    return _find("tool_archive", explicit, ARCHIVE_TOOLS)


def find_ffmpeg(explicit: object = None) -> Path | None:
    return _find("tool_ffmpeg", explicit, ("ffmpeg",))


def find_assetstudio_cli(explicit: object = None) -> Path | None:
    folder = TOOLS_DIR / "AssetStudioCLI"
    names = ("AssetStudioModCLI.dll", f"AssetStudioModCLI{EXE}")
    return _find("tool_assetstudio", explicit, ("AssetStudioModCLI",),
                 [path for name in names for path in sorted(folder.rglob(name))])


def find_dotnet() -> Path | None:
    places = [Path(root) / f"dotnet{EXE}" for root in (os.environ.get("DOTNET_ROOT"),) if root]
    places += [TOOLS_DIR / "dotnet" / f"dotnet{EXE}"]
    return next((found for place in places if (found := _file(place))), None) or which("dotnet")


def find_cubism_core(explicit: object = None) -> Path | None:
    """The Core library of the Live2D runtime flet-anim uses, unless another one is chosen."""
    if explicit or app_config.get("tool_cubism_core"):
        return _find("tool_cubism_core", explicit, ())
    from flet_anim.live2d import runtime

    name = {"win32": "Live2DCubismCore", "darwin": "libLive2DCubismCore"}.get(sys.platform, "libLive2DCubismCore")
    return _file(Path(runtime.runtime_home()) / (name + LIBRARY_SUFFIX))


def find_photoshop(explicit: object = None) -> Path | None:
    places: list[Path] = []
    if sys.platform == "darwin":
        places = sorted(Path("/Applications").glob("Adobe Photoshop*/Adobe Photoshop*.app"), reverse=True)
        places = [path for path in places if path.is_dir()]
        if not (explicit or app_config.get("tool_photoshop")):
            return places[0] if places else None
    elif sys.platform == "win32":
        root = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Adobe"
        places = sorted(root.glob("Adobe Photoshop*/Photoshop.exe"), reverse=True)
    return _find("tool_photoshop", explicit, ("Photoshop",) if sys.platform == "win32" else (), places)


def find_image_editor(explicit: object = None) -> Path | None:
    """What opens textures; None leaves the choice to the system."""
    return _find("tool_image_viewer", explicit, ())


def find_spine_editor(explicit: object = None) -> Path | None:
    """The official editor's command line; it makes real .spine projects."""
    places: list[Path] = []
    if sys.platform == "darwin":
        places = [Path("/Applications") / name / "Contents/MacOS/Spine" for name in ("Spine.app", "Spine/Spine.app")]
    elif sys.platform == "win32":
        for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            if root := os.environ.get(variable):
                places += [Path(root) / folder / "Spine.com" for folder in ("Spine", "Spine 3.8.75", "Spine pro 3.8.75")]
    names = ("Spine.com", "Spine") if sys.platform == "win32" else ("Spine",)
    found = _find("tool_spine_editor", explicit, names, places)
    if found is not None and found.suffix == ".app":
        return _file(found / "Contents/MacOS/Spine")
    return found


def spine_converter_library() -> Path | None:
    """The skeleton converter compiled by ``pixi run native``."""
    name = f"lpk_spine_converter{LIBRARY_SUFFIX}"
    folder = BUNDLE_ROOT / "native" / "converter" if is_packaged() else BUNDLE_ROOT / ".native" / "converter"
    return _file(folder / name)
