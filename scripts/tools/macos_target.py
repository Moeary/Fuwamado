"""The second Mac architecture. Only binaries from the locked wheel enter the build."""
from __future__ import annotations

import io
import os
import subprocess
import zipfile
from pathlib import Path

from anim_package import CUBISM, SPINE, locked_wheel
from flet_anim.spine import runtime as spine
from flet_anim.spine.platforms import check_library

ROOT = Path(__file__).resolve().parents[2]


def wheel(cpu: str) -> bytes:
    if cpu not in ("arm64", "x86_64"):
        raise ValueError(f"Unknown Mac architecture: {cpu}")
    return locked_wheel(ROOT, f"macosx_26_0_{cpu}")


def prepare(stage: Path, cpu: str, *, slim: bool) -> Path:
    """Stage only the target runtimes and return a separately built converter."""
    with zipfile.ZipFile(io.BytesIO(wheel(cpu))) as archive:
        def copy(source, destination, names):
            for name in names:
                target = stage / "native" / destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(f"flet_anim/_runtimes/{source}/{name}"))
                if target.suffix == ".dylib":
                    check_library(target, system="darwin", machine=cpu)

        for family in spine.PINS:
            folder = f"spine/abi{spine.ABI}/{family}"
            copy(folder, folder, SPINE)
        if not slim:
            copy(f"cubism-darwin-{cpu}", "cubism", CUBISM)

    work = ROOT / "build" / f"converter-{cpu}"
    subprocess.run(["cmake", "-S", ROOT / "third_party/spine_converter", "-B", work, "-DCMAKE_BUILD_TYPE=Release",
                    f"-DCMAKE_OSX_ARCHITECTURES={cpu}", "-DCMAKE_OSX_DEPLOYMENT_TARGET=14.0"], check=True)
    subprocess.run(["cmake", "--build", work, "--config", "Release", "--target", "lpk_spine_converter",
                    "--parallel", str(os.cpu_count() or 2)], check=True)
    library = next(work.rglob("lpk_spine_converter.dylib"))
    check_library(library, system="darwin", machine=cpu)
    return library
