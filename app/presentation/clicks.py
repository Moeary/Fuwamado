"""Selection and ordering of the local click-rule draft."""
from __future__ import annotations

from dataclasses import replace

from ..core.reactions import ANY, Profile, Rule


class Draft:
    def __init__(self, profile, actions, options, last_hit=()):
        self.actions = tuple(a.key for a in actions)
        self.options = tuple(options)
        self.hits = last_hit
        self.open(profile)

    def open(self, profile):
        profile.check()
        self.automatic = profile.automatic
        self.rules = list(profile.rules)
        self.index = 0
        if not self.rules and self.actions:
            self.add()

    @property
    def current(self):
        return self.rules[self.index] if self.rules else None

    @property
    def choices(self):
        return tuple(dict.fromkeys((*self.hits, *(row.target for row in self.rules), *self.options, ANY)))

    def add(self):
        used = {rule.target for rule in self.rules}
        target = next((t for t in self.choices if t not in used), ANY)
        self.index = len(self.rules)
        self.rules.append(Rule(target))

    def remove(self):
        if self.current:
            self.rules.pop(self.index)
            self.index = max(0, min(self.index, len(self.rules) - 1))

    def move(self, direction):
        new = self.index + direction
        if 0 <= new < len(self.rules):
            self.rules.insert(new, self.rules.pop(self.index))
            self.index = new

    def set(self, **fields):
        self.rules[self.index] = replace(self.current, **fields)

    def pick(self, targets):
        self.hits = targets
        if targets:
            if not self.rules:
                self.add()
            self.set(target=targets[0])

    def toggle(self, key):
        selected = self.current.actions
        self.set(actions=tuple(k for k in selected if k != key) if key in selected else (*selected, key))

    def build(self):
        profile = Profile(tuple(self.rules), self.automatic).check()
        for i, row in enumerate(self.rules):
            if missing := set(row.actions) - set(self.actions):
                raise ValueError(f"#{i + 1} · Missing motions: {', '.join(sorted(missing))}")
        return profile
