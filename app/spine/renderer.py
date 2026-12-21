"""flet-anim's Spine renderer with a few more commands; it runs in the player's own process."""
from __future__ import annotations

import ctypes
import math
from collections import Counter

import numpy as np
from flet_anim.spine import renderer as base
from flet_anim.spine._native import Skeleton
from flet_anim.spine.source import resolve_source
from OpenGL import GL
from PIL import Image, ImageDraw, ImageFont

OUTLINE, SELECTED, LINE = "#FFD166", "#FFD166", "#102433"
COLORS = {"fk": "#65F4DB", "ik": "#FF9F43", "target": "#FF6B81", "constrained": "#A78BFA"}
VISIBLE_ALPHA = 8  # of 255; a click on a part's clear margin reaches the part below


class Renderer(base.Renderer):
    def __init__(self, width, height, **options):
        self._files = {name: options.get(name) for name in ("src", "atlas", "family")}
        self._flag, self._filter = options.get("pma"), options.get("texture_filter", "atlas")
        self._outline: list[str] = []
        self._look: dict | None = None
        self._alpha: dict[int, np.ndarray] = {}
        super().__init__(width, height, **options)

    def command(self, name, *args):
        if name == "document":
            self._document(*args)
        elif name == "hide_slots":
            self._slot_hides = set(args[0]) & set(self.skeleton.slots)
            self._sync_visibility()
        elif name == "outline":
            self._outline = list(args[0])
            self._mark()
        elif name == "skeleton":
            self._look = args[0]
            self._mark()
        elif name == "hit":
            return {**super().command(name, *args), "slots": self._slots_at(*args)}
        else:
            return super().command(name, *args)
        return None

    def _mark(self) -> None:
        self.bones_visible = bool(self._look or self._outline)  # asks for paint_overlay

    def _document(self, textures: list[str]) -> None:
        """Swap the skeleton; the framing, the skin and what is hidden stay. The caller sets the animation again."""
        source = resolve_source(self._files["src"], self._files["atlas"], self._files["family"])
        new = Skeleton(source)
        old, self.skeleton = self.skeleton, new
        old.close()
        self._geometry = None
        self.pending.clear()
        self.overlays.clear()
        self.animation, self.time, self._base_mixed = None, 0.0, False
        self.structure = new.structure()
        self.info.update(animations=new.animations, skins=new.skins, slots=new.slots, constraints=new.constraints,
                         structure=self.structure.to_dict(), bones=[b.name for b in self.structure.bones])
        for index, (path, flag) in enumerate(new.pages):
            if path.name in textures:
                sampling = source.sampling[index] if index < len(source.sampling) else ("Linear", "Linear", "none")
                GL.glDeleteTextures([self.textures[index][0]])
                self.textures[index] = (base._upload(path, sampling), flag if self._flag is None else self._flag)
                self._alpha.pop(index, None)
        if self.skin is not None:
            names = [self.skin] if isinstance(self.skin, str) else self.skin
            if all(n in new.skins for n in names):
                super().command("skin", self.skin)
            else:
                self.skin = None
        self._slot_hides &= set(new.slots)
        self._hidden = set()
        self._sync_visibility()

    def draw(self, delta):
        state = super().draw(delta)
        pose = self.skeleton.pose()
        state["bones"] = [[b.x, b.y, b.a, b.b, b.c, b.d, bool(b.active)] for b in pose.bones[:pose.bone_count]]
        state["projection"] = list(self.projection) if self.projection else None
        return state

    # ── what is drawn at a point ─────────────────────────────────────────────

    def _alpha_of(self, page: int) -> np.ndarray:
        if page not in self._alpha:
            with Image.open(self.skeleton.pages[page][0]) as image:
                self._alpha[page] = np.asarray(image.convert("RGBA").getchannel("A"))
        return self._alpha[page]

    def _vertices(self, first: int, count: int) -> np.ndarray:
        data = (ctypes.c_float * (count * 11)).from_address(self._geometry.vertices + first * 44)
        return np.frombuffer(data, np.float32).reshape(-1, 11)

    def _slots_at(self, x: float, y: float) -> list[str]:
        if not self.projection or self._geometry is None:
            return []
        px, py = self._unproject(x, y)
        batches = [self._geometry.batches[i] for i in range(self._geometry.batch_count)]
        pose, found = self.skeleton.pose(), []
        for slot in reversed(pose.order[:pose.slot_count]):
            if not slot.count or slot.hidden:
                continue
            page = next((b.page for b in batches if b.first <= slot.first < b.first + b.count), None)
            if page is None:
                continue
            corners = self._vertices(slot.first, slot.count).reshape(-1, 3, 11)[:, :, :4].astype(np.float64)
            a, b, c = corners[:, 0], corners[:, 1], corners[:, 2]
            whole = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
            with np.errstate(divide="ignore", invalid="ignore"):
                v = ((px - a[:, 0]) * (c[:, 1] - a[:, 1]) - (py - a[:, 1]) * (c[:, 0] - a[:, 0])) / whole
                w = ((b[:, 0] - a[:, 0]) * (py - a[:, 1]) - (b[:, 1] - a[:, 1]) * (px - a[:, 0])) / whole
            alpha = self._alpha_of(page)
            for i in np.flatnonzero((v >= 0) & (w >= 0) & (v + w <= 1)):
                uv = a[i, 2:] * (1 - v[i] - w[i]) + b[i, 2:] * v[i] + c[i, 2:] * w[i]
                row = min(alpha.shape[0] - 1, max(0, int(uv[1] * alpha.shape[0])))
                column = min(alpha.shape[1] - 1, max(0, int(uv[0] * alpha.shape[1])))
                if alpha[row, column] >= VISIBLE_ALPHA:
                    found.append(self.skeleton.slots[slot.index])
                    break
        return found

    # ── what is drawn on top ─────────────────────────────────────────────────

    def paint_overlay(self, buffer) -> None:
        if not self.projection:
            return
        image = Image.frombytes("RGBA", (self.width, self.height), bytes(buffer))
        draw = ImageDraw.Draw(image)
        unit = max(1.0, min(self.width, self.height) / 720)
        pose = self.skeleton.pose()
        if self._outline:
            wanted = set(self._outline)
            for slot in pose.order[:pose.slot_count]:
                if self.skeleton.slots[slot.index] in wanted and not slot.hidden:
                    for a, b in _boundary(self._points(slot)):
                        draw.line((a, b), fill=OUTLINE, width=round(1.5 * unit))
        if self._look:
            self._paint_skeleton(draw, pose, unit)
        buffer[:] = image.tobytes()

    def _paint_skeleton(self, draw: ImageDraw.ImageDraw, pose, unit: float) -> None:
        look, bones = self._look, {b.name: b for b in self._bones(pose) if b.active}
        shown, selected = look["shown"], look["selected"]
        for end, target in look["links"]:
            if end in bones and target in bones:
                _dashes(draw, bones[end].end, bones[target].start, COLORS["ik"], unit)
        names = [n for n in shown if n in bones and n != selected] + ([selected] if selected in bones else [])
        for name in names:
            color = SELECTED if name == selected else COLORS[shown[name]]
            _bone(draw, bones[name].start, bones[name].end, color, unit, target=shown.get(name) == "target",
                  outline="#FFFFFF" if name == selected else LINE)
        font = ImageFont.load_default(size=11 * unit)
        for name in names if look["names"] else names[-1:] if selected in bones else ():
            x, y = bones[name].start
            draw.text((x + 8 * unit, y - 16 * unit), name, fill="#FFFFFF", font=font, stroke_width=round(2 * unit), stroke_fill="#000000")


def _boundary(points) -> list[tuple]:
    """The edges that only one triangle has."""
    edges = Counter()
    for i in range(0, len(points), 3):
        a, b, c = ((round(x, 1), round(y, 1)) for x, y in points[i:i + 3])
        for edge in ((a, b), (b, c), (c, a)):
            edges[tuple(sorted(edge))] += 1
    return [edge for edge, count in edges.items() if count == 1]


def _bone(draw, start, end, color: str, unit: float, *, target: bool, outline: str) -> None:
    """A kite from the joint to the tip; an IK target is a ring to grab."""
    x, y = start
    if target:
        radius, arm = 7 * unit, 11 * unit
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=color, width=round(2 * unit))
        draw.line((x - arm, y, x + arm, y), fill=color, width=round(2 * unit))
        draw.line((x, y - arm, x, y + arm), fill=color, width=round(2 * unit))
        return
    dx, dy = end[0] - x, end[1] - y
    length = math.hypot(dx, dy)
    if length >= 6 * unit:
        width = min(6 * unit, max(2.5 * unit, length * 0.12))
        ux, uy = dx / length, dy / length
        sx, sy = x + dx * 0.18, y + dy * 0.18
        draw.polygon((start, (sx - uy * width, sy + ux * width), end, (sx + uy * width, sy - ux * width)), fill=color, outline=outline)
    radius = 3.2 * unit
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color, outline=outline)


def _dashes(draw, start, end, color: str, unit: float) -> None:
    dx, dy = end[0] - start[0], end[1] - start[1]
    steps = max(1, round(math.hypot(dx, dy) / (6 * unit)))
    for i in range(0, steps, 2):
        p, q = i / steps, min(1.0, (i + 1) / steps)
        draw.line((start[0] + dx * p, start[1] + dy * p, start[0] + dx * q, start[1] + dy * q), fill=color, width=round(1.5 * unit))
