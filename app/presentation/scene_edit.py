"""Local undo for compositing. Reordering never crosses the model by accident."""
from __future__ import annotations

from ..core.scene import MAX_BYTES, MAX_LAYERS, Asset, Layer, Scene


def append(scene: Scene, paths) -> Scene:
    if len(scene.layers) + len(paths) > MAX_LAYERS:
        raise ValueError(f"A scene can hold {MAX_LAYERS} layers.")
    for path in paths:
        scene = Scene((*scene.layers, Layer(Asset.load(path)))).check()
    return scene


class Draft:
    def __init__(self, scene):
        self.scene = scene
        self.index = max(0, len(scene.layers) - 1)
        self.history, self.future = [], []
        self.group = ""

    @property
    def layer(self):
        return self.scene.layers[self.index] if self.scene.layers else None

    @property
    def order(self):
        return sorted(range(len(self.scene.layers)), reverse=True, key=lambda i: (self.scene.layers[i].front, i))

    def neighbor(self, direction):
        i = self.index + direction
        while 0 <= i < len(self.scene.layers):
            if self.scene.layers[i].front == self.layer.front:
                return i
            i += direction
        return None

    def move(self, direction):
        i = self.neighbor(direction)
        if i is not None:
            layers = list(self.scene.layers)
            layers[i], layers[self.index] = layers[self.index], layers[i]
            self.commit(Scene(tuple(layers)), i)

    def select(self, index):
        if 0 <= index < len(self.scene.layers):
            self.index = index
            self.group = ""

    def copy(self):
        i = self.index + 1
        layers = list(self.scene.layers)
        layers.insert(i, self.layer)
        self.commit(Scene(tuple(layers)), i)

    def remove(self):
        layers = list(self.scene.layers)
        layers.pop(self.index)
        self.commit(Scene(tuple(layers)), self.index)

    def commit(self, scene, index=None, group=""):
        scene.check()
        if scene == self.scene:
            return
        if not group or group != self.group:
            self.history.append((self.scene, self.index))
            # Keep transforms inexpensive even for a long session with many replaced images.
            assets = {row.asset for row in scene.layers}
            for pos in reversed(range(len(self.history))):
                assets.update(row.asset for row in self.history[pos][0].layers)
                if len(self.history) - pos > 80 or sum(len(a.png) for a in assets) > 2 * MAX_BYTES:
                    del self.history[:pos + 1]
                    break
        self.group = group
        self.scene = scene
        self.index = max(0, len(scene.layers) - 1 if index is None else min(index, len(scene.layers) - 1))
        self.future.clear()

    def edit(self, group="", **fields):
        self.commit(self.scene.update(self.index, **fields), self.index, group)

    def pan(self, dx, dy):
        if self.layer:
            dest = self.layer.moved(dx, dy)
            self.edit("pan", x=dest.x, y=dest.y)

    def undo(self, redo=False):
        src, dst = (self.future, self.history) if redo else (self.history, self.future)
        if src:
            self.group = ""
            dst.append((self.scene, self.index))
            self.scene, self.index = src.pop()
