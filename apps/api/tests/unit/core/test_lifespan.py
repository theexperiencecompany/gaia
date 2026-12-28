"""Unit tests for the application lifespan PostHog config guard.

The guard must never block boot: token-less environments (a self-hosted
instance, local dev without Infisical, the schemathesis live server) legitimately
run without analytics — the SILENT loader no-ops captures. Missing config is an
error only where GAIA Cloud's product analytics are expected, never a boot failure. The client-init path (tokens present) must fetch the provider and
close it when the lifespan ends.
"""

import asyncio
import signal

from fastapi import FastAPI
import pytest
from pytest_mock import MockerFixture

from app.config.deployment import DeploymentKind, baseline_profile
from app.config.settings import settings
from app.core import lifespan as lifespan_module
from app.core.lifespan import lifespan
from app.services.conversation.stream_metrics import STREAM_BYTES_TOTAL
from app.worker import build_main_worker
from app.workers.brief_workers import build_brief_worker, build_scout_worker
from app.workers.composio_webhook_worker import build_composio_webhook_worker
from tests._harness.waits import quiet
from tests.helpers import series_labels


def _ready() -> asyncio.Event:
    ready = asyncio.Event()
    ready.set()
    return ready


def _boot_patches(mocker: MockerFixture, services_ready: asyncio.Event | None = None) -> None:
    mocker.patch(
        "app.core.lifespan.unified_startup",
        new=mocker.AsyncMock(return_value=services_ready or _ready()),
    )
    # Real ones would consume the live Redis queues.
    mocker.patch("app.core.lifespan.start_queue_workers")
    mocker.patch("app.core.lifespan.stop_queue_workers", new=mocker.AsyncMock())
    mocker.patch("app.core.lifespan.start_dead_letter_tap")
    mocker.patch("app.core.lifespan.stop_dead_letter_tap", new=mocker.AsyncMock())
    # The runtime's ports build an LLM, and the stubbed startup registered no provider.
    mocker.patch("app.core.lifespan.build_runtime_ports")
    mocker.patch("app.core.lifespan.install_runtime_ports")
    mocker.patch("app.core.lifespan.start_browser_reaper")
    for listener in ("device_revoke_listener", "device_up_listener", "runtime_config_listener"):
        mocker.patch(f"app.core.lifespan.{listener}.start")
        mocker.patch(f"app.core.lifespan.{listener}.stop", new=mocker.AsyncMock())
    # The real one flips the process-wide flag that stops every later test from starting a step.
    mocker.patch("app.core.lifespan.stop_starting_steps")
    mocker.patch("app.core.lifespan.unified_shutdown", new=mocker.AsyncMock())
    mocker.patch("app.core.lifespan.stop_browser_reaper")
    mocker.patch("app.core.lifespan._CONTEXT_EXECUTOR.shutdown")


def _set_posthog(
    mocker: MockerFixture,
    token: str | None,
    host: str | None,
    kind: DeploymentKind = DeploymentKind.PRODUCTION,
) -> None:
    settings = mocker.patch("app.core.lifespan.settings")
    settings.deployment = baseline_profile(kind)
    settings.POSTHOG_PROJECT_TOKEN = token
    settings.POSTHOG_HOST = host
    settings.MAINTENANCE_MODE = False
    settings.SHUTDOWN_DRAIN_SECONDS = 30.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("token", "host", "expected_missing"),
    [
        (None, "https://ph.example.com", "POSTHOG_PROJECT_TOKEN"),
        ("phc_test", None, "POSTHOG_HOST"),
        (None, None, "POSTHOG_PROJECT_TOKEN"),
    ],
)
async def test_missing_posthog_config_in_production_logs_an_error_but_boots(
    mocker: MockerFixture,
    token: str | None,
    host: str | None,
    expected_missing: str,
) -> None:
    """Any missing piece of GAIA Cloud's PostHog config is an error log line, never a boot failure."""
    _set_posthog(mocker, token, host)
    _boot_patches(mocker)
    log_error = mocker.patch("app.core.lifespan.log.error")
    providers_get = mocker.patch("app.core.lifespan.providers.get")

    async with lifespan(FastAPI()):
        pass

    log_error.assert_called_once()
    assert log_error.call_args.kwargs["missing_var"] == expected_missing
    assert "PostHog not configured" in log_error.call_args.args[0]
    providers_get.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [DeploymentKind.SELFHOST, DeploymentKind.DEVELOPMENT])
async def test_missing_posthog_config_off_gaia_cloud_is_info_not_error(
    mocker: MockerFixture, kind: DeploymentKind
) -> None:
    """Analytics off is the normal state of a self-hosted or dev instance, so every boot must not log an error."""
    _set_posthog(mocker, None, None, kind)
    _boot_patches(mocker)
    log_error = mocker.patch("app.core.lifespan.log.error")
    log_info = mocker.patch("app.core.lifespan.log.info")

    async with lifespan(FastAPI()):
        pass

    log_error.assert_not_called()
    posthog_lines = [c for c in log_info.call_args_list if "PostHog not configured" in c.args[0]]
    assert len(posthog_lines) == 1
    assert posthog_lines[0].kwargs["missing_var"] == "POSTHOG_PROJECT_TOKEN"


@pytest.mark.asyncio
async def test_full_posthog_config_initialises_client_and_shuts_it_down(
    mocker: MockerFixture,
) -> None:
    """With both keys present the client is fetched by provider name and closed via shutdown(), not flush(), which would leave consumer threads alive."""
    _set_posthog(mocker, "phc_test", "https://ph.example.com")
    _boot_patches(mocker)
    log_error = mocker.patch("app.core.lifespan.log.error")
    fake_client = mocker.Mock()
    providers_get = mocker.patch("app.core.lifespan.providers.get", return_value=fake_client)

    async with lifespan(FastAPI()):
        fake_client.shutdown.assert_not_called()

    log_error.assert_not_called()
    providers_get.assert_called_once_with("posthog")
    fake_client.shutdown.assert_called_once_with()
    fake_client.flush.assert_not_called()


@pytest.mark.asyncio
async def test_client_is_shut_down_even_when_the_app_body_raises(
    mocker: MockerFixture,
) -> None:
    """A crash inside the running app must still close the client — otherwise a failing pod drops every event still sitting in the queue."""
    _set_posthog(mocker, "phc_test", "https://ph.example.com")
    _boot_patches(mocker)
    mocker.patch("app.core.lifespan.log.error")
    fake_client = mocker.Mock()
    mocker.patch("app.core.lifespan.providers.get", return_value=fake_client)

    with pytest.raises(RuntimeError, match="Startup failed"):
        async with lifespan(FastAPI()):
            raise ValueError("boom")

    fake_client.shutdown.assert_called_once_with()


@pytest.mark.asyncio
async def test_full_config_with_unregistered_provider_skips_shutdown(
    mocker: MockerFixture,
) -> None:
    """A missing provider registration (client None) must not attempt to shut down None."""
    _set_posthog(mocker, "phc_test", "https://ph.example.com")
    _boot_patches(mocker)
    providers_get = mocker.patch("app.core.lifespan.providers.get", return_value=None)

    async with lifespan(FastAPI()):
        pass

    providers_get.assert_called_once_with("posthog")


@pytest.mark.asyncio
async def test_partial_config_never_initialises_client(mocker: MockerFixture) -> None:
    """One missing key means no client — the init guard is an AND, not an OR (a single key must not half-arm analytics)."""
    _set_posthog(mocker, "phc_test", None)
    _boot_patches(mocker)
    providers_get = mocker.patch("app.core.lifespan.providers.get")

    async with lifespan(FastAPI()):
        pass

    providers_get.assert_not_called()


@pytest.mark.asyncio
async def test_the_render_browser_is_closed_when_the_app_stops(mocker: MockerFixture) -> None:
    _set_posthog(mocker, None, None)
    _boot_patches(mocker)
    close_chromium = mocker.patch("app.core.lifespan.close_chromium", new=mocker.AsyncMock())

    async with lifespan(FastAPI()):
        close_chromium.assert_not_awaited()

    close_chromium.assert_awaited_once_with()


async def test_boot_installs_the_conversation_runtime_it_builds(mocker: MockerFixture) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker)
    ports = mocker.sentinel.ports
    mocker.patch("app.core.lifespan.build_runtime_ports", return_value=ports)
    install = mocker.patch("app.core.lifespan.install_runtime_ports")

    async with lifespan(FastAPI()):
        install.assert_called_once_with(ports)


async def test_boot_creates_the_events_stream_series_at_zero(mocker: MockerFixture) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker)
    STREAM_BYTES_TOTAL.clear()

    async with lifespan(FastAPI()):
        assert ("web",) in series_labels("gaia_conversation_events_stream_bytes_total")


async def test_jobs_start_only_once_the_services_are_ready_and_the_runtime_is_installed(
    mocker: MockerFixture,
) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    services_ready = asyncio.Event()
    _boot_patches(mocker, services_ready)
    install = mocker.patch("app.core.lifespan.install_runtime_ports")
    start = mocker.patch("app.core.lifespan.start_queue_workers")

    async with lifespan(FastAPI()):
        await asyncio.sleep(0)
        start.assert_not_called()
        install.assert_called_once()

        services_ready.set()
        await asyncio.sleep(0)
        start.assert_called_once()
        assert start.call_args.args[1] == (
            build_main_worker,
            build_brief_worker,
            build_scout_worker,
            build_composio_webhook_worker,
        )


async def test_shutdown_finishes_the_running_work_before_the_workers_and_services_go(
    mocker: MockerFixture,
) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker)
    order: list[str] = []
    stopped = mocker.patch(
        "app.core.lifespan.stop_queue_workers",
        new=mocker.AsyncMock(side_effect=lambda _: order.append("jobs")),
    )
    mocker.patch(
        "app.core.lifespan.pause_queue_workers", side_effect=lambda _: order.append("no new jobs")
    )
    drain = mocker.patch(
        "app.core.lifespan.drain_background_tasks",
        new=mocker.AsyncMock(side_effect=lambda grace, **_: order.append(f"work within {grace}s")),
    )
    mocker.patch("app.core.lifespan.seconds_since_shutdown_request", return_value=4.0)
    mocker.patch(
        "app.core.lifespan.unified_shutdown",
        new=mocker.AsyncMock(side_effect=lambda: order.append("services")),
    )

    async with lifespan(FastAPI()):
        pass

    # The time a slow request held the process open counts against the one deadline.
    assert order == ["no new jobs", "work within 26.0s", "jobs", "services"]
    assert drain.call_args.kwargs["before_cut"] is lifespan_module.stop_starting_steps
    # The jobs it waits for are the ones the lifespan's own workers run.
    running = mocker.patch("app.core.lifespan.running_jobs", return_value={"a job"})
    assert drain.call_args.kwargs["also"]() == {"a job"}
    running.assert_called_once_with(stopped.call_args.args[0])


async def test_a_stop_request_leaves_new_jobs_to_the_next_process_while_requests_still_end(
    mocker: MockerFixture,
) -> None:
    """Regression: a stopping server kept taking jobs for the 30 s its open requests took, then cut them off."""
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker)
    stopping = asyncio.Event()
    mocker.patch("app.core.lifespan.shutdown_requested", return_value=stopping)
    pause = mocker.patch("app.core.lifespan.pause_queue_workers")
    start = mocker.patch("app.core.lifespan.start_queue_workers")

    async with lifespan(FastAPI()):
        await asyncio.sleep(0)
        pause.assert_not_called()
        assert "background_jobs_pause" in {task.get_name() for task in asyncio.all_tasks()}
        stopping.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        pause.assert_called_once_with(start.call_args.args[0])


async def test_services_ready_only_after_a_stop_request_start_no_jobs(
    mocker: MockerFixture,
) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    services_ready, stopping = asyncio.Event(), asyncio.Event()
    _boot_patches(mocker, services_ready)
    mocker.patch("app.core.lifespan.shutdown_requested", return_value=stopping)
    start = mocker.patch("app.core.lifespan.start_queue_workers")
    tap = mocker.patch("app.core.lifespan.start_dead_letter_tap")

    async with lifespan(FastAPI()):
        stopping.set()
        services_ready.set()
        await quiet()
        start.assert_not_called()
        tap.assert_not_called()


async def test_shutdown_before_the_services_are_ready_starts_no_jobs(
    mocker: MockerFixture,
) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker, asyncio.Event())
    start = mocker.patch("app.core.lifespan.start_queue_workers")

    async with lifespan(FastAPI()):
        pass
    await asyncio.sleep(0)

    start.assert_not_called()


async def test_jobs_that_fail_to_start_stop_the_process(mocker: MockerFixture) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker)
    mocker.patch(
        "app.core.lifespan.start_queue_workers", side_effect=RuntimeError("redis unreachable")
    )
    raised = mocker.patch("app.core.lifespan.signal.raise_signal")

    async with lifespan(FastAPI()):
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        raised.assert_called_once_with(signal.SIGTERM)


async def test_every_job_start_and_stop_shares_the_one_registry_the_lifespan_owns(
    mocker: MockerFixture,
) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker)
    tap_start = mocker.patch("app.core.lifespan.start_dead_letter_tap")
    workers_start = mocker.patch("app.core.lifespan.start_queue_workers")
    workers_stop = mocker.patch("app.core.lifespan.stop_queue_workers", new=mocker.AsyncMock())
    tap_stop = mocker.patch("app.core.lifespan.stop_dead_letter_tap", new=mocker.AsyncMock())

    async with lifespan(FastAPI()):
        await asyncio.sleep(0)

    registry = tap_start.call_args.args[0]
    assert isinstance(registry, dict)
    assert workers_start.call_args.args[0] is registry
    assert workers_stop.call_args.args[0] is registry
    assert tap_stop.call_args.args[0] is registry


async def test_the_jobs_starter_is_a_named_background_task(mocker: MockerFixture) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker)
    spawn = mocker.spy(lifespan_module, "spawn_background_task")

    async with lifespan(FastAPI()):
        pass

    assert spawn.call_args.kwargs["name"] == "background_jobs_start"


async def test_shutdown_cancels_a_jobs_starter_still_waiting_for_the_services(
    mocker: MockerFixture,
) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker, asyncio.Event())
    spawn = mocker.spy(lifespan_module, "spawn_background_task")

    async with lifespan(FastAPI()):
        await asyncio.sleep(0)

    assert spawn.spy_return.cancelled()


async def test_a_failed_boot_still_stops_the_jobs_it_never_started(mocker: MockerFixture) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    _boot_patches(mocker)
    mocker.patch(
        "app.core.lifespan.unified_startup",
        new=mocker.AsyncMock(side_effect=RuntimeError("postgres unreachable")),
    )
    workers_stop = mocker.patch("app.core.lifespan.stop_queue_workers", new=mocker.AsyncMock())
    tap_stop = mocker.patch("app.core.lifespan.stop_dead_letter_tap", new=mocker.AsyncMock())

    with pytest.raises(RuntimeError, match="Startup failed"):
        async with lifespan(FastAPI()):
            pass

    workers_stop.assert_awaited_once()
    tap_stop.assert_awaited_once()


async def test_maintenance_mode_starts_and_stops_nothing(mocker: MockerFixture) -> None:
    """Regression for #2226: startup wrote to the databases the cutover was copying."""
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    mocker.patch("app.core.lifespan.settings.MAINTENANCE_MODE", True)
    _boot_patches(mocker)
    startup = mocker.patch("app.core.lifespan.unified_startup", new=mocker.AsyncMock())
    workers_start = mocker.patch("app.core.lifespan.start_queue_workers")
    tap_start = mocker.patch("app.core.lifespan.start_dead_letter_tap")
    revoke_start = mocker.patch("app.core.lifespan.device_revoke_listener.start")
    shutdown = mocker.patch("app.core.lifespan.unified_shutdown", new=mocker.AsyncMock())
    log_warning = mocker.patch("app.core.lifespan.log.warning")

    async with lifespan(FastAPI()):
        await asyncio.sleep(0)

    startup.assert_not_awaited()
    workers_start.assert_not_called()
    tap_start.assert_not_called()
    revoke_start.assert_not_called()
    shutdown.assert_not_awaited()
    assert "background jobs held" in log_warning.call_args.args[0]


async def test_background_work_off_serves_but_starts_no_jobs_and_says_so(
    mocker: MockerFixture,
) -> None:
    _set_posthog(mocker, None, None, DeploymentKind.SELFHOST)
    mocker.patch("app.core.lifespan.settings.background_work_enabled", False)
    _boot_patches(mocker)
    startup = mocker.patch("app.core.lifespan.unified_startup", new=mocker.AsyncMock())
    startup.return_value = _ready()
    workers_start = mocker.patch("app.core.lifespan.start_queue_workers")
    tap_start = mocker.patch("app.core.lifespan.start_dead_letter_tap")
    spawn = mocker.spy(lifespan_module, "spawn_background_task")
    log_warning = mocker.patch("app.core.lifespan.log.warning")

    async with lifespan(FastAPI()):
        await asyncio.sleep(0)

    startup.assert_awaited_once()
    spawn.assert_not_called()
    workers_start.assert_not_called()
    tap_start.assert_not_called()
    assert "BACKGROUND_WORK is off" in log_warning.call_args.args[0]


@pytest.mark.parametrize(
    ("maintenance", "background", "expected"),
    [(True, True, False), (False, False, False), (False, True, True)],
)
def test_background_work_runs_only_when_the_setting_is_on_and_maintenance_is_off(
    monkeypatch: pytest.MonkeyPatch, maintenance: bool, background: bool, expected: bool
) -> None:
    monkeypatch.setattr(settings, "MAINTENANCE_MODE", maintenance)
    monkeypatch.setattr(settings, "BACKGROUND_WORK", background)

    assert settings.background_work_enabled is expected
