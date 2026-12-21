from __future__ import annotations

import tempfile
import shutil
import json
from dataclasses import dataclass, field
from pathlib import Path

from app.studio.extract import ExtractMode, ExtractSourceType, detect_source_type, run_extraction_batch
from app.studio.model import (
    Live2DPackage,
    Live2DPackageError,
    prepare_model_json_for_preview,
    resolve_live2d_package,
)
from app.studio.animation_editing import AnimationEditingError, _relative
from app.studio.live2d_references import iter_live2d_asset_references
from app.studio.spine_preview import (
    SpineAssetNotFoundError,
    SpinePreviewAsset,
    SpinePreviewError,
    load_spine_asset,
)


@dataclass
class PreviewImportResult:
    package: Live2DPackage
    preview_model_json: Path
    temp_dir: Path | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class SpinePreviewImportResult:
    asset: SpinePreviewAsset
    temp_dir: Path | None = None


def prepare_package_preview_import(
    source,
    temp_root,
    *,
    should_continue=None,
):
    """Extract an LPK/WPK once, then select a model from the same workspace.

    Preview extraction deliberately leaves export conversion disabled. Both
    result types transfer ownership of the temporary directory to the caller.
    """
    root = Path(temp_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="package_preview_", dir=root))
    try:
        result = run_extraction_batch(
            [Path(source).resolve()], temp_dir, ExtractMode.FULL,
            should_continue=should_continue,
        )
        if should_continue and not should_continue():
            raise Live2DPackageError("Preview import cancelled")
        if result.has_failures:
            error = result.failed_items[0].error if result.failed_items else None
            raise Live2DPackageError(error or "Package preview extraction failed")
        try:
            asset = load_spine_asset(temp_dir)
        except SpineAssetNotFoundError:
            package = resolve_live2d_package(temp_dir)
            preview_json = prepare_model_json_for_preview(package.model_json)
            return PreviewImportResult(package, preview_json, temp_dir)
        return SpinePreviewImportResult(asset, temp_dir)
    except Exception:
        # Only our newly created disposable workspace is removed on failure.
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def prepare_preview_import(
    source: str | Path,
    temp_root: str | Path,
    log=None,
) -> PreviewImportResult:
    source_path = Path(source).resolve()

    direct = _try_direct_package(source_path)
    if direct:
        return _prepare_direct_preview_copy(direct, Path(temp_root))

    source_type = detect_source_type(source_path)
    if source_type not in {
        ExtractSourceType.LPK,
        ExtractSourceType.WPK,
        ExtractSourceType.UNITY,
        ExtractSourceType.FOLDER,
    }:
        raise Live2DPackageError(f"Unsupported preview source: {source_path}")

    temp_root_path = Path(temp_root).resolve()
    temp_root_path.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="lpk_preview_model_", dir=temp_root_path))

    try:
        result = run_extraction_batch(
            [source_path],
            temp_dir,
            ExtractMode.FULL,
            log=log,
        )
        if result.has_failures:
            first_error = result.failed_items[0].error if result.failed_items else "unknown error"
            raise Live2DPackageError(first_error or "preview import failed")

        package = resolve_live2d_package(temp_dir)
        preview_json = prepare_model_json_for_preview(package.model_json)
        return PreviewImportResult(
            package=package,
            preview_model_json=preview_json,
            temp_dir=temp_dir,
        )
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def _prepare_direct_preview_copy(package: Live2DPackage, temp_root: Path) -> PreviewImportResult:
    """Normalize only a disposable copy; retain its complete model for editors."""
    source_root = package.root_dir.resolve()
    temp_root = temp_root.resolve()
    if temp_root.is_relative_to(source_root):
        raise Live2DPackageError("Choose a preview temporary directory outside the source model package.")
    # A motion reference escaping this copy would let motion_fixed write back
    # into the source. Validate semantic asset fields before normalization.
    document = json.loads(package.model_json.read_text(encoding="utf-8-sig"))
    try:
        for value in iter_live2d_asset_references(document.get("FileReferences", {})):
            relative = _relative(value)
            if not (source_root / relative).resolve().is_relative_to(source_root):
                raise Live2DPackageError(f"Escaping Live2D preview asset: {value}")
    except AnimationEditingError as exc:
        raise Live2DPackageError(str(exc)) from exc
    for path in source_root.rglob("*"):
        if not path.resolve().is_relative_to(source_root):
            raise Live2DPackageError(f"Escaping Live2D package resource: {path}")
    temp_root.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="lpk_preview_model_", dir=temp_root))
    try:
        shutil.copytree(source_root, temp_dir, dirs_exist_ok=True)
        copied = resolve_live2d_package(temp_dir / package.model_json.relative_to(source_root))
        preview_json = prepare_model_json_for_preview(copied.model_json)
        return PreviewImportResult(package=copied, preview_model_json=preview_json, temp_dir=temp_dir)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def _try_direct_package(source_path: Path) -> Live2DPackage | None:
    try:
        return resolve_live2d_package(source_path)
    except Exception:
        return None


def prepare_spine_preview_import(source: str | Path, temp_root: str | Path, log=None) -> SpinePreviewImportResult:
    """The Spine model in a file or folder, extracting a package into a disposable folder first."""
    source_path = Path(source).resolve()
    try:
        return SpinePreviewImportResult(load_spine_asset(source_path))
    except SpineAssetNotFoundError:
        pass
    source_type = detect_source_type(source_path)
    if source_type not in {ExtractSourceType.LPK, ExtractSourceType.WPK, ExtractSourceType.FOLDER,
                           ExtractSourceType.UNITY}:
        raise SpineAssetNotFoundError(f"Unsupported Spine preview source: {source_path}")
    root = Path(temp_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="spine_preview_", dir=root))
    try:
        result = run_extraction_batch([source_path], temp_dir, ExtractMode.FULL, log=log)
        if result.has_failures:
            message = result.failed_items[0].error if result.failed_items else None
            raise SpinePreviewError(message or "Spine extraction failed")
        return SpinePreviewImportResult(load_spine_asset(temp_dir), temp_dir)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
