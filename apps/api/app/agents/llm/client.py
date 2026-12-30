import asyncio
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache, partial
import time
from typing import Any, Literal, TypedDict, TypeVar, cast, override

from langchain_core.callbacks import (
    AsyncCallbackHandler,
    BaseCallbackHandler,
    BaseCallbackManager,
)
from langchain_core.language_models import LanguageModelInput, LanguageModelLike
from langchain_core.language_models.chat_models import (
    BaseChatModel,
)
from langchain_core.messages import AIMessage, BaseMessage, InvalidToolCall, ToolCall
from langchain_core.outputs import LLMResult
from langchain_core.runnables import (
    Runnable,
    RunnableBinding,
    RunnableConfig,
    RunnableLambda,
)
from langchain_core.runnables.utils import ConfigurableField
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_openai import ChatOpenAI as OpenAIWireModel
from openrouter.utils import BackoffStrategy, RetryConfig
from pydantic import BaseModel, ConfigDict, JsonValue, SecretStr, ValidationError

from app.agents.llm.dev_lane import (
    build_custom_chat_model,
    custom_endpoint,
    custom_lane_forced,
)
from app.agents.llm.exceptions import (
    LLM_FALLBACK_EXCEPTIONS,
    LLM_RETRYABLE_EXCEPTIONS,
    LLMNotConfiguredError,
    LLMStallError,
    MalformedStructuredOutputError,
)
from app.agents.llm.failure_fields import failed_call_fields
from app.agents.llm.metrics import (
    UNKNOWN_PROVIDER,
    LLMFallbackOutcome,
    fallback_leg,
    observe_llm_call_failed,
    observe_llm_call_ok,
    observe_llm_call_timed_out,
    observe_llm_fallback,
)
from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.agents.llm.openai_sdk import build_openai_http_client
from app.agents.llm.recorded import ChatGoogleGenerativeAI, ChatOpenAI, ChatOpenRouter
from app.agents.llm.schema_caps import without_size_caps
from app.agents.llm.transcript import provider_input
from app.agents.llm.types import LLMFallback, LLMProvider, ProviderLLM
from app.agents.llm.wire import ModelRunnable, bind_sticky_session, is_openai_wire, wire_client
from app.agents.llm.workers_ai import ChatWorkersAI
from app.config.settings import settings
from app.constants.llm import (
    AGENT_REASONING,
    AUX_SESSION_SUFFIX,
    CLOUDFLARE_MAX_OUTPUT_TOKENS,
    CLOUDFLARE_REASONING_EFFORT,
    COMMS_REASONING_EFFORT,
    DEFAULT_LLM_TEMPERATURE,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL_NAME,
    DEV_LLM_MAX_OUTPUT_TOKENS,
    FALLBACK_MODEL_METADATA_KEY,
    FELL_BACK_METADATA_KEY,
    HELPER_MAX_OUTPUT_TOKENS,
    HIL_JUDGE_FALLBACK_MODEL_NAMES,
    LLM_AGENT_STEP_METADATA_KEY,
    LLM_CHUNK_IDLE_DEADLINE_SECONDS,
    LLM_FIRST_CHUNK_DEADLINE_SECONDS,
    LLM_INVOKE_TIMEOUT_SECONDS,
    LLM_LABEL_METADATA_KEY,
    LLM_REPLY_DEADLINE_SECONDS,
    LLM_RETRY_MAX_ATTEMPTS,
    MODEL_FIELD_ID,
    MODEL_KWARGS_FIELD_ID,
    OLLAMA_PLACEHOLDER_API_KEY,
    OPENAI_MAX_OUTPUT_TOKENS,
    OPENAI_REASONING_EFFORT,
    OPENROUTER_APP_CATEGORIES,
    OPENROUTER_APP_TITLE,
    OPENROUTER_DEV_APP_TITLE,
    OPENROUTER_DEV_APP_URL,
    OPENROUTER_MAX_OUTPUT_TOKENS,
    OPENROUTER_PROVIDER_ROUTING,
    OPENROUTER_REASONING_EFFORT,
    REASONING_FIELD_ID,
    SIM_STUB_API_KEY,
    SIM_STUB_BASE_URL,
    SIM_STUB_MODEL_NAME,
    UNKNOWN_MODEL_NAME,
    LLMProviderKey,
    LLMProviderName,
    ModelUse,
    ReasoningLevel,
)
from app.constants.log_tags import LogTag
from app.constants.providers import (
    HOSTED_ONE_SHOT_PROVIDERS,
    LLM_MODEL_PROFILES,
    LLM_PROVIDER_PRIORITY,
    OVERRIDE_PROVIDERS,
    PINNED_FALLBACKS,
    CredentialProviderName,
)
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider, providers
from app.models.agent_config import AgentConfigurable
from app.models.agent_models import agent_configurable
from app.services.llm_attribution import with_enclosing_run
from app.services.llm_metering import RATE_LIMIT_ERRORS
from app.services.providers.provider_credentials_service import (
    ProviderConfig,
    cloudflare_api_url,
    is_usable,
    on_local_invalidation,
    resolve,
    resolved_config,
    resolved_configs,
)
from app.services.providers.provider_registry import PROVIDER_SPECS
from app.utils.configured import configured
from shared.py.wide_events import log

_StructuredT = TypeVar("_StructuredT", bound=BaseModel)
_ResultT = TypeVar("_ResultT")
# The custom lane runs ChatOpenAI, every other lane ChatOpenRouter; both are
# BaseChatModel. Identity-preserving so each caller keeps its concrete type.
_LLMT = TypeVar("_LLMT", bound=BaseChatModel)


# NOSONAR justification: intentional pass-through -- normalizes retries in place and returns the same client for chaining
def without_sdk_retry(llm: _LLMT) -> _LLMT:  # NOSONAR python:S3516
    """Disable the SDK's own retry loop so with_llm_retry is the only one.

    The SDK loop nests under ours and turned 3 attempts into 40 requests.
    max_retries=0 does NOT disable it (the SDK then applies a one-hour
    default); only clearing retry_config does.
    """
    sdk_client = getattr(llm, "client", None)
    sdk_config = getattr(sdk_client, "sdk_configuration", None)
    if sdk_config is None:
        # Not an OpenRouter-SDK client (e.g. ChatOpenAI on the custom lane):
        # nothing SDK-side to disable, retries are already ours alone.
        return llm
    # Equivalent to a None retry_config, which the SDK also runs without retrying.
    sdk_config.retry_config = RetryConfig(
        # Any strategy but "backoff" skips the retry path, so the (required)
        # backoff values below are never read.
        strategy="none",
        backoff=BackoffStrategy(
            initial_interval=0, max_interval=0, exponent=1.0, max_elapsed_time=0
        ),
        retry_connection_errors=False,
    )  # pragma: no mutate
    return llm


class _ConstructorKwargs(BaseModel):
    """The one constructor argument of a serialized chat model the stall watch reads."""

    model_config = ConfigDict(extra="ignore")

    streaming: bool | None = None


class _SerializedChatModel(BaseModel):
    """A chat model as LangChain serializes it into on_chat_model_start."""

    model_config = ConfigDict(extra="ignore")

    kwargs: _ConstructorKwargs = _ConstructorKwargs()


class _StallWatch(AsyncCallbackHandler):
    """Hold a model run to its first-chunk deadline, then each chunk to the idle one; unstreamed, to one for the whole reply."""

    def __init__(self, scope: asyncio.Timeout) -> None:
        self._scope = scope

    def _deadline_in(self, seconds: float | None) -> None:
        when = None if seconds is None else asyncio.get_running_loop().time() + seconds
        self._scope.reschedule(when)

    @override
    async def on_chat_model_start(
        self,
        serialized: dict[str, object],
        messages: list[list[BaseMessage]],
        **_kwargs: object,
    ) -> None:
        """Start the first-chunk deadline, or the whole reply's when the run does not stream."""
        streams = _SerializedChatModel.model_validate(serialized).kwargs.streaming is True
        self._deadline_in(
            LLM_FIRST_CHUNK_DEADLINE_SECONDS if streams else LLM_REPLY_DEADLINE_SECONDS
        )

    @override
    async def on_llm_new_token(
        self,
        token: str | Sequence[str | Mapping[str, object]],
        **_kwargs: object,
    ) -> None:
        """Push the deadline out by the idle allowance on every chunk."""
        self._deadline_in(LLM_CHUNK_IDLE_DEADLINE_SECONDS)

    @override
    async def on_llm_end(self, response: LLMResult, **_kwargs: object) -> None:
        """Lift the deadline once the run has answered."""
        self._deadline_in(None)


class _StallGuarded(Runnable[LanguageModelInput, object]):
    """One model attempt that raises LLMStallError when it stays silent past a deadline.

    A plain Runnable, not a binding: it opens no run of its own, so traces and
    stream events see the model exactly as before.
    """

    def __init__(self, bound: ModelRunnable) -> None:
        self.bound = bound

    @override
    def invoke(
        self,
        input: LanguageModelInput,
        config: RunnableConfig | None = None,
        **kwargs: object,
    ) -> object:
        """Run the attempt unguarded: a sync call cannot be cancelled mid-read."""
        return self.bound.invoke(input, config=config, **kwargs)

    @override
    async def ainvoke(
        self,
        input: LanguageModelInput,
        config: RunnableConfig | None = None,
        **kwargs: object,
    ) -> object:
        """Run the attempt with the stall deadlines; a cancelled stalled stream also closes its connection."""
        scope = asyncio.timeout(None)
        try:
            async with scope:
                return await self.bound.ainvoke(
                    input, config=_with_callback(config, _StallWatch(scope)), **kwargs
                )
        except TimeoutError as error:
            if not scope.expired():
                raise
            raise LLMStallError from error


def with_llm_retry(
    runnable: ModelRunnable,
    *,
    max_attempts: int = LLM_RETRY_MAX_ATTEMPTS,
    retry_rate_limits: bool = True,
    retry_stalls: bool = True,
) -> ModelRunnable:
    """Wrap runnable with the single, canonical LLM retry policy and the stall deadlines.

    Applied AFTER bind_tools so the RunnableRetry wrapper never has to expose
    bind_tools. max_attempts=1 disables retry for callers on a hard latency
    budget; retry_rate_limits=False sends a rate limit straight to the fallback,
    retry_stalls=False a stalled call.
    """
    retryable = tuple(
        error
        for error in LLM_RETRYABLE_EXCEPTIONS
        if (retry_rate_limits or not issubclass(error, RATE_LIMIT_ERRORS))
        and (retry_stalls or not issubclass(error, LLMStallError))
    )
    return _StallGuarded(runnable).with_retry(
        retry_if_exception_type=retryable,
        stop_after_attempt=max_attempts,
        wait_exponential_jitter=True,
    )


NO_PROVIDER_CONFIGURED_MESSAGE = (
    "No AI provider configured. Open Settings → AI Providers or run the setup wizard."
)


def provider_configured(provider_name: LLMProviderName) -> bool:
    """Report whether provider_name can serve a request under the active runtime config."""
    if settings.GAIA_SIM_MODE and provider_name not in OVERRIDE_PROVIDERS:
        # Every loader returns _sim_llm, so every lane is usable; the override
        # reroutes every role, so it stays the operator's choice even here.
        return True
    credential = CredentialProviderName(provider_name)
    return is_usable(credential, resolved_config(credential))


async def refresh_provider_configs() -> None:
    """Resolve every credential-backed provider, so sync readers see the store without awaiting.

    Each resolve mirrors into the credential service's snapshot; until the first
    refresh lands, sync readers read the env fallback.
    """
    await asyncio.gather(*(resolve(name) for name in CredentialProviderName))


_refresh_tasks: set[asyncio.Task[None]] = set()


def _on_refresh_done(task: asyncio.Task[None]) -> None:
    """Drop the finished refresh task; log loud if it failed."""
    _refresh_tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log.error(
            "Runtime provider-config refresh failed",
            error=str(exc),
            error_type=type(exc).__name__,
        )


def _schedule_runtime_config_refresh() -> None:
    """Best-effort snapshot refresh when an event loop is already running.

    Fire-and-forget by design: registration and cache invalidation are sync
    seams inside async contexts (lifespan, request handlers), where blocking on
    the resolver is impossible. Outside a loop (eval scripts, unit tests) it is
    a no-op — those run on env fallback, which is their contract.
    """
    _payment_required_until.clear()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(refresh_provider_configs())
    _refresh_tasks.add(task)
    task.add_done_callback(_on_refresh_done)


def _require_provider_config(provider: LLMProviderName) -> ProviderConfig:
    """Return the provider's config for building a client; raise the actionable self-host error when it cannot serve one."""
    credential = CredentialProviderName(provider)
    config: ProviderConfig | None = resolved_config(credential)
    if config is None or not is_usable(credential, config):
        raise LLMNotConfiguredError(NO_PROVIDER_CONFIGURED_MESSAGE)
    return config


def chat_model(provider: LLMProviderName) -> str | None:
    """Return the model a provider's chat lane runs: the operator's configured one, else the catalog's.

    None only when neither exists (a custom endpoint saved without a model).
    Production reads env alone, which never names a model, so it runs the catalog's.
    """
    config: ProviderConfig | None = resolved_config(CredentialProviderName(provider))
    configured = config.model if config else None
    return configured or LLM_MODEL_PROFILES[provider].chat


def _named(model: str | None) -> str:
    """Return the model a catalogue provider runs; only a custom endpoint may be saved without one."""
    if model is None:
        raise RuntimeError("this provider has no chat model")
    return model


def comms_model(provider: LLMProviderName) -> str | None:
    """Return the model comms runs on provider: the operator's configured one, else the catalog's comms pick."""
    config: ProviderConfig | None = resolved_config(CredentialProviderName(provider))
    configured = config.model if config else None
    return configured or LLM_MODEL_PROFILES[provider].comms or chat_model(provider)


@cache
def _sim_llm(temperature: float = DEFAULT_LLM_TEMPERATURE) -> ChatOpenRouter:
    """Build the one model used for EVERYTHING under GAIA_SIM_MODE.

    An OpenAI-wire client pointed at the local scripted stub (tools/llm-stub).
    Exposes no configurable fields — pinned provider/model config is silently
    ignored, since every request lands on the stub regardless.
    """
    llm = without_sdk_retry(
        ChatOpenRouter(
            model=SIM_STUB_MODEL_NAME,
            temperature=temperature,
            streaming=True,
            stream_usage=True,
            api_key=SecretStr(settings.OPENROUTER_API_KEY or SIM_STUB_API_KEY),
            base_url=settings.OPENROUTER_BASE_URL or SIM_STUB_BASE_URL,
        )
    )
    # Same reason as _build_default_llm: fractional-window middleware needs a
    # context-window profile at graph-build time.
    llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
    return llm


# Gemini's own attribute is ``model``; OpenRouter's is ``model_name`` (see
# _openrouter_wire_configurables). One id, one meaning across both lanes.
_MODEL_FIELD = ConfigurableField(id=MODEL_FIELD_ID, name="Model", description="Which model to use")
_REASONING_FIELD = ConfigurableField(
    id=REASONING_FIELD_ID,
    name="Reasoning",
    description="Reasoning effort (per-agent thinking budget)",
)


def _openrouter_wire_configurables(llm: ChatOpenRouter) -> LanguageModelLike:
    """Attach the per-request configurable fields shared by every OpenRouter-wire client.

    Covers the real OpenRouter and the env-defined custom endpoint. The field
    ids form one namespace across provider alternatives (prefix_keys=False), so
    every compatible client must expose identical ids.
    """
    return llm.configurable_fields(
        model_name=_MODEL_FIELD,
        reasoning=_REASONING_FIELD,
        model_kwargs=ConfigurableField(
            id=MODEL_KWARGS_FIELD_ID,
            name="Model kwargs",
            description="Extra request params (e.g. provider routing pin)",
        ),
    )


@lazy_provider(
    name=LLMProviderKey.GEMINI,
    required_keys=[],
    validate_values_func=partial(provider_configured, LLMProviderName.GEMINI),
    strategy=MissingKeyStrategy.WARN,
    warning_message="Google API key not configured. Models provided by Google Gemini will not work.",
)
def init_gemini_llm() -> LanguageModelLike:
    """Initialize Gemini LLM with default model."""
    if settings.GAIA_SIM_MODE:
        return _sim_llm()
    config: ProviderConfig = _require_provider_config(LLMProviderName.GEMINI)
    llm = ChatGoogleGenerativeAI(
        model=_named(config.model or LLM_MODEL_PROFILES[LLMProviderName.GEMINI].chat),
        temperature=DEFAULT_LLM_TEMPERATURE,
        streaming=True,
        google_api_key=config.api_key,
    )
    # Every chat LLM must carry the context-window profile — fractional-token
    # middleware (summarization/compaction triggers) raises without it. Same
    # contract as _build_default_llm/_sim_llm/init_custom_llm.
    llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
    return llm.configurable_fields(model=_MODEL_FIELD)


class _BaseUrlKwargs(TypedDict, total=False):
    """ChatOpenRouter's base_url, passed only when the resolved config carries one."""

    base_url: str


class _AppAttribution(TypedDict):
    """Keyword shape of ChatOpenRouter's attribution params, checked against the client's signature."""

    app_url: str
    app_title: str
    app_categories: list[str]


def _app_attribution() -> _AppAttribution:
    """OpenRouter app-attribution params, for EVERY real OpenRouter client.

    Only GAIA Cloud is attributed to GAIA's app; elsewhere a synthetic referer
    stands in, since a localhost FRONTEND_URL lands in "unknown app". Shared by
    the graph and aux lanes, which once reported as "unknown" without it.
    """
    if settings.deployment.hosted_models:
        return {
            "app_url": settings.FRONTEND_URL,
            "app_title": OPENROUTER_APP_TITLE,
            "app_categories": OPENROUTER_APP_CATEGORIES,
        }
    return {
        "app_url": OPENROUTER_DEV_APP_URL,
        "app_title": OPENROUTER_DEV_APP_TITLE,
        "app_categories": OPENROUTER_APP_CATEGORIES,
    }


@lazy_provider(
    name=LLMProviderKey.OPENROUTER,
    required_keys=[],
    validate_values_func=partial(provider_configured, LLMProviderName.OPENROUTER),
    strategy=MissingKeyStrategy.WARN,
    warning_message="OpenRouter API key not configured. Models provided via OpenRouter (Grok, etc.) will not work.",
)
def init_openrouter_llm() -> LanguageModelLike:
    """Initialize the OpenRouter LLM (MiniMax M3, Grok, etc.).

    Uses ChatOpenRouter, not ChatOpenAI, because it parses OpenRouter's
    reasoning/reasoning_details fields into standard reasoning content blocks —
    ChatOpenAI silently drops them. Reasoning effort and provider routing
    (model_kwargs) are both per-request configurable.
    """
    if settings.GAIA_SIM_MODE:
        return _sim_llm()
    config: ProviderConfig = _require_provider_config(LLMProviderName.OPENROUTER)
    # No base_url kwarg unless the resolved config carries one: passing None
    # would override the field's OPENROUTER_API_BASE env default_factory.
    # Redirecting to the stub is sim mode's job (_sim_llm).
    base_url = config.base_url
    base_url_kwargs: _BaseUrlKwargs = {"base_url": base_url} if base_url else {}
    llm = without_sdk_retry(
        ChatOpenRouter(
            model=_named(config.model or LLM_MODEL_PROFILES[LLMProviderName.OPENROUTER].chat),
            temperature=DEFAULT_LLM_TEMPERATURE,
            streaming=True,
            stream_usage=True,
            # Output cap; must stay well under the model's shared input+output context
            # window (see OPENROUTER_MAX_OUTPUT_TOKENS) or OpenRouter rejects the request.
            max_tokens=OPENROUTER_MAX_OUTPUT_TOKENS,
            api_key=SecretStr(configured(config.api_key, "OPENROUTER_API_KEY")),
            **base_url_kwargs,
            # App attribution → OpenRouter rankings/analytics. ChatOpenRouter exposes
            # these as dedicated params (NOT `default_headers`, which it forwards to
            # send_async and crashes on). https://openrouter.ai/docs/app-attribution
            **_app_attribution(),
            # Unpacked: ChatOpenRouter declares reasoning as a plain dict.
            reasoning={**AGENT_REASONING},
        )
    )
    # Every chat LLM must carry the context-window profile — fractional-token
    # middleware (summarization/compaction triggers) raises without it. Same
    # contract as _build_default_llm/_sim_llm/init_gemini_llm/init_custom_llm.
    llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
    return _openrouter_wire_configurables(llm)


@lazy_provider(
    name=LLMProviderKey.OLLAMA,
    required_keys=[],
    validate_values_func=partial(provider_configured, LLMProviderName.OLLAMA),
    strategy=MissingKeyStrategy.WARN,
    warning_message="Ollama endpoint not configured. Models provided by Ollama will not work.",
)
def init_ollama_llm() -> LanguageModelLike:
    """Initialize the local keyless Ollama LLM over its OpenAI-wire API at base_url/v1.

    The key is a constant placeholder the OpenAI client requires but Ollama ignores.
    Available only with a configured endpoint: a store credential or OLLAMA_BASE_URL.
    """
    if settings.GAIA_SIM_MODE:
        return _sim_llm()
    config: ProviderConfig = _require_provider_config(LLMProviderName.OLLAMA)
    llm = ChatOpenAI(
        model=_named(config.model or LLM_MODEL_PROFILES[LLMProviderName.OLLAMA].chat),
        temperature=DEFAULT_LLM_TEMPERATURE,
        streaming=True,
        base_url=_ollama_openai_url(config),
        api_key=SecretStr(OLLAMA_PLACEHOLDER_API_KEY),
        max_retries=0,
    )
    # Same reason as _build_default_llm: fractional-window middleware needs a
    # context-window profile at graph-build time.
    llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
    return llm


@lazy_provider(
    name=LLMProviderKey.CUSTOM,
    required_keys=[],
    validate_values_func=partial(provider_configured, LLMProviderName.CUSTOM),
    strategy=MissingKeyStrategy.WARN,
    warning_message="DEV_LLM_BASE_URL / DEV_LLM_API_KEY / DEV_LLM_MODEL not configured. The custom dev LLM endpoint will not work.",
)
def init_custom_llm() -> LanguageModelLike:
    """Build the custom OpenAI-compatible provider, constructed by dev_lane.build_custom_chat_model.

    A store-saved key makes this lane usable outside development with no restart.
    With no store entry the resolver env fallback still yields the DEV_LLM_*
    endpoint, which is how the discounted dev lanes keep working.
    """
    if settings.GAIA_SIM_MODE:
        return _sim_llm()
    # model_name is the field id both ChatOpenAI and ChatOpenRouter expose, so the
    # per-request lane can retarget the model on this client.
    return build_custom_chat_model(
        temperature=DEFAULT_LLM_TEMPERATURE,
        max_tokens=DEV_LLM_MAX_OUTPUT_TOKENS,
        endpoint=custom_endpoint(),
    ).configurable_fields(model_name=_MODEL_FIELD)


def _ollama_openai_url(config: ProviderConfig) -> str:
    """Return Ollama's OpenAI-wire API root for a config whose base_url is already required."""
    return f"{str(config.base_url).rstrip('/')}/v1"


@lazy_provider(
    name=LLMProviderKey.OPENAI,
    required_keys=[],
    validate_values_func=partial(provider_configured, LLMProviderName.OPENAI),
    strategy=MissingKeyStrategy.WARN,
    warning_message="OpenAI API key not configured. Every lane takes the next configured provider.",
)
def init_openai_llm() -> LanguageModelLike:
    """Initialize the direct OpenAI client, comms and agent lanes alike on the Responses API.

    The client fixes reasoning_effort for comms; a lane's reasoning key replaces it.
    """
    if settings.GAIA_SIM_MODE:
        return _sim_llm()
    config: ProviderConfig = _require_provider_config(LLMProviderName.OPENAI)
    llm = without_sdk_retry(
        ChatOpenAIDirect(
            model=_named(chat_model(LLMProviderName.OPENAI)),
            reasoning_effort=COMMS_REASONING_EFFORT,
            temperature=DEFAULT_LLM_TEMPERATURE,
            streaming=True,
            stream_usage=True,
            max_completion_tokens=OPENAI_MAX_OUTPUT_TOKENS,
            max_retries=0,
            api_key=SecretStr(str(config.api_key)),
            http_async_client=build_openai_http_client(),
        )
    )
    llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
    return llm.configurable_fields(model_name=_MODEL_FIELD, reasoning=_REASONING_FIELD)


@lazy_provider(
    name=LLMProviderKey.CLOUDFLARE,
    required_keys=[],
    validate_values_func=partial(provider_configured, LLMProviderName.CLOUDFLARE),
    strategy=MissingKeyStrategy.WARN,
    warning_message="Cloudflare Workers AI not configured. Every lane keeps its usual provider.",
)
def init_cloudflare_llm() -> LanguageModelLike:
    """Initialize the Workers AI client over its OpenAI-compatible chat completions API.

    The effort is fixed on the client (reasoning_effort), as on the OpenAI lane:
    the lane's reasoning key is OpenRouter-wire only.
    """
    if settings.GAIA_SIM_MODE:
        return _sim_llm()
    config: ProviderConfig = _require_provider_config(LLMProviderName.CLOUDFLARE)
    llm = without_sdk_retry(
        ChatWorkersAI(
            model=_named(chat_model(LLMProviderName.CLOUDFLARE)),
            reasoning_effort=CLOUDFLARE_REASONING_EFFORT,
            temperature=DEFAULT_LLM_TEMPERATURE,
            streaming=True,
            stream_usage=True,
            max_completion_tokens=CLOUDFLARE_MAX_OUTPUT_TOKENS,
            max_retries=0,
            api_key=SecretStr(str(config.api_key)),
            base_url=cloudflare_api_url(config),
        )
    )
    llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
    return llm.configurable_fields(model_name=_MODEL_FIELD)


def init_llm(
    preferred_provider: str | None = None,
    fallback_enabled: bool = True,
) -> LanguageModelLike:
    """Initialize an LLM with configurable fallback alternatives by provider priority.

    Without a preferred_provider, uses the default priority order. Raises
    ValueError on an unknown provider, RuntimeError if none are configured.
    """
    # preferred_provider is untrusted input (a request configurable), so it stays
    # a plain str on the signature and is narrowed to the enum once validated.
    if preferred_provider and preferred_provider not in LLM_MODEL_PROFILES:
        valid_providers = list(LLM_MODEL_PROFILES)
        raise ValueError(
            f"Invalid preferred_provider '{preferred_provider}'. "
            f"Valid providers are: {valid_providers}"
        )
    preferred = LLMProviderName(preferred_provider) if preferred_provider else None

    # Get available provider instances from global providers registry
    available_providers = _get_available_providers()

    if not available_providers:
        raise RuntimeError("No LLM providers are properly configured.")

    # Determine provider order based on preferred provider or default priority
    ordered_providers = _get_ordered_providers(available_providers, preferred, fallback_enabled)

    if not ordered_providers:
        raise RuntimeError(
            f"Preferred provider '{preferred_provider}' is not available "
            f"and fallback is {'disabled' if not fallback_enabled else 'failed'}."
        )

    # Set up primary provider and alternatives
    primary_provider = ordered_providers[0]
    alternative_providers = ordered_providers[1:] if fallback_enabled else []

    log.set(
        llm={
            "model": chat_model(primary_provider.name) or primary_provider.name,
            "provider": primary_provider.name,
            "is_free": False,
        }
    )
    return _create_configurable_llm(primary_provider, alternative_providers)


def _get_available_providers() -> dict[LLMProviderName, ProviderLLM]:
    """Return the usable provider instances from the global registry, mapped by name.

    Availability follows the resolved runtime config, never the registry's
    import-time required_keys. Missing registrations are skipped: providers.get
    raises KeyError on an unregistered name, which took every agent graph down.
    """
    available: dict[LLMProviderName, ProviderLLM] = {}
    for provider_name in LLM_PROVIDER_PRIORITY:
        instance_key = PROVIDER_SPECS[CredentialProviderName(provider_name)].registry_key
        if instance_key is None or not provider_configured(provider_name):
            continue
        try:
            instance = cast(ProviderLLM | None, providers.get(instance_key))
        except KeyError:
            continue
        if instance is not None:
            available[provider_name] = instance

    return available


def chat_routes() -> list[tuple[LLMProviderName, str]]:
    """Return every usable chat provider and its model, in the order lanes take them.

    A provider with no model (a custom endpoint saved without one) is skipped.
    """
    available = _get_available_providers()
    return [
        (name, model)
        for name in LLM_PROVIDER_PRIORITY
        if name in available and (model := chat_model(name))
    ]


def chat_route(exclude: LLMProviderName | None = None) -> tuple[LLMProviderName, str] | None:
    """Return the highest-priority usable chat provider other than exclude, and its model.

    The default lane takes it with no exclusion; a lane's fallback excludes the
    provider that just failed, and goes to its PINNED_FALLBACKS target first when
    that one is usable. None when nothing (else) is usable.
    """
    pinned = PINNED_FALLBACKS.get(exclude) if exclude else None
    if pinned is not None and provider_configured(pinned) and (model := chat_model(pinned)):
        return pinned, model
    return next((route for route in chat_routes() if route[0] != exclude), None)


def _get_ordered_providers(
    available_providers: dict[LLMProviderName, ProviderLLM],
    preferred_provider: LLMProviderName | None,
    fallback_enabled: bool,
) -> list[LLMProvider]:
    """Order providers by preference and availability, returning LLMProvider objects in priority order."""
    ordered: list[LLMProvider] = []
    remaining_providers = available_providers.copy()

    # If a preferred provider is specified and available, prioritize it
    if preferred_provider and preferred_provider in available_providers:
        ordered.append(
            LLMProvider(
                name=preferred_provider,
                instance=available_providers[preferred_provider],
            )
        )
        # Remove from remaining providers to avoid duplicates
        remaining_providers.pop(preferred_provider)

    # Add remaining providers based on priority order (if fallback enabled or no preferred provider)
    if fallback_enabled or not ordered:
        ordered.extend(
            LLMProvider(name=name, instance=remaining_providers[name])
            for name in LLM_PROVIDER_PRIORITY
            if name in remaining_providers
        )

    return ordered


def _create_configurable_llm(
    primary: LLMProvider, alternatives: list[LLMProvider]
) -> LanguageModelLike:
    """Create a configurable LLM instance with fallback alternatives."""
    if not alternatives:
        # Return primary instance directly if no alternatives
        return primary.instance

    # Keyword-expanded below, so the keys must be plain str, not enum members.
    alternatives_mapping = {str(alt.name): alt.instance for alt in alternatives}

    primary_instance = primary.instance

    return primary_instance.configurable_alternatives(
        ConfigurableField(id="provider"),
        default_key=primary.name,
        prefix_keys=False,
        **alternatives_mapping,
    )


def register_llm_providers() -> None:
    """Register LLM providers in the lazy loader."""
    init_gemini_llm()
    init_openrouter_llm()
    init_openai_llm()
    init_ollama_llm()
    init_cloudflare_llm()
    # The custom endpoint never registers under SaaS production, so a stray
    # DEV_LLM_* env var there still can't route real traffic. Dev and self-host
    # register it; availability still follows the resolver.
    if not settings.deployment.hosted_models:
        init_custom_llm()
    # Pull the credential store's current state into the runtime snapshot so
    # the sync paths above serve store-configured providers without awaiting.
    # No-op outside a running loop (scripts/tests stay on env fallback).
    _schedule_runtime_config_refresh()


@cache
def _build_default_llm(
    temperature: float, api_key: str, base_url: str | None = None
) -> ChatOpenRouter:
    kwargs: dict[str, Any] = {}
    # Only forward a truthy base_url: a None kwarg would override the field's
    # OPENROUTER_API_BASE env default_factory (the shared env fallback leaves it
    # unset unless OPENROUTER_BASE_URL was explicitly configured).
    if base_url:
        kwargs["base_url"] = base_url
    llm = without_sdk_retry(
        ChatOpenRouter(
            model=DEFAULT_MODEL_NAME,
            temperature=temperature,
            # stream_usage alone is inert without streaming=True. Both match
            # init_openrouter_llm so the model fallback streams, not one lump.
            streaming=True,
            stream_usage=True,
            max_tokens=OPENROUTER_MAX_OUTPUT_TOKENS,
            api_key=SecretStr(api_key),
            **_app_attribution(),
            **kwargs,
        )
    )
    # LangChain's curated profile registry lags new model releases; the
    # summarization/compaction middleware expresses limits as a FRACTION of
    # the window and raises at construction without a profile here.
    llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
    return llm


def _one_shot_model(provider: LLMProviderName, use: ModelUse) -> str | None:
    """Return the model provider runs use on, or None when it cannot serve it.

    A text use the catalog leaves open runs on the provider's chat model;
    vision never does, since a chat pick may be blind.
    """
    catalog = LLM_MODEL_PROFILES[provider].for_use(use)
    if catalog is not None or use is ModelUse.VISION:
        return catalog
    return chat_model(provider)


def one_shot_route(
    use: ModelUse, exclude: LLMProviderName | None = None
) -> tuple[LLMProviderName, str] | None:
    """Return the provider and model a one-shot use runs on, or None when nothing configured can serve it.

    A configured OVERRIDE_PROVIDERS entry comes first everywhere. Then production runs the
    hosted table and nothing else; elsewhere the hosted provider, then every
    configured provider in priority order. A fallback excludes the provider that
    just failed, and takes its PINNED_FALLBACKS target first, as chat_route does.
    """
    pinned = PINNED_FALLBACKS.get(exclude) if exclude else None
    candidates = [
        *([pinned] if pinned else []),
        *OVERRIDE_PROVIDERS,
        HOSTED_ONE_SHOT_PROVIDERS[use],
        *(() if settings.deployment.hosted_models else LLM_PROVIDER_PRIORITY),
    ]
    for provider in candidates:
        if (
            provider != exclude
            and provider_configured(provider)
            and (model := _one_shot_model(provider, use))
        ):
            return provider, model
    return None


def resolve_model(
    use: ModelUse = ModelUse.HELPER,
    *,
    temperature: float = DEFAULT_LLM_TEMPERATURE,
    reasoning: ReasoningLevel | None = None,
    exclude: LLMProviderName | None = None,
) -> BaseChatModel:
    """Return the chat model a one-shot call for use runs on: the one place a one-shot's model is chosen.

    Sim mode wins, then the forced dev lane (every use on the custom endpoint),
    then one_shot_route, which never picks exclude. reasoning None keeps the model's
    default. Raises LLMNotConfiguredError naming the use when no configured provider can serve it.
    """
    if settings.GAIA_SIM_MODE:
        return _sim_llm(temperature)
    if custom_lane_forced():
        return build_custom_chat_model(
            temperature=temperature,
            max_tokens=HELPER_MAX_OUTPUT_TOKENS,
            endpoint=custom_endpoint(),
            reasoning=reasoning or ReasoningLevel.OFF,
        )
    route = one_shot_route(use, exclude)
    if route is None:
        raise LLMNotConfiguredError(
            f"No configured AI provider can serve {use.value} calls. Configure "
            f"{HOSTED_ONE_SHOT_PROVIDERS[use].value} (or, off production, any provider that "
            "serves it) in Settings → AI Providers or via its API-key env var."
        )
    return one_shot_client(*route, use=use, temperature=temperature, reasoning=reasoning)


def one_shot_client(
    provider: LLMProviderName,
    model: str,
    *,
    use: ModelUse,
    temperature: float,
    reasoning: ReasoningLevel | None,
) -> BaseChatModel:
    """Build the one-shot client that runs model on provider; reasoning None keeps the model's default."""
    match provider:
        case LLMProviderName.OPENROUTER:
            return _openrouter_one_shot(
                temperature,
                reasoning,
                model_name=model,
                use=use,
                fallback_model_names=HIL_JUDGE_FALLBACK_MODEL_NAMES
                if use is ModelUse.JUDGE
                else (),
            )
        case LLMProviderName.GEMINI:
            config: ProviderConfig = _require_provider_config(provider)
            return _build_gemini_one_shot(model, temperature, api_key=str(config.api_key))
        case LLMProviderName.OPENAI:
            config = _require_provider_config(provider)
            effort = OPENAI_REASONING_EFFORT[reasoning or ReasoningLevel.OFF]
            return _build_openai_wire_one_shot(
                model,
                # OpenAI reasoning models reject a temperature once reasoning is on.
                temperature if effort == OPENAI_REASONING_EFFORT[ReasoningLevel.OFF] else None,
                api_key=str(config.api_key),
                base_url=None,
                reasoning_effort=effort,
                chat_class=ChatOpenAIDirect,
            )
        case LLMProviderName.OLLAMA:
            config = _require_provider_config(provider)
            return _build_openai_wire_one_shot(
                model,
                temperature,
                api_key=OLLAMA_PLACEHOLDER_API_KEY,
                base_url=_ollama_openai_url(config),
                reasoning_effort=None,
            )
        case LLMProviderName.CLOUDFLARE:
            config = _require_provider_config(provider)
            return _build_openai_wire_one_shot(
                model,
                temperature,
                api_key=str(config.api_key),
                base_url=cloudflare_api_url(config),
                # Workers AI takes OpenAI's none/low for this model, and no "minimal".
                reasoning_effort=OPENAI_REASONING_EFFORT[reasoning or ReasoningLevel.OFF],
                # A one-shot streams too under astream_events, onto the same doubled usage.
                chat_class=ChatWorkersAI,
            )
        case LLMProviderName.CUSTOM:
            return build_custom_chat_model(
                temperature=temperature,
                max_tokens=HELPER_MAX_OUTPUT_TOKENS,
                endpoint=custom_endpoint(),
                reasoning=reasoning or ReasoningLevel.OFF,
            )


def _openrouter_one_shot(
    temperature: float,
    reasoning: ReasoningLevel | None,
    *,
    model_name: str,
    use: ModelUse = ModelUse.HELPER,
    fallback_model_names: tuple[str, ...] = (),
) -> ChatOpenRouter:
    """Re-point the cached default client at model_name, capped to HELPER_MAX_OUTPUT_TOKENS.

    model_copy, not .bind(): bind_tools rebuilds the binding and drops a bound
    model or cap (measured: every aux call served DEFAULT_MODEL_NAME).
    fallback_model_names ride OpenRouter's models array, tried in order on
    transport errors only, under model_name's own provider routing.
    """
    config: ProviderConfig = _require_provider_config(LLMProviderName.OPENROUTER)
    base = _build_default_llm(temperature, api_key=str(config.api_key), base_url=config.base_url)
    update: dict[str, object] = {"max_tokens": HELPER_MAX_OUTPUT_TOKENS, "model_name": model_name}
    effective_reasoning = (
        ReasoningLevel.OFF if reasoning is None and use is ModelUse.HELPER else reasoning
    )
    if effective_reasoning is not None:
        update["reasoning"] = {"effort": OPENROUTER_REASONING_EFFORT[effective_reasoning]}
    routing = OPENROUTER_PROVIDER_ROUTING.get(model_name)
    model_kwargs: dict[str, object] = {**routing} if routing else {}
    if fallback_model_names:
        model_kwargs["models"] = [model_name, *fallback_model_names]
    if model_kwargs:
        update["model_kwargs"] = model_kwargs
    return base.model_copy(update=update)


@cache
def _build_gemini_one_shot(model: str, temperature: float, api_key: str) -> BaseChatModel:
    llm = ChatGoogleGenerativeAI(model=model, temperature=temperature, google_api_key=api_key)
    # Same reason as _build_default_llm: fractional-window middleware reads this.
    llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
    return llm


@cache
def _build_openai_wire_one_shot(
    model: str,
    temperature: float | None,
    *,
    api_key: str,
    base_url: str | None,
    reasoning_effort: str | None,
    chat_class: type[OpenAIWireModel] | None = None,
) -> BaseChatModel:
    """Build a one-shot client for OpenAI itself (base_url None) or another OpenAI-wire API.

    Direct OpenAI one-shots (base_url None) run on ChatOpenAIDirect so every
    breakpoint-capable model (>= gpt-5.6) uses the Responses API with 12-hour
    explicit prompt caching on its static SystemMessage.
    """
    resolved_class = chat_class or (ChatOpenAIDirect if base_url is None else ChatOpenAI)
    kwargs: dict[str, Any] = {}
    if base_url is None:
        kwargs["http_async_client"] = build_openai_http_client()
    llm = resolved_class(
        model=model,
        temperature=temperature,
        max_completion_tokens=HELPER_MAX_OUTPUT_TOKENS,
        # The OpenAI SDK honors max_retries=0, so retries stay with with_llm_retry.
        max_retries=0,
        api_key=SecretStr(api_key),
        base_url=base_url,
        reasoning_effort=reasoning_effort,
        **kwargs,
    )
    llm.profile = {"max_input_tokens": DEFAULT_MAX_TOKENS}
    return llm


def memory_lane_available(exclude: LLMProviderName | None = None) -> bool:
    """Whether resolve_model(MEMORY) can serve a call, off exclude, instead of raising."""
    return settings.GAIA_SIM_MODE or one_shot_route(ModelUse.MEMORY, exclude) is not None


def aux_lane_available() -> bool:
    """Whether resolve_model(HELPER) can serve a call: the mirror of memory_lane_available."""
    if settings.GAIA_SIM_MODE or custom_lane_forced():
        return True
    return one_shot_route(ModelUse.HELPER) is not None


def reset_aux_llm_caches() -> None:
    """Clear every cached auxiliary builder and the runtime-config snapshot.

    The snapshot drops with the model caches so a rebuilt client cannot pin the
    old store key indefinitely. Called by the credential service invalidation
    fan-out after a Settings or setup-wizard save.
    """
    _sim_llm.cache_clear()
    _build_default_llm.cache_clear()
    _build_gemini_one_shot.cache_clear()
    _build_openai_wire_one_shot.cache_clear()
    resolved_configs.clear()
    _schedule_runtime_config_refresh()


on_local_invalidation(reset_aux_llm_caches)


def _stamp_fallback(result: _ResultT, model: str) -> _ResultT:
    """Mark a fallback-produced AIMessage with the model that served it, for the SSE notice and for pricing."""
    metadata = getattr(result, "response_metadata", None)
    if isinstance(metadata, dict):
        metadata[FELL_BACK_METADATA_KEY] = True
        metadata[FALLBACK_MODEL_METADATA_KEY] = model
    return result


def _allowed_fallback(fallback: LLMFallback) -> LLMFallback:
    """Return fallback, or None on the forced dev lane, where no call may leave the custom endpoint."""
    return None if custom_lane_forced() else fallback


def _materialize_fallback(fallback: LLMFallback) -> ModelRunnable | None:
    """Resolve a fallback to a concrete runnable, calling a zero-arg factory."""
    if callable(fallback) and not isinstance(fallback, Runnable):
        return fallback()
    return cast("ModelRunnable | None", fallback)


class _PrimaryLeg(TypedDict):
    """Log fields describing the primary LLM call before any fallback."""

    label: str
    provider: str
    model: str


def _primary_leg(
    label: str, provider: LLMProviderName | None, primary: ModelRunnable
) -> _PrimaryLeg:
    """Return the llm log fields naming a call, and the provider and model it asked first."""
    return {
        "label": label,
        "provider": provider.value if provider else UNKNOWN_PROVIDER,
        "model": _requested_model(primary),
    }


@contextmanager
def _fallback_attempt(
    leg: _PrimaryLeg,
    primary_error: BaseException,
    *,
    fallback: ModelRunnable,
    config: RunnableConfig | None,
    model: str,
) -> Generator[None]:
    """Count the fallback call inside the block; when it fails too, log both legs and both failures on one line.

    fallback is the runnable before its retry wrapper, which hides the client the provider is read off.
    config is the fallback's own, never the primary's, which names the provider that just failed.
    """
    try:
        with fallback_leg():
            yield
    except Exception as fallback_error:
        fallback_provider = _call_provider(fallback, config)
        log.warning(
            f"{LogTag.AGENT} llm call failed on the fallback too",
            llm={
                **leg,
                "fell_back": True,
                "fallback_provider": fallback_provider.value
                if fallback_provider
                else UNKNOWN_PROVIDER,
                "fallback_model": model,
            },
            primary_failure=failed_call_fields(primary_error),
            **failed_call_fields(fallback_error),
        )
        raise


def _resolve_fallback(
    fallback: LLMFallback,
    leg: _PrimaryLeg,
    primary_error: BaseException,
    *,
    opts: "LLMInvokeOptions",
    config: RunnableConfig | None = None,
) -> tuple[ModelRunnable, str, ModelRunnable]:
    """Materialize the fallback, log the downgrade, and return it retry-wrapped, the model it asks for, and unwrapped.

    Re-raises primary_error when no fallback is available.
    """
    resolved = _materialize_fallback(fallback)
    if resolved is None:
        observe_llm_fallback(LLMFallbackOutcome.EXHAUSTED)
        log.warning(
            f"{LogTag.AGENT} llm call failed with no fallback to try",
            llm={**leg, "fell_back": False},
            **failed_call_fields(primary_error),
        )
        raise primary_error
    log.warning(
        f"{LogTag.AGENT} llm call failed; falling back to the default model",
        llm={**leg, "fell_back": True},
        **failed_call_fields(primary_error),
    )
    requested = _requested_model(resolved)
    if not _has_prompt_cache_key(resolved):
        label = str(leg["label"])
        key = opts.sticky_session_id or (
            _aux_session_key(resolved, config, label=label)
            if opts.meter_auxiliary
            else _sticky_session_id(config)
        )
        resolved = bind_sticky_session(resolved, key)
    return with_llm_retry(resolved), requested, resolved


def _retries_rate_limits(provider: LLMProviderName | None, fallback: LLMFallback) -> bool:
    """Whether a rate limited call is retried on its own provider before the fallback.

    Workers AI limits per minute, so a retry seconds later fails again and only
    delays the fallback. With no fallback the retries are all the call has.
    """
    return provider is not LLMProviderName.CLOUDFLARE or fallback is None


def _call_provider(
    runnable: ModelRunnable, config: RunnableConfig | None
) -> LLMProviderName | None:
    """Return the provider a call runs on: the lane's when its config names one, else the client's own; None when neither says."""
    configurable: AgentConfigurable = agent_configurable(config)
    named = configurable.get("provider")
    if named in LLMProviderName:
        return LLMProviderName(named)
    client = wire_client(runnable)
    if isinstance(client, ChatOpenRouter):
        return LLMProviderName.OPENROUTER
    if isinstance(client, ChatGoogleGenerativeAI):
        return LLMProviderName.GEMINI
    if isinstance(client, ChatWorkersAI):
        return LLMProviderName.CLOUDFLARE
    if is_openai_wire(runnable):
        return LLMProviderName.OPENAI
    return None


# Shared prompt_cache_key prefix for stateless auxiliary one-shots on OpenAI's own API:
# keyed by call label (e.g. "gaia:aux:memory:extraction") so all users and conversations
# share one warm prefix cache without colliding with any conversation's cache.
_AUX_CACHE_KEY_PREFIX = "gaia:aux:"


def _has_prompt_cache_key(runnable: ModelRunnable) -> bool:
    """Return whether runnable already has an OpenAI prompt_cache_key bound at its top layer."""
    kwargs = getattr(runnable, "kwargs", None)
    return (
        isinstance(runnable, RunnableBinding)
        and isinstance(kwargs, Mapping)
        and "prompt_cache_key" in kwargs
    )


def _aux_session_key(
    runnable: ModelRunnable, config: RunnableConfig | None, *, label: str | None = None
) -> str | None:
    """Return the sticky-routing or prompt-cache key for an auxiliary one-shot runnable.

    OpenAI's own API keeps a prompt cache per key, so stateless helper calls share one
    per-label key across all users and conversations (warming turn 1 and never colliding
    with a conversation's cache). Every other wire keeps the suffixed session_id.
    """
    if is_openai_wire(runnable):
        return f"{_AUX_CACHE_KEY_PREFIX}{label}" if label else None
    return _sticky_session_id(config, auxiliary=True)


def _sticky_session_id(config: RunnableConfig | None, *, auxiliary: bool = False) -> str | None:
    """Return the provider's sticky-routing key for this call, or None when unset.

    Auxiliary one-shots get their own suffixed session: sharing the conversation's key
    re-pins its provider from a background call. Both the primary bind and the fallback
    resolve through here, so a fallback cannot quietly drop the suffix and re-pin the
    conversation.
    """
    configurable: AgentConfigurable = agent_configurable(config)
    session_id = configurable.get("session_id")
    if not session_id:
        return None
    return f"{session_id}{AUX_SESSION_SUFFIX}" if auxiliary else str(session_id)


def _requested_model(runnable: ModelRunnable) -> str:
    """Return the model id this runnable was going to ask for, or UNKNOWN_MODEL_NAME.

    Read off the client the wrappers end in:
    the runnable is a chat model on the graph lane but a with_structured_output
    sequence on the auxiliary one, and a sequence names no model itself.
    """
    client = wire_client(runnable)
    for attribute in ("model_name", "model"):
        value = getattr(client, attribute, None)
        if isinstance(value, str) and value:
            return value
    return UNKNOWN_MODEL_NAME


@dataclass(frozen=True)
class LLMInvokeOptions:
    """The rarely-tuned knobs of :func:ainvoke_llm (and, where noted, :func:invoke_llm).

    Attributes:
        max_attempts: Retries before fallback; 1 disables retry for hard latency budgets.
        timeout: Wall-clock ceiling over retries, backoff and fallback (None disables it). ainvoke_llm only.
        meter_auxiliary: Books the call as a helper's, never charged to the user; an agent graph passes False for its own steps, which are.
        fallback_config: Config the fallback runs under — reusing config made failover a no-op (merges OVER with_config).
        sticky_session_id: Sticky-routing key for the fallback, overriding :func:_sticky_session_id's derivation from config.
        fallback_model: The model fallback_config selects, stamped on its reply so it is priced as what served it.
    """

    max_attempts: int = LLM_RETRY_MAX_ATTEMPTS
    timeout: float | None = LLM_INVOKE_TIMEOUT_SECONDS
    meter_auxiliary: bool = True
    fallback_config: RunnableConfig | None = None
    sticky_session_id: str | None = None
    fallback_model: str | None = None


@dataclass(frozen=True)
class StructuredCallOptions:
    """The optional settings of :func:ainvoke_structured and :func:ainvoke_structured_gemini."""

    temperature: float = DEFAULT_LLM_TEMPERATURE
    timeout: float | None = LLM_INVOKE_TIMEOUT_SECONDS
    #: None keeps the model's default; the Gemini memory fallback ignores it.
    reasoning: ReasoningLevel | None = None
    #: What the call is for; resolve_model turns it into a provider and model.
    use: ModelUse = ModelUse.HELPER
    #: 1 disables retry, for a caller on a hard latency budget.
    max_attempts: int = LLM_RETRY_MAX_ATTEMPTS
    #: Have the provider hold the reply to the schema (strict tools on an OpenAI wire, the
    #: response schema on Gemini), so a model cannot leave a field out. Every field of the
    #: schema must then be required, with no defaults. Size caps are checked after, not held.
    schema_held: bool = False


_DEFAULT_STRUCTURED_OPTIONS = StructuredCallOptions()

_PaymentBreakerKey = tuple[LLMProviderName, str, str]
# Brief per-credential circuit breaker on HTTP 402 (credits exhausted) when a fallback exists.
_PAYMENT_REQUIRED_BREAKER_SECONDS = 300.0
_payment_required_until: dict[_PaymentBreakerKey, float] = {}


def _payment_breaker_key(
    provider: LLMProviderName | None, primary: ModelRunnable
) -> _PaymentBreakerKey | None:
    if provider is None:
        return None
    client = wire_client(primary)
    raw_key = getattr(client, "openai_api_key", None) or getattr(client, "api_key", None)
    key_str = (
        str(raw_key.get_secret_value())
        if hasattr(raw_key, "get_secret_value")
        else str(raw_key or "")
    )
    base_url = str(
        getattr(client, "openai_api_base", None) or getattr(client, "base_url", None) or ""
    )
    return (provider, key_str, base_url)


def _is_payment_required_error(error: BaseException) -> bool:
    if getattr(error, "status_code", None) == 402:
        return True
    response = getattr(error, "response", None)
    return bool(getattr(response, "status_code", None) == 402)


async def ainvoke_llm(
    primary: ModelRunnable,
    messages: LanguageModelInput,
    *,
    fallback: LLMFallback = None,
    config: RunnableConfig | None = None,
    label: str = "model",
    options: LLMInvokeOptions | None = None,
) -> object:
    """Invoke a runnable: retry transient errors, then fall back on a provider failure.

    Bugs and CancelledError propagate. timeout wall-clocks retries, backoff and the fallback attempt (None disables it) — expiring mid-fallback raises TimeoutError rather than starting a second unbounded attempt.

    Returns object: a parametrized Runnable[LanguageModelInput, _ResultT] -> _ResultT breaks because _resolve_fallback's Runnable is unparametrized, and structured-output runnables return dict | BaseModel, defeating narrowing. Callers narrow it themselves (cast).
    """
    # Every request made below writes its own row (app.agents.llm.recorded), named by the
    # label and the run the config carries; nothing here meters.
    opts = options or LLMInvokeOptions()
    messages = provider_input(messages)
    fallback = _allowed_fallback(fallback)
    agent_step = not opts.meter_auxiliary
    config = call_config(label, config, agent_step=agent_step)
    fallback_config = (
        call_config(label, opts.fallback_config, agent_step=agent_step)
        if opts.fallback_config
        else None
    )
    provider = _call_provider(primary, config)
    if opts.meter_auxiliary and is_openai_wire(primary) and not _has_prompt_cache_key(primary):
        primary = bind_sticky_session(
            primary, opts.sticky_session_id or _aux_session_key(primary, config, label=label)
        )
    primary_counted = False
    breaker_key = _payment_breaker_key(provider, primary)
    try:
        async with asyncio.timeout(opts.timeout):
            if (
                fallback is not None
                and breaker_key is not None
                and time.monotonic() < _payment_required_until.get(breaker_key, 0.0)
            ):
                breaker_error = RuntimeError(f"{provider} circuit-broken after HTTP 402")
                leg = _primary_leg(label, provider, primary)
                fallback_runnable, fallback_requested, fallback_asked = _resolve_fallback(
                    fallback,
                    leg,
                    breaker_error,
                    opts=opts,
                    config=config,
                )
                fallback_model = opts.fallback_model or fallback_requested
                with _fallback_attempt(
                    leg,
                    breaker_error,
                    fallback=fallback_asked,
                    config=fallback_config,
                    model=fallback_model,
                ):
                    fallback_reply = await fallback_runnable.ainvoke(
                        messages, config=fallback_config or config
                    )
                return _stamp_fallback(fallback_reply, fallback_model)
            try:
                reply = await with_llm_retry(
                    primary,
                    max_attempts=opts.max_attempts,
                    retry_rate_limits=_retries_rate_limits(provider, fallback),
                    # A stall costs a whole deadline and tends to repeat; the fallback is faster.
                    retry_stalls=fallback is None,
                ).ainvoke(messages, config=config)
                observe_llm_call_ok(provider)
                return reply
            except LLM_FALLBACK_EXCEPTIONS as primary_error:
                if breaker_key is not None and _is_payment_required_error(primary_error):
                    _payment_required_until[breaker_key] = (
                        time.monotonic() + _PAYMENT_REQUIRED_BREAKER_SECONDS
                    )
                observe_llm_call_failed(provider, primary_error)
                primary_counted = True
                # Runs under ``fallback_config``: reusing ``config`` made failover
                # a no-op, since LangChain merges a passed config OVER a
                # ``with_config`` one, putting the just-failed provider back.
                leg = _primary_leg(label, provider, primary)
                fallback_runnable, fallback_requested, fallback_asked = _resolve_fallback(
                    fallback,
                    leg,
                    primary_error,
                    opts=opts,
                    config=config,
                )
                fallback_model = opts.fallback_model or fallback_requested
                with _fallback_attempt(
                    leg,
                    primary_error,
                    fallback=fallback_asked,
                    config=fallback_config,
                    model=fallback_model,
                ):
                    fallback_reply = await fallback_runnable.ainvoke(
                        messages, config=fallback_config or config
                    )
                return _stamp_fallback(fallback_reply, fallback_model)
    except TimeoutError:
        # The deadline fires outside the provider call, so a hung provider is counted here.
        if not primary_counted:
            observe_llm_call_timed_out(provider)
        raise


def invoke_llm(
    primary: ModelRunnable,
    messages: LanguageModelInput,
    *,
    fallback: LLMFallback = None,
    config: RunnableConfig | None = None,
    label: str = "model",
    options: LLMInvokeOptions | None = None,
) -> object:
    """Sync counterpart of :func:ainvoke_llm.

    Only options.max_attempts, options.fallback_config and
    options.sticky_session_id apply here — timeout/meter_auxiliary are
    async-only (see :class:LLMInvokeOptions).
    """
    opts = options or LLMInvokeOptions()
    messages = provider_input(messages)
    fallback = _allowed_fallback(fallback)
    agent_step = not opts.meter_auxiliary
    config = call_config(label, config, agent_step=agent_step)
    provider = _call_provider(primary, config)
    try:
        reply = with_llm_retry(
            primary,
            max_attempts=opts.max_attempts,
            retry_rate_limits=_retries_rate_limits(provider, fallback),
        ).invoke(messages, config=config)
        observe_llm_call_ok(provider)
        return reply
    except LLM_FALLBACK_EXCEPTIONS as primary_error:
        observe_llm_call_failed(provider, primary_error)
        leg = _primary_leg(label, provider, primary)
        sync_opts = (
            opts
            if opts.sticky_session_id is not None
            else LLMInvokeOptions(
                max_attempts=opts.max_attempts,
                timeout=opts.timeout,
                meter_auxiliary=False,
                fallback_config=opts.fallback_config,
                sticky_session_id=_sticky_session_id(config),
                fallback_model=opts.fallback_model,
            )
        )
        fallback_runnable, fallback_requested, fallback_asked = _resolve_fallback(
            fallback,
            leg,
            primary_error,
            opts=sync_opts,
            config=config,
        )
        fallback_model = opts.fallback_model or fallback_requested
        with _fallback_attempt(
            leg,
            primary_error,
            fallback=fallback_asked,
            config=opts.fallback_config,
            model=fallback_model,
        ):
            fallback_reply = fallback_runnable.invoke(
                messages,
                config=call_config(label, opts.fallback_config, agent_step=agent_step)
                if opts.fallback_config
                else config,
            )
        return _stamp_fallback(fallback_reply, fallback_model)


# Marks an internal one-shot LLM call so the chat stream drops its output instead of rendering
# it as assistant text: EVERY structured call made while a graph streams must carry it, or its
# tokens leak into the chat as a bot message. Merges with the ambient run config, keeping trace.
SILENT_LLM_CONFIG: RunnableConfig = {
    "metadata": {"silent": True},
}


def metered_config(user_id: str) -> RunnableConfig:
    """Build the minimal run config for an auxiliary :func:ainvoke_structured call.

    Attributes spend for COGS observability — never charged to the user's
    budget. Callers already forwarding a graph config (carries
    configurable.user_id) don't need this.
    """
    return {"configurable": {"user_id": user_id}}


def silent_metered_config(user_id: str) -> RunnableConfig:
    """:data:SILENT_LLM_CONFIG plus the spend attribution of :func:metered_config.

    For an internal call made while a graph is streaming, on behalf of a
    specific user. Both halves matter: without silent, structured output leaks
    into the chat as a bot message; without user_id, COGS lands on nobody.
    """
    return {**SILENT_LLM_CONFIG, **metered_config(user_id)}


def call_config(
    label: str, config: RunnableConfig | None = None, *, agent_step: bool = False
) -> RunnableConfig:
    """Copy config with what its recorder and the TTFT callback read: the call's label, and whose work it is.

    Never mutates the caller's object. A config of its own that names only a user is filled in
    from the enclosing run; with no configurable at all, LangChain inherits the run's whole.
    """
    merged: RunnableConfig = cast(RunnableConfig, dict(config) if config else {})
    merged["metadata"] = {
        **(merged.get("metadata") or {}),
        LLM_LABEL_METADATA_KEY: label,
        LLM_AGENT_STEP_METADATA_KEY: agent_step,
    }
    if (configurable := merged.get("configurable")) is not None:
        merged["configurable"] = with_enclosing_run(configurable)
    return merged


def _with_callback(config: RunnableConfig | None, handler: BaseCallbackHandler) -> RunnableConfig:
    """Return config with handler attached, never mutating the caller's object.

    Several callers pass a shared module-level config constant, and graph
    nodes forward a config whose callbacks is a live manager.
    """
    merged: RunnableConfig = cast(RunnableConfig, dict(config) if config else {})
    existing = merged.get("callbacks")
    if existing is None:
        merged["callbacks"] = [handler]
    elif isinstance(existing, BaseCallbackManager):
        manager = existing.copy()
        manager.add_handler(handler, inherit=True)
        merged["callbacks"] = manager
    else:
        merged["callbacks"] = [*existing, handler]
    return merged


class _OpenAIFunctionSpec(BaseModel):
    """The function block of an OpenAI tool spec: the name the model calls and its arguments' schema.

    Its description and strict flag ride along as extras, so a spec dumps back whole.
    """

    model_config = ConfigDict(extra="allow")

    name: str
    parameters: JsonValue = None


class _OpenAIToolSpec(BaseModel):
    """An OpenAI tool spec as convert_to_openai_tool builds it."""

    model_config = ConfigDict(extra="ignore")

    type: Literal["function"] = "function"
    function: _OpenAIFunctionSpec


class _IncompleteDetails(BaseModel):
    """Why a Responses API reply ended incomplete."""

    model_config = ConfigDict(extra="ignore")

    reason: str | None = None


class _ReplyMetadata(BaseModel):
    """A reply's response_metadata, read for why generation stopped.

    Chat completions say it in finish_reason; the Responses API instead marks
    the reply incomplete and names the reason in incomplete_details.
    """

    model_config = ConfigDict(extra="ignore")

    finish_reason: str | None = None
    incomplete_details: _IncompleteDetails | None = None

    def stopped_at_output_cap(self) -> bool:
        """Whether the provider cut the reply off at its output-token limit."""
        return self.finish_reason == "length" or (
            self.incomplete_details is not None
            and self.incomplete_details.reason == "max_output_tokens"
        )


def _structured_tool_name(schema: type[BaseModel]) -> str:
    """Return the tool name a structured schema is offered to the model under."""
    return _OpenAIToolSpec.model_validate(convert_to_openai_tool(schema)).function.name


def _parse_structured_reply(message: BaseMessage, schema: type[_StructuredT]) -> _StructuredT:
    """Return the schema filled from the reply's one tool call; raise MalformedStructuredOutputError otherwise.

    Needs an unstreamed reply: its arguments went through json.loads, while a
    streamed one went through partial-JSON repair, which keeps whatever prefix parses.
    """
    name = _structured_tool_name(schema)
    if not isinstance(message, AIMessage):
        raise MalformedStructuredOutputError(
            f"{name}: expected an AI reply, got {type(message).__name__}"
        )
    if _ReplyMetadata.model_validate(message.response_metadata).stopped_at_output_cap():
        raise MalformedStructuredOutputError(f"{name}: reply stopped at the output cap")
    if message.invalid_tool_calls:
        invalid: InvalidToolCall = message.invalid_tool_calls[0]
        raw = str(invalid.get("args"))
        raise MalformedStructuredOutputError(
            f"{name}: tool-call arguments are not valid JSON: {raw[:300]!r}", llm_output=raw
        )
    tool_calls: list[ToolCall] = message.tool_calls
    calls = [call for call in tool_calls if call["name"] == name]
    if not calls:
        raise MalformedStructuredOutputError(
            f"{name}: reply made no {name} tool call (content: {str(message.content)[:200]!r})",
            llm_output=str(message.content),
        )
    try:
        chosen: ToolCall = calls[0]
        return schema.model_validate(chosen["args"])
    except ValidationError as error:
        raise MalformedStructuredOutputError(
            f"{name}: tool-call arguments do not fit the schema: {error}"
        ) from error


def _structured_tool_choice(llm: BaseChatModel) -> str:
    """Return how a structured one-shot offers its one tool to llm: forced on OpenAI-style APIs only.

    Forced tools get grammar-decoded on Baidu/Together, cutting at an unescaped quote:
    27 of 43 closing answers cut forced, 0 of 28 offered (deepseek-v4-flash replay).
    Offered, OpenAI models answer in prose instead: gpt-6-luna on the Responses API
    3 of 3, gpt-5.6-luna on OpenAI's chat completions on every follow-up.
    """
    forced = isinstance(llm, OpenAIWireModel) and (llm.use_responses_api or is_openai_wire(llm))
    return "required" if forced else "auto"


def _structured_tool_runnable(
    llm: BaseChatModel, schema: type[_StructuredT], *, strict: bool = False
) -> ModelRunnable:
    """Build the one-tool structured runnable every non-Gemini one-shot runs on.

    Not with_structured_output: it forces the tool by name, and it parses streamed
    arguments leniently. The call is unstreamed (streaming=False also holds under
    astream_events), so :func:_parse_structured_reply sees the arguments exactly as sent.
    strict has the OpenAI wire hold the arguments to the schema, less its size caps.
    """
    spec = _OpenAIToolSpec.model_validate(convert_to_openai_tool(schema, strict=strict or None))
    if strict:
        spec.function.parameters = without_size_caps(spec.function.parameters)
    tool = spec.model_dump()
    tool_choice = _structured_tool_choice(llm)
    bound = llm.model_copy(update={"streaming": False}).bind_tools(
        [tool],
        tool_choice=tool_choice,
        ls_structured_output_format={
            "kwargs": {"method": "function_calling", "tool_choice": tool_choice},
            "schema": tool,
        },
        **({"strict": True} if strict else {}),
    )
    return bound | RunnableLambda(
        lambda message: _parse_structured_reply(message, schema),
        name=_structured_tool_name(schema),
    )


def _parse_json_reply(message: BaseMessage, schema: type[_StructuredT]) -> _StructuredT:
    """Return the schema filled from a JSON reply; raise MalformedStructuredOutputError otherwise."""
    name = _structured_tool_name(schema)
    if not isinstance(message, AIMessage):
        raise MalformedStructuredOutputError(
            f"{name}: expected an AI reply, got {type(message).__name__}"
        )
    if _ReplyMetadata.model_validate(message.response_metadata).stopped_at_output_cap():
        raise MalformedStructuredOutputError(f"{name}: reply stopped at the output cap")
    try:
        return schema.model_validate_json(message.text)
    except ValidationError as error:
        raise MalformedStructuredOutputError(
            f"{name}: the reply does not fit the schema: {error}", llm_output=message.text
        ) from error


def _gemini_schema_runnable(
    llm: ChatGoogleGenerativeAI, schema: type[_StructuredT]
) -> ModelRunnable:
    """Build a Gemini one-shot whose reply the response schema holds: JSON that fits, field for field."""
    bound = llm.bind(
        response_mime_type="application/json",
        response_json_schema=without_size_caps(schema.model_json_schema()),
    )
    return bound | RunnableLambda(
        lambda message: _parse_json_reply(message, schema), name=_structured_tool_name(schema)
    )


def structured_runnable(
    model: BaseChatModel, schema: type[_StructuredT], *, held: bool
) -> ModelRunnable:
    """Build the runnable that has model answer in schema; held has the provider hold the reply to it."""
    if held and isinstance(model, ChatGoogleGenerativeAI):
        return _gemini_schema_runnable(model, schema)
    return _structured_tool_runnable(model, schema, strict=held)


def _structured_runnable(
    schema: type[_StructuredT],
    config: RunnableConfig | None,
    options: StructuredCallOptions,
    exclude: LLMProviderName | None = None,
    *,
    label: str | None = None,
) -> ModelRunnable:
    """Build the structured runnable a one-shot runs on, on the model resolve_model picks for it off exclude.

    Bound after bind_tools (which drops outer bindings): breakpoint-capable direct OpenAI
    one-shots skip prompt_cache_key so all users share one global 12h breakpoint pool,
    older OpenAI models get a shared per-label prompt_cache_key, and OpenRouter keeps a
    suffixed per-conversation session_id so it never re-pins the conversation's provider.
    """
    model = resolve_model(
        options.use, temperature=options.temperature, reasoning=options.reasoning, exclude=exclude
    )
    structured = structured_runnable(model, schema, held=options.schema_held)
    return bind_sticky_session(structured, _aux_session_key(structured, config, label=label))


def _structured_fallback(
    schema: type[_StructuredT],
    config: RunnableConfig | None,
    options: StructuredCallOptions,
    *,
    label: str | None = None,
) -> LLMFallback:
    """Return the same structured call on the next provider that serves its use; None when there is no other."""
    primary = one_shot_route(options.use)
    if primary is None or one_shot_route(options.use, primary[0]) is None:
        return None
    return lambda: _structured_runnable(schema, config, options, primary[0], label=label)


async def ainvoke_structured(
    schema: type[_StructuredT],
    prompt: LanguageModelInput,
    *,
    label: str,
    config: RunnableConfig | None = None,
    options: StructuredCallOptions = _DEFAULT_STRUCTURED_OPTIONS,
) -> _StructuredT:
    """Run the single canonical one-shot structured call on the model options.use resolves to.

    Adds retry via :func:ainvoke_llm, then the same call on another provider when
    one serves its use. Raises LLMNotConfiguredError when that model's provider has no key.
    """
    return cast(
        _StructuredT,
        await ainvoke_llm(
            _structured_runnable(schema, config, options, label=label),
            prompt,
            fallback=_structured_fallback(schema, config, options, label=label),
            config=config,
            label=label,
            options=LLMInvokeOptions(timeout=options.timeout, max_attempts=options.max_attempts),
        ),
    )


def _memory_structured_runnable(
    schema: type[_StructuredT], temperature: float, exclude: LLMProviderName | None = None
) -> ModelRunnable:
    """Build the memory-lane structured runnable the memory pipeline falls back to, off exclude."""
    return resolve_model(
        ModelUse.MEMORY, temperature=temperature, exclude=exclude
    ).with_structured_output(schema)


async def ainvoke_structured_gemini(
    schema: type[_StructuredT],
    prompt: LanguageModelInput,
    *,
    label: str,
    config: RunnableConfig | None = None,
    options: StructuredCallOptions = _DEFAULT_STRUCTURED_OPTIONS,
) -> _StructuredT:
    """Run a structured one-shot on the lane that fails over: aux lane primary, direct Gemini fallback.

    Same contract as :func:ainvoke_structured. Preference is measured: Gemini
    flash-lite's cache never extends past tools+system (repeat prompts always
    read exactly 3,064 cached tokens), vs. 98.1% cached on the aux lane. A
    Google-only deployment still extracts memories on Gemini alone.
    """
    invoke_options = LLMInvokeOptions(timeout=options.timeout, max_attempts=options.max_attempts)
    if not aux_lane_available():
        if not memory_lane_available():
            # Delegates so the canonical LLMNotConfiguredError (naming the fix)
            # is the one extraction's callers catch.
            return await ainvoke_structured(
                schema,
                prompt,
                label=label,
                config=config,
                options=options,
            )
        return cast(
            _StructuredT,
            await ainvoke_llm(
                _memory_structured_runnable(schema, options.temperature),
                prompt,
                config=config,
                label=label,
                options=invoke_options,
            ),
        )
    primary = one_shot_route(options.use)
    failed = primary[0] if primary else None
    fallback: LLMFallback = (
        (lambda: _memory_structured_runnable(schema, options.temperature, failed))
        if memory_lane_available(failed)
        else None
    )
    return cast(
        _StructuredT,
        await ainvoke_llm(
            _structured_runnable(schema, config, options, label=label),
            prompt,
            fallback=fallback,
            config=config,
            label=label,
            options=invoke_options,
        ),
    )
