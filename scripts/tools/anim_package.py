"""Assets shared by the Flet and Pyodide builds. Never copy a developer's models."""
from __future__ import annotations

import base64
import hashlib
import re
import shutil
import sys
import urllib.request
from importlib import metadata
from pathlib import Path

import flet_anim as anim
from flet_anim.live2d import runtime as cubism
from flet_anim.spine import runtime as spine
from flet_anim.spine.platforms import check_library

ANIM_VERSION = "0.9.0"
# Flet's packager resolves for its own target Python, not always for the builder's
# platform tags. Install one verified Python layer and stage the native files once.
PORTABLE = (
    "https://files.pythonhosted.org/packages/15/6d/8e3218f255fc27c2083696fc71d77a109896051486d42c392ec489023f31/"
    f"flet_anim-{ANIM_VERSION}-py3-none-any.whl#sha256=0d249d813749bb7cd0314a58229cc2edba26abcf3d5580f4f451dcebad314ba0"
)
CUBISM = (cubism.CORE, f"abi{cubism.ABI}/{cubism.LIBRARY}", "LICENSE.cubism-core.md", "LICENSE.cubism-framework.md", "source.txt")
SPINE = (spine.LIBRARY, "LICENSE.spine-runtimes", "source.txt")
TOOLCHAIN = ("LICENSE.libcxx", "LICENSE.libcxxabi", "LICENSE.libunwind", "LICENSE.zig")
WIN_CUBISM = (cubism.core_filename("win32"), f"abi{cubism.ABI}/flet_cubism.dll", *CUBISM[2:])
WIN_SPINE = ("flet_spine.dll", *SPINE[1:])
WIN_NOTICES = (*TOOLCHAIN, "LICENSE.mingw-w64")


def locked_wheel(root: Path, tag: str) -> bytes:
    """Load the platform runtime without installing foreign code on the build host."""
    if tag not in ("macosx_26_0_arm64", "macosx_26_0_x86_64", "win_amd64"):
        raise ValueError(f"Unsupported cross-build target: {tag}")
    name = f"flet_anim-{ANIM_VERSION}-py3-none-{tag}.whl"
    lock = (root / "pixi.lock").read_text(encoding="utf-8")
    record = re.search(rf"^- pypi: (https://files\.pythonhosted\.org/packages/[\da-f/]+/{re.escape(name)})\n"
                       rf"  name: flet-anim\n  version: {re.escape(ANIM_VERSION)}\n  sha256: ([\da-f]{{64}})$", lock, re.M)
    if not record:
        raise SystemExit(f"Missing lock entry for {name}")
    url, digest = record.groups()
    cached = root / ".native/cache" / name
    if cached.is_file():
        data = cached.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise SystemExit(f"Wrong checksum for {name}. Check {cached} and pixi.lock.")
    if not cached.exists():
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(data)
    return data


def toolchain_notices() -> tuple[str, ...]:
    if not spine.uses_bundled() or sys.platform == "darwin":
        return ()
    return WIN_NOTICES if sys.platform == "win32" else TOOLCHAIN


def stage_example(stage: Path) -> None:
    """Only the original Lumi sample. fetch_examples verifies its three pinned hashes."""
    if anim.__version__ != ANIM_VERSION:
        raise SystemExit(f"Expected flet-anim {ANIM_VERSION}, got {anim.__version__}")
    bundled = Path(anim.__file__).resolve().parent / "_samples"
    source = bundled if bundled.is_dir() else anim.examples_dir()
    try:
        anim.fetch_examples("spine", source=source, destination=stage / "native/examples")
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Lumi is missing or modified. Run pixi run samples. {exc}") from exc


def stage_runtimes(stage: Path, *, slim: bool) -> None:
    """Copy only the binaries, source receipts and notices for the active platform."""
    if not slim and not (cubism.uses_bundled() and spine.uses_bundled()):
        raise SystemExit("The standard build requires the flet-anim desktop wheel. Unset runtime overrides or use --slim.")
    dist = metadata.distribution("flet-anim")
    if dist.version != ANIM_VERSION:
        raise SystemExit(f"Unexpected flet-anim version {dist.version}")
    # Local bridges built for older macOS can supply Spine to the slim build.
    recorded = {p.locate().resolve(): p.hash for p in dist.files or () if "_runtimes" in p.parts}

    def copy(source: Path, target: Path, names: tuple[str, ...], *, from_wheel: bool) -> None:
        for name in names:
            path = source / name
            if not path.is_file() or path.is_symlink():
                raise SystemExit(f"Missing runtime file: {path}")
            if from_wheel:
                checksum = recorded.get(path.resolve())
                digest = base64.urlsafe_b64encode(hashlib.sha256(path.read_bytes()).digest()).decode().rstrip("=")
                if not checksum or checksum.mode != "sha256" or checksum.value != digest:
                    raise SystemExit(f"Runtime file does not match the installed wheel: {path}")
            if path.suffix in (".so", ".dylib", ".dll"):
                check_library(path)
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target / name)

    for family in spine.PINS:
        copy(spine.runtime_dir(family), stage / f"native/spine/abi{spine.ABI}" / family, SPINE, from_wheel=spine.uses_bundled())
    if notices := toolchain_notices():
        copy(Path(anim.__file__).resolve().parent / "_runtimes/licenses", stage / "native/licenses", notices, from_wheel=True)
    if not slim:
        copy(cubism.runtime_dir(), stage / "native/cubism", CUBISM, from_wheel=True)
