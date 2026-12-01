"""The connect card's offer for a connector, and the link a chat user is sent."""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.connectors import CONNECTOR_CHAT_CONNECT_TASK
from app.models.connector_auth import AuthKind, CliLoginAuth, CredentialField, KeyAuth
from app.models.connector_models import CliConnectorSpec
from app.schemas.vault import ConnectorKeyTarget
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
        patch(f"{_OFFER}.send_connect_secret_link", AsyncMock()) as send_link,
    ):
        sent = await send_connect_link(
            spec,
            user_id="u1",
            conversation_id="conv-1",
            integration_id="flyctl",
            integration_name="Fly.io",
            ask_id="stream-1:flyctl",
        )

    assert sent == "sign-in link"
    enqueue.assert_awaited_once_with(pool, CONNECTOR_CHAT_CONNECT_TASK, "u1", "conv-1", "flyctl")
    send_link.assert_not_awaited()


async def test_a_key_connector_sends_the_key_page_link_once_per_ask() -> None:
    spec = CliConnectorSpec.model_construct(auth=[_key("Token")])
    with (
        patch(f"{_OFFER}.enqueue_worker_job", AsyncMock()) as enqueue,
        patch(f"{_OFFER}.send_connect_secret_link", AsyncMock()) as send_link,
    ):
        sent = await send_connect_link(
            spec,
            user_id="u1",
            conversation_id="conv-1",
            integration_id="resend",
            integration_name="Resend",
            ask_id="stream-1:resend",
        )

    assert sent == "link where they add their key"
    send_link.assert_awaited_once_with(
        ConnectorKeyTarget(integration_id="resend"),
        user_id="u1",
        conversation_id="conv-1",
        integration_name="Resend",
        ask_id="stream-1:resend",
    )
    enqueue.assert_not_awaited()
