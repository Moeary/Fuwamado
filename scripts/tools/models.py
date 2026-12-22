"""Collect public sample models for tests and trying out, in .models (never committed or packaged).

    pixi run models          # both
    pixi run models spine    # or live2d: only these

Spine: the official examples of every runtime version, taken from the source
archives `pixi run native` keeps in .native/cache; see each folder's license.txt.
Live2D: the sample models of https://github.com/Live2D/CubismWebSamples, which are
under the Free Material License: https://www.live2d.com/eula/live2d-free-material-license-agreement_en.html
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from flet_anim.spine.runtime import PINS, runtime_home

MODELS = Path(__file__).resolve().parents[2] / ".models"
SPINE = ("spineboy", "mix-and-match", "raptor")
LIVE2D = ("Haru", "Hiyori", "Mao", "Wanko")
LIVE2D_REPOSITORY = "https://github.com/Live2D/CubismWebSamples.git"
ATTEMPTS = 3


def spine() -> None:
    for family, (commit, *_rest) in PINS.items():
        archive = runtime_home() / "cache" / f"{commit}.zip"
        if not archive.is_file():
            print(f"Spine {family}: no source archive, run `pixi run native {family} --force`")
            continue
        with zipfile.ZipFile(archive) as source:
            for name in source.namelist():
                parts = PurePosixPath(name).parts
                if len(parts) < 4 or parts[1] != "examples" or parts[2] not in SPINE or name.endswith("/"):
                    continue
                if parts[3] != "export" and parts[-1] != "license.txt":
                    continue
                target = MODELS / "spine" / family / parts[2] / parts[-1]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read(name))
        print(f"Spine {family}: {', '.join(SPINE)}")


def live2d() -> None:
    missing = [name for name in LIVE2D if not (MODELS / "live2d" / name).is_dir()]
    if not missing:
        return print("Live2D: already there")
    for attempt in range(1, ATTEMPTS + 1):
        with tempfile.TemporaryDirectory() as tmp:
            folders = [f"Samples/Resources/{name}" for name in missing]
            commands = (["clone", "--depth", "1", "--filter=blob:none", "--sparse", LIVE2D_REPOSITORY, tmp],
                        ["-C", tmp, "sparse-checkout", "set", *folders])
            if all(subprocess.run(["git", *command], check=False).returncode == 0 for command in commands):
                for name, folder in zip(missing, folders, strict=True):
                    shutil.copytree(Path(tmp) / folder, MODELS / "live2d" / name)
                shutil.copy2(Path(tmp) / "LICENSE.md", MODELS / "live2d")
                return print(f"Live2D: {', '.join(missing)}")
        print(f"The download broke off (attempt {attempt})")
    raise SystemExit("Could not fetch the Live2D samples")


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    wanted = sys.argv[1:] or ["spine", "live2d"]
    if unknown := {*wanted} - {"spine", "live2d"}:
        raise SystemExit(f"Unknown models: {', '.join(sorted(unknown))}")
    if "spine" in wanted:
        spine()
    if "live2d" in wanted:
        live2d()
