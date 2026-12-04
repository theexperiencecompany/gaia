"""A scenario waiting on a conversation that still answers fails on its own wait, never on an HTTP timeout.

The bot's settle answers only once every conversation it follows is idle, so a run
still going when a scenario gives up used to surface as httpx.ReadTimeout, with no
log tail and no word of which conversation it was.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from tests.helpers import pick_free_port
from tests.integration.real.browser._stack import stack as stack_module
from tests.integration.real.browser._stack.bot import SimBot
from tests.integration.real.browser._stack.local_server import serve_locally
from tests.integration.real.browser._stack.progress import Progress
from tests.integration.real.browser._stack.stack import BrowserStack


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


async def test_a_run_that_takes_the_lock_while_the_bot_is_still_answering_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytestconfig: pytest.Config
) -> None:
    stack = BrowserStack(tmp_path, Progress(pytestconfig))
    held: list[str] = []

    async def lock_holder(conversation_id: str) -> str | None:
        return held[0] if held else None

    async def no_open_work(conversation_id: str) -> set[str]:
        return set()

    async def still_answering(timeout: float) -> bool:
        # Comms hands the work over while the bot answers its first reply.
        held.append("stream:task")
        await asyncio.sleep(timeout)
        return False

    monkeypatch.setattr(stack_module, "get_lock_holder", lock_holder)
    monkeypatch.setattr(stack, "_open_work", no_open_work)
    monkeypatch.setattr(stack.bot, "drained", still_answering)
    monkeypatch.setattr(stack, "logs", lambda: "")

    with pytest.raises(AssertionError, match="the busy lock, held by stream:task"):
        await stack.settled("conversation", timeout=4.0)
