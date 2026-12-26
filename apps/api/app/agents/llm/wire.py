"""Which wire a runnable's client speaks, and what a call binds for that wire's prompt cache."""

from collections.abc import Mapping
import hashlib
from urllib.parse import urlparse

from langchain_core.language_models import LanguageModelInput
from langchain_core.runnables import Runnable, RunnableBinding, RunnableSequence
from langchain_openai import ChatOpenAI
from langchain_openrouter import ChatOpenRouter

from app.agents.llm.dev_lane import routes_by_session, session_headers
from app.agents.llm.openai_direct import ChatOpenAIDirect, is_openai_host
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


def is_openrouter_wire(runnable: ModelRunnable) -> bool:
    """Whether runnable calls OpenRouter's own service, the only one that understands session_id."""
    client = wire_client(runnable)
    if not isinstance(client, ChatOpenRouter):
        return False
    # A ChatOpenRouter aimed at another OpenAI-compatible endpoint (the sim stub) rejects it.
    base = client.openrouter_api_base
    return base is None or urlparse(str(base)).hostname == "openrouter.ai"


def is_openai_wire(runnable: ModelRunnable) -> bool:
    """Whether runnable calls OpenAI's own API, the only one that understands prompt_cache_key."""
    client = wire_client(runnable)
    return isinstance(client, ChatOpenAI) and is_openai_host(client.openai_api_base)


def _marks_shared_prefix(runnable: ModelRunnable) -> bool:
    client = wire_client(runnable)
    return isinstance(client, ChatOpenAIDirect) and client.marks_shared_prefix


def bind_tool_placements(runnable: ModelRunnable, placements: Mapping[str, str]) -> ModelRunnable:
    """Bind where each tool loaded mid-run was loaded, on the one client that can send it there.

    Every other endpoint reads such a tool from the tools list, where bind_tools already put it.
    """
    if placements and _marks_shared_prefix(runnable):
        return runnable.bind(tool_placements=dict(placements))
    return runnable


def _fit_openai_cache_key(key: str) -> str:
    """Return key, or its sha256 hex digest (64 characters) when OpenAI's limit would reject it.

    A digest of the same key is the same digest, so the chain still lands on one cache.
    """
    if len(key) <= OPENAI_PROMPT_CACHE_KEY_MAX_CHARS:
        return key
    return hashlib.sha256(key.encode()).hexdigest()


def _opencode_session_key(key: str) -> str:
    """Share OpenCode Go prompt caches per agent class (e.g. gaia-shared-comms_agent)."""
    if "-" in key:
        agent_name = key.rsplit("-", 1)[1]
        if agent_name.endswith("_agent"):
            return f"gaia-shared-{agent_name}"
    return key


def bind_sticky_session(runnable: ModelRunnable, key: str | None) -> ModelRunnable:
    """Bind key as the sticky-routing session in the one form runnable's endpoint speaks; unchanged when it speaks none.

    Bound, not passed in config, which is dropped before the wire; any other endpoint rejects
    the unknown field. A client that marks its shared prefix takes none: OpenAI keeps a cache
    per key, so a key per conversation would hide the prefix the others wrote.
    """
    if not key or _marks_shared_prefix(runnable):
        return runnable
    if is_openrouter_wire(runnable):
        return runnable.bind(session_id=key)
    if is_openai_wire(runnable):
        return runnable.bind(prompt_cache_key=_fit_openai_cache_key(key))
    client = wire_client(runnable)
    if isinstance(client, ChatOpenAI) and routes_by_session(client.openai_api_base):
        headers = session_headers(client.openai_api_base, _opencode_session_key(key))
        return runnable.bind(extra_headers=headers)
    return runnable
