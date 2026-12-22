"""Build Fuwamado with ``flet build`` from a clean staging copy.

    pixi run build               # this machine's desktop platform
    pixi run build --no-smoke    # skip launching the result
    pixi run build --no-zip      # leave out dist/

Steps:

1. Stage only what the app needs in build/flet-src: main.py, app/, the five
   Spine runtimes (native/spine) and the Spine converter with its license
   (native/converter). Live2D is never staged: every user accepts
   Live2D's agreements personally.
2. Write pyproject.toml there from ``PYPROJECT`` with app/version.py's version.
3. Run ``flet build`` there, for this machine's CPU only: the runtimes hold one.
4. macOS: check the CPU of the executables, and that every library loads on
   ``OLDEST_MACOS``. All: refuse a build with Live2D files.
5. Launch the result with a temporary data folder and let it play the Lumi
   sample (app/ui/smoke.py): it must know it is packaged, find all five Spine
   runtimes in itself, show a picture that is not empty, convert and edit the
   sample, and start the PSD worker and the MCP server.
6. Zip it as dist/Fuwamado-<Platform>-<amd64|arm64>-v<version>.zip.
   macOS: only if its signature is still whole after the check.
7. macOS: forget the build's own bundles in Launch Services, so Spotlight and
   "Open With" do not list them.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from flet_anim.spine.runtime import LIBRARY, PINS, runtime_dir
from native import CONVERTER

ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / "build" / "flet-src"
OUTPUT = ROOT / "build" / "flet-out"
DIST = ROOT / "dist"
ICON = ROOT / "app" / "icon.png"
NAME = "Fuwamado"
PLATFORMS = {"darwin": ("macos", "macOS"), "win32": ("windows", "Windows"), "linux": ("linux", "Linux")}
LIVE2D_FILE = re.compile(r"Live2DCubismCore|flet_cubism\.(dylib|dll|so)|_live2d\.so", re.IGNORECASE)
LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
OLDEST_MACOS = (14, 0)  # what the Spine runtimes are compiled for
BUILD_ATTEMPTS, RETRY_WAIT = 2, 20
SMOKE_TIMEOUT = 150

# For ``flet build`` only, development uses pixi.toml: keep the versions the same.
PYPROJECT = """\
[project]
name = "fuwamado"
version = "{version}"
description = "Live2D and Spine preview"
requires-python = ">=3.13,<3.14"
dependencies = [
  "flet[desktop]==1.1.4",
  "flet-anim[spine,live2d,lottie]==0.8.0",
  "numpy>=2.1,<3",
  "pillow>=12.1",
  "filetype>=1.2,<2",
  "psd-tools>=1.17,<2",
  "opencv-python-headless>=4.13.0.92,<5",
  "mcp>=1.28,<2",
]

[tool.flet]
product = "Fuwamado"
artifact = "Fuwamado"
org = "io.github.moeary"
company = "Moeary"

[tool.flet.app]
path = "."
module = "main"

[tool.flet.compile]
packages = false  # OpenCV reads its config.py when it is imported
"""


def app_version() -> str:
    return re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "app/version.py").read_text(encoding="utf-8")).group(1)


def arch() -> str:
    machine = platform.machine().lower()
    return "arm64" if machine in ("arm64", "aarch64") else "amd64"


def stage(version: str) -> None:
    missing = [family for family in PINS if not (runtime_dir(family) / LIBRARY).is_file()]
    if missing:
        raise SystemExit(f"Spine runtimes missing: {', '.join(missing)}. Run: pixi run native")
    if not CONVERTER.is_file():
        raise SystemExit("The Spine converter is missing. Run: pixi run native converter")
    if STAGE.exists():
        shutil.rmtree(STAGE)
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    STAGE.mkdir(parents=True)
    shutil.copy2(ROOT / "main.py", STAGE)
    shutil.copytree(ROOT / "app", STAGE / "app", ignore=skip)
    for family in PINS:
        source = runtime_dir(family)
        shutil.copytree(source, STAGE / "native/spine/abi2" / family, ignore=skip)
    converter = STAGE / "native/converter"
    converter.mkdir()
    shutil.copy2(CONVERTER, converter)
    for notice in ("LICENSE", "THIRD_PARTY_NOTICES.md"):  # must accompany the library
        shutil.copy2(ROOT / "third_party/spine_converter" / notice, converter)
    shutil.copy2(ROOT / "docs/THIRD_PARTY_NOTICES.md", STAGE)
    (STAGE / "assets").mkdir()
    shutil.copy2(ICON, STAGE / "assets" / "icon.png")
    (STAGE / "pyproject.toml").write_text(PYPROJECT.format(version=version), encoding="utf-8")


def flet_build(target: str, version: str) -> Path:
    out = OUTPUT / target
    command = [sys.executable, "-c", "from flet.cli import main; main()", "build", target, "--yes",
               "--no-rich-output", "--skip-flutter-doctor", "--build-version", re.sub(r"[^0-9.].*$", "", version),
               "--output", str(out)]
    env = {k: v for k, v in os.environ.items() if k != "PIXI_PROJECT_ROOT"}
    if target == "macos":
        cpu = platform.machine().lower()
        command += ["--arch", cpu]  # the Python packages
        env["FLUTTER_XCODE_ARCHS"] = cpu  # the runner and the Dart code
    for attempt in range(1, BUILD_ATTEMPTS + 1):
        if out.exists():
            shutil.rmtree(out)
        if subprocess.run(command, cwd=STAGE, env=env, check=False).returncode == 0:
            return out
        if attempt < BUILD_ATTEMPTS:
            print(f"flet build failed, trying again in {RETRY_WAIT} s (downloads drop now and then)", flush=True)
            time.sleep(RETRY_WAIT)
    raise SystemExit("flet build failed")


def executable(target: str, out: Path) -> Path:
    path = {"macos": out / f"{NAME}.app/Contents/MacOS/{NAME}", "windows": out / f"{NAME}.exe"}.get(target, out / NAME)
    if not path.is_file():
        raise SystemExit(f"{path} is missing")
    return path


def audit(target: str, out: Path) -> None:
    names = []
    for path in out.rglob("*"):
        names.append(path.relative_to(out).as_posix())
        if path.suffix == ".zip" and path.is_file():
            with zipfile.ZipFile(path) as archive:
                names += archive.namelist()
    if found := [name for name in names if LIVE2D_FILE.search(name)]:
        raise SystemExit(f"The build contains Live2D files: {found[:5]}")
    if target != "macos":
        return
    cpu, contents = platform.machine().lower(), executable(target, out).parents[1]
    for binary in (executable(target, out), contents / "Frameworks/App.framework/App"):
        found = subprocess.check_output(["lipo", "-archs", str(binary)], text=True).split()
        if found != [cpu]:
            raise SystemExit(f"{binary} is built for {', '.join(found)}, not {cpu}")
    if found := [f"{path.name} ({'.'.join(map(str, needs))})" for path in contents.rglob("*")
                 if path.suffix in (".dylib", ".so") and path.is_file() and (needs := needed_macos(path)) > OLDEST_MACOS]:
        raise SystemExit(f"These libraries need a newer macOS than {'.'.join(map(str, OLDEST_MACOS))}: {found[:5]}")


def needed_macos(library: Path) -> tuple[int, ...]:
    commands = subprocess.run(["otool", "-l", str(library)], capture_output=True, text=True, check=False).stdout
    found = re.search(r"\bminos (\d+)\.(\d+)", commands)
    return tuple(int(part) for part in found.groups()) if found else (0, 0)


def smoke(program: Path) -> None:
    import flet_anim as anim

    try:
        model = anim.sample("spine")
    except FileNotFoundError:
        raise SystemExit("The check plays the Lumi sample. Run: pixi run samples") from None
    borrowed = None
    if library := os.environ.get("SOFTWARE_OPENGL"):  # CI's Windows machines have no OpenGL driver
        borrowed = Path(shutil.copy2(library, program.parent))
    try:
        launch(program, model)
    finally:
        if borrowed:
            give_back(borrowed)


def give_back(library: Path) -> None:
    """Not part of the build. Windows keeps it until the last renderer has ended."""
    for _ in range(40):
        try:
            return library.unlink()
        except PermissionError:
            time.sleep(0.5)
    raise SystemExit(f"{library.name} is still in use: a process of the app did not end")


def launch(program: Path, model: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="fuwamado-smoke-", ignore_cleanup_errors=True) as tmp:
        report_path = Path(tmp) / "report.json"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "FLET_", "PIXI_", "CONDA_"))}
        env.update(FUWAMADO_SMOKE_REPORT=str(report_path), FUWAMADO_SMOKE_MODEL=str(model),
                   FUWAMADO_DATA_DIR=str(Path(tmp) / "data"))
        process = subprocess.Popen([str(program)], env=env, cwd=tmp)
        try:
            try:
                process.wait(SMOKE_TIMEOUT / 3)
            except subprocess.TimeoutExpired:
                if os.environ.get("CI") and sys.platform == "darwin":  # never anyone's own desktop
                    subprocess.run(["screencapture", "-x", str(ROOT / "build/smoke.png")], check=False)
            process.wait(SMOKE_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            print("The app did not quit by itself", flush=True)
        for log in (Path(tmp) / "data").rglob("*.log"):
            print(f"{log.name}:", *log.read_text(encoding="utf-8", errors="replace").splitlines()[-40:], sep="\n  ", flush=True)
        if not report_path.is_file():
            raise SystemExit(f"Start-up check: no report (exit code {process.returncode})")
        report = json.loads(report_path.read_text(encoding="utf-8"))
    print("Start-up check:", json.dumps(report, ensure_ascii=False), flush=True)
    problems = [text for bad, text in (
        ("error" in report, "it reported an error"),
        (not report["packaged"], "it does not know it is packaged"),
        (report["spine"] != list(PINS), "Spine runtimes are missing"),
        (not report.get("model", {}).get("drawn"), "the picture is empty"),
        (not report.get("desktop", {}).get("drawn"), "the picture on the desktop is empty"),
        (not report.get("editor", {}).get("drawn"), "the editor's picture is empty"),
        (report.get("helpers", {}).get("psd_worker") is not True, "the PSD worker does not start"),
        (not report.get("helpers", {}).get("mcp_tools"), "the MCP server does not start"),
        (process.returncode != 0, f"exit code {process.returncode}"),
    ) if bad]
    if problems:
        raise SystemExit("Start-up check: " + "; ".join(problems))


def check_seal(bundle: Path) -> None:
    """A downloaded app whose signature does not match its files is "damaged" to macOS, with no way to open it."""
    done = subprocess.run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(bundle)],
                          capture_output=True, text=True, check=False)
    if done.returncode:
        raise SystemExit("The signature of the app is broken:\n" + "\n".join(done.stderr.splitlines()[-8:]))


def pack(target: str, label: str, version: str, out: Path) -> Path:
    DIST.mkdir(exist_ok=True)
    result = DIST / f"{NAME}-{label}-{arch()}-v{version}.zip"
    result.unlink(missing_ok=True)
    if target == "macos":  # keeps the symbolic links and signatures of a bundle
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(out / f"{NAME}.app"), str(result)],
                       check=True)
    else:
        shutil.make_archive(str(result.with_suffix("")), "zip", out)
    return result


def unregister() -> None:
    for bundle in {*OUTPUT.rglob("*.app"), *STAGE.rglob("*.app")}:
        subprocess.run([LSREGISTER, "-u", str(bundle)], check=False, capture_output=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-smoke", action="store_true")
    parser.add_argument("--no-zip", action="store_true")
    args = parser.parse_args()
    started = time.monotonic()
    target, label = PLATFORMS[sys.platform]
    version = app_version()
    stage(version)
    out = flet_build(target, version)
    try:
        audit(target, out)
        if not args.no_smoke:
            smoke(executable(target, out))
        if target == "macos":  # after the check, which must not have changed the bundle either
            check_seal(out / f"{NAME}.app")
        if not args.no_zip:
            result = pack(target, label, version, out)
            print(f"{result.relative_to(ROOT)}: {result.stat().st_size / 1e6:.0f} MB")
    finally:
        if target == "macos":
            unregister()
    print(f"Done in {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main()
