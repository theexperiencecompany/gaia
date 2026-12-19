"""Business logic for bot chat sessions, rate limiting, and conversation management."""

from uuid import uuid4

from fastapi import HTTPException

from app.config.rate_limits import PRIMARY_METERED_FEATURE
from app.db.redis import redis_cache
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversations import conversation_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.decorators import enforce_cost_budget, enforce_tiered_limit
from app.models.bot_models import BotSessionDocument
from app.models.chat_models import ConversationModel, ConversationSource
from app.models.user_models import AuthenticatedUser
from app.services.bot_session_merge import apply_merge, plan_merge
from app.services.conversation_service import create_conversation_service
from app.services.limit_upsell import capture_limit_hit
from app.utils.errors import ConversationIdTakenError
from app.utils.log_identifiers import hash_platform_user_id
from shared.py.analytics import PlatformIdentity
from shared.py.wide_events import log

# Constants
BOT_RATE_LIMIT = 20  # requests per minute per user
BOT_RATE_WINDOW = 60  # seconds


class BotService:
    """Service for bot-related operations."""

    @staticmethod
    async def enforce_rate_limit(platform: str, platform_user_id: str) -> None:
        """Enforce per-platform-user rate limiting for bot requests.

        Raises HTTPException (429) when the limit is exceeded.
        """
        key = f"bot_ratelimit:{platform}:{platform_user_id}"
        try:
            if redis_cache.redis:
                count = await redis_cache.redis.incr(key)
                if count == 1:
                    await redis_cache.redis.expire(key, BOT_RATE_WINDOW)
                if count > BOT_RATE_LIMIT:
                    capture_limit_hit(
                        PlatformIdentity(platform, platform_user_id),
                        PRIMARY_METERED_FEATURE,
                        None,
                        window="burst",
                    )
                    raise HTTPException(
                        status_code=429,
                        detail="Rate limit exceeded. Please wait before sending more messages.",
                    )
        except HTTPException:
            raise
        except Exception as e:
            # Intentional fail-open: if Redis is down, let the request through rather
            # than block legitimate users — bot rate limiting is a nice-to-have, not
            # a hard guarantee.
            log.warning(
                "Rate limit check failed, failing open",
                platform=platform,
                user_hash=hash_platform_user_id(platform_user_id),
                error=str(e),
                error_type=type(e).__name__,
            )

    @staticmethod
    def build_session_key(platform: str, platform_user_id: str, channel_id: str | None) -> str:
        """Return the one key a (platform, user, channel) conversation lives under.

        No channel_id means DM: backend delivery only knows the platform user
        id, and Telegram's own DM chat id equals it too. Discord/Slack DM
        channel ids do NOT equal the user id, so get_or_create_session drops
        the channel for a flagged inbound DM before calling this.
        """
        return f"{platform}:{platform_user_id}:{channel_id or platform_user_id}"

    @staticmethod
    async def _absorb_channel_keyed_dm(
        platform: str, platform_user_id: str, channel_id: str | None
    ) -> None:
        """Fold a DM session keyed by its platform channel onto the user-id key.

        Discord/Slack DMs used to fork (channel-keyed row vs user-id-keyed
        row) before the bot flagged DMs. Idempotent: after the first flagged
        message merges the channel-keyed row onto the canonical key, no
        channel-keyed row remains to merge again.
        """
        if not channel_id or channel_id == platform_user_id:
            return
        legacy_key = BotService.build_session_key(platform, platform_user_id, channel_id)
        legacy = await bot_session_repository.get_by_session_key(legacy_key)
        if legacy is None:
            return
        canonical_key = BotService.build_session_key(platform, platform_user_id, None)
        canonical = await bot_session_repository.get_by_session_key(canonical_key)
        merge = plan_merge(legacy, canonical, canonical_key)
        if merge is None:
            return
        landed = await apply_merge(merge)
        log.info(
            "folded channel-keyed DM session onto the user-id key",
            action=merge.action.value,
            landed=landed,
            legacy_key=legacy_key,
            canonical_key=canonical_key,
            surviving_conversation_id=merge.surviving_conversation_id,
            orphaned_conversation_id=merge.orphaned_conversation_id,
        )

    @staticmethod
    async def get_or_create_session(
        platform: str,
        platform_user_id: str,
        channel_id: str | None,
        user: AuthenticatedUser,
        *,
        is_dm: bool = False,
    ) -> str:
        """Return the conversation id for this bot session, creating one if needed.

        channel_id=None means the session is a DM.
        """
        if is_dm:
            await BotService._absorb_channel_keyed_dm(platform, platform_user_id, channel_id)
            channel_id = None
        session_key = BotService.build_session_key(platform, platform_user_id, channel_id)

        # The conversation and the session naming it commit together. A racing first message
        # waits on this one's session key, then reads its session and discards its own chat.
        @unit_of_work
        async def claim() -> tuple[BotSessionDocument | None, BotSessionDocument]:
            existing = await bot_session_repository.get_by_session_key(session_key)
            conversation_id = str(uuid4()) if existing is None else existing.conversation_id
            if existing is not None and not await conversation_repository.exists(
                conversation_id, user_id=user.user_id
            ):
                # A session left behind by the platform account's previous owner: never theirs to read.
                raise ConversationIdTakenError(
                    message=f"bot session {session_key} names another user's conversation",
                    meta={"conversation_id": conversation_id},
                )
            if existing is None:
                await create_conversation_service(
                    ConversationModel(
                        conversation_id=conversation_id,
                        description=f"{platform.capitalize()} Chat",
                        source=ConversationSource(platform),
                    ),
                    user,
                )
            session = await bot_session_repository.claim_session(
                session_key=session_key,
                platform=platform,
                platform_user_id=platform_user_id,
                channel_id=channel_id,
                candidate_conversation_id=conversation_id,
            )
            if session.conversation_id != conversation_id:
                current_unit().discard()
            return existing, session

        existing, session = await claim()

        log.set(
            bot={
                "platform": platform,
                "session_key": session_key,
                "conversation_id": session.conversation_id,
                "session_status": "existing" if existing else "new",
            }
        )
        return session.conversation_id

    @staticmethod
    async def reset_session(
        platform: str,
        platform_user_id: str,
        channel_id: str | None,
        user: AuthenticatedUser,
        *,
        is_dm: bool = False,
    ) -> str:
        """Delete the session and return a freshly created conversation id."""

        @unit_of_work
        async def forget() -> str | None:
            if is_dm:
                # The channel-keyed legacy row IS this DM: left in place, the next
                # inbound merge would resurrect the conversation the user just reset.
                legacy_key = BotService.build_session_key(platform, platform_user_id, channel_id)
                await bot_session_repository.delete_by_session_key(legacy_key)
            kept_channel = None if is_dm else channel_id
            session_key = BotService.build_session_key(platform, platform_user_id, kept_channel)
            await bot_session_repository.delete_by_session_key(session_key)
            return kept_channel

        return await BotService.get_or_create_session(
            platform, platform_user_id, await forget(), user
        )


async def charge_bot_turn(user_id: str) -> None:
    """Charge quota and the day's budget for one bot turn, refusing it before any work starts.

    Mirrors what the web chat endpoint charges via @tiered_rate_limit, done
    manually since the caller here has no authenticated request to decorate.
    """
    await enforce_tiered_limit(user_id, "chat_messages")
    # Caps how expensive the day has been; the tiered limit above caps how many messages.
    await enforce_cost_budget(user_id, feature_key="chat_messages")
