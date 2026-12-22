"""Compile the Spine runtimes flet-anim needs into .native, several versions at a time.

    pixi run native              # the versions still missing
    pixi run native 4.2 3.8      # only these
    pixi run native --force      # compile again

The first run downloads hash-checked source from GitHub.  Every version is
built from its own source in its own folder, so they run side by side and
share the CPU cores between them.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from flet_anim.spine.platforms import deployment_target
from flet_anim.spine.runtime import LIBRARY, PINS, runtime_dir, runtime_home

ROOT = Path(__file__).resolve().parents[2]
CONVERTER = ROOT / ".native" / "converter" / f"lpk_spine_converter{LIBRARY[LIBRARY.rindex('.'):]}"
DOWNLOAD_ATTEMPTS = 3  # a source archive is some 100 MB; connections drop


def build(family: str, jobs: int) -> tuple[str, int, float, str]:
    started = time.monotonic()
    archive = runtime_home() / "cache" / f"{PINS[family][0]}.zip"
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        code, log = compile_runtime(family, jobs)
        if code == 0 or archive.is_file() or attempt == DOWNLOAD_ATTEMPTS:
            break  # with the archive there it was the compiler, which would fail again
        print(f"Spine {family}: the download broke off, trying again", flush=True)
        time.sleep(3 * attempt)
    return family, code, time.monotonic() - started, log


def compile_runtime(family: str, jobs: int) -> tuple[int, str]:
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as log:
        code = subprocess.run(
            [sys.executable, "-m", "flet_anim.spine.build", family, "--jobs", str(jobs)],
            stdout=log, stderr=subprocess.STDOUT, check=False,
        ).returncode
        log.seek(0)
        return code, log.read()


def build_converter(jobs: int) -> tuple[str, int, float, str]:
    """The skeleton version converter, from third_party/spine_converter."""
    started, folder, log = time.monotonic(), CONVERTER.parent / "build", ""
    target = []
    if sys.platform == "darwin":  # as old a macOS as the runtimes allow, not only the one this machine runs
        target = [f"-DCMAKE_OSX_DEPLOYMENT_TARGET={deployment_target()}"]
    elif sys.platform == "win32" and not os.environ.get("CMAKE_GENERATOR") and shutil.which("mingw32-make"):
        target = ["-G", "MinGW Makefiles"]  # as flet-anim does for the runtimes
    for command in (["cmake", "-S", str(ROOT / "third_party/spine_converter"), "-B", str(folder),
                     "-DCMAKE_BUILD_TYPE=Release", *target],
                    ["cmake", "--build", str(folder), "--config", "Release", "--target", "lpk_spine_converter",
                     "--parallel", str(jobs)]):
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        log += done.stdout + done.stderr
        if done.returncode:
            return "converter", done.returncode, time.monotonic() - started, log
    built = next(path for path in folder.rglob(CONVERTER.name) if path.is_file())
    shutil.copy2(built, CONVERTER)
    return "converter", 0, time.monotonic() - started, log


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("families", nargs="*", metavar="version", help=", ".join(PINS))
    parser.add_argument("--force", action="store_true", help="compile versions that are already there")
    args = parser.parse_args()
    if unknown := set(args.families) - {*PINS, "converter"}:
        parser.error(f"unknown Spine version: {', '.join(sorted(unknown))}")
    wanted = args.families or [*PINS, "converter"]
    todo = [f for f in wanted if args.force or not
            (CONVERTER if f == "converter" else runtime_dir(f) / LIBRARY).is_file()]
    if not todo:
        print("Every requested Spine runtime is already built")
        return 0
    cores = os.cpu_count() or 2
    workers = min(len(todo), max(1, cores // 2))
    failed = 0
    with ThreadPoolExecutor(workers) as pool:
        for family, code, seconds, log in pool.map(
                lambda f: (build_converter if f == "converter" else partial(build, f))(max(1, cores // workers)), todo):
            print(f"{family}: {'built' if code == 0 else 'FAILED'} in {seconds:.0f} s", flush=True)
            if code:
                failed += 1
                print("\n".join(log.splitlines()[-25:]), file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
