"""WorkerSettings: the shared queue's ARQ configuration."""

import socket

import pytest

from app.workers.config.worker_settings import (
    ARQ_BACKSTOP_GRACE_SECONDS,
    WORKER_JOB_TIMEOUT_SECONDS,
    WorkerSettings,
)


@pytest.mark.unit
class TestWorkerSettings:
    def test_job_timeout_is_a_backstop_past_the_30_minute_envelope_cap(self) -> None:
        """The envelope cuts a job off at 30 minutes; ARQ's timeout only backs it up."""
        assert WORKER_JOB_TIMEOUT_SECONDS == 1800
        assert WorkerSettings.job_timeout == WORKER_JOB_TIMEOUT_SECONDS + ARQ_BACKSTOP_GRACE_SECONDS

    def test_results_are_not_kept_in_redis(self) -> None:
        assert WorkerSettings.keep_result == 0

    def test_health_check_key_is_per_host(self) -> None:
        """A shared health key lets one host's dead queue read healthy via a sibling still refreshing it."""
        assert WorkerSettings.health_check_key == f"arq:health:{socket.gethostname()}"

    def test_jobs_can_be_aborted(self) -> None:
        assert WorkerSettings.allow_abort_jobs is True
