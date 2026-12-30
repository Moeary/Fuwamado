"""The library page: entries, folders, the current filter, scans and thumbnails."""
from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import flet as ft

from ... import edition
from ...config import app_config
from ...core import scanner
from ...core.export_profiles import Profiles
from ...core.library import Library, LibraryError
from ...core.library_schema import LINKED, RECEIVED
from ...core.models import LibraryEntry, LibraryFolder
from ...core.schemes import Schemes
from ...core.thumbnails import ThumbnailQueue
from ...i18n import tr
from ...paths import app_data_dir, received_dir
from ...presentation import library_view
from ...presentation.library_view import Query
from .. import routes

_log = logging.getLogger(__name__)

PAGE = 120  # cards built at first and with every "show more"
STORAGE_ERRORS = (OSError, LibraryError, sqlite3.Error)


@ft.observable
@dataclass
class LibraryState:
    loaded: bool = False
    problem: str = ""
    entries: tuple[LibraryEntry, ...] = ()
    folders: tuple[str, ...] = ()
    roots: tuple[LibraryFolder, ...] = ()
    query: Query = field(default_factory=Query)
    shown: int = PAGE
    scanning: str = ""  # the folder being scanned
    backing_up: bool = False
    thumbs: int = 0  # raised for each finished thumbnail


class LibraryStore:
    def __init__(self, shell):
        self.shell = shell
        self.state = LibraryState(query=Query(sort=app_config.get("library_sort")))
        self.library: Library | None = None
        self.on_change: Callable[[], None] | None = None
        self.thumbnails = ThumbnailQueue(app_data_dir() / "thumbnails", self._thumbnail_done)
        self._scan_lock = asyncio.Lock()

    async def start(self) -> None:
        async with self._scan_lock:
            if self.library is not None:
                return
            self.state.loaded = False
            self.state.problem = ""
            try:
                self.library = await asyncio.to_thread(Library, app_data_dir() / "library.db")
                await asyncio.to_thread(self._migrate_preferences)
                await asyncio.to_thread(self.library.reconcile)
                await self.reload()
            except (*STORAGE_ERRORS, ValueError) as exc:
                _log.warning("Cannot open library.db: %s", exc)
                self.state.problem = str(exc) or type(exc).__name__
                if self.library is not None:
                    await asyncio.to_thread(self.library.close)
                    self.library = None
            finally:
                self.state.loaded = True

    def _migrate_preferences(self):
        db = self.library
        if not db.collection("import/schemes.json"):
            Schemes(app_data_dir() / "schemes.json").migrate(db)
        if db.collection("mod_recent") is None:
            db.put_collection("mod_recent", app_config.get("mod_recent"), expected=None)
        app_config.migrated("mod_recent", db.collection("mod_recent"))
        try:
            Profiles.local(db, app_data_dir() / "export_profiles.json")
        except (OSError, ValueError) as exc:
            _log.warning("Could not import export presets: %s", exc)

    async def retry(self) -> None:
        if self.state.problem:
            await self.start()
            await self.shell.desktop.start()

    def available(self) -> bool:
        if self.library is None:
            self.shell.notify("warning", tr("Library unavailable", "资源库暂时不可用", "ライブラリを開けません"), self.state.problem)
            return False
        return True

    def entry(self, path: str | Path) -> LibraryEntry | None:
        value = str(path)
        return next((e for e in self.state.entries if e.path == value), None)

    async def close(self) -> None:
        await self.thumbnails.close()
        async with self._scan_lock:
            if self.library is not None:
                await asyncio.to_thread(self.library.close)
                self.library = None

    async def reload(self) -> None:
        if self.on_change is not None:
            self.on_change()
        roots, entries = await asyncio.to_thread(self.library.inventory)
        self.state.roots = roots
        self.state.folders = tuple(r.path for r in roots if not r.archived)
        self.state.entries = entries
        options = {e.storage for e in entries}
        if any(e.missing for e in entries):
            options.add("missing")
        if self.state.query.storage not in {"all", *options}:
            self.state.query = replace(self.state.query, storage="all")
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
                              if not e.missing and runtimes.plays(e.kind) and self.thumbnails.cached(e) is None])

    def _thumbnail_done(self, _entry: LibraryEntry, _path: Path | None) -> None:
        self.state.thumbs += 1

    # ── folders ──────────────────────────────────────────────────────────────

    async def backup(self) -> None:
        from ...core.library_backup import backup
        from ..services import pickers

        if edition.remote() or self.state.backing_up or not self.available():
            return
        self.state.backing_up = True
        try:
            parent = await pickers.pick_target(tr("Choose a folder for a new backup", "选择新备份的存放位置", "バックアップ先を選択"))
            if not parent:
                return
            async with self._scan_lock:
                if not self.library:
                    return
                result = await asyncio.to_thread(backup, self.library, Path(parent))
        except (*STORAGE_ERRORS, RuntimeError) as exc:
            self.shell.failed(tr("Backup failed", "备份失败", "バックアップに失敗しました"), exc)
            return
        finally:
            self.state.backing_up = False
        self.shell.notify("success", tr("Library backed up", "资源库已备份", "バックアップを作成しました"),
                          tr(f"{result.copies} copied folders · {result.links} links",
                             f"{result.copies} 个库内文件夹 · {result.links} 个外部链接",
                             f"{result.copies} フォルダー・{result.links} リンク") + f"\n{result.folder}",
                          tr("Show", "查看", "開く"), lambda: self.shell.page.run_task(self.shell.reveal, result.folder))

    async def add_folder(self, folder: str) -> None:
        if not self.available():
            return
        incoming = edition.remote() and Path(folder).parent == received_dir().resolve()
        try:
            async with self._scan_lock:
                path = await asyncio.to_thread(self.library.add_folder, folder, storage=RECEIVED if incoming else LINKED)
                await self.reload()
        except STORAGE_ERRORS as exc:
            self.shell.failed(tr("Could not add this folder", "无法添加此文件夹", "フォルダーを追加できません"), exc)
            return
        await self.rescan((path,))

    def received(self, folder: str) -> bool:
        return any(r.path == folder and r.storage == RECEIVED for r in self.state.roots)

    async def remove_folder(self, folder: str) -> None:
        async with self._scan_lock:
            path = Path(folder)
            uploaded = self.received(folder) and path.parent == received_dir().resolve() and not path.is_symlink()
            await asyncio.to_thread(self.library.remove_folder, folder)
            if uploaded:
                await asyncio.to_thread(shutil.rmtree, folder, True)
            await self.reload()

    async def unarchive(self, folder_id: int) -> None:
        async with self._scan_lock:
            await asyncio.to_thread(self.library.unarchive, folder_id)
            await self.reload()

    async def relink(self, folder_id: int, folder: str) -> None:
        async with self._scan_lock:
            self.state.scanning = folder
            try:
                result = await asyncio.to_thread(scanner.scan, folder)
                await asyncio.to_thread(self.library.relink, folder_id, result)
                await self.reload()
            except STORAGE_ERRORS as exc:
                self.shell.failed(tr("Check the original model folder", "请确认选择的是原模型文件夹", "元のフォルダーを確認してください"), exc)
                return
            finally:
                self.state.scanning = ""
        self.shell.notify("success", tr("Folder reconnected", "已重新关联文件夹", "フォルダーを再接続しました"), folder)

    async def copy_models(self, source: str, within: Path | None = None, playback=None) -> None:
        from ...core.vault import import_models

        if not self.available():
            return
        async with self._scan_lock:
            self.state.scanning = Path(source).name
            try:
                result = await asyncio.to_thread(import_models, self.library, source, within=within, playback=playback)
                await self.reload()
                self.filter(text="", storage="all", kind="all", favorites=False)
            except Exception as exc:
                self.shell.failed(tr("Could not copy this model. Check its files and references.",
                                     "无法复制入库，请检查模型文件和引用路径。", "コピーできません。モデルと参照先を確認してください。"), exc)
                return
            finally:
                self.state.scanning = ""
        title = tr("Copied to library", "已复制入库", "ライブラリにコピーしました") if result.created else tr(
            "Already in library", "已在库中，无需重复复制", "ライブラリにあります")
        if result.copies and not edition.remote():
            try:
                await self._offer_desktop_copy(result.copies)
            except Exception as exc:
                self.shell.failed(tr("Model copied. Could not update layouts.", "模型已入库，未能更新桌面布局。",
                                     "コピーしましたが、配置を更新できませんでした。"), exc)
                return
        show = self.shell.state.destination != routes.LIBRARY
        self.shell.notify("success", title, tr(
            f"{result.count} models · {result.files} files", f"{result.count} 个模型 · {result.files} 个文件",
            f"{result.count} 件のモデル · {result.files} ファイル"),
            tr("View library", "查看资源库", "ライブラリを表示") if show else "",
            (lambda: self.shell.select(routes.LIBRARY)) if show else None)

    async def _offer_desktop_copy(self, copies):
        from ..services.dialogs import confirm

        db = self.library
        if db is None:
            return
        moves = await asyncio.to_thread(db.desktop_moves, copies)
        if not moves:
            return
        names = tuple(dict.fromkeys(m.layout or tr("Default", "默认布局", "標準") for m in moves))
        n, count = len(moves), len(names)
        if await confirm(self.shell.page, tr("Use library copies on the desktop?", "桌面布局改用库内副本？", "配置でコピーを使いますか？"),
                         tr(f"Update {n} models in {count} layouts. The originals stay linked. Positions and playback stay the same.",
                            f"更新 {count} 套布局中的 {n} 个角色，保留位置和播放设置。原文件和链接不变。",
                            f"{count} 件の配置の {n} 体を更新します。位置と再生設定、元のファイルとリンクは保持します。"),
                         informative=" · ".join(names[:5]) + (" …" if count > 5 else ""),
                         confirm_label=tr("Use copies", "改用副本", "コピーを使う"),
                         cancel_label=tr("Keep original links", "保留原引用", "参照を維持")):
            async with self._scan_lock:
                if self.library is db:
                    await asyncio.to_thread(db.move_desktop, moves)
                    self.shell.desktop.use_copies(moves)

    async def rescan(self, folders: tuple[str, ...] | None = None) -> None:
        """Read the folders again. One that is missing (an unplugged disk) keeps its models."""
        if not self.available():
            return
        found = legacy = 0
        missing: list[str] = []
        async with self._scan_lock:
            self.thumbnails.retry()
            try:
                for folder in folders if folders is not None else self.state.folders:
                    self.state.scanning = folder
                    try:
                        result = await asyncio.to_thread(scanner.scan, folder)
                        await asyncio.to_thread(self.library.apply_scan, result)
                    except STORAGE_ERRORS as exc:
                        _log.warning("Could not scan %s: %s", folder, exc)
                        missing.append(folder)
                        continue
                    found += len(result.models)
                    legacy += result.legacy
            finally:
                self.state.scanning = ""
            await self.reload()
        self._report(found, legacy, missing)

    def _report(self, found: int, legacy: int, missing: list[str]) -> None:
        if missing:
            self.shell.notify("warning", tr("Folder not available", "文件夹无法访问", "フォルダーを開けません"), "\n".join(missing))
            return
        details = tr(f"{legacy} Cubism 2 model(s) (.moc) cannot be played and are left out.",
                     f"另有 {legacy} 个 Cubism 2 模型（.moc）无法播放，未加入。",
                     f"Cubism 2 モデル（.moc）{legacy} 件は再生できないため除外しました。") if legacy else ""
        self.shell.notify("warning" if legacy else "success",
               tr(f"Found {found} model(s)", f"找到 {found} 个模型", f"{found} 件のモデルが見つかりました"), details)

    # ── entries ──────────────────────────────────────────────────────────────

    async def toggle_favorite(self, entry: LibraryEntry) -> None:
        await asyncio.to_thread(self.library.set_favorite, entry.id, not entry.favorite)
        await self.reload()

    async def annotate(self, entry: LibraryEntry, alias: str, tags: tuple[str, ...]) -> None:
        await asyncio.to_thread(self.library.annotate, entry.id, alias, tags)
        await self.reload()

    async def opened(self, path: str) -> None:
        if self.library is not None:
            await asyncio.to_thread(self.library.mark_opened, path)
            await self.reload()
