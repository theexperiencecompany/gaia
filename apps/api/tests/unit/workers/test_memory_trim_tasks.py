"""Periodic memory trim cron: schedule, GC-before-trim ordering, worker thread offload."""

import threading
from unittest.mock import patch

import pytest

from app.constants.memory import MEMORY_TRIM_CRON_MINUTES
from app.workers.tasks.memory_trim_tasks import memory_trim_cron, trim_freed_memory_task
from tests.helpers import WideEventRecorder, captured_wide_event


@pytest.mark.unit
def test_memory_trim_cron_fires_on_configured_minutes() -> None:
    job = memory_trim_cron()

    assert job.minute == set(MEMORY_TRIM_CRON_MINUTES)
    assert job.second == 0


@pytest.mark.unit
async def test_trim_freed_memory_task_collects_before_trimming_off_the_event_loop() -> None:
    main_thread = threading.current_thread()
    events: list[tuple[str, bool]] = []

    def fake_collect() -> int:
        events.append(("gc", threading.current_thread() is not main_thread))
        return 7

    def fake_trim() -> bool:
        events.append(("trim", threading.current_thread() is not main_thread))
        return True

    with (
        patch("app.workers.tasks.memory_trim_tasks.gc.collect", side_effect=fake_collect),
        patch("app.workers.tasks.memory_trim_tasks.return_freed_memory", side_effect=fake_trim),
    ):
        async with captured_wide_event() as wide_event:
            report = await trim_freed_memory_task({})

    assert events == [("gc", True), ("trim", True)]
    assert report == "collected=7 trimmed=True"
    assert wide_event["memory_trim"] == {"collected": 7, "trimmed": True}


@pytest.mark.unit
async def test_memory_trim_cron_runs_behind_the_worker_envelope() -> None:
    recorder = WideEventRecorder()
    with (
        patch("shared.py.wide_events._loguru", recorder),
        patch("app.workers.tasks.memory_trim_tasks.gc.collect", return_value=0),
        patch("app.workers.tasks.memory_trim_tasks.return_freed_memory", return_value=False),
    ):
        report = await memory_trim_cron().coroutine({"job_id": "trim-cron-1"})

    assert report == "collected=0 trimmed=False"
    assert len(recorder.events) == 1
    assert recorder.events[0]["job_id"] == "trim-cron-1"
    assert recorder.events[0]["memory_trim"] == {"collected": 0, "trimmed": False}
