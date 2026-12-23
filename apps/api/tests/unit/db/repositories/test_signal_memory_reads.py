"""The reads signal memory orders itself: Postgres promises no order a query does not name."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from app.db.repositories.postgres_base import ASCENDING
from app.db.repositories.signal_memory import SignalMemoryRepository
from tests.helpers import last_await

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


async def test_rows_gone_since_are_asked_for_oldest_going_first() -> None:
    """Regression: the order came from whichever index the planner picked, which it may change."""
    repo = SignalMemoryRepository()

    with patch.object(repo, "_find", AsyncMock(return_value=[])) as find:
        await repo.find_gone_since(USER_ID, datetime(2026, 12, 18, tzinfo=UTC))

    assert last_await(find).kwargs["sort"] == [("gone_at", ASCENDING)]
