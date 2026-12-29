"""Smoke tests for the ARQ worker entry point (app.worker).

The worker module registers every task function and cron job on
WorkerSettings at import time; pinning that registry keeps the entry point
from silently losing a task — app.worker.py was at 0% coverage.
"""

from importlib import import_module

from arq.worker import Function

from app.constants.onboarding import INTELLIGENCE_TASK
from app.utils.callables import callable_name
from app.workers.config.worker_settings import WorkerSettings


def _worker_settings() -> type[WorkerSettings]:
    import_module("app.worker")  # registers every task and cron on WorkerSettings at import
    return WorkerSettings


def _registered_names() -> set[str]:
    settings = _worker_settings()

    return {fn.name if isinstance(fn, Function) else callable_name(fn) for fn in settings.functions}


def test_worker_settings_registers_all_task_functions() -> None:
    settings = _worker_settings()

    assert len(settings.functions) >= 15


def test_worker_settings_registers_tracked_todo_execution() -> None:
    assert "execute_tracked_todo" in _registered_names()


def test_the_personalization_task_keeps_no_result() -> None:
    """The per-user job id doubles as the one-run-at-a-time claim; a kept result would make ARQ refuse the next enqueue for an hour after a failed run."""
    settings = _worker_settings()

    task = next(
        fn for fn in settings.functions if isinstance(fn, Function) and fn.name == INTELLIGENCE_TASK
    )
    assert task.keep_result_s == 0


def test_worker_settings_has_cron_jobs() -> None:
    settings = _worker_settings()

    assert len(settings.cron_jobs) >= 1


def test_worker_settings_schedules_the_abandoned_registration_sweep() -> None:
    """Registered but unscheduled would leak Photon pool seats in silence."""
    settings = _worker_settings()

    assert "sweep_abandoned_imessage_registrations" in _registered_names()
    assert "cron:sweep_abandoned_imessage_registrations" in {job.name for job in settings.cron_jobs}


def test_worker_settings_schedules_the_vector_catch_up() -> None:
    """Registered but unscheduled, a vector the write path missed stays unsearchable forever."""
    settings = _worker_settings()

    assert "fill_missing_vectors" in _registered_names()
    assert "cron:fill_missing_vectors" in {job.name for job in settings.cron_jobs}


def test_worker_settings_schedules_the_periodic_memory_trim() -> None:
    """Registered as a cron job so freed glibc heap pages return to the OS after bursts."""
    settings = _worker_settings()

    assert "cron:trim_freed_memory_task" in {job.name for job in settings.cron_jobs}
