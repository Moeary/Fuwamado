"""A Live2DViewerEX package whose skins change with a click: the open project and what is done to it."""
from __future__ import annotations

import copy
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

import flet as ft

from ...bootstrap import temp_dir
from ...config import app_config
from ...i18n import tr
from ...studio import live2dviewer_mod_project as mod
from ...studio.live2d_editor_mod_preview import mapped_mod_skin_preview
from ...studio.settings_manager import SettingsManager
from .jobs import Jobs

RECENT = 12


@dataclass(frozen=True)
class Known:
    file: Path
    name: str


@ft.observable
@dataclass
class ModState:
    view: int = 0  # raised when the project changed; pages read it again
    known: tuple[Known, ...] = ()
    busy: str = ""
    progress: float | None = None


def folder() -> Path:
    return Path(SettingsManager().get_output_dir("live2dviewer_mod"))


def find_projects(recent) -> tuple[Known, ...]:
    """The projects of the output folder and those opened elsewhere."""
    files = [Path(p).resolve() for p in recent]
    files += sorted(folder().resolve().glob(f"*/{mod.PROJECT_FILE_NAME}"))
    return tuple(Known(f, f.parent.name) for f in dict.fromkeys(files) if f.is_file())


class ModStore(Jobs):
    def __init__(self, shell):
        self.shell = shell
        self.state = ModState()
        self.project: mod.Live2DViewerModProject | None = None

    # ── reading ──────────────────────────────────────────────────────────────

    @property
    def models(self) -> list[dict]:
        return self.project.models if self.project else []

    def path(self, value: str) -> Path:
        return Path(value) if Path(value).is_absolute() else self.project.project_dir / value

    def triggers(self) -> list[dict]:
        """The ArtMeshes and hit areas that do nothing yet."""
        areas = self.project.data.get("artmesh_areas") or [] if self.project else []
        return [a for a in areas if a.get("id") and not str(a.get("motion") or "").strip()]

    @property
    def trigger(self) -> str:
        return str(self.project.data.get("selected_artmesh_id") or "") if self.project else ""

    def textures(self, model: dict) -> list[Path]:
        return mod.model_texture_paths(self.project, model["id"])

    def mapping(self, model: dict) -> dict[int, Path]:
        """Which picture of a skin takes the place of which texture of the main model."""
        return {int(m["target_index"]): self.path(m["source_texture"]) for m in model.get("texture_mappings") or [] if m["source_texture"]}

    # ── projects ─────────────────────────────────────────────────────────────

    def _recent(self):
        library = getattr(self.shell, "library", None)
        db = library.library if library else None
        values = db.collection("mod_recent") if db else None
        if values is None:
            values = app_config.get("mod_recent")
        return [path for path in values if isinstance(path, str)] if isinstance(values, list) else []

    def _remember(self, paths):
        library = getattr(self.shell, "library", None)
        if library and library.library:
            library.library.put_collection("mod_recent", paths)
        elif library is None or not library.state.loaded:
            app_config.set("mod_recent", paths)

    def refresh(self) -> None:
        self.state.known = find_projects(self._recent())

    def _set(self, project: mod.Live2DViewerModProject | None) -> None:
        self.project = project
        recent = [p for p in self._recent() if Path(p).is_file()]
        if project is not None:
            file = str(project.project_file)
            recent = [file, *(p for p in recent if p != file)][:RECENT]
        self._remember(recent)
        self.refresh()
        self.state.view += 1

    async def create(self, name: str) -> None:
        self._set(await self.run(tr("Creating the project", "正在创建工程", "プロジェクトを作成中"),
                                 lambda _p, _c: mod.create_empty_project(name, folder())))

    async def open(self, file: Path) -> None:
        self._set(await self.run(tr("Opening", "正在打开", "開いています"), lambda _p, _c: mod.load_project(file)))

    def close(self) -> None:
        self._set(None)

    def rename(self, name: str) -> None:
        old = str(self.project.project_file)
        self._set(mod.rename_project(self.project, name))
        self._remember([p for p in self._recent() if p != old])

    async def delete(self) -> None:
        project = self.project
        await self.run(tr("Deleting", "正在删除", "削除中"), lambda _p, _c: mod.delete_project_directory(project))
        self._set(None)

    # ── skins ────────────────────────────────────────────────────────────────

    async def add(self, sources, names: dict[Path, str] | None = None) -> int:
        """Add models or pictures; the first model of a project is the main one."""
        added, work = 0, temp_dir()
        work.mkdir(parents=True, exist_ok=True)
        for source in map(Path, sources):
            project, first = self.project, not self.models
            name = (names or {}).get(source) or (tr("Original", "原皮", "オリジナル") if first else source.name.split(".")[0])
            self._set(await self.run(
                tr(f"Importing {source.name}", f"正在导入 {source.name}", f"{source.name} を読み込み中"),
                lambda _p, _c, project=project, source=source, name=name: mod.add_model_to_project(
                    project, source, skin_name=name, temp_root=work)))
            added += 1
        return added

    def remove(self, model_id: str) -> None:
        self._set(mod.remove_model_from_project(self.project, model_id))

    async def move(self, model_id: str, index: int) -> None:
        project = self.project
        self._set(await self.run(tr("Changing the order", "正在调整顺序", "順序を変更中"),
                                 lambda _p, _c: mod.move_model_in_project(project, model_id, index)))

    def rename_skin(self, model_id: str, name: str) -> None:
        self._set(mod.rename_model_skin(self.project, model_id, name))

    def map(self, model_id: str, mapping: dict[int, Path]) -> None:
        self._set(mod.update_model_mappings(self.project, model_id, sorted(mapping.items())))

    def set_trigger(self, area: str) -> None:
        data = copy.deepcopy(self.project.data)
        data["selected_artmesh_id"] = area
        file = mod.save_project(self.project.project_dir, data)
        self._set(mod.load_project(file))

    # ── results ──────────────────────────────────────────────────────────────

    async def preview(self, model_id: str) -> Path:
        """The main model with a skin's pictures, as the package will show it."""
        project = self.project
        target = temp_dir() / f"mod-preview-{uuid.uuid4().hex}"

        def work(_progress, _cancelled) -> Path:
            with mapped_mod_skin_preview(project, model_id) as model:
                shutil.copytree(model.parent, target)
                return target / model.name

        return await self.run(tr("Preparing the preview", "正在准备预览", "プレビューを準備中"), work)

    async def export(self, destination: Path) -> Path:
        project = self.project
        built, target = await self.run(tr("Exporting", "正在导出", "書き出し中"),
                                       lambda _p, _c: mod.export_live2dviewer_mod(project, destination))
        self._set(built)
        return target
