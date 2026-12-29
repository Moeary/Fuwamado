"""Serializable Spine overlay tracks. The main motion supplies the composition clock."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace


@dataclass(frozen=True, slots=True)
class Overlay:
    name: str
    alpha: float = 1.0
    speed: float = 1.0
    offset: float = 0.0
    loop: bool = True
    additive: bool = False
    reverse: bool = False
    muted: bool = False

    def __post_init__(self):
        if (not isinstance(self.name, str) or not self.name
                or not all(type(n) in (int, float) for n in (self.alpha, self.speed, self.offset))
                or not 0 <= self.alpha <= 1 or not 0 <= self.speed <= 16 or not 0 <= self.offset <= 86400
                or any(type(v) is not bool for v in (self.loop, self.additive, self.reverse, self.muted))):
            raise ValueError("Invalid Spine overlay settings")

    def at(self, time: float, duration: float) -> float:
        local = self.offset + self.speed * time
        if self.loop and duration > 0:
            return local % duration
        return min(local, duration)


def data(layers: tuple[Overlay, ...]) -> list[dict]:
    if len(layers) > 31:
        raise ValueError("The mixer supports up to 31 overlays")
    return [asdict(layer) for layer in layers]


def restore(rows, names, family: str) -> tuple[Overlay, ...]:
    """Load optional editing metadata without applying stale or unsupported tracks."""
    result = []
    for row in rows[:31] if isinstance(rows, (list, tuple)) else ():
        try:
            layer = row if isinstance(row, Overlay) else Overlay(**row)
        except (TypeError, ValueError):
            continue
        if layer.name in names:
            result.append(replace(layer, reverse=False) if family.startswith("3.") and layer.reverse else layer)
    return tuple(result)
