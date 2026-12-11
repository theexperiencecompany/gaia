"""Unit tests for the hourly MCP OAuth grant renewal ARQ tasks."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.mcp import RENEW_MCP_GRANT_TASK
from app.services.mcp.mcp_token_store import DueGrant
from app.workers.tasks import mcp_grant_tasks
from shared.py.wide_events import log

_MOD = "app.workers.tasks.mcp_grant_tasks"
_CONFIG = MagicMock(name="mcp_config")


def _due(*pairs: tuple[str, str]) -> AsyncMock:
    return AsyncMock(return_value=[DueGrant(user_id=u, integration_id=i) for u, i in pairs])


@pytest.mark.unit
class TestRenewMcpGrants:
    async def test_each_due_grant_is_queued_as_its_own_deduped_job(self):
        pool = MagicMock()
        enqueue = AsyncMock(return_value=MagicMock())
        with (
            patch(f"{_MOD}.grants_due_for_renewal", _due(("u1", "posthog"), ("u2", "context7"))),
            patch(f"{_MOD}.RedisPoolManager.get_pool", AsyncMock(return_value=pool)),
            patch(f"{_MOD}.enqueue_worker_job", enqueue),
        ):
            summary = await mcp_grant_tasks.renew_mcp_grants({})

        assert [(c.args, c.kwargs) for c in enqueue.call_args_list] == [
            (
                (pool, RENEW_MCP_GRANT_TASK, "u1", "posthog"),
                {"_job_id": "renew_mcp_grant:u1:posthog"},
            ),
            (
                (pool, RENEW_MCP_GRANT_TASK, "u2", "context7"),
                {"_job_id": "renew_mcp_grant:u2:context7"},
            ),
        ]
        assert summary == "renew_mcp_grants queued 2 of 2 due grant(s)"

    async def test_a_grant_whose_job_is_still_queued_is_not_queued_again(self):
        log.reset()
        with (
            patch(f"{_MOD}.grants_due_for_renewal", _due(("u1", "posthog"))),
            patch(f"{_MOD}.RedisPoolManager.get_pool", AsyncMock(return_value=MagicMock())),
            patch(f"{_MOD}.enqueue_worker_job", AsyncMock(return_value=None)),
        ):
            summary = await mcp_grant_tasks.renew_mcp_grants({})

        assert summary == "renew_mcp_grants queued 0 of 1 due grant(s)"
        assert (log.get()["mcp_grants_due"], log.get()["mcp_grants_queued"]) == (1, 0)

    async def test_grants_due_are_read_against_the_current_utc_time(self):
        due = _due()
        frozen = datetime(2026, 12, 10, 12, tzinfo=UTC)
        clock = MagicMock(now=MagicMock(return_value=frozen))
        with (
            patch(f"{_MOD}.grants_due_for_renewal", due),
            patch(f"{_MOD}.RedisPoolManager.get_pool", AsyncMock(return_value=MagicMock())),
            patch(f"{_MOD}.datetime", clock),
        ):
            await mcp_grant_tasks.renew_mcp_grants({})

        clock.now.assert_called_once_with(UTC)
        due.assert_awaited_once_with(frozen)


@pytest.mark.unit
class TestRenewMcpGrant:
    @staticmethod
    def _client_class(renewed: bool) -> MagicMock:
        client_class = MagicMock()
        client_class.return_value.refresh_oauth_grant = AsyncMock(return_value=renewed)
        return client_class

    @pytest.mark.parametrize(("renewed", "outcome"), [(True, "renewed"), (False, "not renewed")])
    async def test_the_grant_is_refreshed_through_its_owners_client(self, renewed, outcome):
        client_class = self._client_class(renewed)
        resolve = AsyncMock(return_value=MagicMock(mcp_config=_CONFIG))
        with (
            patch(f"{_MOD}.IntegrationResolver.resolve", resolve),
            patch(f"{_MOD}.MCPClient", client_class),
        ):
            summary = await mcp_grant_tasks.renew_mcp_grant({}, "u1", "posthog")

        resolve.assert_awaited_once_with("posthog")
        client_class.assert_called_once_with("u1")
        client_class.return_value.refresh_oauth_grant.assert_awaited_once_with("posthog", _CONFIG)
        assert summary == f"renew_mcp_grant posthog: {outcome}"

    @pytest.mark.parametrize("resolved", [None, MagicMock(mcp_config=None)])
    async def test_a_grant_whose_integration_no_longer_resolves_fails_the_job(self, resolved):
        client_class = MagicMock()
        with (
            patch(f"{_MOD}.IntegrationResolver.resolve", AsyncMock(return_value=resolved)),
            patch(f"{_MOD}.MCPClient", client_class),
            pytest.raises(LookupError, match="deleted no longer resolves to an MCP server"),
        ):
            await mcp_grant_tasks.renew_mcp_grant({}, "u1", "deleted")

        client_class.assert_not_called()
