"""WorkerSettings: the shared queue's ARQ configuration."""

import socket
from types import SimpleNamespace

import pytest

from app.config.deployment import DeploymentKind, baseline_profile
from app.workers.config import worker_settings
from app.workers.config.worker_settings import (
    ARQ_BACKSTOP_GRACE_SECONDS,
    DEFAULT_POLL_DELAY_SECONDS,
    DEV_POLL_DELAY_SECONDS,
    WORKER_JOB_TIMEOUT_SECONDS,
    WorkerSettings,
    worker_poll_delay,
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

    def test_poll_delay_uses_worker_poll_delay(self) -> None:
        assert WorkerSettings.poll_delay == worker_poll_delay()

    def test_worker_poll_delay_relaxes_only_in_interactive_local_dev(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            worker_settings,
            "settings",
            SimpleNamespace(deployment=baseline_profile(DeploymentKind.DEVELOPMENT)),
        )
        monkeypatch.delenv("GAIA_SIM_MODE", raising=False)
        assert DEV_POLL_DELAY_SECONDS == 2.0
        assert worker_poll_delay() == 2.0

        monkeypatch.setenv("GAIA_SIM_MODE", "1")
        assert DEFAULT_POLL_DELAY_SECONDS == 0.5
        assert worker_poll_delay() == 0.5

    @pytest.mark.parametrize("kind", [DeploymentKind.PRODUCTION, DeploymentKind.SELFHOST])
    def test_worker_poll_delay_stays_fast_outside_development(
        self, monkeypatch: pytest.MonkeyPatch, kind: DeploymentKind
    ) -> None:
        monkeypatch.setattr(
            worker_settings,
            "settings",
            SimpleNamespace(deployment=baseline_profile(kind)),
        )
        monkeypatch.delenv("GAIA_SIM_MODE", raising=False)
        assert worker_poll_delay() == 0.5
