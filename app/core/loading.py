"""Open a model file for flet-anim: choose its atlas when several lie beside it, bring old Spine up to a runtime there is."""
from __future__ import annotations

import hashlib
from pathlib import Path

import flet_anim as anim

from ..studio.paths import RUNTIME_TEMP_DIR
from ..studio.spine_converter import convert_spine
from ..studio.spine_preview import SpineAssetNotFoundError, load_spine_asset, read_spine_version, spine_version_family

OLD = frozenset({"3.5", "3.6", "3.7"})  # without a runtime here; the converter reads them
SHOWN_AS = "3.8.75"


def old_family(path: str | Path) -> str:
    """The Spine version of a model that is shown as a converted copy, else empty. Reads the file."""
    path = Path(path)
    if not path.is_file() or anim.detect(path) != "spine":
        return ""
    family = spine_version_family(read_spine_version(path))
    return family if family in OLD else ""


def _converted(path: Path) -> Path:
    """The copy for this state of the file, in the temporary folder, which is emptied when the app starts."""
    stat = path.stat()
    folder = RUNTIME_TEMP_DIR / "spine" / hashlib.sha256(repr((str(path.resolve()), stat.st_mtime_ns, stat.st_size)).encode()).hexdigest()[:24]
    done = folder / "skeleton.txt"
    if done.is_file() and (known := Path(done.read_text(encoding="utf-8"))).is_file():
        return known
    folder.mkdir(parents=True, exist_ok=True)
    skeleton = convert_spine(path, folder, SHOWN_AS).skeleton_path
    done.write_text(str(skeleton), encoding="utf-8")
    return skeleton


def load_model(path: str | Path) -> anim.Model:
    """Reads files and may convert them: call it in a thread."""
    path = Path(path)
    if anim.detect(path) != "spine":
        return anim.Model.load(path)
    if old_family(path):
        path = _converted(path)
    try:
        atlases = load_spine_asset(path).atlas_paths
    except SpineAssetNotFoundError:
        atlases = ()
    if not atlases:
        from ..studio.animation_editing import AnimationEditingError, create_animation_project
        from .atlas_pack import ArtworkError

        try:
            project = create_animation_project(path, modern_spine=True, loose=True)
            atlases = tuple(p for p in project.references.values() if p.suffix.lower() == ".atlas")
        except ArtworkError:
            raise
        except AnimationEditingError:
            pass  # Retain the player's own diagnostics for preview-only skeletons.
    # With several left, flet-anim's message says what is missing.
    return anim.Model.load(path, atlas=atlases[0] if len(atlases) == 1 else None)
