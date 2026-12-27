"""The connection to OpenAI outlives a pause between two turns."""

import asyncio
import time

import pytest

from app.utils.openai_http import openai_http_client

_REPLY = b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\nok"


@pytest.mark.parametrize(
    ("pause", "connections"), [(60.0, 1), (600.0, 2)], ids=["a-minute", "ten-minutes"]
)
async def test_a_turn_after_a_pause_reuses_the_open_connection(
    monkeypatch: pytest.MonkeyPatch, pause: float, connections: int
) -> None:
    opened = 0

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal opened
        opened += 1
        try:
            while await reader.readuntil(b"\r\n\r\n"):
                writer.write(_REPLY)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError):
            writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    now = time.monotonic
    async with server, openai_http_client() as client:
        await client.get(url)
        monkeypatch.setattr(time, "monotonic", lambda: now() + pause)
        await client.get(url)
        monkeypatch.undo()

    assert opened == connections
