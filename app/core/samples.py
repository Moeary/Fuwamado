"""Bounded-error simplification of time series for motion and audio tracks."""
from __future__ import annotations

MAX_KEYS = 10_000


def simplify(points, tolerance):
    """Bound vertical error at each sample, regardless of the steepness of a syllable."""
    if len(points) <= 2:
        return list(points)
    keep = {0, len(points) - 1}
    tasks = [(0, len(points) - 1)]
    while tasks:
        left, right = tasks.pop()
        if right - left < 2:
            continue
        t0, y0 = points[left]
        t1, y1 = points[right]
        slope = (y1 - y0) / (t1 - t0)
        worst, split = tolerance, 0
        for i in range(left + 1, right):
            t, y = points[i]
            error = abs(y - y0 - (t - t0) * slope)
            if error > worst:
                worst, split = error, i
        if split:
            # Check long noisy passages in bounded chunks to avoid a quadratic tail.
            if right - left > 512 and min(split - left, right - split) < (right - left) // 8:
                split = (right + left) // 2
            keep.add(split)
            if len(keep) > MAX_KEYS:
                raise ValueError("Too many keys. Lower the sample rate or increase the tolerance.")
            tasks.extend(((left, split), (split, right)))
    return [points[i] for i in sorted(keep)]
