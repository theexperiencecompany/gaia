"""Canonical endpoint test — copy into tests/unit/api/, rename, adapt.

The root client fixture (ASGITransport against the test app, auth dependency overridden), the
service mocked where the endpoint calls it, and asserts on status code + response body only.
The 401 path uses unauthed_client (auth dependency popped).
"""

from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest
from tests.conftest import FAKE_USER

from app.services.tasks.errors import task_not_found

API = "/api/v1"


@pytest.mark.unit
class TestDeleteTask:
    async def test_returns_no_content(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.tasks.writing.delete_task", new_callable=AsyncMock
        ) as delete:
            resp = await client.delete(f"{API}/tasks/abc123")
        assert resp.status_code == 204
        delete.assert_awaited_once_with(FAKE_USER.user_id, "abc123")

    async def test_returns_404_when_it_is_not_theirs(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.tasks.writing.delete_task",
            new_callable=AsyncMock,
            side_effect=task_not_found("abc123"),
        ):
            resp = await client.delete(f"{API}/tasks/abc123")
        assert resp.status_code == 404

    async def test_returns_401_without_auth(self, unauthed_client: AsyncClient) -> None:
        resp = await unauthed_client.delete(f"{API}/tasks/abc123")
        assert resp.status_code == 401
