"""The library page: entries, folders, the current filter, scans and thumbnails."""
from __future__ import annotations

import asyncio
import logging
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path

import flet as ft

from ...config import app_config
from ...core import scanner
from ...core.library import Library
from ...core.models import LibraryEntry
from ...core.thumbnails import ThumbnailQueue
from ...i18n import tr
from ...paths import app_data_dir, received_dir
from ...presentation import library_view
from ...presentation.library_view import Query
from ..services.notify import notice

_log = logging.getLogger(__name__)

PAGE = 120  # cards built at first and with every "show more"


@ft.observable
@dataclass
class LibraryState:
    loaded: bool = False
    entries: tuple[LibraryEntry, ...] = ()
    folders: tuple[str, ...] = ()
    query: Query = field(default_factory=Query)
    shown: int = PAGE
    scanning: str = ""  # the folder being scanned
    thumbs: int = 0  # raised for each finished thumbnail


class LibraryStore:
    def __init__(self, shell):
        self.shell = shell
        self.state = LibraryState(query=Query(sort=app_config.get("library_sort")))
        self.library: Library | None = None
        self.thumbnails = ThumbnailQueue(app_data_dir() / "thumbnails", self._thumbnail_done)
        self._scan_lock = asyncio.Lock()

    async def start(self) -> None:
        self.library = await asyncio.to_thread(Library, app_data_dir() / "library.db")
        await self.reload()
        self.state.loaded = True

    async def close(self) -> None:
        await self.thumbnails.close()
        if self.library is not None:
            async with self._scan_lock:
                await asyncio.to_thread(self.library.close)

    async def reload(self) -> None:
        folders, entries = await asyncio.to_thread(lambda: (self.library.folders(), self.library.entries()))
        self.state.folders = folders
        self.state.entries = entries
        self.request_thumbnails()

    # ── the filter ───────────────────────────────────────────────────────────

    def visible(self) -> tuple[LibraryEntry, ...]:
        return library_view.apply(self.state.entries, self.state.query)

    def filter(self, **changes) -> None:
        self.state.query = replace(self.state.query, **changes)
        self.state.shown = PAGE
        if "sort" in changes:
            app_config.set("library_sort", changes["sort"])
        self.request_thumbnails()

    def show_more(self) -> None:
        self.state.shown += PAGE
        self.request_thumbnails()

    # ── thumbnails ───────────────────────────────────────────────────────────

    def request_thumbnails(self) -> None:
        runtimes = self.shell.state.runtimes
        if runtimes is None:
            return  # the shell asks again once the runtimes are known
        self.thumbnails.want([e for e in self.visible()[:self.state.shown]
                              if runtimes.plays(e.kind) and self.thumbnails.cached(e) is None])

    def _thumbnail_done(self, _entry: LibraryEntry, _path: Path | None) -> None:
        self.state.thumbs += 1

    # ── folders ──────────────────────────────────────────────────────────────

    async def add_folder(self, folder: str) -> None:
        path = await asyncio.to_thread(self.library.add_folder, folder)
        await self.reload()
        await self.rescan((path,))

    @staticmethod
    def received(folder: str) -> bool:
        """Whether the app itself holds these files, as sent by the user."""
        return Path(folder).is_relative_to(received_dir().resolve()) and Path(folder) != received_dir().resolve()

    async def remove_folder(self, folder: str) -> None:
        await asyncio.to_thread(self.library.remove_folder, folder)
        if self.received(folder):
            await asyncio.to_thread(shutil.rmtree, folder, True)
        await self.reload()

    async def rescan(self, folders: tuple[str, ...] | None = None) -> None:
        """Read the folders again. One that is missing (an unplugged disk) keeps its models."""
        found = legacy = 0
        missing: list[str] = []
        async with self._scan_lock:
            self.thumbnails.retry()
            try:
                for folder in folders if folders is not None else self.state.folders:
                    self.state.scanning = folder
                    try:
                        result = await asyncio.to_thread(scanner.scan, folder)
                    except OSError as exc:
                        _log.warning("Could not scan %s: %s", folder, exc)
                        missing.append(folder)
                        continue
                    await asyncio.to_thread(self.library.apply_scan, result)
                    found += len(result.models)
                    legacy += result.legacy
            finally:
                self.state.scanning = ""
            await self.reload()
        self._report(found, legacy, missing)

    def _report(self, found: int, legacy: int, missing: list[str]) -> None:
        page = self.shell.page
        if missing:
            notice(page, "warning", tr("Folder not available", "文件夹无法访问", "フォルダーを開けません"), "\n".join(missing))
            return
        details = tr(f"{legacy} Cubism 2 model(s) (.moc) cannot be played and are left out.",
                     f"另有 {legacy} 个 Cubism 2 模型（.moc）无法播放，未加入。",
                     f"Cubism 2 モデル（.moc）{legacy} 件は再生できないため除外しました。") if legacy else ""
        notice(page, "warning" if legacy else "success",
               tr(f"Found {found} model(s)", f"找到 {found} 个模型", f"{found} 件のモデルが見つかりました"), details)

    # ── entries ──────────────────────────────────────────────────────────────

    async def toggle_favorite(self, entry: LibraryEntry) -> None:
        await asyncio.to_thread(self.library.set_favorite, entry.id, not entry.favorite)
        await self.reload()

    async def opened(self, path: str) -> None:
        if self.library is not None:
            await asyncio.to_thread(self.library.mark_opened, path)
            await self.reload()
