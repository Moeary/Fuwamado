"""Opt-in, portable copies. Copy the dependency tree, never the user's entire directory."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import flet_anim as anim

from ..paths import temp_dir
from ..studio.spine_preview import SpineAssetNotFoundError, load_spine_asset
from . import scanner
from .library import Library, LibraryError
from .library_schema import local_name
from .loading import OLD
from .models import IMAGE
from .sources import open_source


@dataclass(frozen=True)
class ImportResult:
    path: str
    count: int
    files: int
    size: int
    created: bool
    copies: tuple[tuple[Path, Path], ...] = ()


def _relative(path: Path, root: Path) -> Path:
    if not path.is_relative_to(root) or not path.resolve().is_relative_to(root):
        raise LibraryError(f"{path.name} is outside the selected folder")
    name = local_name(path.relative_to(root).as_posix())
    if any(part.startswith(".") for part in name.parts):
        raise LibraryError(f"Hidden file in model: {name}")
    return name


def _assets(path: Path, root: Path) -> set[Path]:
    """Check before and after copying. An absolute or escaping reference won't survive the second pass."""
    _relative(path, root)
    report = anim.validate_model(path, check_images=False)
    if any(issue.code == "atlas_required" for issue in report.errors):
        try:
            atlases = load_spine_asset(path).atlas_paths
        except SpineAssetNotFoundError:
            atlases = ()
        if len(atlases) == 1:
            report = anim.validate_model(path, atlas=atlases[0], check_images=False)
    files = set()
    for resource in report.resources:
        name = _relative(resource.path, root)
        if resource.exists:
            if not resource.path.is_file() or resource.path.is_symlink():
                raise LibraryError(f"Invalid model file: {name}")
            files.add(name)
    for issue in report.errors:
        if issue.code == "unsupported_version" and report.kind == "spine" and report.family in OLD:
            continue  # the player converts from these versions on demand
        raise LibraryError(f"{path.name} · {issue.message}")
    return files


def _fingerprint(folder: Path, files: set[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda f: f.as_posix()):
        name = path.as_posix().encode()
        digest.update(len(name).to_bytes(8))
        digest.update(name)
        with (folder / path).open("rb") as f:
            digest.update(hashlib.file_digest(f, "sha256").digest())
    return digest.hexdigest()


def import_models(library: Library, source_path: str | Path, *, within: Path | None = None, playback=None) -> ImportResult:
    """Stage, validate, then publish atomically. A failed import leaves the source and the catalog alone."""
    vault = library.data / "vault"
    vault.mkdir(exist_ok=True)
    if vault.is_symlink() or vault.resolve() != vault:
        raise LibraryError("Invalid private storage directory")
    path = Path(source_path).expanduser().resolve(strict=True)
    if path.is_relative_to(vault) or vault.is_relative_to(path):
        raise LibraryError("Choose a model outside the library's private storage")
    source = open_source(path, temp_dir())
    try:
        # A selected entry in a previously opened package may refer to a sibling textures folder.
        scope = within.resolve(strict=True) if within and not source.temporary and path.is_file() else source.root
        entries = [_relative(item.path, scope) for item in source.items if item.kind != IMAGE]
        if not entries:
            raise LibraryError("No Live2D or Spine models found")
        files = set()
        for entry in entries:
            files.update(_assets(scope / entry, scope))
        # Ignore wrapper directories. Importing an extracted model or the same ZIP should find one copy.
        root = Path(os.path.commonpath((scope / path).parent for path in files | set(entries)))
        entries = [(scope / path).relative_to(root) for path in entries]
        files = {(scope / path).relative_to(root) for path in files}
        with tempfile.TemporaryDirectory(prefix=".import-", dir=vault) as folder:
            stage = Path(folder)
            size = 0
            for relative in files:
                original, target = root / relative, stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    raise LibraryError(f"Conflicting model file names: {relative}")
                shutil.copyfile(original, target)
                size += target.stat().st_size
            verified = set()
            for entry in entries:
                verified.update(_assets(stage / entry, stage))
            result = scanner.scan(stage)
            if verified != files or {Path(m.path).relative_to(stage) for m in result.models} != set(entries):
                raise LibraryError("The copied model does not match the selected source")
            digest = _fingerprint(stage, files)

            def same(previous: Path) -> bool:
                try:
                    return (all((previous / f).resolve() == previous / f and (previous / f).is_file() for f in files)
                            and _fingerprint(previous, files) == digest)
                except (OSError, RuntimeError):
                    return False

            label = path.name if path.is_dir() else path.stem.removesuffix(".model3")
            destination, created = library.install(result, label, digest, same, root, playback=playback)
            # Pair only the entries we actually copied. Never guess by title, digest or ZIP extraction path.
            pairs = () if source.temporary else tuple((root / rel, Path(destination) / rel) for rel in entries)
            return ImportResult(destination, len(result.models), len(files), size, created, pairs)
    finally:
        source.dispose()
