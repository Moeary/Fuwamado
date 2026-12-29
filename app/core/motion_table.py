"""Bounded, offline import and export of numeric performance tables. No device access."""
from __future__ import annotations

import csv
import io
import math
import statistics
import tempfile
import unicodedata
from array import array
from dataclasses import dataclass
from pathlib import Path

from .motion_files import protect_target

MAX_BYTES = 32 * 1024 * 1024
MAX_CELLS = 1_000_000
MAX_ROWS = 60_000
MAX_COLUMNS = 512
TIMES = {
    "time": "seconds", "seconds": "seconds", "times": "seconds", "timestamp": "seconds", "timeseconds": "seconds",
    "ms": "ms", "timems": "ms", "timestampms": "ms", "milliseconds": "ms",
    "frame": "frame", "framenumber": "frame", "frameindex": "frame", "frames": "frame",
    "timecode": "code", "smpte": "code",
}
META = {"blendshapecount", "framecount", "fps", "framerate"}


def normalized(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def _number(text, decimal):
    value = float(text.replace(",", ".") if decimal else text)
    if not math.isfinite(value):
        raise ValueError("Non-finite number.")
    return value


def _stamp(text, mode, decimal):
    """Keep whole seconds and frame counts apart until the source clock is known."""
    if mode == "code" or ":" in text:
        if mode not in ("seconds", "code") or ";" in text:
            raise ValueError("Use a non-drop timecode.")
        terms = text.split(":")
        if len(terms) not in (3, 4):
            raise ValueError("Use hh:mm:ss or hh:mm:ss:ff.")
        h, m = int(terms[0]), int(terms[1])
        sec = _number(terms[2], decimal)
        extra = _number(terms[3], decimal) if len(terms) == 4 else 0.
        if h < 0 or not 0 <= m < 60 or not 0 <= sec < 60 or extra < 0:
            raise ValueError("Invalid timecode.")
        return 3600 * h + 60 * m + sec, extra
    n = _number(text, decimal)
    return (0., n) if mode == "frame" else (n, 0.)


@dataclass(frozen=True, eq=False)
class Table:
    name: str
    unit: str
    stamps: tuple
    channels: dict[str, array]
    fps: float
    missing: int
    ignored: int

    def clock(self, fps, unit=None):
        if not math.isfinite(fps) or not 1 <= fps <= 240:
            raise ValueError("Choose a source frame rate of 1–240.")
        mode = unit or self.unit
        if mode != self.unit and {mode, self.unit} != {"ms", "seconds"}:
            raise ValueError("Unsupported time unit.")
        if mode == "code" and any(b >= math.ceil(fps) for _, b in self.stamps):
            raise ValueError("Timecode frame exceeds the source frame rate.")
        start, offset = self.stamps[0]
        # Timecode counts nominal frames. Fractional speeds affect both terms.
        scale = math.ceil(fps) / fps if mode == "code" else .001 if mode == "ms" else 1.
        times = tuple((a - start) * scale + (b - offset) / fps for a, b in self.stamps)
        for i in range(1, len(times)):
            if not math.isfinite(times[i]) or times[i] - times[i - 1] < 1e-8:
                raise ValueError(f"Times must increase at sample {i + 1}.")
        return times

    @classmethod
    def read(cls, path):
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("Motion table exceeds 32 MiB.")
        try:
            return cls.parse(path.stem, path.read_text(encoding="utf-8-sig"))
        except (csv.Error, UnicodeError, OverflowError) as exc:
            raise ValueError("Choose a UTF-8 CSV or TSV with a header.") from exc

    @classmethod
    def parse(cls, name, text):
        if len(text) > MAX_BYTES or "\x00" in text:
            raise ValueError("Invalid motion table.")
        data = io.StringIO(text.lstrip("\ufeff").strip(), newline="")
        first = data.readline()
        if max(first.count(k) for k in ("\t", ",", ";")) >= MAX_COLUMNS * 8:
            raise ValueError("Too many columns.")
        sep = max(("\t", ";", ","), key=first.count)
        data.seek(0)
        reader = csv.reader(data, delimiter=sep, strict=True)
        headers = [s.strip() for s in next(reader, [])]
        if (not 1 <= len(headers) <= MAX_COLUMNS + 8 or any(not h or "\n" in h or "\r" in h or len(h) > 530 for h in headers)
                or len(set(headers)) != len(headers)):
            raise ValueError("Use a distinct, non-empty heading for each column.")
        labels = [normalized(h) for h in headers]
        clocks = [i for i, tag in enumerate(labels) if tag in TIMES]
        index = next((i for i in clocks if TIMES[labels[i]] != "frame"), next(iter(clocks), None))
        unit = TIMES[labels[index]] if index is not None else "row"
        fps_at = next((i for i, tag in enumerate(labels) if tag in ("fps", "framerate")), None)
        columns = [(i, header, array("d")) for i, header in enumerate(headers) if i not in clocks and labels[i] not in META]
        if not 1 <= len(columns) <= MAX_COLUMNS:
            raise ValueError("Choose a table with 1–512 numeric channels.")
        stamps, missing, rate = [], 0, None
        decimal = sep != ","
        for row in reader:
            if not row or len(row) == 1 and not row[0].strip():
                continue
            if len(row) != len(headers):
                raise ValueError(f"Wrong column count on line {reader.line_num}.")
            if len(stamps) >= MAX_ROWS or (len(stamps) + 1) * len(columns) > MAX_CELLS:
                raise ValueError("Motion table exceeds 60,000 rows or 1,000,000 channel values.")
            try:
                stamp = _stamp(row[index], unit, decimal) if index is not None else (0., len(stamps))
                if any(abs(v) > 1e14 for v in stamp):
                    raise ValueError("Invalid time.")
                stamps.append(stamp)
                if rate is None and fps_at is not None and row[fps_at].strip():
                    rate = _number(row[fps_at], decimal)
            except (ValueError, OverflowError) as exc:
                raise ValueError(f"Invalid time or rate on line {reader.line_num}.") from exc
            for i, label, samples in columns:
                raw = row[i].strip()
                if not raw:
                    samples.append(math.nan)
                    missing += 1
                    continue
                try:
                    n = _number(raw, decimal)
                    if abs(n) > 1e7:
                        raise ValueError
                except ValueError as exc:
                    raise ValueError(f"Invalid number for {label} on line {reader.line_num}.") from exc
                samples.append(n)
        usable = {label: series for _, label, series in columns if any(math.isfinite(v) for v in series)}
        if len(stamps) < 2 or not usable:
            raise ValueError("At least two samples and one populated channel are needed.")
        if rate is None and unit in ("ms", "seconds"):
            step = statistics.median(a[0] - b[0] for a, b in zip(stamps[1:], stamps, strict=False))
            if step > 0:
                rate = round((1000 if unit == "ms" else 1) / step, 4)
        elif rate is None and unit == "code":
            rate = next((n for n in (30, 60, 120, 240) if max(b for _, b in stamps) < n), None)
        ignored = len(columns) - len(usable)
        return cls(name, unit, tuple(stamps), usable, max(1., min(240., rate or 30.)),
                   missing - ignored * len(stamps), ignored)


def write(session, path: Path, signals, clock, origin=0., *, source=None, progress=None, cancelled=None):
    """Sample an authored clip with an explicit axis prefix. Never emit executable field names."""
    if path.suffix.lower() not in (".csv", ".tsv") or not signals:
        raise ValueError("Select a CSV or TSV file and at least one channel.")
    if not 1 <= len(signals) <= MAX_COLUMNS or not 2 <= len(clock) <= MAX_ROWS or len(signals) * len(clock) > MAX_CELLS:
        raise ValueError("Reduce the range or sampling rate.")
    headers = ["time", *(f"{key.axis}:{key.name}" for key in signals)]
    if any("\n" in h or "\r" in h or len(h) > 530 for h in headers):
        raise ValueError("Unsupported motion channel name.")
    protect_target(session, path, source=source)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".fuwamado-table-") as temp:
        pending = Path(temp) / "motion.csv"
        with pending.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
            writer.writerow(headers)
            for i, t in enumerate(clock):
                if i % 32 == 0:
                    if cancelled and cancelled():
                        raise InterruptedError
                    if progress:
                        progress(i / len(clock))
                values = [signal.at(origin + t) for signal in signals.values()]
                if any(not math.isfinite(v) or abs(v) > 1e7 for v in values):
                    raise ValueError("Non-finite or excessively large sample.")
                writer.writerow([f"{t:.12g}", *(f"{v:.12g}" for v in values)])
        if pending.stat().st_size > MAX_BYTES:
            raise ValueError("Motion table exceeds 32 MiB.")
        if cancelled and cancelled():
            raise InterruptedError
        protect_target(session, path, source=source)
        pending.replace(path)
