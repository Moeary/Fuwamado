"""How a Live2D model looks: its skins, its textures and the PSDs made from them."""
from __future__ import annotations

import asyncio
import shutil
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import flet as ft

from ...bootstrap import temp_dir
from ...i18n import tr
from ...studio import psd_tasks, toolchain
from ...studio.live2dviewer_mod_project import read_artmesh_areas
from ..services import desktop

ORIGINAL = "original"
EXPORT, PAINT, WRITE_BACK, DONE = 1, 2, 3, 4


def _stamp(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _seconds(text: str) -> float:
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return 0.0


@dataclass(frozen=True)
class PsdExport:
    """What the export dialog asks for."""

    name: str
    mode: str = psd_tasks.MESH
    selected: bool = False  # only the selected ArtMeshes
    packed: bool = True
    single_layer: bool = False
    longest: int = 0  # px of the pose's longer side; 0 keeps the model's size


@ft.observable
@dataclass
class LookState:
    texture: int = 0
    view: int = 0  # raised when the lists changed


class Appearance:
    def __init__(self, doc):
        self.doc = doc
        self.store = doc.store
        self.session = doc.session
        self.state = LookState()
        self._exported: dict[Path, int] = {}  # when a PSD was written here, to tell the user's own saving from it
        self._seen: dict[Path, int] = {}

    def _changed(self) -> None:
        self.state.view += 1
        self.store.changed()

    # ── skins ────────────────────────────────────────────────────────────────

    def skins(self) -> list[dict]:
        return [{**s, "name": tr("Original", "原始", "オリジナル")} if s["id"] == ORIGINAL else s for s in self.session.skin_state_snapshot()["entries"]]

    def apply(self, skin: str) -> None:
        self.store.edit(self.session.apply_skin, skin)

    def capture(self, name: str) -> bool:
        return self.store.edit(self.session.capture_skin, name)

    def rename(self, skin: str, name: str) -> None:
        self.store.edit(self.session.rename_skin, skin, name)

    def remove(self, skin: str) -> None:
        self.store.edit(self.session.remove_skin, skin)

    async def inspect(self, source: Path) -> dict:
        """The textures in a model, package, folder or picture, and whether they fit without asking."""
        return await self.store.run(tr("Reading the textures", "正在读取贴图", "テクスチャを読み込み中"),
                                    lambda _progress, _cancelled: self.session.inspect_skin_source(source))

    def import_skin(self, source: Path, name: str, mapping: dict[int, Path] | None) -> bool:
        return self.store.edit(self.session.import_skin, source, name, mapping=mapping, activate=True)

    async def export_skin(self, skin: str, target: Path) -> Path:
        await self.store.run(tr("Exporting the skin", "正在导出皮肤", "スキンを書き出し中"),
                             lambda _progress, _cancelled: self.session.export_skin(skin, target))
        return target

    def triggers(self) -> list[dict]:
        """The hit areas and ArtMeshes a click may change the skin with: those without a motion."""
        return [a for a in read_artmesh_areas(self.session.model_path) if not a["motion"]]

    async def export_package(self, skins: tuple[str, ...], trigger: str | None, target: Path) -> Path:
        """A ViewerEX package that goes through ``skins`` with every click on ``trigger``."""
        await self.store.run(tr("Exporting the package", "正在导出换装包", "パッケージを書き出し中"),
                             lambda _progress, _cancelled: self.session.export_viewerex(skins, target, trigger_id=trigger))
        return target

    # ── textures ─────────────────────────────────────────────────────────────

    @property
    def texture(self) -> int:
        return min(self.state.texture, len(self.session.texture_paths) - 1)

    def texture_path(self) -> Path:
        return self.session.texture_paths[self.texture]

    def replace_texture(self, source: Path) -> bool:
        return self.store.edit(self.session.replace_texture, self.texture, source)

    async def edit_texture(self) -> None:
        """Open the working texture in a painting program; ``watch`` takes over what it saves."""
        await asyncio.to_thread(desktop.open_with, self.texture_path(), toolchain.find_image_editor())

    async def save_texture(self, target: Path) -> None:
        await asyncio.to_thread(target.write_bytes, self.session._texture_data[self.texture])

    # ── PSDs ─────────────────────────────────────────────────────────────────

    @property
    def project(self):
        return self.session.psd_project

    def psds(self) -> list[psd_tasks.PsdFile]:
        return psd_tasks.psd_files(self.project)

    def versions(self) -> list[psd_tasks.Version]:
        return psd_tasks.versions(self.project)

    def _painted(self, psd: psd_tasks.PsdFile) -> int:
        """When the user saved the PSD, 0 for one that is still as it was exported."""
        stamp = _stamp(psd.path)
        if psd.path in self._exported:
            return stamp if stamp != self._exported[psd.path] else 0
        created = _seconds(psd.created) * 10**9
        return stamp if stamp > created + 2 * 10**9 else 0

    def progress(self) -> tuple[int, psd_tasks.PsdFile | None, psd_tasks.Version | None]:
        """How far the way through a PSD is: export (1), paint (2), write back (3), done (4), and with which."""
        files = self.psds()
        if not files:
            return EXPORT, None, None
        psd = max(files, key=lambda f: _stamp(f.path))
        painted = self._painted(psd)
        if not painted:
            return PAINT, psd, None
        version = next((v for v in self.versions() if psd.path.name in v.sources and _seconds(v.created) * 10**9 >= painted - 10**9), None)
        return (WRITE_BACK if version is None else DONE), psd, version

    def watch(self) -> None:
        """Called regularly: tell when a painting program saved a PSD."""
        stamps = {f.path: _stamp(f.path) for f in self.psds()}
        saved = [p for p, stamp in stamps.items() if self._seen.get(p, stamp) != stamp and self._exported.get(p) != stamp]
        self._seen = stamps
        if saved:
            self.state.view += 1
            self.store.shell.notify("info", tr("The PSD was saved", "PSD 已保存", "PSD が保存されました"),
                                    tr("Write it back to see it on the model.", "回写后即可在模型上看到。", "書き戻すとモデルに反映されます。"),
                                    tr("Write back", "回写", "書き戻す"), lambda: self.store.shell.editing.look.write_back(saved[0]))

    def _skin_context(self) -> dict:
        active = next(s for s in self.skins() if s["id"] == self.session.active_skin_id)
        return {"id": active["id"], "name": active["name"], "working_modified": self.session.skin_modified}

    async def export_psd(self, wanted: PsdExport) -> Path:
        store, doc, session = self.store, self.doc, self.session
        store.pause()
        pose, mesh, skin = doc.pose(store.state.animation, store.time), doc.mesh(), self._skin_context()
        first = None if self.project else session.capture_export_snapshot(skin_source=skin)
        snapshot = session.capture_export_snapshot(skin_source=skin)
        options = {
            "name": wanted.name, "mode": wanted.mode, "parameters": pose, "snapshot": snapshot, "mesh_data": mesh, "skin_source": skin,
            "parts": doc.part_opacities(store.state.animation, store.time), "drawables": doc.multipliers(), "packed": wanted.packed, "single_layer": wanted.single_layer,
            "selection": doc.state.selection if wanted.selected else None, "region": doc.region if wanted.selected else None,
            "limits": {"mesh_max_dimension": wanted.longest}}
        project = self.project

        def work(progress, cancelled):
            base = project or psd_tasks.create_project(first, session.root / "psd", cancelled=cancelled)
            return psd_tasks.export_psd(base, progress=progress, cancelled=cancelled, **options)

        try:
            outcome = await store.run(tr("Exporting a PSD", "正在导出 PSD", "PSD を書き出し中"), work)
        finally:
            for lease in (first, snapshot):
                if lease is not None:
                    lease.close()
        session.bind_psd_project(outcome.project)
        self._exported[outcome.path] = self._seen[outcome.path] = _stamp(outcome.path)
        self._changed()
        return outcome.path

    async def write_back(self, psds: Iterable[Path], name: str, *, allow_shared: bool = False) -> psd_tasks.Outcome:
        """Edited PSDs become a version of the textures, which is put on as a new skin."""
        psds, project = list(psds), self.project
        if project is None:
            raise ValueError(tr("Export a PSD of this model first.", "请先从此模型导出 PSD。", "先にこのモデルから PSD を書き出してください。"))
        outcome = await self.store.run(
            tr("Writing the PSD back", "正在回写 PSD", "PSD を書き戻し中"),
            lambda progress, cancelled: psd_tasks.write_back(psds, project=project, name=name, allow_shared=allow_shared,
                                                             progress=progress, cancelled=cancelled))
        self.session.bind_psd_project(outcome.project)
        self._changed()
        await self.use_version(outcome.token, name)
        return outcome

    def _project_file(self) -> str:
        return self.project.project_file.relative_to(self.session.root).as_posix()

    def skin_of(self, token: str) -> dict | None:
        return self.session.find_psd_skin(self._project_file(), token)

    async def use_version(self, token: str, name: str = "") -> bool:
        """Put a version on; the first time it becomes a skin."""
        project, session = self.project, self.session
        if (record := self.skin_of(token)) is not None:
            return self.store.edit(session.apply_skin, record["id"])
        model = await self.store.run(tr("Preparing the textures", "正在准备贴图", "テクスチャを準備中"),
                                     lambda _progress, _cancelled: psd_tasks.version_model(project, token))
        names = {s["name"].casefold() for s in self.skins()}
        base = chosen = name.strip() or "PSD"
        number = 1
        while chosen.casefold() in names:
            number += 1
            chosen = f"{base} {number}"

        def add():
            session.validate_texture_package(model)
            session.import_psd_skin(model, chosen, project_file=self._project_file(), version=token,
                                    metadata={"export_skin": psd_tasks.version_skin(project, token)})

        done = self.store.edit(add)
        self.state.view += 1
        return done

    async def compare(self, token: str) -> dict:
        """The report of ``psd_comparison``; its ``folder`` is the caller's to remove."""
        self.store.pause()
        mesh, project = self.doc.mesh(), self.project
        folder = temp_dir() / f"compare-{uuid.uuid4().hex}"
        try:
            report = await self.store.run(
                tr("Comparing", "正在生成对比", "比較中"),
                lambda progress, cancelled: psd_tasks.compare_version(project, token, folder, mesh_data=mesh, progress=progress,
                                                                      cancelled=cancelled))
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return {**report, "folder": folder}

    async def replace_psd(self, path: Path, edited: Path) -> bool:
        def work() -> bool:
            with edited.open("rb") as stream:
                if stream.read(4) != b"8BPS":
                    raise ValueError(tr("The file is not a PSD.", "文件不是 PSD。", "PSD ファイルではありません。"))
            shutil.copyfile(edited, path)
            return True

        done = await asyncio.to_thread(work)
        self._changed()
        return done

    async def edit_psd(self, path: Path) -> None:
        await asyncio.to_thread(desktop.open_with, path, toolchain.find_photoshop())
