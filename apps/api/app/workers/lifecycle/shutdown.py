"""ARQ worker shutdown functionality."""

import asyncio
from collections.abc import MutableMapping

from app.constants.log_tags import LogTag
from app.constants.startup import WORKER_STARTUP_TIME_CTX_KEY
from app.core.provider_registration import unified_shutdown
from app.core.runtime_config_subscriber import stop_runtime_config_subscriber
from app.services.conversation.composition import drain_conversation_steps
from app.services.delivery_alerts.dead_letter_tap import stop_dead_letter_tap
from app.services.device.up_listener import stop_up_listener
from app.services.render.chromium import close_chromium
from app.utils.browser_reaper import stop_browser_reaper
from app.utils.crawl_obscura import shutdown_crawl_obscura
from app.workers.queue_workers import stop_queue_workers
from shared.py.wide_events import log, log_context


async def shutdown(ctx: MutableMapping[str, object]) -> None:
    """ARQ worker shutdown function with proper cleanup.

    Own boundary for the same reason as startup: ARQ provides none, so a
    cleanup that hangs or raises would otherwise leave no event behind.
    """
    async with log_context("worker_shutdown", component="arq_lifecycle"):
        log.info(f"{LogTag.WORKER} ARQ worker shutting down...")

        # First: its jobs' cancel paths still need the services torn down below.
        await stop_queue_workers(ctx)
        # Running conversation steps settle while Postgres and Redis are still up; none start.
        await drain_conversation_steps()

        await stop_dead_letter_tap(ctx)
        await stop_browser_reaper()
        await shutdown_crawl_obscura()
        await close_chromium()

        # Stop the per-pod up-listener the warm-connect path relies on (started
        # in worker startup). Symmetric with core/lifespan on the API side.
        await stop_up_listener()

        # Apply provider-credential updates published by the API pod (and any
        # other worker) until it stops.
        await stop_runtime_config_subscriber()

        # Use unified shutdown function - handles context-aware service cleanup
        await unified_shutdown("arq_worker")

        # Show runtime statistics
        startup_time = ctx.get(WORKER_STARTUP_TIME_CTX_KEY)
        if isinstance(startup_time, float):
            runtime = asyncio.get_event_loop().time() - startup_time
            log.set(runtime_s=round(runtime, 2))
            log.info(f"{LogTag.WORKER} ARQ worker runtime recorded", runtime_s=round(runtime, 2))
