"""Logging to a rotating file in the data folder: a packaged app has no console."""
from __future__ import annotations

import logging
import logging.handlers
import sys
import threading
from pathlib import Path

from .paths import app_data_dir

_FORMAT = "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"
_configured = False


def log_file() -> Path:
    return app_data_dir() / "logs" / "fuwamado.log"


def setup_logging() -> None:
    global _configured
    if _configured:
        return
    _configured = True
    handlers: list[logging.Handler] = []
    try:
        log_file().parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(
            log_file(), maxBytes=1_000_000, backupCount=3, encoding="utf-8"))
    except OSError:
        pass  # a read-only home: the console only
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    for name in ("app", "flet_anim", "__main__"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        for handler in handlers:
            handler.setFormatter(logging.Formatter(_FORMAT))
            logger.addHandler(handler)

    def crashed(kind, value, trace) -> None:
        logging.getLogger("app").critical("Unhandled exception", exc_info=(kind, value, trace))

    sys.excepthook = crashed
    threading.excepthook = lambda args: crashed(args.exc_type, args.exc_value, args.exc_traceback)
