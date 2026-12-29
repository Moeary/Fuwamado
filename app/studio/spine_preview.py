"""Find the skeleton, atlases and pictures that belong together in a Spine export."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence


SPINE_VERSION_RE = re.compile(r"(?<!\d)(\d+)\.(\d+)(?:\.(\d+))?(?!\d)")
SPINE_ATLAS_SUFFIXES = (".atlas", ".atlas.txt", ".atlas.bytes")
SPINE_SKEL_SUFFIXES = (".skel", ".skel.bytes")


class SpinePreviewError(RuntimeError):
    """Base error for safe Spine preview preparation."""


class SpineAssetNotFoundError(SpinePreviewError):
    """Raised when a source does not contain a usable Spine asset."""


@dataclass(frozen=True)
class SpinePreviewAsset:
    """Resolved skeleton, atlas, and page references under one root."""

    root_dir: Path
    skeleton_path: Path | None = None
    skeleton_format: str | None = None
    spine_version: str | None = None
    model_config_path: Path | None = None
    atlas_paths: tuple[Path, ...] = ()
    texture_paths: tuple[Path, ...] = ()
    skin_names: tuple[str, ...] = ()
    animation_names: tuple[str, ...] = ()
    attachment_names: tuple[str, ...] = ()
    unsupported_features: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def family(self) -> str | None:
        return spine_version_family(self.spine_version)

    @property
    def has_skeleton(self) -> bool:
        return self.skeleton_path is not None and self.skeleton_path.is_file()


def parse_spine_version(value: Any) -> tuple[int, int, int] | None:
    """Parse a Spine version from text, JSON values, or bytes."""

    if value is None:
        return None
    if isinstance(value, bytes):
        value = value[:4096].decode("latin-1", errors="ignore")
    match = SPINE_VERSION_RE.search(str(value))
    if not match:
        return None
    return tuple(int(group or 0) for group in match.groups())  # type: ignore[return-value]


def normalize_spine_version(value: Any) -> str | None:
    parsed = parse_spine_version(value)
    if parsed is None:
        return None
    return ".".join(str(item) for item in parsed)


def spine_version_family(value: Any) -> str | None:
    parsed = parse_spine_version(value)
    if parsed is None:
        return None
    return f"{parsed[0]}.{parsed[1]}"


def read_spine_version(path: str | Path) -> str | None:
    """Read ``skeleton.spine`` from JSON or a version marker from binary."""

    source = Path(path)
    try:
        data = source.read_bytes()
    except OSError:
        return None
    if source.suffix.lower() == ".json" or data.lstrip()[:1] in {b"{", b"["}:
        try:
            root = json.loads(data.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            root = None
        if isinstance(root, dict):
            skeleton = root.get("skeleton")
            if isinstance(skeleton, dict):
                version = normalize_spine_version(skeleton.get("spine"))
                if version:
                    return version
            version = normalize_spine_version(root.get("spine"))
            if version:
                return version
    return normalize_spine_version(data[:4096])


def load_spine_asset(source: str | Path) -> SpinePreviewAsset:
    """Resolve a model config, skeleton, or atlas without modifying it."""

    path = Path(source).resolve()
    if path.is_file():
        if path.suffix.lower() == ".json":
            parsed = _try_read_json(path)
            if _looks_like_model_config(parsed):
                asset = _asset_from_model_config(path, parsed)
                if asset.skeleton_path or asset.atlas_paths:
                    return asset
            if _looks_like_skeleton_json(parsed):
                return _asset_from_skeleton(path, parsed)
        if _is_atlas_path(path):
            return _asset_from_atlas(path)
        if _is_skeleton_path(path):
            return _asset_from_skeleton(path, None)
        raise SpineAssetNotFoundError(f"Unsupported Spine source: {path}")

    if not path.is_dir():
        raise SpineAssetNotFoundError(f"Spine source does not exist: {path}")
    return _find_spine_asset_in_dir(path)


def find_spine_asset(source: str | Path) -> SpinePreviewAsset | None:
    """Best-effort variant of :func:`load_spine_asset` for drag/drop probes."""

    try:
        return load_spine_asset(source)
    except (OSError, SpinePreviewError, ValueError, TypeError):
        return None


def _find_spine_asset_in_dir(root: Path) -> SpinePreviewAsset:
    configs = sorted(root.rglob("*.json"), key=lambda item: (len(item.parts), item.name.lower(), str(item).lower()))
    for path in configs:
        data = _try_read_json(path)
        if _looks_like_model_config(data):
            asset = _asset_from_model_config(path, data)
            if asset.skeleton_path or asset.atlas_paths:
                return asset
    for path in configs:
        data = _try_read_json(path)
        if _looks_like_skeleton_json(data):
            return _asset_from_skeleton(path, data)
    skeletons = sorted(
        [path for path in root.rglob("*") if path.is_file() and _is_skeleton_path(path)],
        key=lambda item: str(item).lower(),
    )
    if skeletons:
        return _asset_from_skeleton(skeletons[0], None)
    atlases = sorted(
        [path for path in root.rglob("*") if path.is_file() and _is_atlas_path(path)],
        key=lambda item: str(item).lower(),
    )
    if atlases:
        return _asset_from_atlas(atlases[0])
    raise SpineAssetNotFoundError(f"No Spine skeleton/atlas found under {root}")


def _asset_from_model_config(path: Path, data: Mapping[str, Any]) -> SpinePreviewAsset:
    root = path.parent.resolve()
    skeleton_ref = data.get("skeleton")
    skeleton_path = _resolve_reference(root, skeleton_ref, SPINE_SKEL_SUFFIXES + (".json",))
    skeleton_data = _try_read_json(skeleton_path) if skeleton_path and skeleton_path.suffix.lower() == ".json" else None
    if skeleton_path and skeleton_data is not None and not _looks_like_skeleton_json(skeleton_data):
        skeleton_data = None
    version = read_spine_version(skeleton_path) if skeleton_path else None
    if isinstance(skeleton_data, dict):
        version = version or read_spine_version(skeleton_path)

    atlas_paths: list[Path] = []
    texture_paths: list[Path] = []
    atlases = data.get("atlases")
    if isinstance(atlases, Mapping):
        atlases = [atlases]
    if isinstance(atlases, list):
        for item in atlases:
            if not isinstance(item, Mapping):
                continue
            atlas = _resolve_reference(root, item.get("atlas"), SPINE_ATLAS_SUFFIXES)
            if atlas and atlas not in atlas_paths:
                atlas_paths.append(atlas)
            for raw in item.get("textures") or []:
                texture = _resolve_reference(root, raw, _image_suffixes())
                if texture and texture not in texture_paths:
                    texture_paths.append(texture)
            if atlas:
                for page in _atlas_page_names(atlas):
                    texture = _resolve_reference(atlas.parent, page, _image_suffixes())
                    if texture and texture not in texture_paths:
                        texture_paths.append(texture)
    if not atlas_paths:
        atlas_paths = _nearby_atlases(root, skeleton_path)
    if not texture_paths:
        for atlas in atlas_paths:
            for page in _atlas_page_names(atlas):
                texture = _resolve_reference(atlas.parent, page, _image_suffixes())
                if texture and texture not in texture_paths:
                    texture_paths.append(texture)
    meta = _skeleton_metadata(skeleton_data)
    warnings: list[str] = []
    if isinstance(skeleton_ref, str) and skeleton_path is None:
        warnings.append(f"skeleton reference not found: {skeleton_ref}")
    return SpinePreviewAsset(
        root_dir=root,
        skeleton_path=skeleton_path,
        skeleton_format="json" if skeleton_path and skeleton_path.suffix.lower() == ".json" else "binary" if skeleton_path else None,
        spine_version=version,
        model_config_path=path.resolve(),
        atlas_paths=tuple(atlas_paths),
        texture_paths=tuple(texture_paths),
        skin_names=meta[0],
        animation_names=meta[1],
        attachment_names=meta[2],
        unsupported_features=meta[3],
        warnings=tuple(warnings),
    )


def _asset_from_skeleton(path: Path, data: Mapping[str, Any] | None) -> SpinePreviewAsset:
    root = path.parent.resolve()
    atlas_paths = _nearby_atlases(root, path)
    atlas_paths = _match_skeleton_atlases(path, data, atlas_paths)
    textures: list[Path] = []
    for atlas in atlas_paths:
        for page in _atlas_page_names(atlas):
            texture = _resolve_reference(atlas.parent, page, _image_suffixes())
            if texture and texture not in textures:
                textures.append(texture)
    meta = _skeleton_metadata(data)
    return SpinePreviewAsset(
        root_dir=root,
        skeleton_path=path.resolve(),
        skeleton_format="json" if path.suffix.lower() == ".json" else "binary",
        spine_version=read_spine_version(path),
        atlas_paths=tuple(atlas_paths),
        texture_paths=tuple(textures),
        skin_names=meta[0],
        animation_names=meta[1],
        attachment_names=meta[2],
        unsupported_features=meta[3],
    )


def _asset_from_atlas(path: Path) -> SpinePreviewAsset:
    textures = []
    for page in _atlas_page_names(path):
        texture = _resolve_reference(path.parent, page, _image_suffixes())
        if texture and texture not in textures:
            textures.append(texture)
    return SpinePreviewAsset(
        root_dir=path.parent.resolve(),
        atlas_paths=(path.resolve(),),
        texture_paths=tuple(textures),
        warnings=("仅找到 atlas，未加载 skeleton 动画。",),
    )


def _try_read_json(path: Path | None) -> dict[str, Any] | None:
    try:
        if not path or not path.is_file() or path.stat().st_size > 64 * 1024 * 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, RuntimeError, UnicodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _looks_like_model_config(data: Mapping[str, Any] | None) -> bool:
    if not isinstance(data, Mapping):
        return False
    return isinstance(data.get("skeleton"), (str, Mapping)) and "atlases" in data


def _looks_like_skeleton_json(data: Mapping[str, Any] | None) -> bool:
    if not isinstance(data, Mapping):
        return False
    skeleton = data.get("skeleton")
    return isinstance(skeleton, Mapping) and isinstance(data.get("bones"), list)


def _resolve_reference(root: Path, raw: Any, suffixes: Sequence[str]) -> Path | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    candidate = (root / raw.replace("\\", "/")).resolve()
    if candidate.is_file():
        return candidate
    # LPK recovery can leave a page name without the original extension.  A
    # case-insensitive basename lookup keeps the resolver useful on Windows.
    wanted = Path(raw.replace("\\", "/")).name.lower()
    for item in root.glob("*"):
        if item.is_file() and item.name.lower() == wanted:
            return item.resolve()
    for suffix in suffixes:
        with_ext = candidate.with_suffix(candidate.suffix + suffix if candidate.suffix else suffix)
        if with_ext.is_file():
            return with_ext.resolve()
    return None


def _nearby_atlases(root: Path, skeleton: Path | None) -> list[Path]:
    candidates = [path for path in root.rglob("*") if path.is_file() and _is_atlas_path(path)]
    if skeleton:
        candidates.sort(key=lambda item: (0 if item.parent == skeleton.parent else 1, str(item).lower()))
    else:
        candidates.sort(key=lambda item: str(item).lower())
    return candidates


def _match_skeleton_atlases(
    skeleton: Path, data: Mapping[str, Any] | None, candidates: list[Path],
) -> list[Path]:
    """Disambiguate adjacent models by their actual attachment image paths."""
    if len(candidates) < 2:
        return candidates
    required: set[str] = set()
    raw_skins = data.get("skins", {}) if isinstance(data, Mapping) else {}
    if isinstance(raw_skins, list):
        skins = [skin.get("attachments", {}) for skin in raw_skins if isinstance(skin, Mapping)]
    elif isinstance(raw_skins, Mapping):
        skins = list(raw_skins.values())
    else:
        skins = []
    for skin in skins:
        if not isinstance(skin, Mapping):
            continue
        for slot in skin.values():
            if not isinstance(slot, Mapping):
                continue
            for name, attachment in slot.items():
                if not isinstance(attachment, Mapping):
                    continue
                kind = attachment.get("type", "region")
                if kind not in {"region", "mesh", "weightedmesh", "skinnedmesh"}:
                    continue
                if "sequence" in attachment:
                    from .spine_sequence import Sequence
                    try:
                        sequence = Sequence.read(attachment, name, "")
                    except ValueError:
                        continue
                    required.update(sequence.path(i) for i in range(sequence.count))
                    continue
                image_path = attachment.get("path", attachment.get("name", name))
                if isinstance(image_path, str):
                    required.add(image_path)
    if required:
        from app.studio.spine_atlas import SpineAtlasError, parse_atlas

        matching = []
        for candidate in candidates:
            try:
                names = {region.name for region in parse_atlas(candidate).regions}
            except (OSError, ValueError, SpineAtlasError):
                continue
            if required.issubset(names):
                matching.append(candidate)
        if len(matching) == 1:
            return matching
        if matching:
            candidates = matching
    # Binary skeletons have no cheap attachment inventory; use conventional
    # editor export suffixes only when one unambiguous basename matches.
    def stem(path: Path) -> str:
        return re.sub(r"\.bytes$|\.txt$", "", path.name.casefold()).rsplit(".", 1)[0]

    def base(path: Path) -> str:
        return re.sub(r"(?:[-_](?:pro|ess|pma))+$", "", stem(path))

    exact = [candidate for candidate in candidates if stem(candidate) == stem(skeleton)]
    if len(exact) == 1:
        return exact

    named = [candidate for candidate in candidates if base(candidate) == base(skeleton)]
    if len(named) > 1:
        # The editor exports "x.atlas" and "x-pma.atlas" for one skeleton. Before Spine 4
        # nothing in the file says that the colors are premultiplied, so take the plain one.
        plain = [candidate for candidate in named if not re.search(r"[-_]pma$", stem(candidate))]
        if len(plain) == 1:
            return plain
    return named if len(named) == 1 else candidates


def _atlas_page_names(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return []

    # Atlas page metadata is normally unindented and region metadata is
    # indented.  A few modern writers omit ``size``/``format`` or use an
    # extensionless page name, so retain a small structural fallback for a
    # page at the start of a blank-separated block.  Do not treat every
    # region name followed by indented fields as another page: that used to
    # produce bogus texture URLs when a region happened to share an image
    # suffix with a real page.
    page_metadata = {
        "size",
        "format",
        "filter",
        "repeat",
        "pma",
        "scale",
        "minificationfilter",
        "magnificationfilter",
    }
    names: list[str] = []
    at_block_start = True
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            at_block_start = True
            continue
        if line[:1].isspace() or ":" in line:
            continue
        candidate = stripped
        if _looks_like_image_name(candidate):
            names.append(candidate)
            at_block_start = False
            continue
        if at_block_start:
            probe = index + 1
            while probe < len(lines) and not lines[probe].strip():
                probe += 1
            if probe < len(lines):
                next_line = lines[probe].strip()
                key = next_line.split(":", 1)[0].strip().lower() if ":" in next_line else ""
                if key in page_metadata:
                    names.append(candidate)
            at_block_start = False
    return list(dict.fromkeys(names))


def _skeleton_metadata(data: Mapping[str, Any] | None) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    if not isinstance(data, Mapping):
        return (), (), (), ()
    skins: list[str] = []
    attachments: list[str] = []
    raw_skins = data.get("skins")
    if isinstance(raw_skins, Mapping):
        skin_items = raw_skins.items()
    elif isinstance(raw_skins, list):
        skin_items = ((item.get("name"), item) for item in raw_skins if isinstance(item, Mapping))
    else:
        skin_items = ()
    unsupported: list[str] = []
    for skin_name, skin in skin_items:
        if isinstance(skin_name, str) and skin_name not in skins:
            skins.append(skin_name)
        if isinstance(skin, Mapping):
            for slot in skin.values():
                if isinstance(slot, Mapping):
                    for name, attachment in slot.items():
                        if isinstance(name, str) and name not in attachments:
                            attachments.append(name)
                        if isinstance(attachment, Mapping):
                            typ = str(attachment.get("type", "region")).lower()
                            if typ in {"mesh", "linkedmesh", "clipping", "path", "point", "boundingbox", "transform"}:
                                unsupported.append(f"{typ}:{name}")
    raw_animations = data.get("animations")
    if isinstance(raw_animations, Mapping):
        animations = tuple(str(name) for name in raw_animations)
    elif isinstance(raw_animations, list):
        animations = tuple(str(item.get("name")) for item in raw_animations if isinstance(item, Mapping) and item.get("name"))
    else:
        animations = ()
    return tuple(skins), animations, tuple(attachments), tuple(dict.fromkeys(unsupported))


def _is_atlas_path(path: Path) -> bool:
    lower = path.name.lower()
    return lower.endswith(SPINE_ATLAS_SUFFIXES)


def _is_skeleton_path(path: Path) -> bool:
    lower = path.name.lower()
    return lower.endswith(SPINE_SKEL_SUFFIXES)


def _looks_like_image_name(value: str) -> bool:
    return value.lower().endswith(_image_suffixes())


def _image_suffixes() -> tuple[str, ...]:
    return (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")


