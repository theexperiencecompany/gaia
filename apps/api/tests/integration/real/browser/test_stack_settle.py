"""A scenario waiting on a conversation that still answers fails on its own wait, never on an HTTP timeout.

The bot's settle answers only once every conversation it follows is idle, so a run
still going when a scenario gives up used to surface as httpx.ReadTimeout, with no
log tail and no word of which conversation it was.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from tests.helpers import pick_free_port
from tests.integration.real.browser._stack.bot import SimBot
from tests.integration.real.browser._stack.local_server import serve_locally


async def test_a_conversation_still_answering_at_the_wait_s_end_is_not_drained(
    tmp_path: Path,
) -> None:
    bot = SimBot(
        api_url="http://127.0.0.1:1",
        frontend_url="http://127.0.0.1:1",
        bot_key="key",
        rabbitmq_url="amqp://127.0.0.1:1",
        log_dir=tmp_path,
    )
    bot.control_port = pick_free_port()
    answered = asyncio.Event()

    async def still_answering(request: Request) -> Response:
        await answered.wait()
        return Response()

    app = Starlette(routes=[Route("/settle", still_answering, methods=["POST"])])
    server = await serve_locally("bot control", app, bot.control_port)
    try:
        assert await bot.drained(0.5) is False
    finally:
        answered.set()
        await server.stop()
