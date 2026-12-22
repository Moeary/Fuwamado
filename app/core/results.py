"""Where results go when the user names no folder."""
from __future__ import annotations

import shutil
import time

from .. import edition
from ..paths import temp_dir
from ..studio.settings_manager import SettingsManager

KEPT = 2 * 24 * 3600  # seconds
_FOLDERS = ("incoming/*", "outgoing/*", "results/*/*")


def results_dir(kind: str) -> str:
    """The user's output folder. In the web editions results are downloaded, so they are only kept for a while."""
    if edition.remote():
        return str(temp_dir() / "results" / kind)
    return SettingsManager().get_output_dir(kind)


def sweep(now: float | None = None) -> int:
    """Remove uploads and results of earlier days; a server may run for weeks."""
    limit, removed = (now or time.time()) - KEPT, 0
    for pattern in _FOLDERS:
        for path in temp_dir().glob(pattern):
            if path.lstat().st_mtime >= limit:
                continue
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
            removed += 1
    return removed
