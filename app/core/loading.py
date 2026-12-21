"""Open a model file for flet-anim, choosing its atlas when several lie beside it."""
from __future__ import annotations

from pathlib import Path

import flet_anim as anim

from ..studio.spine_preview import SpineAssetNotFoundError, load_spine_asset


def load_model(path: str | Path) -> anim.Model:
    """Reads files: call it in a thread."""
    path = Path(path)
    if anim.detect(path) != "spine":
        return anim.Model.load(path)
    try:
        atlases = load_spine_asset(path).atlas_paths
    except SpineAssetNotFoundError:
        atlases = ()
    # With several left, flet-anim's message says what is missing.
    return anim.Model.load(path, atlas=atlases[0] if len(atlases) == 1 else None)
