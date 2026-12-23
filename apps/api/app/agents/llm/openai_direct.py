"""The client for OpenAI's own API, on the Responses API.

A gpt-5.x response can hold a "commentary" preamble and a "final_answer", often the same
sentence; chat completions joins them with a newline. Responses labels each phase, and
this client says a preamble only when no final answer replaces it.
"""

from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Literal, cast, override

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.constants.llm import OPENAI_AGENT_MAX_OUTPUT_TOKENS, OPENAI_ENCRYPTED_REASONING

_Phase = Literal["commentary", "final_answer"]


class _TextBlock(BaseModel):
    """A Responses text block as langchain-openai builds it; only its phase and stream index are read."""

    model_config = ConfigDict(extra="ignore")

    type: str = ""
    text: str = ""
    index: int | None = None
    phase: _Phase | None = None


def _text_block(block: object) -> _TextBlock | None:
    if not isinstance(block, dict):
        return None
    parsed = _TextBlock.model_validate(block)
    return parsed if parsed.type == "text" else None


class _PreambleHold:
    """One stream's commentary, held until the response shows whether a final answer replaces it.

    A tool call or the stream's end keeps it: words beside a call are said. The final
    answer's first words drop it; an empty final answer replaces nothing. Chunks arriving
    while it is held wait behind it, so the stream keeps its order; each leaves an empty
    stand-in in its place, so a stall deadline still sees the stream alive.
    """

    def __init__(self) -> None:
        # Only a message's first chunk names its phase; its text deltas share its index.
        self._phase_by_index: dict[int, _Phase] = {}
        self._held: list[tuple[ChatGenerationChunk, bool]] = []

    def take(self, chunk: ChatGenerationChunk) -> list[ChatGenerationChunk]:
        """Return the chunks that may leave now that chunk arrived."""
        phases, worded = self._phases(chunk.message.content)
        if "final_answer" in worded:
            kept = [held for held, preamble in self._held if not preamble]
            self._held = []
            return [*kept, chunk]
        if isinstance(chunk.message, AIMessageChunk) and chunk.message.tool_call_chunks:
            return [*self.release(), chunk]
        preamble = "commentary" in phases
        if preamble or self._held:
            self._held.append((chunk, preamble))
            return [ChatGenerationChunk(message=AIMessageChunk(content=[], id=chunk.message.id))]
        return [chunk]

    def release(self) -> list[ChatGenerationChunk]:
        """Return every held chunk, the preamble included: no final answer replaced it."""
        held = [chunk for chunk, _preamble in self._held]
        self._held = []
        return held

    def _phases(self, content: str | Sequence[object]) -> tuple[set[_Phase], set[_Phase]]:
        """Return the phases content touches and those it carries words in, learning each message's as it opens."""
        phases: set[_Phase] = set()
        worded: set[_Phase] = set()
        for block in content if isinstance(content, list) else []:
            text = _text_block(block)
            if text is not None and text.index is not None:
                if text.phase is not None:
                    self._phase_by_index[text.index] = text.phase
                if (phase := self._phase_by_index.get(text.index)) is not None:
                    phases.add(phase)
                    if text.text.strip():
                        worded.add(phase)
        return phases, worded


def _named(chunk: ChatGenerationChunk, response_id: str | None) -> str | None:
    """Give chunk its response's id, which only the stream's first chunk carries; return that id.

    The merged message takes the response's id, so a stream driver holding text by chunk id
    has to see that id on every chunk to meet the text again at the message's end.
    """
    if chunk.message.id is None:
        chunk.message.id = response_id
    return chunk.message.id


def _without_replaced_preamble(result: ChatResult) -> ChatResult:
    """Drop each generation's commentary text when a worded final answer in the same message replaces it."""
    for place, generation in enumerate(result.generations):
        blocks = generation.message.content
        if any(_said(block, "final_answer") for block in blocks):
            kept = [block for block in blocks if _text_phase(block) != "commentary"]
            # Rebuilt, not reassigned: a generation's text is derived from its message once, and a
            # Responses result sets no generation_info to carry over.
            result.generations[place] = ChatGeneration(
                message=generation.message.model_copy(update={"content": kept}),
            )
    return result


def _text_phase(block: object) -> _Phase | None:
    text = _text_block(block)
    return None if text is None else text.phase


def _said(block: object, phase: _Phase) -> bool:
    """Return whether block is text in phase that carries words."""
    text = _text_block(block)
    return text is not None and text.phase == phase and bool(text.text.strip())


class ChatOpenAIDirect(ChatOpenAI):
    """OpenAI's Responses API; a lane that sets reasoning gets the agent output cap."""

    use_responses_api: bool | None = True
    # OpenAI keeps no request; a thinking lane's earlier reasoning comes back encrypted instead.
    store: bool | None = False
    include: list[str] | None = Field(default_factory=lambda: [OPENAI_ENCRYPTED_REASONING])

    @override
    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        **kwargs: object,
    ) -> dict[str, JsonValue]:
        # cast: langchain returns an unparametrized dict of the JSON request body.
        payload = cast(
            "dict[str, JsonValue]", super()._get_request_payload(input_, stop=stop, **kwargs)
        )
        if self.reasoning is not None:
            # The lane's reasoning replaces comms' effort; a thinking model rejects temperature,
            # and its reasoning tokens count against the cap.
            payload.pop("reasoning_effort", None)
            payload.pop("temperature", None)
            payload["max_output_tokens"] = OPENAI_AGENT_MAX_OUTPUT_TOKENS
        return payload

    @override
    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> Iterator[ChatGenerationChunk]:
        hold = _PreambleHold()
        # Equivalent under mutation: response.created, the first chunk, always carries the id.
        response_id: str | None = None  # pragma: no mutate
        # Equivalent under mutation: langchain-core never passes run_manager here, it fires callbacks.
        for chunk in super()._stream(  # pragma: no mutate
            messages, stop=stop, run_manager=run_manager, **kwargs
        ):
            response_id = _named(chunk, response_id)
            yield from hold.take(chunk)
        yield from hold.release()

    @override
    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> AsyncIterator[ChatGenerationChunk]:
        hold = _PreambleHold()
        # Equivalent under mutation: response.created, the first chunk, always carries the id.
        response_id: str | None = None  # pragma: no mutate
        # Equivalent under mutation: langchain-core never passes run_manager here, it fires callbacks.
        async for chunk in super()._astream(  # pragma: no mutate
            messages, stop=stop, run_manager=run_manager, **kwargs
        ):
            response_id = _named(chunk, response_id)
            for ready in hold.take(chunk):
                yield ready
        for ready in hold.release():
            yield ready

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        # Equivalent under mutation: Responses drops stop, and an unstreamed call reads no run_manager.
        result = super()._generate(  # pragma: no mutate
            messages, stop=stop, run_manager=run_manager, **kwargs
        )
        return _without_replaced_preamble(result)

    @override
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        # Equivalent under mutation: Responses drops stop, and an unstreamed call reads no run_manager.
        result = await super()._agenerate(  # pragma: no mutate
            messages, stop=stop, run_manager=run_manager, **kwargs
        )
        return _without_replaced_preamble(result)
