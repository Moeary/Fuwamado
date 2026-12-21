"""PSD exchange with a model: export layers, write edited ones back, keep every version.

The pages of LpkUnpackerGUI held these steps; here they are plain functions
that block, for a thread.  The heavy part runs in a process of its own
(``psd_worker``), which a cancelled task ends.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
import tempfile
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.studio.psd_project import (
    Live2DPSDProject, PsdSnapshotRequest, commit_pose_export_stage, create_multi_repack_dir,
    create_repack_dir, discard_pose_export_stage, find_composite_entry, find_pose_scheme, find_repack_entry,
    prepare_repack_preview_workspace, record_multi_repack, record_repack, resolve_project_path, sanitize_project_name,
    save_project,
)
from app.studio.psd_worker import decode_result, decode_stage, publish_output, run_psd_job, snapshot_payload

MESH, COMPONENTS = "mesh", "atlas-components"
REPACK, COMPOSITE = "repack", "composite"
Progress = Callable[[float], None]
Cancelled = Callable[[], bool]


@dataclass(frozen=True)
class PsdFile:
    """A PSD the project exported."""

    path: Path
    name: str
    mode: str
    created: str
    scheme: str = ""

    @property
    def metadata(self) -> Path:
        return metadata_of(self.path)


@dataclass(frozen=True)
class Version:
    """Textures written back from one PSD or several, or an older project's composition of such results."""

    token: str  # "repack:…" or "composite:…", what a skin remembers as its origin
    name: str
    created: str
    sources: tuple[str, ...]
    comparable: bool


@dataclass
class Outcome:
    project: Live2DPSDProject | None
    path: Path  # the PSD, or the folder with the textures
    token: str = ""
    warnings: list[str] = field(default_factory=list)
    affected: tuple[str, ...] = ()  # ArtMeshes changed though they were not exported
    textures: dict[int, Path] = field(default_factory=dict)
    metadata: Path | None = None


def metadata_of(psd: Path) -> Path:
    return psd.with_suffix(".lpkpsd.json")


def _report(progress: Progress | None):
    return (lambda value, _message: progress(max(0, min(100, value)) / 100)) if progress else None


@contextmanager
def _job_dir(parent: Path, prefix: str):
    parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _check(cancelled: Cancelled | None) -> None:
    if cancelled is not None and cancelled():
        raise InterruptedError("PSD task cancelled")


# ── exporting ────────────────────────────────────────────────────────────────


def create_project(snapshot, folder: Path, *, progress: Progress | None = None, cancelled: Cancelled | None = None) -> Live2DPSDProject:
    """The project that keeps an editor's PSDs, with ``snapshot`` as its unchanged base."""
    folder = folder.resolve()
    if folder.exists():
        raise ValueError(f"PSD project already exists: {folder}")
    with _job_dir(folder.parent, ".psd-init-task-") as job_dir:
        request = PsdSnapshotRequest(export_request=snapshot, source_origin="appearance")
        job = {"operation": "initialize", "project_dir": str(folder), "project_name": folder.name,
               "snapshot": snapshot_payload(request, job_dir / "legacy-snapshot")}
        try:
            result = run_psd_job(job, job_dir, progress=_report(progress), cancelled=cancelled)
            _check(cancelled)
        except BaseException:
            marker = folder / ".psd-init-owner"
            if marker.is_file() and marker.read_text(encoding="utf-8") == job_dir.name:
                shutil.rmtree(folder, ignore_errors=True)
            raise
    return Live2DPSDProject(Path(result["project_dir"]), Path(result["project_file"]), result["data"])


def _numbers(values) -> dict[str, float]:
    found = {str(key): float(value) for key, value in dict(values or {}).items()}
    if not all(math.isfinite(value) for value in found.values()):
        raise ValueError("Pose parameters and opacities must be finite.")
    return found


def export_psd(project: Live2DPSDProject, *, name: str, mode: str, parameters: dict[str, float], snapshot=None,
               parts: dict[str, float] | None = None, drawables: dict[str, float] | None = None,
               selection: Iterable[str] | None = None, region: dict | None = None, mesh_data: dict | None = None,
               skin_source: dict | None = None, packed: bool = True, single_layer: bool = False, limits: dict | None = None,
               progress: Progress | None = None, cancelled: Cancelled | None = None) -> Outcome:
    """Write the model, or only the ArtMeshes of ``selection``, to a PSD of the project.

    ``MESH`` draws the pose as it looks, ``COMPONENTS`` the pixels of the textures.
    """
    chosen = None if selection is None else list(dict.fromkeys(selection))
    if chosen == []:
        raise ValueError("Select at least one ArtMesh.")
    parameters, parts, drawables = _numbers(parameters), _numbers(parts), _numbers(drawables)
    pose = {"parameters": parameters, "parts": parts, "drawables": drawables}
    mesh_data = copy.deepcopy(mesh_data)
    if mesh_data is not None:
        mesh_data["selection_pose"] = pose
    identifier = f"{'selection' if chosen else 'model'}-{datetime.now():%Y%m%d-%H%M%S-%f}"
    source = (PsdSnapshotRequest(source_origin="appearance", skin_source=skin_source, export_request=snapshot) if snapshot is not None
              else PsdSnapshotRequest(str(project.base_model_json), source_origin="original", skin_source=skin_source))
    with _job_dir(project.project_dir / ".psd-staging", "task-") as job_dir:
        request = {
            "project_dir": str(project.project_dir), "project_file": str(project.project_file),
            "project_data": copy.deepcopy(project.data), "snapshot": snapshot_payload(source, job_dir / "legacy-snapshot"),
            "name": name, "scheme_id": identifier, "priority": 0, "parameters": parameters, "skin_source": skin_source,
            "selection": {"drawable_ids": chosen, "region": region, "parts": parts, "drawables": drawables, "pose": pose} if chosen else None,
            "pose_source": "preview", "parameter_preset_id": ""}
        job = {"source_path": str(project.base_model_json), "output_dir": str(project.project_dir / "psd" / identifier),
               "mode": mode, "parameter_values": parameters, "pose_name": name, "output_name": identifier,
               "resource_limits": dict(limits or {}), "selected_drawable_ids": chosen, "selection_region": region,
               "mesh_data": mesh_data, "pose_stage_request": request, "atlas_layout": "packed" if packed else "original",
               "atlas_single_layer": single_layer and mode == COMPONENTS}
        payload = run_psd_job(job, job_dir, progress=_report(progress), cancelled=cancelled)
        result, stage = decode_result(payload["result"]), decode_stage(payload["stage"])
        try:
            _check(cancelled)
            project = commit_pose_export_stage(project, stage)
        except BaseException:
            discard_pose_export_stage(stage)
            raise
    return Outcome(project, stage.rebase_path(result.psd_path), warnings=list(result.warnings),
                   metadata=stage.rebase_path(result.metadata_path) if result.metadata_path else None)


def psd_files(project: Live2DPSDProject | None) -> list[PsdFile]:
    """The PSDs that still exist, newest first."""
    if project is None:
        return []
    found = [(item, str(item.get("name") or item.get("id") or ""), str(item.get("id") or ""))
             for item in project.data.get("pose_schemes") or [] if item.get("psd")]
    found += [(item, Path(item["psd"]).stem, "") for item in project.data.get("psd_exports") or [] if item.get("psd")]
    files = {resolve_project_path(project, item["psd"]): PsdFile(
        resolve_project_path(project, item["psd"]), name, str(item.get("mode") or ""),
        str(item.get("updated_at") or item.get("created_at") or ""), scheme) for item, name, scheme in found}
    return sorted((f for path, f in files.items() if path.is_file()), key=lambda f: f.created, reverse=True)


def shared_ids(psd: Path, metadata: Path | None = None) -> list[str]:
    """ArtMeshes outside the exported selection that use the same texture pixels."""
    try:
        data = json.loads((metadata or metadata_of(psd)).read_text(encoding="utf-8"))
        if data.get("mode") not in (MESH, COMPONENTS) or not isinstance(data.get("selection"), dict):
            return []
        return sorted({str(item["unselected_id"]) for item in data["selection"].get("shared_regions", [])
                       if isinstance(item, dict) and item.get("unselected_id")})
    except (OSError, ValueError, TypeError):
        return []


# ── writing back ─────────────────────────────────────────────────────────────


def write_back(psds: Iterable[Path], *, project: Live2DPSDProject | None = None, output: Path | None = None, name: str = "",
               metadata: Path | None = None, allow_shared: bool = False, limits: dict | None = None,
               progress: Progress | None = None, cancelled: Cancelled | None = None) -> Outcome:
    """Put the pixels of edited PSDs into the textures they came from.

    Several PSDs are merged; the first one wins where they overlap.  With a
    project the result becomes a version of it, otherwise it goes to ``output``.
    """
    psds = [Path(p).resolve() for p in psds]
    if not psds:
        raise ValueError("Choose a PSD to write back.")
    several = len(psds) > 1
    name = name.strip() or psds[0].stem
    version, scheme = "", ""
    if project is not None:
        if several:
            version, output = create_multi_repack_dir(project, name)
        else:
            scheme = next((f.scheme for f in psd_files(project) if f.path == psds[0]), "")
            version, output = create_repack_dir(project, scheme, name)
    elif output is None:
        output = psds[0].parent / sanitize_project_name(name)
    output = output.resolve()
    job = {"source_path": str(psds[0]), "output_dir": str(output), "mode": "multi-repack" if several else "repack-atlas",
           "metadata_path": str(metadata) if metadata else None, "multi_psd_paths": [str(p) for p in psds] if several else [],
           "allow_shared_uv": allow_shared and not several, "resource_limits": dict(limits or {})}
    try:
        with _job_dir(output.parent, ".psd-task-") as job_dir:
            payload = run_psd_job(job, job_dir, progress=_report(progress), cancelled=cancelled)
            _check(cancelled)
            result = decode_result(payload["result"])
            publish_output(Path(payload["output_stage_dir"]), output, job_dir / "previous-output")
    except BaseException:
        if project is not None:  # the folder was made for this version alone
            shutil.rmtree(output, ignore_errors=True)
        raise
    affected = tuple(result.report.get("affected_unselected_ids") or ())
    if project is not None and several:
        project = record_multi_repack(project, version, psds, output, result.output_paths, name, texture_outputs=result.texture_outputs)
    elif project is not None:
        project = record_repack(project, version, psds[0], metadata or result.metadata_path, output, result.output_paths,
                                scheme_id=scheme, display_name=name, texture_outputs=result.texture_outputs,
                                allow_shared_uv=bool(result.report.get("allow_shared_uv")), affected_unselected_ids=list(affected))
        source = (find_pose_scheme(project, scheme) or {}).get("skin_source") if scheme else None
        for entry in [*project.data.get("repack_history", []),
                      *(v for pose in project.data.get("pose_schemes", []) for v in pose.get("versions", []))]:
            if entry.get("id") == version:
                entry["skin_source"] = dict(source) if source else None
        save_project(project.project_dir, project.data)
    return Outcome(project, output, f"{REPACK}:{version}" if version else "", list(result.warnings), affected,
                   dict(result.texture_outputs), result.metadata_path)


# ── versions ─────────────────────────────────────────────────────────────────


def _entry(project: Live2DPSDProject, token: str) -> dict:
    kind, _, identifier = token.partition(":")
    find = {REPACK: find_repack_entry, COMPOSITE: find_composite_entry}.get(kind)
    entry = find(project, identifier) if find and identifier else None
    if not entry or str(entry.get("id")) != identifier:
        raise ValueError(f"This PSD version does not exist: {token}")
    return entry


def versions(project: Live2DPSDProject | None) -> list[Version]:
    if project is None:
        return []
    found = []
    for entry in project.data.get("repack_history") or []:
        sources = entry.get("source_psds") or [entry.get("source_psd") or ""]
        found.append(Version(f"{REPACK}:{entry['id']}", str(entry.get("name") or entry["id"]), str(entry.get("created_at") or ""),
                             tuple(Path(s).name for s in sources if s), bool(entry.get("metadata") and entry.get("texture_outputs"))))
    for entry in project.data.get("composite_history") or []:
        found.append(Version(f"{COMPOSITE}:{entry['id']}", str(entry["id"]), str(entry.get("created_at") or ""),
                             tuple(str(i.get("name") or "") for i in entry.get("inputs") or []), False))
    return sorted(found, key=lambda v: v.created, reverse=True)


def version_model(project: Live2DPSDProject, token: str) -> Path:
    """The model with the textures of a version, in the project's preview folder."""
    entry = _entry(project, token)
    return prepare_repack_preview_workspace(project, str(entry["id"]))


def version_skin(project: Live2DPSDProject, token: str) -> dict | None:
    """Which skin the PSDs of a version were exported from; None when that was not recorded."""
    entry = _entry(project, token)
    if "skin_source" in entry:
        return copy.deepcopy(entry["skin_source"])
    if token.startswith(COMPOSITE):
        return {"inputs": [{"version": item["version_id"], "skin": version_skin(project, f"{REPACK}:{item['version_id']}")}
                           for item in entry.get("inputs", []) if item.get("version_id")]}
    scheme = find_pose_scheme(project, entry["scheme_id"]) if entry.get("scheme_id") else None
    return copy.deepcopy((scheme or {}).get("skin_source"))


def compare(metadata: Path, textures: dict[int, Path], folder: Path, *, mesh_data: dict | None = None,
            progress: Progress | None = None, cancelled: Cancelled | None = None) -> dict:
    """Pictures of the textures and the pose before and after, in the new ``folder``."""
    folder.mkdir(parents=True)
    job = {"operation": "compare", "metadata_path": str(metadata), "mesh_data": copy.deepcopy(mesh_data),
           "texture_outputs": {int(index): str(path) for index, path in textures.items()}}
    return run_psd_job(job, folder, progress=_report(progress), cancelled=cancelled)


def compare_version(project: Live2DPSDProject, token: str, folder: Path, **options) -> dict:
    entry = _entry(project, token)
    if not entry.get("metadata") or not entry.get("texture_outputs"):
        raise ValueError("This version cannot be compared: it was made from several PSDs.")
    textures = {int(index): resolve_project_path(project, path) for index, path in entry["texture_outputs"].items()}
    return compare(resolve_project_path(project, entry["metadata"]), textures, folder, **options)
