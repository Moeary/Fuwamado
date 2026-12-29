"""Only the active shot is evaluated during editing. A saved track belongs to a motion."""
from __future__ import annotations

from dataclasses import replace

from ...core.models import LIVE2D
from ...core.motion_edit import set_camera
from ...presentation.viewport import Viewport
from ...studio import camera


class EditorCamera:
    def __init__(self, store):
        self.store = store
        self._source = None
        self._track = camera.Track()
        self._before = None
        self._last = None

    def track(self, name=None):
        doc = self.store.doc
        if not doc:
            return camera.Track()
        name = self.store.state.animation if name is None else name
        raw = doc.session.project.settings.get(name, {}).get("camera")
        if raw is not self._source:
            self._track = camera.Track.read(raw) if raw else camera.Track()
            self._source = raw
        return self._track

    def catalog(self, *, edited=True):
        store = self.store
        if not store.doc:
            return {}
        project = store.doc.session.project
        if store.state.kind == LIVE2D:
            names = store.doc.preview_keys(edited=edited)
        else:
            names = {name: name for name in project.settings}
        return {key: track for key, name in names.items() if (track := camera.track(project, name))}

    @property
    def baseline(self):
        """The static framing for motions without keys, including other batch entries."""
        return self._before or self.store.view

    def export_view(self, name, *, enabled, still):
        if not enabled:
            return None, None
        if still:
            return self.store.player._view_transform, None
        shot = self.track(name)
        if shot:
            return None, shot
        if self._before is not None:
            return (self._before.zoom, self._before.x, self._before.y), None
        return self.store.player._view_transform, None

    def follow(self, seconds):
        store = self.store
        shot = self.track()
        stamp = store.state.animation, seconds, store.state.playing, id(shot)
        if self._last == stamp:
            return  # a manual adjustment stays put until the next seek
        self._last = stamp
        if not shot:
            if self._before is not None:
                store._show(self._before)
                self._before = None
            return
        if self._before is None:
            self._before = store.view
        view = Viewport(*shot.at(seconds))
        if view != store.view or not store.state.playing:
            store._show(view, moving=store.state.playing)

    def apply(self, shot):
        store = self.store
        if not store.doc or not store.state.animation or store.state.busy:
            return False
        store.pause()
        return store.edit(set_camera, store.doc.session, store.state.animation, shot)

    def capture(self):
        store = self.store
        if not store.doc or not store.state.animation or store.state.busy:
            return
        store.pause()
        view, shot = store.view, self.track()
        original = shot.key(store.time)
        key = camera.Key(original.time if original else store.time, view.zoom, view.x, view.y,
                         original.ease if original else "smooth")
        self.apply(replace(shot.change(store.time, key), enabled=True))
