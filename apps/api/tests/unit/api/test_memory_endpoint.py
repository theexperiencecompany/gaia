"""Endpoint tests for /api/v1/memory.

Covers the MAX_PAGE_NUMBER page bound on the memory list endpoint and the
happy path with the memory engine faked.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException
from httpx import AsyncClient
import pytest
import time_machine

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.api.v1.endpoints.memory import _require_user_id
from app.constants.general import MAX_PAGE_NUMBER
from app.models.memory_models import (
    MemoryEpisodesResponse,
    MemoryListResponse,
    MemorySearchResult,
)
from app.models.user_models import AuthenticatedUser
from app.utils.log_identifiers import user_text_shape
from shared.py.analytics import UserId
from shared.py.analytics.catalog.memory import MemoryCleared, MemoryItemDeleted
from shared.py.wide_events import MemoryContext, UserContext
from tests.conftest import FAKE_USER

MEMORY_ENDPOINT = "app.api.v1.endpoints.memory"
ANALYTICS_PATCH = "app.api.v1.endpoints.memory.capture"


@pytest.fixture(autouse=True)
def _noop_analytics():
    """Neutralize capture for every test in this module.

    The test app runs a no-op lifespan, so the PostHog provider is never
    registered; a bare capture call would raise KeyError on the
    missing provider. Tests that assert on captures patch the call site again
    and assert on their own mock.
    """
    with patch(ANALYTICS_PATCH):
        yield


class TestRequireUserId:
    """_require_user_id: extract the user id or fail the request."""

    def test_returns_user_id_when_present(self) -> None:
        assert _require_user_id(AuthenticatedUser(user_id="u-1")) == "u-1"

    def test_missing_user_id_raises_400(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            _require_user_id(AuthenticatedUser(user_id=""))
        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "User ID not found"


class TestListMemories:
    """GET /api/v1/memory."""

    async def test_page_over_max_returns_422(self, client: AsyncClient) -> None:
        resp = await client.get(f"/api/v1/memory?page={MAX_PAGE_NUMBER + 1}")

        assert resp.status_code == 422

    async def test_list_returns_memories(self, client: AsyncClient) -> None:
        page = MemoryListResponse(memories=[], page=1, page_size=20, total_count=0)
        with patch(
            f"{MEMORY_ENDPOINT}.memory_engine.list_memories",
            new_callable=AsyncMock,
            return_value=page,
        ) as list_memories:
            resp = await client.get("/api/v1/memory?page=1&page_size=20")

        assert resp.status_code == 200
        body = resp.json()
        assert body["memories"] == []
        assert body["page"] == 1
        list_memories.assert_awaited_once_with(
            "507f1f77bcf86cd799439011", page=1, page_size=20, category=None
        )


class TestMemoryEpisodes:
    """GET /api/v1/memory/episodes."""

    async def test_default_range_ends_on_the_users_today_not_utcs(
        self, client: AsyncClient, test_app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kolkata = FAKE_USER.model_copy(update={"timezone": "Asia/Kolkata"})
        dependency: Callable[..., object] = get_current_user
        monkeypatch.setitem(test_app.dependency_overrides, dependency, lambda: kolkata)
        with (
            time_machine.travel(datetime(2026, 6, 14, 20, 0, tzinfo=UTC), tick=False),
            patch(
                f"{MEMORY_ENDPOINT}.memory_engine.get_episodes",
                new_callable=AsyncMock,
                return_value=MemoryEpisodesResponse(),
            ) as get_episodes,
        ):
            resp = await client.get("/api/v1/memory/episodes")

        assert resp.status_code == 200
        get_episodes.assert_awaited_once_with(
            FAKE_USER.user_id, date(2026, 6, 2), date(2026, 6, 15)
        )


class TestSearchMemories:
    """GET /api/v1/memory/search."""

    async def test_search_logs_the_query_shape_and_never_its_words(
        self, client: AsyncClient
    ) -> None:
        with (
            patch(
                f"{MEMORY_ENDPOINT}.memory_engine.recall",
                new_callable=AsyncMock,
                return_value=MemorySearchResult(),
            ) as recall,
            patch(f"{MEMORY_ENDPOINT}.log") as log,
        ):
            resp = await client.get("/api/v1/memory/search?q=my%20divorce%20papers&limit=7")

        assert resp.status_code == 200
        recall.assert_awaited_once_with(
            "507f1f77bcf86cd799439011",
            "my divorce papers",
            limit=7,
            include_graph_expansion=False,
        )
        log.set.assert_any_call(
            user=UserContext(id="507f1f77bcf86cd799439011"),
            memory=MemoryContext(operation="recall", query=user_text_shape("my divorce papers")),
        )


class TestMemoryAnalytics:
    """Analytics captures on memory mutation endpoints."""

    async def test_delete_memory_captures_item_deleted(self, client: AsyncClient) -> None:
        with (
            patch(
                f"{MEMORY_ENDPOINT}.memory_engine.forget_memory",
                new_callable=AsyncMock,
                return_value=True,
            ) as forget,
            patch(ANALYTICS_PATCH) as mock_capture,
        ):
            resp = await client.delete("/api/v1/memory/507f1f77-bcf8-6cd7-9943-9011aaaaaaaa")

        assert resp.status_code == 200
        forget.assert_awaited_once_with(FAKE_USER.user_id, "507f1f77-bcf8-6cd7-9943-9011aaaaaaaa")
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            MemoryItemDeleted(memory_id="507f1f77-bcf8-6cd7-9943-9011aaaaaaaa"),
        )

    async def test_clear_all_captures_memory_cleared(self, client: AsyncClient) -> None:
        with (
            patch(
                f"{MEMORY_ENDPOINT}.memory_engine.delete_all",
                new_callable=AsyncMock,
                return_value=12,
            ),
            patch(ANALYTICS_PATCH) as mock_capture,
        ):
            resp = await client.delete("/api/v1/memory")

        assert resp.status_code == 200
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id), MemoryCleared(deleted_count=12)
        )
