"""The integration_connected event a watching todo receives when an app account signs in."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tests.helpers import last_await

from app.constants.tasks import HEAR_APP_EVENT
from app.constants.triggers import INTEGRATION_CONNECTED_TRIGGER
from app.models.integration_models import IntegrationAccount
from app.services.integrations.hooks import IntegrationConnection
from app.services.integrations.integration_events import (
    emit_integration_connected,
    integration_connected_payload,
)

_MOD = "app.services.integrations.integration_events"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"


def _connection(
    *,
    integration_id: str = "gmail",
    account: IntegrationAccount | None = None,
    newly_connected: bool = True,
    reconnected: bool = False,
) -> IntegrationConnection:
    return IntegrationConnection(
        user_id=USER_ID,
        integration_id=integration_id,
        account=account,
        newly_connected=newly_connected,
        reconnected=reconnected,
        primary_live=True,
    )


def _resolved(name: str = "Gmail") -> SimpleNamespace:
    return SimpleNamespace(name=name)


class TestThePayload:
    async def test_it_names_the_account_the_connect_signed_in(self) -> None:
        account = IntegrationAccount(
            id="ca_1", connected_account_id="ca_1", label="ada@acme.com", nickname="Ada"
        )
        with patch(f"{_MOD}.IntegrationResolver.resolve", AsyncMock(return_value=_resolved())):
            payload = await integration_connected_payload(
                _connection(account=account, reconnected=True)
            )

        assert payload.integration_id == "gmail"
        assert payload.integration_name == "Gmail"
        assert payload.gaia_account_id == account.id
        assert payload.gaia_account == account.display_name
        assert payload.account_label == account.label
        assert payload.reconnected is True

    async def test_an_integration_that_keeps_no_accounts_still_describes_the_connect(self) -> None:
        with patch(
            f"{_MOD}.IntegrationResolver.resolve", AsyncMock(return_value=_resolved("Linear"))
        ):
            payload = await integration_connected_payload(_connection(integration_id="linear"))

        assert payload.gaia_account_id is None
        assert payload.account_label is None

    async def test_an_integration_that_resolves_to_nothing_fails_naming_it(self) -> None:
        # A connect whose integration is gone is a broken registration; the message is
        # what tells the operator which one, so it has to carry the id.
        with patch(f"{_MOD}.IntegrationResolver.resolve", AsyncMock(return_value=None)):
            with pytest.raises(LookupError, match="no_such_app"):
                await integration_connected_payload(_connection(integration_id="no_such_app"))


class TestTheEvent:
    async def test_it_queues_the_dispatch_on_the_worker_pool(self) -> None:
        pool = MagicMock(name="arq_pool")
        with (
            patch(f"{_MOD}.IntegrationResolver.resolve", AsyncMock(return_value=_resolved())),
            patch(f"{_MOD}.RedisPoolManager.get_pool", AsyncMock(return_value=pool)),
            patch(f"{_MOD}.enqueue_worker_job", AsyncMock()) as enqueue,
        ):
            await emit_integration_connected(_connection())

        args = last_await(enqueue).args
        assert args[0] is pool
        assert args[1] == HEAR_APP_EVENT
        assert args[2].trigger_name == INTEGRATION_CONNECTED_TRIGGER
        assert args[2].user_id == USER_ID
        assert args[2].payload["integration_id"] == "gmail"

    async def test_the_same_account_connecting_again_is_news_again(self) -> None:
        with (
            patch(f"{_MOD}.IntegrationResolver.resolve", AsyncMock(return_value=_resolved())),
            patch(f"{_MOD}.RedisPoolManager.get_pool", AsyncMock()),
            patch(f"{_MOD}.enqueue_worker_job", AsyncMock()) as enqueue,
        ):
            await emit_integration_connected(_connection())
            await emit_integration_connected(_connection())

        first, second = (call.args[2].key for call in enqueue.await_args_list)
        assert first and second and first != second

    async def test_a_reauth_of_a_live_connection_queues_nothing(self) -> None:
        with patch(f"{_MOD}.enqueue_worker_job", AsyncMock()) as enqueue:
            await emit_integration_connected(_connection(newly_connected=False))

        enqueue.assert_not_awaited()
