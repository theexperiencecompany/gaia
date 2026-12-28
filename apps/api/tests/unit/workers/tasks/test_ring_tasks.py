"""Whether a phone rings for news in a chat of GAIA's own apps, and what it says."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.chat import TemporaryChat
from app.constants.fixed_messages import REPLY_WITHOUT_WORDS
from app.constants.push_policy import (
    ChatNews,
    Loudness,
    PushCategory,
    PushChannel,
    PushScreen,
)
from app.models.conversation_log_models import LoggedEntry
from app.models.notification.notification_models import NotificationSourceEnum
from app.models.push_models import ApprovalRing, PushData, PushMessage, ReplyRing
from app.models.tell_models import AllowanceNotice, AllowanceState, Tell
from app.services.notification import push_manner
from app.workers.tasks import ring_tasks
from app.workers.tasks.ring_tasks import ring_for_approval, ring_for_reply
from tests.helpers import captured_wide_event, last_await
from tests.unit.services.conversation.log_helpers import opened

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)
RING = ReplyRing(
    conversation_id="c1", user_id="u1", reply_id="r1", answers_phone=True, failed=False
)
TELL = Tell(
    id="n1",
    user_id="u1",
    facts=(AllowanceNotice(state=AllowanceState.NEARLY_USED, resets_on="1 Jan"),),
    source=NotificationSourceEnum.APPROVAL,
)
APPROVAL = ApprovalRing(approval_id="ap_1", conversation_id="c1", tell=TELL)


@dataclass
class World:
    """What a ring reads and hands on; by default an unread chat, a phone in reach, no quiet hours."""

    reachable: AsyncMock
    title: AsyncMock
    read_log: AsyncMock
    approval: AsyncMock
    quiet: AsyncMock
    push: AsyncMock
    tell: AsyncMock
    temporary: AsyncMock


def _said(text: str) -> list[LoggedEntry]:
    return [LoggedEntry(seq=2, at=NOW, entry=opened("o1").model_copy(update={"text": text}))]


@pytest.fixture
def world() -> Iterator[World]:
    w = World(
        reachable=AsyncMock(return_value=True),
        title=AsyncMock(return_value="Lisbon trip"),
        read_log=AsyncMock(
            return_value=_said("It **dropped** to $412.<NEW_MESSAGE_BREAK>Book it?")
        ),
        approval=AsyncMock(return_value=MagicMock(outcome=None)),
        quiet=AsyncMock(return_value=None),
        push=AsyncMock(),
        tell=AsyncMock(),
        temporary=AsyncMock(return_value=None),
    )
    with (
        patch.object(ring_tasks, "is_phone_reachable", w.reachable),
        patch.object(
            ring_tasks,
            "conversation_repository",
            MagicMock(unread_chat_title=w.title, temporary_kind=w.temporary),
        ),
        patch.object(ring_tasks, "conversation_log_repository", MagicMock(read_log=w.read_log)),
        patch.object(
            ring_tasks, "approval_ledger_repository", MagicMock(get_by_approval_id=w.approval)
        ),
        patch.object(push_manner, "quiet_hours_end", w.quiet),
        patch.object(ring_tasks, "queue_push", w.push),
        patch.object(ring_tasks, "tell_user", w.tell),
    ):
        yield w


async def test_a_temporary_chats_words_never_reach_a_lock_screen(world: World) -> None:
    world.temporary.return_value = TemporaryChat.WITH_MEMORY
    assert await ring_for_reply({}, RING) == "rung"
    assert world.push.await_args is not None
    assert world.push.await_args.args[0].body == REPLY_WITHOUT_WORDS
    world.read_log.assert_not_awaited()
    world.temporary.assert_awaited_once_with(RING.conversation_id, user_id=RING.user_id)


async def test_an_unread_reply_rings_with_its_first_words_under_its_chats_title(
    world: World,
) -> None:
    async with captured_wide_event() as live:
        assert await ring_for_reply({}, RING) == "rung"
        event = dict(live)

    world.push.assert_awaited_once_with(
        PushMessage(
            title="Lisbon trip",
            body="It dropped to $412.\nBook it?",
            loudness=Loudness.BUZZ,
            sound=True,
            category=PushCategory.REPLY,
            channel=PushChannel.MESSAGES,
            ttl_seconds=24 * 3600,
            replaces="c1",
            data=PushData(
                notification_id="r1",
                user_id="u1",
                kind=ChatNews.REPLY,
                opens=PushScreen.CHAT,
                conversation_id="c1",
            ),
        )
    )
    world.reachable.assert_awaited_once_with("u1")
    world.title.assert_awaited_once_with("c1", user_id="u1")
    world.read_log.assert_awaited_once_with("c1", user_id="u1", reply_ids=["r1"])
    assert (event["user"], event["conversation"]) == ({"id": "u1"}, {"id": "c1"})


async def test_a_reply_read_on_any_device_rings_nothing(world: World) -> None:
    world.title.return_value = None

    assert await ring_for_reply({}, RING) == "read"

    world.push.assert_not_awaited()


async def test_with_no_phone_in_reach_nothing_is_even_looked_up(world: World) -> None:
    world.reachable.return_value = False

    assert await ring_for_reply({}, RING) == "no_phone"
    assert await ring_for_approval({}, APPROVAL) == "no_phone"

    world.title.assert_not_awaited()
    world.push.assert_not_awaited()
    world.tell.assert_not_awaited()


async def test_a_failed_reply_says_so_and_offers_no_answer(world: World) -> None:
    await ring_for_reply({}, RING.model_copy(update={"failed": True}))

    sent = last_await(world.push).args[0]
    assert sent.body == "That didn't go through. Open the chat to try again."
    assert (sent.category, sent.data.kind) == (PushCategory.PLAIN, ChatNews.REPLY_FAILED)


@pytest.mark.parametrize("entries", [None, [], _said("")], ids=["gone", "none", "cards-only"])
async def test_a_reply_without_words_still_says_where_it_is(
    world: World, entries: list[LoggedEntry] | None
) -> None:
    world.read_log.return_value = entries

    await ring_for_reply({}, RING)

    assert last_await(world.push).args[0].body == "Open the chat to see it."


async def test_a_long_reply_is_cut_at_a_word(world: World) -> None:
    world.read_log.return_value = _said("word " * 100)

    await ring_for_reply({}, RING)

    body = last_await(world.push).args[0].body
    assert body.endswith("word…")
    assert len(body) <= 240


async def test_a_chat_still_without_a_title_leaves_the_heading_to_the_app(world: World) -> None:
    world.title.return_value = "New Chat"

    await ring_for_reply({}, RING)

    assert last_await(world.push).args[0].title is None


@pytest.mark.parametrize(
    ("answers_phone", "loudness", "channel"),
    [(True, Loudness.BUZZ, PushChannel.MESSAGES), (False, Loudness.QUIET, PushChannel.QUIET)],
    ids=["the-answer-they-wait-for", "news-of-gaias-own"],
)
async def test_quiet_hours_hush_news_but_not_the_answer_the_user_waits_for(
    world: World, answers_phone: bool, loudness: Loudness, channel: PushChannel
) -> None:
    world.quiet.return_value = NOW

    await ring_for_reply({}, RING.model_copy(update={"answers_phone": answers_phone}))

    sent = last_await(world.push).args[0]
    assert (sent.loudness, sent.channel) == (loudness, channel)
    assert all(call.args == ("u1",) for call in world.quiet.await_args_list)
    assert sent.sound is (loudness is Loudness.BUZZ)


async def test_an_approval_nobody_has_seen_is_told(world: World) -> None:
    async with captured_wide_event() as live:
        assert await ring_for_approval({}, APPROVAL) == "rung"
        event = dict(live)

    world.tell.assert_awaited_once_with(TELL)
    world.reachable.assert_awaited_once_with("u1")
    world.approval.assert_awaited_once_with("ap_1")
    world.title.assert_awaited_once_with("c1", user_id="u1")
    assert (event["user"], event["approval_id"]) == ({"id": "u1"}, "ap_1")


@pytest.mark.parametrize("found", [None, MagicMock(outcome="approved")], ids=["gone", "decided"])
async def test_an_approval_already_answered_is_not(world: World, found: MagicMock | None) -> None:
    world.approval.return_value = found

    assert await ring_for_approval({}, APPROVAL) == "decided"

    world.tell.assert_not_awaited()


async def test_an_approval_seen_in_its_chat_is_not(world: World) -> None:
    world.title.return_value = None

    assert await ring_for_approval({}, APPROVAL) == "read"

    world.tell.assert_not_awaited()
