"""The chat clients GAIA may build: LangChain's own, each writing its ledger row where the provider answers.

RecordedChatModel sits outside a client's _agenerate and _astream, the two methods every async
call ends in, whoever makes it and through whatever wrapper: a graph's model node, a one-shot, the
summarizer's bare ainvoke, a retry, a fallback. One provider request is one row. The
provider-boundary lint refuses a LangChain chat client built or subclassed anywhere but here and
in the provider modules, so a new client cannot forget to be one of these.

Async only: a sync call has no loop to record on, so it is refused before it costs anything.
"""

from collections.abc import AsyncGenerator, AsyncIterator, Iterator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, aclosing
from contextvars import ContextVar
from typing import Annotated, cast, override

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.messages.ai import UsageMetadata, add_usage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.runnables import RunnableConfig
from langchain_google_genai import ChatGoogleGenerativeAI as _ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI as _ChatOpenAI
from langchain_openrouter import ChatOpenRouter as _ChatOpenRouter
from pydantic import BaseModel, BeforeValidator, ConfigDict

from app.agents.llm.prompt_shape import PromptShape
from app.constants.llm import UNKNOWN_MODEL_NAME
from app.services.llm_attribution import calling_with
from app.services.llm_metering import (
    ModelAnswer,
    extract_finish_reason,
    extract_generation_id,
    extract_message_cost,
    extract_message_model,
    extract_message_provider,
    extract_message_usage,
    mapping_or_none,
    recorded_call,
    served_fast,
)

#: Set while a client's _agenerate runs: ChatOpenRouter answers it by streaming from itself.
_answering: ContextVar[bool] = ContextVar("recorded_call_answering", default=False)


class SyncModelCallError(RuntimeError):
    """A chat client was called synchronously, where its spend could not be recorded."""


class _ReplyOutput(BaseModel):
    """What LangChain leaves beside an unstreamed reply; the provider's price is among its usage."""

    model_config = ConfigDict(extra="ignore")

    token_usage: Annotated[dict[str, object] | None, BeforeValidator(mapping_or_none)] = None


class _RequestParams(BaseModel):
    """The parameters bound to a request that shape its prompt or name the provider's cache of it."""

    model_config = ConfigDict(extra="ignore")

    tools: object = None
    tool_placements: dict[str, str] | None = None
    prompt_cache_key: str | None = None
    session_id: str | None = None


class _Heard:
    """What one chat answer says about itself, gathered whole or chunk by chunk, never its words."""

    def __init__(self, answer: ModelAnswer) -> None:
        self._answer = answer
        self._usage: UsageMetadata | None = None
        self._facts: dict[str, object] = {}

    def result(self, result: ChatResult) -> None:
        # The non-streaming path leaves the id, the price and the finish reason beside the message.
        output = result.llm_output or {}
        self._facts.update(output)
        self._facts.update(_ReplyOutput.model_validate(output).token_usage or {})
        for generation in result.generations:
            self._message(generation.message, generation.generation_info)
        self.settle()

    def chunk(self, chunk: ChatGenerationChunk) -> None:
        self._message(chunk.message, chunk.generation_info)
        # From here on the call is paid for, even if its reader stops listening.
        if self._usage is not None:
            self.settle()

    def _message(self, message: BaseMessage, info: Mapping[str, object] | None) -> None:
        self._facts.update(info or {})
        self._facts.update(message.response_metadata)
        if not isinstance(message, AIMessage):
            return
        if message.tool_calls or message.invalid_tool_calls:
            self._answer.called_tools = True
        if message.usage_metadata is not None:
            self._usage = add_usage(self._usage, message.usage_metadata)

    def settle(self) -> None:
        """Write what was heard so far on the answer, read the one way every reply is read."""
        said = AIMessage([], usage_metadata=self._usage, response_metadata=self._facts)
        self._answer.usage = extract_message_usage(said)
        self._answer.cost = extract_message_cost(said)
        self._answer.model_served = extract_message_model(said)
        self._answer.provider = extract_message_provider(said)
        self._answer.generation_id = extract_generation_id(said)
        self._answer.finish_reason = extract_finish_reason(said)
        self._answer.fast = served_fast(said)


class RecordedChatModel(BaseChatModel):
    """Mixed in first, so it wraps everything a client's own class changes about its answers."""

    @override
    async def ainvoke(
        self,
        input: LanguageModelInput,
        config: RunnableConfig | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: object,
    ) -> AIMessage:
        """Answer as LangChain does, with config in reach of the row the call writes."""
        with calling_with(config):
            return await super().ainvoke(input, config, stop=stop, **kwargs)

    @override
    async def astream(
        self,
        input: LanguageModelInput,
        config: RunnableConfig | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: object,
    ) -> AsyncIterator[AIMessageChunk]:
        """Stream as LangChain does, with config in reach of the row the call writes."""
        # cast: declared an iterator, LangChain's astream is the generator it is written as.
        chunks = cast(
            "AsyncGenerator[AIMessageChunk]", super().astream(input, config, stop=stop, **kwargs)
        )
        async with aclosing(chunks) as stream:
            # The request is made for the first chunk. Past it the consumer's own calls run between
            # chunks, in this same context, and must not read this one's config.
            with calling_with(config):
                first = await anext(stream)
            yield first
            async for chunk in stream:
                yield chunk

    @override
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        async with self._recording(messages, kwargs) as answer:
            nested = _answering.set(True)
            try:
                result = await super()._agenerate(
                    messages, stop=stop, run_manager=run_manager, **kwargs
                )
            finally:
                _answering.reset(nested)
            _Heard(answer).result(result)
            return result

    @override
    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> AsyncIterator[ChatGenerationChunk]:
        stream = super()._astream(messages, stop=stop, run_manager=run_manager, **kwargs)
        if _answering.get():
            async for chunk in stream:
                yield chunk
            return
        async with self._recording(messages, kwargs) as answer:
            heard = _Heard(answer)
            async for chunk in stream:
                heard.chunk(chunk)
                yield chunk
            heard.settle()

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> ChatResult:
        raise SyncModelCallError(f"{type(self).__name__} is async only: await it")

    @override
    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> Iterator[ChatGenerationChunk]:
        raise SyncModelCallError(f"{type(self).__name__} is async only: await it")

    def _recording(
        self, messages: Sequence[BaseMessage], params: Mapping[str, object]
    ) -> AbstractAsyncContextManager[ModelAnswer]:
        """Hold this request open as the call the ambient run says it is."""
        model, sent = self._model_id(), _RequestParams.model_validate(params)
        return recorded_call(
            model,
            shape=lambda: PromptShape.of(
                messages,
                sent.tools,
                model=model,
                cache_key=sent.prompt_cache_key or sent.session_id,
                tool_placements=sent.tool_placements,
            ),
        )

    def _model_id(self) -> str:
        """Return the model this client asks for, which every client GAIA builds has as model."""
        model = getattr(self, "model", None)
        return model if isinstance(model, str) else UNKNOWN_MODEL_NAME


class ChatOpenAI(RecordedChatModel, _ChatOpenAI):
    """LangChain's OpenAI-wire client, recorded."""


class ChatOpenRouter(RecordedChatModel, _ChatOpenRouter):
    """LangChain's OpenRouter client, recorded."""


class ChatGoogleGenerativeAI(RecordedChatModel, _ChatGoogleGenerativeAI):
    """LangChain's Gemini client, recorded."""
