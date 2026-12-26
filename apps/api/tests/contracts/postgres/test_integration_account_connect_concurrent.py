"""Two accounts connected at once on one integration both land, and a reconnect owes the replaced account a revoke instead of calling the provider inline."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser, await_lock_wait

from app.config.oauth_config import get_integration_by_id
from app.constants.integrations import AccountConnectOutcome
from app.constants.outbox import OutboxEffect
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.services.integrations.integration_account_lifecycle import (
    AccountConnected,
    record_connected_account,
)
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

MODULE = "app.services.integrations.integration_account_lifecycle"
INTEGRATION_ID = "gmail"
Identity = dict[str, str]
IDENTITIES = {
    "ca_one": {"email": "one@example.com"},
    "ca_two": {"email": "two@example.com"},
}


async def _identity(_user_id: str, _integration: object, connected_account_id: str) -> Identity:
    return IDENTITIES[connected_account_id]


def _identity_beside_another(engine: AsyncEngine) -> Callable[..., Awaitable[Identity]]:
    """Answer the first connect only once the other one is held at its lock, so the two overlap."""
    askers = 0

    async def identity(user_id: str, integration: object, connected_account_id: str) -> Identity:
        nonlocal askers
        askers += 1
        if askers == 1:
            await await_lock_wait(engine)
        return await _identity(user_id, integration, connected_account_id)

    return identity


@pytest.fixture
def composio() -> Iterator[AsyncMock]:
    service = AsyncMock()
    with (
        patch(f"{MODULE}.get_composio_service", return_value=service),
        patch(f"{MODULE}.fetch_account_identity", _identity),
        patch(f"{MODULE}.capture"),
    ):
        yield service


@pytest.mark.regression
async def test_two_accounts_connected_at_once_both_survive(
    make_user: MakeUser, composio: AsyncMock, pg_engine: AsyncEngine
) -> None:
    user_id = await make_user(new_object_id())
    integration = get_integration_by_id(INTEGRATION_ID)
    assert integration is not None

    with patch(f"{MODULE}.fetch_account_identity", _identity_beside_another(pg_engine)):
        outcomes = await asyncio.gather(
            *(record_connected_account(user_id, integration, account) for account in IDENTITIES)
        )

    assert all(isinstance(outcome, AccountConnected) for outcome in outcomes)
    record = await user_integration_repository.get_for_user(user_id, INTEGRATION_ID)
    assert record is not None
    assert {a.connected_account_id for a in record.accounts} == set(IDENTITIES)


async def test_a_reconnect_owes_the_replaced_account_a_revoke_with_the_swap(
    make_user: MakeUser, composio: AsyncMock
) -> None:
    user_id = await make_user(new_object_id())
    integration = get_integration_by_id(INTEGRATION_ID)
    assert integration is not None
    await record_connected_account(user_id, integration, "ca_one")
    IDENTITIES["ca_one_again"] = IDENTITIES["ca_one"]

    try:
        outcome = await record_connected_account(user_id, integration, "ca_one_again")
    finally:
        del IDENTITIES["ca_one_again"]

    assert isinstance(outcome, AccountConnected)
    record = await user_integration_repository.get_for_user(user_id, INTEGRATION_ID)
    assert record is not None
    assert [a.connected_account_id for a in record.accounts] == ["ca_one_again"]
    # The revoke runs from the outbox, so a Composio outage cannot fail the stored connect.
    composio.delete_connected_account.assert_not_awaited()
    owed = await outbox_repository.claim_due(10, timedelta(minutes=1))
    assert [(row.effect, row.payload) for row in owed] == [
        (OutboxEffect.PROVIDER_ACCOUNT_REVOKE, {"connected_account_id": "ca_one"})
    ]


async def test_two_callbacks_for_one_new_account_add_it_once(
    make_user: MakeUser, composio: AsyncMock, pg_engine: AsyncEngine
) -> None:
    user_id = await make_user(new_object_id())
    integration = get_integration_by_id(INTEGRATION_ID)
    assert integration is not None

    with patch(f"{MODULE}.fetch_account_identity", _identity_beside_another(pg_engine)):
        outcomes = await asyncio.gather(
            *(record_connected_account(user_id, integration, "ca_one") for _ in range(2))
        )

    assert sorted(o.outcome for o in outcomes if isinstance(o, AccountConnected)) == sorted(
        [AccountConnectOutcome.ADDED, AccountConnectOutcome.ALREADY_CONNECTED]
    )
    record = await user_integration_repository.get_for_user(user_id, INTEGRATION_ID)
    assert record is not None
    assert [a.connected_account_id for a in record.accounts] == ["ca_one"]
