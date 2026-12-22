"""Build the browser edition: a folder of static files, with Python as WebAssembly.

    pixi run -e web build-wasm             # into dist/web, plus a zip
    pixi run -e web build-wasm --no-zip
    pixi run -e web build-wasm --live2d   # a trial of Live2D previews, see below

Any web server can deliver the result; there is no Python on it.  Steps:

1. Stage main.py, app/, the Spine runtimes and the converter built by
   wasm_native.py.  Live2D is left out, unless ``--live2d`` adds the bridge of
   `native-wasm --live2d` with the open Cubism Framework.  Publishing such a site
   can need a license from Live2D.  Cubism Core is never staged: users add their own.
2. Fill __pypackages__: pure packages from the installed (locked) environment,
   compiled ones from Pyodide's own distribution, checked against its hashes.
3. Compile everything to bytecode and let ``flet publish`` add its client and Pyodide.
"""
from __future__ import annotations

import argparse
import compileall
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
from pathlib import Path

import wasm_native
import web_fonts
from flet_cli.utils.pyodide import ensure_pyodide

ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / "build" / "wasm-src"
SITE = ROOT / "dist" / "web"
CACHE = ROOT / ".native" / "cache" / "pyodide"
PYTHON, PYODIDE = "3.13", "0.29.5"  # Emscripten 4.0.9, see pixi.toml
PURE = ("flet", "flet-anim", "repath", "six", "attrs", "typing-extensions", "filetype", "psd-tools")
COMPILED = ("numpy", "pillow", "msgpack", "sqlite3")
LATER = ("opencv-python",)  # large and only for PSD work: the app loads it once its window shows
CORE_FILE = re.compile(r"Live2DCubismCore", re.IGNORECASE)
LIVE2D_FILE = re.compile(r"Live2DCubismCore|flet_cubism|_live2d\.so", re.IGNORECASE)
LIBRARY = re.compile(r"\.(so|dylib|dll|pyd|exe)$", re.IGNORECASE)

PYPROJECT = """\
[project]
name = "fuwamado"
version = "{version}"
description = "Live2D and Spine model tools"
requires-python = ">=3.13,<3.14"
dependencies = []

[tool.flet]
product = "Fuwamado"
"""


def app_version() -> str:
    return re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "app/version.py").read_text(encoding="utf-8")).group(1)


def copy_pure(name: str, target: Path) -> None:
    """The files of an installed package. A compiled speed-up is left out; psd-tools has the same code in Python."""
    for item in metadata.distribution(name).files or ():
        path = item.as_posix()
        if ".." in path or "__pycache__" in path or re.search(r"\.(so|pyd|dylib|cpp|c|pyx)$", path):
            continue
        output = target / path
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item.locate(), output)


def pyodide_wheel(name: str, lock: dict) -> Path:
    package = lock["packages"][name]
    wheel = CACHE / package["file_name"]
    if not wheel.is_file() or hashlib.sha256(wheel.read_bytes()).hexdigest() != package["sha256"]:
        CACHE.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full/{package['file_name']}", timeout=60) as reply:
            data = reply.read()
        if hashlib.sha256(data).hexdigest() != package["sha256"]:
            raise SystemExit(f"{wheel.name} does not have the expected SHA-256")
        wheel.write_bytes(data)
    return wheel


def stage(version: str, live2d: bool = False) -> list[Path]:
    """Returns the wheels the site offers beside the app."""
    if missing := wasm_native.missing():
        raise SystemExit(f"Not built for the browser yet: {', '.join(missing)}. Run: pixi run native-wasm")
    if live2d and not wasm_native.live2d_library().is_file():
        raise SystemExit("The Live2D bridge is not built for the browser yet. Run: pixi run native-wasm --live2d")
    if STAGE.exists():
        shutil.rmtree(STAGE)
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    packages = STAGE / "__pypackages__"
    packages.mkdir(parents=True)
    shutil.copy2(ROOT / "main.py", STAGE)
    shutil.copytree(ROOT / "app", STAGE / "app", ignore=skip)
    shutil.copytree(wasm_native.WASM / "spine", STAGE / "native/spine")
    shutil.copytree(wasm_native.WASM / "converter", STAGE / "native/converter")
    if live2d:
        shutil.copytree(wasm_native.live2d_library().parent, STAGE / "native/live2d")
    (STAGE / "pyproject.toml").write_text(PYPROJECT.format(version=version), encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        ensure_pyodide(PYODIDE, Path(tmp) / "pyodide")  # cached; the lock file names the packages
        lock = json.loads((Path(tmp) / "pyodide/pyodide-lock.json").read_text(encoding="utf-8"))
    with ThreadPoolExecutor() as pool:
        wheels = list(pool.map(lambda name: pyodide_wheel(name, lock), (*COMPILED, *LATER)))
    for wheel in wheels[:len(COMPILED)]:
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(packages)
    for name in PURE:
        copy_pure(name, packages)
    for unused in ("flet_anim/docs", "numpy/f2py", "numpy/tests"):
        shutil.rmtree(packages / unused, ignore_errors=True)
    return wheels[len(COMPILED):]


def compile_stage() -> None:
    """Bytecode instead of source: Python in the browser starts seconds earlier. Flet names main.py."""
    if not compileall.compile_dir(STAGE, quiet=1, legacy=True, workers=0, stripdir=str(STAGE)):
        raise SystemExit("Some files could not be compiled")
    for source in STAGE.rglob("*.py"):
        if source != STAGE / "main.py":
            source.unlink()


def audit(live2d: bool = False) -> None:
    names = [path.relative_to(STAGE).as_posix() for path in STAGE.rglob("*") if path.is_file()]
    if found := [name for name in names if (CORE_FILE if live2d else LIVE2D_FILE).search(name)]:
        raise SystemExit(f"The build contains Live2D files: {found[:5]}")
    if found := [name for name in names if LIBRARY.search(name) and (STAGE / name).read_bytes()[:4] != b"\0asm"]:
        raise SystemExit(f"These files cannot run in a browser: {found[:5]}")


def publish(base_url: str, later: list[Path]) -> None:
    command = [sys.executable, "-c", "from flet.cli import main; main()", "publish", str(STAGE), "--distpath", str(SITE),
               "--python-version", PYTHON, "--no-cdn", "--app-name", "Fuwamado", "--app-short-name", "Fuwamado",
               "--route-url-strategy", "hash", "--base-url", base_url]
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if done.returncode:
        raise SystemExit((done.stdout + done.stderr)[-3000:])
    index = SITE / "index.html"
    text = index.read_text(encoding="utf-8")
    # Flet 1.1.4 writes a path the worker's import() takes for the name of a package.
    fixed = text.replace('flet.pyodideUrl="pyodide/pyodide.mjs"', 'flet.pyodideUrl=new URL("pyodide/pyodide.mjs", document.baseURI).href')
    if fixed == text:
        raise SystemExit("flet publish writes another index.html now: check the address of Pyodide in it")
    index.write_text(fixed, encoding="utf-8")
    shutil.copy2(ROOT / "app/server/send.html", SITE)
    shutil.copy2(ROOT / "docs/THIRD_PARTY_NOTICES.md", SITE)
    shutil.copytree(ROOT / "app/server/web", SITE, dirs_exist_ok=True)  # the icons
    shutil.copytree(web_fonts.ensure(), SITE / "assets/fonts", dirs_exist_ok=True)
    (SITE / "packages").mkdir()
    for wheel in later:
        shutil.copy2(wheel, SITE / "packages" / f"{wheel.name.split('-')[0]}.zip")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-zip", action="store_true")
    parser.add_argument("--base-url", default="/", help="the folder of the web site it will be in")
    parser.add_argument("--live2d", action="store_true", help="with the bridge for Live2D previews (a trial, not for publishing)")
    args = parser.parse_args()
    started, version = time.monotonic(), app_version()
    later = stage(version, args.live2d)
    compile_stage()
    audit(args.live2d)
    publish(args.base_url, later)
    size = sum(path.stat().st_size for path in SITE.rglob("*") if path.is_file())
    print(f"{SITE.relative_to(ROOT)}: {size / 1e6:.0f} MB")
    if not args.no_zip:
        archive = shutil.make_archive(str(ROOT / "dist" / f"Fuwamado-Web-v{version}{'-live2d' if args.live2d else ''}"), "zip", SITE)
        print(f"{Path(archive).relative_to(ROOT)}: {Path(archive).stat().st_size / 1e6:.0f} MB")
    print(f"Done in {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main()
