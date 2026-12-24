from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.api.v1.middleware.client_type import request_connect_entry
from app.constants.cache import PLATFORM_LINK_TOKEN_PREFIX
from app.constants.integrations import ConnectEntry
from app.constants.platform_links import (
    CHAT_LINK_PLATFORMS,
    PLATFORM_LINK_CODE_FEATURE_KEY,
    Platform,
)
from app.db.redis import redis_cache
from app.decorators import enforce_rate_limit
from app.models.bot_models import LinkTokenRecord
from app.models.oauth_models import ConnectStart
from app.models.platform_models import (
    DisconnectPlatformResponse,
    GetPlatformLinksResponse,
    InitiatePlatformConnectRequest,
    InitiatePlatformConnectResponse,
    LinkPlatformRequest,
    LinkPlatformResponse,
    MintPlatformLinkCodeResponse,
    PlatformConversationResponse,
)
from app.models.user_models import AuthenticatedUser
from app.schemas.errors import error_responses
from app.services.account_fs import schedule_account_sync
from app.services.analytics_service import capture
from app.services.onboarding.first_message import compose_first_message
from app.services.onboarding.onboarding_service import get_user_onboarding_status
from app.services.platform_link_code_service import (
    build_handoff_links,
    build_handoff_text,
    mint_platform_link_code,
)
from app.services.platform_link_completion import complete_platform_link
from app.services.platform_link_service import (
    PlatformLinkService,
    disconnect_platform_account,
    open_platform_chat,
    require_platform_plan,
    start_platform_connect,
)
from app.utils.errors import create_error
from app.utils.log_identifiers import hash_platform_user_id
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnectInitiated
from shared.py.wide_events import log

NOT_AUTHENTICATED = "Not authenticated"
INVALID_PLATFORM = "Invalid platform"
LINK_REJECTED = "platform account link rejected"


router = APIRouter()


def _require_user_id(current_user: AuthenticatedUser) -> str:
    user_id = current_user.user_id
    if not isinstance(user_id, str):
        raise create_error(
            message="user_id must be a string",
            why="authenticated session resolved without a string user_id",
            fix="re-authenticate and retry; report if it persists",
            status_code=500,
        )
    return user_id


@router.get("", responses=error_responses({401: NOT_AUTHENTICATED}))
async def get_platform_links(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> GetPlatformLinksResponse:
    """Get user's connected platform accounts."""
    if not current_user:
        raise HTTPException(status_code=401, detail=NOT_AUTHENTICATED)

    user_id = _require_user_id(current_user)
    log.set(user={"id": user_id}, operation="get_platform_links")
    platform_links = await PlatformLinkService.get_linked_platforms(user_id)
    log.set(outcome="success", result_count=len(platform_links))

    # Constructing the response is the validation boundary — see PlatformLinkEntry
    # on why the service hands these over unvalidated.
    return GetPlatformLinksResponse(platform_links=platform_links)


# Declared before /{platform}: FastAPI matches in definition order, so the
# parameterized route would otherwise swallow this literal path.
@router.post("/code", responses=error_responses({401: NOT_AUTHENTICATED}))
async def mint_link_code(
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> MintPlatformLinkCodeResponse:
    """Mint a single-use code that links the user on their first bot message.

    The code carries the opening message composed from their onboarding answers,
    so the platform they pick starts a real conversation instead of asking them
    to type /auth.
    """
    if not current_user:
        raise HTTPException(status_code=401, detail=NOT_AUTHENTICATED)

    user_id = _require_user_id(current_user)
    log.set(user={"id": user_id}, operation="mint_platform_link_code")

    await enforce_rate_limit(user_id, PLATFORM_LINK_CODE_FEATURE_KEY)

    status = await get_user_onboarding_status(user_id)
    # The prewritten WhatsApp/iMessage text is still the user's own opener, so it
    # is composed here; GAIA's side of the first contact is composed at redeem.
    first_message = compose_first_message(status.preferences)
    code = await mint_platform_link_code(user_id, status.preferences)

    # The code is the credential — the audit names the actor and the outcome,
    # never the code itself.
    log.audit("platform link code issued", actor=user_id)
    log.set(outcome="success")
    return MintPlatformLinkCodeResponse(
        code=code,
        first_message=first_message,
        handoff_text=build_handoff_text(first_message, code),
        links=build_handoff_links(code, first_message),
    )


@router.post("/{platform}", responses=error_responses({400: "Bad Request", 401: NOT_AUTHENTICATED}))
async def link_platform(
    platform: str,
    body: LinkPlatformRequest,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> LinkPlatformResponse:
    """Link a platform account to the authenticated GAIA user.

    Requires a secure token generated by the bot via /api/v1/bot/create-link-token.
    The token is single-use and expires after 10 minutes.
    """
    if not current_user:
        raise HTTPException(status_code=401, detail=NOT_AUTHENTICATED)

    if not Platform.is_valid(platform):
        raise HTTPException(status_code=400, detail=INVALID_PLATFORM)

    # Resolved before the token is redeemed so a rejected redemption — the event
    # worth seeing — still names the session that presented it.
    user_id = _require_user_id(current_user)
    log.set(user={"id": user_id}, operation="link_platform", platform=platform)

    await require_platform_plan(user_id, platform)

    # Look up and consume the token from Redis
    redis_client = redis_cache.client
    token_key = f"{PLATFORM_LINK_TOKEN_PREFIX}:{body.token}"

    token_data = await redis_client.hgetall(token_key)
    if not token_data:
        # Never log body.token — it is the credential. The actor, platform and
        # outcome are what make a replayed or brute-forced link attempt findable.
        log.audit(
            LINK_REJECTED,
            actor=user_id,
            provider=platform,
            reason="unknown_or_expired_token",
        )
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired link token. Please request a new link from the bot.",
        )

    record = LinkTokenRecord.model_validate(token_data)
    token_platform = record.platform
    platform_user_id = record.platform_user_id

    if not platform_user_id:
        log.audit(
            LINK_REJECTED,
            actor=user_id,
            provider=platform,
            reason="malformed_token_data",
        )
        raise HTTPException(status_code=400, detail="Invalid token data")

    # Verify the platform in URL matches the platform in the token
    if token_platform != platform:
        log.audit(
            LINK_REJECTED,
            actor=user_id,
            resource=hash_platform_user_id(platform_user_id),
            provider=platform,
            reason="platform_mismatch",
        )
        raise HTTPException(
            status_code=400,
            detail="Platform mismatch. This token was not generated for this platform.",
        )

    profile = {
        field: value
        for field, value in (
            ("username", record.username),
            ("display_name", record.display_name),
        )
        if value
    }

    completion = await complete_platform_link(
        user_id, platform, platform_user_id, profile=profile or None
    )
    # Spent only now, after the link is written. Consuming it on the way in
    # made the 409 ("disconnect the other account, then link this one")
    # unactionable: the retry it asks for is answered "Invalid or expired link token".
    await redis_client.delete(token_key)
    log.set(outcome="success")
    # is_new_link is an internal signal for the greeting, not part of the
    # payload the client reads — build the response field by field.
    return LinkPlatformResponse(
        status=completion.link.status,
        platform=completion.link.platform,
        platform_user_id=completion.link.platform_user_id,
        connected_at=completion.link.connected_at,
    )


# The unlink is audited inside platform_link_service.disconnect_platform_account
# (shared with the agent tool path) so every entry point writes one audit trail.
# evlog-map-disable-next-line audit -- audited in disconnect_platform_account
@router.delete(
    "/{platform}", responses=error_responses({400: INVALID_PLATFORM, 401: NOT_AUTHENTICATED})
)
async def disconnect_platform(
    platform: str,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> DisconnectPlatformResponse:
    """Disconnect a platform from user account."""
    if not current_user:
        raise HTTPException(status_code=401, detail=NOT_AUTHENTICATED)

    if not Platform.is_valid(platform):
        raise HTTPException(status_code=400, detail=INVALID_PLATFORM)

    user_id = _require_user_id(current_user)
    log.set(user={"id": user_id}, operation="disconnect_platform", platform=platform)

    result = await disconnect_platform_account(user_id, platform)
    schedule_account_sync(user_id)
    log.set(outcome="success")
    return result


@router.post("/{platform}/conversation")
async def open_platform_chat_endpoint(
    platform: str,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> PlatformConversationResponse:
    """Open the DM chat of a linked Telegram, WhatsApp or iMessage account."""
    user_id = _require_user_id(current_user)
    log.set(user={"id": user_id}, operation="open_platform_chat", platform=platform)

    if platform not in CHAT_LINK_PLATFORMS:
        raise create_error(
            message=f"{platform} has no chat to open",
            fix="Open chats for Telegram, WhatsApp or iMessage only",
            status_code=404,
        )

    conversation_id = await open_platform_chat(user_id, platform, current_user)
    log.set_ns("platform", conversation_id=conversation_id, outcome="success")
    return PlatformConversationResponse(conversation_id=conversation_id)


@router.post(
    "/{platform}/connect",
    responses=error_responses({422: "iMessage requires an E.164 phone number in the body."}),
)
async def initiate_platform_connect(
    platform: str,
    request: Request,
    body: InitiatePlatformConnectRequest,
    current_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> InitiatePlatformConnectResponse:
    """Initiate platform connection via OAuth or manual instructions.

    Returns:
        - OAuth URL if credentials configured
        - Manual instructions if OAuth not configured
    """
    if not current_user:
        raise HTTPException(status_code=401, detail=NOT_AUTHENTICATED)

    if not Platform.is_valid(platform):
        raise HTTPException(status_code=400, detail=INVALID_PLATFORM)

    user_id = _require_user_id(current_user)
    log.set(user={"id": user_id}, operation="initiate_platform_connect", platform=platform)

    entry = request_connect_entry(request)
    result = await start_platform_connect(
        user_id,
        platform,
        phone=body.phone,
        # The apps open it in a browser with no session, where only GAIA's own link is recognised.
        start=ConnectStart(entry=entry, through_link=entry is not ConnectEntry.WEB),
    )
    log.set(outcome="success", auth_type=result.auth_type)
    capture(
        UserId(user_id),
        IntegrationConnectInitiated(integration_id=platform, auth_type=result.auth_type),
    )
    return result
