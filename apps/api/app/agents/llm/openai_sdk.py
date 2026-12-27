"""The calls GAIA makes on OpenAI's own SDK, for what LangChain has no client for; each writes its ledger row.

No client leaves this module: a caller gets the answer, never a way to call around the recorder.
"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from weakref import WeakKeyDictionary

import httpx
from openai import AsyncOpenAI, DefaultAsyncHttpxClient
from openai.types.audio.transcription import UsageDuration
from openai.types.responses import (
    ResponseCompletedEvent,
    ResponseIncompleteEvent,
    ResponseStreamEvent,
    ResponseUsage,
)
from openai.types.shared import ReasoningEffort

from app.agents.llm.prompt_shape import PromptShape
from app.constants.llm import (
    AUDIO_TRANSCRIPTION_LABEL,
    IMAGE_GENERATION_LABEL,
    OPENAI_IMAGE_MODEL_NAME,
    OPENAI_IMAGE_SIZE,
    WHISPER_MODEL_NAME,
)
from app.models.openai_usage_models import OpenAIInputDetails
from app.services.llm_attribution import CallSubject
from app.services.llm_metering import CallOwner, ModelAnswer, TokenUsage, recorded_call

_HTTP_LIMITS = httpx.Limits(
    max_connections=200,
    max_keepalive_connections=100,
    keepalive_expiry=60.0,
)
_HTTP_TIMEOUT = httpx.Timeout(connect=5.0, read=120.0, write=30.0, pool=15.0)
_LOOP_HTTP_CLIENTS: WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    WeakKeyDictionary()
)
_LOOP_SDK_CLIENTS: WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[tuple[str, str | None], AsyncOpenAI]
] = WeakKeyDictionary()


def build_openai_http_client() -> httpx.AsyncClient:
    """Return an HTTP/1.1 keep-alive pooled AsyncClient (60s keepalive) for OpenAI hosts.

    HTTP/1.1 connection pooling opens parallel warm TLS sockets under concurrent load without
    single-connection HTTP/2 flow-control contention or pure-Python h2 framing overhead.
    """
    return DefaultAsyncHttpxClient(http2=False, limits=_HTTP_LIMITS, timeout=_HTTP_TIMEOUT)


def _shared_loop_http_client(loop: asyncio.AbstractEventLoop) -> httpx.AsyncClient:
    client = _LOOP_HTTP_CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = build_openai_http_client()
        _LOOP_HTTP_CLIENTS[loop] = client
    return client


@dataclass(frozen=True)
class OpenAIAccess:
    """Whose key a call runs on, and where; base_url None is OpenAI itself."""

    api_key: str
    base_url: str | None = None

    def client(self) -> AsyncOpenAI:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            http_client = build_openai_http_client()
            if self.base_url is None:
                return AsyncOpenAI(api_key=self.api_key, http_client=http_client)
            return AsyncOpenAI(
                api_key=self.api_key, base_url=self.base_url, http_client=http_client
            )
        by_key = _LOOP_SDK_CLIENTS.setdefault(loop, {})
        cache_key = (self.api_key, self.base_url)
        cached = by_key.get(cache_key)
        if cached is not None and not cached.is_closed():
            return cached
        http_client = _shared_loop_http_client(loop)
        created = (
            AsyncOpenAI(api_key=self.api_key, http_client=http_client)
            if self.base_url is None
            else AsyncOpenAI(api_key=self.api_key, base_url=self.base_url, http_client=http_client)
        )
        by_key[cache_key] = created
        return created


@dataclass(frozen=True)
class AudioClip:
    filename: str
    content: bytes
    content_type: str


@dataclass(frozen=True)
class ResponseRequest:
    """One streamed Responses request: standing instructions, one input, and the cache key they share."""

    model: str
    instructions: str
    model_input: str
    reasoning_effort: ReasoningEffort
    max_output_tokens: int
    prompt_cache_key: str


async def create_image(access: OpenAIAccess, prompt: str, *, user_id: str) -> str | None:
    """Draw prompt and return the image as base64; None when the reply carries none. Never charged to user_id."""
    async with recorded_call(
        OPENAI_IMAGE_MODEL_NAME,
        CallSubject(IMAGE_GENERATION_LABEL),
        owner=CallOwner(user_id=user_id),
    ) as answer:
        result = await access.client().images.generate(
            model=OPENAI_IMAGE_MODEL_NAME, prompt=prompt, size=OPENAI_IMAGE_SIZE
        )
        if result.usage is not None:
            answer.usage = TokenUsage(
                input_tokens=result.usage.input_tokens,
                output_tokens=result.usage.output_tokens,
                cached_tokens=0,
                reasoning_tokens=0,
            )
    return result.data[0].b64_json if result.data else None


async def transcribe(access: OpenAIAccess, clip: AudioClip, *, user_id: str) -> str:
    """Return what is said in clip. Billed by the second of audio, and never charged to user_id."""
    async with recorded_call(
        WHISPER_MODEL_NAME,
        CallSubject(AUDIO_TRANSCRIPTION_LABEL),
        owner=CallOwner(user_id=user_id),
    ) as answer:
        reply = await access.client().audio.transcriptions.create(
            model=WHISPER_MODEL_NAME, file=(clip.filename, clip.content, clip.content_type)
        )
        answer.audio_seconds = (
            reply.usage.seconds if isinstance(reply.usage, UsageDuration) else 0.0
        )
    return reply.text or ""


@asynccontextmanager
async def stream_response(
    access: OpenAIAccess, request: ResponseRequest, subject: CallSubject, owner: CallOwner
) -> AsyncGenerator[AsyncIterator[ResponseStreamEvent]]:
    """Open request and give its events; the row is written when the reader leaves, however it leaves."""
    async with recorded_call(
        request.model,
        subject,
        owner=owner,
        shape=lambda: PromptShape.of_text(
            static=request.instructions,
            new=request.model_input,
            model=request.model,
            cache_key=request.prompt_cache_key,
        ),
    ) as answer:
        stream = await access.client().responses.create(
            model=request.model,
            instructions=request.instructions,
            input=request.model_input,
            reasoning={"effort": request.reasoning_effort},
            max_output_tokens=request.max_output_tokens,
            prompt_cache_key=request.prompt_cache_key,
            stream=True,
        )
        yield _noting_usage(stream, answer)


async def _noting_usage(
    stream: AsyncIterator[ResponseStreamEvent], answer: ModelAnswer
) -> AsyncIterator[ResponseStreamEvent]:
    """Pass every event on, stating the usage its closing event reports."""
    async for event in stream:
        if isinstance(event, ResponseCompletedEvent | ResponseIncompleteEvent) and (
            usage := event.response.usage
        ):
            answer.usage = _token_usage(usage)
            answer.generation_id = event.response.id
            answer.model_served = event.response.model
            answer.finish_reason = event.response.status
        yield event


def _token_usage(usage: ResponseUsage) -> TokenUsage:
    reported = usage.input_tokens_details
    details = OpenAIInputDetails.model_validate(reported.model_dump() if reported else {})
    reasoning = usage.output_tokens_details
    return TokenUsage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cached_tokens=details.cached_tokens or 0,
        reasoning_tokens=reasoning.reasoning_tokens if reasoning else 0,
        cache_write_tokens=details.cache_write_tokens or 0,
        cache_write_12h_tokens=details.cache_write_12h_tokens,
    )
