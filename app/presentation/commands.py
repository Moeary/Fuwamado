"""Searchable stage actions, model addresses and frame-accurate time jumps."""
from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field


def simplify(value):
    return " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    title: str
    group: str
    action: Callable
    aliases: str = ""
    shortcut: str = ""
    item: bool = False
    caption: str = field(init=False)
    index: str = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "caption", simplify(self.title))
        object.__setattr__(self, "index", simplify(" ".join((self.title, self.group, self.aliases, self.shortcut, self.key.replace("_", " ")))))


def search(entries, query, recent=()):
    """Keep exact names ahead of prefixes, then rank matches without hiding translated aliases."""
    text = simplify(query)
    prefix = text[:1]
    if prefix in (">", "@"):
        text = text[1:].strip()
    tokens = text.split()
    order = {name: i for i, name in enumerate(recent)}
    matches = []
    for i, entry in enumerate(entries):
        if prefix == ">" and entry.item or prefix == "@" and not entry.item:
            continue
        if tokens and not all(word in entry.index for word in tokens):
            continue
        rank = 0
        if text:
            rank = (0 if entry.caption == text else 1 if entry.caption.startswith(text)
                    else 2 if text in entry.caption else 3 if text in entry.index.split() else 4)
        matches.append((rank, order.get(entry.key, len(order)), i, entry))
    return [row[-1] for row in sorted(matches)]


def position(query, fps, duration):
    """Unambiguous locations only. Plain digits can be action or parameter names."""
    text = simplify(query).replace("秒", "s").replace("帧", "f")
    if not (math.isfinite(fps) and fps > 0 and math.isfinite(duration) and duration > 0):
        return None
    if match := re.fullmatch(r"([0-9]{1,9})\s*f", text):
        t = int(match[1]) / fps
    elif match := re.fullmatch(r"([0-9]{0,6}(?:\.[0-9]{1,6})?)\s*s", text):
        if not match[1]:
            return None
        t = float(match[1])
    elif match := re.fullmatch(r"([0-9]{1,4}):([0-5][0-9](?:\.[0-9]{1,6})?)", text):
        t = int(match[1]) * 60 + float(match[2])
    else:
        return None
    return min(duration, t) if t <= duration + 1e-8 else None
