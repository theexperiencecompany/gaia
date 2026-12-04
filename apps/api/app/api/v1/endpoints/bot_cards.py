"""Bot routes for preparing cards and performing interactive card button actions.

Mounted on the shared /api/v1/bot prefix; the bot API key is the only credential.
"""

from fastapi import APIRouter, Request

from app.api.v1.endpoints.bot import (
    _require_linked_bot_caller,
    _require_valid_platform,
    require_bot_api_key,
)
from app.schemas.bot_cards import (
    BotCardActionRequest,
    BotCardActionResult,
    BotCardPrepareRequest,
    BotCardPrepareResponse,
)
from app.services.bot.card_actions import perform_card_action
from app.services.bot.cards import BotCardPrepareContext, prepare_bot_card
from shared.py.wide_events import log

router = APIRouter()


@router.post(
    "/cards/prepare",
    summary="Prepare Bot Card",
    description="Enrich one card entry with login-free connect links or interactive button action ids.",
)
async def prepare_card_route(
    request: Request, body: BotCardPrepareRequest
) -> BotCardPrepareResponse:
    """Enrich a card entry before a bot renders it to the user."""
    await require_bot_api_key(request)
    _require_valid_platform(body.platform.value)
    log.set(
        operation="prepare_bot_card",
        platform=body.platform.value,
        tool_name=body.tool_name,
    )
    user = await _require_linked_bot_caller(request, body.platform.value, body.platform_user_id)
    log.set(user={"id": user.user_id}, conversation_id=body.conversation_id)
    prepared = await prepare_bot_card(
        body.tool_name,
        body.data,
        BotCardPrepareContext(
            user_id=user.user_id,
            conversation_id=body.conversation_id,
        ),
    )
    return BotCardPrepareResponse(tool_name=prepared.tool_name, data=prepared.data)


@router.post(
    "/card-action",
    summary="Perform Bot Card Action",
    description="Execute an interactive button action from a bot card for the linked user.",
)
async def card_action_route(request: Request, body: BotCardActionRequest) -> BotCardActionResult:
    """Run the stored operation behind action_id and return the updated card state."""
    await require_bot_api_key(request)
    _require_valid_platform(body.platform.value)
    log.set(operation="perform_bot_card_action", platform=body.platform.value)
    user = await _require_linked_bot_caller(request, body.platform.value, body.platform_user_id)
    log.set(user={"id": user.user_id})
    return await perform_card_action(body.action_id, user.user_id, body.platform)
