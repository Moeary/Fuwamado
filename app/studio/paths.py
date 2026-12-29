"""Folders and executables for app/studio, on top of app/paths.py.

The names are LpkUnpackerGUI's; the values follow this app: bundled files are
read-only beside the code, written files go to the user's data, and results to
a folder the user finds without searching.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from ..paths import APP_NAME, ROOT, app_data_dir, is_packaged, temp_dir, windows_portable

__all__ = ["is_packaged"]

BUNDLE_ROOT = ROOT
PROJECT_ROOT = app_data_dir()
ASSETS_DIR = ROOT / "app" / "studio" / "assets"
RUNTIME_DIR = PROJECT_ROOT
RUNTIME_TEMP_DIR = temp_dir()
RUNTIME_LOG_DIR = PROJECT_ROOT / "logs"
RUNTIME_SETTINGS_FILE = PROJECT_ROOT / "studio.json"
RUNTIME_OUTPUT_DIR = (PROJECT_ROOT / "output" if os.environ.get("FUWAMADO_DATA_DIR")
                      else Path.home() / "Documents" / APP_NAME)

OUTPUT_DIR_NAMES = {
    "live2d": "live2d",
    "spine": "spine",
    "unity": "unity",
    "psd": "psd",
    "psd_projects": "psd_projects",
    "textures": "textures",
    "live2dviewer_mod": "live2dviewer_mod",
}


def ensure_runtime_dirs() -> None:
    """The folders the app itself writes to; result folders appear with their first result."""
    RUNTIME_TEMP_DIR.mkdir(parents=True, exist_ok=True)
    RUNTIME_LOG_DIR.mkdir(parents=True, exist_ok=True)


def runtime_output_dir(output_type: str) -> Path:
    return RUNTIME_OUTPUT_DIR / OUTPUT_DIR_NAMES.get(output_type, output_type)


def python_command(module: str, *args: str) -> list[str]:
    """Run ``app.studio.<module>.main(args)`` in a process of its own."""
    return app_command(f"app.studio.{module}", *args)


def app_command(module: str, *args: str) -> list[str]:
    """Launch an application helper from the project or an installed desktop package.

    A Flet-built app is its own executable. It opens a window for everything but
    the command line of a multiprocessing child, so the code starts like one;
    the paths it needs are in the environment the app passes on.  Python reads
    the .pth files of site folders only, and pywin32 (for MCP) is found by one.
    """
    if windows_portable():  # isolated python313._pth includes the app even for an external MCP client
        return [sys.executable, "-B", "-u", "-m", module, *args]
    if not is_packaged():
        return [sys.executable, "-u", "-m", module, *args]
    code = ("from multiprocessing.spawn import spawn_main; import os, site, sys; "
            "[site.addsitedir(p) for p in os.environ.get('PYTHONPATH', '').split(os.pathsep) if p.endswith('site-packages')]; "
            f"from {module} import main; sys.exit(main(sys.argv[1:]))")
    return [sys.executable, "-u", "-c", code, *args]
