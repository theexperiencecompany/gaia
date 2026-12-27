"""A voice session's conversation on the GAIA API: each spoken turn is sent, and every reply is spoken from its events.

A turn is a POST that returns at once; the replies arrive on the conversation's events
stream, which one follower per session reads and hands to TTS in order. When the user
talks over a reply, the follower posts a barge-in naming it and how far into it they heard.
"""

import asyncio
from collections.abc import AsyncIterable, AsyncIterator
import json
from typing import Annotated, Protocol, cast
from urllib.parse import quote
from uuid import uuid4

import aiohttp
from livekit import rtc
from livekit.agents import Agent
from livekit.agents.llm import ChatContext, ChatItem, ChatMessage
from livekit.agents.voice import SpeechHandle
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter
from typing_extensions import override

from shared.py.conversation_patch import ChangeNotApplicable, with_changes
from shared.py.conversation_wire import (
    NEW_MESSAGE_BREAKER,
    BubbleTextDelta,
    ConversationUpdatedFrame,
    ReplyDelta,
    ReplyDeltaFrame,
    ReplyItem,
    ReplyOutcome,
    ScreenFrame,
    ScreenInsertFrame,
    ScreenItemHeader,
    ScreenPatchFrame,
    ScreenUpdateFrame,
)
from shared.py.retry import STREAM_RECONNECT, is_retryable_status, retrying
from shared.py.wide_events import VoiceContext, log, log_context, wide_task
from src.constants import (
    CONVERSATION_DESCRIPTION_TOPIC,
    CONVERSATION_ID_TOPIC,
    FOLLOW_RECONNECT_DELAY_S,
    FRONTEND_STREAM_TOPIC,
    MAINTENANCE_ERROR_CODE,
    MAINTENANCE_LINE,
    OPENER_MAX_WORDS,
    OPENER_WAIT_S,
    SENTENCE_ENDINGS,
    SSE_DATA_PREFIX,
    VOICE_SYSTEM_PROMPT,
    LogTag,
)
from src.speech import Flush, ReplySpeech

HTTP_SERVICE_UNAVAILABLE = 503

_Item = Annotated[ReplyItem | ScreenItemHeader, Field(union_mode="left_to_right")]


def _reconnectable(error: BaseException) -> bool:
    """Whether opening the events stream may pass on a retry: a network failure, or a status that can."""
    if isinstance(error, aiohttp.ClientResponseError):
        return is_retryable_status(error.status)
    return isinstance(error, aiohttp.ClientError | TimeoutError)


def _log_drop(attempt: int, error: BaseException) -> None:
    log.warning(f"{LogTag.VOICE} events stream could not open", attempt=attempt, error=str(error))


class _OtherFrame(BaseModel):
    """A frame voice does not act on: the conversation's state, or a retracted attempt."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    kind: str


_Frame = (
    ScreenFrame[_Item]
    | ScreenInsertFrame[_Item]
    | ScreenUpdateFrame[_Item]
    | ScreenPatchFrame
    | ReplyDeltaFrame
    | ConversationUpdatedFrame
    | _OtherFrame
)


class ConversationEvent(BaseModel):
    """One frame of the events stream: the screen, a patch to it, or a live delta."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    frame: _Frame = Field(union_mode="left_to_right")


_EVENT: TypeAdapter[ConversationEvent] = TypeAdapter(ConversationEvent)


def parse_event(data: str) -> ConversationEvent:
    """Parse one SSE data payload of the events stream."""
    return _EVENT.validate_json(data)


class StaleScreen(Exception):
    """A patch was written against a copy of a reply this session does not hold."""


class MaintenanceError(Exception):
    """The API refused a request because GAIA is switched off for an upgrade."""


class Speaker(Protocol):
    """What speaks a reply: the AgentSession, whose say() plays a text stream as one interruptible speech."""

    def say(self, text: AsyncIterable[str]) -> SpeechHandle: ...

    def shutdown(self, *, drain: bool = True) -> None: ...


class VoiceConversation:
    """The session's conversation: sends turns, follows the events, speaks replies, reports barge-ins."""

    def __init__(self, base_url: str, room: rtc.Room, user_id: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.room = room
        self.user_id = user_id
        self.agent_token: str | None = None
        self.conversation_id: str | None = None
        self.speaker: Speaker | None = None
        self._http: aiohttp.ClientSession | None = None
        self._follower: asyncio.Task[None] | None = None
        self._speeches: dict[str, ReplySpeech] = {}
        self._deltas_seen: set[tuple[str, int]] = set()
        # How many bubbles each reply has opened, so a new one is spoken after a break.
        self._bubbles: dict[str, int] = {}
        self._speaking: set[str] = set()
        # Each reply this connection was sent, as JSON, and how many patches it took since.
        self._held: dict[str, tuple[JsonValue, int]] = {}
        # The log head the connection's screen reached; 0 opens on the whole screen.
        self._head = 0
        self._tasks: set[asyncio.Task[None]] = set()
        # The turn being spoken: its finished stretches, and the draft the API was last told.
        self._said: list[str] = []
        self._draft = ""

    def set_backend_url(self, url: str) -> None:
        """Point this session at the backend that minted it (one shared agent serves several APIs)."""
        self.base_url = url.rstrip("/")

    async def set_conversation_id(self, conversation_id: str) -> None:
        """Adopt the conversation and tell the room which one it is."""
        self.conversation_id = conversation_id
        await self._send_room_text(conversation_id, CONVERSATION_ID_TOPIC)
        await self.forward(json.dumps({"conversation_id": conversation_id}))

    def hear(self, transcript: str, is_final: bool) -> None:
        """Tell the API what is being said once it reads as a whole sentence, so the reply is prepared early.

        The recogniser has a sentence about half a second before the turn is known to be over.
        """
        draft = " ".join([*self._said, transcript])
        if is_final:
            self._said.append(transcript)
        is_sentence = is_final or transcript.endswith(SENTENCE_ENDINGS)
        if not is_sentence or draft == self._draft or self.agent_token is None:
            return
        self._draft = draft
        task = asyncio.create_task(self._send_draft(draft))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send_draft(self, draft: str) -> None:
        """Send one draft; the turn does not need it, so a failure costs only the head start."""
        try:
            async with self._session().post(
                f"{self.base_url}/api/v1/voice/draft", json={"text": draft}, headers=self._headers()
            ) as resp:
                resp.raise_for_status()
        except (aiohttp.ClientError, TimeoutError) as error:
            log.warning(f"{LogTag.VOICE} draft not taken", error=str(error))

    async def send_turn(self, text: str) -> None:
        """Append the user's spoken turn to the conversation; its reply is spoken by the follower."""
        self._said.clear()
        self._draft = ""
        if self.conversation_id is None:
            # A session started outside a conversation opens a new one; the client mints its id.
            await self.set_conversation_id(str(uuid4()))
        conversation_id = self._conversation()
        encoded_id = quote(conversation_id, safe="")
        try:
            accepted = await self._post(
                f"/api/v1/conversations/{encoded_id}/messages",
                {"message_id": uuid4().hex, "text": text, "voice": True},
            )
        except MaintenanceError:
            await self._end_for_maintenance()
            return
        seq = accepted["seq"]
        if not isinstance(seq, int):
            raise TypeError(f"the API accepted the turn without a seq: {accepted!r}")
        if self._follower is None or self._follower.done():
            self._follower = asyncio.create_task(self._follow(conversation_id, seq))

    async def _end_for_maintenance(self) -> None:
        """Say the maintenance line, then ask the session to end.

        shutdown, not aclose: the close drains the session's speech tasks, and the user-turn
        callback this may run in is one of them, so awaiting it here would wait on itself.
        """
        if self.speaker is None:
            raise RuntimeError("the voice session has no speaker yet")
        # The line queues behind any reply still speaking, and no more of its text will come.
        for speech in self._speeches.values():
            if not speech.settled:
                speech.finish()
        await self.speaker.say(_one_utterance(MAINTENANCE_LINE)).wait_for_playout()
        self.speaker.shutdown()

    async def forward(self, payload: str) -> None:
        """Send a display event to the frontend over the room's data channel."""
        await self._send_room_text(payload, FRONTEND_STREAM_TOPIC)

    async def aclose(self) -> None:
        """Stop following and close the HTTP session."""
        if self._follower is not None:
            self._follower.cancel()
        if self._http is not None and not self._http.closed:
            await self._http.close()

    async def _follow(self, conversation_id: str, after_seq: int) -> None:
        """Speak every reply opened after after_seq, reopening the stream as it ends.

        A stream that cannot be opened is retried under STREAM_RECONNECT and then raised; a refusal
        (a 4xx other than 408 and 429) is raised at once, and maintenance ends the session.
        """
        # The first turn's own entry: the stream then opens on what came after it.
        self._head = after_seq
        try:
            while True:
                async for attempt in retrying(STREAM_RECONNECT, _reconnectable, _log_drop):
                    with attempt:
                        await self._follow_once(conversation_id, after_seq)
                await asyncio.sleep(FOLLOW_RECONNECT_DELAY_S)
        except MaintenanceError:
            await self._end_for_maintenance()

    async def _follow_once(self, conversation_id: str, after_seq: int) -> None:
        """Read one connection; a drop after it delivered ends it like a close, so the retries start over."""
        delivered = False
        # Patches are written against what a connection itself sent.
        self._held.clear()
        async with log_context(
            "voice_follow", user_id=self.user_id, conversation_id=conversation_id
        ):
            log.set(voice=VoiceContext(operation="follow", room=self.room_name))
            try:
                async for event in self._events(conversation_id, self._head):
                    delivered = True
                    await self.apply(event.frame, after_seq)
            except (aiohttp.ClientError, TimeoutError) as error:
                if not delivered:
                    raise
                log.warning(f"{LogTag.VOICE} events stream dropped", error=str(error))
            except StaleScreen as stale:
                # The whole screen heals it: a reply already spoken is not spoken again.
                self._head = 0
                log.warning(f"{LogTag.VOICE} events stream reopened whole", error=str(stale))

    async def apply(self, frame: _Frame, after_seq: int) -> None:
        """Speak and display one frame; replies at or before after_seq were never this session's."""
        match frame:
            case ScreenFrame(items=items, head=head):
                for item in items:
                    self._take(item, after_seq)
                self._head = head
            case ScreenInsertFrame(item=item, head=head) | ScreenUpdateFrame(item=item, head=head):
                self._take(item, after_seq)
                self._head = head
            case ScreenPatchFrame(id=item_id, head=head) if item_id in self._held:
                self._reply(self._patched(frame), after_seq)
                self._head = head
            case ReplyDeltaFrame(reply_id=str(reply_id), index=index, payload=payload):
                self._delta(reply_id, index, payload)
            case ConversationUpdatedFrame(description=description):
                await self._send_room_text(description, CONVERSATION_DESCRIPTION_TOPIC)
            case ScreenPatchFrame() | ReplyDeltaFrame() | _OtherFrame():
                pass  # a patch of an item not held, or a frame voice has no use for

    def _take(self, item: object, after_seq: int) -> None:
        """Hold a reply the connection sent whole, so its patches apply, and speak it."""
        if isinstance(item, ReplyItem):
            self._held[item.id] = (item.model_dump(mode="json"), 0)
            self._reply(item, after_seq)

    def _patched(self, patch: ScreenPatchFrame) -> ReplyItem:
        """Return the held reply with the patch applied; StaleScreen when it was written against another copy."""
        held, taken = self._held[patch.id]
        if patch.base != taken:
            raise StaleScreen(f"patch {patch.base} of {patch.id}, holding {taken}")
        try:
            changed = with_changes(held, patch.changes)
        except ChangeNotApplicable as error:
            raise StaleScreen(str(error)) from error
        self._held[patch.id] = (changed, taken + 1)
        return ReplyItem.model_validate(changed)

    def _reply(self, item: ReplyItem, after_seq: int) -> None:
        """Open a speech for a reply item of this session's, and finish it once the reply settles."""
        if item.seq > after_seq and item.id not in self._speeches:
            self._speeches[item.id] = ReplySpeech(item.id)
        speech = self._speeches.get(item.id)
        if item.outcome is not None and speech is not None and not speech.settled:
            self._spoken(speech, speech.finish())
            if item.outcome is ReplyOutcome.FAILED:
                self._apologise(item)

    def _delta(self, reply_id: str, index: int, payload: ReplyDelta) -> None:
        """Speak what the delta adds: a new bubble follows the last one after the break the reply's text joins them with."""
        speech = self._speeches.get(reply_id)
        if speech is None or (reply_id, index) in self._deltas_seen:
            return
        self._deltas_seen.add((reply_id, index))
        match payload:
            case BubbleTextDelta(bubble=bubble, text=text):
                opens = bubble >= self._bubbles.get(reply_id, 0)
                self._bubbles[reply_id] = max(self._bubbles.get(reply_id, 0), bubble + 1)
                piece = f"{NEW_MESSAGE_BREAKER}{text}" if opens and bubble > 0 else text
                self._spoken(speech, speech.add(piece))
            case _:
                pass

    def _spoken(self, speech: ReplySpeech, flushed: Flush | None) -> None:
        """Start speaking the reply with its first spoken chunk; every device shows it from the events stream."""
        if flushed is None:
            return
        if flushed.spoken and speech.reply_id not in self._speaking:
            self._speak(speech)

    def _speak(self, speech: ReplySpeech) -> None:
        if self.speaker is None:
            raise RuntimeError("a reply arrived before the voice session could speak it")
        self._speaking.add(speech.reply_id)
        handle = self.speaker.say(speech.chunks())
        handle.add_done_callback(lambda done: self._on_speech_done(speech, done))

    def _apologise(self, reply: ReplyItem) -> None:
        """Say the server's failure line after whatever of the reply was spoken; every device shows the same line."""
        if self.speaker is None:
            raise RuntimeError("a reply failed before the voice session could speak")
        log.error(
            f"{LogTag.VOICE} reply failed",
            phase="reply_failed",
            reply_id=reply.id,
            failure=reply.failure,
        )
        if reply.failure_line is None:
            raise ValueError(f"failed reply {reply.id} carries no failure line")
        self.speaker.say(_one_utterance(reply.failure_line))

    def _on_speech_done(self, speech: ReplySpeech, handle: SpeechHandle) -> None:
        """Report a barge-in when the user cut the reply off before its end."""
        if not handle.interrupted:
            return
        heard_through = speech.heard_through(heard_text(handle.chat_items))
        if speech.settled and heard_through >= len(speech.text):
            return
        task = asyncio.create_task(self._barge_in(speech.reply_id, heard_through))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _barge_in(self, reply_id: str, heard_through: int) -> None:
        conversation_id = self._conversation()
        async with log_context(
            "voice_barge_in", user_id=self.user_id, conversation_id=conversation_id
        ):
            log.set(
                voice=VoiceContext(
                    operation="barge_in",
                    room=self.room_name,
                    reply_id=reply_id,
                    heard_through=heard_through,
                )
            )
            await self._post(
                f"/api/v1/conversations/{quote(conversation_id, safe='')}/barge-in",
                {"reply_id": reply_id, "heard_through": heard_through},
            )

    async def _events(self, conversation_id: str, after: int) -> AsyncIterator[ConversationEvent]:
        """Open the events stream: what is new or changed since log head after, the whole screen at 0."""
        params = {"after": after} if after else {}
        async with self._session().get(
            f"{self.base_url}/api/v1/conversations/{quote(conversation_id, safe='')}/events",
            params=params,
            headers=self._headers(),
            timeout=aiohttp.ClientTimeout(total=None, sock_read=None),
        ) as resp:
            await _raise_for_refusal(resp)
            async for raw in resp.content:
                line = raw.decode("utf-8").strip()
                if line.startswith(SSE_DATA_PREFIX):
                    yield parse_event(line[len(SSE_DATA_PREFIX) :])

    async def _post(self, path: str, body: dict[str, object]) -> dict[str, object]:
        async with self._session().post(
            f"{self.base_url}{path}", json=body, headers=self._headers()
        ) as resp:
            if resp.status >= 400:
                log.error(
                    f"{LogTag.VOICE} API refused the request",
                    status=resp.status,
                    body=(await resp.text())[:500],
                )
            await _raise_for_refusal(resp)
            return cast("dict[str, object]", await resp.json())

    def _session(self) -> aiohttp.ClientSession:
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
        return self._http

    def _headers(self) -> dict[str, str]:
        if self.agent_token is None:
            raise RuntimeError("the voice session has no agent token yet")
        return {"Authorization": f"Bearer {self.agent_token}"}

    def _conversation(self) -> str:
        if self.conversation_id is None:
            raise RuntimeError("the voice session has no conversation yet")
        return self.conversation_id

    @property
    def room_name(self) -> str:
        """Return the room's name, for the events this session logs."""
        return self.room.name

    async def _send_room_text(self, text: str, topic: str) -> None:
        if self.room.isconnected():
            await self.room.local_participant.send_text(text, topic=topic)


async def _raise_for_refusal(resp: aiohttp.ClientResponse) -> None:
    """Raise MaintenanceError for the API's 503 MAINTENANCE, ClientResponseError for any other refusal."""
    if (
        resp.status == HTTP_SERVICE_UNAVAILABLE
        and _error_code(await resp.text()) == MAINTENANCE_ERROR_CODE
    ):
        raise MaintenanceError
    resp.raise_for_status()


def _error_code(body: str) -> str | None:
    """Return the ``code`` of an error envelope body, or None when the body is not one."""
    try:
        envelope = json.loads(body)
    except ValueError:
        return None
    code = envelope.get("code") if isinstance(envelope, dict) else None
    return code if isinstance(code, str) else None


async def _one_utterance(text: str) -> AsyncIterator[str]:
    yield text


def heard_text(items: list[ChatItem]) -> str:
    """Return what TTS reports as played of a speech: its assistant message, cut where it was interrupted."""
    for item in items:
        if isinstance(item, ChatMessage) and item.role == "assistant":
            return item.text_content or ""
    return ""


class VoiceTurnAgent(Agent):
    """The session's agent: each finished user turn goes to the conversation, which answers on its events."""

    def __init__(self, conversation: VoiceConversation) -> None:
        super().__init__(instructions=VOICE_SYSTEM_PROMPT)
        self._conversation = conversation
        self._turns = 0
        # The start of a turn ("Hey."), waiting for the rest of it.
        self._opener = ""
        self._opener_wait: asyncio.Task[None] | None = None

    @override
    async def on_user_turn_completed(self, turn_ctx: ChatContext, new_message: ChatMessage) -> None:
        """Send the turn, or hold it when it is only an opener; LiveKit has no LLM here, so it generates nothing."""
        conversation = self._conversation
        async with wide_task(
            "voice_turn", user_id=conversation.user_id, conversation_id=conversation.conversation_id
        ):
            self._stop_waiting()
            text = " ".join(filter(None, (self._opener, new_message.text_content)))
            if text and len(text.split()) <= OPENER_MAX_WORDS:
                log.set(voice=VoiceContext(operation="opener_held", room=conversation.room_name))
                self._opener = text
                self.user_talks(False)
                return
            self._opener = ""
            await self._send(text)

    def user_talks(self, is_talking: bool) -> None:
        """Hold the opener while the user goes on talking, and count its wait from when they stop."""
        self._stop_waiting()
        if self._opener and not is_talking:
            self._opener_wait = asyncio.create_task(self._send_opener())

    def _stop_waiting(self) -> None:
        if self._opener_wait is not None:
            self._opener_wait.cancel()
            self._opener_wait = None

    async def _send_opener(self) -> None:
        """Send the opener as a turn of its own once nothing follows it."""
        await asyncio.sleep(OPENER_WAIT_S)
        # From here on it is being sent: more speech is a turn of its own.
        text, self._opener, self._opener_wait = self._opener, "", None
        conversation = self._conversation
        async with wide_task(
            "voice_turn", user_id=conversation.user_id, conversation_id=conversation.conversation_id
        ):
            await self._send(text)

    async def _send(self, text: str) -> None:
        self._turns += 1
        room = self._conversation.room_name
        log.set(voice=VoiceContext(operation="turn", room=room, turn_index=self._turns))
        if not text:
            log.warning(f"{LogTag.VOICE} empty user turn, nothing sent", turn_index=self._turns)
            return
        await self._conversation.send_turn(text)
