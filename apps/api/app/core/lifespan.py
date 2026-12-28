import asyncio
from collections.abc import AsyncGenerator, MutableMapping
from contextlib import asynccontextmanager
import signal
from typing import cast

from fastapi import FastAPI
from posthog import Posthog

from app.agents.llm.metrics import create_llm_series
from app.api.mcp_server import running_mcp_sessions
from app.api.v1.middleware.internal_caller_metrics import create_internal_caller_series
from app.config.settings import settings
from app.constants.analytics import POSTHOG_PROVIDER_KEY
from app.constants.log_tags import LogTag
from app.core.lazy_loader import providers
from app.core.provider_registration import (
    unified_shutdown,
    unified_startup,
)
from app.core.runtime_config_subscriber import runtime_config_listener
from app.core.shutdown_signal import (
    install_shutdown_signal,
    remove_shutdown_signal,
    seconds_since_shutdown_request,
    shutdown_requested,
)
from app.memory.metrics import create_memory_job_series
from app.services.account_deletion.metrics import create_erasure_series
from app.services.briefing.metrics import create_brief_run_series
from app.services.briefing.scouts.metrics import create_alerted_scout_series
from app.services.composio.webhook_metrics import create_composio_webhook_series
from app.services.connectors.limits import create_connector_runner_series
from app.services.conversation.composition import (
    build_runtime_ports,
    stop_starting_steps,
)
from app.services.conversation.metrics import create_tell_series
from app.services.conversation.runtime import install_runtime_ports
from app.services.conversation.stream_metrics import create_events_stream_series
from app.services.delivery_alerts.dead_letter_tap import (
    start_dead_letter_tap,
    stop_dead_letter_tap,
)
from app.services.device.revoke_listener import device_revoke_listener
from app.services.device.up_listener import device_up_listener
from app.services.latency_metrics import create_chat_turn_series
from app.services.links.metrics import create_link_mint_series
from app.services.oauth.metrics import create_oauth_callback_series
from app.services.outbox.metrics import create_outbox_series
from app.services.payments.webhook_metrics import create_payment_webhook_series
from app.services.render.chromium import close_chromium
from app.services.scheduler_metrics import create_scheduled_task_series
from app.services.workflow.playbook.metrics import create_alerted_series
from app.utils.background_tasks import IfCut, drain_background_tasks, spawn_background_task
from app.utils.browser_reaper import start_browser_reaper, stop_browser_reaper
from app.utils.context_utils import _CONTEXT_EXECUTOR
from app.utils.crawl_obscura import shutdown_crawl_obscura
from app.worker import build_main_worker
from app.workers.brief_workers import build_brief_worker, build_scout_worker
from app.workers.composio_webhook_worker import build_composio_webhook_worker
from app.workers.queue_workers import (
    pause_queue_workers,
    running_jobs,
    start_queue_workers,
    stop_queue_workers,
)
from shared.py.wide_events import log, log_context


async def _start_background_jobs(
    services_ready: asyncio.Event, background_jobs: MutableMapping[str, object]
) -> None:
    """Once the required services are up, start the dead-letter tap and a queue worker per ARQ queue."""
    await services_ready.wait()
    if shutdown_requested().is_set():
        # Asked to stop before it was ready: its jobs are the next process's.
        return
    start_dead_letter_tap(background_jobs)
    start_queue_workers(
        background_jobs,
        (
            build_main_worker,
            build_brief_worker,
            build_scout_worker,
            build_composio_webhook_worker,
        ),
    )


async def _pause_jobs_at_stop_request(background_jobs: MutableMapping[str, object]) -> None:
    """Leave new jobs to the next process from the stop request on, not from when the last request ends."""
    await shutdown_requested().wait()
    pause_queue_workers(background_jobs)


async def _finish_running_work(
    jobs_starter: asyncio.Task[None] | None, background_jobs: MutableMapping[str, object]
) -> None:
    """Let everything this process runs finish or hand itself on, cut off what is left, then stop the workers.

    One deadline for all of it, as jobs, steps and runs wait on each other. The workers and the
    tap outlive the wait: a running job still renews its claim and can be aborted.
    """
    if jobs_starter is not None:
        jobs_starter.cancel()
        await asyncio.wait({jobs_starter})
    pause_queue_workers(background_jobs)
    await drain_background_tasks(
        settings.SHUTDOWN_DRAIN_SECONDS - seconds_since_shutdown_request(),
        also=lambda: running_jobs(background_jobs),
        before_cut=stop_starting_steps,
    )
    await stop_queue_workers(background_jobs)
    await stop_dead_letter_tap(background_jobs)


def _create_alerted_series() -> None:
    """Create every series an alert reads at zero, so an alert on a rate has a baseline from boot."""
    create_link_mint_series()
    create_tell_series()
    create_outbox_series()
    create_erasure_series()
    create_internal_caller_series()
    create_chat_turn_series()
    create_events_stream_series()
    create_llm_series()
    create_connector_runner_series()
    create_scheduled_task_series()
    create_memory_job_series()
    create_payment_webhook_series()
    create_oauth_callback_series()
    create_composio_webhook_series()
    create_alerted_series()
    create_brief_run_series()
    create_alerted_scout_series()


def _stop_process_if_jobs_failed_to_start(task: asyncio.Task[None]) -> None:
    """Stop the process when the background jobs could not start, so it never serves without them."""
    if task.cancelled() or task.exception() is None:
        return
    log.error(f"{LogTag.WORKER} Background jobs failed to start; stopping the process")
    signal.raise_signal(signal.SIGTERM)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application lifespan with lazy providers, handling startup and shutdown.

    Boot runs in its own boundary so a failed start is one queryable api_startup
    event; the boundary covers startup only, not the yield, or the pod would
    emit a single event at exit.
    """
    if settings.MAINTENANCE_MODE:
        # The middleware answers every request without a service, and the cutover is
        # copying the databases: start nothing that could connect to or write them.
        log.warning(
            f"{LogTag.STARTUP} Maintenance mode: startup skipped, no database touched, "
            "background jobs held; queued jobs stay in Redis until the next boot without it"
        )
        yield
        return
    posthog_client: Posthog | None = None
    # Holds the background job runners started below, for shutdown to stop.
    background_jobs: MutableMapping[str, object] = {}
    jobs_starter: asyncio.Task[None] | None = None
    try:
        async with log_context("api_startup", component="lifespan"):
            if not settings.POSTHOG_PROJECT_TOKEN or not settings.POSTHOG_HOST:
                missing_var = (
                    "POSTHOG_PROJECT_TOKEN"
                    if not settings.POSTHOG_PROJECT_TOKEN
                    else "POSTHOG_HOST"
                )
                # Never block boot: the SILENT loader no-ops captures. Analytics off
                # is only a fault where GAIA Cloud's product analytics are expected.
                log_missing = log.error if settings.deployment.product_analytics else log.info
                log_missing(
                    f"{LogTag.STARTUP} PostHog not configured — analytics captures will no-op",
                    missing_var=missing_var,
                )
            install_shutdown_signal()
            services_ready = await unified_startup()
            install_runtime_ports(build_runtime_ports())
            if settings.POSTHOG_PROJECT_TOKEN and settings.POSTHOG_HOST:
                posthog_client = cast("Posthog | None", providers.get(POSTHOG_PROVIDER_KEY))
            start_browser_reaper()
            device_revoke_listener.start()
            device_up_listener.start()
            runtime_config_listener.start()
            _create_alerted_series()
            # Last: jobs run on everything above. On a non-blocking boot they wait
            # for the background init to bring the required services up.
            if settings.background_work_enabled:
                spawn_background_task(
                    _pause_jobs_at_stop_request(background_jobs),
                    name="background_jobs_pause",
                    if_cut=IfCut.ENDLESS,
                )
                jobs_starter = spawn_background_task(
                    _start_background_jobs(services_ready, background_jobs),
                    name="background_jobs_start",
                    on_done=_stop_process_if_jobs_failed_to_start,
                    if_cut=IfCut.LOST,
                )
            else:
                log.warning(
                    f"{LogTag.STARTUP} BACKGROUND_WORK is off: no queue workers, crons, "
                    "dead-letter tap or boot-time scheduling; serving requests only"
                )
        async with running_mcp_sessions(app):
            yield

    except Exception as e:
        raise RuntimeError("Startup failed") from e

    finally:
        # First: running work, and the cleanup of what is cut off, needs the services torn down below.
        await _finish_running_work(jobs_starter, background_jobs)
        remove_shutdown_signal()
        await device_up_listener.stop()
        await device_revoke_listener.stop()
        await runtime_config_listener.stop()
        await stop_browser_reaper()
        await shutdown_crawl_obscura()
        await close_chromium()
        if posthog_client is not None:
            # shutdown(), not flush(): flush() only flushes the queue, leaving the
            # consumer threads and feature-flag poller running; an atexit hook
            # fires too late for a reload where the process lives on.
            posthog_client.shutdown()
        await unified_shutdown()
        _CONTEXT_EXECUTOR.shutdown(wait=False)
