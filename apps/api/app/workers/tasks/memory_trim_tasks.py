"""Periodic heap trim: return freed interior glibc heap pages after traffic bursts."""

import asyncio
import gc

from arq import cron
from arq.cron import CronJob

from app.constants.memory import MEMORY_TRIM_CRON_MINUTES
from app.utils.memory_trim import return_freed_memory
from app.workers.task_envelope import ArqJobContext, arq_task
from shared.py.wide_events import log


def _collect_and_trim() -> tuple[int, bool]:
    """Run a GC pass then glibc malloc_trim(0) synchronously inside a worker thread."""
    collected = gc.collect()
    trimmed = return_freed_memory()
    return collected, trimmed


async def trim_freed_memory_task(_ctx: ArqJobContext) -> str:
    """Collect garbage and release freed glibc heap holes off the event loop."""
    collected, trimmed = await asyncio.to_thread(_collect_and_trim)
    log.set(memory_trim={"collected": collected, "trimmed": trimmed})
    return f"collected={collected} trimmed={trimmed}"


def memory_trim_cron() -> CronJob:
    """Return the 5-minute cron that returns freed heap pages to the OS."""
    return cron(arq_task(trim_freed_memory_task), minute=set(MEMORY_TRIM_CRON_MINUTES))
