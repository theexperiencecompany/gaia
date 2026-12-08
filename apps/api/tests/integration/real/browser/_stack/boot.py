"""How the browser stack's API process boots: its services, as production starts them.

This is unified_startup's eager half: providers registered, Mongo and Redis
verified, the outbound bot queues declared. What it leaves out is the strict
auto-initialisation of every provider, because two of those cannot run
hermetically: the triggers store embeds through Google's API over the network,
and startup validation needs a seeded plans collection. Neither is on a browser
task's path, and every provider the path does use still initialises lazily on
first use, as in production. The one seam it swaps is the sandbox browser cells
run in: this machine's processes instead of E2B (sandbox.py).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
import pytest
import uvicorn

from app.core.app_factory import create_app
from app.core.provider_registration import boot_process
from app.db.rabbitmq import declare_outbound_topology_on_startup
from app.db.redis import redis_cache
from app.helpers.lifespan_helpers import init_mongodb_async
from app.services.browser import sandbox_runner
from app.services.conversation.composition import build_runtime_ports
from app.services.conversation.runtime import install_runtime_ports
from tests.integration.real.browser._stack.sandbox import acquire_host_sandbox


async def start_app_services() -> None:
    """Register the providers, bring up the stores a browser task runs on, and install the conversation runtime."""
    boot_process()
    await init_mongodb_async()
    await redis_cache.verify_connection()
    await declare_outbound_topology_on_startup()
    install_runtime_ports(build_runtime_ports())
    pytest.MonkeyPatch().setattr(sandbox_runner, "acquire_sandbox", acquire_host_sandbox)


@asynccontextmanager
async def _api_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await start_app_services()
    yield


def serve_api(port: int) -> None:
    """Serve the production app and middleware on port, booted by the stack's lifespan."""
    app = create_app()
    app.router.lifespan_context = _api_lifespan
    uvicorn.run(app, host="127.0.0.1", port=port, log_config=None)
