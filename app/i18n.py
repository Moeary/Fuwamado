"""Interface text in English, Chinese and Japanese: ``tr("Open", "打开", "開く")``."""
from __future__ import annotations

from .config import app_config


def current_language() -> str:
    return app_config.get("language")


def tr(en: str, zh: str, ja: str) -> str:
    return {"zh": zh, "ja": ja}.get(current_language(), en)
