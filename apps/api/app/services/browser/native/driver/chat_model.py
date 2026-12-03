"""The browser's own chat model: Jev's tiny text model, which also reads pages for the executor.

A Browser-Use chat model (OpenAI wire, which OpenRouter and the dev endpoint
both speak), and every call it makes is metered as it lands. Browser-Use's extract
reads a page through it; Jev asks it for one structured answer (answer).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TypeVar, overload
import uuid

from browser_use import ChatOpenAI
from browser_use.llm.base import BaseChatModel
from browser_use.llm.exceptions import ModelError
from browser_use.llm.messages import BaseMessage, SystemMessage, UserMessage
from browser_use.llm.views import ChatInvokeCompletion, ChatInvokeUsage
from pydantic import BaseModel
from pydantic_core import CoreSchema, core_schema

from app.agents.llm.dev_lane import custom_endpoint, custom_lane_forced, session_headers
from app.config.settings import settings
from app.constants.browser import (
    BROWSER_MODEL_LLM_TIMEOUT_SECONDS,
    JEV_TEXT_HEDGE_SECONDS,
    JEV_TEXT_OPENROUTER_KEY_MISSING,
    BrowserModelEffort,
)
from app.constants.llm import (
    DEV_LLM_BROWSER_HEADERS,
    OPENAI_REASONING_EFFORT,
    OPENROUTER_REASONING_EFFORT,
    ReasoningLevel,
)
from app.services.browser.exceptions import BrowserAutomationError, BrowserUnavailableError
from app.services.browser.hedge import first_answer
from app.services.browser.metering import MeterFn, ModelCall

T = TypeVar("T", bound=BaseModel)

# OpenRouter is OpenAI-wire-compatible; Browser-Use talks to it via ChatOpenAI.
_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# The cap counts reasoning tokens too, so it sits far above any value or page extract it writes.
_TEXT_MAX_COMPLETION_TOKENS = 4096
# The lightest effort each lane accepts: the text model writes values and extracts, it does not plan.
_TEXT_REASONING = ReasoningLevel.LIGHT


class TextModelError(BrowserAutomationError):
    """The provider failed a call outright (an error answer, a rate limit): no answer came."""


class MeteredChatModel:
    """A Browser-Use chat model that hedges its slow tail and meters each call.

    A call not answered within hedge_after seconds gets an identical second
    request, and the first answer wins: a provider's occasional multi-minute
    stall costs hedge_after plus a normal call instead of a step timeout. The
    losing request is billed too, so it is recorded once it lands.
    """

    # BaseChatModel's protocol declares it; only Browser-Use's own Agent reads it.
    _verified_api_keys = True

    def __init__(self, inner: BaseChatModel, meter: MeterFn, hedge_after: float) -> None:
        self._inner = inner
        self._meter = meter
        self._hedge_after = hedge_after
        self.model = inner.model

    @property
    def provider(self) -> str:
        return self._inner.provider

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def model_name(self) -> str:
        return self._inner.model

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: type, handler: object) -> CoreSchema:
        del source_type, handler
        return core_schema.any_schema()

    @overload
    async def ainvoke(
        self, messages: list[BaseMessage], output_format: None = None, **kwargs: object
    ) -> ChatInvokeCompletion[str]: ...

    @overload
    async def ainvoke(
        self, messages: list[BaseMessage], output_format: type[T], **kwargs: object
    ) -> ChatInvokeCompletion[T]: ...

    async def ainvoke(
        self, messages: list[BaseMessage], output_format: type[T] | None = None, **kwargs: object
    ) -> ChatInvokeCompletion[T] | ChatInvokeCompletion[str]:
        result = await first_answer(
            lambda: self._inner.ainvoke(messages, output_format, **kwargs),
            hedge_after=self._hedge_after,
            deadline=BROWSER_MODEL_LLM_TIMEOUT_SECONDS,
            on_late=lambda late: self._record(late.usage),
        )
        self._record(result.usage)
        return result

    async def answer(self, system: str, user: str, output_format: type[T]) -> T:
        """Return the model's one structured answer to user under system; TextModelError when the provider fails it."""
        messages: list[BaseMessage] = [SystemMessage(content=system), UserMessage(content=user)]
        try:
            completion = await self.ainvoke(messages, output_format)
        except ModelError as exc:
            raise TextModelError(type(exc).__name__) from exc
        return completion.completion

    def _record(self, usage: ChatInvokeUsage | None) -> None:
        self._meter(
            ModelCall(
                model=self._inner.model,
                input_tokens=usage.prompt_tokens if usage else 0,
                output_tokens=usage.completion_tokens if usage else 0,
                cached_tokens=(usage.prompt_cached_tokens or 0) if usage else 0,
            )
        )


def _openai_wire_model(
    *,
    model: str,
    api_key: str,
    base_url: str,
    default_headers: Mapping[str, str] | None,
    max_completion_tokens: int,
    reasoning_effort: BrowserModelEffort,
) -> BaseChatModel:
    """Build the one kind of chat model the browser uses, sending reasoning_effort to model.

    Every argument is required: Browser-Use's own defaults for the cap and the
    effort are real values, and one silently standing in for ours is a bug.
    """
    return ChatOpenAI(
        model=model,
        api_key=api_key,
        base_url=base_url,
        default_headers=default_headers,
        max_completion_tokens=max_completion_tokens,
        reasoning_models=[model],
        reasoning_effort=reasoning_effort,
    )


def _lane_headers(base_url: str) -> dict[str, str]:
    """Return the forced dev lane's headers: its browser User-Agent, and a session of this model's own where the endpoint routes by one."""
    return {**DEV_LLM_BROWSER_HEADERS, **session_headers(base_url, uuid.uuid4().hex)}


def build_text_model(meter: MeterFn) -> MeteredChatModel:
    """Return Jev's text helper: the forced dev lane's endpoint, else BROWSER_USE_JEV_TEXT_MODEL over OpenRouter."""
    if custom_lane_forced():
        endpoint = custom_endpoint()
        model = _openai_wire_model(
            model=endpoint.model,
            api_key=endpoint.api_key,
            base_url=endpoint.base_url,
            default_headers=_lane_headers(endpoint.base_url),
            max_completion_tokens=_TEXT_MAX_COMPLETION_TOKENS,
            reasoning_effort=OPENAI_REASONING_EFFORT[_TEXT_REASONING],
        )
    else:
        if not settings.OPENROUTER_API_KEY:
            raise BrowserUnavailableError(JEV_TEXT_OPENROUTER_KEY_MISSING)
        model = _openai_wire_model(
            model=settings.BROWSER_USE_JEV_TEXT_MODEL,
            api_key=settings.OPENROUTER_API_KEY,
            base_url=_OPENROUTER_BASE_URL,
            default_headers=None,
            max_completion_tokens=_TEXT_MAX_COMPLETION_TOKENS,
            reasoning_effort=OPENROUTER_REASONING_EFFORT[_TEXT_REASONING],
        )
    return MeteredChatModel(model, meter, JEV_TEXT_HEDGE_SECONDS)
