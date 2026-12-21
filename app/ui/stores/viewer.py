"""The model being previewed: its player, playback and view.

The player lives here rather than in a component, so re-rendering a page never
restarts it.  Leaving the preview page unmounts it, which ends its renderer
process and frees the memory; flet-anim restores the look on return.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

import flet as ft
import flet_anim as anim

from ...bootstrap import temp_dir
from ...config import app_config
from ...core import animation_render
from ...core.loading import load_model
from ...core.models import IMAGE, LIVE2D, SPINE
from ...core.runtimes import LICENSE_REQUIRED
from ...core.sources import Item, Source, SourceError, open_source
from ...i18n import current_language, tr
from ...presentation.viewport import Stage, Viewport

_log = logging.getLogger(__name__)

EMPTY, LOADING, READY, FAILED = "empty", "loading", "ready", "failed"
STAGE_WAIT = 3.0  # seconds; the default size is used after it
STAGE_QUIET = 0.15  # seconds without a change
MAX_SIDE = 4096  # flet-anim's limit for a rendered side, in pixels


@ft.observable
@dataclass
class ViewerState:
    phase: str = EMPTY
    path: str = ""
    name: str = ""
    kind: str = ""
    version: str = ""
    error: str = ""
    needs_live2d: bool = False  # the error is a missing Live2D runtime, which the user can install
    player: int = 0  # raised when ``ViewerStore.player`` is another one
    actions: tuple[anim.Action, ...] = ()
    action: int | None = None
    skins: tuple[str, ...] = ()
    paused: bool = False
    speed: float = 1.0
    mirrored: bool = False
    follow: bool = True  # Live2D looks at the pointer
    backdrop: str = "theme"
    tab: str = "actions"
    zoom: int = 100  # percent, for the label
    stretch: float = 1.0  # enlarges the picture after the stage grew; a player cannot change its size
    problems: tuple[str, ...] = ()
    items: tuple[Item, ...] = ()  # what the opened package, archive or folder holds
    source: str = ""  # its path
    temporary: bool = False  # the items are in a disposable folder
    exporting: float | None = None  # the animation export, 0–1


@dataclass
class Panels:
    """flet-anim's own controls for one player; made once per player and kept while it lives."""

    timeline: anim.AnimationTimeline
    look: anim.SkinSelector
    parameters: anim.ParameterEditor | None
    structure: anim.ModelInspector


class ViewerStore:
    def __init__(self, shell):
        self.shell = shell
        self.state = ViewerState(backdrop=app_config.get("backdrop"))
        self.player: anim.Spine | anim.Live2D | None = None
        self.panels: Panels | None = None
        self.view = Viewport()
        self._stage_size: tuple[float, float] | None = None
        self._stage_known = asyncio.Event()
        self._generation = 0
        self._source: Source | None = None
        self._cancel_export = False

    # ── opening ──────────────────────────────────────────────────────────────

    async def open_source(self, path: str | Path) -> None:
        """Show a model, picture, folder, package or archive; the first thing in it is shown."""
        self._generation += 1
        generation = self._generation
        self._drop_player()
        state = self.state
        state.phase, state.path, state.name, state.kind, state.error = LOADING, str(path), Path(path).name, "", ""
        state.needs_live2d = False
        state.items = ()
        try:
            source = await asyncio.to_thread(open_source, path, temp_dir())
        except Exception as exc:
            if not isinstance(exc, (SourceError, OSError)):
                _log.exception("Could not open %s", path)
            if generation == self._generation:
                state.error, state.phase = str(exc) or type(exc).__name__, FAILED
            return
        if generation != self._generation:
            await asyncio.to_thread(source.dispose)
            return
        old, self._source = self._source, source
        state.items, state.source, state.temporary = source.items, str(source.path), source.temporary
        first = next((i for i in source.items if i.path == source.path), source.items[0])
        await self.show(first)
        if old is not None:
            await asyncio.to_thread(old.dispose)

    async def show(self, item: Item) -> None:
        if item.kind != IMAGE:
            await self.open(item.path, item.name)
            return
        self._generation += 1
        self._drop_player()
        state = self.state
        state.path, state.name, state.kind, state.version, state.error = str(item.path), item.name, IMAGE, "", ""
        state.problems, state.actions, state.skins = (), (), ()
        state.phase = READY

    async def step(self, offset: int) -> None:
        """The next or previous thing in the source."""
        items = self.state.items
        index = next((n for n, i in enumerate(items) if str(i.path) == self.state.path), None)
        if index is not None and len(items) > 1:
            await self.show(items[(index + offset) % len(items)])

    async def save_source(self, folder: Path) -> Path:
        """Copy what a package or archive holds to a folder that stays."""
        target = folder / animation_render.safe_name(Path(self.state.source).stem)
        number = 1
        while target.exists():
            number += 1
            target = folder / f"{animation_render.safe_name(Path(self.state.source).stem)} {number}"
        await asyncio.to_thread(shutil.copytree, self._source.root, target)
        return target

    async def open(self, path: str | Path, name: str = "") -> None:
        """Show a model. Opening another one meanwhile wins."""
        self._generation += 1
        generation = self._generation
        self._drop_player()
        state = self.state
        state.phase, state.path, state.name = LOADING, str(path), name or Path(path).stem
        state.kind = state.version = state.error = ""
        state.needs_live2d = False
        state.actions, state.skins, state.problems = (), (), ()
        state.action = None

        def load():
            model = load_model(path)
            return model, model.validate(check_runtime=True)

        try:
            model, report = await asyncio.to_thread(load)
            if generation != self._generation:
                return
            state.name, state.kind, state.version = name or model.name, model.kind, model.family or ""
            runtime = report.runtime
            if runtime is not None and not runtime.ready:
                state.needs_live2d = model.kind == LIVE2D
                raise RuntimeError(self._runtime_message(model.kind, model.family, runtime))
            if report.errors:
                raise RuntimeError("\n".join(issue.message for issue in report.errors[:6]))
            state.problems = tuple(issue.message for issue in report.warnings)
            await self._stage_settled()  # the picture is rendered in the stage's size
            if generation != self._generation:
                return
            self._make_player(model, generation)
        except Exception as exc:
            if generation == self._generation:
                _log.warning("Could not open %s: %s", path, exc)
                state.error, state.phase = str(exc) or type(exc).__name__, FAILED

    @staticmethod
    def _runtime_message(kind: str, family: str | None, check: anim.BackendCheck) -> str:
        if kind == SPINE:
            return tr(f"This model needs the Spine {family} runtime, which is not installed.",
                      f"此模型需要 Spine {family} 运行时，当前没有安装。",
                      f"このモデルには Spine {family} ランタイムが必要ですが、インストールされていません。")
        if check.code == LICENSE_REQUIRED:
            return tr("Live2D is off until you have read and accepted its license agreements.",
                      "Live2D 需要你本人阅读并接受许可协议后才能启用。",
                      "Live2D を使うには、ご自身で使用許諾契約を確認し同意する必要があります。")
        return tr("The Live2D runtime is not installed.", "Live2D 运行时尚未安装。",
                  "Live2D ランタイムがインストールされていません。") + f"\n{check.message}"

    async def _stage_settled(self) -> None:
        """Wait for the stage's size, which changes a few times while the page or window appears."""
        try:
            async with asyncio.timeout(STAGE_WAIT):
                await self._stage_known.wait()
                size = None
                while size != self._stage_size:
                    size = self._stage_size
                    await asyncio.sleep(STAGE_QUIET)
        except TimeoutError:
            pass

    def _picture_size(self) -> tuple[int, int, float]:
        width, height = self._stage_size or (900, 700)
        width, height = max(64, round(width)), max(64, round(height))
        return width, height, min(app_config.get("render_scale"), MAX_SIDE / max(width, height))

    def _make_player(self, model: anim.Model, generation: int) -> None:
        width, height, ratio = self._picture_size()
        options = dict(width=width, height=height, pixel_ratio=ratio, fps=app_config.get("render_fps"),
                       loop=True, on_ready=lambda e: self._ready(e, generation),
                       on_error=lambda e: self._failed(e, generation), alignment=ft.Alignment.CENTER)
        if model.kind == LIVE2D:
            options["mouse_tracking"] = False  # the stage handles the pointer: gaze, pan and zoom
        player = model.player(**options)
        language = "zh" if current_language() == "zh" else "en"
        self.view = Viewport()
        self.player = player
        self.panels = Panels(
            timeline=anim.AnimationTimeline(player, expand=True),
            look=anim.SkinSelector(player, language=language, expand=True),
            parameters=anim.ParameterEditor(player, language=language) if model.kind == LIVE2D else None,
            structure=anim.ModelInspector(language=language, expand=True),
        )
        state = self.state
        state.paused, state.mirrored, state.speed, state.zoom = False, False, 1.0, 100
        state.player += 1
        self._stretch()

    def _drop_player(self) -> None:
        if self.player is not None:
            self.player = self.panels = None
            self.state.player += 1  # the page takes the old player out, which ends its renderer

    def _ready(self, event: anim.AnimationEvent, generation: int) -> None:
        """The first frame shows (again after a return to the page)."""
        if generation != self._generation or event.control is not self.player:
            return
        state = self.state
        state.actions = tuple(self.player.actions)
        info = event.data
        if state.kind == SPINE:
            state.skins = tuple(info.get("skins") or ())
            state.version = str(info.get("version") or state.version)
            name = event.control.state.get("animation")
            if state.action is None:
                state.action = next((a.index for a in state.actions if a.motion == name), None)
        else:
            state.skins = tuple(info.get("expressions") or ())
        self.panels.structure.bind(self.player)
        first_time = state.phase == LOADING
        state.phase = READY
        if first_time:
            if not state.temporary:
                self.shell.page.run_task(self.shell.library.opened, state.path)

    def _failed(self, event: anim.AnimationEvent, generation: int) -> None:
        if generation != self._generation:
            return
        _log.warning("Player error in %s: %s", self.state.path, event.data)
        if self.state.phase == LOADING:
            self.state.error, self.state.phase = str(event.data), FAILED
        else:
            self.shell.notify("error", tr("Playback problem", "播放出错", "再生エラー"), str(event.data))

    async def reopen(self) -> None:
        state = self.state
        if state.phase == FAILED and not state.kind and not state.items and state.path:
            await self.open_source(state.path)  # the package itself did not open
        elif state.path and state.kind != IMAGE:
            await self.open(state.path, state.name)

    # ── playback ─────────────────────────────────────────────────────────────

    def play_action(self, index: int) -> None:
        if self.player is None or self.state.phase != READY:
            return
        self.player.play_action(index, loop=True)
        self.state.action, self.state.paused = index, False

    def toggle_play(self) -> None:
        if self.player is None:
            return
        if self.player.paused:
            self.player.play()
        else:
            self.player.pause()
        self.state.paused = self.player.paused

    def restart(self) -> None:
        if self.player is not None:
            self.player.restart()
            self.state.paused = self.player.paused

    def set_speed(self, speed: float) -> None:
        if self.player is not None:
            self.player.speed = speed
            self.state.speed = speed

    # ── the view ─────────────────────────────────────────────────────────────

    def stage_resized(self, width: float, height: float) -> None:
        if width > 0 and height > 0:
            self._stage_size = (width, height)
            self._stage_known.set()
            self._stretch()

    def _stretch(self) -> None:
        stretch = round(self.stage.stretch, 2) if self.stage else 1.0
        if stretch != self.state.stretch:
            self.state.stretch = stretch

    @property
    def stage(self) -> Stage | None:
        if self.player is None or self._stage_size is None:
            return None
        width, height = self.player.width, self.player.height
        return Stage(*self._stage_size, (width, height))

    def _show(self, view: Viewport) -> None:
        self.view = view
        if self.player is not None:
            self.player.set_view(view.zoom, view.x, view.y)
        if self.state.zoom != round(view.zoom * 100):
            self.state.zoom = round(view.zoom * 100)

    def pan(self, dx: float, dy: float) -> None:
        if stage := self.stage:
            self._show(self.view.moved(*stage.delta(dx, dy)))

    def zoom(self, factor: float, at: tuple[float, float] | None = None) -> None:
        if stage := self.stage:
            self._show(self.view.zoomed(factor, stage.point(*at) if at else (0.0, 0.0)))

    def fit(self) -> None:
        self._show(Viewport())

    def look_at(self, px: float, py: float) -> None:
        if self.state.follow and isinstance(self.player, anim.Live2D) and (stage := self.stage):
            self.player.look_at(*stage.fraction(px, py))

    def toggle_follow(self) -> None:
        self.state.follow = not self.state.follow
        if not self.state.follow and isinstance(self.player, anim.Live2D):
            self.player.look_at()

    def toggle_mirror(self) -> None:
        if self.player is not None:
            self.state.mirrored = not self.state.mirrored
            self.player.set_mirrored(self.state.mirrored)

    def set_backdrop(self, backdrop: str) -> None:
        app_config.set("backdrop", backdrop)
        self.state.backdrop = backdrop

    async def save_picture(self, target: Path) -> None:
        """The frame on screen as a PNG with transparency."""
        image = await self.player.capture()
        await asyncio.to_thread(image.save, target, "PNG")

    # ── animation export ─────────────────────────────────────────────────────

    async def export(self, target: Path, options: animation_render.ExportOptions, *, keep_view: bool) -> Path | None:
        """None when it was cancelled."""
        self._cancel_export = False
        self.state.exporting = 0.0

        def progress(part: float) -> None:
            if self.state.exporting is not None and (part - self.state.exporting >= 0.01 or part >= 1):
                self.state.exporting = part

        try:
            return await animation_render.export(self.player, target, options, keep_view=keep_view, progress=progress,
                                                 cancelled=lambda: self._cancel_export)
        except InterruptedError:
            return None
        finally:
            self.state.exporting = None

    def cancel_export(self) -> None:
        self._cancel_export = True

    async def close(self) -> anim.Spine | anim.Live2D | None:
        """Stop following events; the caller ends the returned player with the window."""
        self._generation += 1
        self._cancel_export = True
        if self._source is not None:
            await asyncio.to_thread(self._source.dispose)
        return self.player
