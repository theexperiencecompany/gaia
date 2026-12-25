"""An ASGI app served on a real loopback port inside the test process, for the stack's own local servers."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from starlette.types import ASGIApp
import uvicorn

from tests._harness.waits import until
from tests.integration.real.browser._stack.tls import FixtureTls

#: How long a local server gets to bind its port before the stack gives up on it.
_START_SECONDS = 30.0
_STOP_GRACE_SECONDS = 5


@dataclass
class LocalServer:
    """One uvicorn server on 127.0.0.1:port, running as a task on the current loop."""

    name: str
    port: int
    server: uvicorn.Server
    task: asyncio.Task[None]

    async def stop(self) -> None:
        self.server.should_exit = True
        await self.task


async def serve_locally(
    name: str, app: ASGIApp, port: int, tls: FixtureTls | None = None
) -> LocalServer:
    """Start app on port (over TLS when given) and return once it accepts connections; raise if it exits or never binds."""
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        # A request a test left open (a page that never answers) must not hold shutdown.
        timeout_graceful_shutdown=_STOP_GRACE_SECONDS,
        ssl_certfile=str(tls.chain_file) if tls else None,
        ssl_keyfile=str(tls.key_file) if tls else None,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())

    def serving() -> bool:
        if task.done():
            task.result()
            raise RuntimeError(f"{name} on port {port} exited before it started serving")
        return server.started

    try:
        await until(serving, f"{name} serving on port {port}", within=_START_SECONDS)
    except AssertionError:
        task.cancel()
        raise
    return LocalServer(name=name, port=port, server=server, task=task)
