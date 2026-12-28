"""How the browser stack's API process boots: its services, as production starts them.

This is unified_startup's eager half: providers registered, Redis
verified, the outbound bot queues declared. What it leaves out is the strict
auto-initialisation of every provider, because two of those cannot run
hermetically: the triggers store embeds through Google's API over the network,
and startup validation needs a seeded plans collection. Neither is on a browser
task's path, and every provider the path does use still initialises lazily on
first use, as in production. The one seam it swaps is the sandbox browser cells
run in: this machine's processes instead of E2B (sandbox.py).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from arq.worker import Worker, func
from fastapi import FastAPI
import pytest
import uvicorn

from app.constants.notifications import TELL_TASK
from app.constants.timeline import Kind
from app.core.app_factory import create_app
from app.core.provider_registration import boot_process
from app.db.rabbitmq import declare_outbound_topology_on_startup
from app.db.redis import redis_cache
from app.services.browser import sandbox_runner
from app.services.conversation.composition import build_runtime_ports
from app.services.conversation.runtime import install_runtime_ports
from app.services.timeline.job import Work
from app.utils.redis_utils import RedisPoolManager
from app.workers.task_envelope import arq_task
from app.workers.tasks.tell_tasks import tell_user_job
from tests.integration.real.browser._stack.sandbox import acquire_host_sandbox


async def start_app_services() -> None:
    """Register the providers, bring up the stores a browser task runs on, and install the conversation runtime."""
    boot_process()

    await redis_cache.verify_connection()
    await declare_outbound_topology_on_startup()
    install_runtime_ports(build_runtime_ports())
    pytest.MonkeyPatch().setattr(sandbox_runner, "acquire_sandbox", acquire_host_sandbox)


_TOLD = Work(Kind.RESULT_TOLD, proof=(Kind.MESSAGE_SENT, Kind.NOTIFICATION_SENT))


@asynccontextmanager
async def _api_lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    await start_app_services()
    # Only the job that writes and sends a message the chat shows: the app's own worker also runs every cron.
    worker = Worker(
        functions=[func(arq_task(tell_user_job, timeline=_TOLD), name=TELL_TASK)],
        redis_pool=await RedisPoolManager.get_pool(),
        handle_signals=False,
        poll_delay=0.1,
    )
    running = asyncio.create_task(worker.async_run())
    try:
        yield
    finally:
        # Closing cancels the jobs still running and settles them, so teardown stays inside the stack's grace.
        await worker.close()
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


def serve_api(port: int) -> None:
    """Serve the production app and middleware on port, booted by the stack's lifespan."""
    app = create_app()
    app.router.lifespan_context = _api_lifespan
    uvicorn.run(app, host="127.0.0.1", port=port, log_config=None)
