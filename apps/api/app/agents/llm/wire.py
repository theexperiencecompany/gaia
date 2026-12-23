"""Which wire a runnable's client speaks, and the sticky-routing session bound in that wire's own form."""

import hashlib
from urllib.parse import urlparse

from langchain_core.language_models import LanguageModelInput
from langchain_core.runnables import Runnable, RunnableBinding, RunnableSequence
from langchain_openai import ChatOpenAI
from langchain_openrouter import ChatOpenRouter

from app.agents.llm.dev_lane import session_headers
from app.constants.llm import OPENAI_PROMPT_CACHE_KEY_MAX_CHARS

#: A model as callers hold it: plain, tool-bound or structured, so only its input is known.
ModelRunnable = Runnable[LanguageModelInput, object]

#: How many wrapper hops to follow looking for the underlying client. Two is
#: what production builds (sequence -> binding -> model); the margin absorbs a
#: future wrapper without ever letting the walk run away.
_WIRE_WALK_MAX_HOPS = 6


def wire_client(runnable: ModelRunnable) -> object:
    """Return the chat model runnable ultimately calls, or None when the walk finds none.

    A tool-bound or structured runnable arrives wrapped, so the two wrappers
    LangChain builds are walked rather than type-checked: bind_tools/bind yield
    a RunnableBinding, with_structured_output a RunnableSequence. Bounded,
    since walking arbitrary attributes could hang on an object that generates them.
    """
    node: object = runnable
    for _ in range(_WIRE_WALK_MAX_HOPS):
        if isinstance(node, RunnableBinding):
            node = node.bound
        elif isinstance(node, RunnableSequence):
            node = node.first
        else:
            return node
    return None


def _is_default_or_host(base: object, host: str) -> bool:
    """Whether a client's base URL is unset (the SDK default) or points at exactly host."""
    return base is None or urlparse(str(base)).hostname == host


def is_openrouter_wire(runnable: ModelRunnable) -> bool:
    """Whether runnable calls OpenRouter's own service, the only one that understands session_id."""
    client = wire_client(runnable)
    if not isinstance(client, ChatOpenRouter):
        return False
    # A ChatOpenRouter aimed at another OpenAI-compatible endpoint (the sim stub) rejects it.
    base = client.openrouter_api_base
    return _is_default_or_host(base, "openrouter.ai")


def is_openai_wire(runnable: ModelRunnable) -> bool:
    """Whether runnable calls OpenAI's own API, the only one that understands prompt_cache_key."""
    client = wire_client(runnable)
    if not isinstance(client, ChatOpenAI):
        return False
    base = client.openai_api_base
    return _is_default_or_host(base, "api.openai.com")


def _fit_openai_cache_key(key: str) -> str:
    """Return key, or its sha256 hex digest (64 characters) when OpenAI's limit would reject it.

    A digest of the same key is the same digest, so the chain still lands on one cache.
    """
    if len(key) <= OPENAI_PROMPT_CACHE_KEY_MAX_CHARS:
        return key
    return hashlib.sha256(key.encode()).hexdigest()


def bind_sticky_session(runnable: ModelRunnable, key: str | None) -> ModelRunnable:
    """Bind key as the sticky-routing session in the one form runnable's endpoint speaks; unchanged when it speaks none.

    Bound, not passed in config: a config value is dropped before the wire, a bind
    survives bind_tools. Each form goes only to the client that understands it:
    any other endpoint rejects the unknown field and fails the call.
    """
    if not key:
        return runnable
    if is_openrouter_wire(runnable):
        return runnable.bind(session_id=key)
    if is_openai_wire(runnable):
        return runnable.bind(prompt_cache_key=_fit_openai_cache_key(key))
    client = wire_client(runnable)
    if isinstance(client, ChatOpenAI) and (headers := session_headers(client.openai_api_base, key)):
        return runnable.bind(extra_headers=headers)
    return runnable
