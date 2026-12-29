"""The editor: one Live2D or Spine model, its timeline, history, saving and recovery.

What differs between the two kinds is in a document (``editor_live2d``,
``editor_spine``); this store drives whichever is open.  A document edits a
private copy of the model, so nothing here ever writes the opened files.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import flet as ft
import flet_anim as anim

from ...bootstrap import temp_dir
from ...config import app_config
from ...core import animation_batch, animation_render, motion_edit, motion_files
from ...core.loading import load_model
from ...core.models import LIVE2D, SPINE
from ...core.sources import Source, SourceError, open_source
from ...i18n import tr
from ...paths import app_data_dir
from ...presentation import clip_edit, curves, playback
from ...presentation.viewport import Viewport
from ...studio.editor_recovery import RecoveryStore, capture_recovery
from ..components.curve_editor import CurveEditor, Track
from ..components.kept import KeptText, refresh
from .camera import EditorCamera
from .jobs import REFUSED, Jobs, free_path
from .keyframes import KeyTools
from .onion import Onion
from .recording import Recorder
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
    recording: str = ""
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
    copied: int = 0
    snap: bool = False
    frame_numbers: bool = False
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
        self.keys = KeyTools(self)
        self.recorder = Recorder(self)
        self.camera = EditorCamera(self)
        self.onion = Onion()
        self.curve = CurveEditor(shell.page, on_seek=self.seek, on_select=self._key_selected, on_change=self.set_frames,
                                 on_preview=self._preview_key)
        self.clock = KeptText("0.00 s", no_wrap=True)
        self.short_clock = KeptText("0.00 s", no_wrap=True)
        self.time = 0.0
        self.recovery = RecoveryStore(app_data_dir() / "recovery")
        self._identity = uuid.uuid4().hex
        self._motion_history = {}
        self._opened_as = None  # what ``edit_state`` was when the model was opened
        self._restored: str | None = None
        self._recovery_token = None
        self._recovery_at = 0.0
        self._generation = 0
        self._source: Source | None = None
        self._ticker: asyncio.Task | None = None
        self._dragging = self._ignore_pan = False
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
        self._motion_history.clear()
        self.reel_data = None
        self.sequence_draft = None
        self.camera = EditorCamera(self)
        self._recovery_token, self._recovery_at = None, time.monotonic()
        self._opened_as = None if restored else (doc.signature(), doc.unsaved_look())
        state.recovery_time = state.recovery_error = state.saved = ""
        state.recovered = restored is not None
        if restored:
            doc.mark_unsaved()
            state.path = restored["source"]
            state.name = Path(restored["source"]).stem
        state.playing, state.play_range, state.key, self.time = False, None, None, 0.0
        state.speed, state.looping = 1.0, True
        state.animation = next(filter(None, doc.animations()), "")
        selected = doc.restore_timeline()
        self.changed()
        if state.kind == SPINE and not selected:
            doc.animation_selected(state.animation)
        if self._ticker is None:
            self._ticker = asyncio.create_task(self._tick())

    def stage_resized(self, width: float, height: float) -> None:
        super().stage_resized(width, height)
        self.request_refit()

    def request_refit(self) -> None:
        """Recheck the player after a resize or an arrangement that deferred resizing."""
        if self.state.phase == READY and self.stage is not None and self.stage.misfit:
            self._refit_job += 1
            self.shell.page.run_task(self._refit, self._refit_job)

    async def _refit(self, job: int) -> None:
        """A player cannot change its size, so another one takes over once the stage keeps its new size."""
        await asyncio.sleep(REFIT_QUIET)
        if (job != self._refit_job or self.state.phase != READY or not self.stage or not self.stage.misfit
                or getattr(self.shell, "trial", None) is not None):
            return
        size = self._picture_options()
        if self.stage.picture == (size["width"], size["height"]):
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
        if generation != self._generation or event.control is not self.player:
            return
        _log.warning("Editor player error in %s: %s", self.state.path, event.data)
        if self.state.phase == LOADING:
            self.state.error, self.state.phase = str(event.data), FAILED
        else:
            # A replacement failed before its first frame. Restore the previous
            # renderer and free the slot so the next resize can try again.
            previous = next((p for p in self.players if p is not None and p is not self.player), None)
            if previous is not None:
                self._refit_job += 1
                self.players = [p if p is previous else None for p in self.players]
                self.player = self.doc.player = previous
                self._show(self.view)
                self._stretch()
                self.doc.player_ready(previous.info)
                self.show_pose()
                self.state.player += 1
            self.refused(str(event.data))

    async def _release(self, *, dismiss: bool = True) -> None:
        """Let go of the open model. Unsaved changes were asked about before, or stay as recovery points."""
        self.pause()
        self.drag_cancel()
        self.recorder.stop()
        self.guides.clear()
        self.guides.onion = False
        self.onion.reset()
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
        """An unchanged model can still need the editor's saved drawables and part opacity."""
        now = self.doc.signature(), self.doc.unsaved_look()
        return None if now == self._opened_as and not any(now[1]) else now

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
            state.key, state.play_range, self.time = None, None, 0.0
        self.time = min(self.time, self.duration)
        state.play_range = playback.restore_range(state.play_range, self.duration)
        state.dirty, state.can_undo, state.can_redo = doc.dirty, doc.can_undo, doc.can_redo
        state.revision += 1
        doc.refreshed()
        self.show_track()
        self.show_pose()

    def _location(self, *, include_look=False):
        look = self.doc.bake_context() if include_look else None
        return self.doc.signature(), (self.state.animation, self.time, self.state.play_range, self.state.looping, look)

    def _remember_motion(self, previous) -> None:
        """Remember just the editor cursor with the corresponding session history transition."""
        signature, location = previous
        current, after = self._location(include_look=location[-1] is not None)
        if current != signature:
            self._motion_history[signature, current] = location, after
            if len(self._motion_history) > 60:
                self._motion_history.pop(next(iter(self._motion_history)))

    def _history(self, redo: bool) -> None:
        before = self.doc.signature() if self._motion_history else None
        (self.doc.redo if redo else self.doc.undo)()
        if before is None:
            return
        current = self.doc.signature()
        transition = (before, current) if redo else (current, before)
        if pair := self._motion_history.get(transition):
            state = self.state
            if state.animation == pair[not redo][0] or state.animation not in self.doc.animations():
                state.animation, self.time, state.play_range, state.looping, look = pair[redo]
                state.key = None
                self.doc.animation_selected(state.animation)
                if look is not None:
                    self.doc.restore_bake_context(look)

    def undo(self) -> None:
        if self.doc is not None and self.doc.can_undo:
            self.pause()
            self.edit(self._history, False)

    def redo(self) -> None:
        if self.doc is not None and self.doc.can_redo:
            self.pause()
            self.edit(self._history, True)

    # ── the timeline ─────────────────────────────────────────────────────────

    @property
    def duration(self) -> float:
        return self.doc.duration(self.state.animation) if self.doc and self.state.animation else 0.0

    @property
    def track(self) -> Track | None:
        return self.doc.track(self.state.animation) if self.doc and self.state.animation else None

    @property
    def mesh(self):
        if self.state.kind == SPINE and self.doc and self.doc.state.mesh:
            return self.doc.mesh
        return None

    def frames(self) -> list[dict]:
        track = self.track
        return self.doc.frames(self.state.animation, track) if track else []

    def show_track(self) -> None:
        frames = self.frames()
        if self.state.key is not None:
            self.state.key = curves.index_at(frames, self.time)
        track = self.track
        self.state.track = track.label if track else ""
        if mesh := self.mesh:
            self.state.track = tr("Deform", "网格变形", "メッシュ変形") + " · " + self.doc.state.name
        self.curve.show(track, frames, self.duration or 1.0, selected=self.state.key,
                        play_range=self.state.play_range, context=(self._identity, self.state.animation),
                        fps=self.frame_rate, snap=self.state.snap, numbers=self.state.frame_numbers,
                        shots=tuple(k.time for k in self.camera.track().keys),
                        deforms=mesh.times if mesh else None,
                        markers=tuple(m.time for m in motion_edit.markers(self.doc.session, self.state.animation)) if self.doc else ())

    def _adjust(self, view: Viewport) -> None:
        if self.camera.track():
            self.pause()
        super()._adjust(view)

    def _show_time(self, seconds: float, *, follow=True) -> None:
        if follow and self.state.phase == READY:
            self.camera.follow(seconds)
        if self.guides.onion and not self.state.playing:
            self.guides.cursor = seconds
        self.curve.set_time(seconds)
        if self.state.frame_numbers:
            fps = self.frame_rate
            self.clock.value = f"{round(seconds * fps)} / {round(self.duration * fps)} f"
            self.short_clock.value = f"{round(seconds * fps)} f"
        else:
            self.clock.value = f"{seconds:.2f} / {self.duration:.2f} s"
            self.short_clock.value = f"{seconds:.2f} s"
        refresh(self.short_clock if self.shell.state.layout.narrow_stage else self.clock)

    def show_pose(self) -> None:
        """Put the model into the pose of the playhead."""
        self._show_time(self.time)
        if self.player is not None and self.state.phase == READY:
            self.doc.show(self.state.animation, self.time, playing=self.state.playing)

    def _preview_key(self, frame: dict | None) -> None:
        """Show a dragged key without recording intermediate mouse positions."""
        if self.state.phase != READY or self.doc is None:
            return
        if frame is None:
            self.show_pose()
        else:
            self._show_time(frame["time"])
            self.doc.show(self.state.animation, frame["time"], playing=False, preview=frame)

    def seek(self, seconds: float) -> None:
        if self.doc is not None:
            self.pause()
            self.doc.released()
            self.time = max(0.0, min(self.duration, seconds))
            if self.state.key is not None and self.state.key != curves.index_at(self.frames(), self.time):
                self.state.key = None
                self.show_track()
            self.show_pose()

    @property
    def frame_rate(self) -> float:
        if not self.doc:
            return 1 / FRAME
        if self.state.kind == LIVE2D:
            motion = self.doc.session.project.motions.get(self.state.animation, {})
            rate = motion.get("Meta", {}).get("Fps")
        else:
            project = self.doc.session.project
            rate = project.settings.get(self.state.animation, {}).get("fps", project.document.get("skeleton", {}).get("fps"))
        if type(rate) in (float, int) and 0 < rate <= 1000:
            return rate
        return 1 / FRAME

    def locate(self, seconds: float) -> None:
        """Move deliberately, selecting a key only when it is at the new time."""
        if self.duration <= 0 or not math.isfinite(seconds):
            return
        self.seek(seconds)
        self.state.key = curves.index_at(self.frames(), self.time)
        self.show_track()

    def toggle_grid(self, *, numbers: bool = False) -> None:
        if numbers:
            self.state.frame_numbers = not self.state.frame_numbers
        else:
            self.state.snap = not self.state.snap
        self.show_track()
        self._show_time(self.time)

    def step_frame(self, direction: int) -> None:
        self.locate(playback.step_frame(self.time, direction, self.frame_rate, self.duration))

    def step_key(self, direction: int) -> None:
        if mesh := self.mesh:
            for t in (mesh.times if direction > 0 else reversed(mesh.times)):
                if direction * (t - self.time) >= curves.SAME_TIME:
                    self.seek(t)
                    return
            return
        frames = self.frames()
        order = range(len(frames)) if direction > 0 else reversed(range(len(frames)))
        for index in order:
            if direction * (frames[index]["time"] - self.time) >= curves.SAME_TIME:
                self._key_selected(index)
                self.show_track()
                return

    def select_animation(self, name: str) -> None:
        if self.doc is None or name not in self.doc.animations():
            return
        if self.state.recording:
            self.recorder.toggle()
        self.pause()
        self.doc.released()
        state = self.state
        if name != state.animation:
            state.animation, state.key, state.play_range, self.time = name, None, None, 0.0
        self.doc.animation_selected(name)
        self.show_track()
        self.show_pose()

    def adopt(self, animation: str, view, skin: str | tuple[str, ...] = "", live: playback.LivePlayback | None = None,
              spine: playback.SpinePlayback | None = None) -> None:
        """Pause for editing and remember whether to resume on returning to the viewer."""
        if self.doc is None:
            return
        state = self.state
        incoming = live if state.kind == LIVE2D else spine
        same_cursor = (incoming is not None and animation == state.animation
                       and abs(self.time - incoming.seconds) < curves.SAME_TIME)
        if (animation or (spine and spine.setup)) and not same_cursor:
            self.select_animation(animation)
        if skin and state.kind == SPINE:
            self.doc.set_skin(skin)
        if incoming is not None:
            state.speed, state.looping = incoming.speed, incoming.looping
            if animation == state.animation:
                state.play_range = playback.restore_range(incoming.play_range, self.duration)
                if not same_cursor:
                    self.seek(incoming.seconds)
                self.show_track()
            self.doc.adopt_preview(incoming)
            self.show_pose()
        self._show(view)

    def toggle_play(self) -> None:
        if self.state.playing:
            self.pause()
        elif self.doc is not None and self.duration > 0 and self.state.phase == READY:
            self.doc.released()
            if self.state.key is not None:
                self.state.key = None
                self.show_track()
            _start, end = playback.clip(self.state.play_range, self.duration)
            if self.time >= end - 1e-3:
                self.time = _start
            self.state.playing = True
            self._play_task = asyncio.create_task(self._play())

    def pause(self) -> None:
        if self.doc is not None:
            self.doc.preview_paused = True
        if self.state.playing:
            self.state.playing = False
            task, self._play_task = self._play_task, None
            if task is not None and task is not asyncio.current_task():
                task.cancel()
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

    @property
    def seekable(self) -> bool:
        return self.duration > 0

    def set_speed(self, speed: float) -> None:
        self.state.speed = speed

    def set_range(self, start: float, end: float) -> None:
        start, end = max(0.0, start), min(self.duration, end)
        if end - start < 0.01:
            self.refused(tr("The range is empty.", "区间为空。", "範囲が空です。"))
            return
        self.state.play_range = None if (start, end) == (0.0, self.duration) else (start, end)
        self.show_track()

    def mark_range(self, start: bool) -> None:
        if self.duration:
            first, last = playback.clip(self.state.play_range, self.duration)
            self.set_range(*(self.time, last) if start else (first, self.time))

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
        try:
            self.doc.set_frames(self.state.animation, track, frames)
        except REFUSED as exc:
            self.refused(str(exc))
            self.show_track()
            self.show_pose()
            return
        self.doc.released()
        self.state.key = index
        if index is not None and index < len(frames):
            self.time = frames[index]["time"]
        self.changed()

    def add_key(self) -> None:
        """Key the track's present value, also one just set by hand, at the playhead."""
        if mesh := self.mesh:
            mesh.key()
            return
        track = self.track
        if track is None:
            return
        if self.state.kind == LIVE2D:
            if isinstance(track.key, tuple):
                write = self.doc.key_model if track.key[1] == "Model" else self.doc.key_part
                write(self.doc.values(self.state.animation, track, self.time)["value"])
                return
            self.doc.key_manual(track.key)
            return
        values = self.doc.values(self.state.animation, track, self.time)
        frames, index = curves.put(self.frames(), self.time, values)
        self.set_frames(frames, index)

    def delete_key(self) -> None:
        if mesh := self.mesh:
            if mesh.current is not None:
                mesh.key(remove=True)
            return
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
        before = self._location(include_look=self.state.kind == LIVE2D)
        if self.edit(self.doc.create_animation, name, duration):
            self.select_animation(self.doc.named(name))
            self._remember_motion(before)

    def clone_animation(self, name: str) -> None:
        self.pause()
        before = self._location(include_look=self.state.kind == LIVE2D)
        if self.edit(self.doc.clone_animation, self.state.animation, name):
            self.select_animation(self.doc.named(name))
            self._remember_motion(before)

    def bake_motion(self, name, bake, tracks):
        if (not tracks and not getattr(bake, "extras", 0)) or not self.doc or self.state.animation != bake.source or self.state.busy:
            raise ValueError(tr("Sample the current motion first.", "请先采样当前动作。", "現在のモーションをサンプリングしてください。"))
        self.pause()
        before = self._location(include_look=True)
        bake.commit(self.doc.session, name, tracks)
        self.changed()
        self.select_animation(name)
        self.doc.restore_bake_context(None)
        if self.state.kind == LIVE2D:
            self.doc.select_parameter(next(iter(tracks)))
        elif tracks:
            self.doc.select_track(*next(iter(tracks)))
        _, self.time, self.state.play_range, self.state.looping, _ = before[1]
        self.show_track()
        self.show_pose()
        self._remember_motion(before)

    def extract_motion(self, name: str, start: float, end: float, *, sound: bytes | None = None, match_runtime=True) -> None:
        self.pause()
        before = self._location(include_look=self.state.kind == LIVE2D)
        clip_edit.extract(self.doc.session, self.state.animation, name, start, end, sound=sound, match_runtime=match_runtime)
        self.changed()
        self.select_animation(name)
        self._remember_motion(before)

    def import_motions(self, clips, *, only_matching=False) -> None:
        self.pause()
        before = self._location(include_look=self.state.kind == LIVE2D)
        motion_files.attach(self.doc.session, clips, only_matching=only_matching)
        self.changed()
        self.select_animation(clips[0][1])
        self._remember_motion(before)

    def rename_animation(self, name: str) -> None:
        self.pause()
        before = self._location()
        motion_edit.rename(self.doc.session, self.state.animation, name)
        self.state.animation = name
        self.changed()
        self._remember_motion(before)

    def set_timing(self, timing: motion_edit.Timing, *, stretch: bool, fades=None, sound=None) -> None:
        self.pause()
        state = self.state
        before = self._location()
        previous = self.duration
        motion_edit.configure(self.doc.session, state.animation, timing, stretch=stretch, fades=fades, sound=sound)
        if stretch and previous > 0 and previous != timing.duration:
            self.time = self.time / previous * timing.duration
            if state.play_range:
                start, end = state.play_range
                state.play_range = (start / previous * timing.duration, end / previous * timing.duration)
        state.looping = timing.loop
        self.changed()
        self._remember_motion(before)

    def set_marker(self, index: int | None, marker: motion_edit.Marker | None) -> None:
        self.pause()
        motion_edit.edit_marker(self.doc.session, self.state.animation, index, marker)
        self.changed()
        if marker:
            self.locate(marker.time)

    def step_marker(self, direction: int) -> None:
        if self.doc and self.state.animation:
            rows = sorted(m.time for m in motion_edit.markers(self.doc.session, self.state.animation))
            if rows:
                order = rows if direction > 0 else rows[::-1]
                self.locate(next((t for t in order if (t - self.time) * direction > curves.SAME_TIME), order[0]))

    def delete_animation(self) -> None:
        self.pause()
        before = self._location()
        if self.edit(self.doc.delete_animation, self.state.animation):
            self._remember_motion(before)

    # ── the pointer ──────────────────────────────────────────────────────────

    def focus_selection(self):
        if self.state.phase != READY or not self.stage or self._dragging or not self.doc:
            return
        try:
            target = self.view.frame(self.doc.focus_points())
        except REFUSED as exc:
            self.refused(str(exc))
            return
        if target is not None:
            self._adjust(target)
        else:
            self.shell.notify("info", tr("Select a visible part or bone first.", "请先选中可见部件或骨骼。",
                                         "表示されているパーツやボーンを選択してください。"))

    def tapped(self, x: float, y: float) -> None:
        if self.state.phase == READY and self.stage is not None:
            self.doc.click(x, y)

    def drag_start(self, x: float, y: float) -> None:
        self._ignore_pan = False
        self._dragging = self.state.phase == READY and self.stage is not None and self.doc.drag_start(x, y)
        if self._dragging and self.state.recording:
            self.recorder.begin()

    def drag_move(self, x: float, y: float, dx: float, dy: float) -> None:
        if self._dragging:
            self.doc.drag_move(x, y)
            if self.recorder.take:
                self.recorder.update()
        elif not self._ignore_pan:
            self.pan(dx, dy)

    def drag_cancel(self) -> None:
        recording = bool(self.recorder.take)
        if recording:
            self._ignore_pan = True
            self.recorder.stop()
        if self._dragging or recording:
            self._dragging = False
            if self.doc:
                self.doc.drag_cancel()
                if recording:
                    self.show_pose()

    def drag_end(self, *, automatic=False) -> None:
        self._ignore_pan = automatic
        if self._dragging:
            self._dragging = False
            if self.recorder.take:
                self.recorder.finish()
            else:
                self.doc.drag_end()

    # ── background work ──────────────────────────────────────────────────────

    async def save_copy(self, folder: Path) -> Path:
        """Write the edited model with all editor data to a new folder in ``folder``."""
        self.pause()
        target = free_path(folder, f"{animation_render.safe_name(self.state.name)} edited")
        doc = self.doc
        model = await asyncio.to_thread(doc.save_copy, target, editor_timeline=doc.timeline_state())
        await asyncio.to_thread(self.recovery.dismiss, self._identity)
        if self._restored:
            await asyncio.to_thread(self.recovery.dismiss, self._restored)
            self._restored = None
        self._identity, self._recovery_token = uuid.uuid4().hex, None
        if doc is self.doc:
            self.state.saved, self.state.recovered, self.state.recovery_time = str(target), False, ""
            self.changed()
        return Path(model).parent

    async def export_animation(self, target: Path, options: animation_render.ExportOptions, *, keep_view: bool,
                               clips: tuple[animation_batch.Clip, ...] = (), reel=None) -> Path | None:
        self.pause()
        state = self.state
        if state.busy:
            return None
        self._cancel = False
        state.busy = (tr("Exporting the pose", "正在导出姿态", "ポーズを書き出し中") if options.format == "pose" else
                      tr("Exporting the animation", "正在导出动画", "アニメーションを書き出し中"))
        state.progress = 0.0
        doc, revision = self.doc, state.revision

        def cancelled():
            return self._cancel or doc is not self.doc or revision != state.revision

        def progress(part: float):
            state.progress = part

        async def render(clip, output, item, report):
            return await doc.export_animation(output, item, keep_view=keep_view, cancelled=cancelled,
                                              progress=report, motion_name=clip.key)

        try:
            if reel is not None:
                return await reel.export(self.player, target, options, keep_view=keep_view, editor=doc, origin=state.path,
                                         progress=progress, cancelled=cancelled)
            if clips:
                return await animation_batch.write_batch(target, clips, options, render, progress=progress, cancelled=cancelled)
            return await doc.export_animation(target, options, keep_view=keep_view, cancelled=cancelled, progress=progress)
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
        now = time.monotonic()
        if not force and now - self._recovery_at < app_config.get("recovery_interval"):
            return
        self._recovery_at = now
        doc, identity = self.doc, self._identity
        timeline = doc.timeline_state()
        token = doc.signature(), timeline if force or not state.playing else None
        if token == self._recovery_token:
            return
        capture = capture_recovery(doc.session, state.kind, project_overrides=None)
        capture.source = state.path or capture.source
        capture.editor_timeline = timeline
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
