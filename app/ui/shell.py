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
from ..core import animation_render, runtimes
from ..core.animation_render import safe_name
from ..core.models import IMAGE
from ..core.results import results_dir
from ..i18n import current_language, tr
from ..presentation import shortcuts
from ..studio.animation_export import SUFFIXES, write_animation
from ..studio.settings_manager import SettingsManager
from . import routes
from .editing import Editing
from .layout import LayoutState
from .services import desktop, own_client, pickers, transfer
from .services.dialogs import confirm, dialog_open, dismiss_dialog
from .services.notify import notice
from .stores.app_state import AppState, forget_shell
from .stores.audio import PreviewAudio
from .stores.cast import Trial
from .stores.desktop import MOST, DesktopStore
from .stores.editor import EditorStore
from .stores.extract import ExtractStore
from .stores.jobs import REFUSED
from .stores.library import LibraryStore
from .stores.phone import PhoneStore
from .stores.resident import ResidentStore
from .stores.scene import Scenery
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
        self.audio = PreviewAudio(self)
        self.scenery = Scenery()
        self._previews = set()
        self.casts = {}  # snapshots and explicit model links for recent shots in this window
        self.library = LibraryStore(self)
        self.viewer = ViewerStore(self)
        self.viewing = Viewing(self)
        self.desktop = DesktopStore(self)
        self.resident = ResidentStore(self)
        self._quitting = False
        self.phone = PhoneStore(self)
        self.extract = ExtractStore(self)
        self.editor = EditorStore(self)
        self.editing = Editing(self)
        self.tools = ToolsStore(self)
        self.tooling = Tooling(self)
        self.key_catcher = None  # shortcut recording or keyboard navigation in the stage chooser
        self.recent_commands: tuple[str, ...] = ()
        self.typing = False  # a text field has the focus: letters are text, not shortcuts
        self._stage = routes.VIEWER  # how the stage was last used
        self._trail: list[tuple[str, str]] = []  # subpages only, never a log of main navigation
        self._visit = 0
        self.trial: Trial | None = None
        self._release_trial = None
        self._resize: asyncio.TimerHandle | None = None
        self._size = (0.0, 0.0)

    async def start(self) -> None:
        await self.refresh_runtimes()
        await self.library.start()
        at_login = await self.resident.start()
        await self.desktop.start(wait=at_login)
        if at_login and not self.resident.reopened and self.desktop.state.pets and not self.desktop.state.incomplete:
            await self.resident.hide()

    def watch_preview(self, release):
        """Keep the offscreen renderer reachable if the window closes before a dialog unmounts."""
        self._previews.add(release)

        async def finish():
            try:
                await release()
            finally:
                self._previews.discard(release)
        return finish

    async def close_previews(self):
        pending, self._previews = self._previews, set()
        for result in await asyncio.gather(*(close() for close in pending), return_exceptions=True):
            if isinstance(result, BaseException):
                _log.warning("Closing a preview failed: %s", result)

    async def close(self) -> None:
        """End the background work and the renderer, then the window."""
        if self._quitting:
            return
        self._quitting = True
        approved = False
        try:
            approved = await self.editing.leave()
        finally:
            if not approved:
                self._quitting = False
        if not approved:
            return
        await self.resident.shutdown()
        await self.phone.stop(closing=True)
        await self.close_previews()
        await self.audio.close()
        await self.editor.close()
        await self.tools.close()
        await self.desktop.shutdown()
        player = await self.viewer.close()
        try:
            await self.library.close()
        except Exception:  # never keep the window open because saving failed
            _log.exception("Closing the library failed")
        await own_client.close(self.page, player)

    async def release(self) -> None:
        """The browser tab is gone, without an answer about unsaved changes: they become a recovery point."""
        try:
            await self.close_previews()
            await self.audio.close()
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

    @property
    def stage(self) -> str:
        """The player underneath the full-page arranger."""
        return self._stage

    def _can_leave(self) -> bool:
        """Tool jobs survive navigation. A stage export still needs its player."""
        here = self.state.destination
        if here == routes.ARRANGE:
            if self.trial and self.trial.working:
                return False
            here = self._stage
        if ((here == routes.VIEWER and self.viewer.state.exporting is not None)
                or (here == routes.EDITOR and self.editor.state.busy)):
            self.notify("info", tr("Finish or cancel the current task first", "请先完成或取消当前任务", "処理の完了を待つか中止してください"))
            return False
        return True

    def select(self, destination: str, *, returning: bool = False) -> bool:
        destination = routes.parse(destination)
        here = self.state.destination
        if destination == routes.ARRANGE:
            return self.arrange()
        if not self._can_leave():
            return False
        if here == routes.ARRANGE:
            self._finish_arrangement(resume=destination == self._stage)
            here = self._stage
        if here == routes.VIEWER and destination != here:
            self.viewer.remember()
        if not returning:
            if destination in routes.SECONDARY or (destination in routes.STAGE and here in (*routes.SECONDARY, routes.TOOLS)):
                detail = self.tools.state.tool if here == routes.TOOL else self.extract.state.source if here == routes.EXTRACT else ""
                self._trail.append((here, detail))
            elif destination not in routes.STAGE or here not in routes.STAGE:
                self._trail.clear()
        if destination in routes.STAGE:
            self._stage = destination
        elif destination != routes.LIBRARY:
            self.state.placing = False
        self.state.returning = bool(destination in routes.STAGE and self._trail)
        self.state.immersive = False
        self._visit += 1
        self.state.destination = destination
        return True

    def enter(self, entry: str) -> None:
        """A primary destination starts a new path. The stage remembers its player."""
        if entry == routes.VIEWER and self.state.destination == routes.ARRANGE:
            self.go_back()
            return
        if self.select(self._stage if entry == routes.VIEWER else entry, returning=True):
            self._trail.clear()
            self.state.placing = self.state.returning = False

    @property
    def nested(self) -> bool:
        return self.state.destination in (*routes.SECONDARY, routes.ARRANGE) or self.state.returning or self.state.placing

    def system_back(self) -> None:
        """Do not navigate underneath an open confirmation or a shortcut recorder."""
        if self.key_catcher is not None or dialog_open(self.page):
            return
        if self.state.immersive:
            self.state.immersive = False
        elif self.nested:
            self.go_back()

    def go_back(self) -> None:
        if self.state.destination == routes.ARRANGE:
            self.select(self._stage, returning=True)
        elif self.state.placing:
            self.enter(routes.DESKTOP)
        elif self._trail:
            destination, detail = self._trail.pop()
            if not self.select(destination, returning=True):
                self._trail.append((destination, detail))
            elif destination == routes.TOOL:
                self.tools.show(detail)
            elif destination == routes.EXTRACT:
                self.extract.set_source(detail)
        else:
            self.enter(routes.TOOLS if self.state.destination in routes.SECONDARY else routes.LIBRARY)

    def show_tool(self, tool: str) -> None:
        if self.state.destination == routes.TOOL and self.tools.state.tool == tool:
            return
        if self.select(routes.TOOL):
            self.tools.show(tool)

    def show_extract(self, source: str) -> None:
        if self.state.destination == routes.EXTRACT and self.extract.state.source == source:
            return
        if self.select(routes.EXTRACT):
            self.extract.set_source(source)

    def choose_desktop_model(self) -> None:
        if routes.has_desktop() and len(self.desktop.state.pets) < MOST and self.select(routes.LIBRARY):
            self.state.placing = True

    async def place_model(self, mode: str = "wallpaper") -> None:
        """Only a successful placement from this preview should take the user to its controls."""
        player, visit = self.viewer.player, self._visit
        number = await self.desktop.put(mode)
        if (number is not None and visit == self._visit and player is self.viewer.player
                and self.state.destination == routes.VIEWER):
            self.enter(routes.DESKTOP)

    def arrange(self, mode: str = "cast") -> bool:
        if not self._can_leave():
            return False
        editor = self._stage == routes.EDITOR
        store = self.editor if editor else self.viewer
        if (self.trial is None and store.player is not None and store.state.phase == READY
                and store.state.kind != IMAGE and (not editor or store.doc)):
            try:
                self.trial = Trial(store, editor=editor)
            except REFUSED as exc:
                self.failed(tr("Could not arrange this model", "无法编排此模型", "モデルを配置できません"), exc)
                return False
            self._release_trial = self.watch_preview(self.trial.close)
            self.state.arrangement_id += 1
        self.state.immersive = False
        self._visit += 1
        self.state.arranging = mode if self.trial else ""
        self.state.destination = routes.ARRANGE
        return True

    def _finish_arrangement(self, *, resume: bool) -> None:
        trial, self.trial = self.trial, None
        if trial:
            try:
                trial.finish(resume=resume or trial.doc is None)
            finally:
                self.page.run_task(self._release_trial)
                self._release_trial = None
            if trial.doc and resume:
                self.editor.request_refit()

    async def open_model(self, path: str | Path) -> None:
        """Show anything; a PSD that was exported from a model goes to where it can be written back."""
        if self.tools.psd.recognizes(Path(path)):
            self.tools.psd.add([path])
            self.show_tool(PSD)
            return
        if self.select(routes.VIEWER):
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
        viewer, player = self.viewer, self.viewer.player

        async def write(target):
            if viewer.player is not player:
                return None
            return await viewer.export(target, options, keep_view=keep_view)

        await self.write_animation(safe_name(viewer.state.name), options, write)

    def _source_warning(self) -> None:
        self.notify("error", tr("Choose another name", "请另选文件名", "別のファイル名を選んでください"),
                    tr("This file belongs to the model. Exporting here would replace it.",
                       "该文件是模型使用的素材，不能用导出结果覆盖。", "モデルが使用するファイルは上書きできません。"))

    async def _export_file(self, title: str, name: str, suffix: str) -> Path | None:
        picked = await pickers.pick_save(title, name + suffix, app_config.get("export_dir"))
        if not picked:
            return None
        path = Path(picked)
        if path.suffix.lower() == suffix:
            return path
        # Do not silently remove a timestamp such as "take 1.250". The native
        # picker could not have confirmed a collision at this different path.
        path = Path(f"{path}{suffix}")
        if (path.exists() or path.is_symlink()) and not await confirm(
                self.page, tr("Replace this file?", "替换已有文件？", "ファイルを置き換えますか？"), str(path),
                confirm_label=tr("Replace", "替换", "置き換える"), danger=True):
            return None
        return path

    async def write_animation(self, name: str, options, write, *, batch: bool = False) -> None:
        """Ask for the file and let ``write(target)`` make it; it gives None when it was cancelled."""
        suffix = "" if batch else SUFFIXES[options.format]
        still = options.format == "pose"
        title = (tr("Export current pose", "导出当前姿态", "現在のポーズを書き出す") if still else
                 tr("Export animation", "导出动画", "アニメーションを書き出す"))
        if batch:
            title = tr("Batch export", "批量导出动作", "一括書き出し")
        if suffix:
            target = await self._export_file(title, name, suffix)
        else:  # a folder of pictures
            folder = await pickers.pick_target(title)
            ending = "animations" if batch else "sheet" if options.format == "sheet" else "frames"
            target = Path(folder) / f"{name}_{ending}" if folder else None
        if not target:
            return
        try:
            written = await write(target)
        except animation_render.EmptyPoseError:
            self.notify("warning", tr("The pose is empty", "姿态画面为空", "ポーズが空です"),
                        tr("Check the view and hidden parts before cropping.", "请检查视角与隐藏的部件，再裁去透明边距。",
                           "表示位置と非表示のパーツを確認してから余白を取り除いてください。"))
            return
        except animation_render.SourceFileError:
            self._source_warning()
            return
        except Exception as exc:
            _log.exception("Could not export %s", target)
            self.notify("error", tr("Export failed", "导出失败", "書き出しに失敗しました"), str(exc))
            return
        if written is not None:
            self._remember_folder(written)
            message = (tr("Pose exported", "姿态已导出", "ポーズを書き出しました") if still else
                       tr("Animation exported", "动画已导出", "アニメーションを書き出しました"))
            await self.saved(message, written)

    def _remember_folder(self, written: Path) -> None:
        if not edition.remote():
            app_config.set("export_dir", str(written.parent))

    async def pick_folder(self) -> None:
        if not self.library.available():
            return
        folder = await pickers.pick_folder(tr("Add a model folder", "添加模型文件夹", "モデルフォルダーを追加"), keep=True)
        if folder:
            await self.library.add_folder(folder)

    async def copy_models(self, folder: bool = False) -> None:
        if edition.remote() or not self.library.available():
            return
        if folder:
            path = await pickers.pick_folder(tr("Copy models from folder", "选择要复制入库的模型文件夹", "コピー元のフォルダーを選択"))
        else:
            path = await pickers.pick_source(tr("Copy model or package to library", "选择模型、ZIP 或资源包", "モデル・ZIP・パッケージを選択"))
        if path:
            await self.library.copy_models(path)

    async def edit_model(self, entry) -> None:
        from .components.model_details import edit_details

        await edit_details(self, entry)

    async def relink_folder(self, folder_id: int) -> None:
        if edition.remote():
            return
        new = await pickers.pick_folder(tr("Select the moved folder", "选择原文件夹的新位置", "移動先のフォルダーを選択"))
        if new:
            await self.library.relink(folder_id, new)

    async def remove_folder(self, folder: str) -> None:
        store = self.library
        root = next((r for r in store.state.roots if r.path == folder), None)
        if root is None:
            return
        if root.storage == "linked" and not await confirm(
                self.page, tr("Remove this folder?", "移出这个文件夹？", "フォルダーを外しますか？"), folder,
                informative=tr("The files stay where they are. Their history, favorites and presets will be removed. Use Relink if the folder moved.",
                               "原文件保留，库中的收藏、历史和预设会移除。若只移动了文件夹，请改用重新定位。",
                               "元ファイルは残りますが、履歴・お気に入り・プリセットは削除されます。移動後は再指定を使ってください。"),
                confirm_label=tr("Remove", "移出", "外す"), danger=True):
            return
        if store.received(folder) and not await confirm(
                self.page, tr("Delete these models?", "删除这些模型？", "これらのモデルを削除しますか？"), Path(folder).name,
                informative=tr("Your own copy is not touched.", "你自己电脑里的原文件不受影响。", "お手元のファイルには影響しません。"),
                confirm_label=tr("Delete", "删除", "削除"), danger=True):
            return
        await store.remove_folder(folder)
        if root.storage == "managed":
            self.notify("info", tr("Copy archived", "副本已归档", "コピーをアーカイブしました"), root.label,
                        tr("Undo", "撤销", "元に戻す"), lambda: self.page.run_task(store.unarchive, root.id))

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
                if not await transfer.deliver(path):
                    return
            except OSError as exc:
                self.failed(tr("Could not download it", "下载失败", "ダウンロードできません"), exc)
                return
            where = path.name if edition.android() else tr(f"Downloading {path.name}", f"正在下载 {path.name}", f"{path.name} をダウンロード中")
        else:
            where = str(path)
        self.notify("success", title, f"{where}\n{detail}" if detail else where)

    async def save_picture(self) -> None:
        state, player = self.viewer.state, self.viewer.player
        if state.phase != READY or player is None:
            return
        name = safe_name(state.name)
        origin = state.origin if state.edited else ""
        try:
            scene, visible = self.scenery.layout, self.scenery.visible
            image = await self.viewer.picture()
            path = await self._export_file(tr("Save picture", "保存截图", "画像を保存"), name, ".png")
            if not path:
                return
            await animation_render.protect_source(player, path, "pose", origin=origin)
            scene.protect(path)
            if visible and scene.active:
                def compose(still):
                    return scene.prepare(still.size).render(still)

                image = await asyncio.to_thread(compose, image)
            await asyncio.to_thread(write_animation, [image], path, "pose", 1)
        except animation_render.SourceFileError:
            self._source_warning()
            return
        except Exception as exc:
            _log.exception("Could not save the picture of %s", name)
            self.notify("error", tr("Could not save the picture", "截图保存失败", "画像を保存できませんでした"), str(exc))
            return
        self._remember_folder(path)
        await self.saved(tr("Picture saved", "截图已保存", "画像を保存しました"), path)

    def dismiss_dialog(self) -> None:
        dismiss_dialog(self.page)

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
        """Install a user-supplied Web Core or set up a source installation."""
        title = tr("Live2D could not be set up", "无法启用 Live2D", "Live2D を有効化できません")
        if edition.in_browser():
            from .components.live2d_setup import set_up

            ready = await self.attempt(title, set_up(self.page))
        elif not edition.remote():
            ready = await self.attempt(title, anim.setup_live2d(self.page, language="zh" if current_language() == "zh" else "en"))
        else:
            return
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
        elif pressed == "Escape" and not self.state.immersive and not self.typing and self.nested:
            self.go_back()
        elif (self.state.destination in (routes.VIEWER, routes.EDITOR)
              and shortcuts.find(pressed, app_config.get("shortcuts")) == "commands"):
            from .components.command_palette import show

            show(self)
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
        self.viewer.refresh_titles()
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
        if key == "render_fps":
            self.desktop.power(fullscreen=self.desktop.state.fullscreen, on_battery=self.desktop.state.on_battery)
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
