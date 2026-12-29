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
MODEL_DEFAULTS = {"Opacity": 1., "EyeBlink": 1., "LipSync": 0.}
STANDARD = {
    "EyeBlink": ("ParamEyeLOpen", "ParamEyeROpen", "PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN"),
    "LipSync": ("ParamMouthOpenY", "PARAM_MOUTH_OPEN_Y"),
}


def effect_groups(document, identifiers):
    """Resolve the same model3 groups as the player, including an explicitly empty blink group."""
    result = {}
    for name, standard in STANDARD.items():
        entries = [row for row in document.get("Groups", ()) or () if isinstance(row, dict)
                   and row.get("Target") == "Parameter" and row.get("Name") == name]
        found = [p for row in entries for p in (row.get("Ids") or ()) if isinstance(p, str) and p in identifiers]
        if not entries or name == "LipSync" and not found:
            found = [p for p in standard if p in identifiers]
        result[name] = tuple(dict.fromkeys(found))
    return result


def model_values(motion, seconds):
    """Absent effects are distinct from a zero value, especially for unkeyed parameters."""
    restricted = (motion or {}).get("Meta", {}).get("AreBeziersRestricted", False)
    return {c["Id"]: value for c in (motion or {}).get("Curves", ())
            if c.get("Target") == "Model" and c["Id"] in MODEL_DEFAULTS
            and (value := _evaluate_segments(c["Segments"], max(0., seconds), restricted=restricted)) is not None}


def compose(values, authored, effects, groups):
    """Cubism multiplies directly keyed eyes and adds to directly keyed mouths."""
    for effect in ("EyeBlink", "LipSync"):
        if effect not in effects:
            continue
        amount = effects[effect]
        for identifier in groups[effect]:
            if identifier not in authored:
                values[identifier] = amount
            elif effect == "EyeBlink":
                values[identifier] *= amount
            else:
                values[identifier] += amount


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


def part_values(motion: dict | None, seconds: float) -> dict[str, float]:
    """Raw part curves, including parts that are not in any pose group."""
    restricted = (motion or {}).get("Meta", {}).get("AreBeziersRestricted", False)
    return {curve["Id"]: max(0., min(1., value)) for curve in (motion or {}).get("Curves", ())
            if curve.get("Target") == "PartOpacity"
            and (value := _evaluate_segments(curve["Segments"], max(0., seconds), restricted=restricted)) is not None}


def posed_parts(groups: list[list[tuple[str, list[str]]]], motion: dict | None, seconds: float, *, sampled=None) -> dict[str, float]:
    """The opacity of every part in a group: 1 for the one shown, 0 for the others."""
    values = part_values(motion, seconds) if sampled is None else {k: max(0., min(1., v)) for k, v in sampled.items()}
    found = dict(values)
    for group in groups:
        wanted = (i for i, _links in group if values.get(i, 0) > SHOWN)
        shown = next(wanted, group[0][0])
        for part, links in group:
            found.update(dict.fromkeys((part, *links), 1.0 if part == shown else 0.0))
    return found
