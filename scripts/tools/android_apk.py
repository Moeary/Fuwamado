"""Package the standard browser edition as a self-contained Android app."""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

import android_wallpaper
import wasm

ROOT = wasm.ROOT
SOURCE = ROOT / "android"
DIST = ROOT / "dist"
WEB = DIST / "web"
DEBUG = ROOT / ".native/android/fuwamado-debug.jks"
REQUIRED = {"index.html", "flutter_bootstrap.js", "main.dart.js", "python.js", "python-worker.js", "app.tar.gz",
            "canvaskit/canvaskit.wasm", "canvaskit/canvaskit.js", "pyodide/pyodide.mjs", "pyodide/pyodide.asm.js",
            "pyodide/pyodide.asm.wasm", "pyodide/python_stdlib.zip", "pyodide/pyodide-lock.json",
            "packages/opencv_python.zip", "THIRD_PARTY_NOTICES.md"}
EXCLUDED = (".jks", ".keystore", ".pem", ".apk", ".dylib", ".dll", ".pyd", ".exe", ".moc3")


def android_index(page: str) -> str:
    """Use APK assets only. A service worker could pin a stale app after an update."""
    if '<base href="/">' not in page or 'flet.webRenderer="canvaskit"' not in page:
        raise SystemExit("Build the default CanvasKit site at / first.")
    pattern = r"<script>\s*if \(window\.isSecureContext && 'serviceWorker' in navigator\).*?</script>"
    page, count = re.subn(pattern, '<script src="bridge.js"></script>', page, flags=re.S)
    if count != 1 or "serviceWorker.register" in page:
        raise SystemExit("Recheck service worker registration in the generated site.")
    return page


def android_worker(worker: str) -> str:
    module = "await import(self.pyodideUrl)"
    config = "await loadPyodide({"
    if worker.count(module) != 1 or worker.count(config) != 1:
        raise SystemExit("Check Flet's Python worker before updating the Android app.")
    adapter = "\n".join((SOURCE / name).read_text(encoding="utf-8") for name in ("library.js", "worker.js"))
    worker = worker.replace(module, "await androidPyodide(self.pyodideUrl)")
    worker = worker.replace(config, config + ' indexURL: new URL(".", self.pyodideUrl).href,')
    return adapter + "\n" + worker


def assets(site: Path) -> dict[str, Path]:
    """Reject an incomplete, experimental or unexpected site before signing."""
    if site.is_symlink():
        raise SystemExit("Unexpected symlink to the static site")
    files = {}
    for entry in site.rglob("*"):
        if entry.is_symlink():
            raise SystemExit("Unexpected symlink in the static site")
        if not entry.is_file():
            continue
        name = entry.relative_to(site).as_posix()
        if name in {"flutter_service_worker.js", "send.html"} or wasm.unused_renderer(name):
            continue
        if wasm.LIVE2D_FILE.search(name) or entry.suffix.lower() in (*EXCLUDED, ".so"):
            raise SystemExit(f"Unexpected Android asset: {name}")
        files[name] = entry
    if missing := REQUIRED - files.keys():
        raise SystemExit(f"Incomplete static site: {sorted(missing)}")
    with tarfile.open(files["app.tar.gz"]) as package:
        names = set()
        for item in package:
            path = PurePosixPath(item.name)
            if (not (item.isfile() or item.isdir()) or path.is_absolute() or ".." in path.parts
                    or "\\" in item.name or path.suffix.lower() in EXCLUDED or item.name in names):
                raise SystemExit(f"Unexpected file in the browser app: {item.name}")
            names.add(item.name)
        if not {"pyproject.toml", "native/examples/lumi/lumi.json", "app/wasm/android.pyc"} <= names:
            raise SystemExit("Rebuild the static app with Lumi and Android file support.")
        if any(wasm.LIVE2D_FILE.search(name) or name.lower().startswith("native/live2d/") for name in names):
            raise SystemExit("Use the standard site. The Live2D trial is not packaged for Android.")
        with package.extractfile("pyproject.toml") as file:
            project = tomllib.load(file)["project"]
        if project.get("name") != "fuwamado" or project.get("version") != wasm.app_version():
            raise SystemExit("Rebuild the static site for this version of Fuwamado.")
    files["bridge.js"] = SOURCE / "bridge.js"
    return files


def sign(apksigner: Path, aligned: Path, target: Path) -> None:
    """Use an isolated Android debug identity, never the developer's production key."""
    DEBUG.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, FUWAMADO_DEBUG_PASS="android")
    if not DEBUG.exists():
        subprocess.run(["keytool", "-genkeypair", "-alias", "androiddebugkey", "-keyalg", "RSA", "-keysize", "2048",
                        "-validity", "10000", "-dname", "CN=Fuwamado Debug", "-keystore", DEBUG,
                        "-storepass:env", "FUWAMADO_DEBUG_PASS", "-keypass:env", "FUWAMADO_DEBUG_PASS"], env=env, check=True)
        DEBUG.chmod(0o600)
    subprocess.run([apksigner, "sign", "--ks", DEBUG, "--ks-key-alias", "androiddebugkey",
                    "--ks-pass", "env:FUWAMADO_DEBUG_PASS", "--out", target, aligned], env=env, check=True)
    subprocess.run([apksigner, "verify", "--verbose", target], check=True)


def build(sdk: Path, tools: Path, work: Path, *, unsigned: bool, wallpaper: Path | None = None) -> Path:
    def program(name: str):
        extension = ".bat" if name in ("d8", "apksigner") else ".exe"
        return tools / (name + extension if sys.platform == "win32" else name)

    version = wasm.app_version()
    major, minor, patch = map(int, version.split("."))
    android = sdk / "platforms/android-35/android.jar"
    files = assets(WEB)
    page = android_index(files.pop("index.html").read_text(encoding="utf-8"))
    worker = android_worker(files.pop("python-worker.js").read_text(encoding="utf-8"))
    manifest = SOURCE / "AndroidManifest.xml"
    native: dict[str, bytes] = {}
    resources_args = []
    if wallpaper:
        native = android_wallpaper.prepare(wallpaper, work, program("apksigner"))
        android_wallpaper.manifest(manifest, work / "AndroidManifest.xml")
        manifest = work / "AndroidManifest.xml"
        resources_args = ["--java", work / "src", "--extra-packages", android_wallpaper.PACKAGE]
        worker = "self.FUWAMADO_WALLPAPER = true;\n" + worker
    icons = work / "res/drawable-nodpi"
    icons.mkdir(parents=True)
    shutil.copyfile(ROOT / "app/icon.png", icons / "icon.png")
    classes, dex = work / "classes", work / "dex"
    classes.mkdir()
    dex.mkdir()
    resources, apk = work / "resources.zip", work / "app.apk"
    subprocess.run([program("aapt2"), "compile", "--dir", work / "res", "-o", resources], check=True)
    subprocess.run([program("aapt2"), "link", "-I", android, "-o", apk, "--manifest", manifest, *resources_args,
                    "--min-sdk-version", "28", "--target-sdk-version", "35", "--version-name", version,
                    "--version-code", str(10000 * major + 100 * minor + patch), resources], check=True)
    boot = os.pathsep.join(map(str, (android, tools / "core-lambda-stubs.jar")))
    subprocess.run(["javac", "-encoding", "UTF-8", "-source", "8", "-target", "8", "-bootclasspath", boot,
                    "-d", classes, *sorted((SOURCE / "src").rglob("*.java")), *sorted((work / "src").rglob("*.java"))], check=True)
    subprocess.run([program("d8"), "--min-api", "28", "--lib", android, "--output", dex,
                    *sorted(classes.rglob("*.class"))], check=True)
    with zipfile.ZipFile(apk, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.write(dex / "classes.dex", "classes.dex")
        archive.writestr("assets/site/index.html", page)
        archive.writestr("assets/site/python-worker.js", worker)
        for name, file in sorted(files.items()):
            archive.write(file, "assets/site/" + name)
        for name, data in native.items():
            archive.writestr(name, data)
    aligned = work / "aligned.apk"
    subprocess.run([program("zipalign"), "-P", "16", "4", apk, aligned], check=True)
    if not unsigned:
        sign(program("apksigner"), aligned, work / "signed.apk")
        aligned = work / "signed.apk"
    subprocess.run([program("zipalign"), "-c", "-P", "16", "4", aligned], check=True)
    with zipfile.ZipFile(aligned) as archive:
        if archive.testzip() or not {"AndroidManifest.xml", "classes.dex", "assets/site/bridge.js"} <= set(archive.namelist()):
            raise SystemExit("Android package failed verification.")
        binary = {n for n in archive.namelist() if n.startswith("lib/")}
        if binary != (android_wallpaper.NATIVE if wallpaper else set()) or any(archive.read(k) != v for k, v in native.items()):
            raise SystemExit("Android wallpaper payload changed in packaging.")
    flavor = "-wallpaper" if wallpaper else ""
    result = DIST / f"Fuwamado-Android-v{version}{flavor}-{'unsigned' if unsigned else 'debug'}.apk"
    aligned.replace(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unsigned", action="store_true", help="leave signing to the distributor")
    parser.add_argument("--reuse-site", action="store_true", help="use an already built standard dist/web")
    parser.add_argument("--wallpaper", type=Path, metavar="FLET_ANIM", help="include the native player from a local flet-anim 0.9.0 checkout with its universal APK")
    args = parser.parse_args()
    sdk = Path(os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or "")
    tools = sdk / "build-tools/35.0.0"
    if not tools.is_dir() or not (sdk / "platforms/android-35/android.jar").is_file():
        parser.error("Set ANDROID_HOME to an SDK with Platform 35 and Build Tools 35.0.0.")
    if not args.reuse_site:
        subprocess.run([sys.executable, wasm.__file__, "--no-zip"], cwd=ROOT, check=True)
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST, prefix=".android-") as temp:
        result = build(sdk, tools, Path(temp), unsigned=args.unsigned, wallpaper=args.wallpaper)
    with result.open("rb") as file:
        checksum = hashlib.file_digest(file, "sha256").hexdigest()
    result.with_suffix(".apk.sha256").write_text(f"{checksum}  {result.name}\n", encoding="ascii")
    print(f"{result.relative_to(ROOT)}: {result.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
