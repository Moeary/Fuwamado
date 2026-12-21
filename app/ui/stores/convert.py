"""Spine conversion: the skeletons to convert, the options and what became of each."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from pathlib import Path

import flet as ft

from ...config import app_config
from ...i18n import tr
from ...studio import toolchain
from ...studio.spine_converter import (
    SpineConversionResult,
    convert_spine,
    discover_spine_conversion_sources,
    skeleton_of,
)
from ...studio.spine_preview import read_spine_version
from .jobs import REFUSED, Jobs

_log = logging.getLogger(__name__)

TARGETS = ("3.8.75", "3.8.99", "4.0.64", "4.1.24", "4.2.11")
WAITING, RUNNING, DONE, FAILED = "waiting", "running", "done", "failed"


@dataclass(frozen=True)
class Item:
    source: Path
    version: str = ""  # the runtime it was made for, when the file says so
    status: str = WAITING
    message: str = ""
    result: SpineConversionResult | None = None


@ft.observable
@dataclass
class ConvertState:
    items: tuple[Item, ...] = ()
    target: str = TARGETS[0]
    format: str = "json"
    linear: bool = False  # curves become straight lines
    project: bool = False  # a .spine project made by the official editor
    output: str = ""  # empty: beside each source
    busy: str = ""
    progress: float | None = None


def version_of(source: Path) -> str:
    """The version in the skeleton of a file or a model's config."""
    try:
        skeleton = skeleton_of(source)
    except REFUSED:
        skeleton = source
    return (skeleton.is_file() and read_spine_version(skeleton)) or ""


def look(paths) -> list[Item]:
    found: dict[Path, None] = {}
    for path in map(Path, paths):
        found.update(dict.fromkeys(discover_spine_conversion_sources(path) if path.is_dir() else [path.resolve()]))
    return [Item(source, version_of(source)) for source in found]


class ConvertStore(Jobs):
    def __init__(self, shell):
        self.shell = shell
        self.state = ConvertState(target=app_config.get("convert_target"), format=app_config.get("convert_format"),
                                  project=app_config.get("convert_project"))

    @property
    def ready(self) -> bool:
        return toolchain.spine_converter_library() is not None

    @property
    def editor(self) -> Path | None:
        return toolchain.find_spine_editor()

    async def add(self, paths) -> int:
        """Queue skeletons and those inside folders; returns how many are new."""
        found = await self.run(tr("Looking for skeletons", "正在查找骨骼文件", "スケルトンを検索中"), lambda _p, _c: look(paths))
        known = {item.source for item in self.state.items}
        new = tuple(item for item in found if item.source not in known)
        self.state.items += new
        return len(new)

    def remove(self, source: Path) -> None:
        self.state.items = tuple(i for i in self.state.items if i.source != source)

    def clear(self) -> None:
        self.state.items = ()

    def set_target(self, value: str) -> None:
        self.state.target = value.strip()
        app_config.set("convert_target", self.state.target)

    def set_format(self, value: str) -> None:
        self.state.format = value
        app_config.set("convert_format", value)

    def set_project(self, value: bool) -> None:
        self.state.project = value
        app_config.set("convert_project", value)

    def _update(self, source: Path, **changes) -> None:
        self.state.items = tuple(replace(i, **changes) if i.source == source else i for i in self.state.items)

    async def start(self) -> tuple[int, int]:
        """Convert all that is not done; returns how many worked and failed."""
        state = self.state
        items = [i for i in state.items if i.status != DONE]
        options = {"output_dir": state.output or None, "target_version": state.target, "output_format": state.format,
                   "converter_path": toolchain.spine_converter_library(), "remove_curve": state.linear}
        if state.project and state.format == "json" and (editor := self.editor):
            options |= {"create_project": True, "editor_path": editor}
        loop = asyncio.get_running_loop()
        good = bad = 0

        def work(progress, cancelled) -> None:
            nonlocal good, bad
            for number, item in enumerate(items):
                if cancelled():
                    return
                loop.call_soon_threadsafe(lambda s=item.source: self._update(s, status=RUNNING, message="", result=None))
                try:
                    result = convert_spine(item.source, **options)
                    changes = {"status": DONE, "result": result, "message": result.editor_project_error or ""}
                    good += 1
                except Exception as exc:
                    if not isinstance(exc, REFUSED):
                        _log.exception("Could not convert %s", item.source)
                    changes = {"status": FAILED, "message": str(exc)}
                    bad += 1
                loop.call_soon_threadsafe(lambda s=item.source, c=changes: self._update(s, **c))
                progress((number + 1) / len(items))

        if items:
            await self.run(tr("Converting", "正在转换", "変換中"), work)
        return good, bad
