"""Prepare the process before the interface starts.

``prepare_environment`` runs before ``flet_anim`` looks for its native
runtimes. A source checkout uses flet-anim's platform wheel when available.
Desktop builds carry their runtimes, except for Cubism in the slim edition.
"""
from __future__ import annotations

import logging
import os
import platform
import sys

from .logging_setup import setup_logging
from .paths import app_data_dir, bundled_cubism_home, bundled_spine_home, is_packaged, live2d_home, temp_dir
from .version import __version__


def prepare_environment(environ=os.environ) -> None:
    if not is_packaged():
        # `python main.py` outside `pixi run` finds the same runtimes.
        from .paths import ROOT

        if (ROOT / "pixi.toml").is_file():
            environ.setdefault("PIXI_PROJECT_ROOT", str(ROOT))
        return
    environ.pop("PIXI_PROJECT_ROOT", None)  # a build started from a Pixi shell uses its own files
    if sys.platform == "darwin":  # a file added to the bundle, such as Python's cache, breaks its signature
        sys.dont_write_bytecode = True
        environ["PYTHONDONTWRITEBYTECODE"] = "1"  # its child processes too
    if bundled_spine_home().is_dir():
        environ.setdefault("FLET_SPINE_HOME", str(bundled_spine_home()))
    bundled = bundled_cubism_home()
    environ.setdefault("FLET_ANIM_LIVE2D_HOME", str(bundled if bundled.is_dir() else live2d_home()))


def prepare() -> None:
    from .core.sources import clean  # after prepare_environment: it imports flet_anim

    app_data_dir().mkdir(parents=True, exist_ok=True)
    setup_logging()
    if temp_dir().is_dir():
        clean(temp_dir())
    logging.getLogger(__name__).info(
        "Fuwamado %s starting (Python %s, %s %s, %s)", __version__, platform.python_version(),
        sys.platform, platform.machine(), "packaged" if is_packaged() else "source")
