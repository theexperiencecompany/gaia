"""Bot routes for the conversations a bot follows: which to follow, and how far it delivered.

Mounted on the shared /api/v1/bot prefix; the bot API key is the only credential.
"""

from collections.abc import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.api.v1.endpoints.bot import require_bot_api_key
from app.constants.chat import ConversationSource
from app.core.shutdown_signal import shutdown_requested
from app.db.repositories.bot_sessions import bot_session_repository
from app.models.conversation_send_models import (
    BotDeliveryRecorded,
    BotDeliveryReport,
    BotToFollow,
)
from app.services.conversation.bot_followers import conversations_to_follow
from app.services.conversation.event_stream import until_stopped
from shared.py.wide_events import log

router = APIRouter()


async def _sse(platform: str, request: Request) -> AsyncGenerator[str]:
    async for target in until_stopped(shutdown_requested(), conversations_to_follow(platform)):
        if await request.is_disconnected():
            return
        yield ": keepalive\n\n" if target is None else f"data: {target.model_dump_json()}\n\n"


@router.get(
    "/conversations/to-follow",
    summary="Stream Bot Conversations To Follow",
    description="SSE: every conversation the platform's bot owes something, then each one as something is logged there.",
    response_class=StreamingResponse,
    responses={200: {"model": BotToFollow, "content": {"text/event-stream": {}}}},
)
async def stream_conversations_to_follow(
    request: Request, platform: ConversationSource
) -> StreamingResponse:
    """Stream the platform's bot conversations to follow, each with the seq to follow after."""
    await require_bot_api_key(request)
    log.set(operation="stream_bot_conversations_to_follow", platform=platform.value)
    return StreamingResponse(
        _sse(platform.value, request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.put(
    "/conversations/{conversation_id}/delivered",
    summary="Record Bot Delivery",
    description="Move the conversation's bot cursor to what its follower put on the platform.",
)
async def record_delivered(
    request: Request, conversation_id: str, report: BotDeliveryReport
) -> BotDeliveryRecorded:
    """Record how far the bot delivered the conversation, so a restart resumes there and repeats nothing."""
    await require_bot_api_key(request)
    recorded = await bot_session_repository.record_delivered(
        conversation_id,
        platform=report.platform.value,
        delivered_seq=report.delivered_seq,
        partial_reply=report.partial_reply,
        placed_reactions=report.placed_reactions,
    )
    log.set(
        operation="record_bot_delivery",
        platform=report.platform.value,
        conversation_id=conversation_id,
        delivered_seq=report.delivered_seq,
        reactions_placed=len(report.placed_reactions),
        recorded=recorded,
    )
    return BotDeliveryRecorded(recorded=recorded)
