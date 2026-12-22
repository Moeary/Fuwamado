"""Players without processes: flet-anim 0.8.0 starts one per model, a browser cannot.

The renderer then runs in the same Python, between two frames of the
interface.  ``RenderSession`` keeps its protocol (JSON in, JSON and pixels
out), so queries, commands and errors behave as on the desktop.
"""
from __future__ import annotations

import importlib
import json
from dataclasses import asdict

import flet_anim as anim
from flet_anim import capabilities, inspection, model
from flet_anim.core import session
from flet_anim.core.session import RenderError, RenderSession, describe, describe_load
from flet_anim.core.tint import apply as apply_tint
from flet_anim.spine import platforms

from . import gl

WASM = b"\0asm"
NO_LIVE2D = "Live2D models cannot be played in the browser edition. Use the desktop app or the server edition."


class _Pixels:
    """Stands for the memory shared with a renderer process."""

    def __init__(self, size: int):
        self.buf: bytearray | None = bytearray(size)


async def _enter(self: RenderSession) -> RenderSession:
    if self._started or self._closing is not None:
        raise RuntimeError("Create a new session for each mount")
    self._started = True
    engine = self.module.split(".")[1]
    if engine != "spine":
        raise RenderError(_check(engine).message)
    self._renderer = self._context = None
    try:
        self._pixels = _Pixels(self.width * self.height * 4)
        self._context = gl.Context(self.width, self.height)
        self._context.use()
        self._context.begin()
        self._renderer = importlib.import_module(self.module).Renderer(self.width, self.height, **self.options)
        self._connection = self  # ``frame`` only asks whether there is one
        self.info = json.loads(json.dumps(self._renderer.info, allow_nan=False))
        return self
    except BaseException as error:
        await self.close()
        if isinstance(error, Exception):
            raise RenderError(describe_load(error, self.options.get("src", "the model"))) from error
        raise


async def _model_enter(self) -> RenderSession:
    await _enter(self)
    if data := self.info.get("structure"):
        self._structure = anim.ModelStructure.from_dict(data)
    return self


def _query(renderer, message: dict):
    kind = message["query"]
    if kind == "hit":
        return renderer.command("hit", message["x"], message["y"])
    if kind == "pose":
        return asdict(renderer.get_pose())
    if kind == "mesh":
        return asdict(renderer.get_mesh(message["layer"]))
    if kind == "shapes":
        return [asdict(shape) for shape in renderer.get_shapes()]
    raise ValueError("Unknown model query")


async def _request(self: RenderSession, request: bytes | None) -> dict:
    """The body of flet_anim.core._worker.serve for one message."""
    renderer, context = self._renderer, self._context
    if renderer is None or request is None:
        raise RenderError("No open renderer")
    message = json.loads(request)
    context.use()
    if "query" in message:
        try:
            return json.loads(json.dumps({"value": _query(renderer, message)}, allow_nan=False))
        except Exception as error:
            return {"invalid": describe(error)}
    events, rejected = [], []
    for index, (name, *args) in enumerate(message["commands"]):
        try:
            if (event := renderer.command(name, *args)) is not None:
                events.append([name, event])
        except Exception as error:  # one rejected command does not end playback
            events.append(["error", describe(error)])
            rejected.append(index)
    try:
        context.begin()
        state = renderer.draw(message["delta"])
        pixels = self._pixels.buf
        context.read(pixels)
        if tint := getattr(renderer, "tint", None):
            apply_tint(memoryview(pixels), *tint)
        if renderer.highlight is not None or getattr(renderer, "bones_visible", False):
            renderer.paint_overlay(memoryview(pixels))
    except Exception as error:
        raise RenderError(f"{type(error).__name__}: {error}") from error
    events.extend(state.pop("_events", ()))
    if rejected:
        state["_rejected"] = rejected
    return json.loads(json.dumps({"state": state, "events": events}, allow_nan=False))


async def _release(self: RenderSession) -> None:
    renderer, self._renderer = getattr(self, "_renderer", None), None
    context, self._context = getattr(self, "_context", None), None
    self._connection = self._pixels = None
    if context is None:
        return
    context.use()
    try:
        if renderer is not None:
            renderer.close()
    finally:
        context.close()


def _check(kind: str, *, family: str | None = None) -> anim.BackendCheck:
    if kind == "spine":
        return capabilities._spine_check(family)
    if kind in capabilities.DEPENDENCIES:
        message = NO_LIVE2D if kind == "live2d" else f"{kind} cannot be played in the browser edition."
        return anim.BackendCheck(kind, "incompatible", "requires_native_host", message, family=family)
    return _check_backend(kind, family=family)


_check_backend = capabilities.check_backend


def _check_library(path, system=None, machine=None) -> None:
    with path.open("rb") as stream:
        if stream.read(4) != WASM:
            raise RuntimeError(f"{path} is not a WebAssembly library")


def _scan(_timeout, kind, *args) -> anim.ModelStructure:
    if kind != "spine":
        raise RenderError(NO_LIVE2D)
    try:
        return inspection._read_native(kind, *args)
    except Exception as error:
        raise RenderError(f"{type(error).__name__}: {error}") from error


def install() -> None:
    gl.install()
    RenderSession.__aenter__, RenderSession._request, RenderSession._release = _enter, _request, _release
    anim.ModelSession.__aenter__ = _model_enter
    platforms.check_library = _check_library
    inspection._scan_native = _scan
    for module in (capabilities, session, model, anim):
        module.check_backend = _check
