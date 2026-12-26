"""Curated provider/infra exception sets for the LLM retry + fallback policy.

Kept out of client.py so the policy lives in one named place instead of as
module-level globals next to the invocation logic.
"""

from typing import override

from google.genai.errors import APIError as GeminiAPIError, ServerError as GeminiServerError
import httpx
from langchain_core.exceptions import OutputParserException
from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError
from openai import (
    APIConnectionError as OpenAIConnectionError,
    APIError as OpenAIError,
    InternalServerError as OpenAIServerError,
    RateLimitError as OpenAIRateLimitError,
)
from openrouter.errors import (
    BadGatewayResponseError,
    EdgeNetworkTimeoutResponseError,
    InternalServerResponseError,
    NoResponseError,
    OpenRouterError,
    ProviderOverloadedResponseError,
    RequestTimeoutResponseError,
    ServiceUnavailableResponseError,
    TooManyRequestsResponseError,
)

from app.constants.llm import OPENAI_QUOTA_ERROR_TYPE


class MalformedStructuredOutputError(OutputParserException):
    """A structured reply that is not the whole, schema-valid answer.

    Raised instead of repairing it: a lenient parse of a broken reply returns a
    shortened value that looks like a real answer. Retryable, since another
    sample of the same request is usually well formed.
    """

    def __init__(self, reason: str, *, llm_output: str | None = None) -> None:
        super().__init__(reason, llm_output=llm_output)
        #: Why the reply is malformed, without LangChain's troubleshooting link: what a retry is told.
        self.reason = reason


class LLMStallError(Exception):
    """A model call that sent nothing within its deadline: no first or next chunk, or unstreamed, no reply.

    Not a TimeoutError, so a call with a fallback can skip the same-provider retries:
    a provider that stalled once usually stalls again, and each retry costs a deadline.
    """


class LLMNotConfiguredError(RuntimeError):
    """No provider key is configured for the requested model.

    Typed so degrade-gracefully callers can catch exactly this instead of
    every RuntimeError.
    """


# OpenRouter SDK transient response/network failures — worth retrying. The
# non-transient ones (402, 401/403, 404, 400/422) fall straight through to
# the fallback instead of burning retries.
_OPENROUTER_TRANSIENT_ERRORS: tuple[type[BaseException], ...] = (
    TooManyRequestsResponseError,
    InternalServerResponseError,
    BadGatewayResponseError,
    ServiceUnavailableResponseError,
    RequestTimeoutResponseError,
    EdgeNetworkTimeoutResponseError,
    ProviderOverloadedResponseError,
    NoResponseError,
)

# The OpenRouter SDK never wraps httpx errors; the OpenAI SDK skips one raised mid-stream.
# Transient only: UnsupportedProtocol, LocalProtocolError and ProxyError are a
# misconfigured request, so they stay fail-loud.
_HTTPX_TRANSIENT_ERRORS: tuple[type[BaseException], ...] = (
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
)


class _TransientRateLimitMeta(type):
    @override
    def __instancecheck__(cls, instance: object) -> bool:
        return (
            isinstance(instance, OpenAIRateLimitError) and instance.type != OPENAI_QUOTA_ERROR_TYPE
        )


class OpenAITransientRateLimitError(OpenAIRateLimitError, metaclass=_TransientRateLimitMeta):
    """Match an OpenAI-wire 429 except a spent quota, which no retry can recover.

    The SDK raises RateLimitError for both; with_retry takes only exception types,
    so the split lives in isinstance. Never raised, only matched.
    """


# Transient provider/infra errors — safe to retry; the app rate limiter's
# LangChainRateLimitError must NOT be. Gemini wraps every 4xx (including 429s) into
# ChatGoogleGenerativeAIError, hiding the status class, so Gemini 429s fall through to fallback.
LLM_RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (
    # Gemini (google-genai SDK)
    GeminiServerError,
    # OpenRouter SDK
    *_OPENROUTER_TRANSIENT_ERRORS,
    # OpenAI SDK (the comms lane and the custom dev lane); its connection error is no ConnectionError
    OpenAITransientRateLimitError,
    OpenAIServerError,
    OpenAIConnectionError,
    *_HTTPX_TRANSIENT_ERRORS,
    # stdlib
    ConnectionError,
    TimeoutError,
    LLMStallError,
    # A broken structured reply: re-asking samples a new one.
    MalformedStructuredOutputError,
)

# Fallback triggers once retries are exhausted, or immediately for non-transient errors
# (402 out-of-credits, 401 auth). Curated, NOT a bare Exception: a programming bug must fail
# loud, not silently downgrade the model. NoResponseError is not an OpenRouterError.
LLM_FALLBACK_EXCEPTIONS: tuple[type[BaseException], ...] = (
    OpenRouterError,  # every OpenRouter response error, incl. 402 insufficient credits
    NoResponseError,
    OpenAIError,  # every OpenAI SDK failure, incl. auth, quota and connection
    ChatGoogleGenerativeAIError,
    GeminiAPIError,
    *_HTTPX_TRANSIENT_ERRORS,
    ConnectionError,
    TimeoutError,
    LLMStallError,
    # A reply that is not the tool call the parser needs. Another sample may obey,
    # and the fallback lane's native JSON-schema mode cannot answer in prose at
    # all, so this is the one error where switching lanes fixes the class.
    MalformedStructuredOutputError,
)

# chatbot.py one-shot helper: operational failures are logged and re-raised for the
# caller to handle (e.g. degrade its own output to a placeholder); programming bugs
# (TypeError, KeyError, bare RuntimeError, ...) and CancelledError stay fail-loud.
CHATBOT_OPERATIONAL_EXCEPTIONS: tuple[type[BaseException], ...] = (
    LLMNotConfiguredError,
    *LLM_FALLBACK_EXCEPTIONS,
)
