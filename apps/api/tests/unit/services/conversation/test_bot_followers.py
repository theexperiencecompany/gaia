"""list_active_bot_conversations: what a restarted bot follows again, from where it got to."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, call, patch

import pytest

from app.constants.chat import ConversationSource
from app.constants.conversation import ACTIVE_BOT_CONVERSATIONS_LIMIT, OWED_REACTION_MAX_AGE
from app.constants.platform_links import Platform
from app.db.repositories.conversation_sweep import SweepHead
from app.models.bot_models import (
    BotDelivery,
    BotSessionDocument,
    MessageReaction,
    OwedReaction,
    PartialReply,
)
from app.models.conversation_send_models import BotDeliveryReport
from app.services.conversation.bot_followers import (
    follow_start,
    list_active_bot_conversations,
    record_bot_delivery,
)
from app.services.conversation.runtime import install_runtime_ports
from tests.unit.services.conversation.log_helpers import fold, replied, user
from tests.unit.services.conversation.runtime_doubles import Runtime

pytestmark = pytest.mark.unit

FOLLOWERS = "app.services.conversation.bot_followers"
USER = "user-1"


def _session(
    conversation_id: str, platform: Platform, delivery: BotDelivery | None
) -> BotSessionDocument:
    return BotSessionDocument(
        session_key=f"{platform}:{conversation_id}",
        conversation_id=conversation_id,
        platform=platform,
        platform_user_id="556677",
        delivery=delivery,
    )


@dataclass
class Store:
    owed: list[BotSessionDocument]
    heads: list[SweepHead]
    sessions: dict[str, BotSessionDocument]
    asked: list[tuple[str, str, int]]
    dropped_before: list[tuple[str, datetime]] = field(default_factory=list)

    def drop_owed_reactions_before(self, platform: str, before: datetime) -> int:
        self.dropped_before.append((platform, before))
        return 2

    def list_owed(self, platform: str, limit: int) -> list[BotSessionDocument]:
        self.asked.append(("owed", platform, limit))
        return self.owed

    def list_heads(self, platform: str, limit: int) -> list[SweepHead]:
        self.asked.append(("heads", platform, limit))
        return self.heads


@pytest.fixture
def store() -> Iterator[Store]:
    store = Store(owed=[], heads=[], sessions={}, asked=[])
    with (
        patch(
            f"{FOLLOWERS}.bot_session_repository.list_owed",
            new=AsyncMock(side_effect=store.list_owed),
        ),
        patch(
            f"{FOLLOWERS}.bot_session_repository.drop_owed_reactions_before",
            new=AsyncMock(side_effect=store.drop_owed_reactions_before),
        ),
        patch(
            f"{FOLLOWERS}.bot_session_repository.get_by_conversation_id",
            new=AsyncMock(side_effect=store.sessions.get),
        ),
        patch(
            f"{FOLLOWERS}.conversation_sweep_repository.list_live_heads",
            new=AsyncMock(side_effect=store.list_heads),
        ),
    ):
        yield store


async def _head(runtime: Runtime, conversation_id: str, settled_through: int) -> SweepHead:
    entries = [user("u1"), *replied("s1", ["u1"], 1), user("u2"), *replied("s2", ["u2"], 4)]
    for entry in entries:
        await runtime.log.append(conversation_id, USER, entry)
    state, _ = fold(entries)
    return SweepHead(
        conversation_id=conversation_id,
        user_id=USER,
        state=state.model_copy(update={"settled_through": settled_through}),
    )


async def test_an_owed_session_resumes_from_its_recorded_cursor(store: Store) -> None:
    store.owed = [_session("conv-owed", Platform.TELEGRAM, BotDelivery(delivered_seq=5))]

    (active,) = await list_active_bot_conversations("telegram")

    assert (active.conversation_id, active.after_seq) == ("conv-owed", 5)
    assert store.asked == [
        ("owed", "telegram", ACTIVE_BOT_CONVERSATIONS_LIMIT),
        ("heads", "telegram", ACTIVE_BOT_CONVERSATIONS_LIMIT),
    ]


async def test_a_live_session_that_has_a_cursor_resumes_from_it(store: Store) -> None:
    runtime = Runtime()
    install_runtime_ports(runtime.ports)
    store.heads = [await _head(runtime, "conv-live", settled_through=1)]
    store.sessions["conv-live"] = _session(
        "conv-live", Platform.TELEGRAM, BotDelivery(delivered_seq=4)
    )

    (active,) = await list_active_bot_conversations("telegram")

    assert (active.conversation_id, active.after_seq) == ("conv-live", 4)


async def test_a_live_session_with_nothing_settled_since_resumes_where_the_log_had_settled(
    store: Store,
) -> None:
    runtime = Runtime()
    install_runtime_ports(runtime.ports)
    store.heads = [await _head(runtime, "conv-live", settled_through=6)]
    store.sessions["conv-live"] = _session("conv-live", Platform.TELEGRAM, None)

    (active,) = await list_active_bot_conversations("telegram")

    assert active.after_seq == 6


async def test_a_live_session_with_no_cursor_resumes_after_its_newest_settled_reply(
    store: Store,
) -> None:
    runtime = Runtime()
    install_runtime_ports(runtime.ports)
    store.heads = [await _head(runtime, "conv-live", settled_through=1)]
    store.sessions["conv-live"] = _session("conv-live", Platform.TELEGRAM, None)

    (active,) = await list_active_bot_conversations("telegram")

    assert (active.conversation_id, active.after_seq) == ("conv-live", 6)


async def test_a_live_head_is_followed_once_and_only_on_its_own_platform(store: Store) -> None:
    runtime = Runtime()
    install_runtime_ports(runtime.ports)
    store.owed = [_session("conv-owed", Platform.TELEGRAM, BotDelivery(delivered_seq=5))]
    store.heads = [
        await _head(runtime, "conv-owed", settled_through=1),
        await _head(runtime, "conv-discord", settled_through=1),
        await _head(runtime, "conv-gone", settled_through=1),
        await _head(runtime, "conv-live", settled_through=1),
    ]
    store.sessions["conv-discord"] = _session("conv-discord", Platform.DISCORD, None)
    store.sessions["conv-live"] = _session("conv-live", Platform.TELEGRAM, None)

    active = await list_active_bot_conversations("telegram")

    assert [(a.conversation_id, a.after_seq) for a in active] == [
        ("conv-owed", 5),
        ("conv-live", 6),
    ]


async def test_a_follow_starts_at_the_cursor_of_a_session_that_still_owes(store: Store) -> None:
    cut = BotDelivery(
        delivered_seq=3, owed_seq=5, partial_reply=PartialReply(reply_id="r1", bubbles=1)
    )
    store.sessions["conv-owed"] = _session("conv-owed", Platform.TELEGRAM, cut)

    assert await follow_start("conv-owed", 9) == cut


async def test_a_follow_starts_at_the_cursor_of_a_session_owing_only_a_reaction(
    store: Store,
) -> None:
    reacted = BotDelivery(
        delivered_seq=5,
        owed_seq=5,
        owed_reactions=[OwedReaction(message_id="u4", emoji="👍", owed_at=datetime.now(UTC))],
    )
    store.sessions["conv-reacted"] = _session("conv-reacted", Platform.TELEGRAM, reacted)

    assert await follow_start("conv-reacted", 9) == reacted


@pytest.mark.parametrize(
    "delivery", [None, BotDelivery(delivered_seq=5, owed_seq=5)], ids=["no-cursor", "all-sent"]
)
async def test_a_follow_of_a_session_owing_nothing_starts_just_before_the_message(
    store: Store, delivery: BotDelivery | None
) -> None:
    store.sessions["conv-done"] = _session("conv-done", Platform.TELEGRAM, delivery)

    assert await follow_start("conv-done", 9) == BotDelivery(delivered_seq=8)


async def test_a_boot_drops_the_reactions_owed_longer_than_a_day_before_it_lists(
    store: Store,
) -> None:
    before = datetime.now(UTC)
    with patch(f"{FOLLOWERS}.log") as logger:
        await list_active_bot_conversations("telegram")

    [(platform, cutoff)] = store.dropped_before
    assert platform == "telegram"
    assert (
        before - OWED_REACTION_MAX_AGE - timedelta(seconds=5)
        < cutoff
        <= before - OWED_REACTION_MAX_AGE + timedelta(seconds=5)
    )
    logger.warning.assert_called_once_with(
        "owed bot reactions dropped after a day unplaced",
        platform="telegram",
        sessions=2,
        max_age_hours=24.0,
    )


@pytest.mark.parametrize("recorded", [True, False])
async def test_what_a_bot_put_on_the_platform_moves_its_cursor_and_ends_those_messages(
    recorded: bool,
) -> None:
    report = BotDeliveryReport(
        platform=ConversationSource.TELEGRAM,
        delivered_seq=7,
        partial_reply=PartialReply(reply_id="r8", bubbles=1),
        placed_reactions=[MessageReaction(message_id="u6", emoji="👍")],
    )
    cursor, told = AsyncMock(return_value=recorded), AsyncMock()
    with (
        patch(f"{FOLLOWERS}.bot_session_repository.record_delivered", cursor),
        patch(f"{FOLLOWERS}.record_delivered", told),
    ):
        assert await record_bot_delivery("c1", report) is recorded
    cursor.assert_awaited_once_with(
        "c1",
        platform="telegram",
        delivered_seq=7,
        partial_reply=report.partial_reply,
        placed_reactions=report.placed_reactions,
    )
    # A cursor that was already past it says nothing new.
    assert told.await_args_list == ([call("c1", 7)] if recorded else [])
