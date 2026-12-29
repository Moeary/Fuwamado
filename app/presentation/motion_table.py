"""Turn offline capture columns into the same bounded signals as editable motion curves."""
from __future__ import annotations

import math
from array import array
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from ..core import motion_edit, motion_files
from ..core.models import LIVE2D
from ..core.motion_table import normalized
from ..studio.spine_preview import spine_version_family
from . import retarget
from .retarget import Address, Link


def _address(label):
    prefix, sep, name = label.partition(":")
    if sep and prefix in (*retarget.FIELDS, "Parameter", "PartOpacity", "Model"):
        return Address(name, prefix).check()
    return Address(label, "Parameter").check()


def _interpolate(clock, samples, t):
    j = bisect_right(clock, t)
    if not j or j == len(clock):
        return samples[0 if not j else -1]
    f = (t - clock[j - 1]) / (clock[j] - clock[j - 1])
    return samples[j - 1] + (samples[j] - samples[j - 1]) * f


def _fill(clock, samples):
    """Interpolate missing cells on source time, holding the first and last valid values at the ends."""
    if all(math.isfinite(x) for x in samples):
        return samples
    good = [i for i, x in enumerate(samples) if math.isfinite(x)]
    times = [clock[i] for i in good]
    values = [samples[i] for i in good]
    return array("d", (v if math.isfinite(v) else _interpolate(times, values, clock[i]) for i, v in enumerate(samples)))


def _smooth(clock, series, width):
    """Centered, time-aware low-pass filter with no fixed frame offset."""
    if not width:
        return series
    result = array("d", series)
    for i in range(1, len(clock)):
        f = math.exp((clock[i - 1] - clock[i]) / width)
        result[i] += (result[i - 1] - result[i]) * f
    for j in range(len(clock) - 2, -1, -1):
        f = math.exp((clock[j] - clock[j + 1]) / width)
        result[j] += (result[j + 1] - result[j]) * f
    return result


@dataclass(frozen=True, eq=False)
class Signal:
    times: tuple
    values: array
    span: tuple[float, float]

    def at(self, time):
        return _interpolate(self.times, self.values, time)


@dataclass(frozen=True)
class Options:
    fps: float
    unit: str
    start: float = 0.
    end: float | None = None
    smoothing: float = 0.   # seconds
    tolerance: float = .001
    angles: str = "degrees"
    neutral: bool = False
    face: bool = True
    percent: bool = False

    def clock(self, table):
        if (not 0 <= self.smoothing <= 1 or not 0 <= self.tolerance <= .25
                or self.angles not in ("degrees", "radians", "unit")):
            raise ValueError("Check smoothing, error and angle units.")
        clock = table.clock(self.fps, self.unit)
        end = self.end if self.end is not None else clock[-1]
        if not 0 <= self.start < end <= clock[-1] + 1e-7 or end - self.start < .0001:
            raise ValueError("Choose a non-empty interval inside the table.")
        return clock, min(clock[-1], end)


@dataclass(frozen=True, eq=False)
class Take:
    name: str
    settings: motion_edit.Timing
    signals: dict
    options: Options
    family: str = "CSV"

    def suggested(self, rig):
        result = retarget.matching(self.signals, rig, normalize=True)
        if self.options.face and rig.kind == LIVE2D:
            _suggest(self.signals, rig, result, self.options)
        return result


def prepare(table, options):
    stamps, end = options.clock(table)
    start = options.start
    a, b = bisect_right(stamps, start + 1e-8), bisect_left(stamps, end - 1e-8)
    times = (0., *(t - start for t in stamps[a:b]), end - start)
    signals = {}

    def add(key, series):
        if key in signals:
            raise ValueError(f"Duplicate channel: {key.name} / {key.axis}")
        signals[key] = Signal(times, series, (min(series), max(series)))

    for header, samples in table.channels.items():
        data = _fill(stamps, samples)
        series = array("d", [_interpolate(stamps, data, start)])
        series.extend(data[a:b])
        series.append(_interpolate(stamps, data, end))
        add(_address(header), _smooth(times, series, options.smoothing))

    if options.face:
        # Keep raw columns available for manual mapping alongside these bilateral controls.
        names = {k.canonical()[0]: s.values for k, s in signals.items() if k.axis == "Parameter"}

        def derive(key, groups):
            terms = []
            for scale, labels in groups:
                available = [names[k] for k in labels if k in names]
                terms.extend((scale / len(available), v) for v in available)
            if terms and normalized(key) not in names:
                add(Address(key, "Parameter"), array("d", (sum(k * v[i] for k, v in terms) for i in range(len(times)))))

        derive("MouthForm", [(1., ("mouthsmileleft", "mouthsmileright", "mouthsmile")),
                             (-1., ("mouthfrownleft", "mouthfrownright", "mouthfrown"))])
        derive("GazeX", [(1., ("eyelookinleft", "eyelookoutright")), (-1., ("eyelookoutleft", "eyelookinright"))])
        derive("GazeY", [(1., ("eyelookupleft", "eyelookupright")), (-1., ("eyelookdownleft", "eyelookdownright"))])
        for tag in ("Left", "Right"):
            side = tag.lower()
            derive("BrowY" + tag, [(1., ("browinnerup", "browouterup" + side)), (-1., ("browdown" + side,))])
    return Take(table.name, motion_edit.Timing(end - start, options.fps, False), signals, options)


def _suggest(signals, rig, links, options):
    """Conservative, editable suggestions. Explicit model IDs take priority over guesses."""
    available = {}
    for k in signals:
        available.setdefault(k.canonical()[0], []).append(k)
    targets = {k.canonical()[0]: k for k in rig.targets}
    taken = {link.target for link in links.values()}
    gain = .01 if options.percent else 1.

    def suggest(label, names, scale=gain, bias=0., *, angle=False):
        dest = targets.get(normalized(label))
        if not dest or dest in taken:
            return
        for name in names:
            match = available.get(normalized(name), ())
            if len(match) != 1 or match[0] in links:
                continue
            source = match[0]
            if angle:
                if options.angles == "unit":
                    scale = max(map(abs, rig.targets[dest]))
                else:
                    scale = math.degrees(1.) if options.angles == "radians" else 1.
                if options.neutral:
                    bias = -signals[source].at(0.) * scale
            links[source] = Link(dest, scale, bias).check()
            taken.add(dest)
            return

    for axis, direction in zip("XYZ", ("Yaw", "Pitch", "Roll"), strict=True):
        suggest("ParamAngle" + axis, ("Head" + direction, "Face" + direction, direction), angle=True)
        suggest("ParamBodyAngle" + axis, ("Body" + direction,), angle=True)
    for letter, side in (("L", "Left"), ("R", "Right")):
        suggest("ParamEye" + letter + "Open", ("EyeBlink" + side, "EyeBlink" + letter, "Blink" + side), -gain, 1.)
        suggest("ParamEye" + letter + "Smile", ("EyeSquint" + side, "EyeSmile" + side))
        suggest("ParamBrow" + letter + "Y", ("BrowY" + side,))
    suggest("ParamEyeBallX", ("GazeX", "EyeBallX"))
    suggest("ParamEyeBallY", ("GazeY", "EyeBallY"))
    suggest("ParamMouthOpenY", ("JawOpen", "MouthOpen", "MouthOpenY"))
    suggest("ParamMouthForm", ("MouthForm",))
    suggest("ParamCheek", ("CheekPuff",))
    suggest("ParamTongueOut", ("TongueOut",))


def output_times(signals, start, end, fps, *, keep_keys):
    """Preserve off-grid peaks in a time-coded table. Prefer original times over near-coincident samples."""
    clock = retarget.times(end - start, fps)
    if not keep_keys:
        return clock
    stop = clock[-1]
    keys = {0., stop}
    for source in signals.values():
        keys.update(t - start for t in source.times if start + 1e-8 < t < end - 1e-8)
        if len(keys) > retarget.MAX_FRAMES:
            raise ValueError("Use fewer keys or choose fixed-rate sampling.")
    ordered = sorted(keys)
    result = list(ordered)
    for t in clock[1:-1]:
        i = bisect_left(ordered, t)
        if min(t - ordered[i - 1], ordered[i] - t) >= 1e-4 - 1e-10:
            result.append(t)
    if len(result) > retarget.MAX_FRAMES:
        raise ValueError("Reduce the interval, rate or number of channels.")
    return tuple(sorted(result))


def authored(session, name):
    """Sample authoring data only. Playback simulation and temporary holds are separate bake operations."""
    project = session.project
    family = LIVE2D if project.kind == LIVE2D else spine_version_family(project.version)
    clip = motion_files.Clip(name, family, project._animation(name), motion_edit.timing(session, name), {})
    tracks = retarget.source(clip)
    return {k: v for k, v in tracks.items() if k.axis in ("Parameter", *retarget.FIELDS)}
