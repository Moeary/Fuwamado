"""Tests never touch the real data folder: call ``isolate()`` before importing ``app``."""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def isolate() -> None:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if not os.environ.get("FUWAMADO_DATA_DIR"):
        folder = tempfile.mkdtemp(prefix="fuwamado-tests-")
        os.environ["FUWAMADO_DATA_DIR"] = folder
        atexit.register(shutil.rmtree, folder, True)
    from app.bootstrap import prepare_environment

    prepare_environment()
