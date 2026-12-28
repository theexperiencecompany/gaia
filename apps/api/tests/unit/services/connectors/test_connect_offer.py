"""The connect card's offer for a connector, and the link a chat user is sent."""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.connectors import CONNECTOR_CHAT_CONNECT_TASK
from app.models.connector_auth import AuthKind, CliLoginAuth, CredentialField, KeyAuth
from app.models.connector_models import CliConnectorSpec
from app.services.connectors.connect_offer import connector_card_offer, send_connect_link

pytestmark = pytest.mark.unit

_OFFER = "app.services.connectors.connect_offer"


def _key(*labels: str) -> KeyAuth:
    return KeyAuth.model_construct(
        kind=AuthKind.KEY,
        fields=[CredentialField.model_construct(name=label, label=label) for label in labels],
    )


def test_the_card_offer_joins_every_field_of_a_key_and_every_alternative() -> None:
    cli = CliLoginAuth.model_construct(kind=AuthKind.CLI_LOGIN)
    assert (
        connector_card_offer(CliConnectorSpec.model_construct(auth=[_key("Key", "Region")]))
        == "asks them for the Key and Region"
    )
    assert connector_card_offer(
        CliConnectorSpec.model_construct(auth=[cli, _key("Token"), _key("Key", "Region")])
    ) == (
        "lets them sign in through the CLI's own login (the default) or enter the Token "
        "or enter the Key and Region instead"
    )
    assert connector_card_offer(CliConnectorSpec.model_construct(auth=[_key("Token"), cli])) == (
        "lets them enter the Token (the default) or sign in through the CLI's own login instead"
    )


async def test_a_cli_login_connector_starts_the_sign_in_job_for_this_chat() -> None:
    spec = CliConnectorSpec.model_construct(
        auth=[CliLoginAuth.model_construct(kind=AuthKind.CLI_LOGIN)]
    )
    pool = object()
    with (
        patch(f"{_OFFER}.RedisPoolManager.get_pool", AsyncMock(return_value=pool)),
        patch(f"{_OFFER}.enqueue_worker_job", AsyncMock()) as enqueue,
    ):
        sent = await send_connect_link(
            spec,
            user_id="u1",
            conversation_id="conv-1",
            integration_id="flyctl",
        )

    assert sent == "sign-in link"
    enqueue.assert_awaited_once_with(pool, CONNECTOR_CHAT_CONNECT_TASK, "u1", "conv-1", "flyctl")


async def test_a_key_connector_leaves_its_link_to_the_runs_connect_card() -> None:
    spec = CliConnectorSpec.model_construct(auth=[_key("Token")])
    with patch(f"{_OFFER}.enqueue_worker_job", AsyncMock()) as enqueue:
        sent = await send_connect_link(
            spec,
            user_id="u1",
            conversation_id="conv-1",
            integration_id="resend",
        )

    assert sent == "link where they add their key"
    enqueue.assert_not_awaited()
