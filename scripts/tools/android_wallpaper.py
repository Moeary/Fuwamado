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


def _edit(path: Path, changes: dict[str, str]) -> None:
    """Fail closed if an integration point changes in a future upstream build."""
    text = path.read_text(encoding="utf-8")
    for before, after in changes.items():
        if text.count(before) != 1:
            raise SystemExit(f"Expected one {before!r} in {path.name}")
        text = text.replace(before, after)
    path.write_text(text, encoding="utf-8")


def _integrate(work: Path) -> None:
    """Only modify the verified staging copy. Keep model validation and surface ownership upstream."""
    src = work / "src/dev/fletanim/wallpaper"
    _edit(src / "MainActivity.java", {
        "public final class MainActivity": "public class MainActivity",
        "private Playback player;": "protected Playback player;",
        "private void select(": "protected void select(",
        "private void ready(": "protected void ready(",
    })
    overlay = Path(__file__).resolve().parents[2] / "android/wallpaper"
    _edit(src / "ModelArchive.java", {
        "private final ZipFile zip;": "private final ZipFile zip;\n    MotionCatalog motions;",
        "private static String safeName(": "static String safeName(",
        'idleMotion(root, files.optJSONObject("Motions"))':
            'idleMotion(root, motions.live(zip, name, root, files.optJSONObject("Motions")))',
        "skeleton = doc.toString().getBytes(UTF_8);":
            "motions.spine(zip.getEntry(name), doc);\n            skeleton = doc.toString().getBytes(UTF_8);",
    })
    hooks = (overlay / "PlaybackControls.java.inc").read_text(encoding="utf-8")
    _edit(src / "Playback.java", {
        "    int zoom()": hooks + "\n    int zoom()",
        "listener = callback;": "listener = callback;\n        options = PlaybackOptions.load(app);",
        "if (listener == null) loadLayout();": """if (listener == null) {
            loadLayout();
            options = PlaybackOptions.load(app);
        }""",
        "GL.postDelayed(persist, 100);": "GL.postDelayed(persist, 100);\n        if (options.paused) GL.post(this::refreshFrame);",
        "String label;": "String label;\n                MotionCatalog choices = new MotionCatalog(options.motion);",
        "label = archive.load(": "archive.motions = choices;\n                    label = archive.load(",
        "report(label, error);": "motions = choices;\n                report(label, error);",
        # A rejected motion must go straight back to the previous choice, never flash the sample.
        "if (file != null && file == pending) discard();":
            "if (tryingMotion) return;\n                if (file != null && file == pending) discard();",
        "GL.postDelayed(draw, 42);": "if (!options.paused) GL.postDelayed(draw, options.delay(app));",
        "SystemClock.uptimeMillis() + 42;": "SystemClock.uptimeMillis() + options.delay(app);",
        "GL.postAtTime(draw, next);": "if (!options.paused) GL.postAtTime(draw, next);",
        "Native.draw(dt,": "Native.draw(dt * (options.speed / 100f),",
        'Log.i(TAG, "Playing " + width + "x" + height);': (
            'Log.i(TAG, "Playing " + width + "x" + height + " speed=" + options.speed'
            ' + " interval=" + options.delay(app) + " paused=" + options.paused + " motion=" + choices.selected());'
        ),
    })
    anchor = '<Button android:id="@+id/apply"'
    _edit(work / "res/layout/controls.xml", {
        anchor: """<Button android:id="@+id/play_options" android:layout_width="match_parent"
        android:layout_height="52dp" android:text="@string/play_options" style="@style/Action" />
    """ + anchor,
    })
    for name in ("PreviewActivity.java", "PlaybackOptions.java", "MotionCatalog.java"):
        shutil.copyfile(overlay / name, src / name)
    shutil.copytree(overlay / "res", work / "res", dirs_exist_ok=True)
    shutil.copyfile(overlay / "strings-ja.xml", work / "res/values-ja/strings.xml")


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

    _integrate(work)
    return files
