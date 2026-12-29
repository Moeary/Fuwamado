"""Constrain the renderer's clock before a frame is drawn, even when the UI is busy."""
from __future__ import annotations

import math

from ..studio.camera import Track


class WindowPlayer:
    """An app-only transport command. Offline copies use their own export range."""

    def set_play_window(self, span: tuple[float, float] | None, *, loop: bool) -> None:
        self._send("play_window", list(span) if span else None, loop, key="play_window")

    def set_cameras(self, tracks: dict[str, Track]) -> None:
        """The mapping uses native motion keys so a batch clone selects the right shot."""
        self._send("camera_tracks", {name: track.data() for name, track in tracks.items() if track}, key="camera_tracks")

    def _remember(self, held, command) -> None:
        if command[0] == "camera_tracks":
            held.pop(command[0], None)
            if command[1]:
                held[command[0]] = command
            return
        if command[0] != "play_window":
            super()._remember(held, command)
            return
        held.pop("play_window", None)
        if command[1] is not None:
            held["play_window"] = command


class WindowRenderer:
    """Shared by the two app renderers. Paused seeks may inspect either side of the marks."""

    _window: tuple[float, float, bool] | None = None

    _cameras: dict[str, Track] | None = None
    _manual_view = (1., 0., 0.)
    _active_camera = None

    def _apply_camera(self, name, seconds):
        track = self._cameras.get(name) if self._cameras else None
        view = track.at(seconds) if track else None
        if self._active_camera != view:
            super().command("view", *(view or self._manual_view))
            self._active_camera = view

    def command(self, name, *args):
        if name == "camera_tracks":
            self._cameras = {key: Track.read(data) for key, data in args[0].items()}
            if not self._cameras:
                self._apply_camera(None, 0.)
            return None
        if name == "view":
            self._manual_view = args
            self._active_camera = None
        if name == "play_window":
            span, loop = args
            if span is None:
                self._window = None
            else:
                start, end = span
                if not (0 <= start < end and math.isfinite(end) and end - start >= 1e-6):
                    raise ValueError("Expected a finite, positive playback interval")
                self._window = start, end, loop
            return None
        return super().command(name, *args)

    def draw_window(self, delta, time, *, reacting=False):
        """Seek only on a boundary. Keep the overshoot when looping, including at high speed."""
        if self._window is None or delta <= 0 or reacting:
            return self._draw_step(delta)
        start, end, loop = self._window
        if time < start or time >= end:
            self._window_start(start)
            time = start
        if time + delta < end - 1e-9:
            return self._draw_step(delta)
        length = end - start
        if not loop:
            # At its full duration the runtime can wrap to frame zero. Preserve
            # the last picture but still report markers on the final key.
            epsilon = min(1e-5, length / 2) if end >= self._window_duration() - 1e-6 else 0.
            state = self._draw_step(max(0.0, end - time - epsilon))
            if epsilon:
                self._pass_events(end, hold=True)
                state["_events"].extend(self.events)
                self.events.clear()
            return {**state, "completed": True}
        # Split the event intervals, drawing only the visible frame. A seek
        # alone would discard the events on either side of the loop.
        crossed = max(1, math.floor((time + delta - start + 1e-9) / length))
        remainder = max(0., time + delta - start - crossed * length)
        self._pass_events(end)
        if crossed > 1:
            before = len(self.events)
            self._window_start(start)
            self._pass_events(end)
            cycle = self.events[before:]
            # The history holds 128 rows. Bound work after long UI stalls.
            if cycle and crossed > 2:
                self.events.extend((cycle[-128:] * min(128, crossed - 2))[-128:])
        self._window_start(start)
        self.iterations += crossed
        return {**self._draw_step(remainder), "loops_crossed": crossed}

    def _draw_step(self, delta):
        return super().draw(delta)
