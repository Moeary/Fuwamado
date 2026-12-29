"""A single edited motion and its model for the FletAnim Android 0.9 ZIP reader."""
from __future__ import annotations

import json
import re
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

from flet_anim.live2d import _native
from PIL import Image

from ..studio.animation_editing import _asset, _relative
from ..studio.spine_atlas import parse_atlas
from . import motion_files
from .animation_render import safe_name
from .models import LIVE2D

MIB = 1024 * 1024
MAX_ZIP = 96 * MIB
MAX_READ = 128 * MIB
MAX_PIXELS = 24 * MIB
MAX_PAGES = 32


def _json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


class _Package:
    def __init__(self, archive: zipfile.ZipFile, base: str, cancelled: Callable[[], bool]):
        self.archive = archive
        self.base = base
        self.cancelled = cancelled
        self.remaining = MAX_READ
        self.pixels = MAX_PIXELS
        self.names = set()

    def add(self, name: str, data: Path | bytes, limit: int, *, reads=1) -> str:
        if self.cancelled():
            raise InterruptedError
        name = _relative(name)
        if name.casefold() in self.names or name.startswith("__MACOSX/"):
            raise ValueError(f"Duplicate or reserved asset: {name}")
        self.names.add(name.casefold())
        size = data.stat().st_size if isinstance(data, Path) else len(data)
        if not 0 < size <= limit * MIB or size * reads > self.remaining:
            raise ValueError(f"{name} is empty or exceeds the Android model size limit.")
        self.remaining -= size * reads
        if isinstance(data, Path):
            self.archive.write(data, name)
        else:
            self.archive.writestr(name, data)
        return name

    def textures(self, root: Path, names: list[str]) -> list[str]:
        if not 1 <= len(names) <= MAX_PAGES:
            raise ValueError(f"Android needs 1 to {MAX_PAGES} textures.")
        result = []
        for name in names:
            path = _asset(root, name)
            try:
                with Image.open(path) as image:
                    if image.format not in ("PNG", "JPEG", "WEBP") or image.width * image.height > self.pixels:
                        raise ValueError("Use PNG, JPEG or WebP textures totalling at most 24 × 1024² pixels.")
                    self.pixels -= image.width * image.height
                    image.verify()
            except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
                raise ValueError(f"Invalid texture: {name}") from exc
            if path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                raise ValueError(f"Unsupported texture name: {name}")
            result.append(self.add(name, path, 32))
        return result

    def live(self, model: Path, motion: dict) -> None:
        document = json.loads(model.read_text(encoding="utf-8-sig"))
        refs, root = document["FileReferences"], model.parent
        files = {"Moc": self.add("model.moc3", _asset(root, refs["Moc"]), 32),
                 "Textures": self.textures(root, refs["Textures"])}
        # Android sends these bytes straight to Cubism. Use the same adaptations as
        # the desktop bridge (including line breaks before closing arrays).
        for key, name, prepare in (("Physics", "physics.physics3.json", _native.physics_json),
                                   ("Pose", "pose.pose3.json", _native.framework_json)):
            if refs.get(key):
                asset = _asset(root, refs[key])
                if asset.stat().st_size > 4 * MIB:
                    raise ValueError(f"{key} exceeds the Android model size limit.")
                files[key] = self.add(name, prepare(asset.read_bytes()), 4)
        if motion:
            idle = self.add("idle.motion3.json", _native.motion_json(_json(motion)), 4)
            files["Motions"] = {"Idle": [{"File": idle}]}
        self.add(f"{self.base}.model3.json", _json({"Version": 3, "FileReferences": files, "Groups": document.get("Groups", [])}), 1)

    def spine(self, root: Path, document: dict, motion: dict | None) -> None:
        atlases = [p for p in root.rglob("*") if p.name.lower().endswith((".atlas", ".atlas.bytes", ".atlas.txt"))]
        if len(atlases) != 1:
            raise ValueError("Android needs exactly one Spine atlas.")
        atlas = _asset(root, atlases[0].relative_to(root).as_posix())
        skeleton = dict(document["skeleton"])
        if not re.match(r"^(?:3\.8|4\.[0-3])\.\d+", str(skeleton.get("spine", ""))):
            raise ValueError("Android supports Spine 3.8 and 4.0–4.3.")
        for key in ("images", "audio"):
            skeleton.pop(key, None)
        data = {**document, "skeleton": skeleton, "animations": {"idle": motion} if motion is not None else {}}
        # The importer checks each JSON candidate, then reads the selected one again.
        # A user-supplied ".model3" suffix would make the Android reader choose Live2D.
        base = self.base + "-spine" if self.base.lower().endswith(".model3") else self.base
        self.add(f"{base}.json", _json(data), 8, reads=2)
        self.add(f"{base}.atlas", atlas, 4)
        self.textures(atlas.parent, [p.name for p in parse_atlas(atlas).pages])


def write(session, export_model: Callable[[Path], Path], animation: str, target: Path, *,
          source: Path, cancelled: Callable[[], bool]) -> None:
    """Use an isolated plain export for the current textures. Never zip the user's folder."""
    if target.suffix.lower() != ".zip":
        raise ValueError("Choose a ZIP file.")
    motion_files.protect_target(session, target, source=source)
    with tempfile.TemporaryDirectory(prefix="fuwamado-android-") as work, \
            tempfile.TemporaryDirectory(dir=target.parent, prefix=".fuwamado-") as folder:
        if cancelled():
            raise InterruptedError
        root = Path(work).resolve() / "export"
        model = export_model(root).resolve()
        if not model.is_relative_to(root):
            raise ValueError("Invalid model export.")
        clip = motion_files.payload(session, animation) if animation else {}
        pending = Path(folder) / "model.zip"
        with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            # Android shows the model entry's basename in its wallpaper settings.
            base = safe_name(target.stem.removesuffix("-android")[:54])
            package = _Package(archive, base, cancelled)
            if session.project.kind == LIVE2D:
                package.live(model, clip)
            else:
                package.spine(root, session.project.document, clip["animations"][animation] if animation else None)
        if pending.stat().st_size > MAX_ZIP:
            raise ValueError("The Android model ZIP exceeds 96 MiB.")
        if cancelled():
            raise InterruptedError
        pending.replace(target)
