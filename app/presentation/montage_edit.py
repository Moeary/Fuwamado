"""Selection, local history and numeric drafts for a sequence in progress."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from ..core.montage import MAX_TAKES, Reel, Take


@dataclass(frozen=True, slots=True)
class Arrangement:
    rows: tuple[Take, ...]
    selected: int = 0

    @property
    def take(self):
        return self.rows[self.selected]

    def change(self, **kwargs):
        if kwargs.get("transition") == "cut":
            kwargs["overlap"] = 0.
        elif kwargs.get("transition") and not self.take.overlap:
            prior = self.rows[self.selected - 1]
            remaining = prior.duration - (prior.overlap if self.selected > 1 else 0.)
            kwargs["overlap"] = min(.25, self.take.duration / 2, max(0., remaining / 2))
        return replace(self, rows=tuple(replace(t, **kwargs) if i == self.selected else t for i, t in enumerate(self.rows)))

    def insert(self, take):
        index = self.selected + 1
        if len(self.rows) >= MAX_TAKES:
            raise ValueError("Too many takes.")
        return Arrangement((*self.rows[:index], take, *self.rows[index:]), index)

    def remove(self):
        if len(self.rows) <= 1:
            return self
        rows = self.rows[:self.selected] + self.rows[self.selected + 1:]
        return Arrangement(rows, min(self.selected, len(rows) - 1))

    def move(self, delta):
        rows = list(self.rows)
        index = min(len(rows) - 1, max(0, self.selected + delta))
        rows.insert(index, rows.pop(self.selected))
        return Arrangement(tuple(rows), index)


@dataclass(frozen=True, slots=True)
class Draft:
    current: Arrangement
    past: tuple[Arrangement, ...] = ()
    future: tuple[Arrangement, ...] = ()
    fields: tuple[tuple[str, str], ...] = ()

    def label(self, name):
        value = getattr(self.current.take, name)
        return dict(self.fields).get(name, f"{value:.6f}".rstrip("0").rstrip("."))

    def typed(self, name, text):
        return replace(self, fields=tuple({**dict(self.fields), name: text}.items()))

    def parsed(self):
        try:
            values = {k: float(v) for k, v in self.fields}
            if not all(map(math.isfinite, values.values())):
                return self.current, "number"
        except (TypeError, ValueError, OverflowError):
            return self.current, "number"
        valid = self.current.change(**values)
        take = valid.take
        if not 0 <= take.start < take.end <= take.clip.duration:
            return self.current, "range"
        if not 1 / 16 <= take.speed <= 16 or not 0 <= take.gain <= 4:
            return self.current, "rate"
        if take.transition != "cut" and not 0 < take.overlap <= take.duration:
            return valid, "overlap"
        try:
            Reel.build(valid.rows)
        except ValueError:
            return valid, "overlap"
        return valid, ""

    def commit(self, changed):
        if changed.rows == self.current.rows:
            return Draft(changed, self.past, self.future)
        return Draft(changed, (*self.past[-59:], self.current))

    def undo(self):
        if self.fields:
            return replace(self, fields=())
        if self.past:
            return Draft(self.past[-1], self.past[:-1], (*self.future, self.current))
        return self

    def redo(self):
        if self.future and not self.fields:
            return Draft(self.future[-1], (*self.past, self.current), self.future[:-1])
        return self
