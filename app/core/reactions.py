"""User-selected motions for player hit tests. Profiles contain no paths or executable actions."""
from __future__ import annotations

import hashlib
import json
import math
import random
import time
from dataclasses import dataclass, replace
from pathlib import Path

from . import recipes

FORMAT = "Fuwamado.Clicks"
ANY = ("any", "*")
FIELDS = ("areas", "boxes", "slots", "bones", "drawables", "parts")
MAX_RULES = 256


def targets(hit):
    found = {}
    for field in FIELDS:
        for item in hit.get(field, ()) or ():
            if isinstance(item, str) and item:
                found[field, item] = None
        if field in ("slots", "bones") and (single := hit.get(field[:-1])):
            found[field, single] = None
    return (*found, ANY) if found else ()


def options(info):
    fields = {k: info.get({"areas": "hit_areas"}.get(k, k), ()) for k in FIELDS}
    return tuple(dict.fromkeys((*targets(fields), ANY)))


def _name(text):
    return isinstance(text, str) and 0 < len(text) <= 1024 and "\x00" not in text


@dataclass(frozen=True, slots=True)
class Rule:
    target: tuple[str, str]
    actions: tuple[str, ...] = ()
    mode: str = "cycle"
    cooldown: float = .2

    def check(self):
        if (len(self.target) != 2 or self.target != ANY and self.target[0] not in FIELDS or not _name(self.target[1])
                or self.mode not in ("cycle", "random", "ignore")
                or type(self.cooldown) not in (float, int) or not 0 <= self.cooldown <= 60
                or len(self.actions) > 256 or not all(map(_name, self.actions))
                or not self.actions and self.mode != "ignore" or len(set(self.actions)) != len(self.actions)):
            raise ValueError("Invalid click target, motion list or cooldown.")


@dataclass(frozen=True, slots=True)
class Profile:
    rules: tuple[Rule, ...] = ()
    automatic: bool = True

    def check(self):
        if not isinstance(self.automatic, bool) or len(self.rules) > MAX_RULES:
            raise ValueError("Invalid click settings or too many rules.")
        for item in self.rules:
            item.check()
        if len({r.target for r in self.rules}) != len(self.rules):
            raise ValueError("A rule already exists for this target.")
        return self

    def changed(self, index, rule):
        rows = list(self.rules)
        if index is None:
            rows.append(rule)
        elif rule is None:
            rows.pop(index)
        else:
            rows[index] = rule
        return replace(self, rules=tuple(rows)).check()

    def remap(self, mapping):
        """Skip deleted actions when a Live2D slot number is reused by another motion."""
        updated = []
        for rule in self.rules:
            actions = tuple(dict.fromkeys(mapping[k] for k in rule.actions if k in mapping))
            if actions or rule.mode == "ignore":
                updated.append(replace(rule, actions=actions))
        return replace(self, rules=tuple(updated))

    def data(self):
        records = [{"target": list(r.target), "actions": list(r.actions), "mode": r.mode, "cooldown": r.cooldown}
                   for r in self.check().rules]
        return {"format": FORMAT, "version": 1, "automatic": self.automatic, "rules": records}

    def save(self, path):
        recipes.save(path, self.data())

    @classmethod
    def load(cls, path: Path):
        return cls.read(recipes.read(path))

    @classmethod
    def read(cls, data):
        if (not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != 1
                or not isinstance(data.get("rules"), list) or len(data["rules"]) > MAX_RULES):
            raise ValueError("Expected a Fuwamado click preset.")
        rows = []
        for row in data["rules"]:
            if not isinstance(row, dict) or not isinstance(row.get("actions"), list) or not isinstance(row.get("target"), list):
                raise ValueError("Invalid click rule.")
            rows.append(Rule(tuple(row["target"]), tuple(row["actions"]), row.get("mode"), row.get("cooldown")))
        return cls(tuple(rows), data.get("automatic")).check()


def location(folder, origin, actions):
    # An edited copy may temporarily change which motion a slot means. Never
    # save its bindings over a different action catalog at the original path.
    identity = [str(origin), [a.key for a in actions]]
    name = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    return folder / "clicks" / (name + ".json")


def catalog(actions):
    return hashlib.sha256(json.dumps([a.key for a in actions]).encode()).hexdigest()


def load_profile(db, origin, actions, legacy):
    if db is not None:
        data = db.record(origin, "clicks", catalog(actions))
        if data is not None:
            return Profile.read(data)
    profile = Profile.load(legacy)
    if db is not None:
        db.put_record(origin, "clicks", profile.data(), catalog(actions))
    return profile


class Dispatcher:
    """A separate cursor and cooldown per matched rule in each window."""

    def __init__(self, profile=Profile()):
        self.profile = profile.check()
        self._state = {}

    def choose(self, hit, actions, *, now=None):
        """Return an action index, -1 to suppress or None for automatic matching."""
        matches = targets(hit)
        if not matches:
            return -1
        now = time.monotonic() if now is None else now
        for item in self.profile.rules:
            if item.target not in matches:
                continue
            last, cursor = self._state.get(item.target, (-math.inf, 0))
            if now - last < item.cooldown or item.mode == "ignore":
                return -1
            available = {a.key: a.index for a in actions}
            candidates = [available[k] for k in item.actions if k in available]
            if not candidates:
                continue
            self._state[item.target] = now, cursor + 1
            if item.mode == "random":
                return random.choice(candidates)
            return candidates[cursor % len(candidates)]
        return None if self.profile.automatic else -1
