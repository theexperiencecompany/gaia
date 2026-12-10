"""Unit tests for the hourly MCP OAuth grant renewal ARQ task."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.mcp.mcp_token_store import DueGrant
from app.workers.tasks import mcp_grant_tasks
from shared.py.wide_events import log
from tests.helpers import captured_wide_event

_MOD = "app.workers.tasks.mcp_grant_tasks"
_CONFIG = MagicMock(name="mcp_config")


def _due(*pairs: tuple[str, str]) -> AsyncMock:
    return AsyncMock(return_value=[DueGrant(user_id=u, integration_id=i) for u, i in pairs])


def _resolver(known: set[str]) -> AsyncMock:
    async def resolve(integration_id: str) -> MagicMock | None:
        return MagicMock(mcp_config=_CONFIG) if integration_id in known else None

    return AsyncMock(side_effect=resolve)


@pytest.mark.unit
class TestRenewMcpGrants:
    @pytest.mark.regression
    async def test_each_due_grant_is_refreshed_through_its_owners_client(self):
        """Regression: PostHog's token sat unrenewed for 12 days because only a call refreshed it."""
        client_class = MagicMock()
        client_class.return_value.refresh_oauth_grant = AsyncMock(return_value=True)
        with (
            patch(f"{_MOD}.grants_due_for_renewal", _due(("u1", "posthog"), ("u2", "context7"))),
            patch(f"{_MOD}.IntegrationResolver.resolve", _resolver({"posthog", "context7"})),
            patch(f"{_MOD}.MCPClient", client_class),
        ):
            summary = await mcp_grant_tasks.renew_mcp_grants({})

        assert [c.args for c in client_class.call_args_list] == [("u1",), ("u2",)]
        assert [c.args for c in client_class.return_value.refresh_oauth_grant.call_args_list] == [
            ("posthog", _CONFIG),
            ("context7", _CONFIG),
        ]
        assert "renewed 2" in summary

    async def test_one_grant_failing_does_not_stop_the_rest(self):
        outcomes = iter([RuntimeError("discovery unreachable"), False, True])

        async def refresh(*_: object) -> bool:
            outcome = next(outcomes)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        client_class = MagicMock()
        client_class.return_value.refresh_oauth_grant = AsyncMock(side_effect=refresh)
        log.reset()
        with (
            patch(f"{_MOD}.grants_due_for_renewal", _due(("u1", "a"), ("u1", "b"), ("u1", "c"))),
            patch(f"{_MOD}.IntegrationResolver.resolve", _resolver({"a", "b", "c"})),
            patch(f"{_MOD}.MCPClient", client_class),
        ):
            summary = await mcp_grant_tasks.renew_mcp_grants({})

        assert "renewed 1" in summary
        assert "failed 2" in summary
        assert log.get()["mcp_grants_failed"] == 2

    async def test_grants_due_are_read_against_the_current_utc_time(self):
        due = _due()
        with patch(f"{_MOD}.grants_due_for_renewal", due):
            await mcp_grant_tasks.renew_mcp_grants({})

        (now,) = due.await_args.args
        assert now.tzinfo is UTC
        assert abs(datetime.now(UTC) - now) < timedelta(seconds=30)

    @pytest.mark.parametrize("resolved", [None, MagicMock(mcp_config=None)])
    async def test_a_grant_whose_integration_no_longer_resolves_counts_as_failed(self, resolved):
        client_class = MagicMock()
        async with captured_wide_event() as event:
            with (
                patch(f"{_MOD}.grants_due_for_renewal", _due(("u1", "deleted"))),
                patch(f"{_MOD}.IntegrationResolver.resolve", AsyncMock(return_value=resolved)),
                patch(f"{_MOD}.MCPClient", client_class),
            ):
                summary = await mcp_grant_tasks.renew_mcp_grants({})

        client_class.assert_not_called()
        assert "failed 1" in summary
        (warning,) = event["warnings"]
        assert warning["error_type"] == "LookupError"
        assert warning["error"] == "integration no longer resolves to an MCP server"
        assert (warning["user_id"], warning["integration_id"]) == ("u1", "deleted")
