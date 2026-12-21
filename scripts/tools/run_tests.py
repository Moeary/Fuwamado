"""Run every test module in its own process, several at a time.

    pixi run test               # all
    pixi run test psd spine_    # modules whose name contains one of these

A module per process keeps native libraries and settings apart and uses the cores.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1] / "tests"
TIMEOUT = 300


def run(name: str) -> tuple[str, bool, str, float]:
    started = time.monotonic()
    try:
        done = subprocess.run([sys.executable, "-X", "faulthandler", "-m", "unittest", name], cwd=TESTS, check=False,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=TIMEOUT, encoding="utf-8",
                              errors="replace")
        good, text = done.returncode == 0, done.stdout
    except subprocess.TimeoutExpired as error:
        good, text = False, f"{error.stdout or ''}\nno result within {TIMEOUT} s"
    return name, good, text, time.monotonic() - started


def main() -> int:
    names = [".".join(path.relative_to(TESTS).with_suffix("").parts) for path in sorted(TESTS.rglob("test_*.py"))]
    if wanted := sys.argv[1:]:
        names = [name for name in names if any(part in name for part in wanted)]
    if not names:
        print("No such tests")
        return 2
    started, failed, count = time.monotonic(), [], 0
    with ThreadPoolExecutor(max(2, min(6, (os.cpu_count() or 4) // 2))) as pool:
        for job in as_completed([pool.submit(run, name) for name in names]):
            name, good, text, seconds = job.result()
            lines = text.strip().splitlines() or [""]
            ran = next((int(line.split()[1]) for line in lines if line.startswith("Ran ")), 0)
            count += ran
            print(f"{'ok  ' if good else 'FAIL'} {name} ({ran} tests, {seconds:.1f} s) {lines[-1] if good else ''}")
            if not good:
                failed.append((name, text))
    for name, text in sorted(failed):
        print(f"\n{'=' * 20} {name}\n{text}")
    print(f"\n{count} tests in {len(names)} modules, {time.monotonic() - started:.0f} s: "
          + (f"FAILED {', '.join(sorted(n for n, _ in failed))}" if failed else "OK"))
    return bool(failed)


if __name__ == "__main__":
    raise SystemExit(main())
