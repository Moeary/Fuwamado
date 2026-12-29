"""The part of PyOpenGL flet-anim's Spine renderer uses, on WebGL 2.

Python runs in a web worker, where an ``OffscreenCanvas`` gives a WebGL context
without a page.  ``install`` registers modules under PyOpenGL's names, so the
renderers are the same files as on the desktop. Players have independent
framebuffers. Each engine shares a WebGL context within this worker.
"""
from __future__ import annotations

import ctypes
import re
import sys
from types import ModuleType

import js
import numpy as np
from pyodide.ffi import to_js

_current: Context | None = None


class Context:
    """A framebuffer of a fixed size to draw in and read back."""

    def __init__(self, width: int, height: int, base: Context | None = None):
        """``base`` lends its WebGL context, whose textures and programs both then use."""
        self.width, self.height = width, height
        if base is None:
            self.canvas = js.OffscreenCanvas.new(1, 1)  # drawing goes to the framebuffer
            options = js.JSON.parse('{"alpha": true, "antialias": false, "depth": false, "powerPreference": "high-performance"}')
            self.gl = self.canvas.getContext("webgl2", options)
        else:
            self.canvas, self.gl = base.canvas, base.gl
        gl = self.gl
        if not gl:  # JavaScript's null is not None
            raise RuntimeError("This browser offers no WebGL 2, which the preview needs")
        limit = gl.getParameter(gl.MAX_TEXTURE_SIZE)
        if max(width, height) > limit:
            raise RuntimeError(f"This browser draws at most {limit} pixels a side")
        self.names: dict[int, object] = {}  # PyOpenGL hands out numbers, WebGL objects
        self._next = 1
        self.target, self.texture = gl.createFramebuffer(), gl.createTexture()
        gl.bindFramebuffer(gl.FRAMEBUFFER, self.target)
        gl.bindTexture(gl.TEXTURE_2D, self.texture)
        gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA8, width, height)
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, self.texture, 0)
        if gl.checkFramebufferStatus(gl.FRAMEBUFFER) != gl.FRAMEBUFFER_COMPLETE:
            raise RuntimeError("WebGL cannot draw into a picture of this size")
        self._pixels = js.Uint8Array.new(width * height * 4)

    def use(self) -> None:
        global _current
        _current = self

    def keep(self, item) -> int:
        name, self._next = self._next, self._next + 1
        self.names[name] = item
        return name

    def begin(self) -> None:
        gl = self.gl
        if gl.isContextLost():
            raise RuntimeError("The browser took the graphics context away. Open the model again")
        gl.bindFramebuffer(gl.FRAMEBUFFER, self.target)
        gl.viewport(0, 0, self.width, self.height)
        gl.clearColor(0, 0, 0, 0)
        gl.clear(gl.COLOR_BUFFER_BIT)

    def read(self, target: bytearray) -> None:
        """RGBA rows from the top; WebGL starts at the bottom."""
        gl = self.gl
        gl.readPixels(0, 0, self.width, self.height, gl.RGBA, gl.UNSIGNED_BYTE, self._pixels)
        rows = np.empty((self.height, self.width * 4), np.uint8)
        self._pixels.assign_to(rows.reshape(-1))
        np.frombuffer(target, np.uint8).reshape(rows.shape)[:] = rows[::-1]

    def free_target(self) -> None:
        self.gl.deleteFramebuffer(self.target)
        self.gl.deleteTexture(self.texture)

    def close(self) -> None:
        global _current
        self.free_target()
        self.names.clear()
        if _current is self:
            _current = None


class SpineContext(Context):
    """The stage, cast and export frames must not compete for WebKit's context quota.

    Each render request is synchronous on this worker. Spine sets its program and
    vertex bindings once at load time, so restore those when switching players.
    Textures, blend factors and uniforms are set for each batch by the renderer.
    """

    _base: Context | None = None

    def __init__(self, width: int, height: int):
        if self._base is None or self._base.gl.isContextLost():
            SpineContext._base = Context(1, 1)
        super().__init__(width, height, self._base)
        self._bindings = None

    def remember_bindings(self):
        gl = self.gl
        self._bindings = (gl.getParameter(gl.CURRENT_PROGRAM), gl.getParameter(gl.VERTEX_ARRAY_BINDING),
                          gl.getParameter(gl.ARRAY_BUFFER_BINDING))

    def use(self):
        if _current is not self and self._bindings is not None:
            program, array, buffer = self._bindings
            self.gl.useProgram(program)
            self.gl.bindVertexArray(array)
            self.gl.bindBuffer(self.gl.ARRAY_BUFFER, buffer)
        super().use()

    def close(self):
        self._bindings = None
        super().close()


def _gl():
    if _current is None:
        raise RuntimeError("No current WebGL context")
    return _current.gl


def _object(name: int):
    return _current.names.get(name)


def _delete(method: str, names) -> None:
    for name in names:
        if (item := _current.names.pop(name, None)) is not None:
            getattr(_gl(), method)(item)


def _tex_image(target, level, inside, width, height, border, form, kind, data) -> None:
    _gl().texImage2D(target, level, inside, width, height, border, form, kind, None if data is None else to_js(data))


def _buffer_data(target, size, pointer, usage) -> None:
    data = (ctypes.c_ubyte * size).from_address(pointer.value)
    _gl().bufferData(target, to_js(memoryview(data).cast("B")), usage)


def _shader(source: str, kind: int):
    gl = _gl()
    shader = gl.createShader(kind)
    # The renderers' shaders are plain enough to be valid GLSL ES once the header says so.
    text = re.sub(r"\A\s*#version 330 core", "#version 300 es\nprecision highp float;\nprecision highp int;", source)
    gl.shaderSource(shader, text)
    gl.compileShader(shader)
    if not gl.getShaderParameter(shader, gl.COMPILE_STATUS):
        raise RuntimeError(f"The browser refused a shader: {gl.getShaderInfoLog(shader)}")
    return shader


def _program(*shaders) -> int:
    gl = _gl()
    program = gl.createProgram()
    for shader in shaders:
        gl.attachShader(program, shader)
    gl.linkProgram(program)
    if not gl.getProgramParameter(program, gl.LINK_STATUS):
        raise RuntimeError(f"The browser refused the shaders: {gl.getProgramInfoLog(program)}")
    for shader in shaders:
        gl.deleteShader(shader)
    return _current.keep(program)


FUNCTIONS = {
    "glGenTextures": lambda _n: _current.keep(_gl().createTexture()),
    "glGenBuffers": lambda _n: _current.keep(_gl().createBuffer()),
    "glGenVertexArrays": lambda _n: _current.keep(_gl().createVertexArray()),
    "glDeleteTextures": lambda names: _delete("deleteTexture", names),
    "glDeleteBuffers": lambda _n, names: _delete("deleteBuffer", names),
    "glDeleteVertexArrays": lambda _n, names: _delete("deleteVertexArray", names),
    "glDeleteProgram": lambda name: _delete("deleteProgram", [name]),
    "glBindTexture": lambda target, name: _gl().bindTexture(target, _object(name)),
    "glBindBuffer": lambda target, name: _gl().bindBuffer(target, _object(name)),
    "glBindVertexArray": lambda name: _gl().bindVertexArray(_object(name)),
    "glUseProgram": lambda name: _gl().useProgram(_object(name)),
    "glGetUniformLocation": lambda program, name: _gl().getUniformLocation(_object(program), name),
    "glVertexAttribPointer": lambda index, size, kind, normal, stride, offset:
        _gl().vertexAttribPointer(index, size, kind, normal, stride, offset.value or 0),
    "glTexImage2D": _tex_image,
}
_SAME = {name: name[2].lower() + name[3:] for name in (
    "glTexParameteri", "glGenerateMipmap", "glEnableVertexAttribArray", "glUniform1i", "glUniform4f", "glEnable", "glDisable",
    "glActiveTexture", "glBlendFuncSeparate", "glDrawArrays")}


def _attribute(name: str):
    """Constants have the same values in WebGL; the other functions the same arguments."""
    if name in FUNCTIONS:
        return FUNCTIONS[name]
    if name in _SAME:
        return lambda *args: getattr(_gl(), _SAME[name])(*args)
    if name.startswith("GL_") and (value := getattr(js.WebGL2RenderingContext, name[3:], None)) is not None:
        return value
    raise AttributeError(f"{name} has no WebGL counterpart here")


def install() -> None:
    def module(name: str, **members) -> ModuleType:
        made = ModuleType(name)
        made.__path__ = []
        made.__dict__.update(members)
        sys.modules[name] = made
        parent, _dot, child = name.rpartition(".")
        if parent:
            setattr(sys.modules[parent], child, made)
        return made

    module("OpenGL")
    module("OpenGL.GL", __getattr__=_attribute)
    module("OpenGL.GL.EXT")
    module("OpenGL.GL.EXT.framebuffer_object", glGenerateMipmapEXT=None)
    module("OpenGL.GL.shaders", compileShader=_shader, compileProgram=_program)
    module("OpenGL.raw")
    module("OpenGL.raw.GL")
    module("OpenGL.raw.GL.VERSION")
    module("OpenGL.raw.GL.VERSION.GL_1_5", glBufferData=_buffer_data)
