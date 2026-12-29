"""Switch editing, selected hit areas and a single shared undo stack for setup drafts."""
from __future__ import annotations

from ..studio.live2d_pose import STANDARD
from ..studio.live2d_setup import Setup


class Draft:
    def __init__(self, session):
        self.setup = Setup(session)
        self.tab = "EyeBlink"
        self.area = next(iter(self.setup.areas), "")
        self.index = 0 if self.groups else -1
        self.link = -1
        self.undo, self.redo = [], []

    def _snapshot(self):
        return self.setup.snapshot(), self.tab, self.area, self.index, self.link

    def _restore(self, snapshot):
        data, self.tab, self.area, self.index, self.link = snapshot
        self.setup.restore(data)

    def change(self, action, *args):
        before = self._snapshot()
        try:
            action(*args)
        except Exception:
            self._restore(before)
            raise
        if before[0] != (self.setup.fields, self.setup.pose):
            self.undo.append(before)
            del self.undo[:-40]
            self.redo.clear()

    def history(self, redo=False):
        old, new = (self.redo, self.undo) if redo else (self.undo, self.redo)
        if old:
            new.append(self._snapshot())
            self._restore(old.pop())

    @property
    def groups(self):
        return self.setup.pose.get("Groups", [])

    @property
    def group(self):
        return self.groups[self.index] if self.index >= 0 else []

    @property
    def selected(self):
        if self.tab in STANDARD:
            return list(self.setup.members(self.tab))
        if self.tab == "HitAreas":
            return self.setup.areas.get(self.area, [])
        if self.link >= 0:
            return list(self.group[self.link].get("Link", []))
        return [r["Id"] for r in self.group]

    @property
    def candidates(self):
        if self.tab in STANDARD:
            return self.setup.parameters
        if self.tab == "HitAreas":
            return self.setup.drawables
        occupied = {part for group in self.groups for row in group for part in (row["Id"], *row.get("Link", []))}
        return tuple(p for p in self.setup.parts if p not in occupied or p in self.selected)

    def set_members(self, values):
        if self.tab in STANDARD:
            self.setup.group(self.tab, values)
        elif self.tab == "HitAreas":
            if not self.area:
                raise ValueError("Enter a hit area name first.")
            self.setup.area(self.area if self.area in self.setup.areas else "", self.area, values)
        elif self.link >= 0:
            self.setup.link(self.index, self.link, values)
        else:
            self.setup.switch(self.index if self.index >= 0 else None, values)
            if self.index < 0:
                self.index = len(self.groups) - 1

    def toggle(self, name):
        selected = self.selected
        if name in selected:
            selected.remove(name)
            if not selected and (self.tab == "HitAreas" or self.tab == "Pose" and self.link < 0):
                raise ValueError("Keep one member, or delete the entire group.")
        else:
            selected.append(name)
        self.set_members(selected)

    def name_area(self, value, new, initial):
        if not value or value in self.setup.areas and (new or value != self.area):
            raise ValueError("Enter a unique hit area name.")
        if new and initial:
            self.setup.area("", value, initial)
        elif not new and self.area in self.setup.areas:
            self.setup.area(self.area, value, self.selected)
        self.area = value

    def remove(self):
        if self.tab == "HitAreas":
            if self.area in self.setup.areas:
                self.setup.area(self.area, None, [])
            self.area = next(iter(self.setup.areas), "")
        elif self.index >= 0:
            self.setup.switch(self.index, [])
            self.index, self.link = min(self.index, len(self.groups) - 1), -1

    def load(self, pose):
        self.setup.replace_pose(pose)
        self.index, self.link = (0 if self.groups else -1), -1

    def fade(self, value):
        self.setup.replace_pose({**self.setup.pose, "FadeInTime": value})
