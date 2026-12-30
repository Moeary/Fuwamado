"""Build Fuwamado with ``flet build`` from a clean staging copy.

    pixi run build               # this machine's desktop platform
    pixi run build --slim        # omit Cubism and the phone service
    pixi run build --no-smoke    # skip launching the result
    pixi run build --no-zip      # omit the portable ZIP
    pixi run build --deb         # Linux: also make an Ubuntu package
    pixi run build --macos-arch x86_64 --no-smoke  # Intel build on Apple Silicon

Steps:

1. Stage only what the app needs in build/flet-src: main.py, app/, the five
   Spine runtimes (native/spine) and the Spine converter with its license
   (native/converter), Lumi and, by default, the Cubism runtime and notices.
2. Write pyproject.toml there from ``PYPROJECT`` with app/version.py's version.
3. Run ``flet build`` there for one CPU, matching the staged runtime files.
4. macOS: check the CPU of the executables, and that every library loads on
   the target OS. All: check the runtime inventory in the finished package.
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
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import web_fonts
from anim_package import (
    CUBISM,
    PORTABLE,
    SPINE,
    WIN_CUBISM,
    WIN_NOTICES,
    WIN_SPINE,
    stage_example,
    stage_runtimes,
    toolchain_notices,
)
from flet_anim.spine.platforms import macos_minimum
from flet_anim.spine.runtime import ABI, PINS
from native import CONVERTER

ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / "build" / "flet-src"
OUTPUT = ROOT / "build" / "flet-out"
DIST = ROOT / "dist"
ICON = ROOT / "app" / "icon.png"
NAME = "Fuwamado"
PLATFORMS = {"darwin": ("macos", "macOS"), "win32": ("windows", "Windows"), "linux": ("linux", "Linux")}
LIVE2D_FILE = re.compile(r"Live2DCubismCore|flet_cubism\.(dylib|dll|so)|_live2d\.so", re.IGNORECASE)
PRIVATE_FILE = re.compile(r"/(?:\.models|\.native)/|/\.env$|\.(?:jks|keystore|p12|pfx|moc3?|model3\.json|motion3\.json|skel(?:\.bytes)?)$", re.IGNORECASE)
LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
# Minimum load commands in the embedded libraries, independent of pip's wheel selection.
MACOS_STANDARD = (15, 7)  # Cubism Core
MACOS_SLIM = (14, 0)  # Spine, converter and scientific libraries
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
  "flet[desktop]==1.1.4",{phone}
  "flet-anim[spine,live2d,lottie,wallpaper] @ {portable}",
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

[tool.flet.cleanup]
package_files = ["**/flet_web/web/pyodide", "**/flet_web/web/**.symbols", "**/flet_web/web/**.map"]
"""
PHONE_PLIST = """
[tool.flet.macos.info]
NSLocalNetworkUsageDescription = "Connect your phone to Fuwamado on this local network to preview and edit models."
"""


def app_version() -> str:
    return re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "app/version.py").read_text(encoding="utf-8")).group(1)


def arch(machine: str | None = None) -> str:
    machine = machine or platform.machine().lower()
    return "arm64" if machine in ("arm64", "aarch64") else "amd64"


def stage(version: str, *, slim: bool = False, cross: str | None = None) -> None:
    if not cross and not CONVERTER.is_file():
        raise SystemExit("The Spine converter is missing. Run: pixi run native converter")
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    if cross:
        import macos_target

        library = macos_target.prepare(STAGE, cross, slim=slim)
    else:
        stage_runtimes(STAGE, slim=slim)
        library = CONVERTER
    stage_app(STAGE, library, version, slim=slim)


def stage_app(dest: Path, library: Path, version: str, *, slim: bool) -> None:
    """Add common files to a new staging folder that already has its native runtimes."""
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    shutil.copy2(ROOT / "main.py", dest)
    shutil.copytree(ROOT / "app", dest / "app", ignore=skip)
    stage_example(dest)
    if not slim:
        fonts = web_fonts.ensure()
        for name in web_fonts.names():
            target = dest / "native/webfonts" / name
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(fonts / name, target)
    converter = dest / "native/converter"
    converter.mkdir()
    shutil.copy2(library, converter)
    for notice in ("LICENSE", "THIRD_PARTY_NOTICES.md"):  # must accompany the library
        shutil.copy2(ROOT / "third_party/spine_converter" / notice, converter)
    shutil.copy2(ROOT / "docs/THIRD_PARTY_NOTICES.md", dest)
    (dest / "assets").mkdir()
    shutil.copy2(ICON, dest / "assets" / "icon.png")
    phone = '' if slim else '\n  "flet-web==1.1.4",\n  "segno>=1.6.6,<2",'
    manifest = PYPROJECT.format(version=version, portable=PORTABLE, phone=phone)
    (dest / "pyproject.toml").write_text(manifest if slim else manifest + PHONE_PLIST, encoding="utf-8")


def macos_version(slim: bool) -> str:
    return ".".join(map(str, MACOS_SLIM if slim else MACOS_STANDARD))


def flet_build(target: str, version: str, *, slim: bool = False, cross: str | None = None) -> Path:
    out = OUTPUT / (target + (f"-{cross}" if cross else "") + ("-slim" if slim else ""))
    command = [sys.executable, "-c", "from flet.cli import main; main()", "build", target, "--yes",
               "--no-rich-output", "--skip-flutter-doctor", "--build-version", re.sub(r"[^0-9.].*$", "", version),
               "--output", str(out)]
    env = {k: v for k, v in os.environ.items() if k != "PIXI_PROJECT_ROOT"}
    # In particular, newer cryptography releases may lack Intel Mac wheels.
    env.setdefault("PIP_ONLY_BINARY", "cryptography,opencv-python-headless")
    if target == "macos":
        cpu = cross or platform.machine().lower()
        # The generated app otherwise advertises macOS 12. Set the target before Xcode
        # signs the app, keeping the runner and the bundle's Info.plist in agreement.
        config = STAGE.parent / "fuwamado-macos.xcconfig"
        config.write_text(f"MACOSX_DEPLOYMENT_TARGET = {macos_version(slim)}\n", encoding="utf-8")
        env.setdefault("XCODE_XCCONFIG_FILE", str(config))
        if cpu == "x86_64":
            env["FLUTTER_MACOS_ARM64_ONLY"] = "false"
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


def audit_files(names: list[str], *, slim: bool, windows: bool = False) -> None:
    """Flet stores app files in an archive on some targets and unpacks them on others."""
    converter = "lpk_spine_converter.dll" if windows else CONVERTER.name
    spine_files, cubism_files = (WIN_SPINE, WIN_CUBISM) if windows else (SPINE, CUBISM)
    notices = WIN_NOTICES if windows else toolchain_notices()
    required = {f"native/spine/abi{ABI}/{family}/{name}" for family in PINS for name in spine_files}
    required.update(f"native/examples/lumi/lumi.{ext}" for ext in ("json", "atlas", "png"))
    required.update("native/converter/" + name for name in (converter, "LICENSE", "THIRD_PARTY_NOTICES.md"))
    required.update("native/licenses/" + name for name in notices)
    if not slim:
        required.update("native/webfonts/" + name for name in web_fonts.names())
    cubism = set() if slim else {"native/cubism/" + name for name in cubism_files}
    required.update(cubism)
    seen = set()
    for name in names:
        full = "/" + name.replace("\\", "/")
        if PRIVATE_FILE.search(full):
            raise SystemExit(f"Developer asset or key in build: {name}")
        local = "native/" + full.rsplit("/native/", 1)[-1] if "/native/" in full else ""
        if "/flet_anim/_runtimes/" in full or "/flet_anim/_samples/" in full:
            raise SystemExit(f"Unexpected platform wheel in build: {name}")
        if "/flet_web/web/pyodide/" in full or (slim and ("/flet_web/web/" in full or local.startswith("native/webfonts/"))):
            raise SystemExit(f"Unexpected web asset in build: {name}")
        if full.endswith("/flet_web/web/index.html"):
            seen.add("flet_web/web/index.html")
        if (LIVE2D_FILE.search(full) or local.startswith("native/cubism/")) and local not in cubism:
            raise SystemExit(f"Unexpected Cubism file in build: {name}")
        if local in required:
            if local in seen:
                raise SystemExit(f"Duplicate runtime file: {local}")
            seen.add(local)
    if not slim:
        required.add("flet_web/web/index.html")
    if missing := required - seen:
        raise SystemExit(f"Missing files in build: {sorted(missing)[:5]}")


def audit(target: str, out: Path, *, slim: bool = False, cross: str | None = None) -> None:
    names = []
    for path in out.rglob("*"):
        if not path.is_file():
            continue
        names.append(path.relative_to(out).as_posix())
        if path.suffix == ".zip":
            with zipfile.ZipFile(path) as archive:
                names.extend(i.filename for i in archive.infolist() if not i.is_dir())
    audit_files(names, slim=slim, windows=target == "windows")
    if target != "macos":
        return
    cpu, contents = cross or platform.machine().lower(), executable(target, out).parents[1]
    for binary in (executable(target, out), contents / "Frameworks/App.framework/App"):
        found = subprocess.check_output(["lipo", "-archs", str(binary)], text=True).split()
        if found != [cpu]:
            raise SystemExit(f"{binary} is built for {', '.join(found)}, not {cpu}")
    minimum = MACOS_SLIM if slim else MACOS_STANDARD
    with (contents / "Info.plist").open("rb") as stream:
        declared = plistlib.load(stream).get("LSMinimumSystemVersion")
    if declared != macos_version(slim):
        raise SystemExit(f"Expected macOS {macos_version(slim)} in Info.plist, found {declared}. Check XCODE_XCCONFIG_FILE.")
    libraries = [path for path in contents.rglob("*") if path.suffix in (".dylib", ".so") and path.is_file()]
    libraries.append(executable(target, out))
    libraries.extend(folder / folder.stem for folder in (contents / "Frameworks").glob("*.framework"))
    if found := [f"{path.name} ({'.'.join(map(str, needs))})" for path in libraries if (needs := macos_minimum(path, cpu)[:2]) > minimum]:
        raise SystemExit(f"These libraries need a newer macOS than {'.'.join(map(str, minimum))}: {found[:5]}")


def smoke(program: Path, *, slim: bool = False, live2d_model: Path | None = None, wallpaper: bool = False,
          resident: bool = False) -> None:
    borrowed = None
    if library := os.environ.get("SOFTWARE_OPENGL"):  # CI's Windows machines have no OpenGL driver
        borrowed = Path(shutil.copy2(library, program.parent))
    try:
        launch(program, slim=slim, live2d_model=live2d_model, wallpaper=wallpaper, resident=resident)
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


def launch(program: Path, *, slim: bool, live2d_model: Path | None, wallpaper: bool, resident: bool = False) -> None:
    with tempfile.TemporaryDirectory(prefix="fuwamado-smoke-", ignore_cleanup_errors=True) as tmp:
        report_path = Path(tmp) / "report.json"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "FLET_", "PIXI_", "CONDA_", "FUWAMADO_"))}
        env.update(FUWAMADO_SMOKE_REPORT=str(report_path), FUWAMADO_DATA_DIR=str(Path(tmp) / "data"),
                   FLET_ANIM_CONFIG_DIR=str(Path(tmp) / "config"))
        if live2d_model is not None:
            env["FUWAMADO_SMOKE_LIVE2D"] = str(live2d_model.resolve())
        if wallpaper:
            env["FUWAMADO_SMOKE_WALLPAPER"] = "1"
        if resident:
            env["FUWAMADO_SMOKE_RESIDENT"] = "1"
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
    if error := report.get("error"):
        # A failed step stops the remaining checks. Missing results aren't failures.
        raise SystemExit(f"Start-up check: {error.strip().splitlines()[-1]}")
    problems = [text for bad, text in (
        (not report["packaged"], "it does not know it is packaged"),
        (report["spine"] != list(PINS), "Spine runtimes are missing"),
        (report.get("cubism") != ("absent" if slim else "initialized"), "unexpected Cubism runtime status"),
        (report.get("phone") != (not slim), "unexpected phone service status"),
        (live2d_model is not None and not report.get("live2d_model", {}).get("drawn"), "Live2D did not draw"),
        (not report.get("model", {}).get("drawn"), "the picture is empty"),
        (not report.get("desktop", {}).get("drawn"), "the picture on the desktop is empty"),
        (wallpaper and not report.get("desktop", {}).get("frames"), "the wallpaper did not play"),
        (resident and not report.get("desktop", {}).get("resident", {}).get("frames"), "background playback failed"),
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


def pack(target: str, label: str, version: str, out: Path, *, slim: bool = False, cross: str | None = None) -> Path:
    DIST.mkdir(exist_ok=True)
    result = DIST / f"{NAME}-{label}-{arch(cross)}-v{version}{'-slim' if slim else ''}.zip"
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
    parser.add_argument("--deb", action="store_true", help="also make an Ubuntu 24.04 package on Linux")
    parser.add_argument("--macos-arch", choices=("arm64", "x86_64"), help="on a Mac, build for this CPU")
    parser.add_argument("--slim", action="store_true", help="omit Cubism and the phone service")
    parser.add_argument("--smoke-live2d", type=Path, help="also play a local Live2D model during validation only")
    parser.add_argument("--smoke-wallpaper", action="store_true", help="verify real desktop layer switches in a logged-in session")
    parser.add_argument("--smoke-resident", action="store_true", help="verify background playback with a real system tray")
    args = parser.parse_args()
    if args.deb and (sys.platform != "linux" or not shutil.which("dpkg-deb")):
        parser.error("--deb requires Linux and dpkg-deb")
    if args.macos_arch and sys.platform != "darwin":
        parser.error("--macos-arch requires macOS and Xcode")
    cross = args.macos_arch if args.macos_arch != platform.machine().lower() else None
    if args.smoke_live2d and (args.slim or args.no_smoke or not args.smoke_live2d.is_file()):
        parser.error("--smoke-live2d requires a model file and the standard build with checks enabled")
    if args.smoke_wallpaper and args.no_smoke:
        parser.error("--smoke-wallpaper requires checks enabled")
    if args.smoke_resident and args.no_smoke:
        parser.error("--smoke-resident requires checks enabled")
    started = time.monotonic()
    target, label = PLATFORMS[sys.platform]
    version = app_version()
    stage(version, slim=args.slim, cross=cross)
    out = flet_build(target, version, slim=args.slim, cross=cross)
    try:
        audit(target, out, slim=args.slim, cross=cross)
        if not args.no_smoke:
            smoke(executable(target, out), slim=args.slim, live2d_model=args.smoke_live2d, wallpaper=args.smoke_wallpaper,
                  resident=args.smoke_resident)
        if target == "macos":  # after the check, which must not have changed the bundle either
            check_seal(out / f"{NAME}.app")
        if not args.no_zip:
            result = pack(target, label, version, out, slim=args.slim, cross=cross)
            print(f"{result.relative_to(ROOT)}: {result.stat().st_size / 1e6:.0f} MB")
        if args.deb:
            import linux_deb

            result = linux_deb.pack(out, DIST, arch(), version, slim=args.slim)
            print(f"{result.relative_to(ROOT)}: {result.stat().st_size / 1e6:.0f} MB")
    finally:
        if target == "macos":
            unregister()
    print(f"Done in {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main()
