"""Preview and publish new texture pages for an edited Spine document without mutating it."""
from __future__ import annotations

import copy
import io
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from ..studio.animation_editing import AnimationEditingError, _rename_directory
from ..studio.spine_atlas import _rotate_from_page, _unpremultiply, parse_atlas
from .atlas_pack import MAX_IMAGES, MAX_PIXELS, Item, Layout, artwork, name_of, required


@dataclass(frozen=True)
class Insert:
    name: str
    png: bytes
    size: tuple[int, int]

    @classmethod
    def read(cls, name, path):
        image = artwork(path)
        data = io.BytesIO()
        image.save(data, "PNG", compress_level=3)
        return cls(name_of(name), data.getvalue(), image.size)

    def render(self, size, fit):
        with Image.open(io.BytesIO(self.png)) as source:
            image = source.convert("RGBA")
        if image.size == size:
            return image
        if fit == "stretch":
            return image.resize(size, Image.Resampling.LANCZOS)
        if fit == "cover":
            return ImageOps.fit(image, size, Image.Resampling.LANCZOS)
        if fit == "contain":
            return ImageOps.pad(image, size, Image.Resampling.LANCZOS, color=(0, 0, 0, 0))
        raise AnimationEditingError(f"Expected {size[0]} × {size[1]} px: {self.name}")


@dataclass(frozen=True)
class Settings:
    limit: int = 4096
    padding: int = 2
    trim: str = "keep"
    fit: str = "exact"
    used: bool = False


class Regions:
    """Decode each source page once per pass, including pending texture edits."""
    def __init__(self, session, updates=()):
        self.session = session
        self.originals, self.updates = {}, {}
        self.current = None
        self.image = None
        self.names = set(required(session.document))
        for entry in session.atlas_regions():
            name = name_of(entry["name"])
            if name in self.originals:
                raise AnimationEditingError(f"Ambiguous region {name!r}: duplicate atlas entries.")
            self.originals[name] = entry
        for update in updates:
            if update.name in self.updates:
                raise AnimationEditingError(f"Duplicate artwork: {update.name!r}")
            self.updates[update.name] = update
        missing = self.names - self.originals.keys() - self.updates.keys()
        if missing:
            raise AnimationEditingError("Missing artwork: " + ", ".join(sorted(missing)[:8]))
        if len(self.updates) + len(self.originals) > MAX_IMAGES:
            raise AnimationEditingError("Too many artwork files.")

    def reset(self):
        self.current, self.image = None, None

    def size(self, name):
        if name in self.originals:
            return self.originals[name]["size"]
        return self.updates[name].size

    def fetch(self, name, fit):
        if name in self.updates:
            return self.updates[name].render(self.size(name), fit)
        entry = self.originals[name]
        region = entry["region"]
        page = entry["parsed"].pages[region.page_index]
        key = entry["atlas"], page.name
        if self.current != key:
            self.image = self.session._page_image(entry)[0]
            self.current = key
        x, y = region.x, region.y
        w, h = region.physical_size
        if min(x, y) < 0 or x + w > self.image.width or y + h > self.image.height:
            raise AnimationEditingError(f"Region outside the atlas: {name}")
        crop = self.image.crop((x, y, x + w, y + h))
        if page.pma:
            crop = _unpremultiply(crop)
        upright = _rotate_from_page(crop, region.rotation)
        result = Image.new("RGBA", self.size(name))
        result.paste(upright, (region.offset_x, region.offset_top))
        return result

    def plan(self, settings, *, cancelled=lambda: False):
        keys = [k for k in self.originals if not settings.used or k in self.names or k in self.updates]
        keys.extend(k for k in self.updates if k not in self.originals)
        if sum(w * h for w, h in map(self.size, keys)) > MAX_PIXELS:
            raise AnimationEditingError("Untrimmed images exceed 128 megapixels.")
        result = []
        try:
            for name in keys:
                if cancelled():
                    raise InterruptedError
                w, h = self.size(name)
                if min(w, h) <= 0 or max(w, h) > 8192 or w * h > 32_000_000:
                    raise AnimationEditingError(f"Invalid artwork dimensions: {name}")
                region = self.originals[name]["region"] if name in self.originals else None
                index = region.index if region else -1
                if name in self.updates or settings.trim == "tight":
                    item = Item.image(name, self.fetch(name, settings.fit), settings.trim == "tight", index)
                elif settings.trim == "keep":
                    left, top = region.offset_x, region.offset_top
                    rw, rh = region.logical_size
                    if min(left, top) < 0 or left + rw > w or top + rh > h:
                        raise AnimationEditingError(f"Invalid trim rectangle: {name}")
                    item = Item(name, (w, h), (left, top, left + rw, top + rh), index)
                else:
                    item = Item(name, (w, h), (0, 0, w, h), index)
                result.append(item)
        finally:
            self.reset()
        return Layout.arrange(result, limit=settings.limit, padding=settings.padding)

    def preview(self, plan, settings, index):
        try:
            page = plan.pages[index]
            return page.compose(lambda k: self.fetch(k, settings.fit), plan.padding)
        finally:
            self.reset()

    def save(self, target, settings, *, timeline=None, progress=lambda _: None, cancelled=lambda: False):
        """Stage the complete project in a sibling directory. Never rewrite a live source page."""
        target = Path(target).resolve()
        if target.exists() or target.is_relative_to(self.session.original_root):
            raise AnimationEditingError("Choose a new folder outside the source package.")
        layout = self.plan(settings, cancelled=cancelled)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".repack-") as folder:
            root = Path(folder) / "assets"
            root.mkdir()
            clone = copy.copy(self.session)
            project = clone.project = copy.copy(self.session.project)
            old_root = project.source_root
            references = project.references
            removed = set()
            for key, path in self.session._atlas_references().items():
                removed.add(key)
                for page in parse_atlas(path).pages:
                    removed.add((path.parent / page.name).resolve().relative_to(old_root).as_posix())
            project.source_root = root
            project.source_path = root / project.source_path.relative_to(old_root)
            project.model_path = root / project.model_path.relative_to(old_root)
            project.references = {}
            for key, path in references.items():
                if key in removed:
                    continue
                destination = root / key
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
                project.references[key] = destination
            try:
                atlas, *pages = layout.write(root, "artwork", lambda name: self.fetch(name, settings.fit), cancelled=cancelled,
                                             progress=lambda p: progress(p * .8))
            finally:
                self.reset()
            for path in (atlas, *pages):
                project.references[path.name] = path
            if project.wrapper is not None:
                project.wrapper = copy.deepcopy(project.wrapper)
                entries = project.wrapper.get("atlases") or []
                if len(entries) > 1 and any(set(e) - {"atlas", "textures"} for e in entries):
                    raise AnimationEditingError("Cannot merge custom metadata on multiple atlases.")
                info = entries[0] if entries else {}
                project.wrapper["atlases"] = [{**info, "atlas": atlas.name, "textures": [p.name for p in pages]}]
            clone._textures = {}
            clone._atlas_cache = clone._signature_cache = None
            if cancelled():
                raise InterruptedError
            package = Path(folder) / "copy"
            saved = clone.save_copy(package, editor_timeline=timeline)
            relative = Path(saved["model_path"]).relative_to(package)
            if cancelled():
                raise InterruptedError
            _rename_directory(package, target)
        progress(1.)
        return target / relative
