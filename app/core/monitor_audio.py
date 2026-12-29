"""Optional desktop playback. Follow the renderer's clock, including jumps and loops."""
from __future__ import annotations

import asyncio
import math
import sys
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .. import edition
from ..studio import toolchain
from ..studio.soundtrack import local_input, tempo


def find_player() -> Path | None:
    if edition.remote():
        return None
    ffmpeg = toolchain.find_ffmpeg()
    if ffmpeg and (sibling := ffmpeg.with_name("ffplay" + toolchain.EXE)).is_file():
        return sibling
    return toolchain.which("ffplay")


@dataclass(frozen=True, slots=True)
class Position:
    clip: tuple
    path: str
    seconds: float
    speed: float
    gain: float

    def args(self) -> list[str]:
        if (not math.isfinite(self.seconds) or self.seconds < 0 or not 1 / 128 <= self.speed <= 128
                or not 0 < self.gain <= 1):
            raise ValueError("Invalid audio preview settings")
        filters = ",".join((*tempo(self.speed), f"volume={self.gain:.8g}"))
        return ["-nodisp", "-autoexit", "-vn", "-sn", "-loglevel", "error", "-ss", f"{self.seconds:.6f}",
                "-af", filters, *local_input(Path(self.path))]

    def continues(self, previous: Position, anchor: float, now: float) -> bool:
        """Tolerate frame jitter. Large drift includes jumps forward and a blocked renderer."""
        return (self.clip == previous.clip and self.path == previous.path
                and self.speed == previous.speed and self.gain == previous.gain
                and self.seconds + .001 >= previous.seconds
                and abs(now - self.seconds / self.speed - anchor) < .20)


class Monitor:
    """One supervised child per window. Never re-start a shorter voice at its natural end."""

    def __init__(self, program: Path):
        self.program = program
        self.process = None
        self.anchor = 0.
        self.position: Position | None = None
        self.stalled: Position | None = None

    async def stop(self):
        process, self.process = self.process, None
        self.position = self.stalled = None
        if process is not None:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.terminate()
                try:
                    async with asyncio.timeout(.4):
                        await process.wait()
                except TimeoutError:
                    with suppress(ProcessLookupError):
                        process.kill()
            await process.wait()

    async def follow(self, current: Position | None, now: float):
        if current is None or edition.remote():
            await self.stop()
            return
        if current == self.stalled:
            return
        if self.position and current.continues(self.position, self.anchor, now):
            self.position = current
            if self.process.returncode:
                await self.stop()
                raise OSError(f"ffplay · {Path(current.path).name}")
            return
        previous = self.position
        await self.stop()
        if previous and current == previous:
            # Don't keep launching a decoder when the render clock is stalled.
            self.stalled = current
            return
        flags = {}
        if sys.platform == "win32":
            import subprocess
            flags["creationflags"] = subprocess.CREATE_NO_WINDOW
        sink = asyncio.subprocess.DEVNULL
        self.process = await asyncio.create_subprocess_exec(str(self.program), *current.args(),
                                                             stdin=sink, stdout=sink, stderr=sink, **flags)
        self.position, self.anchor = current, now - current.seconds / current.speed
