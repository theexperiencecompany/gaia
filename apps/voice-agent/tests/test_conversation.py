"""The voice session speaks every reply from the conversation's events, and reports where the user cut one off."""

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Callable
from datetime import UTC, datetime
import json
from types import SimpleNamespace
from typing import cast

import aiohttp
from livekit import rtc
from livekit.agents.llm import ChatContext, ChatItem, ChatMessage
from livekit.agents.voice import SpeechHandle
import pytest
from src.conversation import (
    ConversationEvent,
    VoiceConversation,
    VoiceTurnAgent,
    parse_event,
)

from shared.py.conversation_wire import (
    NEW_MESSAGE_BREAKER,
    BubbleTextDelta,
    ChangeOp,
    FailureReason,
    ItemChange,
    ReplyDeltaFrame,
    ReplyItem,
    ReplyOutcome,
    ScreenPatchFrame,
    ToolTimeline,
)

FIRST = "Your flight to Berlin leaves at nine tomorrow morning."
SECOND = " The hotel near the station is booked for two nights."
CONVERSATION = "c1"
# A room nobody has joined: there is no participant to send display events to.
ROOM = SimpleNamespace(name="voice_u1", isconnected=lambda: False)


class FakeSpeech:
    """A speech handle the test ends, interrupted or not, with what TTS reports as played."""

    def __init__(self, text: AsyncIterable[str]) -> None:
        self.text = text
        self.interrupted = False
        self.chat_items: list[ChatItem] = []
        self._done: list[Callable[[SpeechHandle], None]] = []

    def add_done_callback(self, callback: Callable[[SpeechHandle], None]) -> None:
        self._done.append(callback)

    def end(self, *, interrupted: bool, played: str) -> None:
        self.interrupted = interrupted
        self.chat_items = [ChatMessage(role="assistant", content=[played], interrupted=interrupted)]
        for callback in self._done:
            callback(cast(SpeechHandle, self))


class FakeSpeaker:
    def __init__(self) -> None:
        self.speeches: list[FakeSpeech] = []

    def say(self, text: AsyncIterable[str]) -> SpeechHandle:
        speech = FakeSpeech(text)
        self.speeches.append(speech)
        return cast(SpeechHandle, speech)

    def shutdown(self, *, drain: bool = True) -> None:
        raise AssertionError("no test here ends the session")


class RecordingApi(VoiceConversation):
    """The conversation with its HTTP replaced: posts are recorded, the events stream is scripted."""

    def __init__(self, events: list[str] | None = None) -> None:
        super().__init__("http://api", cast(rtc.Room, ROOM), "u1")
        self.agent_token = "token"
        self.speaker = FakeSpeaker()
        self.posts: list[tuple[str, dict[str, object]]] = []
        self.scripted = events or []
        self.drained = asyncio.Event()
        # The log head each connection opened after.
        self.opened_after: list[int] = []
        self.reopened = asyncio.Event()

    async def _post(self, path: str, body: dict[str, object]) -> dict[str, object]:
        self.posts.append((path, body))
        return {"seq": 1}

    async def _events(self, conversation_id: str, after: int) -> AsyncIterator[ConversationEvent]:
        self.opened_after.append(after)
        if len(self.opened_after) > 1:
            self.reopened.set()
        for data in self.scripted:
            yield parse_event(data)
        self.drained.set()


# The server's own words for the failure: voice says them rather than a sentence of its own.
SERVER_FAILURE_LINE = "The server's line for a reply that broke."


def entry(seq: int, kind: str, reply_id: str, outcome: ReplyOutcome = ReplyOutcome.ANSWERED) -> str:
    """Return a reply item patch: inserted as the reply opens, updated with its outcome as it settles."""
    opened = kind == "reply"
    failed = not opened and outcome is ReplyOutcome.FAILED
    item = ReplyItem(
        id=reply_id,
        seq=seq,
        at=datetime(2026, 11, 14, tzinfo=UTC),
        bubbles=(),
        tool_data=(),
        timeline=ToolTimeline(),
        follow_up_actions=(),
        image=None,
        pinned=False,
        quote=None,
        outcome=None if opened else outcome,
        failure=FailureReason.MODEL_ERROR if failed else None,
        failure_line=SERVER_FAILURE_LINE if failed else None,
        narrates=(),
        retry_target=None,
        files=(),
    )
    patch = "screen_insert" if opened else "screen_update"
    return json.dumps({"frame": {"kind": patch, "item": item.model_dump(mode="json"), "head": seq}})


def patched(reply_id: str, base: int, head: int, **fields: str) -> str:
    """Return a patch that sets fields on a reply the connection already sent."""
    frame = ScreenPatchFrame(
        id=reply_id,
        base=base,
        head=head,
        changes=tuple(
            ItemChange(op=ChangeOp.SET, path=(name,), value=value) for name, value in fields.items()
        ),
    )
    return json.dumps({"frame": frame.model_dump(mode="json")})


def delta(reply_id: str, index: int, text: str, bubble: int = 0) -> str:
    frame = ReplyDeltaFrame(
        attempt_id="1.1",
        reply_id=reply_id,
        index=index,
        payload=BubbleTextDelta(bubble=bubble, text=text),
    )
    return json.dumps({"frame": frame.model_dump(mode="json")})


async def follow(conversation: VoiceConversation, *events: str, after_seq: int = 1) -> None:
    for data in events:
        await conversation.apply(parse_event(data).frame, after_seq)
    # Let a barge-in posted from a done callback run.
    await asyncio.sleep(0)


def spoken(conversation: RecordingApi) -> FakeSpeaker:
    return cast(FakeSpeaker, conversation.speaker)


def barge_ins(conversation: RecordingApi) -> list[dict[str, object]]:
    return [body for path, body in conversation.posts if path.endswith("/barge-in")]


def test_talking_over_a_reply_posts_how_far_into_it_the_user_heard() -> None:
    async def scenario() -> None:
        conversation = RecordingApi()
        conversation.conversation_id = CONVERSATION
        await follow(
            conversation,
            entry(2, "reply", "r1"),
            delta("r1", 0, FIRST),
            delta("r1", 1, SECOND),
            entry(3, "reply_settled", "r1"),
        )
        [speech] = spoken(conversation).speeches
        speech.end(interrupted=True, played=FIRST + " The hotel near")
        await asyncio.sleep(0)
        assert barge_ins(conversation) == [{"reply_id": "r1", "heard_through": len(FIRST)}]
        assert conversation.posts[0][0] == f"/api/v1/conversations/{CONVERSATION}/barge-in"

    asyncio.run(scenario())


def test_a_reply_heard_to_its_end_or_never_cut_off_posts_nothing() -> None:
    async def scenario() -> None:
        conversation = RecordingApi()
        conversation.conversation_id = CONVERSATION
        await follow(
            conversation,
            entry(2, "reply", "r1"),
            delta("r1", 0, FIRST),
            entry(3, "reply_settled", "r1"),
            entry(4, "reply", "r2"),
            delta("r2", 0, FIRST),
            entry(5, "reply_settled", "r2"),
        )
        heard_all, finished = spoken(conversation).speeches
        heard_all.end(interrupted=True, played=FIRST)
        finished.end(interrupted=False, played=FIRST)
        await asyncio.sleep(0)
        assert barge_ins(conversation) == []

    asyncio.run(scenario())


def test_a_failed_reply_is_followed_by_one_spoken_apology() -> None:
    async def scenario() -> None:
        conversation = RecordingApi()
        failed = entry(3, "reply_settled", "r1", ReplyOutcome.FAILED)
        await follow(conversation, entry(2, "reply", "r1"), delta("r1", 0, FIRST), failed, failed)
        reply, apology = spoken(conversation).speeches
        assert [chunk async for chunk in reply.text] == [f"{FIRST} "]
        assert [chunk async for chunk in apology.text] == [SERVER_FAILURE_LINE]

    asyncio.run(scenario())


def test_a_reply_that_fails_before_any_text_is_answered_with_the_apology_alone() -> None:
    async def scenario() -> None:
        conversation = RecordingApi()
        await follow(
            conversation,
            entry(2, "reply", "r1"),
            entry(3, "reply_settled", "r1", ReplyOutcome.FAILED),
        )
        [apology] = spoken(conversation).speeches
        assert [chunk async for chunk in apology.text] == [SERVER_FAILURE_LINE]

    asyncio.run(scenario())


def test_a_reply_opened_before_the_sessions_first_turn_is_not_spoken() -> None:
    async def scenario() -> None:
        conversation = RecordingApi()
        await follow(conversation, entry(2, "reply", "r0"), delta("r0", 0, FIRST), after_seq=5)
        assert spoken(conversation).speeches == []

    asyncio.run(scenario())


def test_a_replayed_delta_is_spoken_once() -> None:
    async def scenario() -> None:
        conversation = RecordingApi()
        await follow(
            conversation,
            entry(2, "reply", "r1"),
            delta("r1", 0, FIRST),
            delta("r1", 0, FIRST),
            entry(3, "reply_settled", "r1"),
        )
        [speech] = spoken(conversation).speeches
        assert [chunk async for chunk in speech.text] == [f"{FIRST} "]

    asyncio.run(scenario())


def test_talking_over_a_second_bubble_posts_where_it_was_cut_in_the_saved_text() -> None:
    async def scenario() -> None:
        conversation = RecordingApi()
        conversation.conversation_id = CONVERSATION
        await follow(
            conversation,
            entry(2, "reply", "r1"),
            delta("r1", 0, FIRST),
            delta("r1", 1, SECOND, bubble=1),
            delta("r1", 2, "Dinner is at eight in the hotel restaurant.", bubble=2),
            entry(3, "reply_settled", "r1"),
        )
        [speech] = spoken(conversation).speeches
        speech.end(interrupted=True, played=FIRST + SECOND + " Dinner is")
        await asyncio.sleep(0)
        # heard_through indexes the saved text, whose bubbles the break joins.
        heard = len(f"{FIRST}{NEW_MESSAGE_BREAKER}{SECOND}")
        assert barge_ins(conversation) == [{"reply_id": "r1", "heard_through": heard}]

    asyncio.run(scenario())


def test_a_spoken_turn_is_sent_as_voice_and_its_reply_is_followed() -> None:
    async def scenario() -> None:
        conversation = RecordingApi(
            [entry(2, "reply", "r1"), delta("r1", 0, FIRST), entry(3, "reply_settled", "r1")]
        )
        await conversation.send_turn("when is my flight")
        await asyncio.wait_for(conversation.drained.wait(), timeout=1)
        await conversation.aclose()
        [(path, body)] = conversation.posts
        assert path == f"/api/v1/conversations/{conversation.conversation_id}/messages"
        assert (body["text"], body["voice"]) == ("when is my flight", True)
        [speech] = spoken(conversation).speeches
        assert [chunk async for chunk in speech.text] == [f"{FIRST} "]

    asyncio.run(scenario())


def test_a_reply_is_spoken_but_shown_only_through_the_events_stream() -> None:
    """Regression: the reply was also sent on the data channel, so the web voice screen showed it twice."""
    sent: list[tuple[str, str]] = []

    async def send_text(text: str, *, topic: str) -> None:
        sent.append((topic, text))

    async def scenario() -> None:
        conversation = RecordingApi()
        conversation.room = cast(
            rtc.Room,
            SimpleNamespace(
                name="voice_u1",
                isconnected=lambda: True,
                local_participant=SimpleNamespace(send_text=send_text),
            ),
        )
        await follow(
            conversation,
            entry(2, "reply", "r1"),
            delta("r1", 0, FIRST),
            entry(3, "reply_settled", "r1"),
        )
        [speech] = spoken(conversation).speeches
        assert [chunk async for chunk in speech.text] == [f"{FIRST} "]

    asyncio.run(scenario())
    assert sent == []


class RefusedApi(RecordingApi):
    """An events endpoint that answers each open with the next scripted status, then streams."""

    def __init__(self, statuses: list[int]) -> None:
        super().__init__([entry(2, "reply", "r1")])
        self.statuses = statuses
        self.opens = 0

    async def _events(self, conversation_id: str, after: int) -> AsyncIterator[ConversationEvent]:
        self.opens += 1
        if self.statuses:
            raise aiohttp.ClientResponseError(
                cast(aiohttp.RequestInfo, SimpleNamespace(real_url="http://api/events")),
                (),
                status=self.statuses.pop(0),
            )
        async for event in super()._events(conversation_id, after):
            yield event


def test_a_reply_that_settles_in_a_patch_is_finished_and_a_failed_one_apologised_for() -> None:
    async def scenario() -> None:
        conversation = RecordingApi()
        await follow(
            conversation,
            entry(2, "reply", "r1"),
            delta("r1", 0, FIRST),
            patched("r1", 0, 3, outcome="answered"),
            entry(5, "reply", "r2"),
            patched(
                "r2",
                0,
                6,
                outcome="failed",
                failure="model_error",
                failure_line=SERVER_FAILURE_LINE,
            ),
        )
        first, apology = spoken(conversation).speeches
        assert [chunk async for chunk in first.text] == [f"{FIRST} "]
        assert [chunk async for chunk in apology.text] == [SERVER_FAILURE_LINE]

    asyncio.run(scenario())


def test_a_patch_to_an_item_that_is_no_reply_of_this_connection_changes_nothing() -> None:
    async def scenario() -> None:
        conversation = RecordingApi()
        await follow(conversation, patched("work:t1", 4, 3, status="done"))
        assert spoken(conversation).speeches == []

    asyncio.run(scenario())


def test_the_stream_opens_after_the_first_turn_then_after_the_head_it_reached() -> None:
    async def scenario() -> None:
        conversation = RecordingApi([entry(8, "reply", "r1")])
        follow_task = asyncio.create_task(conversation._follow(CONVERSATION, 7))
        await asyncio.wait_for(conversation.reopened.wait(), timeout=5)
        follow_task.cancel()
        assert conversation.opened_after[:2] == [7, 8]

    asyncio.run(scenario())


def test_a_patch_written_against_another_copy_reopens_on_the_whole_screen() -> None:
    async def scenario() -> None:
        conversation = RecordingApi(
            [entry(8, "reply", "r1"), patched("r1", 3, 9, outcome="answered")]
        )
        follow_task = asyncio.create_task(conversation._follow(CONVERSATION, 7))
        await asyncio.wait_for(conversation.reopened.wait(), timeout=5)
        follow_task.cancel()
        assert conversation.opened_after[:2] == [7, 0]

    asyncio.run(scenario())


def test_a_refused_events_stream_is_raised_at_once_not_retried_forever() -> None:
    async def scenario() -> None:
        conversation = RefusedApi([401, 401])
        with pytest.raises(aiohttp.ClientResponseError) as refused:
            await asyncio.wait_for(conversation._follow(CONVERSATION, 1), timeout=5)
        assert refused.value.status == 401
        assert conversation.opens == 1

    asyncio.run(scenario())


def test_a_stream_the_api_could_not_open_yet_is_opened_again() -> None:
    async def scenario() -> None:
        conversation = RefusedApi([503])
        follow_task = asyncio.create_task(conversation._follow(CONVERSATION, 1))
        await asyncio.wait_for(conversation.drained.wait(), timeout=5)
        follow_task.cancel()
        assert conversation.opens == 2

    asyncio.run(scenario())


def _heard(api: RecordingApi, *said: tuple[str, bool]) -> list[str]:
    """Return what the API was told while these stretches of speech were recognised."""

    async def run() -> list[str]:
        told: list[str] = []

        async def tell(draft: str) -> None:
            told.append(draft)

        api._send_draft = tell
        for transcript, is_final in said:
            api.hear(transcript, is_final)
        await asyncio.sleep(0)
        return told

    return asyncio.run(run())


def test_the_api_hears_each_whole_sentence_before_the_turn_is_over() -> None:
    api = RecordingApi()
    told = _heard(
        api,
        ("Find me", False),
        ("Find me a dentist.", False),
        ("Find me a dentist.", True),
        ("On Satur", False),
        ("On Saturday", True),
    )
    assert told == ["Find me a dentist.", "Find me a dentist. On Saturday"]


def test_a_new_turn_is_heard_from_its_own_start() -> None:
    api = RecordingApi()
    _heard(api, ("Find me a dentist.", True))
    asyncio.run(api.send_turn("Find me a dentist."))
    assert _heard(api, ("Thanks.", True)) == ["Thanks."]


def test_nothing_is_told_before_the_session_can_sign_in() -> None:
    api = RecordingApi()
    api.agent_token = None
    assert _heard(api, ("Find me a dentist.", True)) == []


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the turns sent, with an opener's wait cut to nothing."""
    monkeypatch.setattr("src.conversation.OPENER_WAIT_S", 0.0)
    turns: list[str] = []

    async def record(self: VoiceConversation, text: str) -> None:
        turns.append(text)

    monkeypatch.setattr(VoiceConversation, "send_turn", record)
    return turns


async def _say(agent: VoiceTurnAgent, text: str) -> None:
    await agent.on_user_turn_completed(ChatContext(), ChatMessage(role="user", content=[text]))


def test_an_opener_joins_what_follows_it(sent: list[str]) -> None:
    async def run() -> None:
        agent = VoiceTurnAgent(RecordingApi())
        await _say(agent, "Hey.")
        agent.user_talks(True)
        await asyncio.sleep(0.01)
        assert sent == []
        await _say(agent, "How are you doing today?")
        await asyncio.sleep(0.01)

    asyncio.run(run())
    assert sent == ["Hey. How are you doing today?"]


def test_an_opener_nothing_follows_is_a_turn_of_its_own(sent: list[str]) -> None:
    async def run() -> None:
        agent = VoiceTurnAgent(RecordingApi())
        await _say(agent, "Yes.")
        agent.user_talks(True)
        agent.user_talks(False)
        await asyncio.sleep(0.01)

    asyncio.run(run())
    assert sent == ["Yes."]


def test_a_whole_sentence_is_sent_at_once(sent: list[str]) -> None:
    asyncio.run(_say(VoiceTurnAgent(RecordingApi()), "Who wrote Emma?"))
    assert sent == ["Who wrote Emma?"]
