"""Smoke tests for the FastAPI entry point (app.main).

app.main constructs the real app at import time; under the root conftest's
hermetic mocks that is safe (the same path the client fixture uses). Route
registration resolves lazily at request time in FastAPI 0.139, so the
registration assertion dispatches a real request instead of inspecting
app.routes. app.main.py was at 0% coverage.
"""

from collections.abc import Iterator
from unittest.mock import patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from app.load_on_use import interpreter


@pytest.fixture(autouse=True)
def imports_load_up_front_again() -> Iterator[None]:
    """Undo what importing app.main did to this process: every later import would wait for its first use."""
    yield
    interpreter.set_lazy_imports("normal")
    interpreter.set_lazy_imports_filter(None)


def test_app_main_constructs_the_app() -> None:
    from app.main import app

    assert isinstance(app, FastAPI)


async def test_health_route_serves_requests() -> None:
    from app.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 200


async def test_health_never_counts_against_the_rate_limit_store() -> None:
    """Probes bypass the limiter, so a dead counter store cannot take /health down."""
    from app.main import app

    transport = ASGITransport(app=app)
    with patch(
        "app.api.v1.middleware.rate_limiter._hit",
        side_effect=ConnectionError("no redis in the hermetic run"),
    ) as hit:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")

    assert response.status_code == 200
    hit.assert_not_called()
