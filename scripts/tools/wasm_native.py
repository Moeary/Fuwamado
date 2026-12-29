"""Compile the Spine runtimes and the version converter for the browser, into .native/wasm.

    pixi run native-wasm            # what is missing
    pixi run native-wasm --force    # compile again
    pixi run native-wasm --live2d   # flet-anim's Live2D bridge as well

The optional bridge holds the open Cubism Framework. This experimental
Web build asks for explicit agreement separately and never includes Cubism Core.

They become Pyodide "side modules": WebAssembly libraries ctypes opens like any
other.  The source is the same as for the desktop (flet-anim's bridge with
spine-cpp, and third_party/spine_converter); only the compiler differs.  It has
to be the Emscripten version Pyodide was built with, which pixi.toml pins.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import flet_anim
from flet_anim.live2d import build as live2d_build
from flet_anim.live2d import license as live2d_license
from flet_anim.live2d.runtime import runtime_home as live2d_home
from flet_anim.spine import build as spine_build
from flet_anim.spine.runtime import ABI, PINS, runtime_home

ROOT = Path(__file__).resolve().parents[2]
# The optional bridge commands can change even if the ABI number stays at 2.
# A site must never pick up the .so or .o files of the previous Python package.
WASM = ROOT / ".native" / "wasm" / flet_anim.__version__
SPINE = "flet_spine.so"  # the name flet-anim looks for everywhere but on Windows and macOS
CONVERTER = WASM / "converter" / "lpk_spine_converter.so"
OBJECTS = ROOT / "build" / "wasm" / flet_anim.__version__
EMSCRIPTEN, BINARYEN = (ROOT / ".pixi" / "envs" / name for name in ("wasm", "binaryen"))
CONVERTER_SOURCE = ROOT / "third_party" / "spine_converter"
# Exceptions the way Pyodide's ABI 2025_0 has them; everything a side module holds must be relocatable.
COMMON = ["-O2", "-fPIC", "-fwasm-exceptions", "-sSUPPORT_LONGJMP=wasm", "-fvisibility=hidden", "-DNDEBUG", "-w"]


@dataclass
class Target:
    name: str
    output: Path
    exports: list[str]
    sources: list[tuple[Path, list[str]]] = field(default_factory=list)  # with their own flags
    notices: list[Path] = field(default_factory=list)


def spine_library(family: str) -> Path:
    return WASM / "spine" / f"abi{ABI}" / family / SPINE


def spine_target(family: str, work: Path) -> Target:
    source = work / f"spine-{family}"
    spine_build.unpack(spine_build.fetch(family, runtime_home() / "cache", False), source)
    bridge = Path(flet_anim.__file__).parent / "spine" / "native" / "bridge.cpp"
    flags = ["-std=c++17", f"-I{source / 'include'}", f"-DFAMILY={family.replace('.', '')}",
             f"-ffile-prefix-map={source}=spine-cpp", f"-ffile-prefix-map={bridge.parent}=flet_anim/spine/native"]
    exports = sorted(set(re.findall(r"^API\b[^;{(]*?\b(fs_\w+)\s*\(", bridge.read_text(encoding="utf-8"), re.MULTILINE)))
    return Target(f"Spine {family}", spine_library(family), exports,
                  [(path, flags) for path in (bridge, *sorted((source / "src/spine").glob("*.cpp")))],
                  [source / "LICENSE.spine-runtimes"])


def converter_target() -> Target:
    """The parts CMakeLists.txt puts into lpk_spine_converter; the spine folders only serve its command line."""
    listed = re.search(r"set\(CONVERTER_SOURCES(.*?)\)", (CONVERTER_SOURCE / "CMakeLists.txt").read_text(encoding="utf-8"), re.DOTALL)
    names = [name for name in re.findall(r'"([^"]+\.cpp)"', listed.group(1))] + ["src/spine_converter_capi.cpp"]
    flags = ["-std=c++20", f"-I{CONVERTER_SOURCE / 'include'}", "-DSPINE_CONVERTER_BUILD", f"-ffile-prefix-map={CONVERTER_SOURCE}=.",
             *("-include sstream -include algorithm -include cstring".split())]
    return Target("converter", CONVERTER, ["spine_converter_convert", "spine_converter_source_commit", "spine_converter_abi_version"],
                  [(CONVERTER_SOURCE / name, flags) for name in names],
                  [CONVERTER_SOURCE / "LICENSE", CONVERTER_SOURCE / "THIRD_PARTY_NOTICES.md"])


def live2d_library() -> Path:
    return WASM / "live2d" / "flet_cubism.so"


def live2d_target(work: Path) -> Target:
    """As in flet-anim's CMakeLists.txt, with the shaders for OpenGL ES and declarations of our own for Core's functions."""
    live2d_license.require()
    archive = live2d_build.fetch(live2d_build.FRAMEWORK_URL, live2d_home() / "cache" / f"{live2d_build.FRAMEWORK}.zip", False,
                                 live2d_build.FRAMEWORK_SHA256)
    source = work / "cubism"
    live2d_build.unpack(archive, source, live2d_build._framework_member)
    framework, bridge = source / "src", Path(flet_anim.__file__).parent / "live2d" / "native"
    shaders = "".join(f'{{"{path.name}", R"GLSL({path.read_text(encoding="utf-8")})GLSL"}},\n'
                      for path in sorted((framework / "Rendering/OpenGL/Shaders/StandardES").iterdir()) if "Tegra" not in path.name)
    (source / "shaders.inc").write_text(shaders, encoding="utf-8")
    flags = ["-std=c++17", "-DCSM_TARGET_LINUX_GL", *(f"-I{p}" for p in (bridge, source, framework, ROOT / "scripts/tools/cubism_web")),
             f"-ffile-prefix-map={source}=CubismNativeFramework", f"-ffile-prefix-map={bridge}=flet_anim/live2d/native"]
    parts = ("", "Effect", "Id", "Math", "Model", "Motion", "Physics", "Rendering", "Rendering/OpenGL", "Type", "Utils")
    exports = sorted(set(re.findall(r"^API\b[^;{(]*?\b(fc_\w+)\s*\(", (bridge / "bridge.cpp").read_text(encoding="utf-8"), re.MULTILINE)))
    return Target("Live2D", live2d_library(), exports,
                  [(path, flags) for path in (bridge / "bridge.cpp", bridge / "core.cpp",
                                              *(p for part in parts for p in sorted((framework / part).glob("*.cpp"))))],
                  [source / "LICENSE.md"])


def emscripten() -> tuple[str, dict[str, str]]:
    """em++ of the wasm environment and the variables its activation would set."""
    tool = EMSCRIPTEN / ("Library/bin/em++.bat" if os.name == "nt" else "bin/em++")
    if not tool.is_file() or not BINARYEN.is_dir():
        raise SystemExit("The compiler is missing. Run: pixi install -e wasm && pixi install -e binaryen")
    folders = [EMSCRIPTEN, EMSCRIPTEN / "Library/bin", EMSCRIPTEN / "Scripts"] if os.name == "nt" else [EMSCRIPTEN / "bin"]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "CONDA_"))}
    env["EM_BINARYEN_ROOT"] = str(BINARYEN / "Library" if os.name == "nt" else BINARYEN)
    env["PATH"] = os.pathsep.join([*map(str, folders), env.get("PATH", "")])
    return str(tool), env


def run(command: list, env: dict[str, str]) -> None:
    done = subprocess.run([str(c) for c in command], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if done.returncode:
        raise RuntimeError("\n".join((done.stderr or done.stdout).splitlines()[-25:]))


def compile_file(command: list, env: dict[str, str]) -> None:
    output = Path(command[-1])
    if not output.is_file():
        part = output.with_suffix(".part.o")
        run([*command[:-1], part], env)
        part.replace(output)


def build(targets: list[Target], work: Path, jobs: int) -> None:
    """All files of all targets share one pool, so no core waits for the last file of a target."""
    compiler, env = emscripten()
    with ThreadPoolExecutor(jobs) as pool:
        objects = {}
        for target in targets:
            folder = OBJECTS / target.name.replace(" ", "-")
            folder.mkdir(parents=True, exist_ok=True)
            objects[target.name] = [folder / f"{path.stem}.o" for path, _flags in target.sources]
        try:
            list(pool.map(lambda job: compile_file(job, env), [
                [compiler, *COMMON, *flags, "-c", path, "-o", obj]
                for target in targets for (path, flags), obj in zip(target.sources, objects[target.name], strict=True)]))
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise

        def link(target: Target) -> None:
            built = work / f"{target.name.replace(' ', '-')}.so"
            run([compiler, *COMMON, "-sSIDE_MODULE=2", "-sWASM_BIGINT", f"-sEXPORTED_FUNCTIONS={','.join('_' + e for e in target.exports)}",
                 *objects[target.name], "-o", built], env)
            target.output.parent.mkdir(parents=True, exist_ok=True)
            for notice in target.notices:
                shutil.copy2(notice, target.output.parent)
            shutil.copy2(built, target.output)
            print(f"{target.name}: {built.stat().st_size / 1e6:.1f} MB, {len(target.exports)} functions", flush=True)

        list(pool.map(link, targets))


def missing() -> list[str]:
    return [f for f in (*PINS, "converter") if not (CONVERTER if f == "converter" else spine_library(f)).is_file()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="compile what is already there")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    parser.add_argument("--live2d", action="store_true", help="the Live2D bridge as well")
    args = parser.parse_args()
    todo = [*PINS, "converter"] if args.force else missing()
    if args.live2d and (args.force or not live2d_library().is_file()):
        if not live2d_license.accepted() and not (sys.stdin.isatty() and live2d_license.ask()):
            raise SystemExit("The optional Web bridge requires explicit consent. Run native-wasm --live2d in a terminal.")
        todo.append("live2d")
    if not todo:
        print("Everything is already built")
        return 0
    if args.force:
        shutil.rmtree(OBJECTS, ignore_errors=True)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="fuwamado-wasm-") as tmp:
        work = Path(tmp).resolve()
        with ThreadPoolExecutor(args.jobs) as pool:
            targets = list(pool.map(lambda f: converter_target() if f == "converter" else live2d_target(work) if f == "live2d" else spine_target(f, work), todo))
        try:
            build(targets, work, args.jobs)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            return 1
    print(f"Done in {time.monotonic() - started:.0f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
