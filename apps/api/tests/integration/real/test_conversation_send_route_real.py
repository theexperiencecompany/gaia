"""POST /conversations/{id}/messages accepts into the step at once, checked against real Postgres."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.v1.middleware.auth import PostHogRequestContextMiddleware
from app.constants.analytics import POSTHOG_SESSION_HEADER
from app.constants.outbound import OUTBOUND_QUEUES
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.files import file_repository
from app.models.bot_models import BotChatRequest, MessageReaction, OwedReaction, PartialReply
from app.models.chat_models import ConversationSource, ReactionBy
from app.models.conversation_frame_models import EntryUpdatedFrame, StateFrame
from app.models.conversation_log_models import (
    BargeIn,
    DisplayState,
    Notice,
    Reaction,
    Reply,
    ReplySettled,
    UserMessage,
)
from app.models.conversation_send_models import ActiveBotConversation
from app.models.files_models import FileDocument
from app.models.notification.notification_models import NotificationStatus
from app.models.user_models import AuthenticatedUser
from app.schemas.outbound import OutboundMessageEnvelope
from app.services.bot_service import BotService
from app.services.conversation.bot_followers import list_active_bot_conversations
from app.services.conversation.bot_wake import BotWakingFrames
from app.services.conversation.event_stream import RedisStreamFrames
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.ports import RuntimePorts
from app.services.conversation.runtime import install_runtime_ports, runtime_ports
from app.services.conversation.send import submit_bot_message
from app.services.conversation_service import delete_conversation
from app.services.files.sandbox import UploadMirror
from app.utils.artifact_utils import FILE_LINKS
from app.utils.notification.channels.conversation import (
    ConversationChannelAdapter,
    ConversationPayload,
)
from shared.py.analytics.catalog.chat import ChatMessageSubmitted
from shared.py.conversation_wire import ConversationUpdatedFrame, ReplyOutcome
from shared.py.wide_events import _spawned_tasks
from tests.conftest import FAKE_USER
from tests.helpers import log_history
from tests.unit.services.conversation.runtime_doubles import (
    EffectCall,
    RecordingAnalytics,
    RecordingEffects,
    RecordingFrames,
    ScriptedApprovals,
    ScriptedRunner,
    TickGate,
)

pytestmark = pytest.mark.service


async def _no_tick() -> None:
    return None


@dataclass(frozen=True)
class Sends:
    """The route's recorded effects, and its analytics capture."""

    effects: RecordingEffects
    frames: RecordingFrames
    captured: MagicMock


@pytest.fixture
def sends(conversations_collection: object, real_redis: Redis) -> Iterator[Sends]:
    """Install the real Postgres log behind recording effects, and clear the gates the route charges."""
    recorded = RecordingEffects()
    frames = RecordingFrames()
    ticks = TickGate()
    install_runtime_ports(
        RuntimePorts(
            log=ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC)),
            runner=ScriptedRunner(ticks),
            frames=frames,
            effects=recorded,
            approvals=ScriptedApprovals(),
            analytics=RecordingAnalytics(),
            clock=lambda: datetime.now(UTC),
            tick=_no_tick,
            links=FILE_LINKS,
        )
    )
    with (
        patch(
            "app.api.v1.middleware.tiered_rate_limiter.tiered_limiter.check_and_increment",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch("app.services.conversation.send.enforce_cost_budget", new_callable=AsyncMock),
        patch("app.services.conversation.send.capture") as captured,
        patch("app.services.conversation_service.capture"),
    ):
        yield Sends(effects=recorded, frames=frames, captured=captured)


_HISTORY = [
    {"type": "user", "response": "what's on today?", "message_id": "old-u"},
    {"type": "bot", "response": "two meetings", "message_id": "old-b"},
]
# The user message, the reply and its settle.
_LOGGED = 3


def _send(message_id: str, text: str = "book it for $600") -> dict[str, object]:
    return {"message_id": message_id, "text": text}


async def test_a_send_returns_202_with_its_seq_and_kicks_the_step(
    client: AsyncClient, sends: Sends
) -> None:
    conversation_id = f"convrt-{uuid4().hex[:10]}"
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages", json=_send("m1")
    )
    assert response.status_code == 202, response.text
    assert response.json() == {"conversation_id": conversation_id, "message_id": "m1", "seq": 1}
    assert await conversation_log_repository.read_log_head(
        conversation_id, user_id=FAKE_USER.user_id
    )
    assert EffectCall("kick") in sends.effects.calls
    states = [f.display for f in sends.frames.published if isinstance(f, StateFrame)]
    assert states == [DisplayState.THINKING]


async def test_a_spoken_turn_is_logged_as_voice_and_gets_no_instant_reaction(
    client: AsyncClient, sends: Sends
) -> None:
    conversation_id = f"convrt-{uuid4().hex[:10]}"
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={**_send("m1", "what's on today"), "voice": True},
    )
    assert response.status_code == 202, response.text
    entries = await conversation_log_repository.read_log(conversation_id, user_id=FAKE_USER.user_id)
    [message] = [e.entry for e in entries or [] if isinstance(e.entry, UserMessage)]
    assert message.surface is ConversationSource.VOICE
    assert sends.effects.calls == [EffectCall("kick")]


async def test_a_sent_message_keeps_the_browser_session_its_reply_is_counted_in(
    test_app: FastAPI, sends: Sends
) -> None:
    conversation_id = f"convrt-{uuid4().hex[:10]}"
    # The real middleware binds the request's analytics context, as production stacks it.
    transport = ASGITransport(app=PostHogRequestContextMiddleware(test_app))
    async with AsyncClient(transport=transport, base_url="http://test") as client:  # NOSONAR
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json=_send("m1"),
            headers={POSTHOG_SESSION_HEADER: "0190f00d-sess"},
        )
    assert response.status_code == 202, response.text
    entries = await conversation_log_repository.read_log(conversation_id, user_id=FAKE_USER.user_id)
    [message] = [e.entry for e in entries or [] if isinstance(e.entry, UserMessage)]
    assert message.posthog_session_id == "0190f00d-sess"


async def test_a_barge_in_is_logged_after_the_turn_and_a_resend_keeps_its_seq(
    client: AsyncClient, sends: Sends
) -> None:
    conversation_id = f"convrt-{uuid4().hex[:10]}"
    await client.post(
        f"/api/v1/conversations/{conversation_id}/messages", json={**_send("m1"), "voice": True}
    )
    url = f"/api/v1/conversations/{conversation_id}/barge-in"
    first = await client.post(url, json={"reply_id": "r1.1", "heard_through": 12})
    again = await client.post(url, json={"reply_id": "r1.1", "heard_through": 12})
    assert (first.status_code, again.status_code) == (202, 202), first.text
    assert first.json() == again.json() == {"conversation_id": conversation_id, "seq": 2}
    entries = await conversation_log_repository.read_log(conversation_id, user_id=FAKE_USER.user_id)
    barges = [e.entry for e in entries or [] if isinstance(e.entry, BargeIn)]
    assert barges == [BargeIn(id="r1.1:barge", reply_id="r1.1", heard_through=12)]


async def test_a_barge_in_on_someone_elses_conversation_is_refused(
    client: AsyncClient, sends: Sends
) -> None:
    response = await client.post(
        f"/api/v1/conversations/convrt-{uuid4().hex[:10]}/barge-in",
        json={"reply_id": "r1.1", "heard_through": 3},
    )
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "CONVERSATION_NOT_FOUND"
    assert sends.effects.calls == []


async def test_a_resent_message_keeps_its_first_seq_and_is_stored_once(
    client: AsyncClient, sends: Sends
) -> None:
    conversation_id = f"convrt-{uuid4().hex[:10]}"
    url = f"/api/v1/conversations/{conversation_id}/messages"
    first = await client.post(url, json=_send("m1"))
    again = await client.post(url, json=_send("m1"))
    entries = await conversation_log_repository.read_log(conversation_id, user_id=FAKE_USER.user_id)
    assert (first.status_code, again.status_code) == (202, 202), first.text
    assert (first.json()["seq"], again.json()["seq"]) == (1, 1)
    assert [e.entry.id for e in entries or [] if isinstance(e.entry, UserMessage)] == ["m1"]
    assert sends.captured.call_count == 1


async def test_a_send_into_a_conversation_with_history_continues_it(
    client: AsyncClient,
    sends: Sends,
    make_conversation: Callable[..., Awaitable[str]],
) -> None:
    conversation_id = await make_conversation(FAKE_USER.user_id, messages=_HISTORY)
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages", json=_send("m1")
    )
    entries = await conversation_log_repository.read_log(conversation_id, user_id=FAKE_USER.user_id)
    assert response.status_code == 202, response.text
    assert response.json()["seq"] == _LOGGED + 1
    assert [e.entry.id for e in entries or []][_LOGGED:] == ["m1"]
    assert EffectCall("kick") in sends.effects.calls


async def test_a_bot_session_with_history_keeps_its_conversation(
    sends: Sends, make_conversation: Callable[..., Awaitable[str]]
) -> None:
    platform_user = f"tg-{uuid4().hex[:8]}"
    user = AuthenticatedUser(user_id=FAKE_USER.user_id)
    before = await BotService.get_or_create_session(
        "telegram", platform_user, None, user, is_dm=True
    )
    await log_history(before, user.user_id, _HISTORY)
    body = BotChatRequest(
        message="and tomorrow?",
        platform="telegram",
        platform_user_id=platform_user,
        platform_message_id="901",
        is_dm=True,
    )
    with patch("app.services.conversation.send.charge_bot_turn", new_callable=AsyncMock):
        accepted = await submit_bot_message(body, user)
    assert accepted.conversation_id == before
    assert accepted.seq == _LOGGED + 1


async def test_a_bot_message_is_counted_once_after_it_is_accepted_and_never_on_a_resend(
    sends: Sends,
) -> None:
    user = AuthenticatedUser(user_id=FAKE_USER.user_id)
    body = BotChatRequest(
        message="and tomorrow?",
        platform="telegram",
        platform_user_id=f"tg-{uuid4().hex[:8]}",
        platform_message_id="902",
        is_dm=True,
    )
    with patch("app.services.conversation.send.charge_bot_turn", new_callable=AsyncMock):
        first = await submit_bot_message(body, user)
        again = await submit_bot_message(body, user)
    assert first.seq == again.seq
    [(_, event), *_] = [call.args for call in sends.captured.call_args_list]
    assert sends.captured.call_count == 1
    assert isinstance(event, ChatMessageSubmitted)
    assert (event.source, event.stream_id, event.is_retry) == ("telegram", "telegram:902", False)


async def test_a_retried_notice_in_a_bot_chat_is_logged_once_and_wakes_its_bot_once(
    sends: Sends,
) -> None:
    user = AuthenticatedUser(user_id=FAKE_USER.user_id)
    platform_user_id = f"tg-{uuid4().hex[:8]}"
    bot_chat = await BotService.get_or_create_session(
        "telegram", platform_user_id, None, user, is_dm=True
    )
    install_runtime_ports(replace(runtime_ports(), frames=BotWakingFrames(RedisStreamFrames())))
    publisher = AsyncMock()
    payload = ConversationPayload(
        conversation_id=bot_chat,
        notification_id=f"n-{uuid4().hex[:8]}",
        text="Your reminder: call the bank",
        origin="reminder",
    )
    with patch(
        "app.services.outbound_delivery.get_rabbitmq_publisher",
        AsyncMock(return_value=publisher),
    ):
        for _ in range(2):  # the ARQ job retried after the Notice was already logged
            status = await ConversationChannelAdapter().deliver(payload, user.user_id)
            assert status.status == NotificationStatus.DELIVERED

    notices = [
        (logged.seq, logged.entry)
        for logged in await runtime_ports().log.read_after(bot_chat, user.user_id, 0)
        if isinstance(logged.entry, Notice)
    ]
    assert [notice.text for _, notice in notices] == ["Your reminder: call the bank"]
    [(queue, body)] = [call.args for call in publisher.publish_outbound.call_args_list]
    envelope = OutboundMessageEnvelope.model_validate_json(body)
    assert queue == OUTBOUND_QUEUES[ConversationSource.TELEGRAM]
    assert (envelope.text, envelope.attachment, envelope.destination_id) == (
        None,
        None,
        platform_user_id,
    )
    assert envelope.follow == ActiveBotConversation(
        conversation_id=bot_chat,
        platform_user_id=platform_user_id,
        channel_id=None,
        is_dm=True,
        after_seq=notices[0][0] - 1,
    )


async def test_a_bot_restarted_mid_delivery_resumes_from_its_delivered_cursor_and_repeats_nothing(
    sends: Sends,
) -> None:
    user = AuthenticatedUser(user_id=FAKE_USER.user_id)
    platform_user_id = f"tg-{uuid4().hex[:8]}"
    bot_chat = await BotService.get_or_create_session(
        "telegram", platform_user_id, None, user, is_dm=True
    )
    install_runtime_ports(replace(runtime_ports(), frames=BotWakingFrames(RedisStreamFrames())))
    publisher = AsyncMock()
    payload = ConversationPayload(
        conversation_id=bot_chat,
        notification_id=f"n-{uuid4().hex[:8]}",
        text="Your reminder: call the bank",
        origin="reminder",
    )
    with patch(
        "app.services.outbound_delivery.get_rabbitmq_publisher",
        AsyncMock(return_value=publisher),
    ):
        await ConversationChannelAdapter().deliver(payload, user.user_id)

    async def following() -> list[ActiveBotConversation]:
        active = await list_active_bot_conversations("telegram")
        return [a for a in active if a.conversation_id == bot_chat]

    [notice] = [
        logged
        for logged in await runtime_ports().log.read_after(bot_chat, user.user_id, 0)
        if isinstance(logged.entry, Notice)
    ]
    [owed] = await following()
    assert (owed.after_seq, owed.partial_reply) == (notice.seq - 1, None)

    # The bot sent two bubbles of a reply, then crashed: the restart resumes after them.
    partial = PartialReply(reply_id="r1", bubbles=2)
    assert await bot_session_repository.record_delivered(
        bot_chat, platform="telegram", delivered_seq=notice.seq - 1, partial_reply=partial
    )
    [resumed] = await following()
    assert (resumed.after_seq, resumed.partial_reply) == (notice.seq - 1, partial)

    # A late report from behind the cursor moves nothing; delivering everything ends the follow.
    assert await bot_session_repository.record_delivered(
        bot_chat, platform="telegram", delivered_seq=notice.seq, partial_reply=None
    )
    assert not await bot_session_repository.record_delivered(
        bot_chat, platform="telegram", delivered_seq=notice.seq - 1, partial_reply=partial
    )
    assert await following() == []


async def test_a_bot_message_follows_from_what_its_session_still_owes(sends: Sends) -> None:
    user = AuthenticatedUser(user_id=FAKE_USER.user_id)
    platform_user_id = f"tg-{uuid4().hex[:8]}"
    bot_chat = await BotService.get_or_create_session(
        "telegram", platform_user_id, None, user, is_dm=True
    )
    body = BotChatRequest(
        message="anything new?",
        platform="telegram",
        platform_user_id=platform_user_id,
        platform_message_id="903",
        is_dm=True,
    )
    with patch("app.services.conversation.send.charge_bot_turn", new_callable=AsyncMock):
        first = await submit_bot_message(body, user)
    # Nothing was ever owed: the follow starts just before the message.
    assert (first.after_seq, first.partial_reply) == (first.seq - 1, None)
    assert await bot_session_repository.record_delivered(
        bot_chat, platform="telegram", delivered_seq=first.seq, partial_reply=None
    )

    # A reminder lands while the bot is down and its wake is lost; then the user writes.
    install_runtime_ports(replace(runtime_ports(), frames=BotWakingFrames(RedisStreamFrames())))
    payload = ConversationPayload(
        conversation_id=bot_chat,
        notification_id=f"n-{uuid4().hex[:8]}",
        text="Your reminder: call the bank",
        origin="reminder",
    )
    with patch(
        "app.services.outbound_delivery.get_rabbitmq_publisher", AsyncMock(return_value=AsyncMock())
    ):
        await ConversationChannelAdapter().deliver(payload, user.user_id)
    [notice] = [
        logged
        for logged in await runtime_ports().log.read_after(bot_chat, user.user_id, 0)
        if isinstance(logged.entry, Notice)
    ]
    with patch("app.services.conversation.send.charge_bot_turn", new_callable=AsyncMock):
        later = await submit_bot_message(
            body.model_copy(update={"platform_message_id": "904"}), user
        )

    assert later.seq > notice.seq
    assert (later.after_seq, later.partial_reply) == (first.seq, None)


async def test_a_reaction_the_bot_has_not_placed_stays_owed_past_its_cursor_until_reported(
    sends: Sends,
) -> None:
    user = AuthenticatedUser(user_id=FAKE_USER.user_id)
    platform_user_id = f"tg-{uuid4().hex[:8]}"
    bot_chat = await BotService.get_or_create_session(
        "telegram", platform_user_id, None, user, is_dm=True
    )
    body = BotChatRequest(
        message="thanks!",
        platform="telegram",
        platform_user_id=platform_user_id,
        platform_message_id="905",
        is_dm=True,
    )
    with patch("app.services.conversation.send.charge_bot_turn", new_callable=AsyncMock):
        sent = await submit_bot_message(body, user)
    assert await bot_session_repository.record_delivered(
        bot_chat, platform="telegram", delivered_seq=sent.seq, partial_reply=None
    )

    # The chat model answers with a reaction alone, and the bot dies before placing it.
    install_runtime_ports(replace(runtime_ports(), frames=BotWakingFrames(RedisStreamFrames())))
    log = ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC))
    reacted = await log.react_once(
        bot_chat, user.user_id, sent.message_id, Reaction(emoji="👍", by=ReactionBy.CHAT_MODEL)
    )
    assert reacted is not None
    with patch(
        "app.services.outbound_delivery.get_rabbitmq_publisher", AsyncMock(return_value=AsyncMock())
    ):
        await runtime_ports().frames.publish(
            bot_chat, EntryUpdatedFrame(seq=reacted.seq, entry=reacted.entry)
        )

    async def following() -> list[ActiveBotConversation]:
        active = await list_active_bot_conversations("telegram")
        return [a for a in active if a.conversation_id == bot_chat]

    owed = MessageReaction(message_id=sent.message_id, emoji="👍")
    [resumed] = await following()
    assert (resumed.after_seq, resumed.owed_reactions) == (sent.seq, [owed])

    # A report of an emoji the message no longer shows settles nothing; placing the owed one does.
    stale = MessageReaction(message_id=sent.message_id, emoji="👀")
    assert await bot_session_repository.record_delivered(
        bot_chat,
        platform="telegram",
        delivered_seq=sent.seq,
        partial_reply=None,
        placed_reactions=[stale],
    )
    [still] = await following()
    assert still.owed_reactions == [owed]
    # A second bot overlapping a deploy reports from behind the cursor: the cursor stays, the reaction settles.
    assert not await bot_session_repository.record_delivered(
        bot_chat,
        platform="telegram",
        delivered_seq=sent.seq - 1,
        partial_reply=None,
        placed_reactions=[owed],
    )
    session = await bot_session_repository.get_by_conversation_id(bot_chat)
    assert session is not None
    assert session.delivery is not None
    assert (session.delivery.delivered_seq, session.delivery.owed_reactions) == (sent.seq, [])
    assert not session.delivery.owes


async def test_a_reaction_owed_past_a_day_is_dropped_when_a_bot_boots(sends: Sends) -> None:
    user = AuthenticatedUser(user_id=FAKE_USER.user_id)
    platform_user_id = f"tg-{uuid4().hex[:8]}"
    bot_chat = await BotService.get_or_create_session(
        "telegram", platform_user_id, None, user, is_dm=True
    )
    now = datetime.now(UTC)
    stale = OwedReaction(message_id="u-old", emoji="👍", owed_at=now - timedelta(days=2))
    fresh = OwedReaction(message_id="u-new", emoji="❤", owed_at=now)
    for reaction in (stale, fresh):
        await bot_session_repository.owe_reaction(bot_chat, seq=1, reaction=reaction)

    [listed] = [
        a for a in await list_active_bot_conversations("telegram") if a.conversation_id == bot_chat
    ]

    assert listed.owed_reactions == [MessageReaction(message_id="u-new", emoji="❤")]


async def test_deleting_a_bot_conversation_drops_what_its_bot_was_owed(sends: Sends) -> None:
    user = AuthenticatedUser(user_id=FAKE_USER.user_id)
    platform_user_id = f"tg-{uuid4().hex[:8]}"
    bot_chat = await BotService.get_or_create_session(
        "telegram", platform_user_id, None, user, is_dm=True
    )
    owed = OwedReaction(message_id="u1", emoji="👍", owed_at=datetime.now(UTC))
    await bot_session_repository.owe_reaction(bot_chat, seq=1, reaction=owed)
    await delete_conversation(bot_chat, user)

    session_key = BotService.build_session_key("telegram", platform_user_id, None)
    orphaned = await bot_session_repository.get_by_session_key(session_key)
    assert orphaned is not None and orphaned.conversation_id is None
    assert [
        a for a in await list_active_bot_conversations("telegram") if a.conversation_id == bot_chat
    ] == []
    # The next message starts a fresh conversation on the session, owing it nothing.
    fresh = await BotService.get_or_create_session(
        "telegram", platform_user_id, None, user, is_dm=True
    )
    restarted = await bot_session_repository.get_by_session_key(session_key)
    assert fresh != bot_chat
    assert restarted is not None and restarted.delivery is None


async def test_a_new_chats_first_message_carries_its_upload_onto_its_entry(
    client: AsyncClient, sends: Sends
) -> None:
    """A file uploaded before the chat exists is attached by its first message, not refused."""
    conversation_id = f"convrt-{uuid4().hex[:10]}"
    await file_repository.create(
        FileDocument(
            file_id="f-1",
            user_id=FAKE_USER.user_id,
            filename="invoice-march.pdf",
            type="application/pdf",
            size=10,
            url="https://files.example/f-1",
            created_at=datetime.now(UTC),
        )
    )

    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={**_send("m1"), "file_ids": ["f-1"]},
    )

    assert response.status_code == 202, response.text
    entries = await conversation_log_repository.read_log(conversation_id, user_id=FAKE_USER.user_id)
    [message] = [e.entry for e in entries or [] if isinstance(e.entry, UserMessage)]
    assert [(f.fileId, f.filename, f.type, f.url) for f in message.files] == [
        ("f-1", "invoice-march.pdf", "application/pdf", "https://files.example/f-1")
    ]
    stored = await file_repository.get_by_file_id("f-1", FAKE_USER.user_id)
    assert stored is not None and stored.conversation_id == conversation_id


async def test_an_upload_is_mirrored_after_its_message_commits_with_the_chat_unlocked(
    client: AsyncClient, sends: Sends, pg_engine: AsyncEngine
) -> None:
    """The mirror is network and disk I/O: it must never run while the chat's head is row-locked."""
    conversation_id = f"convrt-{uuid4().hex[:10]}"
    await file_repository.create(
        FileDocument(
            file_id="f-2",
            user_id=FAKE_USER.user_id,
            filename="photo.png",
            type="image/png",
            size=3,
            url="https://files.example/f-2",
            public_id="pub-f-2",
            created_at=datetime.now(UTC),
        )
    )
    head_free_while_mirroring: list[bool] = []

    async def mirror(*, user_id: str, conversation_id: str, upload: UploadMirror) -> str:
        async with pg_engine.connect() as connection:
            try:
                await connection.execute(
                    text(
                        "SELECT 1 FROM conversations WHERE conversation_id = :c FOR UPDATE NOWAIT"
                    ),
                    {"c": conversation_id},
                )
            except DBAPIError:
                head_free_while_mirroring.append(False)
            else:
                head_free_while_mirroring.append(True)
            await connection.rollback()
        return f"/workspace/sessions/{conversation_id}/user-uploaded/{upload.file_id}"

    store = MagicMock(read=AsyncMock(return_value=b"png"))
    with (
        patch("app.services.files.service.blob_store", return_value=store),
        patch("app.services.files.service.mirror_upload", side_effect=mirror),
    ):
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={**_send("m1"), "file_ids": ["f-2"]},
        )

    assert response.status_code == 202, response.text
    assert head_free_while_mirroring == [True]
    stored = await file_repository.get_by_file_id("f-2", FAKE_USER.user_id)
    assert stored is not None
    assert (stored.conversation_id, stored.sandbox_path) == (
        conversation_id,
        f"/workspace/sessions/{conversation_id}/user-uploaded/f-2",
    )


async def test_a_new_conversation_is_titled_and_its_title_streamed(
    client: AsyncClient, sends: Sends
) -> None:
    conversation_id = f"convrt-{uuid4().hex[:10]}"
    with patch(
        "app.services.conversation.title.generate_and_update_description",
        new_callable=AsyncMock,
        return_value="Flights to Lisbon",
    ) as titled:
        first = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json=_send("m1", "fly me to Lisbon"),
        )
        await client.post(
            f"/api/v1/conversations/{conversation_id}/messages", json=_send("m2", "in May")
        )
        await asyncio.gather(*_spawned_tasks, return_exceptions=True)
    updates = [f for f in sends.frames.published if isinstance(f, ConversationUpdatedFrame)]
    assert first.status_code == 202, first.text
    assert titled.await_count == 1
    assert titled.await_args.args[1] == {"role": "user", "content": "fly me to Lisbon"}
    assert [u.description for u in updates] == ["Flights to Lisbon"]


async def test_a_retry_reanswers_its_message_in_place_without_a_second_user_item(
    client: AsyncClient,
    sends: Sends,
    make_conversation: Callable[..., Awaitable[str]],
) -> None:
    conversation_id = await make_conversation(FAKE_USER.user_id, messages=_HISTORY)
    url = f"/api/v1/conversations/{conversation_id}"
    response = await client.post(f"{url}/retry", json={"message_id": "r1", "target": "old-u"})
    log = ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC))
    await log.append(
        conversation_id,
        FAKE_USER.user_id,
        Reply(id="reply:again", reply_id="again", attempt_id="attempt:again", text="three now"),
    )
    await log.append(
        conversation_id,
        FAKE_USER.user_id,
        ReplySettled(
            id="settle:again",
            reply_id="again",
            outcome=ReplyOutcome.ANSWERED,
            answers=("r1",),
            through=_LOGGED + 1,
            quote_target=None,
        ),
    )
    entries = await conversation_log_repository.read_log(conversation_id, user_id=FAKE_USER.user_id)
    items = (await client.get(f"{url}/entries", params={"before_seq": 100})).json()["items"]
    retried = [e.entry for e in entries or [] if e.entry.id == "r1"]
    assert response.status_code == 202, response.text
    assert response.json()["seq"] == _LOGGED + 1
    assert [(m.text, m.retry_of) for m in retried if isinstance(m, UserMessage)] == [
        ("what's on today?", "old-u")
    ]
    assert [i["id"] for i in items if i["kind"] == "user"] == ["old-u"]
    assert [(i["id"], i["retry_target"]) for i in items if i["kind"] == "reply"] == [
        ("old-b", "old-u"),
        ("again", "old-u"),
    ]
    assert EffectCall("kick") in sends.effects.calls
    assert sends.captured.call_args.args[1].is_retry is True


async def test_a_retry_of_a_message_the_conversation_does_not_hold_is_refused(
    client: AsyncClient,
    sends: Sends,
    make_conversation: Callable[..., Awaitable[str]],
) -> None:
    conversation_id = await make_conversation(FAKE_USER.user_id, messages=_HISTORY)
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/retry",
        json={"message_id": "r1", "target": "not-here"},
    )
    entries = await conversation_log_repository.read_log(conversation_id, user_id=FAKE_USER.user_id)
    assert response.status_code == 404, response.text
    assert len(entries or []) == _LOGGED
    assert EffectCall("kick") not in sends.effects.calls
