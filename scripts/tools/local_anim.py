"""Run Fuwamado with a sibling FletAnim checkout, including renderer subprocesses."""
from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TASKS = {"start": "main.py", "test": "scripts/tools/run_tests.py", "live2d-test": "scripts/tools/check_live2d.py",
         "spine-test": "scripts/tools/check_spine.py", "workbench-test": "scripts/tools/check_workbench.py",
         "library-test": "scripts/tools/check_library.py",
         "native": None, "live2d-native": None}


def _runtime(source):
    """Keep optional checkout builds separate from the pinned application's ABI cache."""
    bridge = source / "flet_anim" / "spine"
    fingerprint = hashlib.sha256()
    for filename in ("native/bridge.cpp", "native/CMakeLists.txt", "runtime.py"):
        fingerprint.update((bridge / filename).read_bytes())
    return ROOT / ".native" / "paired" / fingerprint.hexdigest()[:16]


def _cubism(source):
    """Fingerprint every input under our control, without including any proprietary SDK files."""
    bridge = source / "flet_anim" / "live2d"
    fingerprint = hashlib.sha256()
    for path in (bridge / "build.py", bridge / "runtime.py", *sorted((bridge / "native").rglob("*"))):
        if path.is_file():
            fingerprint.update(path.relative_to(bridge).as_posix().encode())
            fingerprint.update(path.read_bytes())
    return ROOT / ".native" / "paired" / ("cubism-" + fingerprint.hexdigest()[:16])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=ROOT.parent / "FletAnim")
    parser.add_argument("task", choices=TASKS)
    parser.add_argument("args", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    source = options.repo.expanduser().resolve() / "src"
    if not (source / "flet_anim" / "__init__.py").is_file():
        parser.error(f"No FletAnim checkout at {source.parent}")
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(source), env.get("PYTHONPATH"))))
    print(f"Local flet_anim: {source / 'flet_anim'}", flush=True)
    runtime = _runtime(source)
    cubism = _cubism(source)
    sys.path.insert(0, str(source))
    if options.task == "native":
        env["FLET_SPINE_HOME"] = str(runtime)
        command = ["-m", "flet_anim.spine.build", "all", "--cache", str(ROOT / ".native" / "cache")]
    elif options.task == "live2d-native":
        from flet_anim.live2d.runtime import runtime_home
        env["FLET_ANIM_LIVE2D_HOME"] = str(cubism)
        command = ["-m", "flet_anim.live2d.build", "--cache", str(runtime_home() / "cache")]
    else:
        if cubism.is_dir() and not env.get("FLET_ANIM_LIVE2D_HOME"):
            from flet_anim.live2d.runtime import ABI as LIVE_ABI
            from flet_anim.live2d.runtime import CORE
            from flet_anim.live2d.runtime import LIBRARY as LIVE_LIB
            if (cubism / f"abi{LIVE_ABI}" / LIVE_LIB).is_file() and (cubism / CORE).is_file():
                env["FLET_ANIM_LIVE2D_HOME"] = str(cubism)
                print(f"Local Live2D: {cubism}", flush=True)
        if runtime.is_dir() and not env.get("FLET_SPINE_HOME"):
            from flet_anim.spine.runtime import ABI, LIBRARY, PINS
            if all((runtime / f"abi{ABI}" / family / LIBRARY).is_file() for family in PINS):
                env["FLET_SPINE_HOME"] = str(runtime)
                print(f"Local Spine: {runtime}", flush=True)
        command = [TASKS[options.task]]
    return subprocess.run([sys.executable, *command, *options.args], cwd=ROOT, env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
