"""Plain data the core hands to the interface."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

LIVE2D = "live2d"
SPINE = "spine"
IMAGE = "image"  # only in the preview; the library lists models


@dataclass(frozen=True, slots=True)
class ScannedModel:
    """A model entry file found on disk."""

    path: str
    kind: str  # LIVE2D or SPINE
    format: str  # flet_anim.ModelFile.format: model3, spine-json, spine-binary, viewerex
    name: str
    mtime_ns: int
    size: int
    digest: str = ""  # fingerprint of the entry, for an unambiguous rename within a source


@dataclass(frozen=True, slots=True)
class ScanResult:
    folder: str
    models: tuple[ScannedModel, ...]
    legacy: int = 0  # Cubism 2 models (.moc), which no backend plays


@dataclass(frozen=True, slots=True)
class LibraryEntry:
    """A model in the library."""

    id: int
    path: str
    kind: str
    format: str
    name: str
    mtime_ns: int
    size: int
    added_at: float
    opened_at: float = 0.0
    favorite: bool = False
    folder_id: int = 0
    storage: str = "linked"
    missing: bool = False
    alias: str = ""
    tags: tuple[str, ...] = ()
    opens: int = 0

    @property
    def title(self) -> str:
        return self.alias or self.name

    @property
    def folder_name(self) -> str:
        return Path(self.path).parent.name

    @property
    def signature(self) -> tuple[str, int, int]:
        """Changes with the file, so a cached thumbnail is made again."""
        return self.path, self.mtime_ns, self.size


@dataclass(frozen=True, slots=True)
class LibraryFolder:
    id: int
    path: str
    storage: str
    label: str
    count: int = 0
    missing: int = 0
    offline: bool = False
    archived: bool = False
