"""Part groups of pose3.json: of each group one part shows, chosen by the motion's PartOpacity curves.

The Cubism SDK does this inside its renderer and fades between the parts.
The editor needs the answer for any point in time, without the fade.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.studio.animation_editing import _asset
from app.studio.model.motions import _evaluate_segments

SHOWN = 0.001  # the SDK's threshold


def pose_groups(root: Path, document: dict) -> list[list[tuple[str, list[str]]]]:
    """(part, linked parts) of every group; empty when the model has no usable pose file."""
    reference = document.get("FileReferences", {}).get("Pose")
    if not reference:
        return []
    try:
        data = json.loads(_asset(root, reference).read_text(encoding="utf-8-sig"))
        return [[(str(part["Id"]), [str(link) for link in part.get("Link") or ()]) for part in group]
                for group in data.get("Groups") or () if group]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def posed_parts(groups: list[list[tuple[str, list[str]]]], motion: dict | None, seconds: float) -> dict[str, float]:
    """The opacity of every part in a group: 1 for the one shown, 0 for the others."""
    curves = {c["Id"]: c["Segments"] for c in (motion or {}).get("Curves", ()) if c["Target"] == "PartOpacity"}
    found: dict[str, float] = {}
    for group in groups:
        wanted = (i for i, _links in group if i in curves and (_evaluate_segments(curves[i], max(0.0, seconds)) or 0) > SHOWN)
        shown = next(wanted, group[0][0])
        for part, links in group:
            found.update(dict.fromkeys((part, *links), 1.0 if part == shown else 0.0))
    return found
