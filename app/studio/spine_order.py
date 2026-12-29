"""Spine draw-order timelines and 4.3 folders. Orders run from back to front."""
from __future__ import annotations

from bisect import bisect_left

from .animation_editing import AnimationEditingError, _number

TRACKS = ("drawOrder", "draworder", "drawOrderFolder")


def decode_draw_order(frame: dict, setup: list[str]) -> list[str]:
    """Decode Spine's sparse offsets against the *original* setup slot indices."""
    indices = {name: i for i, name in enumerate(setup)}
    order: list[str | None] = [None] * len(setup)
    unchanged = []
    cursor = 0
    if not isinstance(frame, dict) or not isinstance(frame.get("offsets", []), list):
        raise AnimationEditingError("Invalid draw order key.")
    for offset in frame.get("offsets", []):
        if not isinstance(offset, dict) or not isinstance(offset.get("slot"), str) or offset["slot"] not in indices:
            raise AnimationEditingError("Draw order references an unknown slot.")
        index = indices[offset["slot"]]
        delta = offset.get("offset", 0)
        if isinstance(delta, bool) or not isinstance(delta, int) or index < cursor:
            raise AnimationEditingError("Draw order offsets must follow setup slot order.")
        while cursor < index:
            unchanged.append(setup[cursor])
            cursor += 1
        target = cursor + delta
        if not 0 <= target < len(setup) or order[target] is not None:
            raise AnimationEditingError("Draw order offset is outside the slot list or overlaps another slot.")
        order[target] = setup[cursor]
        cursor += 1
    unchanged.extend(setup[cursor:])
    for index in range(len(order) - 1, -1, -1):
        if order[index] is None:
            order[index] = unchanged.pop()
    return list(order)


def encode_draw_order(order: list[str], setup: list[str]) -> list[dict]:
    if len(order) != len(setup) or set(order) != set(setup) or len(set(setup)) != len(setup):
        raise AnimationEditingError("Draw order must contain every slot exactly once.")
    # The largest subsequence still in setup order can be implicit. A single
    # moved slot takes one offset even in a skeleton with thousands of slots.
    target = {name: i for i, name in enumerate(order)}
    tails, last, previous = [], [], []
    for index, slot in enumerate(setup):
        pos = target[slot]
        length = bisect_left(tails, pos)
        previous.append(last[length - 1] if length else -1)
        if length == len(tails):
            tails.append(pos)
            last.append(index)
        else:
            tails[length], last[length] = pos, index
    keep = set()
    index = last[-1] if last else -1
    while index >= 0:
        keep.add(index)
        index = previous[index]
    return [{"slot": slot, "offset": target[slot] - i} for i, slot in enumerate(setup) if i not in keep]


def folders(data):
    raw = data.get("drawOrderFolder", [])
    if not isinstance(raw, (dict, list)):
        raise AnimationEditingError("Invalid draw order folders.")
    return list(raw.values()) if isinstance(raw, dict) else raw


def field(data):
    return "draworder" if "draworder" in data and "drawOrder" not in data else "drawOrder"


def validate(data, setup, version):
    if "draworder" in data and "drawOrder" in data:
        raise AnimationEditingError("Duplicated Spine draw order timelines.")

    def check(frames, slots):
        if not isinstance(frames, list) or not frames:
            raise AnimationEditingError("Empty or invalid draw order timeline.")
        last = -1.
        for key in frames:
            decode_draw_order(key, slots)
            seconds = _number(key.get("time", 0), "time")
            if seconds < 0 or seconds <= last:
                raise AnimationEditingError("Draw order times must increase strictly and be nonnegative.")
            last = seconds

    if field(data) in data:
        check(data[field(data)], setup)
    for row in folders(data):
        if not version.startswith("4.3.") or not isinstance(row, dict):
            raise AnimationEditingError("Draw order folders require Spine 4.3.")
        names = row.get("slots")
        if (not isinstance(names, list) or not names or not all(isinstance(n, str) and n in setup for n in names)
                or len(set(names)) != len(names)):
            raise AnimationEditingError("Draw order folder slots must be unique and part of the skeleton.")
        check(row.get("keys"), names)


def at(frames, setup, seconds):
    key = next((row for row in reversed(frames) if row.get("time", 0.) <= seconds + 1e-7), None)
    return decode_draw_order(key, setup) if key else list(setup)


def composite(order, data, seconds):
    for row in folders(data):
        names = set(row["slots"])
        members = iter(at(row["keys"], row["slots"], seconds))
        order = [next(members) if name in names else name for name in order]
    return order


def change_setup(document, order):
    slots = {slot["name"]: slot for slot in document["slots"]}
    setup = list(slots)
    encode_draw_order(order, setup)
    for data in document.get("animations", {}).values():
        for frame in data.get(field(data), []):
            current = decode_draw_order(frame, setup)
            frame["offsets"] = encode_draw_order(current, order)
    document["slots"] = [slots[name] for name in order]
