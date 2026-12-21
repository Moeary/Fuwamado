"""The window's controller: navigation, preferences and the stores.

Components call its methods; it writes ``AppState`` and the components
subscribed to it re-render.  Blocking work runs with ``asyncio.to_thread``.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from pathlib import Path

import flet as ft
import flet_anim as anim

from ..config import app_config
from ..core import runtimes
from ..i18n import current_language, tr
from . import routes
from .layout import LayoutState
from .services import desktop, pickers
from .services.notify import notice
from .stores.app_state import AppState
from .stores.extract import ExtractStore
from .stores.library import LibraryStore
from .stores.viewer import READY, ViewerStore
from .theme import apply_theme, resolve_mode

_log = logging.getLogger(__name__)

RESIZE_INTERVAL = 0.1  # dragging the window edge rebuilds the page at most this often


class Shell:
    def __init__(self, page: ft.Page, *, size: tuple[float, float] = (1280, 800), theme_override: str = "", language_override: str = ""):
        """``size`` is what the window was asked for: the page reports the client's first size for a while."""
        self.page = page
        if language_override:
            app_config.set("language", language_override)
        self.state = AppState(
            layout=LayoutState(*size, app_config.get("rail_extended")),
            language=current_language(),
            theme_mode=theme_override or app_config.get("theme_mode"),
        )
        self.library = LibraryStore(self)
        self.viewer = ViewerStore(self)
        self.extract = ExtractStore(self)
        self._resize: asyncio.TimerHandle | None = None
        self._size = (0.0, 0.0)

    async def start(self) -> None:
        await self.refresh_runtimes()
        await self.library.start()

    async def close(self) -> None:
        """End the background work and the renderer, then the window."""
        player = await self.viewer.close()
        try:
            await self.library.close()
        except Exception:  # never keep the window open because saving failed
            _log.exception("Closing the library failed")
        # close_desktop clears a list of controls; page.render leaves a component there (flet-anim 0.8.0).
        self.page.views[0].controls = []
        await anim.close_desktop(self.page, player)

    # ── navigation ───────────────────────────────────────────────────────────

    def select(self, destination: str) -> None:
        self.state.destination = destination

    async def open_model(self, path: str | Path) -> None:
        self.state.destination = routes.VIEWER
        await self.viewer.open(path)

    async def pick_model(self) -> None:
        path = await pickers.pick_model(tr("Open a model", "打开模型", "モデルを開く"))
        if path:
            await self.open_model(path)

    async def pick_folder(self) -> None:
        folder = await pickers.pick_folder(tr("Add a model folder", "添加模型文件夹", "モデルフォルダーを追加"))
        if folder:
            await self.library.add_folder(folder)

    async def pick_packages(self) -> None:
        await self.extract.add(await pickers.pick_files(
            tr("Add packages", "添加资源包", "パッケージを追加")))

    async def pick_package_folder(self) -> None:
        if folder := await pickers.pick_folder(tr("Add a folder of packages", "添加资源包文件夹", "フォルダーを追加")):
            if not await self.extract.add([folder]):
                self.notify("info", tr("Nothing new to extract here", "没有新的可解包内容", "新しいパッケージはありません"), folder)

    async def pick_output(self) -> None:
        if folder := await pickers.pick_folder(tr("Save results in", "选择输出文件夹", "出力先")):
            self.extract.set_output(folder)

    async def pick_steam(self) -> None:
        if folder := await pickers.pick_folder(tr("Steam's folder", "选择 Steam 文件夹", "Steam のフォルダー")):
            await self.extract.scan_workshop(folder)

    async def reveal(self, path: str | Path) -> None:
        """Show a file or folder in the system's file manager."""
        try:
            await asyncio.to_thread(desktop.reveal, Path(path))
        except OSError as exc:
            self.notify("error", tr("Could not open the folder", "无法打开文件夹", "フォルダーを開けません"), str(exc))

    async def save_picture(self) -> None:
        if self.viewer.state.phase != READY:
            return
        target = await pickers.pick_save(tr("Save picture", "保存截图", "画像を保存"),
                                         f"{self.viewer.state.name}.png", app_config.get("export_dir"))
        if not target:
            return
        path = Path(target).with_suffix(".png")
        try:
            await self.viewer.save_picture(path)
        except Exception as exc:
            _log.exception("Could not save %s", path)
            self.notify("error", tr("Could not save the picture", "截图保存失败", "画像を保存できませんでした"), str(exc))
            return
        app_config.set("export_dir", str(path.parent))
        self.notify("success", tr("Picture saved", "截图已保存", "画像を保存しました"), str(path))

    def notify(self, kind: str, title: str, content: str = "") -> None:
        notice(self.page, kind, title, content)

    # ── runtimes ─────────────────────────────────────────────────────────────

    async def refresh_runtimes(self) -> None:
        self.state.runtimes = await asyncio.to_thread(runtimes.status)
        if self.library.library is not None:
            self.library.request_thumbnails()

    async def set_up_live2d(self) -> None:
        """flet-anim's dialog: the user reads and accepts the agreements, then the bridge is built."""
        ready = await anim.setup_live2d(self.page, language="zh" if current_language() == "zh" else "en")
        await self.refresh_runtimes()
        if ready and self.viewer.state.needs_live2d:
            await self.viewer.reopen()

    # ── window and preferences ───────────────────────────────────────────────

    def on_resize(self, event: ft.PageResizeEvent) -> None:
        self._size = (event.width, event.height)
        if self._resize is None:
            self._resize = asyncio.get_running_loop().call_later(RESIZE_INTERVAL, self._apply_size)

    def _apply_size(self) -> None:
        self._resize = None
        updated = replace(self.state.layout, width=self._size[0], height=self._size[1])
        if updated != self.state.layout:
            self.state.layout = updated

    def toggle_rail(self) -> None:
        extended = not self.state.layout.rail_preference
        app_config.set("rail_extended", extended)
        self.state.layout = replace(self.state.layout, rail_preference=extended)

    def set_theme_mode(self, mode: str) -> None:
        app_config.set("theme_mode", mode)
        self.state.theme_mode = mode
        self.apply_theme()

    def set_language(self, language: str) -> None:
        app_config.set("language", language)
        self.state.language = language
        self.apply_theme()  # the CJK font order follows the language

    def set_rendering(self, key: str, value) -> None:
        """Frame rate or resolution; the open model starts again with it."""
        app_config.set(key, value)
        self.state.settings_revision += 1
        if self.viewer.player is not None:
            self.page.run_task(self.viewer.reopen)

    def apply_theme(self) -> None:
        apply_theme(self.page, theme_mode=self.state.theme_mode, language=self.state.language)
        self.sync_brightness()

    def sync_brightness(self, _event=None) -> None:
        """The title bar follows the app's theme, not only the system's."""
        mode = resolve_mode(self.page)
        self.state.brightness = mode
        self.page.window.brightness = ft.Brightness.DARK if mode == "dark" else ft.Brightness.LIGHT
        self.page.update()
