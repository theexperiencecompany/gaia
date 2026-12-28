"""Platform account linking routes for the bot API.

Split out of endpoints/bot.py: these routes are the linking
handshake (mint a token, offer, redeem or decline a one-tap code, read a
token's display metadata) and share nothing with the chat/stream transport beyond the bot API
key check. Mounted on the same /api/v1/bot prefix, so no URL moved.
"""

import secrets

from fastapi import APIRouter, HTTPException, Request
from redis.exceptions import RedisError

from app.api.v1.endpoints.bot import require_bot_api_key
from app.config.settings import settings
from app.constants.auth import AUDIT_ACTOR_BOT_API, AUDIT_ACTOR_UNAUTHENTICATED
from app.constants.cache import (
    PLATFORM_LINK_CODE_TTL,
    PLATFORM_LINK_TOKEN_PREFIX,
    PLATFORM_LINK_TOKEN_TTL,
)
from app.constants.chat import ConversationSource
from app.db.redis import redis_cache
from app.models.bot_models import (
    CreateLinkTokenRequest,
    CreateLinkTokenResponse,
    DeclineLinkCodeResponse,
    LinkOfferAnswerRequest,
    LinkTokenInfoResponse,
    LinkTokenRecord,
    OfferLinkCodeRequest,
    OfferLinkCodeResponse,
    RedeemLinkCodeResponse,
)
from app.models.conversation_log_models import Notice, UserMessage
from app.models.user_models import AuthenticatedUser
from app.schemas.errors import error_responses
from app.services.bot_service import BotService
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.onboarding.first_contact import build_first_contact
from app.services.outbound_delivery import account_linked_text
from app.services.platform_link_code_service import (
    claim_platform_link_code,
    discard_platform_link_code,
    drop_link_offer,
    get_link_offer,
    read_platform_link_code,
    release_platform_link_code,
    store_link_offer,
)
from app.services.platform_link_completion import (
    PostLinkSideEffectError,
    complete_platform_link,
)
from app.services.platform_link_service import (
    AccountHasDifferentPlatformError,
    PlatformAccountTakenError,
    PlatformLinkService,
    link_conflict_error,
    require_platform_plan,
)
from app.services.user_service import get_user_by_id
from app.utils.auth_utils import resolve_bot_user
from app.utils.email_utils import mask_email
from app.utils.errors import AppError, create_error
from app.utils.log_identifiers import hash_platform_user_id
from app.utils.user_display import display_first_name
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER
from shared.py.wide_events import log

#: The origin of the bot's introduction, logged at account linking.
FIRST_CONTACT_ORIGIN = "first_contact"

router = APIRouter()


@router.post(
    "/create-link-token",
    status_code=200,
    summary="Create Platform Link Token",
    description="Generate a secure, time-limited token for platform account linking.",
    responses=error_responses({403: "Forbidden"}),
)
async def create_link_token(
    request: Request, body: CreateLinkTokenRequest
) -> CreateLinkTokenResponse:
    """Create a secure token that bots include in auth URLs.

    This prevents CSRF attacks where an attacker crafts a link with someone
    else's platform user ID to hijack their account linking.
    """
    await require_bot_api_key(request)
    log.set(operation="create_link_token", platform=body.platform)

    # Validate body matches the authenticated platform headers to prevent any
    # API key holder from generating tokens for arbitrary platform users.
    state_platform = getattr(request.state, "bot_platform", None)
    state_user_id = getattr(request.state, "bot_platform_user_id", None)

    if state_platform != body.platform:
        log.audit(
            "platform link token rejected",
            actor=AUDIT_ACTOR_BOT_API,
            resource=hash_platform_user_id(body.platform_user_id),
            provider=body.platform,
            reason="platform_header_mismatch",
        )
        raise HTTPException(
            status_code=403,
            detail="Platform in body does not match X-Bot-Platform header",
        )
    if state_user_id != body.platform_user_id:
        log.audit(
            "platform link token rejected",
            actor=AUDIT_ACTOR_BOT_API,
            resource=hash_platform_user_id(body.platform_user_id),
            provider=body.platform,
            reason="platform_user_id_header_mismatch",
        )
        raise HTTPException(
            status_code=403,
            detail="platform_user_id in body does not match X-Bot-Platform-User-Id header",
        )

    token = secrets.token_urlsafe(32)
    redis_client = redis_cache.client
    token_key = f"{PLATFORM_LINK_TOKEN_PREFIX}:{token}"

    mapping: dict[str, str] = {
        "platform": body.platform,
        "platform_user_id": body.platform_user_id,
    }
    if body.username:
        mapping["username"] = body.username
    if body.display_name:
        mapping["display_name"] = body.display_name

    await redis_client.hset(token_key, mapping=mapping)
    await redis_client.expire(token_key, PLATFORM_LINK_TOKEN_TTL)

    auth_url = f"{settings.FRONTEND_URL}/auth/link-platform?platform={body.platform}&token={token}"

    # `token` (and the auth_url embedding it) is the link credential — the record
    # names the platform account it was minted for, never the token.
    log.audit(
        "platform link token issued",
        actor=AUDIT_ACTOR_BOT_API,
        resource=hash_platform_user_id(body.platform_user_id),
        provider=body.platform,
    )
    log.set(outcome="success")
    return CreateLinkTokenResponse(token=token, auth_url=auth_url)


def _require_own_account(request: Request, body: LinkOfferAnswerRequest) -> None:
    """Refuse a body naming another account than the headers the bot authenticated with."""
    state_platform = getattr(request.state, "bot_platform", None)
    state_user_id = getattr(request.state, "bot_platform_user_id", None)
    if state_platform != body.platform or state_user_id != body.platform_user_id:
        log.audit(
            "platform link code rejected",
            actor=AUDIT_ACTOR_BOT_API,
            resource=hash_platform_user_id(body.platform_user_id),
            provider=body.platform,
            reason="platform_header_mismatch",
        )
        raise create_error(
            message="Request body does not match the authenticated bot headers",
            status_code=403,
        )


def _dead_code_error(body: LinkOfferAnswerRequest) -> AppError:
    """Record and describe a code that is unknown, expired or spent; the code itself is never logged."""
    log.audit(
        "platform link code rejected",
        actor=AUDIT_ACTOR_BOT_API,
        resource=hash_platform_user_id(body.platform_user_id),
        provider=body.platform,
        reason="unknown_or_expired_code",
    )
    return create_error(
        message="This link has expired or was already used.",
        why="the one-tap code is single-use and short-lived",
        fix="head back to GAIA on the web and pick your platform again",
        status_code=400,
    )


@router.post(
    "/offer-link-code",
    status_code=200,
    summary="Offer Platform Link Code",
    description="Name the GAIA account a one-tap code would link, and hold the code for an answer.",
    responses=error_responses(
        {
            400: "Code expired or already used",
            409: "Platform account linked to another GAIA user",
            429: "Platform requires a plan the user does not have",
        }
    ),
)
async def offer_link_code(request: Request, body: OfferLinkCodeRequest) -> OfferLinkCodeResponse:
    """Tell the bot whose account a presented code links, without linking or spending it.

    A code links only after this account says yes to that question: a link is
    easily forwarded, and tapping it must not put a chat on someone else's GAIA.
    """
    await require_bot_api_key(request)
    log.set(operation="offer_link_code", platform=body.platform)
    _require_own_account(request, body)

    # A second tap from an account that is already linked asks nothing.
    linked_user = await resolve_bot_user(body.platform, body.platform_user_id)
    if linked_user is not None:
        log.set(user={"id": linked_user.user_id}, outcome="success", already_linked=True)
        return OfferLinkCodeResponse(account_email=None)

    payload = await read_platform_link_code(body.code)
    owner = await get_user_by_id(payload.user_id) if payload else None
    if payload is None or owner is None:
        raise _dead_code_error(body)
    log.set(user={"id": payload.user_id})
    await require_platform_plan(payload.user_id, body.platform)
    try:
        await PlatformLinkService.ensure_linkable(
            payload.user_id, body.platform, body.platform_user_id
        )
    except (PlatformAccountTakenError, AccountHasDifferentPlatformError) as e:
        raise link_conflict_error(e) from e
    await store_link_offer(body)
    log.set(outcome="success", already_linked=False)
    return OfferLinkCodeResponse(account_email=mask_email(owner.email))


@router.post(
    "/decline-link-code",
    status_code=200,
    summary="Decline Platform Link Code",
    description="Drop the link this platform account was asked about.",
    responses=error_responses({403: "Forbidden"}),
)
async def decline_link_code(
    request: Request, body: LinkOfferAnswerRequest
) -> DeclineLinkCodeResponse:
    """Forget the pending question; the code stays valid for the person it was made for."""
    await require_bot_api_key(request)
    log.set(operation="decline_link_code", platform=body.platform)
    _require_own_account(request, body)
    declined = await drop_link_offer(body.platform, body.platform_user_id)
    log.set(outcome="success", declined=declined)
    return DeclineLinkCodeResponse(declined=declined)


@router.post(
    "/redeem-link-code",
    status_code=200,
    summary="Redeem Platform Link Code",
    description="Link the platform account that said yes to the one-tap code it was offered.",
    responses=error_responses(
        {
            400: "Code expired or already used",
            404: "No link is waiting for this account's answer",
            409: "Platform account linked to another GAIA user",
            429: "Platform requires a plan the user does not have",
        }
    ),
)
async def redeem_link_code(
    request: Request, body: LinkOfferAnswerRequest
) -> RedeemLinkCodeResponse:
    """Link the account the platform user was shown and agreed to (see offer_link_code)."""
    await require_bot_api_key(request)
    log.set(operation="redeem_link_code", platform=body.platform)
    _require_own_account(request, body)

    offer = await get_link_offer(body.platform, body.platform_user_id)
    if offer is None:
        raise create_error(
            message="No link is waiting for an answer.",
            why="this account was not asked to link, or the question lapsed",
            fix="tap the link again",
            status_code=404,
        )
    redeemed = await _redeem_offer(offer)
    await drop_link_offer(body.platform, body.platform_user_id)
    return redeemed


async def _redeem_offer(body: OfferLinkCodeRequest) -> RedeemLinkCodeResponse:
    """Consume the offered code and link the platform account that accepted it.

    GAIA's first contact is composed here and delivered on the outbound queue;
    the bubbles come back only when that delivery failed, for the bot to send.
    Idempotent for the account the code already linked.
    """
    claim = await claim_platform_link_code(body.code)
    payload = claim.payload
    if payload is None:
        # A spent code from an already-linked account is a second tap (deep
        # links and Telegram's /start re-fire), not a dead link. Replying with
        # the first tap's success avoids double side effects, for every platform.
        linked_user = await resolve_bot_user(body.platform, body.platform_user_id)
        if linked_user is not None:
            linked_user_id = linked_user.user_id
            log.set(user={"id": linked_user_id})
            log.audit(
                "platform link code already redeemed by this account",
                actor=linked_user_id,
                resource=hash_platform_user_id(body.platform_user_id),
                provider=body.platform,
            )
            log.set(outcome="success", is_new_link=False)
            # The first tap delivered the first contact; a second one owes
            # nothing, so there is nothing for the bot to send.
            return RedeemLinkCodeResponse(linked=True, delivered=True)

        if claim.in_flight:
            # A twin delivery holds the claim and is running the link right
            # now — the second tap above, arriving before the first finished.
            # The twin delivers the first contact, so this request stays silent.
            log.audit(
                "platform link code already being redeemed by this account",
                actor=AUDIT_ACTOR_BOT_API,
                resource=hash_platform_user_id(body.platform_user_id),
                provider=body.platform,
            )
            log.set(outcome="success", is_new_link=False)
            return RedeemLinkCodeResponse(linked=True, delivered=True)

        raise _dead_code_error(body)

    log.set(user={"id": payload.user_id})
    profile: dict[str, str | None] = {"username": body.username, "display_name": body.display_name}

    try:
        await require_platform_plan(payload.user_id, body.platform)

        # Composed here, not as a model turn: that skipped per-pick promises and
        # sometimes the connect links. A settings code's user has met GAIA already,
        # so they get only the confirmation.
        bubbles = [account_linked_text(ConversationSource(body.platform))]
        if payload.preferences is not None:
            user = await get_user_by_id(payload.user_id)
            bubbles = await build_first_contact(
                payload.user_id,
                body.platform,
                display_first_name(user) if user else None,
                payload.preferences,
            )
        completion = await complete_platform_link(
            payload.user_id,
            body.platform,
            body.platform_user_id,
            profile=profile,
            first_contact=bubbles,
        )
    except PostLinkSideEffectError:
        # The link is written; only its follow-through failed. Spent, not released:
        # handed back, the retry would redeem it against the existing link and
        # publish the first contact a second time. The failure still surfaces.
        await _spend_code_after_link(body.code)
        raise
    except Exception:
        # Every refusal asks the user to tap the same link again, and the code is
        # the only way back without redoing onboarding: released, not spent.
        await release_platform_link_code(body.code)
        raise
    await _spend_code_after_link(body.code)
    log.audit(
        "platform account linked via one-tap code",
        actor=payload.user_id,
        resource=hash_platform_user_id(body.platform_user_id),
        provider=body.platform,
    )
    delivered = completion.first_contact_delivered
    log.set(outcome="success", is_new_link=completion.link.is_new_link, delivered=delivered)
    if payload.preferences is not None:
        await _persist_first_contact(payload.user_id, body, bubbles)
    # A publish the queue refused is never retried, so the bubbles go back to
    # the bot that asked for the link rather than being lost.
    return RedeemLinkCodeResponse(
        linked=True, delivered=delivered, first_contact=[] if delivered else bubbles
    )


async def _spend_code_after_link(code: str) -> None:
    """Spend the code behind a link that is already written.

    A spend that Redis refuses after every retry is logged, not raised: the
    link and its first contact already happened, and a 500 here would have the
    bot tell the user that linking failed. The claim marker keeps holding the
    code for its recovery TTL; the error names how long the record stays live.
    """
    try:
        await discard_platform_link_code(code)
    except RedisError as e:
        log.error(
            "platform link code could not be spent after the link was written",
            error_type=type(e).__name__,
            error=str(e),
            replay_window_seconds=PLATFORM_LINK_CODE_TTL,
        )


async def _persist_first_contact(
    user_id: str,
    body: OfferLinkCodeRequest,
    bubbles: list[str],
) -> None:
    """Write the first contact into the platform's bot conversation.

    Nothing else does it, so without this the user's next message arrives
    into an empty thread. Best-effort: losing the transcript must never turn
    a successful link into an error, retried with a code already spent.
    """
    try:
        actor = AuthenticatedUser(user_id=user_id)
        conversation_id = await BotService.get_or_create_session(
            body.platform, body.platform_user_id, None, actor, is_dm=True
        )
        entries: list[UserMessage | Notice] = []
        # Only a turn the user really sent: WhatsApp/iMessage prefill is
        # editable and stored verbatim; Telegram's deep link carries no
        # text, so a canned-opener turn would fake input for "has spoken" checks.
        if body.first_message:
            entries.append(
                UserMessage(
                    id=f"first-contact:{conversation_id}:user",
                    text=body.first_message,
                    surface=ConversationSource(body.platform),
                    first_contact=True,
                )
            )
        entries.append(
            Notice(
                id=f"first-contact:{conversation_id}:intro",
                text=NEW_MESSAGE_BREAKER.join(bubbles),
                origin=FIRST_CONTACT_ORIGIN,
            )
        )
        for entry in entries:
            await accept(runtime_ports(), conversation_id, user_id, entry)
    except Exception as e:
        # Swallowed deliberately (see above), but logged at error: nothing
        # retries this, so the thread is permanently missing the introduction
        # GAIA already sent. At warning it never reached an error dashboard.
        log.error(
            "could not persist the first-contact exchange",
            user={"id": user_id},
            provider=body.platform,
            error=str(e),
            error_type=type(e).__name__,
        )


@router.get(
    "/link-token-info/{token}",
    status_code=200,
    summary="Get Link Token Display Info",
    description="Return non-sensitive display metadata for a pending link token.",
    responses=error_responses({404: "Token not found or expired"}),
)
async def get_link_token_info(token: str) -> LinkTokenInfoResponse:
    """Return display metadata from a link token for the confirmation page.

    The token itself is the credential — no additional auth required.
    Only returns non-sensitive display fields (platform, username, display_name).
    Does NOT consume the token.
    """
    log.set(operation="get_link_token_info")
    redis_client = redis_cache.client
    token_key = f"{PLATFORM_LINK_TOKEN_PREFIX}:{token}"
    data = await redis_client.hgetall(token_key)
    if not data:
        # The route is unauthenticated and the token in the path is the whole
        # credential, so a miss is a probe against the link flow — recorded with
        # the outcome, never with the token that was presented.
        log.audit(
            "platform link token lookup rejected",
            actor=AUDIT_ACTOR_UNAUTHENTICATED,
            reason="unknown_or_expired_token",
        )
        raise HTTPException(status_code=404, detail="Token not found or expired")
    record = LinkTokenRecord.model_validate(data)
    log.set(platform=record.platform)
    log.audit(
        "platform link token presented",
        actor=AUDIT_ACTOR_UNAUTHENTICATED,
        provider=record.platform,
    )
    log.set(outcome="success")
    return LinkTokenInfoResponse(
        platform=record.platform,
        username=record.username,
        display_name=record.display_name,
    )
