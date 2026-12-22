"""Writing a PSD back without the editor: any PSD this app or LpkUnpackerGUI exported, with its description beside it."""
from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

import flet as ft

from ...bootstrap import temp_dir
from ...core.results import results_dir
from ...i18n import tr
from ...studio import psd_tasks
from .jobs import Jobs, free_path


@ft.observable
@dataclass
class PsdState:
    psds: tuple[Path, ...] = ()  # the first one wins where they overlap
    metadata: Path | None = None  # only when it is not beside the PSD
    name: str = ""
    output: str = ""
    shared: bool = False
    outcome: psd_tasks.Outcome | None = None
    busy: str = ""
    progress: float | None = None


class PsdStore(Jobs):
    def __init__(self, shell):
        self.shell = shell
        self.state = PsdState(output=results_dir("psd"))

    def _set(self, psds: tuple[Path, ...]) -> None:
        state = self.state
        if psds[:1] != state.psds[:1]:
            state.metadata, state.shared = None, False
            state.name = psds[0].stem if psds else ""
        state.psds, state.outcome = psds, None

    @staticmethod
    def recognizes(path: Path) -> bool:
        """Whether a PSD was exported from a model, so that it can be written back."""
        return path.suffix.lower() == ".psd" and psd_tasks.metadata_of(path).is_file()

    def add(self, paths) -> None:
        self._set(tuple(dict.fromkeys((*self.state.psds, *(Path(p).resolve() for p in paths)))))

    def remove(self, path: Path) -> None:
        self._set(tuple(p for p in self.state.psds if p != path))

    def shift(self, index: int, by: int) -> None:
        order = list(self.state.psds)
        order.insert(index + by, order.pop(index))
        self._set(tuple(order))

    def metadata(self) -> Path | None:
        """The description of a single PSD, which holds where each layer came from."""
        psds = self.state.psds
        found = self.state.metadata or (psd_tasks.metadata_of(psds[0]) if psds else None)
        return found if found is not None and found.is_file() else None

    def missing(self) -> list[Path]:
        psds = self.state.psds
        if len(psds) == 1:
            return [] if self.metadata() else [psds[0]]
        return [p for p in psds if not psd_tasks.metadata_of(p).is_file()]

    def shared_ids(self) -> list[str]:
        """ArtMeshes that would change as well because they use the same pixels."""
        return psd_tasks.shared_ids(self.state.psds[0], self.metadata()) if len(self.state.psds) == 1 and self.metadata() else []

    async def write_back(self) -> psd_tasks.Outcome:
        state = self.state
        target = free_path(Path(state.output).expanduser(), psd_tasks.sanitize_project_name(state.name or state.psds[0].stem))
        options = {"output": target, "name": state.name, "allow_shared": state.shared,
                   "metadata": state.metadata if len(state.psds) == 1 else None}
        psds = state.psds
        state.outcome = await self.run(
            tr("Writing the PSD back", "正在回写 PSD", "PSD を書き戻し中"),
            lambda progress, cancelled: psd_tasks.write_back(psds, progress=progress, cancelled=cancelled, **options))
        return state.outcome

    async def compare(self) -> dict:
        """The report for ``show_comparison``; its ``folder`` is the caller's to remove."""
        outcome = self.state.outcome
        folder = temp_dir() / f"compare-{uuid.uuid4().hex}"
        folder.parent.mkdir(parents=True, exist_ok=True)
        try:
            report = await self.run(
                tr("Comparing", "正在生成对比", "比較中"),
                lambda progress, cancelled: psd_tasks.compare(outcome.metadata, outcome.textures, folder, progress=progress, cancelled=cancelled))
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return {**report, "folder": folder}
