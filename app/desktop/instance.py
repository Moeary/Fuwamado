"""One background manager per data directory. No socket or command input."""
from __future__ import annotations

import errno
import os
from contextlib import suppress
from pathlib import Path

from ..paths import app_data_dir


def _lock(stream):
    if os.name == "nt":
        from .windows import lock_instance

        lock_instance(stream)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_NB | fcntl.LOCK_EX)


class Instance:
    def __init__(self, stream, marker):
        self.stream = stream
        self.marker = marker

    @classmethod
    def claim(cls, root: Path | None = None, *, notify: bool = False) -> Instance | None:
        """Return None only for an existing owner. A crash releases the OS lock."""
        folder = root or app_data_dir()
        folder.mkdir(exist_ok=True, parents=True)
        stream = (folder / ".resident.lock").open("a+b")
        marker = folder / ".reopen"
        try:
            _lock(stream)
        except OSError as exc:
            stream.close()
            if os.name == "nt":
                if not isinstance(exc, BlockingIOError):
                    raise
            elif exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise
            if notify:
                # Coalesce repeated clicks. Never read names or commands from this file.
                with suppress(FileExistsError):
                    marker.touch(mode=0o600, exist_ok=False)
            return None
        return cls(stream, marker)

    def requested(self) -> bool:
        try:
            self.marker.unlink()
        except OSError:
            return False
        return True

    def close(self):
        # Never unlink a lock file while another process could hold the same inode.
        self.stream.close()
