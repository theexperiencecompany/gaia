"""Preparing bot cards with login-free connect links and interactive button tokens."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import BaseModel, JsonValue

from app.config.settings import settings
from app.constants.auth import CONNECT_LINK_TTL_MINUTES
from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.hil import APPROVAL_REQUEST_TOOL_NAME
from app.constants.integrations import MANAGED_BY_MCP
from app.models.connector_auth import CliLoginAuth
from app.schemas.bot_cards import BotCardEntry
from app.services.bot.card_action_store import new_card_id, store_card
from app.services.bot.card_buttons import (
    ButtonScope,
    approval_buttons,
    carries_buttons,
    email_draft_buttons,
)
from app.services.connect_link_service import build_connect_link_url
from app.services.integrations.integration_resolver import IntegrationResolver, ResolvedIntegration
from app.utils.artifact_utils import FILE_LINKS

INTEGRATION_CONNECTION_TOOL_NAME = "integration_connection_required"
EMAIL_COMPOSE_TOOL_NAME = "email_compose_data"


class _ReconnectAccount(BaseModel):
    id: str | None = None


class _ConnectCard(BaseModel):
    integration_id: str | None = None
    connect_url: str | None = None
    reconnect_account: _ReconnectAccount | None = None


@dataclass(frozen=True)
class BotCardPrepareContext:
    """Who the prepared card is for and which conversation it belongs to."""

    user_id: str
    conversation_id: str | None


async def prepare_bot_card(
    tool_name: str,
    data: JsonValue,
    ctx: BotCardPrepareContext,
) -> BotCardEntry:
    """Return tool_name's data enriched with single-use connect links or button tokens."""
    if (link := _LINK_ENRICHERS.get(tool_name)) is not None:
        return BotCardEntry(tool_name=tool_name, data=await link(data, ctx))
    if (buttons := _BUTTON_ENRICHERS.get(tool_name)) is None:
        return BotCardEntry(tool_name=tool_name, data=data)
    scope = ButtonScope(
        user_id=ctx.user_id,
        conversation_id=ctx.conversation_id,
        card_id=new_card_id(),
    )
    enriched = await buttons(data, scope)
    entry = BotCardEntry(tool_name=tool_name, data=enriched)
    if carries_buttons(enriched):
        await store_card(scope.card_id, entry)
    return entry


async def _connect(data: JsonValue, ctx: BotCardPrepareContext) -> JsonValue:
    if not isinstance(data, dict):
        return data
    card = _ConnectCard.model_validate(data)
    if card.connect_url or card.integration_id is None:
        return data

    integrations_url = f"{settings.FRONTEND_URL.rstrip('/')}/integrations"
    resolved = await IntegrationResolver.resolve(card.integration_id)
    if resolved is not None and resolved.managed_by == MANAGED_BY_CONNECTOR:
        return {**data, **_connector_connect(resolved, ctx.conversation_id, integrations_url)}
    if (
        resolved is not None
        and resolved.managed_by == MANAGED_BY_MCP
        and resolved.auth_type == "bearer"
    ):
        return {
            **data,
            "connect_url": integrations_url,
            "connect_url_valid_minutes": None,
            "needs_api_key": True,
        }

    account = card.reconnect_account
    url = await build_connect_link_url(
        ctx.user_id,
        card.integration_id,
        account.id if account is not None else None,
    )
    if url is None:
        return {**data, "connect_url": integrations_url, "connect_url_valid_minutes": None}
    return {**data, "connect_url": url, "connect_url_valid_minutes": CONNECT_LINK_TTL_MINUTES}


def _connector_connect(
    connector: ResolvedIntegration, conversation_id: str | None, integrations_url: str
) -> dict[str, JsonValue]:
    """Say where a connector connects: it has no provider OAuth for a login-free link to start.

    A CLI sign-in is told by its own job in the conversation, so its card is not posted.
    """
    spec = connector.connector_config
    signs_in = spec is not None and isinstance(spec.auth[0], CliLoginAuth)
    if signs_in and conversation_id is not None:
        return {"connect_sent_in_chat": True}
    return {
        "connect_url": (
            integrations_url
            if conversation_id is None
            else FILE_LINKS.conversation_page(conversation_id)
        ),
        "connect_url_valid_minutes": None,
        "needs_api_key": not signs_in,
    }


async def _approval(data: JsonValue, scope: ButtonScope) -> JsonValue:
    if not isinstance(data, dict):
        return data
    return await approval_buttons(data, scope)


async def _email_drafts(data: JsonValue, scope: ButtonScope) -> JsonValue:
    if not isinstance(data, list):
        return data
    return await email_draft_buttons(data, scope)


_LINK_ENRICHERS: dict[str, Callable[[JsonValue, BotCardPrepareContext], Awaitable[JsonValue]]] = {
    INTEGRATION_CONNECTION_TOOL_NAME: _connect,
}

_BUTTON_ENRICHERS: dict[str, Callable[[JsonValue, ButtonScope], Awaitable[JsonValue]]] = {
    APPROVAL_REQUEST_TOOL_NAME: _approval,
    EMAIL_COMPOSE_TOOL_NAME: _email_drafts,
}
