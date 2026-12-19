"""The cron task that re-verifies stale integration rows."""

from unittest.mock import AsyncMock, patch

from app.workers.tasks.integration_reconcile_tasks import reconcile_integrations


async def test_the_reconcile_reports_how_many_rows_it_verified() -> None:
    with patch(
        "app.workers.tasks.integration_reconcile_tasks.reconcile_stale_integrations",
        AsyncMock(return_value=3),
    ):
        assert await reconcile_integrations({}) == "verified 3 integration rows"
