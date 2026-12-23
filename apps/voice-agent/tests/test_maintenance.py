"""While GAIA is upgraded the API answers 503 MAINTENANCE: the session says one line and ends."""

import asyncio
from collections.abc import AsyncIterable, Callable
from types import SimpleNamespace
from typing import cast

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from livekit import rtc
from livekit.agents.voice import SpeechHandle
import pytest
from src.constants import MAINTENANCE_LINE
from src.conversation import VoiceConversation
from src.speech import ReplySpeech

ROOM = SimpleNamespace(name="voice_u1", isconnected=lambda: False)


class SpokenLine:
    """A speech handle that plays in the order it was queued, as LiveKit queues say() behind active speech."""

    def __init__(self, text: AsyncIterable[str], speaker: "RecordingSpeaker") -> None:
        self._text = text
        self._speaker = speaker
        self._played = False

    async def _play(self) -> None:
        if not self._played:
            self._played = True
            self._speaker.spoken.extend([piece async for piece in self._text])

    async def wait_for_playout(self) -> None:
        for line in self._speaker.queued[: self._speaker.queued.index(self) + 1]:
            await line._play()

    def add_done_callback(self, _callback: Callable[[SpeechHandle], None]) -> None:
        return None


class RecordingSpeaker:
    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.queued: list[SpokenLine] = []
        self.closed = False

    def say(self, text: AsyncIterable[str]) -> SpeechHandle:
        line = SpokenLine(text, self)
        self.queued.append(line)
        return cast(SpeechHandle, line)

    def shutdown(self, *, drain: bool = True) -> None:
        self.closed = True


MAINTENANCE_BODY = {"message": "upgrading", "code": "MAINTENANCE"}


async def _conversation_against(
    status: int, body: dict[str, str]
) -> tuple[TestServer, VoiceConversation]:
    async def refuse(_request: web.Request) -> web.Response:
        return web.json_response(body, status=status)

    app = web.Application()
    app.router.add_post("/api/v1/conversations/c1/messages", refuse)
    return await _serving(app)


async def _serving(app: web.Application) -> tuple[TestServer, VoiceConversation]:
    server = TestServer(app)
    await server.start_server()
    conversation = VoiceConversation(str(server.make_url("")), cast(rtc.Room, ROOM), "u1")
    conversation.agent_token = "token"
    conversation.conversation_id = "c1"
    conversation.speaker = RecordingSpeaker()
    return server, conversation


def test_a_maintenance_503_is_spoken_once_and_ends_the_session() -> None:
    async def scenario() -> None:
        server, conversation = await _conversation_against(503, MAINTENANCE_BODY)
        try:
            await conversation.send_turn("what is on my calendar")
        finally:
            await conversation.aclose()
            await server.close()

        speaker = cast(RecordingSpeaker, conversation.speaker)
        assert speaker.spoken == [MAINTENANCE_LINE]
        assert speaker.closed

    asyncio.run(scenario())


def test_any_other_503_is_still_an_error_and_the_session_stays_up() -> None:
    async def scenario() -> None:
        server, conversation = await _conversation_against(503, {"message": "down"})
        try:
            with pytest.raises(aiohttp.ClientResponseError, match="503"):
                await conversation.send_turn("what is on my calendar")
        finally:
            await conversation.aclose()
            await server.close()

        speaker = cast(RecordingSpeaker, conversation.speaker)
        assert speaker.spoken == []
        assert not speaker.closed

    asyncio.run(scenario())


def test_a_call_whose_events_stream_meets_maintenance_hears_the_line_and_ends() -> None:
    """Regression for #2226: a call already running retried the 503 and went silent."""

    async def accept(_request: web.Request) -> web.Response:
        return web.json_response({"seq": 1})

    async def maintenance(_request: web.Request) -> web.Response:
        return web.json_response(MAINTENANCE_BODY, status=503)

    async def scenario() -> None:
        app = web.Application()
        app.router.add_post("/api/v1/conversations/c1/messages", accept)
        app.router.add_get("/api/v1/conversations/c1/events", maintenance)
        server, conversation = await _serving(app)
        try:
            await conversation.send_turn("what is on my calendar")
            assert conversation._follower is not None
            await asyncio.wait_for(conversation._follower, timeout=5)
        finally:
            await conversation.aclose()
            await server.close()

        speaker = cast(RecordingSpeaker, conversation.speaker)
        assert speaker.spoken == [MAINTENANCE_LINE]
        assert speaker.closed

    asyncio.run(scenario())


def test_maintenance_mid_reply_ends_the_reply_then_says_the_line() -> None:
    """Regression for #2226: the line queued behind a reply that would never settle, so it was never said."""

    async def accept(_request: web.Request) -> web.Response:
        return web.json_response({"seq": 1})

    async def maintenance(_request: web.Request) -> web.Response:
        return web.json_response(MAINTENANCE_BODY, status=503)

    async def scenario() -> None:
        app = web.Application()
        app.router.add_post("/api/v1/conversations/c1/messages", accept)
        app.router.add_get("/api/v1/conversations/c1/events", maintenance)
        server, conversation = await _serving(app)
        unsettled = ReplySpeech("r1")
        conversation._speeches["r1"] = unsettled
        conversation._speak(unsettled)
        try:
            await conversation.send_turn("what is on my calendar")
            assert conversation._follower is not None
            await asyncio.wait_for(conversation._follower, timeout=5)
        finally:
            await conversation.aclose()
            await server.close()

        speaker = cast(RecordingSpeaker, conversation.speaker)
        assert speaker.spoken[-1] == MAINTENANCE_LINE
        assert unsettled.settled
        assert speaker.closed

    asyncio.run(scenario())
