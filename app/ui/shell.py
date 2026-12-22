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

from .. import edition
from ..config import app_config
from ..core import runtimes
from ..core.animation_render import safe_name
from ..core.results import results_dir
from ..i18n import current_language, tr
from ..presentation import shortcuts
from ..studio.animation_export import SUFFIXES
from ..studio.settings_manager import SettingsManager
from . import routes
from .editing import Editing
from .layout import LayoutState
from .services import desktop, pickers, transfer
from .services.dialogs import confirm, dialog_open
from .services.notify import notice
from .stores.app_state import AppState, forget_shell
from .stores.desktop import DesktopStore
from .stores.editor import EditorStore
from .stores.extract import ExtractStore
from .stores.jobs import REFUSED
from .stores.library import LibraryStore
from .stores.tools import PSD, ToolsStore
from .stores.viewer import READY, ViewerStore
from .theme import apply_theme, resolve_mode, set_text_scale
from .tokens import Size
from .tooling import Tooling
from .viewing import Viewing

_log = logging.getLogger(__name__)

RESIZE_INTERVAL = 0.1  # dragging the window edge rebuilds the page at most this often


class Shell:
    def __init__(self, page: ft.Page, *, size: tuple[float, float] = (1280, 800), theme_override: str = "", language_override: str = ""):
        """``size`` is what the window was asked for: the page reports the client's first size for a while."""
        self.page = page
        if language_override:
            app_config.set("language", language_override)
        set_text_scale(app_config.get("text_scale"))
        self.state = AppState(
            layout=LayoutState(*size), panel_open=app_config.get("panel_open"),
            language=current_language(),
            theme_mode=theme_override or app_config.get("theme_mode"),
        )
        self.library = LibraryStore(self)
        self.viewer = ViewerStore(self)
        self.viewing = Viewing(self)
        self.desktop = DesktopStore(self)
        self.extract = ExtractStore(self)
        self.editor = EditorStore(self)
        self.editing = Editing(self)
        self.tools = ToolsStore(self)
        self.tooling = Tooling(self)
        self.key_catcher = None  # gets the next pressed key while a shortcut is being recorded
        self.typing = False  # a text field has the focus: letters are text, not shortcuts
        self._stage = routes.VIEWER  # how the stage was last used
        self._back = routes.LIBRARY
        self._resize: asyncio.TimerHandle | None = None
        self._size = (0.0, 0.0)

    async def start(self) -> None:
        await self.refresh_runtimes()
        await self.library.start()

    async def close(self) -> None:
        """End the background work and the renderer, then the window."""
        if not await self.editing.leave():
            return
        await self.editor.close()
        await self.tools.close()
        await self.desktop.dismiss()
        player = await self.viewer.close()
        try:
            await self.library.close()
        except Exception:  # never keep the window open because saving failed
            _log.exception("Closing the library failed")
        # close_desktop clears a list of controls; page.render leaves a component there (flet-anim 0.8.0).
        self.page.views[0].controls = []
        await anim.close_desktop(self.page, player)

    async def release(self) -> None:
        """The browser tab is gone, without an answer about unsaved changes: they become a recovery point."""
        try:
            await self.editor.abandon()
            await self.tools.close()
            self.extract.stop()
            await self.viewer.close()
            await self.library.close()
        except Exception:
            _log.exception("Ending a session failed")
        finally:
            forget_shell(self)

    # ── navigation ───────────────────────────────────────────────────────────

    def select(self, destination: str) -> None:
        if destination in routes.STAGE:
            self._stage = destination
        if destination in routes.SECONDARY and self.state.destination not in routes.SECONDARY:
            self._back = self.state.destination
        self.state.immersive = False
        self.state.destination = destination

    def enter(self, entry: str) -> None:
        """An entry of the rail; the stage opens as it was left."""
        self.select(self._stage if entry == routes.VIEWER else entry)

    def go_back(self) -> None:
        """From extraction or a tool to where it was opened."""
        self.select(self._back)

    def show_tool(self, tool: str) -> None:
        self.tools.show(tool)
        self.select(routes.TOOLS)

    def show_extract(self, source: str) -> None:
        self.extract.set_source(source)
        self.select(routes.EXTRACT)

    async def open_model(self, path: str | Path) -> None:
        """Show anything; a PSD that was exported from a model goes to where it can be written back."""
        if self.tools.psd.recognizes(Path(path)):
            self.tools.psd.add([path])
            self.show_tool(PSD)
            return
        self.select(routes.VIEWER)
        await self.viewer.open_source(path)

    async def pick_model(self) -> None:
        if path := await pickers.pick_source(tr("Open a model, picture, package or archive", "打开模型、图片、资源包或压缩包",
                                                "モデル・画像・パッケージ・アーカイブを開く")):
            await self.open_model(path)

    async def open_folder(self) -> None:
        if folder := await pickers.pick_folder(tr("Open a folder", "打开文件夹", "フォルダーを開く")):
            await self.open_model(folder)

    async def save_source(self) -> None:
        """Keep what an opened package holds."""
        folder = await pickers.pick_target(tr("Save the contents in", "将内容保存到", "内容の保存先"))
        if not folder:
            return
        try:
            target = await self.viewer.save_source(Path(folder))
        except OSError as exc:
            self.notify("error", tr("Could not save the files", "保存失败", "保存できませんでした"), str(exc))
            return
        await self.saved(tr("Files saved", "已保存", "保存しました"), target)

    async def export_animation(self, options, keep_view: bool) -> None:
        viewer = self.viewer
        await self.write_animation(safe_name(viewer.state.name), options,
                                   lambda target: viewer.export(target, options, keep_view=keep_view))

    async def write_animation(self, name: str, options, write) -> None:
        """Ask for the file and let ``write(target)`` make it; it gives None when it was cancelled."""
        suffix = SUFFIXES[options.format]
        title = tr("Export animation", "导出动画", "アニメーションを書き出す")
        if suffix:
            target = await pickers.pick_save(title, name + suffix, app_config.get("export_dir"))
        else:  # a folder of pictures
            folder = await pickers.pick_target(title)
            target = str(Path(folder) / f"{name}_frames") if folder else ""
        if not target:
            return
        try:
            written = await write(Path(target))
        except Exception as exc:
            _log.exception("Could not export %s", target)
            self.notify("error", tr("Export failed", "导出失败", "書き出しに失敗しました"), str(exc))
            return
        if written is not None:
            self._remember_folder(written)
            await self.saved(tr("Animation exported", "动画已导出", "アニメーションを書き出しました"), written)

    def _remember_folder(self, written: Path) -> None:
        if not edition.remote():
            app_config.set("export_dir", str(written.parent))

    async def pick_folder(self) -> None:
        folder = await pickers.pick_folder(tr("Add a model folder", "添加模型文件夹", "モデルフォルダーを追加"), keep=True)
        if folder:
            await self.library.add_folder(folder)

    async def remove_folder(self, folder: str) -> None:
        store = self.library
        if store.received(folder) and not await confirm(
                self.page, tr("Delete these models?", "删除这些模型？", "これらのモデルを削除しますか？"), Path(folder).name,
                informative=tr("Your own copy is not touched.", "你自己电脑里的原文件不受影响。", "お手元のファイルには影響しません。"),
                confirm_label=tr("Delete", "删除", "削除"), danger=True):
            return
        await store.remove_folder(folder)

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

    async def pick_output_root(self) -> None:
        if folder := await pickers.pick_folder(tr("Folder for results", "选择输出目录", "出力フォルダー")):
            self.set_output_root(folder)

    async def pick_program(self, key: str, name: str) -> None:
        if paths := await pickers.pick_files(name, multiple=False):
            self.set_setting(key, paths[0])

    async def pick_steam(self) -> None:
        if folder := await pickers.pick_folder(tr("Steam's folder", "选择 Steam 文件夹", "Steam のフォルダー")):
            await self.extract.scan_workshop(folder)

    async def reveal(self, path: str | Path) -> None:
        """Show a file or folder in the system's file manager; download it where that is another computer's."""
        try:
            if edition.remote():
                await transfer.deliver(Path(path))
            else:
                await asyncio.to_thread(desktop.reveal, Path(path))
        except OSError as exc:
            self.notify("error", tr("Could not download it", "下载失败", "ダウンロードできません") if edition.remote() else
                        tr("Could not open the folder", "无法打开文件夹", "フォルダーを開けません"), str(exc))

    async def saved(self, title: str, path: Path, detail: str = "") -> None:
        """A result is written: say where it is, or hand it over where the disk is not the user's."""
        if edition.remote():
            try:
                await transfer.deliver(path)
            except OSError as exc:
                self.failed(tr("Could not download it", "下载失败", "ダウンロードできません"), exc)
                return
            where = tr(f"Downloading {path.name}", f"正在下载 {path.name}", f"{path.name} をダウンロード中")
        else:
            where = str(path)
        self.notify("success", title, f"{where}\n{detail}" if detail else where)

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
        self._remember_folder(path)
        await self.saved(tr("Picture saved", "截图已保存", "画像を保存しました"), path)

    def notify(self, kind: str, title: str, content: str = "", action: str = "", on_action=None, *, long: bool = False) -> None:
        above = Size.NAV_BAR if self.state.layout.compact and not self.state.immersive else None
        notice(self.page, kind, title, content, action, on_action, duration_ms=10000 if on_action or long else 4000, above=above)

    def failed(self, title: str, exc: Exception) -> None:
        _log.warning("%s: %s", title, exc, exc_info=not isinstance(exc, REFUSED))
        self.notify("error", title, str(exc) or type(exc).__name__)

    async def attempt(self, title: str, work):
        """What ``work`` gives, or None after its error was shown or it was cancelled."""
        try:
            return await work
        except InterruptedError:
            return None
        except REFUSED as exc:
            self.failed(title, exc)
            return None

    def try_now(self, title: str, action, *args):
        """``attempt`` for something quick."""
        try:
            return action(*args)
        except REFUSED as exc:
            self.failed(title, exc)
            return None

    # ── runtimes ─────────────────────────────────────────────────────────────

    async def refresh_runtimes(self) -> None:
        self.state.runtimes = await asyncio.to_thread(runtimes.status)
        if self.library.library is not None:
            self.library.request_thumbnails()

    async def set_up_live2d(self) -> None:
        """flet-anim's dialog: the user reads and accepts the agreements, then the bridge is built."""
        if edition.in_browser():
            from .components.live2d_setup import set_up

            ready = await self.attempt(tr("Live2D could not be set up", "无法启用 Live2D", "Live2D を有効化できません"), set_up(self.page))
        else:
            ready = await anim.setup_live2d(self.page, language="zh" if current_language() == "zh" else "en")
        await self.refresh_runtimes()
        if ready and self.viewer.state.needs_live2d:
            await self.viewer.reopen()

    async def remove_live2d(self) -> None:
        """The browser edition's copy of the user's Cubism Core, and their consent."""
        from ..wasm import live2d

        live2d.forget()
        await self.refresh_runtimes()

    # ── the keyboard ─────────────────────────────────────────────────────────

    def on_key(self, event: ft.KeyboardEvent) -> None:
        pressed = shortcuts.spell(event.key, shift=event.shift, ctrl=event.ctrl, alt=event.alt, meta=event.meta)
        if self.key_catcher is not None:
            self.key_catcher(pressed)
        elif dialog_open(self.page):
            return
        elif self.state.destination == routes.EDITOR:
            self.editing.on_key(pressed)
        elif self.state.destination == routes.VIEWER:
            self.viewing.on_key(pressed)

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

    def set_theme_mode(self, mode: str) -> None:
        app_config.set("theme_mode", mode)
        self.state.theme_mode = mode
        self.apply_theme()

    def set_language(self, language: str) -> None:
        app_config.set("language", language)
        self.state.language = language
        self.apply_theme()  # the CJK font order follows the language

    def set_text_scale(self, scale: float) -> None:
        app_config.set("text_scale", scale)
        set_text_scale(scale)
        self.state.settings_revision += 1
        self.apply_theme()

    def set_setting(self, key: str, value) -> None:
        """A preference that is read where it is used."""
        app_config.set(key, value)
        self.state.settings_revision += 1

    def show_panel(self, on: bool) -> None:
        app_config.set("panel_open", on)
        self.state.panel_open = on

    def set_backdrop(self, backdrop: str, color: str = "") -> None:
        """What the model stands on, in the preview and the editor."""
        app_config.set("backdrop", backdrop)
        if color:
            app_config.set("backdrop_color", color)
        self.viewer.state.backdrop = self.editor.state.backdrop = backdrop
        self.state.settings_revision += 1

    def set_output_root(self, folder: str) -> None:
        """Where results go unless a page says otherwise."""
        self.set_setting("output_root", folder.strip())
        root = SettingsManager()
        self.extract.set_output(results_dir("extracted"))
        self.tools.follow_output(root)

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
        if not edition.remote():
            self.page.window.brightness = ft.Brightness.DARK if mode == "dark" else ft.Brightness.LIGHT
        self.page.update()
