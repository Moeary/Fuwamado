"""Analyze an imported voice and author a portable parameter curve in one history step."""
from __future__ import annotations

import io
import math
import tempfile
import wave
from dataclasses import dataclass, field, replace
from pathlib import Path

from flet_anim.live2d.speech import RATE, level_at, read_levels

from .. import edition
from ..studio import toolchain
from ..studio.animation_editing import AnimationEditingError, _motion_meta
from ..studio.live2d_editor_session import encode_curve
from ..studio.soundtrack import local_input, tempo
from .samples import simplify

MAX_BYTES = 96 * 1024 ** 2
MAX_SECONDS = 600


@dataclass(frozen=True, slots=True, eq=False)
class Voice:
    filename: str
    levels: tuple[float, ...]
    rate: int
    channels: int
    width: int
    pcm: bytes = field(repr=False)

    @property
    def duration(self) -> float:
        return len(self.pcm) / (self.channels * self.width * self.rate)

    def clip(self, start: float, end: float) -> bytes | None:
        """Cut along complete interleaved PCM frames. A silent tail needs no sound asset."""
        if not 0 <= start < end or not math.isfinite(end):
            raise ValueError("Invalid recording interval.")
        stride = self.channels * self.width
        data = self.pcm[round(start * self.rate) * stride:round(end * self.rate) * stride]
        return replace(self, pcm=data).aligned(0) if data else None

    def aligned(self, offset: float) -> bytes:
        """Return a standalone WAV with silence up to the requested start or a trimmed head."""
        if not math.isfinite(offset) or offset > MAX_SECONDS or self.duration + offset <= 0:
            raise ValueError("The audio must overlap the animation")
        frames = round(offset * self.rate)
        padding = frames * self.width * self.channels
        if not 0 < len(self.pcm) + padding <= MAX_BYTES:
            raise ValueError("The aligned recording must fit within 96 MiB")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setparams((self.channels, self.width, self.rate, 0, "NONE", ""))
            out.setnframes((len(self.pcm) + padding) // (self.width * self.channels))
            if padding > 0:
                out.writeframesraw(bytes([128 if self.width == 1 else 0]) * padding)
            out.writeframesraw(self.pcm[max(0, -padding):])
        return buffer.getvalue()


def _read(path: Path, filename: str) -> Voice:
    with wave.open(str(path), "rb") as src:
        channels, width, rate, frames = src.getparams()[:4]
        if not (1 <= channels <= 8 and 1 <= width <= 4 and RATE <= rate <= 192000):
            raise wave.Error("Unsupported PCM format")
        if frames < 1 or frames / rate > MAX_SECONDS or frames * width * channels > MAX_BYTES:
            raise ValueError("Choose a nonempty recording of up to 10 minutes and 96 MiB PCM")
        data = src.readframes(frames)
        if len(data) != frames * width * channels:
            raise ValueError("Incomplete WAV file")
    return Voice(filename, tuple(read_levels(path)), rate, channels, width, data)


def read(path: str | Path) -> Voice:
    """PCM WAV runs in Pyodide, other formats use the existing optional movie encoder."""
    path = Path(path)
    if path.suffix.casefold() == ".wav":
        try:
            return _read(path, path.name)
        except (wave.Error, EOFError):
            pass
    if edition.in_browser() or not (tool := toolchain.find_ffmpeg()):
        raise ValueError("Use an uncompressed PCM WAV file. Other formats need FFmpeg.")
    import subprocess

    with tempfile.TemporaryDirectory(prefix="fuwamado-voice-") as folder:
        target = Path(folder) / "voice.wav"
        try:
            subprocess.run([str(tool), "-v", "error", "-nostdin", "-xerror", *local_input(path),
                            "-map", "0:a:0", "-vn", "-map_metadata", "-1", "-t", str(MAX_SECONDS + 1),
                            "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(target)], timeout=90, check=True,
                           capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return _read(target, path.name)
        except (subprocess.SubprocessError, wave.Error, EOFError) as exc:
            raise ValueError(f"Cannot decode audio: {path.name}") from exc


def retime(path: str | Path, old: float, new: float) -> bytes:
    """Keep pitch while retiming an attached clip. The source and its aliases stay untouched."""
    if (not math.isfinite(old) or old <= 0 or not 0 < new <= MAX_SECONDS or not 1 / 128 <= old / new <= 128):
        raise ValueError("Choose a recording up to 10 minutes and a speed from 1/128 to 128.")
    if edition.in_browser() or not (tool := toolchain.find_ffmpeg()):
        raise ValueError("Retiming the attached sound needs FFmpeg.")
    import subprocess

    rate = 48000 if new * 4 * 48000 < MAX_BYTES else 40000
    samples = max(1, round(new * rate))
    filters = ["asetpts=PTS-STARTPTS", f"atrim=end={old:.12g}", f"aresample={rate}", *tempo(old / new),
               f"apad=whole_len={samples}", f"atrim=end_sample={samples}", "asetpts=N/SR/TB"]
    with tempfile.TemporaryDirectory(prefix="fuwamado-retime-") as folder:
        target = Path(folder) / "retimed.wav"
        try:
            subprocess.run([str(tool), "-v", "error", "-nostdin", "-xerror", *local_input(Path(path)),
                            "-map", "0:a:0", "-vn", "-map_metadata", "-1", "-filter:a", ",".join(filters),
                            "-ac", "2", "-ar", str(rate), "-c:a", "pcm_s16le", str(target)],
                           timeout=120, check=True, capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            with wave.open(str(target), "rb") as wav:
                if wav.getnframes() != samples or wav.getframerate() != rate:
                    raise ValueError("The sound could not be aligned to this duration.")
            return target.read_bytes()
        except (subprocess.SubprocessError, wave.Error, EOFError) as exc:
            raise ValueError(f"Cannot retime audio: {Path(path).name}") from exc


def target_id(session) -> str:
    parameters = {p["id"] for p in session.parameters}
    for group in session.original_document.get("Groups") or ():
        if isinstance(group, dict) and group.get("Name") == "LipSync":
            for name in group.get("Ids") or ():
                if name in parameters:
                    return name
    return next((name for name in ("ParamMouthOpenY", "PARAM_MOUTH_OPEN_Y") if name in parameters), "")


@dataclass(frozen=True, slots=True)
class Settings:
    offset: float = 0
    fps: float = 24
    gain: float = 1
    gate: float = .04
    smooth_ms: float = 38
    tolerance: float = .015

    def validate(self, source: Voice):
        if not (-source.duration < self.offset <= MAX_SECONDS and 1 <= self.fps <= RATE
                and 0 <= self.gain <= 5 and 0 <= self.gate < 1 and 0 <= self.smooth_ms <= 500
                and 0 <= self.tolerance <= .25):
            raise ValueError("Check offset, sample rate, gain, gate, smoothing and tolerance")


def envelope(source: Voice, settings: Settings) -> list[float]:
    settings.validate(source)
    release = math.exp(-1000 / (RATE * settings.smooth_ms)) if settings.smooth_ms else 0
    previous = 0
    levels = []
    for sample in source.levels:
        value = min(1, max(0, sample - settings.gate) * settings.gain / (1 - settings.gate))
        weight = release if value <= previous else release ** 2
        previous = weight * previous + (1 - weight) * value
        levels.append(previous)
    return levels


def samples(source: Voice, settings: Settings) -> list[tuple[float, float]]:
    """Normalized mouth opening on the animation timeline. The final key closes the mouth."""
    levels = envelope(source, settings)
    offset = settings.offset
    start, end = max(0.0, offset), source.duration + offset
    if end - start < .00001:
        raise ValueError("Audio does not overlap this timeline")
    points = []
    for index in range(math.ceil((end - start) * settings.fps)):
        t = start + index / settings.fps
        if t < end - .000001:
            points.append((t, level_at(levels, t - offset)))
    points.append((end, 0.0))
    keys = simplify(points, settings.tolerance)
    if start > .00001:
        keys.insert(0, (max(0.0, start - 1 / settings.fps), 0.0))
    return keys


def write(session, source: Voice, settings: Settings, name: str, parameter: str, closed: float, opened: float, *,
          create: bool, attach: bool, replace: bool = False, held_before=None) -> None:
    """Keep all other curves, event data and keys outside the insertion unchanged."""
    project = session.project
    settings.validate(source)
    if not parameter and (create or not attach):
        raise AnimationEditingError("Choose a target parameter or attach the sound to an existing motion")
    if not create:
        project._animation(name)
        if attach and session.sound(name) and not replace:
            raise AnimationEditingError("This motion already has a sound")
    elif name in session.original_document["FileReferences"].get("Motions", {}):
        raise AnimationEditingError(f"Motion group already exists: {name}")
    end = source.duration + settings.offset
    duration = end if create else max(end, project.motions[name]["Meta"]["Duration"])
    if parameter:
        info = session._parameters_by_id.get(parameter)
        if not info or not all(info["min"] <= v <= info["max"] for v in (closed, opened)):
            raise AnimationEditingError("Choose a parameter and values within its range")
        keys = samples(source, settings)
        old = [] if create else session.keyframes(name, parameter)
        first = max(0.0, settings.offset)
        before = [frame for frame in old if frame["time"] < first - 1e-6]
        after = [frame for frame in old if frame["time"] > end + 1e-6]
        if len(before) + len(after) < len(old) and not replace:
            raise AnimationEditingError("There are already keys in this range")
        if before and keys[0][0] <= before[-1]["time"] + 1e-6 and keys[0][0] < first:
            keys = keys[1:]
        added = [{"time": t, "value": min(info["max"], max(info["min"], closed + value * (opened - closed)))}
                 for t, value in keys]
        segments = encode_curve(before + added + after, duration, info)
    data = source.aligned(settings.offset) if attach else None

    def apply():
        if create:
            project.create_animation(name, duration=duration, loop=False, fps=settings.fps)
        motion = project.motions[name]
        motion["Meta"]["Duration"] = duration
        project.settings.setdefault(name, {})["duration"] = duration
        if parameter:
            curves = motion["Curves"]
            curve = next((c for c in curves if c["Target"] == "Parameter" and c["Id"] == parameter), None)
            if curve is None:
                curves.append({"Target": "Parameter", "Id": parameter, "Segments": segments})
            else:
                curve["Segments"] = segments
            session.parameter_overrides.pop(parameter, None)
        if attach:
            session._attach_voice(name, data)
        _motion_meta(motion)
        project.modified.add(name)

    session._record(apply, held_before=held_before)
