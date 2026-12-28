"""Regression: a browser stack gave its Chrome and Obscura hosts one port, so one died and the other answered for both."""

from __future__ import annotations

import socket
from typing import override

import pytest

from tests import helpers


def test_a_port_the_system_offers_twice_is_handed_out_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    offered = iter([40001, 40001, 40002])

    class OfferedPort(socket.socket):
        @override
        def bind(self, address: object) -> None:
            """Take no real port: the system offer is scripted."""

        @override
        def getsockname(self) -> tuple[str, int]:
            return ("127.0.0.1", next(offered))

    monkeypatch.setattr(socket, "socket", OfferedPort)

    assert [helpers.pick_free_port(), helpers.pick_free_port()] == [40001, 40002]
