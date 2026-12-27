"""The HTTP client for OpenAI's API, whose connection stays open from one turn of a chat to the next."""

import socket
from typing import Final, TypeAlias

import httpx

from app.constants.llm import OPENAI_DEAD_PEER_SECONDS, OPENAI_IDLE_CONNECTION_SECONDS

_SocketOption: TypeAlias = tuple[int, int, int]

_LIMITS: Final = httpx.Limits(
    max_connections=1000,
    max_keepalive_connections=100,
    keepalive_expiry=OPENAI_IDLE_CONNECTION_SECONDS,
)


def _socket_options() -> list[_SocketOption]:
    """Return the options that make the system notice a peer that vanished while the connection was idle."""
    options: list[_SocketOption] = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)]
    # Linux only: sent data nobody acknowledges fails the connection, instead of hanging the turn.
    if (user_timeout := getattr(socket, "TCP_USER_TIMEOUT", None)) is not None:
        options.append((socket.IPPROTO_TCP, user_timeout, OPENAI_DEAD_PEER_SECONDS * 1000))
    return options


def openai_http_client(
    *, timeout: float | None = None, headers: dict[str, str] | None = None
) -> httpx.AsyncClient:
    """Build a client that keeps its connection through the pauses of a conversation.

    httpx drops one after 5 idle seconds, so nearly every turn opened a new one: first words
    came 0.25 s later (0.74 s against 0.49 s, gpt-5.6-luna, 2026-12-27).
    """
    return httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(limits=_LIMITS, socket_options=_socket_options()),
        timeout=timeout,
        headers=headers,
    )
