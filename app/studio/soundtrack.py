"""Local audio inputs for FFmpeg. Source time is shared with animation keys."""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

DEMUX = {"wav": "wav", "flac": "flac", "mp3": "mp3", "aac": "aac", "m4a": "mov",
         "ogg": "ogg", "opus": "ogg", "aif": "aiff", "aiff": "aiff"}
RATE = 48_000


def local_input(path: Path) -> list[str]:
    """Force a single local media file. Never probe playlists or enable URL protocols."""
    codec = DEMUX.get(path.suffix.lower().lstrip("."))
    if not codec or not path.is_file():
        raise ValueError(f"Missing or unsupported audio file: {path.name}")
    return ["-protocol_whitelist", "file", "-f", codec, "-i", str(path.resolve())]


def bundled_sound(player, motion) -> str:
    """Only offer an existing sound inside this model's directory."""
    path = getattr(player, "sounds", {}).get(motion)
    if not path or not getattr(player, "src", None):
        return ""
    try:
        source = Path(player.src).resolve()
        root = source if source.is_dir() else source.parent
        resolved = Path(path).resolve()
        if resolved.is_relative_to(root) and resolved.suffix.lower()[1:] in DEMUX and resolved.is_file():
            return str(resolved)
    except (ValueError, RuntimeError, OSError):
        pass
    return ""


def _encoding(fmt):
    audio = (["pcm_s24le"] if fmt == "mov" else ["aac" if fmt == "mp4" else "libopus", "-b:a", "160k"])
    return ["-c:a", *audio, "-ac", "2", "-ar", str(RATE)]


def tempo(speed: float):
    """Keep each stretch in the high quality range supported by atempo."""
    while speed > 2:
        yield "atempo=2"
        speed /= 2
    while speed < .5:
        yield "atempo=0.5"
        speed *= 2
    if speed != 1:
        yield f"atempo={speed:.12g}"


@dataclass(frozen=True, slots=True)
class Soundtrack:
    path: str
    start: float
    end: float
    speed: float
    seconds: float
    offset: float = 0
    gain: float = 1

    @property
    def paths(self):
        return (self.path,)

    def args(self, fmt: str) -> list[str]:
        """Positive offsets play later. Trim before tempo, delay and pad on the output clock."""
        if (not all(map(math.isfinite, (self.start, self.end, self.speed, self.seconds, self.offset, self.gain)))
                or not 0 <= self.start < self.end or not 0 < self.seconds <= 86_400
                or abs(self.offset) > 86_400 or not 0 <= self.gain <= 4 or not 1 / 128 <= self.speed <= 128):
            raise ValueError("Invalid soundtrack range, gain or speed")
        source = local_input(Path(self.path))
        length = max(1, round(self.seconds * RATE))
        first = max(0, self.start - self.offset)
        last = max(.000001, self.end - self.offset)
        delay = min(length, max(0, round((self.offset - self.start) * RATE / self.speed)))
        filters = [
            "asetpts=PTS-STARTPTS", f"atrim=start={first:.9f}:end={last:.9f}", "asetpts=PTS-STARTPTS",
            f"aresample={RATE}", *tempo(self.speed), f"volume={self.gain:.10g}",
            f"adelay={delay}S:all=1", f"apad=whole_len={length}", f"atrim=end_sample={length}",
            # When the selection misses the entire input, apad has no initial PTS.
            "asetpts=N/SR/TB",
        ]
        return [*source, "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1", "-filter:a", ",".join(filters),
                *_encoding(fmt)]


@dataclass(frozen=True, slots=True)
class Cue:
    path: str
    at: float  # montage clock
    first: float  # source clock
    last: float
    speed: float
    reverse: bool
    gain: float
    fade_in: float
    fade_out: float

    @property
    def duration(self):
        return (self.last - self.first) / self.speed


@dataclass(frozen=True, slots=True)
class Mix:
    """Use the same trim, speed, reverse and overlapping intervals as the picture."""
    cues: tuple[Cue, ...]
    start: float
    end: float
    speed: float
    seconds: float
    offset: float = 0.
    gain: float = 1.

    @property
    def paths(self):
        return tuple(cue.path for cue in self.cues)

    def args(self, fmt):
        if (not all(map(math.isfinite, (self.start, self.end, self.speed, self.seconds, self.offset, self.gain)))
                or not 0 <= self.start < self.end or not 0 < self.seconds <= 86400 or not 0 <= self.gain <= 4
                or not 1 / 128 <= self.speed <= 128 or abs(self.offset) > 86400):
            raise ValueError("Invalid sequence audio range, speed or volume.")
        inputs, chains, labels = [], [], []
        total = max(1, round(self.seconds * RATE))
        for cue in self.cues:
            if (not all(map(math.isfinite, (cue.at, cue.first, cue.last, cue.speed, cue.gain, cue.fade_in, cue.fade_out)))
                    or not 0 <= cue.first < cue.last or not 1 / 16 <= cue.speed <= 16 or not 0 <= cue.gain <= 4
                    or min(cue.fade_in, cue.fade_out) < 0 or cue.fade_in + cue.fade_out > cue.duration + 1e-7):
                raise ValueError("Invalid sequence sound cue.")
            origin = cue.at + self.offset
            if origin >= self.end or origin + cue.duration <= self.start:
                continue
            inputs += local_input(Path(cue.path))
            index = len(labels) + 1
            length = max(1, round(cue.duration / self.speed * RATE))
            position = round((origin - self.start) / self.speed * RATE)
            fade_in, fade_out = (round(f / self.speed * RATE) for f in (cue.fade_in, cue.fade_out))
            filters = ["asetpts=PTS-STARTPTS", f"atrim=start={cue.first:.9f}:end={cue.last:.9f}",
                       "asetpts=PTS-STARTPTS", f"aresample={RATE}", "aformat=sample_fmts=fltp:channel_layouts=stereo"]
            if cue.reverse:
                # The source sound may end earlier than the motion. Silence
                # belongs at the beginning after reversal, not the end.
                n = max(1, round((cue.last - cue.first) * RATE))
                filters.extend([f"apad=whole_len={n}", f"atrim=end_sample={n}", "asetpts=N/SR/TB", "areverse"])
            filters.extend([*tempo(self.speed * cue.speed), f"volume={cue.gain:.10g}", f"apad=whole_len={length}",
                            f"atrim=end_sample={length}", "asetpts=N/SR/TB"])
            if fade_in:
                filters.append(f"afade=t=in:ss=0:ns={fade_in}")
            if fade_out:
                filters.append(f"afade=t=out:ss={max(0, length - fade_out)}:ns={fade_out}")
            if position < 0:
                filters += [f"atrim=start_sample={-position}", "asetpts=N/SR/TB"]
            elif position > 0:
                filters.append(f"adelay={position}S:all=1")
            filters.append(f"atrim=end_sample={total}")
            labels.append(f"[cue{index}]")
            chains.append(f"[{index}:a:0]" + ",".join(filters) + labels[-1])
        if not labels:
            return ["-an"]
        chains.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:normalize=0,"
                      f"volume={self.gain:.10g},apad=whole_len={total},atrim=end_sample={total},asetpts=N/SR/TB[voice]")
        return [*inputs, "-filter_complex", ";".join(chains), "-map", "0:v:0", "-map", "[voice]", "-map_metadata", "-1",
                *_encoding(fmt)]
