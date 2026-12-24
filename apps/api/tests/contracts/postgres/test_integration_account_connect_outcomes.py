"""What connecting an account stores, reports and owes, read back from real Postgres."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.config.oauth_config import get_integration_by_id
from app.constants.integrations import AccountConnectOutcome, IntegrationStatus
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import UserIntegrationDocument
from app.models.oauth_models import OAuthIntegration
from app.services.integrations.integration_account_lifecycle import (
    AccountConnected,
    record_connected_account,
)
from app.services.integrations.integration_accounts import save_accounts, set_account_nickname
from shared.py.analytics.catalog.integrations import IntegrationAccountAdded
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

MODULE = "app.services.integrations.integration_account_lifecycle"
INTEGRATION_ID = "gmail"
EXPIRY_REASON = "the grant was revoked"


class Identities:
    """The provider identity each connected account id resolves to; unlisted ones have none."""

    def __init__(self) -> None:
        self.by_account: dict[str, dict[str, str]] = {
            "ca_one": {"email": "one@example.com"},
            "ca_one_again": {"email": "one@example.com"},
            "ca_two": {"email": "two@example.com"},
        }

    async def __call__(
        self, _user_id: str, _integration: object, connected_account_id: str
    ) -> dict[str, str]:
        return self.by_account.get(connected_account_id, {})


@pytest.fixture
def identities() -> Iterator[Identities]:
    resolver = Identities()
    with (
        patch(f"{MODULE}.get_composio_service", return_value=AsyncMock()),
        patch(f"{MODULE}.fetch_account_identity", resolver),
    ):
        yield resolver


@pytest.fixture
def capture() -> Iterator[MagicMock]:
    with patch(f"{MODULE}.capture") as captured:
        yield captured


@pytest.fixture
def integration() -> OAuthIntegration:
    found = get_integration_by_id(INTEGRATION_ID)
    assert found is not None
    return found


async def _connect(
    user_id: str, integration: OAuthIntegration, account: str, replaces: str = ""
) -> AccountConnected:
    outcome = await record_connected_account(user_id, integration, account, replaces)
    assert isinstance(outcome, AccountConnected)
    return outcome


async def _record(user_id: str) -> UserIntegrationDocument:
    record = await user_integration_repository.get_for_user(user_id, INTEGRATION_ID)
    assert record is not None
    return record


async def _expire(user_id: str, connected_account_id: str) -> None:
    record = await _record(user_id)
    accounts = [
        a.model_copy(update={"expired_at": datetime.now(UTC), "expired_reason": EXPIRY_REASON})
        if a.connected_account_id == connected_account_id
        else a
        for a in record.accounts
    ]
    await save_accounts(user_id, INTEGRATION_ID, accounts, record.primary_account_id)


async def test_the_first_account_becomes_the_primary_and_a_second_leaves_it_alone(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())

    first = await _connect(user_id, integration, "ca_one")
    second = await _connect(user_id, integration, "ca_two")

    assert (first.outcome, first.primary_changed) == (AccountConnectOutcome.ADDED, True)
    assert (second.outcome, second.primary_changed) == (AccountConnectOutcome.ADDED, False)
    assert (await _record(user_id)).primary_account_id == first.account.id


async def test_a_new_account_does_not_take_the_primary_from_a_younger_one(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await _connect(user_id, integration, "ca_one")
    chosen = await _connect(user_id, integration, "ca_two")
    record = await _record(user_id)
    await save_accounts(user_id, INTEGRATION_ID, record.accounts, chosen.account.id)

    await _connect(user_id, integration, "ca_nameless")

    assert (await _record(user_id)).primary_account_id == chosen.account.id


async def test_a_new_account_is_announced_with_its_count_and_whether_it_has_an_identity(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await _connect(user_id, integration, "ca_one")
    await _connect(user_id, integration, "ca_nameless")

    first, second = (call.args[1] for call in capture.call_args_list)
    assert first == IntegrationAccountAdded(
        integration_id=INTEGRATION_ID, account_count=1, replaced=False, has_identity=True
    )
    assert second == IntegrationAccountAdded(
        integration_id=INTEGRATION_ID, account_count=2, replaced=False, has_identity=False
    )


async def test_a_reconnect_of_the_same_identity_is_announced_as_a_replacement(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await _connect(user_id, integration, "ca_one")
    await _connect(user_id, integration, "ca_one_again")

    announced = capture.call_args_list[-1].args[1]
    assert announced.replaced is True
    assert announced.account_count == 1


async def test_a_signed_back_in_account_is_stored_alive_and_reports_whether_it_was_the_primary(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    primary = await _connect(user_id, integration, "ca_one")
    secondary = await _connect(user_id, integration, "ca_two")
    await _expire(user_id, "ca_one")
    await _expire(user_id, "ca_two")

    restored_primary = await _connect(user_id, integration, "ca_one")
    restored_secondary = await _connect(user_id, integration, "ca_two")

    assert restored_primary.outcome is AccountConnectOutcome.RECONNECTED
    assert (restored_primary.primary_restored, restored_primary.primary_changed) == (True, False)
    assert restored_secondary.outcome is AccountConnectOutcome.RECONNECTED
    assert restored_secondary.primary_restored is False
    record = await _record(user_id)
    assert record.primary_account_id == primary.account.id
    assert [(a.id, a.status, a.expired_at, a.expired_reason) for a in record.accounts] == [
        (primary.account.id, IntegrationStatus.CONNECTED, None, None),
        (secondary.account.id, IntegrationStatus.CONNECTED, None, None),
    ]


async def test_a_signed_back_in_account_keeps_its_name_when_the_identity_is_unchanged(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    connected = await _connect(user_id, integration, "ca_one")
    await _expire(user_id, "ca_one")

    await _connect(user_id, integration, "ca_one")

    (account,) = (await _record(user_id)).accounts
    assert (account.id, account.label, account.identity) == (
        connected.account.id,
        connected.account.label,
        {"email": "one@example.com"},
    )


async def test_a_replaced_account_reports_how_the_reconnect_changed_the_primary(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    primary = await _connect(user_id, integration, "ca_one")
    await _connect(user_id, integration, "ca_two")

    live = await _connect(user_id, integration, "ca_one_again")
    await _expire(user_id, "ca_one_again")
    dead = await _connect(user_id, integration, "ca_one")

    assert live.account.id == primary.account.id
    assert live.outcome is AccountConnectOutcome.ALREADY_CONNECTED
    assert (live.primary_changed, live.primary_restored) == (False, True)
    assert dead.outcome is AccountConnectOutcome.RECONNECTED
    assert (await _record(user_id)).primary_account_id == primary.account.id


async def test_a_replaced_secondary_account_is_not_a_restored_primary(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await _connect(user_id, integration, "ca_one")
    await _connect(user_id, integration, "ca_two")
    identities.by_account["ca_two_again"] = identities.by_account["ca_two"]

    replaced = await _connect(user_id, integration, "ca_two_again")

    assert (replaced.primary_changed, replaced.primary_restored) == (False, False)


async def test_a_reconnect_owes_the_revoke_under_the_user_who_reconnected(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await _connect(user_id, integration, "ca_one")

    await _connect(user_id, integration, "ca_one_again")

    (owed,) = await outbox_repository.claim_due(10, timedelta(minutes=1))
    assert owed.user_id == user_id
    assert owed.key == "ca_one"


async def test_a_reconnect_through_a_new_sign_in_keeps_the_accounts_id_name_and_role(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    first = await _connect(user_id, integration, "ca_nameless")
    await _connect(user_id, integration, "ca_two")
    await set_account_nickname(user_id, INTEGRATION_ID, first.account.id, "Work")
    await _expire(user_id, "ca_nameless")

    # No identity on either side: only the reconnect says which account this is.
    again = await _connect(user_id, integration, "ca_nameless_again", first.account.id)

    assert (again.outcome, again.primary_restored) == (AccountConnectOutcome.RECONNECTED, True)
    assert (again.account.id, again.account.nickname) == (first.account.id, "Work")
    record = await _record(user_id)
    assert record.primary_account_id == first.account.id
    assert [a.connected_account_id for a in record.accounts] == ["ca_nameless_again", "ca_two"]


async def test_a_reconnect_signed_in_as_someone_else_drops_the_old_name(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    first = await _connect(user_id, integration, "ca_one")
    await set_account_nickname(user_id, INTEGRATION_ID, first.account.id, "Work")
    await _expire(user_id, "ca_one")

    again = await _connect(user_id, integration, "ca_two", first.account.id)

    assert (again.account.id, again.account.nickname) == (first.account.id, None)
    assert again.account.identity == {"email": "two@example.com"}


async def test_a_reconnect_signed_in_as_another_connected_account_leaves_just_that_one(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    first = await _connect(user_id, integration, "ca_nameless")
    twin = await _connect(user_id, integration, "ca_one")
    await _expire(user_id, "ca_nameless")

    again = await _connect(user_id, integration, "ca_one_again", first.account.id)

    record = await _record(user_id)
    assert [(a.id, a.connected_account_id) for a in record.accounts] == [
        (twin.account.id, "ca_one_again")
    ]
    assert again.primary_changed is True
    assert record.primary_account_id == twin.account.id


async def test_a_reconnect_that_lands_on_the_primary_leaves_it_primary(
    make_user: MakeUser, identities: Identities, integration: OAuthIntegration, capture: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    primary = await _connect(user_id, integration, "ca_one")
    expired = await _connect(user_id, integration, "ca_nameless")
    await _expire(user_id, "ca_nameless")

    again = await _connect(user_id, integration, "ca_one_again", expired.account.id)

    assert (again.account.id, again.primary_changed) == (primary.account.id, False)
