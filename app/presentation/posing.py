"""Bounded parameter fitting for on-stage Live2D pose editing."""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Driver:
    name: str
    low: float
    high: float
    initial: float
    strength: float

    @property
    def span(self):
        return self.high - self.low


def candidates(measure, limits, pose, *, focus="", local=True):
    """Prefer a local deformer over moving the entire body to place an eyelid."""
    home, reference = measure({}, reference=True)
    found = []
    for name, (low, high) in limits.items():
        if (focus and focus != name) or high <= low or name not in pose:
            continue
        initial = min(high, max(low, pose[name]))
        power, strength = 0., 0.
        for value in (low, high):
            if abs(value - initial) <= 1e-8:
                continue
            point, other = measure({name: value}, reference=True)
            moved = math.dist(home, point)
            if moved < .02:
                continue
            global_move = sum(math.dist(a, b) for a, b in zip(reference, other, strict=True)) / max(1, len(other))
            weight = moved / (moved + (4 * global_move if local else 0))
            score = weight * weight * moved
            if score > power:
                strength, power = weight, score
        if power:
            found.append((power, Driver(name, low, high, initial, strength)))
    found.sort(key=lambda item: -item[0])
    return [item[1] for item in found[:4] if item[0] >= .025 * found[0][0]]


def fit(measure, drivers, delta):
    """Damped least squares in normalized parameter space with bounds and backtracking.

    Start at the same pose on every event, so going back to the grab point
    always restores the unedited pose. A constrained or singular direction may
    remain unreachable; retain the best pose measured on the actual model.
    """
    if not drivers or delta == (0., 0.):
        return {}
    xy = measure({})
    target = xy[0] + delta[0], xy[1] + delta[1]
    if not all(map(math.isfinite, target)):
        raise ValueError("Invalid pointer position.")
    values = {d.name: d.initial for d in drivers}
    error = math.dist(xy, target)
    for _ in range(5):
        if error < .01:
            break
        residual = target[0] - xy[0], target[1] - xy[1]
        axes = []
        for d in drivers:
            value = values[d.name]
            # Probe both sides; a parameter at its default can move the same
            # way in both directions, or only start moving on one side.
            probes = []
            for sign in (-1, 1):
                q = min(d.high, max(d.low, value + sign * d.span * .03))
                if abs(q - value) <= 1e-9:
                    continue
                p = measure({**values, d.name: q})
                scale = (q - value) / d.span
                dx, dy = (p[0] - xy[0]) / scale, (p[1] - xy[1]) / scale
                gain = sign * (dx * residual[0] + dy * residual[1])
                probes.append((gain, dx, dy))
            if probes:
                gain, dx, dy = max(probes)
                if gain > 1e-10:
                    axes.append((d, dx * d.strength, dy * d.strength))
        if not axes:
            break
        xx = sum(x * x for _, x, _ in axes)
        yy = sum(y * y for _, _, y in axes)
        xy_cov = sum(x * y for _, x, y in axes)
        damping = max(1e-5, (xx + yy) * .0025)
        xx += damping
        yy += damping
        det = xx * yy - xy_cov ** 2
        a = (yy * residual[0] - xy_cov * residual[1]) / det
        b = (xx * residual[1] - xy_cov * residual[0]) / det
        step = {d.name: (a * x + b * y) * d.span * d.strength for d, x, y in axes}
        for fraction in (1., .5, .25, .125):
            proposal = {d.name: min(d.high, max(d.low, values[d.name] + fraction * step.get(d.name, 0.))) for d in drivers}
            p = measure(proposal)
            distance = math.dist(p, target)
            if distance + 1e-6 < error:
                values, xy, error = proposal, p, distance
                break
        else:
            break
    return {d.name: values[d.name] for d in drivers if abs(values[d.name] - d.initial) > d.span * 1e-6}
