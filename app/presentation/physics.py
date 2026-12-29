"""Mutable, dialog-local physics rig with an independent undo history."""
from __future__ import annotations

import copy

from ..studio import physics_editing as rigs
from ..studio.animation_editing import AnimationEditingError


class Draft:
    def __init__(self, session):
        self.session = session
        self.data = rigs.draft(session)
        self.index = 0
        self.section = "Input"
        self.selected = {}
        self.undo, self.redo = [], []
        self.revision = 0

    @property
    def groups(self):
        return self.data["PhysicsSettings"]

    @property
    def group(self):
        return self.groups[self.index]

    def selection(self, section=None):
        section = section or self.section
        return min(self.selected.get(section, 0), len(self.group[section]) - 1)

    def snapshot(self):
        return copy.deepcopy(self.data), self.index, self.section, dict(self.selected)

    def change(self, action, *args):
        before = self.snapshot()
        try:
            action(*args)
        except Exception:
            self.data, self.index, self.section, self.selected = before
            raise
        if self.data != before[0]:
            self.undo.append(before)
            del self.undo[:-32]
            self.redo.clear()
            self.revision += 1

    def history(self, redo=False):
        source, destination = (self.redo, self.undo) if redo else (self.undo, self.redo)
        if source:
            destination.append(self.snapshot())
            self.data, self.index, self.section, self.selected = source.pop()
            self.revision += 1

    def choose(self, index):
        self.index = index
        self.selected = {}

    def replace(self, data):
        self.data = rigs.validate(data, self.session._parameters_by_id)
        self.choose(0)

    def manage(self, operation):
        if operation in ("new", "duplicate"):
            rigs.add_group(self.data, self.session._parameters_by_id)
            if operation == "duplicate":
                identifier = self.groups[-1]["Id"]
                self.groups[-1] = {**copy.deepcopy(self.group), "Id": identifier}
                name = rigs.labels(self.data).get(self.group["Id"], self.group["Id"])
                rigs.label(self.data, identifier, name + " 2")
            self.choose(len(self.groups) - 1)
        elif operation == "delete" and len(self.groups) > 1:
            rigs.label(self.data, self.group["Id"], "")
            self.groups.pop(self.index)
            self.choose(min(self.index, len(self.groups) - 1))
        elif operation in ("up", "down"):
            target = self.index + (1 if operation == "down" else -1)
            if 0 <= target < len(self.groups):
                self.groups[self.index], self.groups[target] = self.groups[target], self.group
                self.index = target

    def duplicate(self):
        rows = self.group[self.section]
        i = self.selection()
        if self.section == "Vertices":
            last = rows[-1]
            item = copy.deepcopy(last)
            item["Position"]["Y"] += item["Radius"]
            rows.append(item)
            self.selected[self.section] = len(rows) - 1
        else:
            rows.insert(i + 1, copy.deepcopy(rows[i]))
            self.selected[self.section] = i + 1

    def remove(self):
        rows = self.group[self.section]
        i = self.selection()
        if self.section == "Vertices":
            if i == 0 or len(rows) <= 2 or any(row["VertexIndex"] == i for row in self.group["Output"]):
                raise AnimationEditingError("Keep the root and reassign outputs before deleting a particle.")
            for row in self.group["Output"]:
                if row["VertexIndex"] > i:
                    row["VertexIndex"] -= 1
        elif len(rows) <= 1:
            raise AnimationEditingError("Each group needs an input and an output.")
        rows.pop(i)
        self.selected[self.section] = min(i, len(rows) - 1)
