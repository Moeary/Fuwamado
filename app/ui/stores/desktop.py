"""Models that stand on the desktop, each in a small transparent window of its own.

flet-anim draws the window (``flet_anim.pet``).  A pet is a copy of the
preview's player, so the preview goes on, and it ends with the app.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import sys
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import flet as ft
import flet_anim as anim

from ... import edition
from ...bootstrap import temp_dir
from ...config import app_config
from ...core.models import IMAGE, LIVE2D
from ...core.reactions import Dispatcher
from ...i18n import tr
from ...presentation.desktop_map import Box
from ...presentation.playback import PLAY_MODES, resolve_playlist
from ..services.desktop import displays, workarea
from ..services.pictures import export_preview
from . import desktop_layout
from .desktop_layout import Layer
from .viewer import READY, react

_log = logging.getLogger(__name__)

HEIGHT = 480  # of the window; the wheel changes it
WIDTHS = (160, 800)
ROOM = 1.3  # beside the figure, for arms and hair that move
MEASURE_ZOOM = 0.65  # see beyond the setup pose before measuring the first frame
FILL = 0.76  # leave room for vertical motion as well as moving arms
UNSEEN = 0.01  # while its size is being fitted: a hidden window draws no more frames
MOST = 6  # every one is a renderer and a window
MODES = (anim.PetMode.FLOATING, anim.PetMode.DESKTOP, anim.PetMode.WALLPAPER)


@dataclass(frozen=True)
class Pet:
    number: int
    name: str
    visible: bool = True
    paused: bool = False
    click_through: bool = False
    opacity: float = 1.0
    mode: str = "floating"
    scale: float = 1.0
    mirror: bool = False
    frame: Box | None = None
    area: Box | None = None
    speed: float = 1.
    actions: tuple[tuple[int, str], ...] = ()
    motion: int | None = None
    play_mode: str = "repeat"
    playlist: tuple[int, ...] = ()

    @classmethod
    def read(cls, number: int, name: str, window: anim.DesktopPet, layer: Layer) -> Pet:
        settings = window.settings
        frame = Box(settings.x, settings.y, *window.size) if settings.x is not None and settings.y is not None else None
        actions = tuple(getattr(window.player, "actions", ()))
        current = desktop_layout.current_action(layer.playback, actions)
        return cls(number, name, visible=settings.visible, paused=window.player.paused, click_through=settings.click_through,
                   opacity=settings.opacity, mode=str(settings.mode), scale=settings.scale, mirror=settings.mirror,
                   frame=frame, area=workarea(window), speed=layer.playback.get("speed", 1.),
                   actions=tuple((a.index, a.label) for a in actions), motion=current.index if current else None,
                   play_mode=layer.playback.get("mode", "repeat"),
                   playlist=resolve_playlist(layer.playback.get("playlist"), actions))


@dataclass
class _Pending:
    number: int
    pet: anim.DesktopPet
    layer: Layer
    portrait: bytes | None
    changes: dict


@ft.observable
@dataclass
class DesktopState:
    pets: tuple[Pet, ...] = ()
    opening: bool = False
    selected: int = 0
    saved: int = 0
    automatic: bool = False
    layout_name: str = ""
    layouts: tuple[tuple[str, int], ...] = ()
    incomplete: bool = False
    all_hidden: bool = False
    all_paused: bool = False
    fullscreen: bool = False
    on_battery: bool = False
    screens: tuple[Box, ...] = ()

    @property
    def suspended(self):
        return self.all_paused or self.fullscreen


def _figure(image) -> tuple[int, int, int, int] | None:
    """Left, top, right and bottom of what is not transparent."""
    return image.getchannel("A").point(lambda a: 255 if a > 16 else 0).getbbox()


def _framing(size, box) -> tuple[float, float, float]:
    """Center the measured pose once, without tracking the figure as it moves."""
    if box is None:
        return 1.0, 0.0, 0.0
    width, height = size
    left, top, right, bottom = box
    magnification = min(width * FILL / (right - left), height * FILL / (bottom - top), 100 / MEASURE_ZOOM)
    # Offsets use the measured picture. Only the absolute zoom includes the measurement scale.
    x = (1 - (left + right) / width) * magnification
    y = ((top + bottom) / height - 1) * magnification
    return MEASURE_ZOOM * magnification, x, y


class DesktopStore:
    def __init__(self, shell):
        self.shell = shell
        self.state = DesktopState()
        self._windows: dict[int, anim.DesktopPet] = {}
        self._layers: dict[int, Layer] = {}
        self.portraits: dict[int, bytes] = {}
        self._last = 0
        self._closing = False
        self._visibility = asyncio.Lock()
        self._hidden: set[int] = set()
        self._paused: set[int] = set()
        self._switch_prompt: asyncio.Task[bool] | None = None
        self._opened = asyncio.Event()
        self._opened.set()

    def offered(self) -> bool:
        """For the model in the preview; a browser has no desktop to put it on."""
        return not edition.remote() and self.shell.viewer.state.kind not in ("", IMAGE)

    async def put(self, mode: str = "floating") -> int | None:
        from flet_anim.pet import summon

        viewer, state = self.shell.viewer, self.state
        if self._closing or not self.offered() or viewer.state.phase != READY or viewer.player is None or state.opening:
            return
        if mode not in MODES:
            raise ValueError(f"Unsupported desktop mode: {mode}")
        if len(state.pets) >= MOST:
            self.shell.notify("info", tr("The desktop is full", "桌面上的模型已满", "これ以上は置けません"),
                              tr(f"Up to {MOST} models at a time.", f"最多同时放置 {MOST} 个。", f"同時に {MOST} 体までです。"))
            return
        self._opened.clear()
        state.opening = True
        files = pet = None
        placed = False
        try:
            self._last += 1
            number, name, gaze = self._last, viewer.state.name, "follow_pointer" in viewer.state.effects
            actions, clicks = viewer.state.actions, "react_to_clicks" in viewer.state.effects
            player = viewer.player
            source = Path(viewer.state.path)
            dispatcher = Dispatcher(viewer.reactions.profile)
            box = await asyncio.to_thread(_figure, await player.capture())
            if self._closing or player is not viewer.player:
                return
            options = {"width": HEIGHT, "height": HEIGHT}
            if box is not None:
                shape = (box[2] - box[0]) / (box[3] - box[1])
                options["width"] = round(min(WIDTHS[1], max(WIDTHS[0], HEIGHT * shape * ROOM)))
            if viewer.state.temporary or viewer.state.edited:  # these files go when the preview shows something else
                files = await asyncio.to_thread(self._own_files, source.parent)
                if self._closing or player is not viewer.player:
                    return
                options["src"] = files / source.name
                if viewer.state.kind != LIVE2D and (atlas := player.clone()._options.get("atlas")):
                    options["atlas"] = [files / Path(a).name for a in ([atlas] if isinstance(atlas, str | Path) else atlas)]
            if viewer.state.kind == LIVE2D:
                options["mouse_tracking"] = gaze
            layer = Layer.from_stage(self.shell.library.library, viewer, options["width"])

            def hit(event):
                if clicks:
                    action = next((a.index for a in actions if a.motion == layer.playback.get("motion")), None)
                    react(copy, actions, action, event.data, dispatcher)

            copy = player.clone(pixel_ratio=max(2.0, app_config.get("render_scale")), alignment=ft.Alignment.CENTER, on_hit=hit, **options)
            viewer.dress(copy)
            copy.set_view(MEASURE_ZOOM)
            pet = await summon(copy, mode=mode, page=self.shell.page, opacity=UNSEEN, on_close=lambda p: self._closed(number, p, files))
            self._bind_playback(number, pet, layer)
            portrait = await self._fit(copy)
            await self._reveal(number, pet, dict(visible=True, opacity=1.0, **self._placement(pet)))
            if self._closing or pet.closed:
                return
            self._register(_Pending(number, pet, layer, portrait, {}), Pet.read(number, name, pet, layer))
            placed = True
        except Exception as exc:
            _log.warning("Could not put a model on the desktop: %s", exc, exc_info=True)
            self.shell.notify("error", tr("Could not put it on the desktop", "无法放到桌面", "デスクトップに置けません"), str(exc))
            return
        finally:
            try:
                if not placed:
                    if pet is not None:
                        await self._close_windows([pet])
                    if files is not None:
                        shutil.rmtree(files, ignore_errors=True)
            finally:
                state.opening = False
                self._opened.set()
        if mode == "wallpaper":
            self.shell.notify("success", tr(f"{name} is on the wallpaper", f"{name} 已在壁纸层播放", f"{name} を壁紙に表示しました"),
                              tr("Move it or put it away on the Desktop page.", "可在「桌面」中移动或收回。",
                                 "「デスクトップ」で移動・解除できます。"))
            return number
        self.shell.notify("success", tr(f"{name} is on the desktop", f"{name} 已在桌面上", f"{name} をデスクトップに置きました"),
                          tr("Drag to move, wheel to resize, right-click to put it away.", "拖动可移动，滚轮调整大小，右键收回。",
                             "ドラッグで移動、ホイールで拡大縮小、右クリックで片付けます。"))
        return number

    @staticmethod
    def _own_files(folder: Path) -> Path:
        target = temp_dir() / f"desktop-{uuid.uuid4().hex}"
        try:
            shutil.copytree(folder, target)
        except OSError:
            shutil.rmtree(target, ignore_errors=True)
            raise
        return target

    def _placement(self, pet: anim.DesktopPet) -> dict[str, int]:
        """Use flet-anim's side-by-side placement, including negative monitor coordinates."""
        from flet_anim.pet import CORNER_MARGIN, beside

        occupied = []
        for window in self._windows.values():
            settings = window.settings
            if settings.visible and settings.x is not None and settings.y is not None:
                occupied.append((settings.x, settings.y, settings.x + window.size[0], settings.y + window.size[1]))
        x, y = pet.settings.x, pet.settings.y
        if not occupied or x is None or y is None:
            return {}
        bounds = getattr(pet._surface, "workarea", None) or (min(0, x), min(0, y), x + pet.size[0] + CORNER_MARGIN, y + pet.size[1] + CORNER_MARGIN)
        x, y = beside(bounds, occupied, pet.size)
        return {"x": x, "y": y}

    @staticmethod
    async def _fit(player: anim.Spine | anim.Live2D) -> bytes | None:
        """Use the first frame acknowledged by summon without seeking or pausing the animation."""
        image = await player.capture()
        box = await asyncio.to_thread(_figure, image)
        player.set_view(*_framing(image.size, box))
        await player.flush(timeout=10)
        # Reuse the measured pose. The manager must not start another live renderer per window.
        if box:
            return await asyncio.to_thread(export_preview, image.crop(box), HEIGHT)
        return None

    def _closed(self, number: int, pet, files: Path | None) -> None:
        self._paused.discard(number)
        self._hidden.discard(number)
        if not self._hidden and not self.state.opening:
            self.state.all_hidden = False
        self._windows.pop(number, None)
        self._layers.pop(number, None)
        self.portraits.pop(number, None)
        gone = next((p for p in self.state.pets if p.number == number), None)
        self.state.pets = tuple(p for p in self.state.pets if p.number != number)
        if not self.state.pets and not self.state.opening:
            self.state.all_paused = self.state.all_hidden = False
        if number == self.state.selected:
            self.state.selected = self.state.pets[-1].number if self.state.pets else 0
        if files is not None:
            shutil.rmtree(files, ignore_errors=True)
        if gone is not None and pet.last_error:
            self.state.incomplete = bool(self.state.saved)
            self.shell.notify("error", tr(f"{gone.name} left the desktop", f"{gone.name} 已从桌面退出", f"{gone.name} が終了しました"), pet.last_error)

    # ── the saved layout ─────────────────────────────────────────────────────

    async def start(self, *, wait=False) -> None:
        if edition.remote() or not self.shell.library.library:
            return
        self.state.automatic = app_config.get("restore_desktop")
        await self._read_layouts()
        if self.state.automatic and self.state.saved and not self.shell.resident.state.other_manager:
            if wait:
                await self.restore_layout()
            else:
                self.shell.page.run_task(self.restore_layout)

    async def _read_layouts(self):
        name, layouts = await asyncio.to_thread(self.shell.library.library.layouts)
        self.state.layout_name, self.state.layouts = name, layouts
        self.state.saved = dict(layouts).get(name, 0)

    def automatic(self, value: bool) -> None:
        self.state.automatic = value
        app_config.set("restore_desktop", value)

    def use_copies(self, moves) -> None:
        """The next save of an already playing layout must keep a confirmed migration."""
        for n, layer in self._layers.items():
            for move in moves:
                if ((layer.model_id and layer.model_id == move.old_id)
                        or (layer.source and Path(layer.source) == move.original)):
                    self._layers[n] = replace(layer, model_id=move.new_id, source=str(move.copy))
                    break

    async def save_as(self):
        from ..services.dialogs import prompt_text

        def check(text):
            text = text.strip()
            if not text or len(text) > 48 or any(ord(c) < 32 for c in text):
                return tr("Enter 1–48 characters.", "请输入 1 至 48 个字符。", "1～48文字で入力してください。")
            if any(name.casefold() == text.casefold() for name, _ in self.state.layouts):
                return tr("Choose another name.", "此名称已存在，请换一个。", "別の名前を選んでください。")
            return ""

        name = await prompt_text(self.shell.page, tr("Save a new layout", "另存桌面布局", "別の配置として保存"),
                                 tr("Layout name", "布局名称", "配置名"), confirm_label=tr("Save", "保存", "保存"), validate=check)
        if name:
            await self.save_layout(name.strip())

    async def save_layout(self, new_name=None) -> None:
        from ..services.dialogs import confirm

        state, db = self.state, self.shell.library.library
        if edition.remote() or self._closing or state.opening or not self._windows or not db:
            return
        if any(not layer.source and layer.model_id is None for layer in self._layers.values()):
            self.shell.notify("warning", tr("Save the model first", "请先保存模型", "先にモデルを保存してください"),
                              tr("Copy temporary models to the library or save edits, then place the saved models.",
                                 "请将临时模型复制入库，或保存编辑结果，然后用已保存的模型重新放置。",
                                 "一時モデルをライブラリにコピーするか編集を保存し、そのモデルを配置してください。"))
            return
        if new_name is None and state.incomplete and not await confirm(
            self.shell.page, tr("Replace the incomplete layout?", "覆盖未完整恢复的布局？", "一部未復元の配置を上書きしますか？"),
            tr("Missing models will no longer be in it. Save as a new layout to keep the original.",
               "未能恢复的模型将从该布局中移除。另存布局可以保留原配置。",
               "復元できなかったモデルは配置から外れます。別名保存なら元の配置を残せます。"),
            confirm_label=tr("Replace", "覆盖", "上書き"), danger=True):
            return
        if not self._windows or self._closing or state.opening:
            return
        try:
            rows = [self._layers[n].snapshot(db, pet, temporarily_hidden=n in self._hidden,
                                             temporarily_paused=n in self._paused) for n, pet in self._windows.items()]
            await asyncio.to_thread(db.save_desktop, rows, new_name or state.layout_name, create=new_name is not None)
            await self._read_layouts()
        except Exception as exc:
            self.shell.failed(tr("Could not save the desktop", "无法保存桌面布局", "配置を保存できません"), exc)
            return
        state.incomplete = False
        self.shell.notify("success", tr("Desktop layout saved", "桌面布局已保存", "配置を保存しました"))

    async def forget_layout(self) -> None:
        from ..services.dialogs import confirm

        if self.state.opening or not self.state.saved or edition.remote():
            return
        if await confirm(self.shell.page, tr("Forget this layout?", "清除已保存的布局？", "配置を削除しますか？"),
                         tr("Your model files and open windows will stay.", "保留模型文件和当前窗口。", "モデルと開いているウィンドウは残ります。"),
                         confirm_label=tr("Clear", "清除", "削除"), danger=True):
            try:
                await asyncio.to_thread(self.shell.library.library.save_desktop, (), self.state.layout_name)
                await self._read_layouts()
                self.state.incomplete = bool(self.state.saved and self.state.pets)
                self.automatic(False)
            except Exception as exc:
                self.shell.failed(tr("Could not clear this layout", "无法清除布局", "配置を削除できません"), exc)

    def _bind_playback(self, number, pet, layer):
        player, data = pet.player, layer.playback
        if not getattr(player, "actions", ()):
            return

        def complete(event):
            if self._closing or pet.closed or event.control is not player:
                return
            if self.state.suspended and self._windows.get(number) is pet and number not in self._paused:
                return
            try:
                desktop_layout.advance(player, data, event=event.data)
                if self.state.suspended and self._windows.get(number) is pet:
                    self._power(number, pet)
            except Exception as exc:
                self.shell.failed(tr("Could not advance playback", "无法播放下一动作", "次の動作を再生できません"), exc)
            if self._windows.get(number) is pet:
                self._refresh_card(number)

        player.subscribe("complete", complete)
        desktop_layout.set_transport(player, data, reset=True)

    def _refresh_card(self, number):
        if number in self._windows:
            self.state.pets = tuple(Pet.read(number, p.name, self._windows[number], self._layers[number])
                                    if p.number == number else p for p in self.state.pets)

    def _register(self, item: _Pending, card: Pet):
        n = item.number
        self._layers[n] = item.layer
        self._windows[n] = item.pet
        if item.portrait:
            self.portraits[n] = item.portrait
        self.state.selected = n
        self.state.pets = (*self.state.pets, card)
        self._sync_menu(item.pet)
        self._power(n, item.pet)
        self._refresh_card(n)

    def _sync_menu(self, pet):
        if sys.platform == "darwin" and pet.settings.mode == "wallpaper" and self.shell.resident.state.status.tray:
            from ..services.wallpaper import manage_menu

            manage_menu(True)

    async def _reveal(self, number, pet, changes):
        hidden = self.state.all_hidden and changes.get("visible", True)
        await pet.configure(**(dict(changes, visible=False) if hidden else changes))
        if hidden and not pet.closed:
            self._hidden.add(number)

    async def _restore_one(self, path, raw, *, prepared=None, quick=False, pending=None):
        from flet_anim.pet import summon

        settings, model, palette = prepared or await asyncio.to_thread(desktop_layout.prepare, path, raw)
        if self._closing:
            return
        playback = raw["playback"]
        if item := self.shell.library.entry(path):
            playback["name"] = item.title
        if settings.x is not None and self.state.screens:
            size = settings.size((playback.get("width", HEIGHT), HEIGHT))
            if not Box(settings.x, settings.y, *size).reachable(self.state.screens):
                settings = replace(settings, x=None, y=None)
                quick = True
        self._last += 1
        number = self._last
        player = desktop_layout.make_player(model, palette, playback, HEIGHT)
        player.set_view(MEASURE_ZOOM)
        opts = asdict(settings)
        visible, opacity = opts.pop("visible"), opts.pop("opacity")
        pet = await summon(player, **opts, page=self.shell.page, opacity=UNSEEN,
                           on_close=lambda p: self._closed(number, p, None))
        kept = False
        try:
            layer = Layer(self.shell.library.library.model_id(path), path, playback)
            desktop_layout.after_first_frame(player, playback, model)
            self._bind_playback(number, pet, layer)
            portrait = await self._fit(player)
            if raw.get("paused"):
                pet.pause()
            if self._closing or pet.closed:
                return
            changes = dict(visible=visible, opacity=opacity, **(self._placement(pet) if quick else {}))
            item = _Pending(number, pet, layer, portrait, changes)
            if pending is not None:
                await pet.configure(visible=False)
                pending.append(item)
            else:
                await self._reveal(number, pet, changes)
                if self._closing or pet.closed:
                    return
                self._register(item, Pet.read(number, playback["name"], pet, layer))
            kept = True
            return number
        finally:
            if not kept:
                await self._close_windows([pet])

    async def _switch(self, db, chosen, layers, prepared):
        """Keep even unsaved and temporary windows alive until every replacement rendered and mapped."""
        pending: list[_Pending] = []
        old = tuple(self._windows.values())
        previous = self.state.layout_name
        selected = False
        try:
            for i, (path, raw) in enumerate(layers):
                if not await self._restore_one(path, raw, prepared=prepared[i], pending=pending):
                    if self._closing:
                        return
                    raise RuntimeError("A desktop window closed while loading")
            for item in pending:
                if self._closing:
                    return
                await self._reveal(item.number, item.pet, item.changes)
            cards = [Pet.read(item.number, item.layer.playback["name"], item.pet, item.layer) for item in pending]
            if chosen != previous:
                await asyncio.to_thread(db.select_desktop, chosen)
                selected = True
            if self._closing or any(item.pet.closed for item in pending):
                raise RuntimeError("A desktop window closed while switching layouts")
            for item, card in zip(pending, cards, strict=True):
                self._register(item, card)
            pending.clear()
            self.state.layout_name = chosen
            self.state.saved = len(cards)
            self.state.incomplete = False
            await self._close_windows(old)
        finally:
            if pending:
                await self._close_windows([item.pet for item in pending])
                if selected and previous in dict(self.state.layouts):
                    await asyncio.to_thread(db.select_desktop, previous)

    async def restore_layout(self, name=None) -> None:
        """Automatic restores require an empty desktop. Explicit switches preflight before closing anything."""
        from ..services.dialogs import confirm

        state = self.state
        if self._closing or edition.remote() or state.opening:
            return
        if name is None and (state.pets or not state.saved):
            return
        db = self.shell.library.library
        chosen = state.layout_name if name is None else name
        if not db or chosen not in dict(state.layouts):
            return
        self._opened.clear()
        state.opening = True
        try:
            state.screens = displays()
            layers = await asyncio.to_thread(db.desktop, chosen)
            prepared = {}
            if state.pets:
                if not layers or len(layers) > MOST or any(not path for path, _ in layers):
                    self.shell.notify("warning", tr("Some models are unavailable. The current desktop is unchanged.",
                                                     "有模型不可用，保留当前桌面。", "未接続のモデルがあります。今の配置を保持します。"))
                    return
                for i, (path, raw) in enumerate(layers):
                    prepared[i] = await asyncio.to_thread(desktop_layout.prepare, path, raw)
                if self._closing:
                    return
                self._switch_prompt = asyncio.create_task(confirm(
                    self.shell.page, tr("Switch layouts?", "切换桌面布局？", "配置を切り替えますか？"),
                    tr("Current windows will close. Unsaved changes to this layout will be lost.",
                       "会收回当前桌面模型，未保存的布局调整将丢失。", "現在のウィンドウは閉じ、未保存の変更は失われます。"),
                    confirm_label=tr("Switch", "切换", "切替")))
                try:
                    if not await self._switch_prompt or self._closing:
                        return
                except asyncio.CancelledError:
                    if self._closing:
                        return
                    raise
                finally:
                    self._switch_prompt = None
                await self._switch(db, chosen, layers, prepared)
                return
            for i, (path, raw) in enumerate(layers[:MOST]):
                if self._closing:
                    return
                if path:
                    try:
                        await self._restore_one(path, raw, prepared=prepared.get(i))
                    except Exception as exc:
                        _log.warning("Could not restore desktop layer: %s", exc, exc_info=True)
            skipped = len(layers) - len(state.pets)
            if state.pets and chosen != state.layout_name:
                await asyncio.to_thread(db.select_desktop, chosen)
                await self._read_layouts()
            state.incomplete = bool(skipped)
            if skipped and not self._closing:
                self.shell.notify("warning", tr(f"{skipped} model(s) could not be restored", f"{skipped} 个模型未能恢复",
                                                f"{skipped} 件のモデルを復元できません"),
                                  tr("Check library sources and runtimes. The saved layout is unchanged.",
                                     "请检查资源库来源和运行时。已保存的布局仍然保留。", "フォルダーとランタイムを確認してください。配置は保持されます。"))
        except Exception as exc:
            self.shell.failed(tr("Could not load this layout", "无法载入布局", "配置を読み込めません"), exc)
        finally:
            state.opening = False
            state.all_hidden = bool(self._hidden)
            self._opened.set()

    async def place_entry(self, entry, mode="wallpaper") -> None:
        """Place a library item without changing or interrupting the current Stage."""
        state = self.state
        if edition.remote() or self._closing or entry.missing or state.opening or mode not in MODES:
            return
        if len(state.pets) >= MOST:
            self.shell.notify("info", tr("The desktop is full", "桌面上的模型已满", "これ以上は置けません"))
            return
        self._opened.clear()
        state.opening = True
        try:
            raw, prepared = await asyncio.to_thread(desktop_layout.for_card, self.shell.library.library, entry, mode)
            if await self._restore_one(entry.path, raw, prepared=prepared, quick=True):
                from .. import routes

                await self.shell.library.opened(entry.path)
                self.shell.notify("success", tr("Playing on desktop", "已在桌面播放", "デスクトップで再生中"),
                                  entry.title, tr("Manage", "管理", "管理"), lambda: self.shell.select(routes.DESKTOP))
        except Exception as exc:
            self.shell.failed(tr("Could not place this model", "无法放置这个模型", "モデルを配置できません"), exc)
        finally:
            state.opening = False
            self._opened.set()

    # ── the pets that are there ──────────────────────────────────────────────

    def _power(self, number, pet):
        """Temporary holds compose. Never resume a window the user paused individually."""
        fps = app_config.get("render_fps")
        target = min(fps, 15) if self.state.on_battery else fps
        if getattr(pet.player, "fps", None) != target:
            pet.player.fps = target
        if self.state.suspended:
            if not pet.player.paused:
                self._paused.add(number)
                pet.pause()
        elif number in self._paused:
            self._paused.remove(number)
            pet.play()

    def power(self, *, fullscreen: bool, on_battery: bool):
        self.state.fullscreen, self.state.on_battery = fullscreen, on_battery
        for n, pet in self._windows.items():
            self._power(n, pet)
            self._refresh_card(n)

    def pause_all(self):
        if self._windows:
            self.state.all_paused = not self.state.all_paused
            self.power(fullscreen=self.state.fullscreen, on_battery=self.state.on_battery)

    async def hide_all(self):
        """Restore only windows hidden by the global shortcut, including after a failed show."""
        async with self._visibility:
            if self._closing or self.state.opening or not self._windows:
                return
            hide = not self.state.all_hidden
            failed = None
            for n, pet in tuple(self._windows.items()):
                if pet.closed or (not pet.settings.visible if hide else n not in self._hidden):
                    continue
                try:
                    await pet.configure(visible=not hide)
                    if hide and not pet.closed:
                        self._hidden.add(n)
                    else:
                        self._hidden.discard(n)
                except Exception as exc:
                    failed = exc
            self.state.all_hidden = bool(self._hidden)
            self.refresh()
            if failed:
                self.shell.failed(tr("Could not change visibility", "无法更改可见性", "表示を変更できません"), failed)

    def refresh(self) -> None:
        """The user may also move and resize the native windows directly."""
        screens = displays()
        if self.state.screens != screens:
            self.state.screens = screens
        pets = tuple(Pet.read(p.number, p.name, self._windows[p.number], self._layers[p.number])
                     for p in self.state.pets if p.number in self._windows)
        if self.state.pets != pets:
            self.state.pets = pets

    async def watch(self):
        """Observe wheel and native drag gestures only while the placement map is open."""
        while self._windows and not self._closing:
            if not self.state.opening:
                self.refresh()
            await asyncio.sleep(.5)

    async def configure(self, number: int, **changes) -> None:
        """Apply window options. A layer change may also change interaction rules."""
        if (pet := self._windows.get(number)) is None:
            return
        if "visible" in changes and self.state.all_hidden:
            return
        try:
            if "mode" in changes:
                if changes["mode"] not in MODES:
                    raise ValueError(f"Unsupported desktop mode: {changes['mode']}")
                changes["topmost"] = None
            await pet.configure(**changes)
            if "mode" in changes:
                self._sync_menu(pet)
        except Exception as exc:
            self.shell.failed(tr("Could not change the window", "无法调整浮窗", "ウィンドウを変更できません"), exc)
        finally:
            self.refresh()

    async def move(self, number: int, dx: int, dy: int) -> None:
        """Position a wallpaper that cannot receive drag events."""
        if (pet := self._windows.get(number)) is not None:
            x, y = pet.settings.x, pet.settings.y
            if x is not None and y is not None:
                await self.configure(number, x=x + dx, y=y + dy)

    def toggle_play(self, number: int) -> None:
        if not self.state.suspended and (pet := self._windows.get(number)) is not None:
            pet.play() if pet.player.paused else pet.pause()
            self.refresh()

    def playback(self, number: int, *, speed: float | None = None, motion: int | None = None,
                 mode: str | None = None, advance=False, toggle: int | None = None) -> None:
        """Update this independent player and its next snapshot without touching the stage."""
        if (pet := self._windows.get(number)) is None:
            return
        data = self._layers[number].playback
        try:
            if mode in PLAY_MODES:
                data["mode"] = mode
                desktop_layout.set_transport(pet.player, data)
            if toggle is not None:
                actions = tuple(pet.player.actions)
                order = resolve_playlist(data.get("playlist"), actions)
                queue = [i for i in order if i != toggle] if toggle in order else [*order, toggle]
                data["playlist"] = [actions[i].key for i in queue if 0 <= i < len(actions)]
            if motion is not None and not self.state.suspended:
                desktop_layout.play_motion(pet.player, data, motion)
            if advance and not self.state.suspended:
                desktop_layout.advance(pet.player, data)
            self._power(number, pet)
            if speed is not None and .1 <= speed <= 4:
                pet.player.speed = speed
                data["speed"] = speed
        except Exception as exc:
            self.shell.failed(tr("Could not change playback", "无法调整播放", "再生を変更できません"), exc)
        finally:
            self.refresh()

    async def recover(self, number: int) -> None:
        """Back into the corner in its first size, reachable with the mouse."""
        if (pet := self._windows.get(number)) is not None:
            try:
                await pet.recover()
            except Exception as exc:
                self.shell.failed(tr("Could not restore the window", "无法恢复浮窗", "ウィンドウを復元できません"), exc)
            finally:
                self.refresh()

    async def dismiss(self, number: int | None = None) -> None:
        """One, or all of them."""
        await self._close_windows([pet for n, pet in tuple(self._windows.items()) if number in (None, n)])

    async def shutdown(self) -> None:
        self._closing = True
        if self._switch_prompt:
            self._switch_prompt.cancel()  # closing a native window may never send the modal's dismiss event
        await self._opened.wait()
        await self.dismiss()

    @staticmethod
    async def _close_windows(chosen: list[anim.DesktopPet]) -> None:
        for result in await asyncio.gather(*(pet.close() for pet in chosen), return_exceptions=True):
            if isinstance(result, Exception):
                _log.warning("A desktop window did not close well: %s", result)
