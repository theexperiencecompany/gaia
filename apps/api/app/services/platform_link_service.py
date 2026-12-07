"""Manage platform account linking (Discord, Slack, Telegram, WhatsApp).

Storage contract: platform_links.{platform} is always a dict with at minimum an "id" key
containing the platform user ID as a non-empty plain string. Optional keys: "username",
"display_name". Any document storing a non-dict value (legacy string/int) is treated as
unlinked.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict
from redis.exceptions import RedisError

from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException
from app.config.settings import settings
from app.constants.platform_links import (
    DAY_ZERO_HELLO_TASK,
    IMESSAGE_PENDING_REGISTRATION_TTL,
    LINK_CONFLICT_ACCOUNT_HAS_OTHER,
    LINK_CONFLICT_PLATFORM_TAKEN,
    LINKED_USERS_PAGE_SIZE,
    Platform,
)
from app.db.redis import redis_cache
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.pending_platform_registrations import (
    pending_platform_registration_repository,
)
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.decorators import enforce_rate_limit
from app.models.payment_models import PlanType
from app.models.platform_models import (
    DisconnectPlatformResponse,
    InitiatePlatformConnectResponse,
    PlatformLinkEntry,
    PlatformLinkResult,
)
from app.models.user_models import AuthenticatedUser, PlatformLinkRecord, UserDocument
from app.services.analytics_service import capture
from app.services.bot_service import BotService
from app.services.oauth.oauth_state_service import create_oauth_state
from app.services.payments.payment_service import payment_service
from app.services.photon.photon_client import (
    redirect_deep_link,
    register_shared_user,
    unregister_shared_user,
)
from app.utils.auth_utils import bot_user_cache_key
from app.utils.errors import AppError, create_error
from app.utils.log_identifiers import hash_platform_user_id
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import UserId
from shared.py.analytics.catalog.bots import BotChatOpened
from shared.py.analytics.catalog.integrations import IntegrationDisconnected
from shared.py.wide_events import log

# One job id per user: ARQ skips an id already queued, running or holding its result, so
# two links landing together queue one hello instead of two workers both greeting.
DAY_ZERO_HELLO_JOB_ID = "day_zero_hello:{user_id}"


async def _enqueue_day_zero_hello(user_id: str, platform: str) -> None:
    """Enqueue GAIA's first-hello job for a freshly linked chat platform, once per user.

    Best-effort: a Redis outage must not fail the link, so it is logged and the
    link proceeds.
    """
    try:
        pool = await RedisPoolManager.get_pool()
        await enqueue_worker_job(
            pool,
            DAY_ZERO_HELLO_TASK,
            user_id,
            platform,
            _job_id=DAY_ZERO_HELLO_JOB_ID.format(user_id=user_id),
        )
    except RedisError as e:
        log.warning(
            "platform_link.day_zero_enqueue_failed",
            user_id=user_id,
            platform=platform,
            error=str(e),
        )


PREMIUM_PLATFORMS: frozenset[str] = frozenset({Platform.IMESSAGE.value})

IMESSAGE_REGISTRATION_FEATURE_KEY = "imessage_registration"


class _StoredPlatformLink(BaseModel):
    """One platform_links entry as stored; a legacy numeric id reads as its string."""

    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True)

    id: str | None = None
    username: str | None = None
    display_name: str | None = None


class _LinkProfile(BaseModel):
    """The optional profile fields a caller hands link_account."""

    model_config = ConfigDict(extra="ignore")

    username: str | None = None
    display_name: str | None = None


def _stored_link(user: UserDocument | None, platform: str) -> _StoredPlatformLink | None:
    """Parse the stored link for platform; None when absent or a legacy non-dict value."""
    stored = (user.platform_links or {}).get(platform) if user else None
    return _StoredPlatformLink.model_validate(stored) if isinstance(stored, dict) else None


class PlatformAccountTakenError(ValueError):
    """Raised when the platform account already belongs to a different GAIA user.

    Distinct from AccountHasDifferentPlatformError: the conflict is on the
    platform side, and the person linking has to free the platform account.
    """


class AccountHasDifferentPlatformError(ValueError):
    """Raised when this GAIA account already has a different account on this platform.

    Distinct from PlatformAccountTakenError: nobody else is involved, and
    the fix is on the GAIA side. Telling this person to "disconnect it from the
    other GAIA account" sends them looking for an account that does not exist.
    """


def link_conflict_error(
    e: PlatformAccountTakenError | AccountHasDifferentPlatformError,
) -> AppError:
    """Map a link conflict to its 409, with a distinct code per side of the conflict.

    Conflating the two misdirected users to fix the wrong account.
    """
    if isinstance(e, PlatformAccountTakenError):
        return create_error(
            message=str(e),
            why="the platform account is already linked to a different GAIA account",
            fix="disconnect it from the other account, or link a different one",
            status_code=409,
            code=LINK_CONFLICT_PLATFORM_TAKEN,
        )
    return create_error(
        message=str(e),
        why="this GAIA account already has a different account on this platform",
        fix="disconnect the one you already have in settings, then link this one",
        status_code=409,
        code=LINK_CONFLICT_ACCOUNT_HAS_OTHER,
    )


async def _release_imessage_number(user_id: str, phone_number: str) -> bool:
    """Release the number to Photon's pool; False when Photon could not be reached.

    A Photon failure only warns: every caller has already committed the GAIA-side
    change, and the number is retried by the abandoned-registration sweep.
    """
    try:
        released = await unregister_shared_user(phone_number)
    except AppError as e:
        log.warning(
            "imessage photon unregister failed",
            user={"id": user_id},
            provider=Platform.IMESSAGE.value,
            error=str(e),
            error_type=type(e).__name__,
        )
        return False

    if released:
        log.audit(
            "imessage number unregistered",
            actor=user_id,
            provider=Platform.IMESSAGE.value,
        )
    return True


async def register_pending_imessage_number(user_id: str, phone_number: str) -> None:
    """Record a Photon registration that is waiting for the user to text /auth.

    Swapping numbers releases the previous one: the user who mistyped their
    number and retried must not leave the first registration holding a pool seat.
    """
    pending = await pending_platform_registration_repository.get_for_user(
        user_id, Platform.IMESSAGE.value
    )
    if pending is not None and pending.platform_user_id != phone_number:
        await _release_imessage_number(user_id, pending.platform_user_id)

    recorded = await pending_platform_registration_repository.record(
        user_id=user_id,
        platform=Platform.IMESSAGE,
        platform_user_id=phone_number,
        created_at=datetime.now(UTC),
    )
    if recorded is None:
        raise create_error(
            message="That number is already being connected on another account",
            why=f"a pending {Platform.IMESSAGE.value} registration for this number belongs to a different GAIA user",
            fix="finish or disconnect the other account's iMessage setup, or use a different number",
            status_code=409,
        )


async def _clear_pending_imessage_registration(user_id: str, linked_phone_number: str) -> None:
    """Retire the pending record once the link lands, releasing a stale number.

    The registered and linked numbers differ when a user registers one handle and
    texts /auth from another — the registered one is then abandoned by definition.
    """
    pending = await pending_platform_registration_repository.get_for_user(
        user_id, Platform.IMESSAGE.value
    )
    if pending is None:
        return

    await pending_platform_registration_repository.delete_for_user(user_id, Platform.IMESSAGE.value)
    if pending.platform_user_id != linked_phone_number:
        await _release_imessage_number(user_id, pending.platform_user_id)


async def _is_linked_number(user_id: str, phone_number: str) -> bool:
    """Whether phone_number is the user's live iMessage link right now."""
    linked = await PlatformLinkService.get_linked_platforms(user_id)
    entry: PlatformLinkEntry | None = linked.get(Platform.IMESSAGE.value)
    return entry is not None and entry["platformUserId"] == phone_number


async def reap_abandoned_imessage_registrations(now: datetime) -> int:
    """Release every Photon number registered before the TTL and never linked.

    A record whose release fails is kept so the next sweep retries it — deleting
    it would strand that pool seat with nothing left pointing at it.
    """
    cutoff = now - IMESSAGE_PENDING_REGISTRATION_TTL
    abandoned = await pending_platform_registration_repository.find_older_than(
        Platform.IMESSAGE.value, cutoff
    )

    reaped = 0
    for record in abandoned:
        if await _is_linked_number(record.user_id, record.platform_user_id):
            # The link landed after the record was written (a /auth that raced the
            # sweep, or a connect re-run by an already-linked user): the number is
            # in use, so the record is stale bookkeeping — never a seat to release.
            await pending_platform_registration_repository.delete_by_platform_user_id(
                Platform.IMESSAGE.value, record.platform_user_id
            )
            continue

        if not await _release_imessage_number(record.user_id, record.platform_user_id):
            continue
        await pending_platform_registration_repository.delete_by_platform_user_id(
            Platform.IMESSAGE.value, record.platform_user_id
        )
        log.audit(
            "imessage abandoned registration reaped",
            actor=record.user_id,
            provider=Platform.IMESSAGE.value,
        )
        reaped += 1
    return reaped


async def platform_requires_upgrade(user_id: str, platform: str) -> bool:
    """Return True when platform is Pro-only and user_id is on the free plan."""
    if platform not in PREMIUM_PLATFORMS:
        return False
    return await payment_service.get_cached_plan_type(user_id) == PlanType.FREE


async def require_platform_plan(user_id: str, platform: str) -> None:
    """Raise the standard 429 upsell when a free user tries to link a paid-only platform."""
    if await platform_requires_upgrade(user_id, platform):
        log.info(
            "platform linking refused — paid-only platform",
            user={"id": user_id},
            provider=platform,
            payment={"operation": "platform_plan_gate"},
        )
        raise RateLimitExceededException(
            feature=f"{platform}_linking",
            plan_required=PlanType.PRO.value,
            current_plan=PlanType.FREE.value,
        )


async def start_platform_connect(
    user_id: str,
    platform: str,
    phone: str | None = None,
) -> InitiatePlatformConnectResponse:
    """Build whatever platform's connect flow needs: an OAuth URL or manual /auth instructions.

    Shared by the settings-page endpoint and the agent's manage_linked_account
    tool so both surfaces offer exactly the same flows. Raises AppError on an
    unsupported platform, plan-gated platform, or missing iMessage phone.
    """
    if not Platform.is_valid(platform):
        raise create_error(
            message=f"Unsupported platform '{platform}'",
            fix=f"Use one of: {', '.join(Platform.values())}",
            status_code=400,
        )
    await require_platform_plan(user_id, platform)

    # Discord OAuth flow
    if platform == Platform.DISCORD.value and settings.DISCORD_OAUTH_CLIENT_ID:
        state = await create_oauth_state(
            user_id=user_id,
            redirect_path="/settings?section=linked-accounts",
            integration_id="discord",
        )
        auth_url = (
            f"https://discord.com/api/oauth2/authorize"
            f"?client_id={settings.DISCORD_OAUTH_CLIENT_ID}"
            f"&redirect_uri={quote(settings.DISCORD_OAUTH_REDIRECT_URI)}"
            f"&response_type=code"
            f"&scope=identify"
            f"&state={state}"
        )
        return InitiatePlatformConnectResponse(
            auth_url=auth_url, auth_type="oauth", instructions=None, action_link=None
        )

    # Slack OAuth flow
    if platform == Platform.SLACK.value and settings.SLACK_OAUTH_CLIENT_ID:
        state = await create_oauth_state(
            user_id=user_id,
            redirect_path="/settings?section=linked-accounts",
            integration_id="slack",
        )
        auth_url = (
            f"https://slack.com/oauth/v2/authorize"
            f"?client_id={settings.SLACK_OAUTH_CLIENT_ID}"
            f"&redirect_uri={quote(settings.SLACK_OAUTH_REDIRECT_URI)}"
            f"&user_scope=identity.basic"
            f"&state={state}"
        )
        return InitiatePlatformConnectResponse(
            auth_url=auth_url, auth_type="oauth", instructions=None, action_link=None
        )

    # Telegram manual flow (no OAuth)
    if platform == Platform.TELEGRAM.value:
        bot_username = settings.telegram_bot_username
        if not bot_username:
            raise create_error(
                message="telegram connect is not configured",
                fix="The instance administrator adds a Telegram bot with 'gaia bots add telegram'.",
                status_code=501,
            )
        return InitiatePlatformConnectResponse(
            auth_url=None,
            auth_type="manual",
            instructions=(
                f"Open Telegram and message @{bot_username} with /auth to link your account."
            ),
            action_link=f"https://t.me/{bot_username}",
        )

    # WhatsApp manual flow (no OAuth)
    if platform == Platform.WHATSAPP.value:
        whatsapp_number = settings.WHATSAPP_PHONE_NUMBER
        return InitiatePlatformConnectResponse(
            auth_url=None,
            auth_type="manual",
            instructions=(
                "Open WhatsApp and send /auth to the GAIA WhatsApp number to link your account."
            ),
            action_link=f"https://wa.me/{whatsapp_number}" if whatsapp_number else None,
        )

    # Only unconfigured-OAuth platforms (discord/slack without client ids) get here.
    if platform in (Platform.DISCORD.value, Platform.SLACK.value):
        raise create_error(
            message=f"{platform} connect is not configured",
            fix="Connect this platform from the GAIA settings page once OAuth is set up",
            status_code=501,
        )

    # iMessage manual flow: Photon's shared pool only delivers to registered
    # numbers, so the user's phone must be allowlisted before they can text.
    if not phone:
        raise create_error(
            message="A phone number in E.164 format (e.g. +15551234567) is required for iMessage.",
            why="Photon's shared pool delivers only to allowlisted numbers",
            fix="Pass a phone number in E.164 format (e.g. +15551234567)",
            status_code=422,
        )
    await enforce_rate_limit(user_id, IMESSAGE_REGISTRATION_FEATURE_KEY)
    photon_user = await register_shared_user(phone)
    # Recorded before the user is sent off to text /auth: an unrecorded
    # registration that is never linked holds its pool seat with nothing
    # left pointing at it.
    await register_pending_imessage_number(user_id, phone)
    log.audit(
        "imessage number registered for linking",
        actor=user_id,
        provider=platform,
    )
    return InitiatePlatformConnectResponse(
        auth_type="manual",
        instructions=(
            "Text /auth to your GAIA iMessage number from the phone you just registered."
        ),
        action_link=redirect_deep_link(photon_user.id),
        contact_number=photon_user.assignedPhoneNumber,
    )


async def _require_linked_entry(user_id: str, platform: str) -> PlatformLinkEntry:
    """Return the user's link on platform, or raise a 404 naming what is actually linked."""
    linked = await PlatformLinkService.get_linked_platforms(user_id)
    entry = linked.get(platform)
    if entry is None:
        raise create_error(
            message=f"No {platform} account is linked",
            fix="Check account/linked-accounts for what is actually connected",
            status_code=404,
        )
    return entry


async def disconnect_platform_account(user_id: str, platform: str) -> DisconnectPlatformResponse:
    """Unlink platform from the user and clear the bot auth cache entry.

    Shared by the settings-page endpoint and the agent's manage_linked_account
    tool so every unlink path gets the same cleanup. Raises AppError (404) when
    the unlink fails.
    """
    # Read platform_user_id before unlinking so we can clear the bot auth cache.
    # A missing link is a 404, not a no-op "disconnected": the agent would tell
    # the user something that was never linked is now gone.
    entry: PlatformLinkEntry = await _require_linked_entry(user_id, platform)
    platform_user_id = entry["platformUserId"]

    try:
        result = await PlatformLinkService.unlink_account(user_id, platform)
    except ValueError as e:
        # No raw identifiers or provider error text in the audit — the actor
        # and outcome are what make a rejected attempt findable.
        log.audit(
            "platform account unlink rejected",
            actor=user_id,
            provider=platform,
            reason="unlink_failed",
            error_type=type(e).__name__,
        )
        raise create_error(message=str(e), status_code=404) from e

    log.audit(
        "platform account unlinked",
        actor=user_id,
        resource=hash_platform_user_id(platform_user_id),
        provider=platform,
    )
    capture(UserId(user_id), IntegrationDisconnected(integration_id=platform))

    if platform_user_id:
        await redis_cache.client.delete(bot_user_cache_key(platform, platform_user_id))

    return result


async def open_platform_chat(user_id: str, platform: str, user: AuthenticatedUser) -> str:
    """Return the linked platform's DM conversation, creating it before its first message."""
    entry: PlatformLinkEntry = await _require_linked_entry(user_id, platform)
    conversation_id = await BotService.get_or_create_session(
        platform, entry["platformUserId"], None, user, is_dm=True
    )
    capture(UserId(user_id), BotChatOpened(platform=platform))
    return conversation_id


def linked_platforms_of(user: UserDocument) -> dict[str, PlatformLinkEntry]:
    """Return a loaded user's linked platforms, keyed by platform name in Platform order.

    Only platforms stored as a dict with a non-empty "id" are returned; legacy
    string/int values are skipped. Split out from
    PlatformLinkService.get_linked_platforms so callers that already hold the
    document (onboarding completion) do not pay for a second read.
    """
    connected_at = user.platform_links_connected_at or {}

    result: dict[str, PlatformLinkEntry] = {}
    for platform in Platform.values():
        stored = _stored_link(user, platform)
        if stored is not None and stored.id:
            result[platform] = {
                "platform": platform,
                "platformUserId": stored.id,
                "username": stored.username,
                "displayName": stored.display_name,
                "connectedAt": linked_at.isoformat()
                if (linked_at := connected_at.get(platform))
                else None,
            }

    return result


class PlatformLinkService:
    """Service for platform account linking operations."""

    @staticmethod
    async def list_platform_user_ids(platform: str) -> list[str]:
        """List the platform_user_ids of every account linked to the given platform.

        Used by bots (e.g. Discord) to pre-warm DM-channel caches on startup so
        inbound DMs resolve even on a cold restart. Read a page at a time.
        """
        ids: list[str] = []
        while page := await user_repository.list_platform_user_ids(
            platform, limit=LINKED_USERS_PAGE_SIZE, after=ids[-1] if ids else None
        ):
            ids.extend(page)
        return ids

    @staticmethod
    async def ensure_linkable(
        user_id: str, platform: str, platform_user_id: str
    ) -> _StoredPlatformLink | None:
        """Raise the link conflict that would block linking; returns the user's current link on this platform.

        Writes nothing, so a caller linking several platforms can check them all first.
        """
        existing = await user_repository.get_by_platform_id(platform, platform_user_id)
        if existing and existing.id != user_id:
            raise PlatformAccountTakenError(
                f"This {platform} account is already linked to another GAIA user"
            )
        user = await user_repository.get(user_id)
        prior_link = _stored_link(user, platform)
        if prior_link is not None and prior_link.id and prior_link.id != platform_user_id:
            raise AccountHasDifferentPlatformError(
                f"Your account already has a different {platform} account linked"
            )
        return prior_link

    @staticmethod
    async def link_account(
        user_id: str,
        platform: str,
        platform_user_id: str,
        # A Mapping, not a dict: the OAuth callback path builds one whose values
        # may be None (a provider that omits a username), and dict's invariance
        # would then reject the dict[str, str] the token path builds.
        profile: Mapping[str, str | None] | None = None,
    ) -> PlatformLinkResult:
        """Link a platform account to a GAIA user.

        Stores the link as a dict {"id", "username"?, "display_name"?}. Raises
        ValueError if the id is empty, the user is not found, or either side is
        already linked to a different account.
        """
        platform_user_id = str(platform_user_id).strip()
        if not platform_user_id:
            raise ValueError("platform_user_id must not be empty")

        prior_link = await PlatformLinkService.ensure_linkable(user_id, platform, platform_user_id)

        now = datetime.now(UTC)

        # Build the stored dict value
        link_value: PlatformLinkRecord = {"id": platform_user_id}
        if profile:
            parsed_profile = _LinkProfile.model_validate(profile)
            if parsed_profile.username:
                link_value["username"] = parsed_profile.username
            if parsed_profile.display_name:
                link_value["display_name"] = parsed_profile.display_name

        result = await user_repository.link_platform(user_id, platform, link_value, now)
        if result is None:
            raise ValueError("User not found")

        if platform == Platform.IMESSAGE.value:
            await _clear_pending_imessage_registration(user_id, platform_user_id)

        previously_linked_same = prior_link is not None and prior_link.id == platform_user_id

        # A brand-new chat link is the day-zero moment: greet the user once. The
        # task guards itself (once ever, young account, still linked), so a
        # same-id relink never re-greets.
        if not previously_linked_same:
            await _enqueue_day_zero_hello(user_id, platform)

        return PlatformLinkResult(
            status="linked",
            platform=platform,
            platform_user_id=platform_user_id,
            connected_at=now.isoformat(),
            # True only when this call created a brand-new link (not a re-link of
            # the same id) — lets the caller fire a one-off "connected" greeting.
            is_new_link=not previously_linked_same,
        )

    @staticmethod
    async def unlink_account(user_id: str, platform: str) -> DisconnectPlatformResponse:
        """Unlink a platform account from a GAIA user. Raises ValueError if the user is not found.

        Owns the Photon cleanup for iMessage so every unlink path gets it — the
        settings page and the bot's own /unlink both land here.
        """
        # Read before the link is removed, or the number to release is already gone.
        linked = await PlatformLinkService.get_linked_platforms(user_id)
        entry: PlatformLinkEntry | None = linked.get(platform)
        pending = await pending_platform_registration_repository.get_for_user(user_id, platform)

        # A session outlives nothing but its link: left in place, the next GAIA user this
        # account links to continues this user's conversation and agent thread. Ended before
        # the link is removed, because the link is the only record of which sessions are this user's.
        @unit_of_work
        async def unlink() -> None:
            if entry is not None:
                await bot_session_repository.delete_for_platform_user(
                    platform=platform, platform_user_id=entry["platformUserId"]
                )
            if await user_repository.unlink_platform(user_id, platform) is None:
                raise ValueError("User not found")
            if platform != Platform.IMESSAGE.value:
                await pending_platform_registration_repository.delete_for_user(user_id, platform)

        await unlink()

        if platform != Platform.IMESSAGE.value:
            return DisconnectPlatformResponse(status="disconnected", platform=platform)

        # Every number with a Photon seat, not just the linked one — a second
        # connect run can leave the first still holding a seat, and deleting the
        # pending record without releasing it strands that seat unswept.
        seats: list[str] = []
        if pending is not None:
            seats.append(pending.platform_user_id)
        if entry and entry["platformUserId"] not in seats:
            seats.append(entry["platformUserId"])

        unreleased = [
            number for number in seats if not await _release_imessage_number(user_id, number)
        ]

        # Photon unreachable: hand the number back to the pending record so the
        # sweep retries it (see reap_abandoned_imessage_registrations). Deleting
        # the record instead made a failed release of a LINKED number unrecoverable.
        if not unreleased:
            await pending_platform_registration_repository.delete_for_user(user_id, platform)
        else:
            await pending_platform_registration_repository.record(
                user_id=user_id,
                platform=Platform.IMESSAGE,
                platform_user_id=unreleased[0],
                created_at=datetime.now(UTC),
            )
            # One record per user and platform, so any further unreleased
            # number has nowhere to live. Say so loudly rather than dropping it
            # in silence — those need releasing on Photon by hand.
            if len(unreleased) > 1:
                log.error(
                    "imessage seats left registered with nothing tracking them",
                    user={"id": user_id},
                    provider=Platform.IMESSAGE.value,
                    stranded=len(unreleased) - 1,
                    # Named, not just counted: the pending record holds only the
                    # first, so nothing else records these and "release them by
                    # hand" is not actionable without knowing which.
                    untracked=unreleased[1:],
                    fix="release these numbers on Photon by hand; the sweep cannot see them",
                )

        return DisconnectPlatformResponse(status="disconnected", platform=platform)

    @staticmethod
    async def get_linked_platforms(user_id: str) -> dict[str, PlatformLinkEntry]:
        """Get all linked platforms for a user, mapping platform name to connection details."""
        user = await user_repository.get(user_id)
        return {} if user is None else linked_platforms_of(user)
