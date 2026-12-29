"""Optional Windows x64 ZIP from a Linux build host with MinGW-w64 and uv.

The regular Windows build uses Flet's native runner. This separate package
travels with a Python interpreter and the matching official desktop client.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

from anim_package import WIN_CUBISM, WIN_NOTICES, WIN_SPINE, locked_wheel
from flet_anim.spine.platforms import check_library
from PIL import Image

import build

ROOT = build.ROOT
WORK = ROOT / "build/windows-portable"
PYTHON = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261026/"
    "cpython-3.13.18%2B20261026-x86_64-pc-windows-msvc-install_only_stripped.tar.gz",
    "7369f7a35f261222a6ac8b3a87c1c88eeebee8af945d85346202591a64038dd3",
)
CLIENT = ("https://github.com/flet-dev/flet/releases/download/v1.1.4/flet-windows.zip",
          "f0bfde08366ba8995b3a5048a29c7af5703bb17e0ef99ee8537be799adc62448")
ISOLATED_PATH = ".\nDLLs\nLib\n..\\program\nLib\\site-packages\nimport site\n"


def fetch(url: str, digest: str) -> Path:
    path = ROOT / ".native/cache" / (digest + "-" + url.rsplit("/", 1)[1])
    path.parent.mkdir(parents=True, exist_ok=True)
    candidate = path if path.exists() else path.with_suffix(".partial")
    if candidate != path:
        with urllib.request.urlopen(url, timeout=180) as src, candidate.open("wb") as dest:
            shutil.copyfileobj(src, dest)
    with candidate.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise SystemExit(f"Unexpected checksum for {candidate}")
    if candidate != path:
        candidate.replace(path)
    return path


def compile_native(work: Path) -> tuple[Path, Path]:
    work.mkdir(parents=True, exist_ok=True)
    prefix = "x86_64-w64-mingw32-"
    converter = work / "converter"
    subprocess.run(["cmake", "-S", ROOT / "third_party/spine_converter", "-B", converter,
                    "-DCMAKE_SYSTEM_NAME=Windows", "-DCMAKE_BUILD_TYPE=Release",
                    f"-DCMAKE_C_COMPILER={prefix}gcc-posix", f"-DCMAKE_CXX_COMPILER={prefix}g++-posix"], check=True)
    subprocess.run(["cmake", "--build", converter, "--target", "lpk_spine_converter", "--parallel",
                    os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL", "2")], check=True)
    library = converter / "lpk_spine_converter.dll"
    subprocess.run([prefix + "strip", "--strip-unneeded", library], check=True)
    with Image.open(build.ICON) as image:
        image.save(work / "app.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    (work / "app.rc").write_text('1 ICON "app.ico"\n', encoding="ascii")
    subprocess.run([prefix + "windres", "-i", "app.rc", "-o", "app.o"], cwd=work, check=True)
    launcher = work / "Fuwamado.exe"
    subprocess.run([prefix + "gcc", "-Os", "-Wall", "-Werror", "-municode", "-mwindows", "-static", "-s",
                    Path(__file__).with_name("windows") / "launcher.c", work / "app.o", "-o", launcher], check=True)
    return launcher, library


def runtimes(program: Path, *, slim: bool) -> None:
    with zipfile.ZipFile(io.BytesIO(locked_wheel(ROOT, "win_amd64"))) as wheel:
        def copy(folder, dest, names):
            for name in names:
                target = program / "native" / dest / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(wheel.read(f"flet_anim/_runtimes/{folder}/{name}"))

        for family in build.PINS:
            folder = f"spine/abi{build.ABI}/{family}"
            copy(folder, folder, WIN_SPINE)
        copy("licenses", "licenses", WIN_NOTICES)
        if not slim:
            copy("cubism-win32-x86_64", "cubism", WIN_CUBISM)
    (program / "native/Fuwamado.portable").touch()


def assemble(out: Path, launcher: Path, library: Path, *, slim: bool) -> None:
    """Use a new output folder. Never merge an older full edition into a slim one."""
    out.mkdir(parents=True)
    program = out / "program"
    version = build.app_version()
    runtimes(program, slim=slim)
    build.stage_app(program, library, version, slim=slim)
    shutil.copy2(launcher, out)
    with zipfile.ZipFile(fetch(*CLIENT)) as archive:
        archive.extractall(out)
    shutil.copy2(launcher.parent / "app.ico", out / "flet/data/app_icon.ico")
    with tarfile.open(fetch(*PYTHON)) as archive:
        archive.extractall(out, filter="data")
    python = out / "python"
    (python / "python313._pth").write_text(ISOLATED_PATH, encoding="ascii")
    shutil.copy2(out / "flet/msvcp140.dll", python)
    packages = python / "Lib/site-packages"
    shutil.rmtree(packages)  # replace the build interpreter's pip with only the application wheels
    subprocess.run(["uv", "pip", "install", "--python", sys.executable, "--target", packages,
                    "--link-mode", "copy", "--only-binary", ":all:", "--python-version", "3.13",
                    "--python-platform", "x86_64-pc-windows-msvc", "-r", program / "pyproject.toml"], check=True)
    (packages / ".lock").unlink(missing_ok=True)
    for folder in (packages / "bin", packages / "Scripts", packages / "flet_web/web/pyodide",
                   python / "Scripts", python / "include", python / "libs", python / "Lib/ensurepip",
                   *python.rglob("__pycache__")):
        if folder.is_dir():
            shutil.rmtree(folder)
    for path in (packages / "flet_web/web").rglob("*"):
        if path.suffix in (".symbols", ".map"):
            path.unlink()
    (program / "pyproject.toml").unlink()
    audit(out, slim=slim)


def audit(out: Path, *, slim: bool) -> None:
    build.audit("windows", out, slim=slim)
    for name in ("Fuwamado.exe", "flet/flet.exe", "flet/data/app.so", "flet/flutter_windows.dll",
                 "program/main.py", "program/native/Fuwamado.portable", "python/python.exe",
                 "python/python313.dll", "python/Lib/site-packages/pywin32.pth"):
        if not (out / name).is_file():
            raise SystemExit(f"Missing portable file: {name}")
    if (out / "python/python313._pth").read_text(encoding="ascii") != ISOLATED_PATH:
        raise SystemExit("Missing isolated interpreter paths")
    # Flutter stores its compiled Dart snapshot as ELF even in the Windows client.
    check_library(out / "flet/data/app.so", system="linux", machine="x86_64")
    for path in out.rglob("*"):
        if path.is_symlink():
            raise SystemExit(f"Unexpected symlink: {path}")
        if path.suffix.lower() in (".dll", ".pyd", ".exe"):
            check_library(path, system="win32", machine="x86_64")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slim", action="store_true")
    args = parser.parse_args()
    out = WORK / ("slim" if args.slim else "standard")
    launcher, library = compile_native(WORK / "native")
    if out.exists():
        shutil.rmtree(out)
    assemble(out, launcher, library, slim=args.slim)
    result = build.pack("windows", "Windows-standalone", build.app_version(), out, slim=args.slim, cross="x86_64")
    print(f"{result.relative_to(ROOT)} ({result.stat().st_size / 1e6:.0f} MB). Verify on Windows before distribution.")


if __name__ == "__main__":
    main()
