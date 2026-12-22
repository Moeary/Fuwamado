"""Download AssetStudio and the .NET runtime it needs, when the user asks for it.

Both are the publishers' own files with a pinned checksum, unpacked into the
app's data folder; nothing is installed into the system.
"""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import toolchain

Progress = Callable[[float], None]  # 0–1


@dataclass(frozen=True)
class Download:
    url: str
    algorithm: str
    digest: str
    size: int  # about; only for the progress bar and what the user is told


ASSETSTUDIO = Download(
    "https://github.com/aelurum/AssetStudio/releases/download/v0.19.0/AssetStudioModCLI_net9_portable.zip",
    "sha256", "4ee4befc2316885dcb4c2dc0a07c01967a6fba23fdfd1b44e0285799de6ac662", 24_586_947)
_DOTNET = "https://builds.dotnet.microsoft.com/dotnet/Runtime/9.0.23/dotnet-runtime-9.0.23-"
DOTNET = {
    "osx-arm64": Download(
        _DOTNET + "osx-arm64.tar.gz", "sha512",
        "9c1cc0308303460ef8474c0e7ca19b737e2d34e5898af3ff6a9c0846fff3b8eb"
        "2f1cdcb9cb6fd46737dc39800c0b87c0d6e272a9afae9068b488089fba3ff71e", 30_842_678),
    "osx-x64": Download(
        _DOTNET + "osx-x64.tar.gz", "sha512",
        "129caa3a37bf77e0e502c46629b20ba89c3206799f82ea352f2beb0b322610cc"
        "ced8093c05b9ef099daf65e5bc8ca4701663462516321865de6832e661c21e87", 32_000_000),
    "linux-x64": Download(
        _DOTNET + "linux-x64.tar.gz", "sha512",
        "6a80895a9f43d36ff95ee79103b6006d803d2aae9d82c6df14962e6ad2e7f884"
        "3bf31b9440baa9d44a3d931b805698d3944f8a5573dac2f33e339a55cf2cd370", 32_000_000),
    "linux-arm64": Download(
        _DOTNET + "linux-arm64.tar.gz", "sha512",
        "0606e212e46a7fe4d2a4a11cdb52f2be4a18e68d2bd564a724abecc624a8b347"
        "b6d0ce976b94f60b7863277fee74b416d89e8c4a50b74e3addb324ee36489fc9", 32_000_000),
    "win-x64": Download(
        _DOTNET + "win-x64.zip", "sha512",
        "9d8a933589fa79a381d1b831f07ef79793de3f406262bc076b969ea01a85744d"
        "6bb45dd64458ee8949e0d69574fb0f0b8949eb3b939afcecf9d071f9615c6acf", 32_000_000),
}


def dotnet_download() -> Download | None:
    system = {"darwin": "osx", "win32": "win"}.get(sys.platform, "linux")
    machine = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    return DOTNET.get(f"{system}-{machine}")


def missing() -> tuple[tuple[str, Download], ...]:
    """What ``install`` would download, as (folder name, download)."""
    needed = []
    found = toolchain.find_assetstudio_cli()
    if found is None:
        needed.append(("AssetStudioCLI", ASSETSTUDIO))
    if (found is None or found.suffix == ".dll") and toolchain.find_dotnet() is None and (item := dotnet_download()):
        needed.append(("dotnet", item))
    return tuple(needed)


def _context():
    import ssl  # here: Python in the browser has none, and nothing to download

    try:  # the Python inside a packaged app does not know the system's certificates
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _fetch(item: Download, target: Path, progress: Progress) -> None:
    digest, done = hashlib.new(item.algorithm), 0
    with urllib.request.urlopen(item.url, timeout=30, context=_context()) as response, target.open("wb") as output:
        while block := response.read(1 << 18):
            output.write(block)
            digest.update(block)
            done += len(block)
            progress(min(1.0, done / item.size))
    if digest.hexdigest() != item.digest:
        raise RuntimeError(f"The checksum of the downloaded file is wrong: {item.url}")


def _unpack(archive: Path, folder: Path) -> None:
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as package:
            package.extractall(folder)
    else:
        with tarfile.open(archive) as package:
            package.extractall(folder, filter="data")


def install(progress: Progress = lambda _part: None) -> None:
    """Get everything ``missing()`` names. Blocking; raises OSError or RuntimeError."""
    items = missing()
    total = sum(item.size for _name, item in items) or 1
    before = 0
    toolchain.TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    for name, item in items:
        with tempfile.TemporaryDirectory(prefix=".download-", dir=toolchain.TOOLS_DIR) as work:
            archive, folder = Path(work, "archive"), Path(work, "files")
            _fetch(item, archive, lambda part, b=before, s=item.size: progress((b + part * s) / total))
            _unpack(archive, folder)
            target = toolchain.TOOLS_DIR / name
            shutil.rmtree(target, ignore_errors=True)
            os.replace(folder, target)
        before += item.size
    progress(1.0)
