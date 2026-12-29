"""Rebind local arrangement drafts to library IDs, separately from portable, path-free recipe files."""
from __future__ import annotations

import asyncio
import logging
import math
import sqlite3
from dataclasses import replace
from pathlib import Path

from ...core import cast_render
from ...core.cast import Cast
from ...core.montage import Reel
from ...core.runtimes import demo_model
from ...i18n import tr
from ...presentation import montage_edit
from ...presentation.cast_edit import Draft
from .jobs import REFUSED

_log = logging.getLogger(__name__)


def _pointer(data, count, end):
    i, t = data["index"], data["time"]
    if type(i) is not int or type(t) not in (int, float) or not math.isfinite(t):
        raise ValueError("Invalid selection")
    return min(count - 1, max(0, i)), max(0., min(t, end))


class Drafts:
    """Never read paths from a draft. Only entries in the current local library can be loaded automatically."""

    def __init__(self, trial):
        self.session = trial
        self.db = trial.shell.library.library
        self.key = self._key(trial.origin)
        self.name = "editor" if trial.doc else "viewer"
        self.loading = None
        self._pending = None
        self._warned = False
        self.restored = False
        self.last_cast = self.last_reel = None

    def _key(self, path):
        if not self.db or not path:
            return None
        if Path(path) == demo_model():
            return "@lumi"
        return self.db.model_id(path)

    def _get(self, section):
        return self.db.record(self.key, section, self.name) if self.key else None

    def start(self):
        trial = self.session
        if not self.key:
            return
        store = trial.store
        if not store.reel_data and not store.sequence_draft and (saved := self._get("sequence")):
            try:
                reel = Reel.read(saved["reel"], trial.clips)
                i, t = _pointer(saved, len(reel.sections), reel.duration)
                arrangement = montage_edit.Arrangement(tuple(s.take for s in reel.sections), i)
                store.sequence_draft = (trial.clips, montage_edit.Draft(arrangement), t)
                store.reel_data = saved["reel"]
                self.last_reel = saved
            except (*REFUSED, TypeError, IndexError, OverflowError) as exc:
                _log.warning("Could not restore a sequence draft: %s", exc)
        if trial.key in trial.shell.casts or not (saved := self._get("cast")):
            return
        try:
            refs = Cast.references(saved["cast"])
            if not isinstance(saved["models"], list) or len(saved["models"]) != len(refs):
                raise ValueError("Incomplete cast links")
            if refs:
                self.loading = asyncio.create_task(self._open(saved))
            else:
                self._restore(saved, ())
        except (*REFUSED, TypeError, IndexError, OverflowError) as exc:
            self._unavailable(exc)

    def _restore(self, saved, extras):
        trial = self.session
        cast = Cast.read(saved["cast"], trial.primary, extras)
        i, t = _pointer(saved, len(cast.layers), cast.duration)
        trial.draft = Draft(cast, i, t)
        self.last_cast = saved
        self.restored = True

    def _unavailable(self, exc):
        _log.warning("Could not restore cast: %s", exc)
        self.session.notice = tr(
            "A previous draft needs a model or motion. Check your library before editing a new draft.",
            "旧草稿缺少模型或动作。请先检查资源库，编辑新草稿会替换旧稿。",
            "下書きのモデルかモーションがありません。新規編集の前にライブラリを確認してください。")

    async def _open(self, saved):
        trial = self.session
        entries = {e.id: e for e in trial.shell.library.state.entries if not e.missing}
        try:
            sources = []
            for key in saved["models"]:
                if not trial.valid():
                    return
                entry = entries.get(key)
                path = demo_model() if key == "@lumi" else entry.path if entry else None
                if not path:
                    raise ValueError("A cast model is currently unavailable")
                source = await cast_render.open_source(Path(path))
                sources.append(replace(source, name=entry.title) if entry else source)
            if trial.valid():
                self._restore(saved, sources)
        except Exception as exc:
            self._unavailable(exc)
        finally:
            self.loading = None
            if trial.valid():
                trial.shell.state.arrangement_id += 1

    def _save(self, section, payload):
        self.db.put_record(self.key, section, payload, self.name)
        if callback := self.session.shell.library.on_change:
            callback()

    def schedule(self):
        if not self.key:
            self._temporary()
            return
        if self._pending:
            self._pending.cancel()
        self._pending = asyncio.get_running_loop().call_later(.6, self.flush)

    def _temporary(self):
        if self._warned or not self.session.valid():
            return
        self._warned = True
        self.session.shell.notify("warning",
            tr("This draft is temporary", "这份编排仅在本次会话保留", "この下書きは一時的です"),
            tr("Save a recipe to continue later. Local drafts require all models in the library.",
               "请保存清单以便下次继续。所有角色都在资源库中时，编排会自动保存。",
               "続きはリストに保存してください。全モデルがライブラリにあると下書きは自動保存されます。"))

    def flush(self):
        if self._pending:
            self._pending.cancel()
            self._pending = None
        trial = self.session
        if not self.key or not trial.valid():
            return
        try:
            if not self.loading and (trial.draft.cast != trial.original or self.restored or trial.key in trial.shell.casts):
                cast, i, t = trial.draft.snapshot
                models = [self._key(s.path) for s in cast.extras]
                if all(models):
                    data = dict(cast=cast.data(), models=models, index=i, time=t)
                    if data != self.last_cast:
                        self._save("cast", data)
                        self.last_cast = data
                else:
                    self._temporary()
            store = trial.store
            if store.reel_data:
                i, t = 0, 0.
                if store.sequence_draft and store.sequence_draft[0] == trial.clips:
                    _, draft, t = store.sequence_draft
                    i = draft.current.selected
                data = dict(reel=store.reel_data, index=i, time=t)
                if data != self.last_reel:
                    self._save("sequence", data)
                    self.last_reel = data
        except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
            trial.shell.failed(tr("Could not save the arrangement draft", "无法保存编排草稿", "下書きを保存できません"), exc)

    async def stop(self):
        if self.loading:
            await self.loading
