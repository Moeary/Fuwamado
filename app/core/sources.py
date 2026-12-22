"""Open anything the preview can show: a model, a picture, a folder, a package or an archive.

Packages and archives are unpacked into a disposable folder below ``temp_root``;
whoever opened the source calls ``Source.dispose`` when it is no longer shown.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import flet_anim as anim

from .. import edition
from ..studio import toolchain
from ..studio.extract.batch import run_extraction_batch
from ..studio.extract.detector import is_unity_bundle, scan_package_folder
from ..studio.extract.models import ExtractMode
from .models import IMAGE

_log = logging.getLogger(__name__)

IMAGES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tga", ".psd")
PACKAGES = (".lpk", ".wpk", ".unity3d", ".bundle", ".assets", ".ab")
ARCHIVES = (".zip", ".7z", ".rar", ".tar", ".tgz", ".gz", ".xz")
MAX_IMAGES = 2000


class SourceError(RuntimeError):
    """Nothing can be shown; the text is for the user."""


@dataclass(frozen=True)
class Item:
    path: Path
    name: str
    kind: str  # live2d, spine or image


@dataclass(frozen=True)
class Source:
    path: Path
    root: Path  # where the items are; a disposable folder for packages
    items: tuple[Item, ...]
    temporary: bool = False

    def dispose(self) -> None:
        if self.temporary:
            shutil.rmtree(self.root, ignore_errors=True)


def is_model(path: Path) -> bool:
    try:
        return anim.detect(path) in ("live2d", "spine")
    except (OSError, ValueError):
        return False


def find_items(root: Path) -> tuple[Item, ...]:
    """Models first, then pictures by path."""
    models = [Item(m.path, m.name, m.kind) for m in anim.find_models(root) if m.kind in ("live2d", "spine")]
    pictures: list[Item] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files, key=str.casefold):
            if name.lower().endswith(IMAGES) and not name.startswith("."):
                path = Path(folder, name)
                pictures.append(Item(path, str(path.relative_to(root)), IMAGE))
                if len(pictures) >= MAX_IMAGES:
                    return (*models, *pictures)
    return (*models, *pictures)


def _member_name(info: zipfile.ZipInfo) -> str:
    """ZIP names without the UTF-8 mark are in the packer's own code page."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for encoding in ("utf-8", "gbk", "shift_jis"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return info.filename


def _command(tool: Path, archive: Path, target: Path) -> list[str]:
    name = tool.stem.lower()
    if name == "bsdtar":
        return [str(tool), "-xf", str(archive), "-C", str(target)]
    if name == "unar":
        return [str(tool), "-quiet", "-force-overwrite", "-output-directory", str(target), str(archive)]
    if name in ("unrar", "rar"):
        return [str(tool), "x", "-y", "-p-", str(archive), f"{target}{os.sep}"]
    if name == "bz":
        return [str(tool), "x", "-y", f"-o:{target}", str(archive)]
    return [str(tool), "x", "-y", "-p-", f"-o{target}", str(archive)]


def unpack(archive: Path, target: Path) -> None:
    """Unpack an archive; nothing is written outside ``target`` and links are dropped."""
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as package:
            for info in package.infolist():
                info.filename = _member_name(info)
                package.extract(info, target)  # removes ".." and drive names
    else:
        tool = toolchain.find_archive_extractor()
        if tool is None and edition.in_browser():
            raise SourceError("The browser edition can only unpack ZIP archives.")
        if tool is None:
            raise SourceError("7-Zip is needed for this archive. Install it or choose its file in the settings.")
        done = subprocess.run(_command(tool, archive, target), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode:
            raise SourceError((done.stderr or done.stdout).strip()[-600:] or f"{tool.name} failed")
    for path in list(target.rglob("*")):
        if path.is_symlink():
            path.unlink()


def _extract(paths: list[Path], configs: list[Path], target: Path) -> str:
    """Take models out of packages, or only pictures where there is no model; returns the first error."""
    result = run_extraction_batch(paths, target, ExtractMode.FULL, config_files=configs)
    failed = [item for item in result.items if not item.success]
    unity = [item.source for item in failed if item.source_type.value == "UNITY"]
    if unity:
        second = run_extraction_batch(unity, target, ExtractMode.TEXTURES)
        failed = [i for i in failed if i.source not in unity] + [i for i in second.items if not i.success]
    return next((item.error or item.message for item in failed), "")


def open_source(path: str | Path, temp_root: Path) -> Source:
    """Blocking. Raises ``SourceError`` or ``OSError`` when there is nothing to show."""
    path = Path(path).expanduser().resolve(strict=True)
    if path.is_dir():
        items = find_items(path)
        packages, _configs = scan_package_folder(path) if not items else ([], [])
        if items:
            return Source(path, path, items)
        if not packages:
            raise SourceError(f"No models or pictures in {path}")
        return _open_packed(path, temp_root)
    suffix = path.suffix.lower()
    if suffix in IMAGES:  # with its neighbours, to step through them
        pictures = sorted((p for p in path.parent.iterdir() if p.suffix.lower() in IMAGES and p.is_file()
                           and not p.name.startswith(".")), key=lambda p: p.name.casefold())
        return Source(path, path.parent, tuple(Item(p, p.name, IMAGE) for p in pictures[:MAX_IMAGES]))
    if suffix in PACKAGES or suffix in ARCHIVES or is_unity_bundle(path):
        return _open_packed(path, temp_root)
    if is_model(path):
        return Source(path, path.parent, (Item(path, re.sub(r"\.model3?$", "", path.stem), anim.detect(path)),))
    raise SourceError(f"{path.name} is not a model, picture, package or archive this app knows")


def _open_packed(path: Path, temp_root: Path) -> Source:
    temp_root.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=f"source-{os.getpid()}-", dir=temp_root)).resolve()
    try:
        error = ""
        if path.is_dir() or path.suffix.lower() not in ARCHIVES:
            packages, configs = scan_package_folder(path) if path.is_dir() else ([path], [path.parent / "config.json"])
            error = _extract([Path(p) for p in packages], [Path(c) for c in configs if Path(c).is_file()], root)
        else:
            unpack(path, root)
            packages, configs = scan_package_folder(root)
            if packages:
                error = _extract([Path(p) for p in packages], [Path(c) for c in configs], root / "unpacked")
        items = find_items(root)
        if not items:
            raise SourceError(error or f"No models or pictures in {path.name}")
        if error:
            _log.warning("Part of %s could not be unpacked: %s", path, error)
        return Source(path, root, items, temporary=True)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def clean(temp_root: Path) -> None:
    """Remove folders a crashed run left behind; those of a running copy of the app stay."""
    for folder in temp_root.glob("source-*"):
        try:
            pid = int(folder.name.split("-")[1])
            if pid != os.getpid() and not _alive(pid):
                shutil.rmtree(folder, ignore_errors=True)
        except (ValueError, IndexError):
            continue


def _alive(pid: int) -> bool:
    if os.name == "nt":  # os.kill would end the process there
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
        return bool(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True
