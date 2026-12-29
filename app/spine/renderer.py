"""flet-anim's Spine renderer with a few more commands; it runs in the player's own process."""
from __future__ import annotations

import base64
import ctypes
import math
import zlib
from collections import Counter
from dataclasses import replace

import numpy as np
from flet_anim.spine import renderer as base
from flet_anim.spine._native import Skeleton
from flet_anim.spine.source import resolve_source
from OpenGL import GL
from PIL import Image, ImageDraw, ImageFont

from ..core import spine_mix
from ..core.play_window import WindowRenderer
from ..core.spine_geometry import weight_color

OUTLINE, SELECTED, LINE = "#FFD166", "#FFD166", "#102433"
COLORS = {"fk": "#65F4DB", "ik": "#FF9F43", "target": "#FF6B81", "constrained": "#A78BFA"}
VISIBLE_ALPHA = 8  # of 255; a click on a part's clear margin reaches the part below


class Renderer(WindowRenderer, base.Renderer):
    def __init__(self, width, height, *, inspect_pose=True, **options):
        self._inspect_pose = inspect_pose
        self._layers: dict[int, spine_mix.Overlay] = {}
        self._files = {name: options.get(name) for name in ("src", "atlas", "family")}
        self._source = None
        self._flag, self._filter = options.get("pma"), options.get("texture_filter", "atlas")
        self._outline: list[str] = []
        self._mesh: dict | None = None
        self._mesh_points: list = []
        self._look: dict | None = None
        self._alpha: dict[int, np.ndarray] = {}
        # A viewer clone may carry the current outfit as an initial skin.
        # Frame its rig exactly like the stage (before wardrobe changes).
        skin = options.pop("skin", None)
        super().__init__(width, height, **options)
        if skin is not None:
            try:
                self.command("skin", skin)
            except Exception:
                self.close()
                raise

    def command(self, name, *args):
        if name == "motion_layers":
            layers = spine_mix.restore(args[0], self.skeleton.animations, self.skeleton.family)
            self._remove_layers()
            self._layers = {i: layer for i, layer in enumerate(layers, 1) if not layer.muted}
            if self.animation is not None:
                if self._layers:
                    self._position(self.time, initialize=True)
                else:
                    super().command("seek", self.time)
        elif name == "seek" and self._layers:
            self._position(self._track_time(args[0]))
        elif name in ("animation", "restart") and self._layers:
            super().command(name, *args)
            if self.animation is not None:
                self._position(0.0, initialize=not self.overlays)
        elif name == "setup_pose":
            self._document([])
        elif name == "document":
            self._document(*args)
        elif name == "hide_slots":
            self._slot_hides = set(args[0]) & set(self.skeleton.slots)
            self._sync_visibility()
        elif name == "mesh_edit":
            self._mesh = args[0]
            self._mark()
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

    def _remove_layers(self):
        for track in self._layers:
            if track in self.overlays:
                # The 3.8 entry pool in the old bridge keeps the additive flag.
                if self.skeleton.family == "3.8":
                    self.skeleton.set_track(track, "additive", False)
                super().command("overlay", track, None, False, 0.0, 1.0)

    def _start_layers(self, *, neutral=False):
        for track, layer in self._layers.items():
            options = {"speed": layer.speed, "additive": layer.additive}
            if self.skeleton.family not in ("3.8", "4.0"):
                options["shortest_rotation"] = True
            if layer.reverse:
                options["reverse"] = True
            super().command("overlay", track, layer.name, layer.loop, 0.0, 1.0 if neutral else layer.alpha, options)

    def _position(self, seconds: float, *, initialize=False) -> None:
        """Sparse native seek when available. Rebuild the same pose on older local bridges."""
        sk = self.skeleton
        if self.animation is None or not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Choose a motion and a non-negative time")
        positions = [(track, layer.at(seconds, sk.animations[layer.name])) for track, layer in self._layers.items()]
        if self.info.get("seek_overlays"):
            if initialize:
                self._start_layers()
            super().command("seek", seconds, positions)
            return
        # Older bridges seek only the base. Advance all overlays in one muted
        # evaluation, giving each its own delta, then restore playback rates.
        self._collect()
        self._remove_layers()
        # Full weight keeps 3.8 and 4.0 from remembering a turn direction
        # until both animations are at the requested times.
        self._start_layers(neutral=True)
        sk.set_track(0, "speed", 0)
        try:
            for track, local in positions:
                sk.set_track(track, "speed", local)
            sk.frame(1.0)
        finally:
            sk.set_track(0, "speed", self.rate)
            for track, layer in self._layers.items():
                sk.set_track(track, "speed", layer.speed)
                sk.set_track(track, "alpha", layer.alpha)
            for _ in sk.drain_events():
                pass
        super().command("seek", seconds)

    def _mark(self) -> None:
        self.bones_visible = bool(self._look or self._outline or self._mesh)  # asks for paint_overlay

    def _document(self, textures: list[str], snapshot: str | None = None) -> None:
        """Swap the skeleton, preserving camera, outfit and visibility."""
        if self._source is None or snapshot is None:
            self._source = resolve_source(self._files["src"], self._files["atlas"], self._files["family"])
        source = self._source
        if snapshot is not None:
            source = replace(source, skeleton=zlib.decompress(base64.b64decode(snapshot, validate=True)))
        new = Skeleton(source)
        old, self.skeleton = self.skeleton, new
        old.close()
        self._geometry = None
        self.pending.clear()
        self.overlays.clear()
        self._layers = {i: layer for i, layer in self._layers.items() if layer.name in new.animations}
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
        # A setup-pose edit may change the reference frame. Measure it once
        # before applying the chosen skin, animation and hidden slots, exactly
        # as on a fresh open or offline export. Keep the user's view transform.
        skin = self.skin
        self.skin = "default" if "default" in new.skins else None
        self.bounds = base._bounds(new.frame(0.))
        self.projection = None
        if not self.bounds:
            self._visible_skin()
        if skin is not None and skin != self.skin:
            names = [skin] if isinstance(skin, str) else skin
            if all(n in new.skins for n in names):
                super().command("skin", skin)
        self._slot_hides &= set(new.slots)
        self._hidden = set()
        self._sync_visibility()

    def _window_duration(self):
        return self.skeleton.animations[self.animation]

    def _pass_events(self, end, *, hold=False):
        self._collect()
        self.skeleton.frame(max(0., end - self.time))
        # At exactly the duration Spine can fire the first event of the
        # next cycle. The in mark decides whether it belongs in our window.
        self.events.extend([kind, row] for kind, row in self.skeleton.drain_events()
                           if kind == "animation_event" and (row["track"] or row["time"] > self.time))
        if hold:
            self.command("seek", self.time)

    def _window_start(self, start):
        if not self.skeleton.event_names:
            self.command("seek", start)
            return
        if start:
            # Include an event authored exactly on the in mark.
            before = max(0., start - max(1e-6, start * 2e-7))
            self.command("seek", before)
            self.skeleton.frame(start - before)
        else:
            self.skeleton.mix(self.animation, self.loop, 0, 0., 1.)
            self._set_rate(self.rate, self.reverse)
            self.skeleton.frame(0.)
        self.events.extend([kind, row] for kind, row in self.skeleton.drain_events()
                           if kind == "animation_event" and not row["track"] and abs(row["time"] - start) < 1e-5)
        self.command("seek", start)

    def _draw_step(self, delta):
        if self._cameras:
            self._apply_camera(self.animation, self._track_time(self.time + delta * self.rate))
        if self._layers and delta > 0 and self.animation is not None and not self.pending:
            duration = self.skeleton.animations.get(self.animation, 0.0)
            elapsed = self.time + delta * self.rate
            crossed = int(elapsed / duration) if self.loop and duration else 0
            # Before 4.1 a partially blended rotation can follow a prior turn when
            # playing but take the shorter arc on seek. Use the absolute pose on both.
            weighted = self.skeleton.family in ("3.8", "4.0") and any(
                not layer.additive and layer.alpha < 1 for layer in self._layers.values())
            if weighted or crossed:
                self.skeleton.frame(delta)
                self._collect()
                self.iterations += crossed
                self._position(self._track_time(elapsed))
                return {**super().draw(0.0), "loops_crossed": crossed}
        return super().draw(delta)

    def draw(self, delta):
        state = self.draw_window(delta, self.time, reacting=bool(self.pending))
        if self._active_camera:
            state["camera_view"] = self._active_camera
        if not self._inspect_pose:
            return state
        pose = self.skeleton.pose()
        state["bones"] = [[b.x, b.y, b.a, b.b, b.c, b.d, bool(b.active)] for b in pose.bones[:pose.bone_count]]
        state["projection"] = list(self.projection) if self.projection else None
        if self._outline and self._geometry is not None:
            wanted = set(self._outline)
            boxes = []
            for slot in pose.order[:pose.slot_count]:
                if slot.count and not slot.hidden and self.skeleton.slots[slot.index] in wanted:
                    points = self._vertices(slot.first, slot.count)[:, :2]
                    boxes.extend((points.min(axis=0).tolist(), points.max(axis=0).tolist()))
            if boxes:
                state["outline_bounds"] = [self._outline, np.min(boxes, axis=0).tolist(), np.max(boxes, axis=0).tolist()]
        if self._mesh:
            self._mesh_points = self._indexed_points(pose)
            state["mesh"] = {"slot": self._mesh["slot"], "name": self._mesh["name"],
                             "token": self._mesh.get("token"), "points": self._mesh_points}
        return state

    def _indexed_points(self, pose):
        """Undo triangle expansion only when every repeated index identifies the same point.

        Clipping tessellates the surface and can produce a different triangle
        order. In that case don't offer misleading source-vertex handles.
        """
        mesh = self._mesh
        indices = np.asarray(mesh["indices"], dtype=np.intp)
        count = mesh["count"]
        if (self._geometry is None or not self.projection or not len(indices) or
                not 0 < count <= 65536 or min(indices) < 0 or max(indices) >= count):
            return []
        for slot in pose.order[:pose.slot_count]:
            if self.skeleton.slots[slot.index] != mesh["slot"]:
                continue
            if (slot.hidden or (slot.attachment or b"").decode() != mesh["name"] or slot.count != len(indices)
                    or slot.first < 0 or slot.first + slot.count > self._geometry.vertex_count):
                return []
            flat = self._vertices(slot.first, slot.count)[:, :2]
            points = np.full((count, 2), np.nan, dtype=np.float32)
            points[indices] = flat
            if np.isfinite(points).all() and np.array_equal(points[indices], flat):
                return points.tolist()
        return []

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
        if self._mesh and self._mesh_points:
            self._paint_mesh(draw, unit)
        buffer[:] = image.tobytes()

    def _paint_mesh(self, draw, unit):
        mesh = self._mesh
        selected = set(mesh.get("selected", ()))
        points = [self._project(x, y) for x, y in self._mesh_points]
        indices = mesh["indices"]
        for i in range(0, len(indices), 3):
            triangle = [points[j] for j in indices[i:i + 3]]
            draw.line([*triangle, triangle[0]], fill="#44B6DC", width=round(unit))
        weights = mesh.get("weights")
        for i in sorted(range(len(points)), key=selected.__contains__):
            x, y = points[i]
            radius = (5. if i in selected or weights else 3.) * unit
            fill = weight_color(weights[i]) if weights else SELECTED if i in selected else "#C7F6FF"
            edge = SELECTED if weights and i in selected else LINE
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=edge, width=round(unit), fill=fill)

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
