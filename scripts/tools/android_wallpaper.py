"""Reuse a local flet-anim 0.9.0 Android build for the optional wallpaper edition.

Only the two supported native payloads, the notices, and Lumi come from the
APK. Compile the matching Java sources alongside Fuwamado, never import a
second manifest, DEX, signing key, user model or an SDK directory.
"""
from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

VERSION = "0.9.0"
PACKAGE = "dev.fletanim.wallpaper"
SOURCES = "ffca66075ad6ae1d2b4c826b584c1770fa3048323de62da580c05081a4144193"
MACHINES = {"arm64-v8a": 183, "x86_64": 62}
LIBS = {"libLive2DCubismCore.so", "libfletwall.so", *(f"libfletspine{v}.so" for v in ("38", "40", "41", "42", "43"))}
ASSETS = {"assets/NOTICE", "assets/NOTICE.toolchain", "assets/licenses.txt", "assets/lumi.zip"}
NATIVE = {f"lib/{abi}/{name}" for abi in MACHINES for name in LIBS}
NS = "http://schemas.android.com/apk/res/android"


def manifest(source: Path, output: Path) -> None:
    ET.register_namespace("android", NS)
    tree = ET.parse(source)
    root = tree.getroot()
    app = root.find("application")
    assert app is not None

    def attrs(**options):
        return {f"{{{NS}}}{name}": value for name, value in options.items()}

    root.insert(0, ET.Element("uses-feature", attrs(name="android.software.live_wallpaper", required="false")))
    app.set(f"{{{NS}}}extractNativeLibs", "true")
    ET.SubElement(app, "activity", attrs(name=PACKAGE + ".PreviewActivity", theme="@style/AppTheme",
                                        exported="false", process=":preview"))
    service = ET.SubElement(app, "service", attrs(name=PACKAGE + ".LiveWallpaper", process=":wallpaper",
                                                 exported="true", label="Fuwamado", permission="android.permission.BIND_WALLPAPER"))
    ET.SubElement(ET.SubElement(service, "intent-filter"), "action", attrs(name="android.service.wallpaper.WallpaperService"))
    ET.SubElement(service, "meta-data", attrs(name="android.service.wallpaper", resource="@xml/wallpaper"))
    tree.write(output, encoding="utf-8", xml_declaration=True)


def payload(archive: zipfile.ZipFile) -> dict[str, bytes]:
    names = archive.namelist()
    if len(set(names)) != len(names) or {n for n in names if n.startswith(("lib/", "assets/"))} != NATIVE | ASSETS:
        raise SystemExit("Expected a universal FletAnim wallpaper APK with exactly two ABIs and all notices.")
    if any(not 0 < archive.getinfo(n).file_size <= 16 * 1024**2 for n in NATIVE | ASSETS):
        raise SystemExit("Unexpected FletAnim payload size.")
    files = {name: archive.read(name) for name in sorted(NATIVE | ASSETS)}
    if not files["assets/licenses.txt"].startswith(f"FletAnim {VERSION}\n".encode()):
        raise SystemExit("Unrecognized FletAnim notices.")
    for name in NATIVE:
        library = files[name]
        machine = MACHINES[name.split("/")[1]]
        if library[:6] != b"\x7fELF\x02\x01" or int.from_bytes(library[18:20], "little") != machine:
            raise SystemExit(f"Incorrect architecture for {name}")
    with zipfile.ZipFile(io.BytesIO(files["assets/lumi.zip"])) as lumi:
        if sorted(lumi.namelist()) != ["lumi.atlas", "lumi.json", "lumi.png"] or lumi.testzip():
            raise SystemExit("The native player needs the original Lumi sample.")
    return files


def prepare(root: Path, work: Path, apksigner: Path) -> dict[str, bytes]:
    apk = root / "dist" / f"FletAnim-Wallpaper-{VERSION}-universal-debug.apk"
    checksum = apk.with_suffix(".apk.sha256")
    if not apk.is_file() or not checksum.is_file():
        raise SystemExit(f"Run the flet-anim {VERSION} android-wallpaper build first. Missing {apk} or its checksum.")
    with apk.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    if checksum.read_text(encoding="ascii").split() != [digest, apk.name]:
        raise SystemExit("The local wallpaper APK does not match its checksum.")
    subprocess.run([apksigner, "verify", apk], check=True)
    with zipfile.ZipFile(apk) as archive:
        files = payload(archive)
    source = root / "android/wallpaper"
    paths = [*(source / "src").rglob("*.java"), *(source / "res").rglob("*.xml")]
    digest = hashlib.sha256()
    for path in sorted(paths):
        data = path.read_bytes().replace(b"\r\n", b"\n")
        relative = path.relative_to(source)
        digest.update(relative.as_posix().encode() + b"\0" + data + b"\0")
        dest = work / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    if digest.hexdigest() != SOURCES:
        raise SystemExit(f"Use the matching flet-anim v{VERSION} Android sources.")

    # Expose only the two hooks needed by PreviewActivity in our staging
    # copy. The pinned upstream player still handles validation and rollback.
    activity = work / "src/dev/fletanim/wallpaper/MainActivity.java"
    java = activity.read_text(encoding="utf-8")
    java = java.replace("public final class MainActivity", "public class MainActivity")
    for method in ("select", "ready"):
        java = java.replace(f"private void {method}(", f"protected void {method}(")
    activity.write_text(java, encoding="utf-8")
    overlay = Path(__file__).resolve().parents[2] / "android/wallpaper"
    shutil.copyfile(overlay / "PreviewActivity.java", activity.with_name("PreviewActivity.java"))
    (work / "res/values-ja").mkdir()
    shutil.copyfile(overlay / "strings-ja.xml", work / "res/values-ja/strings.xml")
    return files
