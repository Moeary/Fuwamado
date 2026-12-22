"""The editor: one Live2D or Spine model, its timeline, history, saving and recovery.

What differs between the two kinds is in a document (``editor_live2d``,
``editor_spine``); this store drives whichever is open.  A document edits a
private copy of the model, so nothing here ever writes the opened files.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import flet as ft
import flet_anim as anim

from ...bootstrap import temp_dir
from ...config import app_config
from ...core import animation_render
from ...core.loading import load_model
from ...core.models import LIVE2D, SPINE
from ...core.sources import Source, SourceError, open_source
from ...i18n import tr
from ...paths import app_data_dir
from ...presentation import curves, playback
from ...presentation.viewport import Viewport
from ...studio.editor_recovery import RecoveryStore, capture_recovery
from ..components.curve_editor import CurveEditor, Track
from ..components.kept import KeptText, refresh
from .jobs import REFUSED, Jobs, free_path
from .stage import StageStore, runtime_message
from .tasks import MOTION

_log = logging.getLogger(__name__)

EMPTY, LOADING, READY, FAILED = "empty", "loading", "ready", "failed"
FRAME = 1 / 30  # seconds between the poses the editor sends while it plays
TICK = 1.0  # seconds between looks at changed files and the recovery interval

REFIT_QUIET = 0.3  # seconds the stage keeps its size before the picture is made to fit
FITTED = Viewport()


@ft.observable
@dataclass
class EditorState:
    phase: str = EMPTY
    path: str = ""  # what was opened
    name: str = ""
    kind: str = ""
    error: str = ""
    needs_live2d: bool = False
    revision: int = 0  # raised after every change of the model; pages read the session again
    player: int = 0
    dirty: bool = False
    can_undo: bool = False
    can_redo: bool = False
    saved: str = ""  # the folder of the last saved copy
    recovered: bool = False  # opened from a recovery point: it exists nowhere else yet
    recovery_time: str = ""
    recovery_error: str = ""
    animation: str = ""
    playing: bool = False
    looping: bool = True
    speed: float = 1.0
    play_range: tuple[float, float] | None = None
    track: str = ""  # the label of the timeline's track
    key: int | None = None  # the selected keyframe of the track
    busy: str = ""  # a background task's name
    progress: float | None = None
    task: str = MOTION
    zoom: int = 100
    stretch: float = 1.0
    backdrop: str = "theme"


class EditorStore(Jobs, StageStore):
    def __init__(self, shell):
        super().__init__()
        self.shell = shell
        self.state = EditorState(backdrop=app_config.get("backdrop"))
        self.doc = None
        self.curve = CurveEditor(shell.page, on_seek=self.seek, on_select=self._key_selected, on_change=self.set_frames)
        self.clock = KeptText("0.00 s", no_wrap=True)
        self.time = 0.0
        self.recovery = RecoveryStore(app_data_dir() / "recovery")
        self._identity = uuid.uuid4().hex
        self._opened_as = None  # what ``edit_state`` was when the model was opened
        self._restored: str | None = None
        self._recovery_token = None
        self._recovery_at = 0.0
        self._generation = 0
        self._source: Source | None = None
        self._ticker: asyncio.Task | None = None
        self._dragging = False
        # The player and, while a new one of another size starts, the one before it: each keeps its place in the page.
        self.players: list[anim.Spine | anim.Live2D | None] = [None, None]
        self._refit_job = 0
        self._play_task: asyncio.Task | None = None

    # ── opening and closing ──────────────────────────────────────────────────

    async def open(self, path: str | Path, *, restored: dict | None = None) -> bool:
        """Open a copy of a model, of the first model in a package or folder, or of a saved project."""
        self._generation += 1
        generation = self._generation
        await self._release()
        state = self.state
        state.phase, state.path, state.name, state.kind, state.error = LOADING, str(path), Path(path).name, "", ""
        state.needs_live2d = False

        def load():
            source = open_source(path, temp_dir())
            try:
                item = next((i for i in source.items if i.path == source.path and i.kind != "image"),
                            next((i for i in source.items if i.kind != "image"), None))
                if item is None:
                    raise SourceError(tr("There is no model in it.", "其中没有模型。", "モデルが含まれていません。"))
                model = load_model(item.path)
                report = model.validate(check_runtime=True)
                if report.runtime is not None and not report.runtime.ready:
                    return source, item, model, report.runtime, None
                return source, item, model, None, _document(model.kind)(self, item.path)
            except BaseException:
                source.dispose()
                raise

        try:
            source, item, model, missing, doc = await asyncio.to_thread(load)
            if missing is not None:
                await asyncio.to_thread(source.dispose)
                state.needs_live2d = model.kind == LIVE2D
                raise RuntimeError(runtime_message(model.kind, model.family, missing.code, missing.message))
            if generation != self._generation:
                await asyncio.to_thread(doc.close)
                await asyncio.to_thread(source.dispose)
                return False
            self._source, self.doc = source, doc
            state.name, state.kind = item.name, model.kind
            self._start_session(restored)
            await self._stage_settled()
            if generation != self._generation:
                return False
            self._make_player(generation)
        except Exception as exc:
            if generation == self._generation:
                if not isinstance(exc, REFUSED):
                    _log.exception("Could not edit %s", path)
                state.error, state.phase = str(exc) or type(exc).__name__, FAILED
            return False
        return True

    def _start_session(self, restored: dict | None) -> None:
        state, doc = self.state, self.doc
        self._identity = uuid.uuid4().hex
        self._restored = restored["id"] if restored else None
        self._recovery_token, self._recovery_at = None, time.monotonic()
        self._opened_as = None if restored else (doc.signature(), doc.unsaved_look())
        state.recovery_time = state.recovery_error = state.saved = ""
        state.recovered = restored is not None
        if restored:
            doc.mark_unsaved()
            state.path = restored["source"]
            state.name = Path(restored["source"]).stem
        state.playing, state.play_range, state.key, self.time = False, None, None, 0.0
        state.animation = next(filter(None, doc.animations()), "")
        self.changed()
        doc.animation_selected(state.animation)
        if self._ticker is None:
            self._ticker = asyncio.create_task(self._tick())

    def stage_resized(self, width: float, height: float) -> None:
        super().stage_resized(width, height)
        if self.state.phase == READY and self.stage is not None and self.stage.misfit:
            self._refit_job += 1
            self.shell.page.run_task(self._refit, self._refit_job)

    async def _refit(self, job: int) -> None:
        """A player cannot change its size, so another one takes over once the stage keeps its new size."""
        await asyncio.sleep(REFIT_QUIET)
        if job != self._refit_job or self.state.phase != READY or not self.stage.misfit:
            return
        if None not in self.players:  # the last change is still being made
            self.shell.page.run_task(self._refit, job)
            return
        self._make_player(self._generation, self.view)

    def set_task(self, task: str) -> None:
        if task != self.state.task:
            if self.doc is not None:
                self.pause()
            self.state.task = task
            if self.doc is not None:
                self.doc.task_changed()

    def _make_player(self, generation: int, view: Viewport = FITTED) -> None:
        self.player = self.doc.make_player(
            **self._picture_options(), fps=app_config.get("render_fps"), alignment=ft.Alignment.CENTER,
            on_ready=lambda e: self._ready(e, generation), on_error=lambda e: self._failed(e, generation))
        free = self.players.index(None)
        self.players[free] = self.player
        self._show(view)
        self.state.player += 1
        self._stretch()

    def _ready(self, event, generation: int) -> None:
        if generation != self._generation or event.control is not self.player:
            return
        self.doc.player_ready(event.data)
        if None not in self.players:
            self.players = [p if p is self.player else None for p in self.players]
            self.state.player += 1
        self.state.phase = READY
        self.show_pose()

    def _failed(self, event, generation: int) -> None:
        if generation != self._generation:
            return
        _log.warning("Editor player error in %s: %s", self.state.path, event.data)
        if self.state.phase == LOADING:
            self.state.error, self.state.phase = str(event.data), FAILED
        else:
            self.refused(str(event.data))

    async def _release(self, *, dismiss: bool = True) -> None:
        """Let go of the open model. Unsaved changes were asked about before, or stay as recovery points."""
        self.pause()
        self._cancel = True
        doc, source, player = self.doc, self._source, self.player
        self.doc = self._source = self.player = None
        self.players = [None, None]
        self.state.phase = EMPTY
        if player is not None:
            self.state.player += 1  # the page takes the player out, which ends its renderer
        if doc is not None:
            if dismiss:
                await asyncio.to_thread(self.recovery.dismiss, self._identity)
                if self._restored:
                    await asyncio.to_thread(self.recovery.dismiss, self._restored)
            await asyncio.to_thread(doc.close)
        if source is not None:
            await asyncio.to_thread(source.dispose)

    def edit_state(self):
        """What the model was changed to since it was opened, None while it is the opened one."""
        now = self.doc.signature(), self.doc.unsaved_look()
        return None if now == self._opened_as else now

    async def close_model(self) -> None:
        self._generation += 1
        await self._release()

    async def abandon(self) -> None:
        """The page is gone: keep unsaved changes as a recovery point."""
        self._generation += 1
        if self._ticker is not None:
            self._ticker.cancel()
        unsaved = self.doc is not None and self.state.dirty
        if unsaved:
            try:
                await self._save_recovery(force=True)
            except Exception:
                _log.exception("Could not write the last recovery point")
        await self._release(dismiss=not unsaved)

    async def close(self) -> anim.Spine | anim.Live2D | None:
        """With the window; the caller ends the returned player."""
        self._generation += 1
        if self._ticker is not None:
            self._ticker.cancel()
        player = self.player
        await self._release()
        return player

    # ── after a change ───────────────────────────────────────────────────────

    def edit(self, action: Callable, *args, **kwargs) -> bool:
        """Change the model; what the session refuses is shown and changes nothing."""
        try:
            action(*args, **kwargs)
        except REFUSED as exc:
            self.refused(str(exc))
            self.changed()
            return False
        self.changed()
        return True

    def refused(self, text: str) -> None:
        self.shell.notify("error", tr("This change is not possible", "无法完成此操作", "この操作はできません"), text)

    def changed(self) -> None:
        """Read the session again: history, timeline and picture."""
        doc, state = self.doc, self.state
        if doc is None:
            return
        names = doc.animations()
        if state.animation not in names:
            state.animation = next(filter(None, names), "")
            state.key = None
        state.dirty, state.can_undo, state.can_redo = doc.dirty, doc.can_undo, doc.can_redo
        state.revision += 1
        doc.refreshed()
        self.show_track()
        self.show_pose()

    def undo(self) -> None:
        if self.doc is not None and self.doc.can_undo:
            self.pause()
            self.edit(self.doc.undo)

    def redo(self) -> None:
        if self.doc is not None and self.doc.can_redo:
            self.pause()
            self.edit(self.doc.redo)

    # ── the timeline ─────────────────────────────────────────────────────────

    @property
    def duration(self) -> float:
        return self.doc.duration(self.state.animation) if self.doc and self.state.animation else 0.0

    @property
    def track(self) -> Track | None:
        return self.doc.track(self.state.animation) if self.doc and self.state.animation else None

    def frames(self) -> list[dict]:
        track = self.track
        return self.doc.frames(self.state.animation, track) if track else []

    def show_track(self) -> None:
        frames = self.frames()
        if self.state.key is not None and self.state.key >= len(frames):
            self.state.key = None
        track = self.track
        self.state.track = track.label if track else ""
        self.curve.show(track, frames, self.duration or 1.0, selected=self.state.key,
                        play_range=self.state.play_range)

    def show_pose(self) -> None:
        """Put the model into the pose of the playhead."""
        self.curve.set_time(self.time)
        self.clock.value = f"{self.time:.2f} / {self.duration:.2f} s"
        refresh(self.clock)
        if self.player is not None and self.state.phase == READY:
            self.doc.show(self.state.animation, self.time, playing=self.state.playing)

    def seek(self, seconds: float) -> None:
        if self.doc is not None:
            self.pause()
            self.doc.released()
            self.time = max(0.0, min(self.duration, seconds))
            self.show_pose()

    def select_animation(self, name: str) -> None:
        if self.doc is None or name not in self.doc.animations():
            return
        self.pause()
        self.doc.released()
        state = self.state
        if name != state.animation:
            state.animation, state.key, state.play_range, self.time = name, None, None, 0.0
        self.doc.animation_selected(name)
        self.show_track()
        self.show_pose()

    def adopt(self, animation: str, view, skin: str = "") -> None:
        """Go on with the motion and view the same model has in the preview."""
        if self.doc is not None and animation:
            self.select_animation(animation)
        if skin and self.state.kind == SPINE and skin in self.doc.session.skin_names:
            self.doc.set_skin(skin)
        self._show(view)

    def toggle_play(self) -> None:
        if self.state.playing:
            self.pause()
        elif self.doc is not None and self.duration > 0 and self.state.phase == READY:
            self.doc.released()
            _start, end = playback.clip(self.state.play_range, self.duration)
            if self.time >= end - 1e-3:
                self.time = _start
            self.state.playing = True
            self._play_task = asyncio.create_task(self._play())

    def pause(self) -> None:
        if self.state.playing:
            self.state.playing = False
            self.show_pose()

    async def _play(self) -> None:
        last = time.perf_counter()
        while self.state.playing and self.doc is not None:
            await asyncio.sleep(max(0.0, FRAME - (time.perf_counter() - last)))
            now = time.perf_counter()
            state = self.state
            if not state.playing or self.doc is None:
                break
            self.time, going = playback.advance(self.time, (now - last) * state.speed,
                                                *playback.clip(state.play_range, self.duration), state.looping)
            last = now
            if going:
                self.show_pose()
            else:
                self.pause()

    def set_range(self, start: float, end: float) -> None:
        start, end = max(0.0, start), min(self.duration, end)
        if end - start < 0.01:
            self.refused(tr("The range is empty.", "区间为空。", "範囲が空です。"))
            return
        self.state.play_range = None if (start, end) == (0.0, self.duration) else (start, end)
        self.show_track()

    def clear_range(self) -> None:
        self.state.play_range = None
        self.show_track()

    # ── keyframes of the track ───────────────────────────────────────────────

    def _key_selected(self, index: int | None) -> None:
        self.state.key = index
        if index is not None:
            self.pause()
            self.doc.released()
            self.time = self.frames()[index]["time"]
            self.show_pose()

    def set_frames(self, frames: list[dict], index: int | None = None) -> None:
        track = self.track
        if track is None:
            return
        self.pause()
        self.doc.released()
        self.state.key = index
        if index is not None and index < len(frames):
            self.time = frames[index]["time"]
        self.edit(self.doc.set_frames, self.state.animation, track, frames)

    def add_key(self) -> None:
        """Key the track's present value, also one just set by hand, at the playhead."""
        track = self.track
        if track is None:
            return
        values = self.doc.values(self.state.animation, track, self.time)
        frames, index = curves.put(self.frames(), self.time, values)
        self.set_frames(frames, index)

    def delete_key(self) -> None:
        if self.track is not None and self.state.key is not None:
            self.set_frames(curves.remove(self.frames(), self.state.key))

    def change_key(self, *, time: float | None = None, values: dict[str, float] | None = None) -> None:
        if self.track is not None and self.state.key is not None:
            index = self.state.key
            self.set_frames(curves.move(self.frames(), index, time=time, values=values, duration=self.duration,
                                        limits=self.track.limits), index)

    def set_interpolation(self, kind: str) -> None:
        if self.track is not None and self.state.key is not None:
            self.set_frames(curves.interpolate(self.frames(), self.state.key, kind), self.state.key)

    # ── animations ───────────────────────────────────────────────────────────

    def create_animation(self, name: str, duration: float) -> None:
        self.pause()
        if self.edit(self.doc.create_animation, name, duration):
            self.select_animation(self.doc.named(name))

    def clone_animation(self, name: str) -> None:
        self.pause()
        if self.edit(self.doc.clone_animation, self.state.animation, name):
            self.select_animation(self.doc.named(name))

    def delete_animation(self) -> None:
        self.pause()
        self.edit(self.doc.delete_animation, self.state.animation)

    # ── the pointer ──────────────────────────────────────────────────────────

    def tapped(self, x: float, y: float) -> None:
        if self.state.phase == READY and self.stage is not None:
            self.doc.click(x, y)

    def drag_start(self, x: float, y: float) -> None:
        self._dragging = self.state.phase == READY and self.stage is not None and self.doc.drag_start(x, y)

    def drag_move(self, x: float, y: float, dx: float, dy: float) -> None:
        if self._dragging:
            self.doc.drag_move(x, y)
        else:
            self.pan(dx, dy)

    def drag_end(self) -> None:
        if self._dragging:
            self._dragging = False
            self.doc.drag_end()

    # ── background work ──────────────────────────────────────────────────────

    async def save_copy(self, folder: Path) -> Path:
        """Write the edited model with all editor data to a new folder in ``folder``."""
        self.pause()
        target = free_path(folder, f"{animation_render.safe_name(self.state.name)} edited")
        doc = self.doc
        model = await asyncio.to_thread(doc.save_copy, target)
        await asyncio.to_thread(self.recovery.dismiss, self._identity)
        if self._restored:
            await asyncio.to_thread(self.recovery.dismiss, self._restored)
            self._restored = None
        self._identity, self._recovery_token = uuid.uuid4().hex, None
        if doc is self.doc:
            self.state.saved, self.state.recovered, self.state.recovery_time = str(target), False, ""
            self.changed()
        return Path(model).parent

    async def export_animation(self, target: Path, options: animation_render.ExportOptions, *, keep_view: bool) -> Path | None:
        self.pause()
        state = self.state
        if state.busy:
            return None
        self._cancel = False
        state.busy, state.progress = tr("Exporting the animation", "正在导出动画", "アニメーションを書き出し中"), 0.0
        try:
            return await self.doc.export_animation(target, options, keep_view=keep_view, cancelled=lambda: self._cancel,
                                                   progress=lambda part: setattr(state, "progress", part))
        except InterruptedError:
            return None
        finally:
            state.busy, state.progress = "", None

    # ── changed files and recovery points ────────────────────────────────────

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(TICK)
            if self.doc is None or self.state.phase != READY:
                continue
            try:
                self.doc.watch()
                await self._save_recovery()
            except Exception as exc:  # the next round tries again
                _log.exception("The editor's periodic work failed")
                self.state.recovery_error = str(exc)

    async def _save_recovery(self, *, force: bool = False) -> None:
        state = self.state
        if not state.dirty or state.busy or not app_config.get("recovery"):
            return
        if not force and time.monotonic() - self._recovery_at < app_config.get("recovery_interval"):
            return
        doc, identity = self.doc, self._identity
        token = doc.signature()
        if token == self._recovery_token:
            return
        self._recovery_at = time.monotonic()
        capture = capture_recovery(doc.session, state.kind, project_overrides=None)
        capture.source = state.path or capture.source
        record = await asyncio.to_thread(self.recovery.prepare, identity, capture)
        if doc is not self.doc or identity != self._identity:
            return
        await asyncio.to_thread(self.recovery.publish, record, app_config.get("recovery_keep"))
        self._recovery_token = token
        state.recovery_time, state.recovery_error = time.strftime("%H:%M:%S"), ""

    async def recovery_points(self) -> list[dict]:
        return await asyncio.to_thread(self.recovery.records)

    async def restore(self, record: dict) -> bool:
        """Open a copy of a recovery point; it stays unsaved until the user saves it."""
        folder = temp_dir() / f"recovery-{uuid.uuid4().hex}"
        folder.mkdir(parents=True)
        try:
            model = await asyncio.to_thread(self.recovery.restore, record, folder / "model")
        except (OSError, ValueError) as exc:
            self.refused(str(exc))
            return False
        return await self.open(model, restored=record)


def _document(kind: str):
    if kind == LIVE2D:
        from .editor_live2d import Live2DDocument

        return Live2DDocument
    from .editor_spine import SpineDocument

    return SpineDocument


__all__ = ["EMPTY", "FAILED", "LOADING", "READY", "EditorState", "EditorStore"]
