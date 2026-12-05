"""Unit tests for BotService."""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, call, patch

from fastapi import HTTPException
import pytest

from app.models.bot_models import BotSessionDocument
from app.models.user_models import AuthenticatedUser
from app.services.bot_service import BOT_RATE_LIMIT, BOT_RATE_WINDOW, BotService
from shared.py.analytics import PlatformIdentity


def _session(
    conversation_id: str | None, *, session_key: str = "discord:user123:dm"
) -> BotSessionDocument:
    return BotSessionDocument(
        session_key=session_key,
        conversation_id=conversation_id,
        platform=session_key.split(":", 1)[0],
        platform_user_id="user123",
        channel_id=None,
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_bot_repo() -> Iterator[MagicMock]:
    """Patch the bot_sessions repository so the session claim/delete is mocked."""
    with patch("app.services.bot_service.bot_session_repository") as mock_repo:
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


class OpenUnits:
    """Stands in for unit_of_work, recording which calls ran inside an open unit."""

    def __init__(self) -> None:
        self.depth = 0
        self.units = 0
        self.inside: list[str] = []

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[None]:
        self.depth += 1
        self.units += 1
        try:
            yield
        finally:
            self.depth -= 1

    def note(self, name: str) -> bool:
        """Record that name ran, and whether a unit was open."""
        if self.depth:
            self.inside.append(name)
        return bool(self.depth)


@pytest.fixture
def units() -> Iterator[OpenUnits]:
    recorder = OpenUnits()
    with patch("app.services.bot_service.unit_of_work", recorder):
        yield recorder


class TestGetOrCreateSession:
    """Tests for get_or_create_session reuse, creation, source tagging and a deleted chat's fresh start."""

    @staticmethod
    async def _claim_insert(
        *, candidate_conversation_id: str, session_key: str, **_: object
    ) -> BotSessionDocument:
        """Simulate a fresh claim: the session commits the candidate id."""
        return _session(candidate_conversation_id, session_key=session_key)

    async def test_returns_existing_session(
        self,
        mock_bot_repo: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-existing"))
        mock_bot_repo.repoint_conversation = AsyncMock()

        result = await BotService.get_or_create_session("discord", "user123", None, sample_user)

        assert result == "conv-existing"
        mock_create_conversation.assert_not_awaited()
        mock_bot_repo.repoint_conversation.assert_not_awaited()

    async def test_a_new_session_and_its_conversation_are_written_in_one_unit(
        self,
        mock_bot_repo: MagicMock,
        mock_create_conversation: AsyncMock,
        units: OpenUnits,
        sample_user: AuthenticatedUser,
    ) -> None:
        async def claimed(**kwargs: str) -> BotSessionDocument:
            units.note("claim")
            return await self._claim_insert(**kwargs)

        mock_bot_repo.claim_session = AsyncMock(side_effect=claimed)
        mock_create_conversation.side_effect = lambda *_a, **_k: units.note("create")

        result = await BotService.get_or_create_session("discord", "user123", None, sample_user)

        assert units.units == 1 and units.inside == ["claim", "create"]
        created = mock_create_conversation.await_args
        assert created is not None
        assert created.args[0].conversation_id == result
        # The doc belongs to the caller, never a placeholder user.
        assert created.args[1] is sample_user

    async def test_sets_source_on_created_conversation(
        self,
        mock_bot_repo: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """The platform-as-source is what the web list query's filter uses to exclude it."""
        mock_bot_repo.claim_session = AsyncMock(side_effect=self._claim_insert)

        await BotService.get_or_create_session("whatsapp", "user123", None, sample_user)

        conversation_model = mock_create_conversation.call_args[0][0]
        assert conversation_model.source is not None
        assert conversation_model.source.value == "whatsapp"

    async def test_conversation_description_uses_platform(
        self,
        mock_bot_repo: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.claim_session = AsyncMock(side_effect=self._claim_insert)

        await BotService.get_or_create_session("telegram", "user123", None, sample_user)

        assert mock_create_conversation.call_args[0][0].description == "Telegram Chat"

    async def test_a_session_whose_chat_was_deleted_starts_a_fresh_one_in_one_unit(
        self,
        mock_bot_repo: MagicMock,
        mock_create_conversation: AsyncMock,
        units: OpenUnits,
        sample_user: AuthenticatedUser,
    ) -> None:
        """The deleted chat's id is never reused: the session is repointed at a new one."""
        session_key = BotService.build_session_key("telegram", "user123", None)

        async def claimed(**_: str) -> BotSessionDocument:
            units.note("claim")
            return _session(None, session_key=session_key)

        mock_bot_repo.claim_session = AsyncMock(side_effect=claimed)
        mock_bot_repo.repoint_conversation = AsyncMock(
            side_effect=lambda **_: units.note("repoint")
        )
        mock_create_conversation.side_effect = lambda *_a, **_k: units.note("create")

        result = await BotService.get_or_create_session("telegram", "user123", None, sample_user)

        candidate = mock_bot_repo.claim_session.await_args.kwargs["candidate_conversation_id"]
        assert result == candidate
        mock_bot_repo.repoint_conversation.assert_awaited_once_with(
            session_key=session_key, conversation_id=result
        )
        assert mock_create_conversation.call_args[0][0].conversation_id == result
        assert units.units == 1 and units.inside == ["claim", "repoint", "create"]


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
            platform=session_key.split(":", 1)[0],
            platform_user_id="user123",
            channel_id=None,
            updated_at=updated_at,
        )

    async def test_a_flagged_dm_claims_the_user_id_key_not_the_channel(
        self,
        mock_bot_repo: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.get_by_session_key = AsyncMock(return_value=None)
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-dm"))

        await BotService.get_or_create_session(
            "discord", "user123", self.DM_CHANNEL, sample_user, is_dm=True
        )

        claim = mock_bot_repo.claim_session.await_args.kwargs
        assert claim["session_key"] == "discord:user123:user123"
        assert claim["channel_id"] is None

    async def test_an_unflagged_channel_message_still_keys_on_its_channel(
        self,
        mock_bot_repo: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-guild"))

        await BotService.get_or_create_session("discord", "user123", self.DM_CHANNEL, sample_user)

        claim = mock_bot_repo.claim_session.await_args.kwargs
        assert claim["session_key"] == f"discord:user123:{self.DM_CHANNEL}"
        mock_bot_repo.get_by_session_key.assert_not_called()

    async def test_the_first_flagged_message_renames_the_channel_keyed_row(
        self,
        mock_bot_repo: MagicMock,
        mock_merge_repo: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """The whole history sits under the channel-keyed row; the row moves and the conversation continues."""
        legacy = self._row(
            f"discord:user123:{self.DM_CHANNEL}", "conv-history", datetime(2026, 8, 20, tzinfo=UTC)
        )
        mock_bot_repo.get_by_session_key = AsyncMock(side_effect=[legacy, None])
        mock_merge_repo.rename_session_key = AsyncMock(return_value=True)
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-history"))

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
        sample_user: AuthenticatedUser,
    ) -> None:
        """Both rows exist; the more recently used one wins and the stale row is dropped."""
        legacy = self._row(
            f"slack:user123:{self.DM_CHANNEL}", "conv-chat", datetime(2026, 8, 25, tzinfo=UTC)
        )
        canonical = self._row(
            "slack:user123:user123", "conv-delivery", datetime(2026, 8, 1, tzinfo=UTC)
        )
        mock_bot_repo.get_by_session_key = AsyncMock(side_effect=[legacy, canonical])
        mock_merge_repo.repoint_conversation = AsyncMock()
        mock_merge_repo.delete_by_session_key = AsyncMock(return_value=1)
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-chat"))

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
        sample_user: AuthenticatedUser,
    ) -> None:
        """The two lookups must hit the exact legacy and canonical keys, in that order, or silently miss the row."""
        legacy = self._row(
            f"discord:user123:{self.DM_CHANNEL}", "conv-history", datetime(2026, 8, 20, tzinfo=UTC)
        )
        canonical = self._row(
            "discord:user123:user123", "conv-delivery", datetime(2026, 8, 1, tzinfo=UTC)
        )
        mock_bot_repo.get_by_session_key = AsyncMock(side_effect=[legacy, canonical])
        mock_merge_repo.repoint_conversation = AsyncMock()
        mock_merge_repo.delete_by_session_key = AsyncMock(return_value=1)
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-history"))

        await BotService.get_or_create_session(
            "discord", "user123", self.DM_CHANNEL, sample_user, is_dm=True
        )

        assert mock_bot_repo.get_by_session_key.await_args_list == [
            call(f"discord:user123:{self.DM_CHANNEL}"),
            call("discord:user123:user123"),
        ]

    async def test_a_dm_whose_channel_is_the_user_id_needs_no_merge(
        self,
        mock_bot_repo: MagicMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """Telegram and WhatsApp: the DM channel IS the user id, so there is no second key to fold in."""
        mock_bot_repo.claim_session = AsyncMock(return_value=_session("conv-tg"))

        await BotService.get_or_create_session(
            "telegram", "user123", "user123", sample_user, is_dm=True
        )

        mock_bot_repo.get_by_session_key.assert_not_called()
        claim = mock_bot_repo.claim_session.await_args.kwargs
        assert claim["session_key"] == "telegram:user123:user123"

    @pytest.mark.usefixtures("fake_redis")
    async def test_resetting_a_flagged_dm_clears_both_keys(
        self,
        mock_bot_repo: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        """Deleting only the user-id key would let the next merge resurrect the reset conversation."""
        mock_bot_repo.delete_by_session_key = AsyncMock()
        mock_bot_repo.get_by_session_key = AsyncMock(return_value=None)
        mock_bot_repo.claim_session = AsyncMock(side_effect=TestGetOrCreateSession._claim_insert)

        await BotService.reset_session(
            "discord", "user123", self.DM_CHANNEL, sample_user, is_dm=True
        )

        deleted = [c.args[0] for c in mock_bot_repo.delete_by_session_key.await_args_list]
        assert deleted == [f"discord:user123:{self.DM_CHANNEL}", "discord:user123:user123"]
        # The channel must be normalized to None (not "") before minting the
        # fresh session, or the new session document stores an empty-string
        # channel_id instead of a real DM.
        claim = mock_bot_repo.claim_session.await_args.kwargs
        assert claim["channel_id"] is None


# ---------------------------------------------------------------------------
# BotService.reset_session
# ---------------------------------------------------------------------------


class TestResetSession:
    """Tests for reset_session deleting the old session and minting a fresh one."""

    async def test_deletes_existing_and_creates_new(
        self,
        mock_bot_repo: MagicMock,
        mock_create_conversation: AsyncMock,
        sample_user: AuthenticatedUser,
    ) -> None:
        mock_bot_repo.delete_by_session_key = AsyncMock()
        mock_bot_repo.get_by_session_key = AsyncMock(return_value=None)
        mock_bot_repo.claim_session = AsyncMock(side_effect=TestGetOrCreateSession._claim_insert)

        result = await BotService.reset_session("discord", "user123", None, sample_user)

        assert result is not None
        mock_bot_repo.delete_by_session_key.assert_awaited_once_with("discord:user123:user123")
