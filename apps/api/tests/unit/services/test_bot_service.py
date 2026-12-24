"""Unit tests for BotService."""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, call, patch
from uuid import UUID

from fastapi import HTTPException
import pytest

from app.constants.platform_links import Platform
from app.models.bot_models import BotSessionDocument
from app.models.user_models import AuthenticatedUser
from app.services.bot_service import BOT_RATE_LIMIT, BOT_RATE_WINDOW, BotService
from app.utils.errors import ConversationIdTakenError
from shared.py.analytics import PlatformIdentity
from tests.helpers import last_await


def _session(
    conversation_id: str, *, session_key: str = "discord:user123:dm"
) -> BotSessionDocument:
    return BotSessionDocument(
        session_key=session_key,
        conversation_id=conversation_id,
        platform=Platform(session_key.split(":", 1)[0]),
        platform_user_id="user123",
        channel_id=None,
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_bot_repo() -> Iterator[MagicMock]:
    """Patch the bot_sessions repository so the session claim/delete is mocked; no session exists yet."""
    with patch("app.services.bot_service.bot_session_repository") as mock_repo:
        mock_repo.get_by_session_key = AsyncMock(return_value=None)
        yield mock_repo


@pytest.fixture
def mock_conversations() -> Iterator[MagicMock]:
    """Patch the conversation_repository so conversation reads are mocked."""
    with patch("app.services.bot_service.conversation_repository") as mock_repo:
        yield mock_repo


@pytest.fixture
def mock_redis() -> Iterator[MagicMock]:
    """Patch redis_cache with an async-mock Redis client for rate-limit tests."""
    with patch("app.services.bot_service.redis_cache") as mock_rc:
        mock_rc.redis = AsyncMock()
        yield mock_rc


@pytest.fixture
def mock_create_conversation() -> Iterator[AsyncMock]:
    """Patch create_conversation_service with an async mock for session creation."""
    with patch(
        "app.services.bot_service.create_conversation_service", new_callable=AsyncMock
    ) as mock_fn:
        yield mock_fn


@pytest.fixture
def mock_merge_repo() -> Iterator[MagicMock]:
    """Patch the repository handle apply_merge writes through."""
    with patch("app.services.bot_session_merge.bot_session_repository") as mock_repo:
        yield mock_repo


@pytest.fixture
def sample_user() -> AuthenticatedUser:
    """Provide a sample user with id, email and name for session tests."""
    return AuthenticatedUser(
        user_id="507f1f77bcf86cd799439011",
        email="test@example.com",
        name="Test User",
    )


# ---------------------------------------------------------------------------
# BotService.enforce_rate_limit
# ---------------------------------------------------------------------------


class TestEnforceRateLimit:
    """Tests for enforce_rate_limit Redis counting, the 429 cap, and fail-open behavior."""

    async def test_first_request_sets_expiry(self, mock_redis: MagicMock) -> None:
        mock_redis.redis.incr = AsyncMock(return_value=1)
        mock_redis.redis.expire = AsyncMock()

        await BotService.enforce_rate_limit("discord", "user123")

        mock_redis.redis.incr.assert_awaited_once_with("bot_ratelimit:discord:user123")
        mock_redis.redis.expire.assert_awaited_once_with(
            "bot_ratelimit:discord:user123", BOT_RATE_WINDOW
        )

    async def test_subsequent_request_no_expire(self, mock_redis: MagicMock) -> None:
        mock_redis.redis.incr = AsyncMock(return_value=5)

        await BotService.enforce_rate_limit("slack", "user456")

        mock_redis.redis.expire.assert_not_awaited()

    async def test_rate_limit_exceeded(self, mock_redis: MagicMock) -> None:
        mock_redis.redis.incr = AsyncMock(return_value=BOT_RATE_LIMIT + 1)

        with (
            patch("app.services.bot_service.capture_limit_hit") as hit,
            pytest.raises(HTTPException) as exc_info,
        ):
            await BotService.enforce_rate_limit("telegram", "user789")

        assert exc_info.value.status_code == 429
        hit.assert_called_once_with(
            PlatformIdentity("telegram", "user789"), "chat_messages", None, window="burst"
        )

    async def test_a_message_under_the_burst_limit_records_no_refusal(
        self, mock_redis: MagicMock
    ) -> None:
        mock_redis.redis.incr = AsyncMock(return_value=BOT_RATE_LIMIT)

        with patch("app.services.bot_service.capture_limit_hit") as hit:
            await BotService.enforce_rate_limit("telegram", "user789")

        hit.assert_not_called()

    async def test_rate_limit_at_boundary_passes(self, mock_redis: MagicMock) -> None:
        mock_redis.redis.incr = AsyncMock(return_value=BOT_RATE_LIMIT)

        # Should not raise
        await BotService.enforce_rate_limit("discord", "user123")

    async def test_redis_unavailable_fails_open(self) -> None:
        with patch("app.services.bot_service.redis_cache") as mock_rc:
            mock_rc.redis = None
            # Should not raise when Redis is unavailable
            await BotService.enforce_rate_limit("discord", "user123")

    async def test_redis_error_fails_open(self, mock_redis: MagicMock) -> None:
        mock_redis.redis.incr = AsyncMock(side_effect=ConnectionError("Redis down"))

        # Should not raise — fail open
        await BotService.enforce_rate_limit("discord", "user123")


# ---------------------------------------------------------------------------
# BotService.build_session_key
# ---------------------------------------------------------------------------


class TestBuildSessionKey:
    """The exact key each surface resolves.

    A DM has to key the same whether the caller came in from the chat (real channel id)
    or from a background delivery that only knows the platform link (no channel id) —
    otherwise one DM becomes two conversations.
    """

    #: The prod user whose Telegram chat forked across the two key formats.
    TELEGRAM_USER = "6222050155"

    def test_a_telegram_dm_keys_the_same_inbound_and_backend_originated(self) -> None:
        """Telegram's private chat id IS the user id, so an inbound message and a workflow delivery match."""
        inbound = BotService.build_session_key("telegram", self.TELEGRAM_USER, self.TELEGRAM_USER)
        backend_originated = BotService.build_session_key("telegram", self.TELEGRAM_USER, None)

        assert inbound == f"telegram:{self.TELEGRAM_USER}:{self.TELEGRAM_USER}"
        assert backend_originated == inbound

    def test_a_telegram_group_keys_on_the_group_chat(self) -> None:
        key = BotService.build_session_key("telegram", self.TELEGRAM_USER, "-1001234567890")
        assert key == f"telegram:{self.TELEGRAM_USER}:-1001234567890"

    def test_another_platform_keys_its_channel_the_same_way(self) -> None:
        assert BotService.build_session_key("discord", "user123", "channel456") == (
            "discord:user123:channel456"
        )
        assert BotService.build_session_key("slack", "user789", None) == "slack:user789:user789"

    def test_an_empty_channel_is_a_dm_not_a_channel_named_empty(self) -> None:
        assert BotService.build_session_key("telegram", "user000", "") == "telegram:user000:user000"


# ---------------------------------------------------------------------------
# BotService.get_or_create_session
# ---------------------------------------------------------------------------


class TestGetOrCreateSession:
    """Tests for get_or_create_session reuse, creation, source tagging and deleted-conversation recovery."""

    @staticmethod
    async def _claim_insert(
        *, candidate_conversation_id: str, session_key: str, **_: object
    ) -> BotSessionDocument:
        """Simulate a fresh claim: the session commits the candidate id."""
        return _session(candidate_conversation_id, session_key=session_key)

    async def test_returns_existing_session(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.get_by_session_key = AsyncMock(return_value=_session("conv-existing"))
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-existing"))
        mock_conversations.exists = AsyncMock(return_value=True)

        result = await BotService.get_or_create_session("discord", "user123", None, sample_user)

        assert result == "conv-existing"
        mock_conversations.exists.assert_awaited_once_with(
            "conv-existing", user_id=sample_user.user_id
        )

    async def test_creates_new_session_when_no_existing(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        # A fresh claim commits (and returns) the candidate conversation id.
        mock_bot_repo.claim_session = AsyncMock(side_effect=self._claim_insert)
        # No conversation document exists yet for the freshly-minted id.
        mock_conversations.exists = AsyncMock(return_value=False)

        result = await BotService.get_or_create_session("discord", "user123", None, sample_user)

        assert result is not None
        mock_create_conversation.assert_awaited_once()
        mock_bot_repo.claim_session.assert_awaited_once()

    async def test_sets_source_on_created_conversation(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """The platform-as-source is what the web list query's $nin filter uses to exclude it."""
        mock_bot_repo.claim_session = AsyncMock(side_effect=self._claim_insert)
        mock_conversations.exists = AsyncMock(return_value=False)

        await BotService.get_or_create_session("whatsapp", "user123", None, sample_user)

        conversation_model = mock_create_conversation.call_args[0][0]
        assert conversation_model.source is not None
        assert conversation_model.source.value == "whatsapp"

    async def test_conversation_description_uses_platform(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.claim_session = AsyncMock(side_effect=self._claim_insert)
        mock_conversations.exists = AsyncMock(return_value=False)

        await BotService.get_or_create_session("telegram", "user123", None, sample_user)

        call_args = mock_create_conversation.call_args
        conversation_model = call_args[0][0]
        assert conversation_model.description == "Telegram Chat"

    async def test_a_new_session_mints_a_uuid_conversation_the_session_and_chat_share(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.claim_session = AsyncMock(side_effect=self._claim_insert)

        result = await BotService.get_or_create_session("discord", "user123", None, sample_user)

        UUID(result)
        created, owner = last_await(mock_create_conversation).args
        assert created.conversation_id == result
        assert owner is sample_user
        claim = last_await(mock_bot_repo.claim_session).kwargs
        assert claim["candidate_conversation_id"] == result

    async def test_the_claim_carries_the_platform_user_and_channel(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.claim_session = AsyncMock(side_effect=self._claim_insert)

        await BotService.get_or_create_session("slack", "user123", "C42", sample_user)

        claim = last_await(mock_bot_repo.claim_session).kwargs
        assert claim["platform"] == "slack"
        assert claim["platform_user_id"] == "user123"
        assert claim["channel_id"] == "C42"

    async def test_a_session_naming_another_users_conversation_is_refused(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.get_by_session_key = AsyncMock(return_value=_session("conv-foreign"))
        mock_conversations.exists = AsyncMock(return_value=False)

        with pytest.raises(ConversationIdTakenError) as refused:
            await BotService.get_or_create_session("discord", "user123", None, sample_user)

        assert "discord:user123:user123" in refused.value.message
        assert refused.value.meta == {"conversation_id": "conv-foreign"}

    async def test_a_lost_claim_race_discards_the_conversation_this_call_made(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-winner"))
        unit = MagicMock()

        with patch("app.services.bot_service.current_unit", return_value=unit):
            result = await BotService.get_or_create_session("discord", "user123", None, sample_user)

        assert result == "conv-winner"
        unit.discard.assert_called_once_with()

    async def test_a_won_claim_keeps_the_conversation_this_call_made(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.claim_session = AsyncMock(side_effect=self._claim_insert)
        unit = MagicMock()

        with patch("app.services.bot_service.current_unit", return_value=unit):
            await BotService.get_or_create_session("discord", "user123", None, sample_user)

        unit.discard.assert_not_called()


# ---------------------------------------------------------------------------
# The DM flag: one DM, one session key, on every platform
# ---------------------------------------------------------------------------


class TestADmKeysOffTheUserWhateverItsChannelId:
    """Discord and Slack DM channel ids differ from the user id.

    An inbound DM used to key platform:<user>:<dm-channel> while workflow delivery keyed
    platform:<user>:<user> — one DM, two conversations, the second carrying none of the
    history. The bot now flags DMs, and a flagged claim keys off the user id and folds
    the channel-keyed row in.
    """

    DM_CHANNEL = "9876543210"

    @staticmethod
    def _row(session_key: str, conversation_id: str, updated_at: datetime) -> BotSessionDocument:
        return BotSessionDocument(
            session_key=session_key,
            conversation_id=conversation_id,
            platform=Platform(session_key.split(":", 1)[0]),
            platform_user_id="user123",
            channel_id=None,
            updated_at=updated_at,
        )

    async def test_a_flagged_dm_claims_the_user_id_key_not_the_channel(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.get_by_session_key = AsyncMock(side_effect=[None, _session("conv-dm")])
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-dm"))
        mock_conversations.exists = AsyncMock(return_value=True)

        await BotService.get_or_create_session(
            "discord", "user123", self.DM_CHANNEL, sample_user, is_dm=True
        )

        claim = last_await(mock_bot_repo.claim_session).kwargs
        assert claim["session_key"] == "discord:user123:user123"
        assert claim["channel_id"] is None

    async def test_an_unflagged_channel_message_still_keys_on_its_channel(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.get_by_session_key = AsyncMock(return_value=_session("conv-guild"))
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-guild"))
        mock_conversations.exists = AsyncMock(return_value=True)

        await BotService.get_or_create_session("discord", "user123", self.DM_CHANNEL, sample_user)

        claim = last_await(mock_bot_repo.claim_session).kwargs
        assert claim["session_key"] == f"discord:user123:{self.DM_CHANNEL}"
        # No DM merge: the one lookup is the session's own key.
        assert mock_bot_repo.get_by_session_key.await_args_list == [
            call(f"discord:user123:{self.DM_CHANNEL}")
        ]

    async def test_the_first_flagged_message_renames_the_channel_keyed_row(
        self,
        mock_bot_repo: MagicMock,
        mock_merge_repo: MagicMock,
        mock_conversations: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """The whole history sits under the channel-keyed row; the row moves and the conversation continues."""
        legacy = self._row(
            f"discord:user123:{self.DM_CHANNEL}", "conv-history", datetime(2026, 8, 20, tzinfo=UTC)
        )
        mock_bot_repo.get_by_session_key = AsyncMock(
            side_effect=[legacy, None, _session("conv-history")]
        )
        mock_merge_repo.rename_session_key = AsyncMock(return_value=True)
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-history"))
        mock_conversations.exists = AsyncMock(return_value=True)

        result = await BotService.get_or_create_session(
            "discord", "user123", self.DM_CHANNEL, sample_user, is_dm=True
        )

        assert result == "conv-history"
        mock_merge_repo.rename_session_key.assert_awaited_once_with(
            session_key=f"discord:user123:{self.DM_CHANNEL}",
            new_session_key="discord:user123:user123",
            channel_id="user123",
        )

    async def test_an_already_forked_dm_keeps_the_newer_conversation(
        self,
        mock_bot_repo: MagicMock,
        mock_merge_repo: MagicMock,
        mock_conversations: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """Both rows exist; the more recently used one wins and the stale row is dropped."""
        legacy = self._row(
            f"slack:user123:{self.DM_CHANNEL}", "conv-chat", datetime(2026, 8, 25, tzinfo=UTC)
        )
        canonical = self._row(
            "slack:user123:user123", "conv-delivery", datetime(2026, 8, 1, tzinfo=UTC)
        )
        mock_bot_repo.get_by_session_key = AsyncMock(
            side_effect=[legacy, canonical, _session("conv-chat")]
        )
        mock_merge_repo.repoint_conversation = AsyncMock()
        mock_merge_repo.delete_by_session_key = AsyncMock(return_value=1)
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-chat"))
        mock_conversations.exists = AsyncMock(return_value=True)

        await BotService.get_or_create_session(
            "slack", "user123", self.DM_CHANNEL, sample_user, is_dm=True
        )

        mock_merge_repo.repoint_conversation.assert_awaited_once_with(
            session_key="slack:user123:user123", conversation_id="conv-chat"
        )
        mock_merge_repo.delete_by_session_key.assert_awaited_once_with(
            f"slack:user123:{self.DM_CHANNEL}"
        )

    async def test_absorb_looks_up_the_legacy_key_then_the_canonical_key(
        self,
        mock_bot_repo: MagicMock,
        mock_merge_repo: MagicMock,
        mock_conversations: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """The two lookups must hit the exact legacy and canonical keys, in that order, or silently miss the row."""
        legacy = self._row(
            f"discord:user123:{self.DM_CHANNEL}", "conv-history", datetime(2026, 8, 20, tzinfo=UTC)
        )
        canonical = self._row(
            "discord:user123:user123", "conv-delivery", datetime(2026, 8, 1, tzinfo=UTC)
        )
        mock_bot_repo.get_by_session_key = AsyncMock(
            side_effect=[legacy, canonical, _session("conv-history")]
        )
        mock_merge_repo.repoint_conversation = AsyncMock()
        mock_merge_repo.delete_by_session_key = AsyncMock(return_value=1)
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-history"))
        mock_conversations.exists = AsyncMock(return_value=True)

        await BotService.get_or_create_session(
            "discord", "user123", self.DM_CHANNEL, sample_user, is_dm=True
        )

        assert mock_bot_repo.get_by_session_key.await_args_list[:2] == [
            call(f"discord:user123:{self.DM_CHANNEL}"),
            call("discord:user123:user123"),
        ]

    async def test_a_dm_whose_channel_is_the_user_id_needs_no_merge(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """Telegram and WhatsApp: the DM channel IS the user id, so there is no second key to fold in."""
        mock_bot_repo.get_by_session_key = AsyncMock(return_value=_session("conv-tg"))
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-tg"))
        mock_conversations.exists = AsyncMock(return_value=True)

        await BotService.get_or_create_session(
            "telegram", "user123", "user123", sample_user, is_dm=True
        )

        # No second key to fold in: the one lookup is the session's own key.
        assert mock_bot_repo.get_by_session_key.await_args_list == [
            call("telegram:user123:user123")
        ]
        claim = last_await(mock_bot_repo.claim_session).kwargs
        assert claim["session_key"] == "telegram:user123:user123"

    @pytest.mark.usefixtures("fake_redis")
    async def test_resetting_a_flagged_dm_clears_both_keys(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """Deleting only the user-id key would let the next merge resurrect the reset conversation."""
        mock_bot_repo.delete_by_session_key = AsyncMock()
        mock_bot_repo.get_by_session_key = AsyncMock(return_value=None)
        mock_bot_repo.claim_session = AsyncMock(side_effect=TestGetOrCreateSession._claim_insert)
        mock_conversations.exists = AsyncMock(return_value=False)

        await BotService.reset_session(
            "discord", "user123", self.DM_CHANNEL, sample_user, is_dm=True
        )

        deleted = [c.args[0] for c in mock_bot_repo.delete_by_session_key.await_args_list]
        assert deleted == [f"discord:user123:{self.DM_CHANNEL}", "discord:user123:user123"]
        # The channel must be normalized to None (not "") before minting the
        # fresh session, or the new session document stores an empty-string
        # channel_id instead of a real DM.
        claim = last_await(mock_bot_repo.claim_session).kwargs
        assert claim["channel_id"] is None


# ---------------------------------------------------------------------------
# BotService.reset_session
# ---------------------------------------------------------------------------


class TestResetSession:
    """Tests for reset_session deleting the old session and minting a fresh one."""

    async def test_deletes_existing_and_creates_new(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.delete_by_session_key = AsyncMock()
        mock_bot_repo.get_by_session_key = AsyncMock(return_value=None)
        mock_bot_repo.claim_session = AsyncMock(side_effect=TestGetOrCreateSession._claim_insert)
        mock_conversations.exists = AsyncMock(return_value=False)

        result = await BotService.reset_session("discord", "user123", None, sample_user)

        assert result is not None
        mock_bot_repo.delete_by_session_key.assert_awaited_once_with("discord:user123:user123")
        claim = last_await(mock_bot_repo.claim_session).kwargs
        assert (claim["session_key"], claim["platform_user_id"]) == (
            "discord:user123:user123",
            "user123",
        )
        assert last_await(mock_create_conversation).args[1] is sample_user

    async def test_resetting_a_channel_session_deletes_that_channels_key(
        self,
        mock_bot_repo: MagicMock,
        mock_conversations: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.delete_by_session_key = AsyncMock()
        mock_bot_repo.claim_session = AsyncMock(side_effect=TestGetOrCreateSession._claim_insert)
        mock_conversations.exists = AsyncMock(return_value=False)

        await BotService.reset_session("slack", "user123", "C42", sample_user)

        mock_bot_repo.delete_by_session_key.assert_awaited_once_with("slack:user123:C42")
