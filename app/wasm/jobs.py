"""Work that has a thread or process of its own elsewhere; Python in a browser has neither."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from ..studio import psd_tasks, psd_worker


async def _to_thread(function, /, *args, **kwargs):
    """Runs here. The page first gets what was changed before, such as the name of the job that begins."""
    for _ in range(3):
        await asyncio.sleep(0)
    return function(*args, **kwargs)


def _run_psd_job(job: dict, job_dir: Path, *, progress=None, cancelled=None) -> dict:
    """``psd_worker.run_psd_job`` without the process. It cannot be cancelled: nothing else runs meanwhile."""
    if cancelled and cancelled():
        raise InterruptedError("PSD task cancelled")
    try:
        return json.loads(json.dumps(psd_worker._execute(job, job_dir)))
    except InterruptedError:
        raise
    except Exception as exc:
        raise psd_worker.PsdWorkerError(str(exc) or type(exc).__name__) from exc


def install() -> None:
    asyncio.to_thread = _to_thread
    psd_worker.run_psd_job = psd_tasks.run_psd_job = _run_psd_job
