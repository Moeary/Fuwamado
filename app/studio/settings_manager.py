"""The few settings app/studio reads, answered from this app's own settings file."""
from __future__ import annotations

from pathlib import Path

from ..config import app_config
from . import toolchain
from .paths import RUNTIME_OUTPUT_DIR, RUNTIME_TEMP_DIR, OUTPUT_DIR_NAMES


class SettingsManager:
    def get_output_root(self) -> str:
        return str(Path(app_config.get("output_root") or RUNTIME_OUTPUT_DIR).expanduser())

    def get_output_dir(self, output_type: str = "live2d") -> str:
        return str(Path(self.get_output_root()) / OUTPUT_DIR_NAMES.get(output_type, output_type))

    def get_temp_dir(self) -> str:
        return str(RUNTIME_TEMP_DIR)

    def get_archive_extractor_path(self) -> str:
        return str(toolchain.find_archive_extractor() or "")

    def get_assetstudio_cli_path(self) -> str:
        return str(toolchain.find_assetstudio_cli() or "")

    def get_cubism_core_dll_path(self) -> str:
        return str(toolchain.find_cubism_core() or "")
