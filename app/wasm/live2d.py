"""Live2D previews in the browser edition, on the Web Core each user supplies.

Three parts: flet-anim's bridge with the open Cubism Framework, compiled by
scripts/tools/wasm_native.py; ``live2d.js``, which gives it OpenGL and the C API
of Cubism Core; and ``live2dcubismcore.min.js`` from the official Cubism SDK for
Web.  The last one is proprietary: it is never part of the site.  The user takes
it from the SDK they downloaded under Live2D's agreements, and it stays in this
browser's storage.
"""
from __future__ import annotations

import asyncio
import ctypes
import re
import weakref
from pathlib import Path

import js
import pyodide_js
from flet_anim.live2d import _core, _native, license, runtime
from pyodide.code import run_js

from ..paths import ROOT, live2d_home
from ..studio import cubism_core
from . import gl

CORE_FILE = "live2dcubismcore.min.js"
LARGEST = 20_000_000  # bytes; the file has less than one million
_WAIT = 5.0  # seconds a Core may take to compile its own WebAssembly

_shim = None  # what live2d.js returns
_cubism: _native.Cubism | None = None
_base: _Shared | None = None


def bridge_library() -> Path:
    return ROOT / "native" / "live2d" / runtime.LIBRARY


def core_file() -> Path:
    return live2d_home() / CORE_FILE


def ready() -> bool:
    return bridge_library().is_file() and core_file().is_file() and license.accepted()


def _core_library(core=None) -> Path | None:
    path = Path(core) if core else core_file()
    return path if path.is_file() else None


# ── the Web Core ─────────────────────────────────────────────────────────────


def check_core(data: bytes) -> str:
    """The file's text; ValueError when it cannot be the Core of the SDK for Web."""
    text = data.decode("utf-8", "replace") if len(data) <= LARGEST else ""
    if not re.search(r"\bLive2DCubismCore\b", text) or "csmGetVersion" not in text:
        raise ValueError(f"This is not {CORE_FILE} from the Cubism SDK for Web")
    return text


async def start_core() -> None:
    """Run the user's file once; afterwards Python finds its functions like those of a library."""
    global _shim
    if _shim is not None:
        return
    text = check_core(core_file().read_bytes())
    run_js(text + "\n;globalThis.Live2DCubismCore = Live2DCubismCore;")
    core = js.Live2DCubismCore
    deadline = asyncio.get_running_loop().time() + _WAIT
    while True:  # some versions compile their WebAssembly after the script has run
        try:
            if core.Version.csmGetVersion():
                break
        except Exception:
            if asyncio.get_running_loop().time() > deadline:
                raise
        await asyncio.sleep(0.05)
    shim = run_js((Path(__file__).with_name("live2d.js")).read_text(encoding="utf-8"))(pyodide_js._module)
    shim.useCore(core)
    _shim = shim


class _Functions:
    """Stands for ``ctypes.CDLL`` of the Core."""

    def __getattr__(self, name: str):
        address = _shim.pointer(name) if name.startswith("csm") else 0
        if not address:
            raise AttributeError(name)
        function = ctypes.CFUNCTYPE(None)(address)
        setattr(self, name, function)
        return function


def _open_core(self, library) -> None:
    self.path = Path(library)
    self.dll = _Functions()
    value = self.call("GetVersion", ctypes.c_uint, [])
    self.version = f"{value >> 24}.{value >> 16 & 255}.{value & 65535}"


def _address(self, name: str) -> int | None:
    return _shim.pointer(name) or None


def _close_model(self) -> None:
    if self._handle:
        self._fc.fc_free(self._handle)
        self._handle = None
        _shim.releaseModel(self._model)


def _read_core(moc: Path, library):
    before = set(_shim.models())
    try:
        return _read(moc, library)
    finally:
        for address in set(_shim.models()) - before:
            _shim.releaseModel(address)


_read = _core.read_core


def _studio_core(_explicit=None) -> Path | None:
    return core_file() if _shim is not None and core_file().is_file() else None


def _load_moc(self, path):
    model = _load(self, path)
    weakref.finalize(model, _shim.releaseModel, model.model_pointer.value)
    return model


_load = cubism_core.CubismCore.load_moc


# ── drawing ──────────────────────────────────────────────────────────────────


class _Names:
    """The numbers of WebGL objects, shared by PyOpenGL's stand-in and the bridge."""

    def get(self, name: int):
        return _shim.object(name)

    def pop(self, name: int, _default=None):
        return _shim.drop(name) or None

    def clear(self) -> None:
        pass


class _Shared(gl.Context):
    """The Framework keeps its shaders once per process, so all Live2D players share a WebGL context."""

    def __init__(self, width: int, height: int, base: _Shared | None = None):
        super().__init__(width, height, base)
        if base is None:
            _shim.useContext(self.gl)
        self.names = _Names()

    def keep(self, item) -> int:
        return _shim.keep(item)

    def close(self) -> None:
        self.free_target()


def open_context(width: int, height: int) -> tuple[_Shared, _native.Cubism]:
    """A picture to draw in and the started Framework."""
    global _base, _cubism
    if _base is None or _base.gl.isContextLost():
        if _cubism is not None:
            _cubism.close()
        _base = _Shared(1, 1)
        _base.use()
        _cubism = _native.Cubism(bridge_library(), core_file(), lambda name: _shim.pointer(name) or None)
    return _Shared(width, height, _base), _cubism


def install() -> None:
    runtime.bridge_library, runtime.core_library = bridge_library, _core_library
    _core.Core.__init__, _core.Core.address = _open_core, _address
    _core.read_core = _read_core
    _native.Model.close = _close_model
    cubism_core.resolve_cubism_core_dll = _studio_core
    cubism_core.CubismCore._load_dll = staticmethod(lambda _path: _Functions())
    cubism_core.CubismCore.load_moc = _load_moc


async def set_up(data: bytes) -> None:
    """Keep the user's Core if it runs. Only after they said that they accept the agreements."""
    check_core(data)
    core_file().parent.mkdir(parents=True, exist_ok=True)
    core_file().write_bytes(data)
    license.accept()
    try:
        await start_core()
    except Exception as error:
        core_file().unlink()
        raise ValueError(f"This Cubism Core does not run here: {error}") from error


def forget() -> None:
    core_file().unlink(missing_ok=True)
    license.revoke()
