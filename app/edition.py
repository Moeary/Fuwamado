"""Which edition of the app runs.

``DESKTOP`` has a window of its own.  ``SERVER`` runs on some computer and is
used from a browser elsewhere.  ``BROWSER`` is Python inside the browser,
without any server.  In the last two the user's files are not on the disk the
app sees (``remote``): they are sent in and results are downloaded.
"""
from __future__ import annotations

import os
import sys

DESKTOP, SERVER, BROWSER = "desktop", "server", "browser"


def current() -> str:
    if sys.platform == "emscripten":
        return BROWSER
    return SERVER if os.environ.get("FUWAMADO_EDITION") == SERVER else DESKTOP


def remote() -> bool:
    return current() != DESKTOP


def in_browser() -> bool:
    return current() == BROWSER
