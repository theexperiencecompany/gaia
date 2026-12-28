"""Approvals as candidates name their app from one integration lookup per integration, not per row."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.services.briefing.candidates.approvals import approval_candidates
from app.services.hil.tool_key import ConnectorCommand, connector_command_key

MODULE = "app.services.briefing.candidates.approvals"
CONNECTOR_ID = "c0ffee00-0000-4000-8000-000000000003"


def _row(approval_id: str, command_type: str) -> SimpleNamespace:
    return SimpleNamespace(
        approval_id=approval_id,
        conversation_id=f"conv-{approval_id}",
        tool_name="run_connector",
        tool_key=connector_command_key(ConnectorCommand(CONNECTOR_ID, command_type)),
        summary="",
        owner_id=None,
    )


async def test_many_approvals_for_one_connector_resolve_it_once() -> None:
    rows = [_row(f"a{i}", f"cmd {i}") for i in range(3)]
    resolve = AsyncMock(return_value=SimpleNamespace(integration_id=CONNECTOR_ID, name="Fly"))
    with (
        patch(
            f"{MODULE}.approval_ledger_repository.list_pending_for_user",
            AsyncMock(return_value=rows),
        ),
        patch(f"{MODULE}.IntegrationResolver.resolve", resolve),
    ):
        candidates = await approval_candidates("user-1", set())

    resolve.assert_awaited_once_with(CONNECTOR_ID)
    assert [(c.source, c.app) for c in candidates] == [(CONNECTOR_ID, "Fly")] * 3
