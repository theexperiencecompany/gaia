"""Unit tests for the LLM client layer.

Covers:
- init_llm: provider selection, fallback logic, free-model path, error handling
- _get_available_providers: registry lookups
- _get_ordered_providers: priority ordering with/without preferred provider
- _create_configurable_llm: primary-only vs. primary+alternatives
- resolve_model: the one place a one-shot's model is chosen
- ainvoke_llm: the single invoke primitive — retry, fallback to default, fail-loud
- _record_auxiliary_usage: what auxiliary (non-graph) spend gets booked as
- chatbot: default-model one-shot path, error handling
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
import time
from typing import Any, ClassVar, cast
from unittest.mock import AsyncMock, MagicMock, NonCallableMagicMock, patch

import httpx
from langchain_core.callbacks import (
    AsyncCallbackHandler,
    BaseCallbackHandler,
    BaseCallbackManager,
    UsageMetadataCallbackHandler,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import ChatGeneration, Generation, LLMResult
from langchain_core.runnables import (
    Runnable,
    RunnableBinding,
    RunnableConfig,
    RunnableLambda,
    RunnableSequence,
)
from langchain_core.runnables.configurable import RunnableConfigurableFields
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from langchain_openrouter import ChatOpenRouter
from openai import (
    APIConnectionError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)
from openrouter.errors import TooManyRequestsResponseError
from prometheus_client import REGISTRY
from pydantic import BaseModel, Field, SecretStr
import pytest

from app.agents.llm import (
    client as client_module,
    exceptions as llm_exceptions,
    wire as wire_module,
)
from app.agents.llm.chatbot import chatbot
from app.agents.llm.client import (
    _MODEL_FIELD,
    _REASONING_FIELD,
    LLMInvokeOptions,
    ResponseFacts,
    StructuredCallOptions,
    _build_default_llm,
    _create_configurable_llm,
    _GenerationIdCallback,
    _get_available_providers,
    _get_ordered_providers,
    _openrouter_wire_configurables,
    _parse_structured_reply,
    _record_auxiliary_usage,
    _reported_cost,
    _requested_model,
    _stamp_fallback,
    _structured_runnable,
    _with_usage_handler,
    ainvoke_llm,
    ainvoke_structured,
    ainvoke_structured_gemini,
    init_llm,
    invoke_llm,
    metered_config,
    register_llm_providers,
    resolve_model,
    with_llm_retry,
    without_sdk_retry,
)
from app.agents.llm.exceptions import (
    LLM_FALLBACK_EXCEPTIONS,
    LLM_RETRYABLE_EXCEPTIONS,
    LLMNotConfiguredError,
    MalformedStructuredOutputError,
)
from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.agents.llm.types import LLMProvider, ProviderLLM
from app.agents.llm.workers_ai import ChatWorkersAI
from app.config.deployment import DeploymentKind, baseline_profile
from app.config.settings import settings
from app.constants.llm import (
    AUX_MODEL_NAME,
    COMMS_REASONING_EFFORT,
    DEFAULT_GEMINI_MODEL_NAME,
    DEFAULT_LLM_TEMPERATURE,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL_NAME,
    HELPER_MAX_OUTPUT_TOKENS,
    HIL_JUDGE_FALLBACK_MODEL_NAMES,
    HIL_JUDGE_MODEL_NAME,
    LLM_RETRY_MAX_ATTEMPTS,
    MEMORY_MODEL_NAME,
    OPENAI_AGENT_MODEL_NAME,
    OPENAI_MAX_OUTPUT_TOKENS,
    OPENAI_PROMPT_CACHE_KEY_MAX_CHARS,
    OPENCODE_HOST,
    OPENCODE_SESSION_HEADER,
    OPENROUTER_APP_CATEGORIES,
    OPENROUTER_APP_TITLE,
    OPENROUTER_DEV_APP_TITLE,
    OPENROUTER_DEV_APP_URL,
    OPENROUTER_MAX_OUTPUT_TOKENS,
    OPENROUTER_PROVIDER_ROUTING,
    PROVIDER_NAME_METADATA_KEY,
    UNKNOWN_MODEL_NAME,
    VISION_MODEL_NAME,
    LLMProviderName,
    ModelUse,
    OpenRouterModelKwargs,
    ReasoningLevel,
)
from app.constants.providers import LLM_MODEL_PROFILES, LLM_PROVIDER_PRIORITY
from app.core.lazy_loader import ProviderRegistry
from app.db.repositories.llm_calls import llm_calls_repository
from app.services import llm_metering
from app.services.llm_metering import LLMCallContext
from app.services.providers.provider_credentials_service import ProviderConfig, resolved_configs
from shared.py.analytics.catalog.agents import AiLlmCallCompleted
from shared.py.ids import new_object_id
from shared.py.wide_events import log
from tests._harness.loop_clock import LoopClock
from tests._harness.waits import never, quiet
from tests.helpers import (
    SilentAfterStream,
    create_fake_llm,
    emitted_log_records,
    last_await,
    sse_response,
    workers_ai_over,
)

pytestmark = pytest.mark.usefixtures("no_retry_backoff")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@contextmanager
def _metered_for_real() -> Generator[AsyncMock]:
    """Meter through the real record_llm_call, its budget and ledger writes stubbed; yield a spy on it."""
    with (
        patch("app.services.llm_metering.record_model_call_usage", new=AsyncMock()),
        patch.object(llm_calls_repository, "create", new=AsyncMock()),
        patch(
            "app.agents.llm.client.record_llm_call",
            new=AsyncMock(wraps=llm_metering.record_llm_call),
        ) as rec,
    ):
        yield rec


def _llm_call_lines(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [record["extra"] for record in records if record["message"] == "llm_call"]


def _handlers(config: RunnableConfig | None) -> list[BaseCallbackHandler]:
    """Return the callback handlers a model attempt was handed, under the retry run's manager or as a list."""
    callbacks = (config or {}).get("callbacks") or []
    return cast(
        "list[BaseCallbackHandler]",
        list(callbacks) if isinstance(callbacks, list) else list(callbacks.handlers),
    )


# The identity every auxiliary one-shot now states about itself. These tests are
# about what gets BOOKED, not about the ledger row, so they share one minimal
# context; the row it produces is covered in test_llm_metering_ledger.py.
_CLIENT = "app.agents.llm.client"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
#: Stands in for a user's memory or message text quoted inside a provider error.
USER_TEXT = "my sister Asha is moving to Lisbon in March"


def _openrouter_429() -> TooManyRequestsResponseError:
    """Build OpenRouter's rate-limit error without the response model its constructor parses."""
    error = TooManyRequestsResponseError.__new__(TooManyRequestsResponseError)
    error.message = "slow down"
    error.status_code = 429
    return error


def _provider_400() -> BadRequestError:
    """Build a provider 400 whose message echoes the request, as an OpenAI-wire provider's can."""
    return BadRequestError(
        f"Invalid request: messages[1].content {USER_TEXT!r} exceeds the context window",
        response=httpx.Response(400, request=httpx.Request("POST", "https://provider.test")),
        body={"message": USER_TEXT, "code": "context_length_exceeded"},
    )


_AUX_CONTEXT = LLMCallContext(
    agent_name="memory_extraction", background=True, charge_to_budget=False
)


def _custom_config(model: str | None) -> ProviderConfig:
    """Return a stored custom-endpoint credential, as the resolver returns it."""
    return ProviderConfig(
        api_key="sk-custom", base_url="https://llm.example.com/v1", model=model, preset=None
    )


def _make_fake_provider(name: str = "fake") -> MagicMock:
    """Return a MagicMock that quacks enough like a BaseChatModel."""
    mock = MagicMock()
    mock.configurable_alternatives.return_value = mock
    mock.ainvoke = AsyncMock(return_value=AIMessage(content=f"response-from-{name}"))
    return mock


def _usage_handler(**usage_by_model: dict[str, object]) -> UsageMetadataCallbackHandler:
    """Return a handler holding the usage a provider reported, per model."""
    handler = UsageMetadataCallbackHandler()
    # providers omit counts UsageMetadata marks required; the booking must survive that
    handler.usage_metadata = {
        model: cast(UsageMetadata, usage) for model, usage in usage_by_model.items()
    }
    return handler


def _make_llm_provider(name: str) -> LLMProvider:
    return LLMProvider(name=cast(LLMProviderName, name), instance=_make_fake_provider(name))


# ---------------------------------------------------------------------------
# _get_available_providers
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("stored_credentials")
class TestGetAvailableProviders:
    # Availability follows the resolved config; these tests pin the REGISTRY
    # half of the lookup, so they seed stored configs for every provider whose
    # availability isn't under test.
    _CONFIGURED: ClassVar[dict[str, ProviderConfig]] = {
        "gemini": ProviderConfig(api_key="g-key"),
        "openrouter": ProviderConfig(api_key="sk-or"),
    }

    @patch("app.agents.llm.client.providers")
    def test_all_providers_available(self, mock_providers: MagicMock) -> None:
        gemini_inst = _make_fake_provider("gemini")
        openrouter_inst = _make_fake_provider("openrouter")

        def _get(key: str) -> MagicMock | None:
            return {
                "gemini_llm": gemini_inst,
                "openrouter_llm": openrouter_inst,
            }.get(key)

        mock_providers.get.side_effect = _get

        with patch.dict(resolved_configs, self._CONFIGURED):
            result = _get_available_providers()

        assert "gemini" in result
        assert "openrouter" in result
        assert result[LLMProviderName.GEMINI] is gemini_inst

    @patch("app.agents.llm.client.providers")
    def test_no_providers_available(self, mock_providers: MagicMock) -> None:
        mock_providers.get.return_value = None

        result = _get_available_providers()

        assert result == {}

    @patch("app.agents.llm.client.providers")
    def test_partial_providers_available(self, mock_providers: MagicMock) -> None:
        gemini_inst = _make_fake_provider("gemini")

        def _get(key: str) -> MagicMock | None:
            if key == "gemini_llm":
                return gemini_inst
            return None

        mock_providers.get.side_effect = _get

        # Both providers are configured; only gemini has a registry entry.
        with patch.dict(resolved_configs, self._CONFIGURED):
            result = _get_available_providers()

        assert list(result.keys()) == ["gemini"]

    def test_unregistered_provider_is_skipped_not_fatal(self) -> None:
        registry = ProviderRegistry()
        gemini_inst = _make_fake_provider("gemini")
        openrouter_inst = _make_fake_provider("openrouter")
        registry.register("gemini_llm", lambda: gemini_inst)
        registry.register("openrouter_llm", lambda: openrouter_inst)

        custom_configured = {
            **self._CONFIGURED,
            "custom": ProviderConfig(
                api_key="sk-custom", base_url="http://localhost:1", model="test/model"
            ),
        }
        with (
            patch("app.agents.llm.client.providers", registry),
            patch.dict(resolved_configs, custom_configured),
        ):
            result = _get_available_providers()

        assert result == {"gemini": gemini_inst, "openrouter": openrouter_inst}


# ---------------------------------------------------------------------------
# chat_route
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("stored_credentials")
class TestChatRoute:
    """What a caller retries onto after a provider failure; the graph selects its lane via configurable["provider"] and never fails over itself."""

    def _available(self, *names: LLMProviderName) -> Any:
        return patch(
            "app.agents.llm.client._get_available_providers",
            return_value={name: _make_fake_provider(name) for name in names},
        )

    def test_the_failed_provider_is_never_returned_to(self) -> None:
        with self._available(LLMProviderName.OPENROUTER, LLMProviderName.GEMINI):
            assert client_module.chat_route(LLMProviderName.OPENROUTER) == (
                LLMProviderName.GEMINI,
                DEFAULT_GEMINI_MODEL_NAME,
            )

    def test_the_highest_priority_other_provider_wins(self) -> None:
        with self._available(
            LLMProviderName.OPENROUTER, LLMProviderName.GEMINI, LLMProviderName.CUSTOM
        ):
            assert client_module.chat_route(LLMProviderName.GEMINI) == (
                LLMProviderName.OPENROUTER,
                DEFAULT_MODEL_NAME,
            )

    def test_a_run_with_no_lane_yet_gets_the_highest_priority_provider(self) -> None:
        with self._available(LLMProviderName.OPENROUTER, LLMProviderName.GEMINI):
            assert client_module.chat_route(None) == (
                LLMProviderName.OPENROUTER,
                DEFAULT_MODEL_NAME,
            )

    def test_nothing_else_configured_yields_no_fallback(self) -> None:
        with self._available(LLMProviderName.OPENROUTER):
            assert client_module.chat_route(LLMProviderName.OPENROUTER) is None

    def test_an_unconfigured_provider_is_skipped_not_returned_modelless(self) -> None:
        """A custom endpoint saved without a model has no chat model; pinning "" trades a dead provider for a guaranteed bad request."""
        with (
            self._available(LLMProviderName.OPENROUTER, LLMProviderName.CUSTOM),
            patch.dict(resolved_configs, {"custom": _custom_config(model=None)}),
        ):
            assert client_module.chat_route(LLMProviderName.OPENROUTER) is None

    def test_openai_is_the_first_chat_provider(self) -> None:
        with (
            self._available(
                LLMProviderName.OPENROUTER, LLMProviderName.GEMINI, LLMProviderName.OPENAI
            ),
            patch.dict(resolved_configs, {"openai": None}),
        ):
            assert client_module.chat_route() == (LLMProviderName.OPENAI, OPENAI_AGENT_MODEL_NAME)
            assert client_module.chat_route(LLMProviderName.OPENAI) == (
                LLMProviderName.OPENROUTER,
                DEFAULT_MODEL_NAME,
            )

    def test_a_failed_comms_call_falls_back_to_the_default(self) -> None:
        with self._available(LLMProviderName.OPENAI, LLMProviderName.GEMINI):
            assert client_module.chat_route(LLMProviderName.OPENAI) == (
                LLMProviderName.GEMINI,
                DEFAULT_GEMINI_MODEL_NAME,
            )

    def test_a_configured_custom_endpoint_is_a_real_fallback_target(self) -> None:
        with (
            self._available(LLMProviderName.OPENROUTER, LLMProviderName.CUSTOM),
            patch.dict(resolved_configs, {"custom": _custom_config(model="local/dev-model")}),
        ):
            assert client_module.chat_route(LLMProviderName.OPENROUTER) == (
                LLMProviderName.CUSTOM,
                "local/dev-model",
            )


# ---------------------------------------------------------------------------
# _get_ordered_providers
# ---------------------------------------------------------------------------


class TestGetOrderedProviders:
    def test_default_priority_order(self) -> None:
        available: dict[LLMProviderName, ProviderLLM] = {
            LLMProviderName.GEMINI: _make_fake_provider("gemini"),
            LLMProviderName.OPENROUTER: _make_fake_provider("openrouter"),
        }
        ordered = _get_ordered_providers(available, preferred_provider=None, fallback_enabled=True)

        # Follows LLM_PROVIDER_PRIORITY: openrouter before gemini
        names = [p.name for p in ordered]
        assert names == ["openrouter", "gemini"]

    def test_preferred_provider_is_first(self) -> None:
        available: dict[LLMProviderName, ProviderLLM] = {
            LLMProviderName.OPENAI: _make_fake_provider("openai"),
            LLMProviderName.GEMINI: _make_fake_provider("gemini"),
            LLMProviderName.OPENROUTER: _make_fake_provider("openrouter"),
        }
        ordered = _get_ordered_providers(
            available, preferred_provider=LLMProviderName.OPENAI, fallback_enabled=True
        )

        names = [p.name for p in ordered]
        assert names[0] == "openai"
        # Remaining follow priority order (gemini before openrouter)
        assert names[1:] == ["openrouter", "gemini"]

    def test_preferred_provider_not_available_fallback_enabled(self) -> None:
        available: dict[LLMProviderName, ProviderLLM] = {
            LLMProviderName.GEMINI: _make_fake_provider("gemini"),
        }
        ordered = _get_ordered_providers(
            available, preferred_provider=LLMProviderName.OPENAI, fallback_enabled=True
        )

        # openai not available, fallback picks gemini
        names = [p.name for p in ordered]
        assert names == ["gemini"]

    def test_preferred_provider_not_available_fallback_disabled(self) -> None:
        available: dict[LLMProviderName, ProviderLLM] = {
            LLMProviderName.GEMINI: _make_fake_provider("gemini"),
        }
        ordered = _get_ordered_providers(
            available, preferred_provider=LLMProviderName.OPENAI, fallback_enabled=False
        )

        # openai not in available, fallback disabled but ordered is empty so
        # the branch `if fallback_enabled or not ordered` fires.
        # The code adds remaining by priority when ordered is empty even if fallback disabled.
        names = [p.name for p in ordered]
        assert names == ["gemini"]

    def test_no_fallback_only_preferred(self) -> None:
        available: dict[LLMProviderName, ProviderLLM] = {
            LLMProviderName.OPENAI: _make_fake_provider("openai"),
            LLMProviderName.GEMINI: _make_fake_provider("gemini"),
        }
        ordered = _get_ordered_providers(
            available, preferred_provider=LLMProviderName.OPENAI, fallback_enabled=False
        )

        # Preferred is available and fallback disabled -> only preferred provider
        names = [p.name for p in ordered]
        assert names == ["openai"]

    def test_no_preferred_no_fallback(self) -> None:
        available: dict[LLMProviderName, ProviderLLM] = {
            LLMProviderName.GEMINI: _make_fake_provider("gemini"),
            LLMProviderName.OPENROUTER: _make_fake_provider("openrouter"),
        }
        ordered = _get_ordered_providers(available, preferred_provider=None, fallback_enabled=False)

        # No preferred, ordered is empty, so all providers by priority added
        names = [p.name for p in ordered]
        assert names == ["openrouter", "gemini"]

    def test_openai_alone_is_the_primary(self) -> None:
        available: dict[LLMProviderName, ProviderLLM] = {
            LLMProviderName.OPENAI: _make_fake_provider("openai")
        }
        ordered = _get_ordered_providers(available, preferred_provider=None, fallback_enabled=True)

        assert [p.name for p in ordered] == ["openai"]

    def test_openai_leads_with_openrouter_behind_it(self) -> None:
        available: dict[LLMProviderName, ProviderLLM] = {
            LLMProviderName.OPENAI: _make_fake_provider("openai"),
            LLMProviderName.OPENROUTER: _make_fake_provider("openrouter"),
        }
        ordered = _get_ordered_providers(available, preferred_provider=None, fallback_enabled=True)

        assert [(p.name, p.instance) for p in ordered] == [
            ("openai", available[LLMProviderName.OPENAI]),
            ("openrouter", available[LLMProviderName.OPENROUTER]),
        ]

    def test_empty_available(self) -> None:
        ordered = _get_ordered_providers({}, preferred_provider=None, fallback_enabled=True)

        assert ordered == []

    def test_no_duplicate_when_preferred_is_also_in_priority(self) -> None:
        available: dict[LLMProviderName, ProviderLLM] = {
            LLMProviderName.GEMINI: _make_fake_provider("gemini"),
            LLMProviderName.OPENROUTER: _make_fake_provider("openrouter"),
        }
        ordered = _get_ordered_providers(
            available, preferred_provider=LLMProviderName.GEMINI, fallback_enabled=True
        )

        names = [p.name for p in ordered]
        # gemini first (preferred), openrouter from priority; gemini not duplicated
        assert names == ["gemini", "openrouter"]


# ---------------------------------------------------------------------------
# _create_configurable_llm
# ---------------------------------------------------------------------------


class TestCreateConfigurableLlm:
    def test_no_alternatives_returns_primary_instance(self) -> None:
        primary = _make_llm_provider("gemini")
        result = _create_configurable_llm(primary, [])

        assert result is primary.instance

    def test_with_alternatives_calls_configurable_alternatives(self) -> None:
        primary_instance = _make_fake_provider("gemini")
        primary = LLMProvider(name=LLMProviderName.GEMINI, instance=primary_instance)
        alt1 = _make_llm_provider("openai")
        alt2 = _make_llm_provider("openrouter")

        _create_configurable_llm(primary, [alt1, alt2])

        primary_instance.configurable_alternatives.assert_called_once()
        call_args = primary_instance.configurable_alternatives.call_args
        # Check that both alternatives are passed as keyword arguments
        kwargs = call_args.kwargs
        assert "openai" in kwargs
        assert "openrouter" in kwargs
        assert kwargs["default_key"] == "gemini"
        assert kwargs["prefix_keys"] is False


# ---------------------------------------------------------------------------
# init_llm
# ---------------------------------------------------------------------------


class TestInitLlm:
    @patch("app.agents.llm.client.log")
    @patch("app.agents.llm.client._create_configurable_llm")
    @patch("app.agents.llm.client._get_ordered_providers")
    @patch("app.agents.llm.client._get_available_providers")
    def test_default_provider_selection(
        self,
        mock_available: MagicMock,
        mock_ordered: MagicMock,
        mock_create: MagicMock,
        mock_log: MagicMock,
    ) -> None:
        primary = _make_llm_provider("gemini")
        alt = _make_llm_provider("openai")
        mock_available.return_value = {
            "gemini": primary.instance,
            "openai": alt.instance,
        }
        mock_ordered.return_value = [primary, alt]
        mock_create.return_value = MagicMock()

        init_llm()

        mock_ordered.assert_called_once_with(mock_available.return_value, None, True)
        mock_create.assert_called_once_with(primary, [alt])
        # The wide event's model/provider keys: every per-provider cost and
        # latency breakdown groups on exactly these two, so a renamed key or a
        # dropped value silently empties the chart rather than failing.
        assert mock_log.set.call_args.kwargs["llm"] == {
            "model": DEFAULT_GEMINI_MODEL_NAME,
            "provider": "gemini",
            "is_free": False,
        }

    @pytest.mark.usefixtures("stored_credentials")
    @patch("app.agents.llm.client.log")
    @patch("app.agents.llm.client._create_configurable_llm")
    @patch("app.agents.llm.client._get_ordered_providers")
    @patch("app.agents.llm.client._get_available_providers")
    def test_a_provider_with_no_model_logs_its_own_name(
        self,
        mock_available: MagicMock,
        mock_ordered: MagicMock,
        mock_create: MagicMock,
        mock_log: MagicMock,
    ) -> None:
        """A custom endpoint saved without a model logs the provider name, not an empty model."""
        primary = _make_llm_provider("custom")
        mock_available.return_value = {"custom": primary.instance}
        mock_ordered.return_value = [primary]
        mock_create.return_value = MagicMock()

        with patch.dict(resolved_configs, {"custom": _custom_config(model=None)}):
            init_llm()

        assert mock_log.set.call_args.kwargs["llm"]["model"] == "custom"

    def test_invalid_provider_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="Invalid preferred_provider 'cerebras'"):
            init_llm(preferred_provider="cerebras")

    @patch("app.agents.llm.client.log")
    @patch("app.agents.llm.client._get_available_providers")
    def test_no_providers_raises_runtime_error(
        self, mock_available: MagicMock, mock_log: MagicMock
    ) -> None:
        mock_available.return_value = {}

        with pytest.raises(RuntimeError, match="No LLM providers are properly configured"):
            init_llm()

    @patch("app.agents.llm.client.log")
    @patch("app.agents.llm.client._get_ordered_providers")
    @patch("app.agents.llm.client._get_available_providers")
    def test_preferred_provider_unavailable_no_fallback(
        self,
        mock_available: MagicMock,
        mock_ordered: MagicMock,
        mock_log: MagicMock,
    ) -> None:
        mock_available.return_value = {"gemini": _make_fake_provider("gemini")}
        mock_ordered.return_value = []

        with pytest.raises(RuntimeError, match="Preferred provider"):
            init_llm(preferred_provider="openrouter", fallback_enabled=False)

    @patch("app.agents.llm.client.log")
    @patch("app.agents.llm.client._create_configurable_llm")
    @patch("app.agents.llm.client._get_ordered_providers")
    @patch("app.agents.llm.client._get_available_providers")
    def test_fallback_disabled_no_alternatives(
        self,
        mock_available: MagicMock,
        mock_ordered: MagicMock,
        mock_create: MagicMock,
        mock_log: MagicMock,
    ) -> None:
        primary = _make_llm_provider("openrouter")
        mock_available.return_value = {"openrouter": primary.instance}
        mock_ordered.return_value = [primary]
        mock_create.return_value = MagicMock()

        init_llm(preferred_provider="openrouter", fallback_enabled=False)

        # With fallback disabled, alternatives list should be empty
        mock_create.assert_called_once_with(primary, [])

    @patch("app.agents.llm.client.log")
    @patch("app.agents.llm.client._create_configurable_llm")
    @patch("app.agents.llm.client._get_ordered_providers")
    @patch("app.agents.llm.client._get_available_providers")
    def test_preferred_provider_gemini(
        self,
        mock_available: MagicMock,
        mock_ordered: MagicMock,
        mock_create: MagicMock,
        mock_log: MagicMock,
    ) -> None:
        primary = _make_llm_provider("gemini")
        mock_available.return_value = {"gemini": primary.instance}
        mock_ordered.return_value = [primary]
        mock_create.return_value = MagicMock()

        init_llm(preferred_provider="gemini")

        mock_ordered.assert_called_once_with(mock_available.return_value, "gemini", True)

    @patch("app.agents.llm.client.log")
    @patch("app.agents.llm.client._create_configurable_llm")
    @patch("app.agents.llm.client._get_ordered_providers")
    @patch("app.agents.llm.client._get_available_providers")
    def test_preferred_provider_openrouter(
        self,
        mock_available: MagicMock,
        mock_ordered: MagicMock,
        mock_create: MagicMock,
        mock_log: MagicMock,
    ) -> None:
        primary = _make_llm_provider("openrouter")
        mock_available.return_value = {"openrouter": primary.instance}
        mock_ordered.return_value = [primary]
        mock_create.return_value = MagicMock()

        init_llm(preferred_provider="openrouter")

        mock_ordered.assert_called_once_with(mock_available.return_value, "openrouter", True)


# ---------------------------------------------------------------------------
# OpenRouter attribution and resolve_model
# ---------------------------------------------------------------------------


class TestOpenRouterAppAttribution:
    """Every real OpenRouter client must attribute itself, on both lanes.

    The aux lane (_build_default_llm — memory extraction, follow-ups,
    onboarding) shipped with no attribution at all, so its production traffic
    reported as "unknown app" on the OpenRouter dashboard, indistinguishable
    from a leaked key. And development used to send the localhost FRONTEND_URL,
    which OpenRouter cannot attribute — same bucket.
    """

    @pytest.fixture(autouse=True)
    def _fresh_cache(self):
        _build_default_llm.cache_clear()
        yield
        _build_default_llm.cache_clear()

    @staticmethod
    def _attribution_of(mock_chat_openrouter: MagicMock) -> dict[str, object]:
        kwargs = mock_chat_openrouter.call_args.kwargs
        return {k: kwargs.get(k) for k in ("app_url", "app_title", "app_categories")}

    @patch("app.agents.llm.client.without_sdk_retry", new=lambda llm: llm)
    @patch("app.agents.llm.client.ChatOpenRouter")
    @patch("app.agents.llm.client.settings")
    def test_the_aux_lane_attributes_itself(
        self, mock_settings: MagicMock, mock_chat_openrouter: MagicMock
    ) -> None:
        mock_settings.ENV = "production"
        mock_settings.deployment = baseline_profile(DeploymentKind.PRODUCTION)
        mock_settings.FRONTEND_URL = "https://heygaia.io"
        mock_settings.OPENROUTER_API_KEY = "or-key"  # pragma: allowlist secret

        _build_default_llm(0.7, api_key="or-key")

        assert self._attribution_of(mock_chat_openrouter) == {
            "app_url": "https://heygaia.io",
            "app_title": OPENROUTER_APP_TITLE,
            "app_categories": OPENROUTER_APP_CATEGORIES,
        }

    @patch("app.agents.llm.client.without_sdk_retry", new=lambda llm: llm)
    @patch("app.agents.llm.client.ChatOpenRouter")
    @patch("app.agents.llm.client.settings")
    def test_development_reports_as_its_own_app_not_unknown(
        self, mock_settings: MagicMock, mock_chat_openrouter: MagicMock
    ) -> None:
        """A localhost referer is unattributable; dev must send the fixed dev identity so its spend is legible on the dashboard."""
        mock_settings.ENV = "development"
        mock_settings.deployment = baseline_profile(DeploymentKind.DEVELOPMENT)
        mock_settings.FRONTEND_URL = "http://localhost:3000"
        mock_settings.OPENROUTER_API_KEY = "or-key"  # pragma: allowlist secret

        _build_default_llm(0.7, api_key="or-key")

        assert self._attribution_of(mock_chat_openrouter) == {
            "app_url": OPENROUTER_DEV_APP_URL,
            "app_title": OPENROUTER_DEV_APP_TITLE,
            "app_categories": OPENROUTER_APP_CATEGORIES,
        }

    @patch("app.agents.llm.client._openrouter_wire_configurables", new=lambda llm: llm)
    @patch("app.agents.llm.client.without_sdk_retry", new=lambda llm: llm)
    @patch("app.agents.llm.client.ChatOpenRouter")
    @patch("app.agents.llm.client.settings")
    def test_the_graph_lane_attributes_itself(
        self,
        mock_settings: MagicMock,
        mock_chat_openrouter: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # ENV drives which app identity is attributed; GAIA_SIM_MODE would
        # short-circuit the loader to the scripted stub before attribution.
        mock_settings.ENV = "production"
        mock_settings.deployment = baseline_profile(DeploymentKind.PRODUCTION)
        mock_settings.FRONTEND_URL = "https://heygaia.io"
        mock_settings.GAIA_SIM_MODE = False
        # Production resolves provider keys from env alone, through the
        # credential service's settings rather than the client's mock.
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "or-key")  # pragma: allowlist secret

        # lazy_provider swaps the imported symbol for a registration hook; the
        # real factory lives on the LazyLoader it returns. Running it is the
        # only way to prove the GRAPH lane passes attribution through.
        client_module.init_openrouter_llm().loader_func()

        assert self._attribution_of(mock_chat_openrouter) == {
            "app_url": "https://heygaia.io",
            "app_title": OPENROUTER_APP_TITLE,
            "app_categories": OPENROUTER_APP_CATEGORIES,
        }


class TestResolveModelOnOpenRouter:
    """Without the forced dev lane, every OpenRouter one-shot is the cached default client, re-pointed and capped."""

    @pytest.fixture(autouse=True)
    def _fresh_cache(self):
        _build_default_llm.cache_clear()
        yield
        _build_default_llm.cache_clear()

    @pytest.fixture
    def openrouter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
        monkeypatch.setattr(settings, "DEV_DEFAULT_MODEL", None)
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "or-key")

    @pytest.mark.usefixtures("openrouter")
    def test_a_helper_runs_the_aux_model_capped_to_the_helper_budget(self) -> None:
        llm = resolve_model()

        assert isinstance(llm, ChatOpenRouter)
        assert llm.model_name == AUX_MODEL_NAME
        assert llm.max_tokens == HELPER_MAX_OUTPUT_TOKENS
        # stream_usage only attaches usage to a STREAM; without streaming it is inert.
        assert llm.streaming is True
        assert llm.stream_usage is True
        assert llm.reasoning is None

    @pytest.mark.usefixtures("openrouter")
    def test_the_cap_is_a_copy_so_the_shared_client_keeps_the_full_reservation(self) -> None:
        resolve_model()

        assert (
            _build_default_llm(DEFAULT_LLM_TEMPERATURE, api_key="or-key").max_tokens
            == OPENROUTER_MAX_OUTPUT_TOKENS
        )

    @pytest.mark.usefixtures("openrouter")
    def test_one_client_is_built_per_temperature(self) -> None:
        with patch(f"{_CLIENT}.ChatOpenRouter", side_effect=lambda **_: MagicMock()) as built:
            resolve_model()
            resolve_model()
            resolve_model(temperature=0.7)

        assert built.call_count == 2
        assert built.call_args.kwargs["temperature"] == 0.7

    @pytest.mark.usefixtures("openrouter")
    def test_the_judge_runs_its_own_model_with_its_fallbacks_primary_first(self) -> None:
        llm = resolve_model(ModelUse.JUDGE)

        assert isinstance(llm, ChatOpenRouter)
        assert llm.model_name == HIL_JUDGE_MODEL_NAME
        assert llm.max_tokens == HELPER_MAX_OUTPUT_TOKENS
        assert llm.model_kwargs["models"] == [HIL_JUDGE_MODEL_NAME, *HIL_JUDGE_FALLBACK_MODEL_NAMES]

    @pytest.mark.usefixtures("openrouter")
    def test_the_judge_samples_at_the_callers_temperature_and_reasoning(self) -> None:
        """A judge asked for a cold, reasoning-off verdict must not silently run at the lane defaults."""
        llm = resolve_model(ModelUse.JUDGE, temperature=0.2, reasoning=ReasoningLevel.OFF)

        assert isinstance(llm, ChatOpenRouter)
        assert llm.temperature == 0.2
        assert llm.reasoning == {"effort": "none"}

    @pytest.mark.usefixtures("openrouter")
    def test_a_model_with_no_routing_entry_is_sent_no_provider_block(self) -> None:
        """A routing pin on a model its providers do not serve fails every call."""
        assert HIL_JUDGE_MODEL_NAME not in OPENROUTER_PROVIDER_ROUTING

        llm = resolve_model(ModelUse.JUDGE)

        assert isinstance(llm, ChatOpenRouter)
        assert "provider" not in llm.model_kwargs

    @pytest.mark.usefixtures("openrouter")
    def test_a_model_with_a_routing_entry_is_sent_its_own_provider_block(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routing: OpenRouterModelKwargs = {"provider": {"only": ["google-ai-studio"]}}
        monkeypatch.setitem(OPENROUTER_PROVIDER_ROUTING, HIL_JUDGE_MODEL_NAME, routing)

        llm = resolve_model(ModelUse.JUDGE)

        assert isinstance(llm, ChatOpenRouter)
        assert llm.model_kwargs["provider"] == {"only": ["google-ai-studio"]}
        assert llm.model_kwargs["models"] == [HIL_JUDGE_MODEL_NAME, *HIL_JUDGE_FALLBACK_MODEL_NAMES]
        default = resolve_model()
        assert isinstance(default, ChatOpenRouter)
        assert "provider" not in default.model_kwargs

    @pytest.mark.parametrize(
        ("level", "sent"),
        [(ReasoningLevel.OFF, {"effort": "none"}), (ReasoningLevel.LIGHT, {"effort": "minimal"})],
    )
    @pytest.mark.usefixtures("openrouter")
    def test_a_reasoning_level_becomes_openrouters_reasoning_object(
        self, level: ReasoningLevel, sent: dict[str, str]
    ) -> None:
        llm = resolve_model(reasoning=level)

        assert isinstance(llm, ChatOpenRouter)
        assert llm.reasoning == sent

    @pytest.mark.parametrize(
        ("use", "model"),
        [(ModelUse.MEMORY, MEMORY_MODEL_NAME), (ModelUse.VISION, VISION_MODEL_NAME)],
    )
    def test_memory_and_vision_run_direct_gemini(
        self, monkeypatch: pytest.MonkeyPatch, openrouter: None, use: ModelUse, model: str
    ) -> None:
        monkeypatch.setattr(settings, "GOOGLE_API_KEY", "g-key")

        llm = resolve_model(use)

        assert isinstance(llm, ChatGoogleGenerativeAI)
        assert llm.model == model

    @pytest.mark.parametrize(
        ("use", "provider"),
        [
            (ModelUse.HELPER, "openrouter"),
            (ModelUse.JUDGE, "openrouter"),
            (ModelUse.MEMORY, "gemini"),
            (ModelUse.VISION, "gemini"),
        ],
    )
    def test_a_missing_key_raises_naming_the_lane_and_the_provider_that_fixes_it(
        self, monkeypatch: pytest.MonkeyPatch, openrouter: None, use: ModelUse, provider: str
    ) -> None:
        """Callers only log this: the line itself has to tell the operator which lane is down and what to configure."""
        monkeypatch.setattr(settings, "ENV", "production")
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
        monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)

        with pytest.raises(LLMNotConfiguredError) as raised:
            resolve_model(use)

        assert f"serve {use.value} calls. Configure {provider} " in str(raised.value)

    @pytest.mark.parametrize("use", list(ModelUse))
    def test_sim_mode_serves_every_use_from_the_stub(
        self, monkeypatch: pytest.MonkeyPatch, use: ModelUse
    ) -> None:
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", True)

        with patch(f"{_CLIENT}._sim_llm") as sim:
            assert resolve_model(use, temperature=0.3) is sim.return_value
        sim.assert_called_once_with(0.3)


# ---------------------------------------------------------------------------
# ainvoke_llm — the single LLM invocation primitive (retry + fallback)
# ---------------------------------------------------------------------------


def _llm_call_counts(provider: str) -> dict[str, float]:
    return {
        outcome: REGISTRY.get_sample_value(
            "gaia_llm_call_total", {"provider": provider, "outcome": outcome}
        )
        or 0.0
        for outcome in ("ok", "rate_limited", "failed")
    }


class TestAinvokeLlm:
    @staticmethod
    def _runnable(side_effect: Any = None, result: Any = None) -> NonCallableMagicMock:
        # NonCallable because real Runnables aren't callable — ainvoke_llm treats a
        # callable fallback as a lazy factory.
        runnable = NonCallableMagicMock()
        runnable.ainvoke = AsyncMock(side_effect=side_effect, return_value=result)
        return runnable

    async def test_primary_success(self) -> None:
        primary = self._runnable(result=AIMessage(content="ok"))
        result = await ainvoke_llm(primary, [HumanMessage(content="hi")])
        assert isinstance(result, AIMessage)
        assert result.content == "ok"

    @staticmethod
    def _count(metric: str, **labels: str) -> float:
        return REGISTRY.get_sample_value(metric, labels) or 0.0

    @staticmethod
    def _on(provider: str) -> RunnableConfig:
        return {"configurable": {"provider": provider}}

    async def test_a_returned_call_counts_ok_for_its_lane_provider(self) -> None:
        labels = {"provider": "gemini", "outcome": "ok"}
        before = self._count("gaia_llm_call_total", **labels)

        await ainvoke_llm(
            self._runnable(result=AIMessage(content="ok")),
            [HumanMessage(content="hi")],
            config=self._on("gemini"),
        )

        assert self._count("gaia_llm_call_total", **labels) == before + 1

    async def test_a_recovered_fallback_counts_the_failed_call_and_the_recovery(self) -> None:
        call = {"provider": "openrouter", "outcome": "failed"}
        calls, recovered = (
            self._count("gaia_llm_call_total", **call),
            self._count("gaia_llm_fallback_total", outcome="recovered"),
        )

        await ainvoke_llm(
            self._runnable(side_effect=ConnectionError("provider down")),
            [HumanMessage(content="hi")],
            fallback=self._runnable(result=AIMessage(content="fallback-ok")),
            config=self._on("openrouter"),
        )

        assert self._count("gaia_llm_call_total", **call) == calls + 1
        assert self._count("gaia_llm_fallback_total", outcome="recovered") == recovered + 1

    async def test_a_fallback_that_fails_too_counts_exhausted(self) -> None:
        before = self._count("gaia_llm_fallback_total", outcome="exhausted")

        with pytest.raises(ConnectionError):
            await ainvoke_llm(
                self._runnable(side_effect=ConnectionError("provider down")),
                [HumanMessage(content="hi")],
                fallback=self._runnable(side_effect=ConnectionError("also down")),
            )

        assert self._count("gaia_llm_fallback_total", outcome="exhausted") == before + 1

    async def test_a_call_with_no_fallback_to_try_counts_exhausted(self) -> None:
        before = self._count("gaia_llm_fallback_total", outcome="exhausted")

        with pytest.raises(ConnectionError):
            await ainvoke_llm(
                self._runnable(side_effect=ConnectionError("provider down")),
                [HumanMessage(content="hi")],
            )

        assert self._count("gaia_llm_fallback_total", outcome="exhausted") == before + 1

    async def test_a_rate_limited_call_is_counted_apart_from_other_failures(self) -> None:
        rate_limited = _openrouter_429()
        labels = {"provider": "openrouter", "outcome": "rate_limited"}
        before = self._count("gaia_llm_call_total", **labels)

        with pytest.raises(TooManyRequestsResponseError):
            await ainvoke_llm(
                self._runnable(side_effect=rate_limited),
                [HumanMessage(content="hi")],
                config=self._on("openrouter"),
            )

        assert self._count("gaia_llm_call_total", **labels) == before + 1

    async def test_a_call_with_no_lane_counts_for_the_provider_its_client_talks_to(self) -> None:
        primary = NonCallableMagicMock(spec=ChatOpenRouter)
        primary.ainvoke = AsyncMock(return_value=AIMessage(content="ok"))
        labels = {"provider": "openrouter", "outcome": "ok"}
        before = self._count("gaia_llm_call_total", **labels)

        await ainvoke_llm(primary, [HumanMessage(content="hi")])

        assert self._count("gaia_llm_call_total", **labels) == before + 1

    async def test_a_bug_in_the_call_is_not_counted_as_a_provider_failure(self) -> None:
        before = _llm_call_counts("gemini")

        with pytest.raises(ValueError, match="bug"):
            await ainvoke_llm(
                self._runnable(side_effect=ValueError("bug")),
                [HumanMessage(content="hi")],
                config=self._on("gemini"),
            )

        assert _llm_call_counts("gemini") == before

    async def test_a_deadline_during_the_fallback_does_not_count_the_failed_call_twice(
        self,
    ) -> None:
        before = _llm_call_counts("gemini")

        with pytest.raises(TimeoutError):
            await ainvoke_llm(
                self._runnable(side_effect=ConnectionError("provider down")),
                [HumanMessage(content="hi")],
                fallback=self._runnable(side_effect=never),
                config=self._on("gemini"),
                options=LLMInvokeOptions(timeout=0.05, meter_auxiliary=False),
            )

        assert _llm_call_counts("gemini") == {**before, "failed": before["failed"] + 1}

    @patch("app.agents.llm.client.log")
    async def test_falls_back_to_default_on_provider_error(self, mock_log: MagicMock) -> None:
        primary = self._runnable(side_effect=ConnectionError("provider down"))
        fallback = self._runnable(
            side_effect=[ConnectionError("blip"), AIMessage(content="fallback-ok")]
        )

        result = await ainvoke_llm(primary, [HumanMessage(content="hi")], fallback=fallback)

        assert isinstance(result, AIMessage)
        assert result.content == "fallback-ok"
        # The fallback path is retried too.
        assert fallback.ainvoke.await_count == 2

    @pytest.mark.regression
    @patch("app.agents.llm.client.log")
    async def test_a_malformed_structured_reply_reaches_the_fallback_lane(
        self, mock_log: MagicMock
    ) -> None:
        """A prose reply crosses lanes: the fallback's JSON mode cannot answer in prose."""
        primary = self._runnable(
            side_effect=MalformedStructuredOutputError(
                "EpisodeSummary: reply made no EpisodeSummary tool call",
                llm_output="Routine inbox sweeps, nothing worth summarizing.",
            )
        )
        fallback = self._runnable(result={"summary": "a real summary"})

        result = await ainvoke_llm(primary, [HumanMessage(content="hi")], fallback=fallback)

        assert result == {"summary": "a real summary"}
        fallback.ainvoke.assert_awaited_once()

    @patch("app.agents.llm.client.log")
    async def test_fallback_factory_called_lazily(self, mock_log: MagicMock) -> None:
        fallback = self._runnable(result=AIMessage(content="fallback-ok"))
        factory = MagicMock(return_value=fallback)

        ok_primary = self._runnable(result=AIMessage(content="ok"))
        answered = await ainvoke_llm(ok_primary, [HumanMessage(content="hi")], fallback=factory)
        assert isinstance(answered, AIMessage)
        assert answered.content == "ok"
        factory.assert_not_called()

        failing_primary = self._runnable(side_effect=ConnectionError("provider down"))
        result = await ainvoke_llm(failing_primary, [HumanMessage(content="hi")], fallback=factory)
        assert isinstance(result, AIMessage)
        assert result.content == "fallback-ok"
        factory.assert_called_once()

    async def test_fallback_factory_returning_none_reraises(self) -> None:
        primary = self._runnable(side_effect=ConnectionError("provider down"))
        with pytest.raises(ConnectionError):
            await ainvoke_llm(primary, [HumanMessage(content="hi")], fallback=lambda: None)

    async def test_reraises_provider_error_when_no_fallback(self) -> None:
        primary = self._runnable(side_effect=ConnectionError("provider down"))
        with pytest.raises(ConnectionError):
            await ainvoke_llm(primary, [HumanMessage(content="hi")])

    async def test_max_attempts_bounds_the_primary_retry(self) -> None:
        """max_attempts must reach the primary's retry wrapper, or a caller asking for one attempt silently gets the default three with backoff."""
        attempts = 0

        def _always_fails(_: Any) -> AIMessage:
            nonlocal attempts
            attempts += 1
            raise ConnectionError("provider down")

        with pytest.raises(ConnectionError):
            await ainvoke_llm(
                RunnableLambda(_always_fails),
                [HumanMessage(content="hi")],
                options=LLMInvokeOptions(max_attempts=1),
            )

        assert attempts == 1

    async def test_programming_error_propagates_not_downgraded(self) -> None:
        primary = self._runnable(side_effect=ValueError("a real bug"))
        fallback = self._runnable(result=AIMessage(content="must-not-be-used"))

        with pytest.raises(ValueError):
            await ainvoke_llm(primary, [HumanMessage(content="hi")], fallback=fallback)
        fallback.ainvoke.assert_not_called()

    async def test_attaches_usage_handler_by_default(self) -> None:
        primary = self._runnable(result=AIMessage(content="ok"))
        await ainvoke_llm(primary, [HumanMessage(content="hi")], config=RunnableConfig())
        handlers = _handlers(primary.ainvoke.call_args.kwargs["config"])
        assert any(isinstance(handler, UsageMetadataCallbackHandler) for handler in handlers)

    async def test_graph_calls_skip_auxiliary_metering(self) -> None:
        # The agent graph is metered by LLMAccountingMiddleware; attaching the
        # usage handler here too booked every graph call a second time.
        primary = self._runnable(result=AIMessage(content="ok"))
        await ainvoke_llm(
            primary,
            [HumanMessage(content="hi")],
            config=RunnableConfig(),
            options=LLMInvokeOptions(meter_auxiliary=False),
        )
        handlers = _handlers(primary.ainvoke.call_args.kwargs["config"])
        assert not any(isinstance(handler, UsageMetadataCallbackHandler) for handler in handlers)

    async def test_an_auxiliary_call_is_metered_with_the_runs_own_context(self) -> None:
        """The ledger row for a one-shot helper must name the conversation it ran for, not just a label with no link back to the turn."""
        primary = self._runnable(result=AIMessage(content="ok"))
        config = RunnableConfig(
            configurable={
                "user_id": USER_ID,
                "conversation_id": "conv-1",
                "thread_id": "executor_conv-1",
                "workflow_id": "wf-1",
            }
        )

        with patch(f"{_CLIENT}._record_auxiliary_usage", new_callable=AsyncMock) as record:
            await ainvoke_llm(
                primary, [HumanMessage(content="hi")], config=config, label="memory_extraction"
            )

        context = last_await(record).kwargs["context"]
        assert context.agent_name == "memory_extraction"
        # Never the user's allowance: a memory save is work GAIA chose to do.
        assert context.background is True
        assert context.charge_to_budget is False
        assert context.conversation_id == "conv-1"
        assert context.thread_id == "executor_conv-1"
        assert context.workflow_id == "wf-1"

    async def test_an_auxiliary_calls_wall_time_is_reported_in_milliseconds(self) -> None:
        """Measured around the whole retry/fallback chain with a pinned clock: 499.4 ms rounds to 499 whole milliseconds, where a scale error of even a tenth of a percent would read 500."""
        primary = self._runnable(result=AIMessage(content="ok"))
        clock = iter([100.0])

        def _monotonic() -> float:
            # First read is the start; every later read is the finish, so an
            # extra clock read inside the retry wrapper cannot shift the result.
            return next(clock, 100.4994)

        with (
            patch(f"{_CLIENT}._record_auxiliary_usage", new_callable=AsyncMock) as record,
            patch.object(time, "monotonic", _monotonic),
        ):
            await ainvoke_llm(primary, [HumanMessage(content="hi")], config=RunnableConfig())

        assert last_await(record).kwargs["context"].duration_ms == 499

    async def test_an_auxiliary_call_with_a_bare_config_attributes_nothing_it_lacks(self) -> None:
        """Most one-shots run outside any conversation; their ledger rows say so rather than inheriting whichever ids happened to be around."""
        primary = self._runnable(result=AIMessage(content="ok"))

        with patch(f"{_CLIENT}._record_auxiliary_usage", new_callable=AsyncMock) as record:
            await ainvoke_llm(primary, [HumanMessage(content="hi")], config=RunnableConfig())

        context = last_await(record).kwargs["context"]
        assert context.conversation_id is None
        assert context.thread_id is None
        assert context.workflow_id is None
        # Background work nobody typed a message for: "system", per the rule.
        # It used to come out null, which is neither answer the rule promises.
        assert context.channel == "system"


class TestOneInvocationPerCall:
    """ainvoke_llm sends a graph call to the provider EXACTLY once, regardless of cache temperature.

    A cold read used to trigger a second, byte-identical invocation whose answer
    was thrown away — a cache-warming re-send. Measured over 2026-08-16..29 it
    cost 3,614 extra calls and $34.55, ~20% of all LLM spend, to warm a chain
    the router then scattered off anyway (49 of 114 threads were served by more
    than one provider). Pinning the provider is what keeps the chain warm now,
    so the re-send is pure waste and the number of invocations is the contract.
    """

    @staticmethod
    def _cold_primary() -> NonCallableMagicMock:
        runnable = NonCallableMagicMock()
        runnable.ainvoke = AsyncMock(
            return_value=AIMessage(
                content="cold",
                response_metadata={"model_name": "served/model"},
                usage_metadata={
                    "input_tokens": 10_000,
                    "output_tokens": 5,
                    "total_tokens": 10_005,
                    "input_token_details": {"cache_read": 0},
                },
            )
        )
        return runnable

    @pytest.mark.regression
    async def test_a_cold_graph_call_is_sent_once(self) -> None:
        primary = self._cold_primary()

        result = await ainvoke_llm(
            primary,
            [HumanMessage(content="hi")],
            config=RunnableConfig(
                configurable={"user_id": USER_ID, "provider": "openrouter", "root_request_id": "r1"}
            ),
            label="comms_agent",
            options=LLMInvokeOptions(meter_auxiliary=False),
        )

        assert primary.ainvoke.await_count == 1
        assert isinstance(result, AIMessage)
        assert result.content == "cold"


class TestEveryProviderIsSentAToolValidTranscript:
    """A thread whose tool result drifted from its call still reaches every provider in a valid shape."""

    @staticmethod
    def _strict_provider(sent: list[list[AnyMessage]]) -> RunnableLambda:
        """Reject, like OpenAI and Anthropic, a tool call not answered in the messages right after it."""

        def check(messages: list[AnyMessage]) -> AIMessage:
            sent.append(messages)
            for index, message in enumerate(messages):
                if isinstance(message, ToolMessage):
                    before = messages[index - 1] if index else None
                    if not isinstance(before, AIMessage | ToolMessage):
                        raise ValueError(f"tool result {message.tool_call_id} follows no tool call")
                if not isinstance(message, AIMessage) or not message.tool_calls:
                    continue
                answers = []
                for follower in messages[index + 1 :]:
                    if not isinstance(follower, ToolMessage):
                        break
                    answers.append(follower.tool_call_id)
                calls = [call["id"] for call in message.tool_calls]
                if answers != calls:
                    raise ValueError(f"tool_call_ids did not have response messages: {calls}")
            return AIMessage(content="ok")

        return RunnableLambda(check)

    @staticmethod
    def _drifted_thread() -> list[AnyMessage]:
        """Build the executor thread of the 2026-11-26 failure: a backfilled result after later turns."""
        call = {"id": "call_e260", "name": "web_search", "args": {"q": "x"}}
        return [
            HumanMessage(content="research"),
            AIMessage(content="", tool_calls=[call]),
            HumanMessage(content="add a todo"),
            AIMessage(content="todo added"),
            HumanMessage(content="and now?"),
            ToolMessage(content="[did not finish]", tool_call_id="call_e260", status="error"),
        ]

    @pytest.mark.regression
    async def test_the_fallback_after_a_rate_limit_is_sent_each_result_beside_its_call(
        self,
    ) -> None:
        sent: list[list[AnyMessage]] = []
        primary = NonCallableMagicMock()
        primary.with_retry = MagicMock(return_value=primary)
        primary.ainvoke = AsyncMock(side_effect=ConnectionError("429 from Workers AI"))

        reply = await ainvoke_llm(
            primary, self._drifted_thread(), fallback=self._strict_provider(sent)
        )

        assert isinstance(reply, AIMessage)
        assert reply.content == "ok"
        assert [type(m).__name__ for m in sent[0]] == [
            "HumanMessage",
            "AIMessage",
            "ToolMessage",
            "HumanMessage",
            "AIMessage",
            "HumanMessage",
        ]

    @pytest.mark.regression
    def test_the_sync_call_is_sent_each_result_beside_its_call(self) -> None:
        sent: list[list[AnyMessage]] = []

        reply = invoke_llm(self._strict_provider(sent), self._drifted_thread())

        assert isinstance(reply, AIMessage)
        assert reply.content == "ok"
        assert isinstance(sent[0][2], ToolMessage)


class TestFallbackHandover:
    """What the fallback is handed when the primary fails: sticky session, messages, metered config, and a stamp marking it fell back."""

    @staticmethod
    def _bindable_runnable(result: Any) -> NonCallableMagicMock:
        """Build a fallback double that reports as OpenRouter-wire.

        spec makes it a RunnableBinding wrapping a real ChatOpenRouter, so the
        walk that binds session_id sees the same branch production does — a
        bare mock has no wrapper chain to walk.
        """
        runnable = NonCallableMagicMock(spec=RunnableBinding)
        runnable.bound = ChatOpenRouter(model="m", api_key=SecretStr("k"))
        runnable.bind = MagicMock(return_value=runnable)
        runnable.ainvoke = AsyncMock(return_value=result)
        return runnable

    @patch("app.agents.llm.client.log")
    async def test_the_fallback_inherits_the_conversation_sticky_session(
        self, mock_log: MagicMock
    ) -> None:
        """The sticky key must be bound on the runnable, not left in config — a config-carried session_id is dropped before the wire."""
        primary = TestAinvokeLlm._runnable(side_effect=ConnectionError("provider down"))
        fallback = self._bindable_runnable(AIMessage(content="fallback-ok"))
        config = RunnableConfig(configurable={"user_id": USER_ID, "session_id": "conv-1"})
        messages = [HumanMessage(content="hi")]

        result = await ainvoke_llm(primary, messages, config=config, fallback=fallback)

        assert isinstance(result, AIMessage)
        assert result.content == "fallback-ok"
        # Suffixed: this call is auxiliary (meter_auxiliary defaults True), and an
        # aux request must keep its own sticky session on the fallback too — the
        # conversation's key would re-pin its provider from a background call.
        assert fallback.bind.call_args.kwargs == {"session_id": "conv-1-aux"}
        assert fallback.ainvoke.call_args.args[0] == messages
        forwarded = fallback.ainvoke.call_args.kwargs["config"]
        assert forwarded["configurable"]["session_id"] == "conv-1"
        # The auxiliary meter rides along on the fallback attempt too — its
        # tokens are as real as the primary's.
        assert any(
            isinstance(handler, UsageMetadataCallbackHandler) for handler in _handlers(forwarded)
        )

    @patch("app.agents.llm.client.log")
    async def test_the_downgrade_warning_names_the_call_that_fell_back(
        self, mock_log: MagicMock
    ) -> None:
        """The warning is the only record of a downgrade; unlabelled it cannot be attributed to a caller."""
        primary = TestAinvokeLlm._runnable(side_effect=ConnectionError("provider down"))
        fallback = self._bindable_runnable(AIMessage(content="fallback-ok"))

        await ainvoke_llm(
            primary,
            [HumanMessage(content="hi")],
            label="the_judge",
            fallback=fallback,
        )

        assert mock_log.warning.call_args.kwargs["llm"] == {
            "label": "the_judge",
            "provider": "unknown",
            "model": "unknown",
            "fell_back": True,
        }
        assert mock_log.warning.call_args.kwargs["error_type"] == "ConnectionError"

    @pytest.mark.regression
    @pytest.mark.parametrize(
        "primary_error",
        [
            MalformedStructuredOutputError(
                f"ConsolidatedDocument: reply made no ConsolidatedDocument tool call (content: {USER_TEXT!r})",
                llm_output=USER_TEXT,
            ),
            _provider_400(),
        ],
        ids=["malformed_structured_reply", "provider_400_echoing_the_request"],
    )
    async def test_the_downgrade_warning_never_carries_the_error_text(
        self, primary_error: Exception
    ) -> None:
        primary = TestAinvokeLlm._runnable(side_effect=primary_error)

        with emitted_log_records() as records:
            await ainvoke_llm(
                primary,
                [HumanMessage(content="hi")],
                label="memory_consolidation",
                fallback=self._bindable_runnable(AIMessage(content="fallback-ok")),
                options=LLMInvokeOptions(max_attempts=1, meter_auxiliary=False),
            )

        assert any("falling back" in record["message"] for record in records)
        assert USER_TEXT not in json.dumps(records)

    @pytest.mark.regression
    async def test_the_downgrade_warning_carries_the_shape_of_the_failure(self) -> None:
        primary = TestAinvokeLlm._runnable(side_effect=_provider_400())
        primary.model_name = "@cf/some/model"

        with emitted_log_records() as records:
            await ainvoke_llm(
                primary,
                [HumanMessage(content="hi")],
                label="memory_consolidation",
                fallback=self._bindable_runnable(AIMessage(content="fallback-ok")),
                config=RunnableConfig(configurable={"provider": "cloudflare"}),
                options=LLMInvokeOptions(max_attempts=1, meter_auxiliary=False),
            )

        (warning,) = [record for record in records if "falling back" in record["message"]]
        shape = ("llm", "error_type", "error_family", "http_status", "provider_code")
        assert {key: warning["extra"].get(key) for key in shape} == {
            "llm": {
                "label": "memory_consolidation",
                "provider": "cloudflare",
                "model": "@cf/some/model",
                "fell_back": True,
            },
            "error_type": "BadRequestError",
            "error_family": "invalid_request",
            "http_status": 400,
            "provider_code": "context_length_exceeded",
        }

    @staticmethod
    def _failing_fallback(error: Exception) -> NonCallableMagicMock:
        fallback = TestFallbackHandover._bindable_runnable(None)
        fallback.ainvoke = AsyncMock(side_effect=error)
        fallback.invoke = MagicMock(side_effect=error)
        return fallback

    @pytest.mark.regression
    async def test_a_call_that_fails_on_the_fallback_too_is_logged_once_by_both_legs_shapes(
        self,
    ) -> None:
        primary = TestAinvokeLlm._runnable(side_effect=_provider_400())
        primary.model_name = "@cf/some/model"
        fallback_error = ConnectionError(f"upstream reset on {USER_TEXT!r}")

        with emitted_log_records() as records, pytest.raises(ConnectionError):
            await ainvoke_llm(
                primary,
                [HumanMessage(content="hi")],
                label="memory_consolidation",
                fallback=self._failing_fallback(fallback_error),
                config=RunnableConfig(configurable={"provider": "cloudflare"}),
                options=LLMInvokeOptions(max_attempts=1, meter_auxiliary=False),
            )

        (exhausted,) = [r for r in records if "failed on the fallback too" in r["message"]]
        assert exhausted["level"]["name"] == "WARNING"
        shape = (
            "llm",
            "primary_failure",
            "error_type",
            "error_family",
            "http_status",
            "provider_code",
        )
        assert {key: exhausted["extra"].get(key) for key in shape} == {
            "llm": {
                "label": "memory_consolidation",
                "provider": "cloudflare",
                "model": "@cf/some/model",
                "fell_back": True,
                "fallback_provider": "openrouter",
                "fallback_model": "m",
            },
            "primary_failure": {
                "error_type": "BadRequestError",
                "error_family": "invalid_request",
                "http_status": 400,
                "provider_code": "context_length_exceeded",
            },
            "error_type": "ConnectionError",
            "error_family": "provider_unavailable",
            "http_status": None,
            "provider_code": None,
        }
        assert USER_TEXT not in json.dumps(records)

    @pytest.mark.regression
    async def test_a_failed_call_with_no_fallback_to_try_is_logged_once_by_its_shape(
        self,
    ) -> None:
        primary = TestAinvokeLlm._runnable(side_effect=_provider_400())
        primary.model_name = "@cf/some/model"

        with emitted_log_records() as records, pytest.raises(BadRequestError):
            await ainvoke_llm(
                primary,
                [HumanMessage(content="hi")],
                label="memory_consolidation",
                config=RunnableConfig(configurable={"provider": "cloudflare"}),
                options=LLMInvokeOptions(max_attempts=1, meter_auxiliary=False),
            )

        (exhausted,) = [r for r in records if "no fallback to try" in r["message"]]
        assert exhausted["level"]["name"] == "WARNING"
        shape = ("llm", "error_type", "error_family", "http_status", "provider_code")
        assert {key: exhausted["extra"].get(key) for key in shape} == {
            "llm": {
                "label": "memory_consolidation",
                "provider": "cloudflare",
                "model": "@cf/some/model",
                "fell_back": False,
            },
            "error_type": "BadRequestError",
            "error_family": "invalid_request",
            "http_status": 400,
            "provider_code": "context_length_exceeded",
        }
        assert USER_TEXT not in json.dumps(records)

    @pytest.mark.regression
    def test_a_sync_call_that_fails_on_the_fallback_too_is_logged_by_both_legs_shapes(
        self,
    ) -> None:
        primary = TestTheSyncFallback._failing_primary()
        primary.model_name = "@cf/some/model"
        fallback_error = ConnectionError(f"upstream reset on {USER_TEXT!r}")

        with emitted_log_records() as records, pytest.raises(ConnectionError):
            invoke_llm(
                primary,
                "hi",
                label="memory_extraction",
                fallback=self._failing_fallback(fallback_error),
                config=RunnableConfig(configurable={"provider": "cloudflare"}),
                options=LLMInvokeOptions(max_attempts=1),
            )

        (exhausted,) = [r for r in records if "failed on the fallback too" in r["message"]]
        assert exhausted["extra"]["llm"] == {
            "label": "memory_extraction",
            "provider": "cloudflare",
            "model": "@cf/some/model",
            "fell_back": True,
            "fallback_provider": "openrouter",
            "fallback_model": "m",
        }
        assert exhausted["extra"]["primary_failure"]["error_type"] == "ConnectionError"
        assert USER_TEXT not in json.dumps(records)

    async def test_the_exhausted_line_names_a_fallback_behind_the_real_retry_wrapper(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression for #1947 review: the retry wrapper hid the fallback's client, so both read unknown."""
        monkeypatch.setattr(
            ChatOpenRouter, "ainvoke", AsyncMock(side_effect=ConnectionError("also down"))
        )
        fallback = ChatOpenRouter(model="fallback-model", api_key=SecretStr("k"))

        with emitted_log_records() as records, pytest.raises(ConnectionError):
            await ainvoke_llm(
                TestAinvokeLlm._runnable(side_effect=_provider_400()),
                [HumanMessage(content="hi")],
                fallback=fallback,
                options=LLMInvokeOptions(max_attempts=1, meter_auxiliary=False),
            )

        (exhausted,) = [r for r in records if "failed on the fallback too" in r["message"]]
        named = exhausted["extra"]["llm"]
        assert (named["fallback_provider"], named["fallback_model"]) == (
            "openrouter",
            "fallback-model",
        )

    async def test_the_exhausted_line_names_the_lane_and_model_the_fallback_ran_as(self) -> None:
        """The fallback runs under its own config and is stamped with its lane's model: the line says the same."""
        with emitted_log_records() as records, pytest.raises(ConnectionError):
            await ainvoke_llm(
                TestAinvokeLlm._runnable(side_effect=_provider_400()),
                [HumanMessage(content="hi")],
                fallback=self._failing_fallback(ConnectionError("also down")),
                options=LLMInvokeOptions(
                    max_attempts=1,
                    meter_auxiliary=False,
                    fallback_config=RunnableConfig(configurable={"provider": "gemini"}),
                    fallback_model="gemini-lane-model",
                ),
            )

        (exhausted,) = [r for r in records if "failed on the fallback too" in r["message"]]
        named = exhausted["extra"]["llm"]
        assert (named["fallback_provider"], named["fallback_model"]) == (
            "gemini",
            "gemini-lane-model",
        )

    def test_the_sync_exhausted_line_names_the_lane_and_model_the_fallback_ran_as(self) -> None:
        with emitted_log_records() as records, pytest.raises(ConnectionError):
            invoke_llm(
                TestTheSyncFallback._failing_primary(),
                "hi",
                fallback=self._failing_fallback(ConnectionError("also down")),
                options=LLMInvokeOptions(
                    max_attempts=1,
                    fallback_config=RunnableConfig(configurable={"provider": "gemini"}),
                    fallback_model="gemini-lane-model",
                ),
            )

        (exhausted,) = [r for r in records if "failed on the fallback too" in r["message"]]
        named = exhausted["extra"]["llm"]
        assert (named["fallback_provider"], named["fallback_model"]) == (
            "gemini",
            "gemini-lane-model",
        )

    async def test_a_fallback_that_recovers_the_call_logs_no_exhausted_line(self) -> None:
        primary = TestAinvokeLlm._runnable(side_effect=_provider_400())

        with emitted_log_records() as records:
            await ainvoke_llm(
                primary,
                [HumanMessage(content="hi")],
                fallback=self._bindable_runnable(AIMessage(content="fallback-ok")),
                options=LLMInvokeOptions(max_attempts=1, meter_auxiliary=False),
            )

        assert [r["level"]["name"] for r in records if "llm call failed" in r["message"]] == [
            "WARNING"
        ]

    @pytest.mark.regression
    async def test_a_failed_calls_unattributed_spend_warning_never_carries_the_error_text(
        self,
    ) -> None:
        """The warning fires while the call's error is propagating, and the log facade stamps an in-flight exception's text unless told its type."""

        async def _burn_tokens_then_fail(
            _messages: Any, config: RunnableConfig | None = None
        ) -> AIMessage:
            for handler in _handlers(config):
                if isinstance(handler, UsageMetadataCallbackHandler):
                    handler.usage_metadata = {
                        "m": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
                    }
            raise _provider_400()

        primary = TestAinvokeLlm._runnable(side_effect=_burn_tokens_then_fail)

        with (
            patch(f"{_CLIENT}.record_llm_call", new=AsyncMock(return_value=0.1)),
            patch(f"{_CLIENT}.record_failed_llm_call", autospec=True),
            emitted_log_records() as records,
            pytest.raises(BadRequestError),
        ):
            await ainvoke_llm(
                primary,
                [HumanMessage(content="hi")],
                config=RunnableConfig(),
                label="memory_consolidation",
                options=LLMInvokeOptions(max_attempts=1),
            )

        (unmetered,) = [record for record in records if "not metered" in record["message"]]
        assert unmetered["extra"]["error_type"] == "BadRequestError"
        assert USER_TEXT not in json.dumps(records)


class _Extracted(BaseModel):
    fact: str


class TestMemoryLaneProviderSelection:
    """The memory pipeline prefers the aux (OpenRouter) lane and keeps direct Gemini as the fallback.

    Measured: Gemini's implicit cache never extends past tools+system into the
    contents (identical 4.6k prompts read exactly 3,064 cached), while the aux
    lane reads 98.1%% cached on the same shape and keeps extending as the
    transcript appends. The per-agent sticky session key now gives Gemini's old
    cache-isolation reason to the aux lane too, so the working-cache lane wins.
    """

    @patch("app.agents.llm.client.settings")
    def test_the_aux_lane_predicate_reads_the_openrouter_key(
        self, mock_settings: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The real predicate body, not a patch of it — the lane choice hangs off this one boolean, so its truth table is contract."""
        from app.agents.llm.client import aux_lane_available

        mock_settings.GAIA_SIM_MODE = False
        mock_settings.deployment = baseline_profile(DeploymentKind.PRODUCTION)
        # Production resolves the key from env alone: a served key, then none.
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "or-key")  # pragma: allowlist secret
        with patch(f"{_CLIENT}.custom_lane_forced", return_value=False):
            assert aux_lane_available() is True

            monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
            assert aux_lane_available() is False

        with patch(f"{_CLIENT}.custom_lane_forced", return_value=True):
            assert aux_lane_available() is True

        mock_settings.GAIA_SIM_MODE = True
        assert aux_lane_available() is True

    @patch("app.agents.llm.client.one_shot_route", return_value=("cloudflare", "m"))
    @patch("app.agents.llm.client._structured_runnable")
    @patch("app.agents.llm.client.ainvoke_llm", new_callable=AsyncMock)
    @patch("app.agents.llm.client.resolve_model")
    @patch("app.agents.llm.client.memory_lane_available", return_value=True)
    @patch("app.agents.llm.client.aux_lane_available", create=True, return_value=True)
    async def test_the_aux_lane_is_preferred_and_carries_a_gemini_fallback(
        self,
        mock_aux_available: MagicMock,
        mock_available: MagicMock,
        mock_memory_llm: MagicMock,
        mock_ainvoke: AsyncMock,
        mock_aux_runnable: MagicMock,
        mock_route: MagicMock,
    ) -> None:
        mock_ainvoke.return_value = _Extracted(fact="from-aux")
        config = RunnableConfig(configurable={"user_id": USER_ID})

        options = StructuredCallOptions(temperature=0.4, timeout=9.0, max_attempts=1)

        result = await ainvoke_structured_gemini(
            _Extracted, "transcript", label="memory:extract", config=config, options=options
        )

        assert result.fact == "from-aux"
        # The handover is the whole call, not just the runnable: a dropped
        # argument here silently re-defaults it on the lane that actually runs.
        assert last_await(mock_ainvoke).args == (mock_aux_runnable.return_value, "transcript")
        assert mock_aux_runnable.call_args.args == (_Extracted, config, options)
        kwargs = dict(last_await(mock_ainvoke).kwargs)
        fallback = kwargs.pop("fallback")
        assert kwargs == {
            "config": config,
            "label": "memory:extract",
            "options": LLMInvokeOptions(timeout=9.0, max_attempts=1),
        }
        # An aux outage has somewhere to go: the fallback factory builds the
        # Gemini structured runnable with this call's schema and temperature.
        mock_memory_llm.assert_not_called()
        assert fallback() is mock_memory_llm.return_value.with_structured_output.return_value
        assert mock_memory_llm.call_args.args == (ModelUse.MEMORY,)
        assert mock_memory_llm.call_args.kwargs["temperature"] == 0.4
        assert mock_memory_llm.call_args.kwargs["exclude"] == "cloudflare"
        assert mock_available.call_args.args == ("cloudflare",)
        assert mock_route.call_args.args == (ModelUse.HELPER,)
        assert mock_memory_llm.return_value.with_structured_output.call_args.args[0] is _Extracted

    @patch("app.agents.llm.client._structured_runnable")
    @patch("app.agents.llm.client.ainvoke_llm", new_callable=AsyncMock)
    @patch("app.agents.llm.client.memory_lane_available", return_value=False)
    @patch("app.agents.llm.client.aux_lane_available", create=True, return_value=True)
    async def test_no_gemini_at_all_means_aux_with_no_fallback(
        self,
        mock_aux_available: MagicMock,
        mock_available: MagicMock,
        mock_ainvoke: AsyncMock,
        mock_aux_runnable: MagicMock,
    ) -> None:
        mock_ainvoke.return_value = _Extracted(fact="from-aux")

        result = await ainvoke_structured_gemini(_Extracted, "transcript", label="memory:extract")

        assert result.fact == "from-aux"
        assert last_await(mock_ainvoke).kwargs["fallback"] is None

    @patch("app.agents.llm.client.ainvoke_llm", new_callable=AsyncMock)
    @patch("app.agents.llm.client.resolve_model")
    @patch("app.agents.llm.client.memory_lane_available", return_value=True)
    @patch("app.agents.llm.client.aux_lane_available", create=True, return_value=False)
    async def test_without_the_aux_lane_gemini_still_serves_alone(
        self,
        mock_aux_available: MagicMock,
        mock_available: MagicMock,
        mock_memory_llm: MagicMock,
        mock_ainvoke: AsyncMock,
    ) -> None:
        mock_ainvoke.return_value = _Extracted(fact="from-gemini")
        structured = mock_memory_llm.return_value.with_structured_output.return_value
        config = RunnableConfig(configurable={"user_id": USER_ID})

        result = await ainvoke_structured_gemini(
            _Extracted,
            "transcript",
            label="memory:extract",
            config=config,
            options=StructuredCallOptions(temperature=0.4, timeout=9.0),
        )

        assert result.fact == "from-gemini"
        # The handover is the whole call: a dropped argument silently
        # re-defaults it on the lane that actually runs.
        assert mock_memory_llm.call_args.kwargs["temperature"] == 0.4
        assert mock_memory_llm.return_value.with_structured_output.call_args.args[0] is _Extracted
        assert last_await(mock_ainvoke).args == (structured, "transcript")
        assert last_await(mock_ainvoke).kwargs == {
            "config": config,
            "label": "memory:extract",
            "options": LLMInvokeOptions(timeout=9.0),
        }

    @patch("app.agents.llm.client.ainvoke_structured", new_callable=AsyncMock)
    @patch("app.agents.llm.client.resolve_model")
    @patch("app.agents.llm.client.memory_lane_available", return_value=False)
    @patch("app.agents.llm.client.aux_lane_available", create=True, return_value=False)
    async def test_neither_lane_configured_surfaces_the_canonical_not_configured(
        self,
        mock_aux_available: MagicMock,
        mock_available: MagicMock,
        mock_memory_llm: MagicMock,
        mock_structured: AsyncMock,
    ) -> None:
        """Delegates to ainvoke_structured, whose LLMNotConfiguredError names the fix; extraction's callers catch exactly that type."""
        mock_structured.return_value = _Extracted(fact="delegated")
        config = RunnableConfig(configurable={"user_id": USER_ID})

        result = await ainvoke_structured_gemini(
            _Extracted,
            "transcript",
            label="memory:extract",
            config=config,
            options=StructuredCallOptions(temperature=0.4, timeout=9.0),
        )

        assert result.fact == "delegated"
        mock_memory_llm.assert_not_called()
        # The handover is the whole call: a dropped argument silently
        # re-defaults it on the lane that actually runs.
        assert last_await(mock_structured).args == (_Extracted, "transcript")
        assert last_await(mock_structured).kwargs == {
            "label": "memory:extract",
            "config": config,
            "options": StructuredCallOptions(temperature=0.4, timeout=9.0),
        }

    @patch("app.agents.llm.client._structured_tool_runnable")
    @patch("app.agents.llm.client.resolve_model")
    @patch("app.agents.llm.client.memory_lane_available", return_value=True)
    @patch("app.agents.llm.client.aux_lane_available", create=True, return_value=True)
    async def test_an_aux_outage_is_served_by_gemini(
        self,
        mock_aux_available: MagicMock,
        mock_available: MagicMock,
        mock_memory_llm: MagicMock,
        mock_structured_tool: MagicMock,
    ) -> None:
        failing = NonCallableMagicMock()
        failing.bind = MagicMock(return_value=failing)
        failing.ainvoke = AsyncMock(side_effect=ConnectionError("aux down"))
        mock_structured_tool.return_value = failing

        gemini = NonCallableMagicMock()
        gemini.ainvoke = AsyncMock(return_value=_Extracted(fact="from-gemini"))
        mock_memory_llm.return_value.with_structured_output.return_value = gemini

        result = await ainvoke_structured_gemini(_Extracted, "transcript", label="memory:extract")

        assert result.fact == "from-gemini"


# ---------------------------------------------------------------------------
# register_llm_providers
# ---------------------------------------------------------------------------


class TestRegisterLlmProviders:
    @patch("app.agents.llm.client.init_custom_llm")
    @patch("app.agents.llm.client.init_openrouter_llm")
    @patch("app.agents.llm.client.init_gemini_llm")
    def test_calls_all_init_functions(
        self,
        mock_gemini: MagicMock,
        mock_openrouter: MagicMock,
        mock_custom: MagicMock,
    ) -> None:
        register_llm_providers()

        mock_gemini.assert_called_once()
        mock_openrouter.assert_called_once()
        # conftest sets ENV=development, where the dev-only custom provider registers.
        mock_custom.assert_called_once()

    @patch("app.agents.llm.client.init_custom_llm")
    @patch("app.agents.llm.client.init_openrouter_llm")
    @patch("app.agents.llm.client.init_gemini_llm")
    def test_custom_not_registered_outside_development(
        self,
        mock_gemini: MagicMock,
        mock_openrouter: MagicMock,
        mock_custom: MagicMock,
    ) -> None:
        with patch("app.agents.llm.client.settings") as mock_settings:
            mock_settings.ENV = "production"
            mock_settings.deployment = baseline_profile(DeploymentKind.PRODUCTION)
            register_llm_providers()

        mock_gemini.assert_called_once()
        mock_openrouter.assert_called_once()
        mock_custom.assert_not_called()


# ---------------------------------------------------------------------------
# Constants sanity checks
# ---------------------------------------------------------------------------


class TestConstants:
    def test_every_chat_provider_has_a_model_profile(self) -> None:
        assert set(LLM_MODEL_PROFILES) == set(LLM_PROVIDER_PRIORITY) == set(LLMProviderName)

    def test_provider_priority_is_ordered(self) -> None:
        assert LLM_PROVIDER_PRIORITY == (
            "openai",
            "openrouter",
            "gemini",
            "ollama",
            "custom",
            "cloudflare",
        )

    def test_retryable_exceptions_contains_expected_types(self) -> None:
        from google.genai.errors import ServerError

        # Gemini 5xx (google-genai SDK) + stdlib transient types must all be
        # retryable. The tuple is provider-agnostic, so it is a superset (also
        # covers the OpenRouter SDK transient errors) — assert containment.
        expected = {ServerError, ConnectionError, TimeoutError}
        assert expected.issubset(set(LLM_RETRYABLE_EXCEPTIONS))

    def test_retryable_exceptions_isinstance_check(self) -> None:
        from google.genai.errors import ServerError

        exc = ServerError(503, {"error": {"message": "overloaded", "status": "UNAVAILABLE"}})
        assert isinstance(exc, LLM_RETRYABLE_EXCEPTIONS)

    def test_gemini_runtime_errors_covered_by_fallback_set(self) -> None:
        # Regression guard: langchain-google-genai wraps 4xx into
        # ChatGoogleGenerativeAIError and lets ServerError (5xx) propagate raw —
        # build the sets from THOSE classes, not the legacy google-api-core ones.
        from google.genai.errors import APIError, ClientError, ServerError
        from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError

        for cls in (ChatGoogleGenerativeAIError, ServerError, ClientError, APIError):
            assert issubclass(cls, LLM_FALLBACK_EXCEPTIONS), cls.__name__

    @pytest.mark.parametrize(
        ("sim_mode", "api_key", "available"),
        [(False, "sk-test", True), (True, None, True), (False, None, False)],
    )
    def test_the_openai_lane_needs_a_key_or_sim_mode(
        self, monkeypatch: pytest.MonkeyPatch, sim_mode: bool, api_key: str | None, available: bool
    ) -> None:
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", sim_mode)
        monkeypatch.setattr(settings, "OPENAI_API_KEY", api_key)

        with patch.dict(resolved_configs, clear=True):
            assert client_module.provider_configured(LLMProviderName.OPENAI) is available

    def test_the_openai_lane_builds_a_tool_capable_luna_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Comms runs on Responses, where a preamble and the final answer arrive apart."""
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
        # langchain drops its own stream_usage default under a base-URL override
        monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example/v1")

        llm = client_module.init_openai_llm().loader_func()

        assert isinstance(llm, RunnableConfigurableFields)
        assert llm.fields == {"model_name": _MODEL_FIELD, "reasoning": _REASONING_FIELD}
        chat = llm.default
        assert isinstance(chat, ChatOpenAIDirect)
        assert chat.reasoning is None
        assert chat.model_name == OPENAI_AGENT_MODEL_NAME
        assert chat.reasoning_effort == COMMS_REASONING_EFFORT == "none"
        assert chat.use_responses_api is True
        assert chat.max_tokens == OPENAI_MAX_OUTPUT_TOKENS
        assert chat.streaming is True
        assert chat.stream_usage is True
        assert chat.max_retries == 0
        assert chat.temperature == DEFAULT_LLM_TEMPERATURE
        assert isinstance(chat.openai_api_key, SecretStr)
        assert chat.openai_api_key.get_secret_value() == "sk-test"  # pragma: allowlist secret
        assert chat.profile == {"max_input_tokens": DEFAULT_MAX_TOKENS}

    def test_openai_transient_errors_are_retried_and_every_openai_error_falls_back(self) -> None:
        """The comms lane runs the OpenAI SDK: without these an OpenAI outage fails the turn with no fallback."""
        request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        rate_limited = RateLimitError(
            "slow down", response=httpx.Response(429, request=request), body=None
        )
        unauthorized = AuthenticationError(
            "bad key", response=httpx.Response(401, request=request), body=None
        )
        disconnected = APIConnectionError(request=request)

        assert isinstance(rate_limited, LLM_RETRYABLE_EXCEPTIONS)
        assert isinstance(disconnected, LLM_RETRYABLE_EXCEPTIONS)
        assert not isinstance(unauthorized, LLM_RETRYABLE_EXCEPTIONS)
        for exc in (rate_limited, unauthorized, disconnected):
            assert isinstance(exc, LLM_FALLBACK_EXCEPTIONS), type(exc).__name__

    def test_an_openai_quota_429_goes_straight_to_fallback_without_retrying(self) -> None:
        """A spent quota cannot recover, so retrying it only delays the fallback."""
        request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        quota_exhausted = RateLimitError(
            "spend limit",
            response=httpx.Response(429, request=request),
            body={"type": "insufficient_quota", "code": "project_spend_limit_exceeded"},
        )
        calls: list[int] = []

        def _call(_: object) -> None:
            calls.append(1)
            raise quota_exhausted

        with pytest.raises(RateLimitError):
            with_llm_retry(RunnableLambda(_call)).invoke("hi")

        assert len(calls) == 1
        assert not isinstance(quota_exhausted, LLM_RETRYABLE_EXCEPTIONS)
        assert isinstance(quota_exhausted, LLM_FALLBACK_EXCEPTIONS)

    def test_a_workers_ai_per_minute_429_keeps_its_retries(self) -> None:
        """Workers AI's body names no error type; its rate limit clears within the minute."""
        request = httpx.Request("POST", "https://api.cloudflare.com/client/v4/accounts/a/ai/v1")
        throttled = RateLimitError(
            "rate limiting",
            response=httpx.Response(429, request=request),
            body={"errors": [{"message": "AiError: rate limiting", "code": 3040}]},
        )

        assert isinstance(throttled, LLM_RETRYABLE_EXCEPTIONS)
        assert not isinstance(ValueError("insufficient_quota"), LLM_RETRYABLE_EXCEPTIONS)

    def test_non_retryable_exception_not_in_tuple(self) -> None:
        assert not isinstance(ValueError("bad"), LLM_RETRYABLE_EXCEPTIONS)
        assert not isinstance(KeyError("missing"), LLM_RETRYABLE_EXCEPTIONS)


# ---------------------------------------------------------------------------
# chatbot (from chatbot.py)
# ---------------------------------------------------------------------------


class TestChatbot:
    @patch("app.agents.llm.chatbot.ainvoke_llm")
    @patch("app.agents.llm.chatbot.resolve_model")
    async def test_chatbot_runs_on_the_helper_model(
        self, mock_get_helper: MagicMock, mock_ainvoke: AsyncMock
    ) -> None:
        mock_model = MagicMock()
        mock_get_helper.return_value = mock_model
        mock_ainvoke.return_value = AIMessage(content="default response")

        messages: list[AnyMessage] = [HumanMessage(content="hello")]
        result = await chatbot(messages, user_id="u1")

        mock_get_helper.assert_called_once()
        mock_ainvoke.assert_called_once_with(
            mock_model, messages, config=metered_config("u1"), label="chatbot"
        )
        assert result["messages"][0].content == "default response"

    @patch("app.agents.llm.chatbot.log")
    @patch("app.agents.llm.chatbot.resolve_model")
    async def test_no_provider_is_raised_not_degraded(
        self, mock_get_helper: MagicMock, mock_log: MagicMock
    ) -> None:
        """Callers own how they degrade; chatbot never invents a friendly placeholder answer, because a swallowed failure reads as a real reply."""
        mock_get_helper.side_effect = LLMNotConfiguredError("no providers")

        with pytest.raises(LLMNotConfiguredError):
            await chatbot([HumanMessage(content="hello")], user_id="u1")
        mock_log.error.assert_called_once()

    @patch("app.agents.llm.chatbot.log")
    @patch("app.agents.llm.chatbot.ainvoke_llm")
    @patch("app.agents.llm.chatbot.resolve_model")
    async def test_provider_error_is_logged_and_reraised(
        self, mock_get_helper: MagicMock, mock_ainvoke: AsyncMock, mock_log: MagicMock
    ) -> None:
        mock_get_helper.return_value = MagicMock()
        mock_ainvoke.side_effect = ConnectionError("provider down")

        with pytest.raises(ConnectionError):
            await chatbot([HumanMessage(content="hello")], user_id="u1")
        mock_log.error.assert_called_once()

    @pytest.mark.regression
    @patch("app.agents.llm.chatbot.ainvoke_llm")
    @patch("app.agents.llm.chatbot.resolve_model")
    async def test_the_failure_log_never_carries_the_error_text(
        self, mock_get_helper: MagicMock, mock_ainvoke: AsyncMock
    ) -> None:
        mock_get_helper.return_value = MagicMock()
        mock_ainvoke.side_effect = _provider_400()

        with emitted_log_records() as records, pytest.raises(BadRequestError):
            await chatbot([HumanMessage(content="hello")], user_id="u1")

        (failure,) = [r for r in records if "chatbot LLM call failed" in r["message"]]
        assert failure["extra"]["http_status"] == 400
        assert USER_TEXT not in json.dumps(records)

    @patch("app.agents.llm.chatbot.log")
    @patch("app.agents.llm.chatbot.ainvoke_llm")
    @patch("app.agents.llm.chatbot.resolve_model")
    async def test_chatbot_programming_bug_propagates_unlogged(
        self, mock_get_helper: MagicMock, mock_ainvoke: AsyncMock, mock_log: MagicMock
    ) -> None:
        # Bare RuntimeError is a programming bug, not an operational failure —
        # it is not caught at all, so it carries no operational error event.
        mock_get_helper.return_value = MagicMock()
        mock_ainvoke.side_effect = RuntimeError("event loop is closed")

        with pytest.raises(RuntimeError, match="event loop is closed"):
            await chatbot([HumanMessage(content="hello")], user_id="u1")
        mock_log.error.assert_not_called()


# ---------------------------------------------------------------------------
# _record_auxiliary_usage
# ---------------------------------------------------------------------------


class TestRecordAuxiliaryUsage:
    """What one-shot helper spend gets booked as.

    ainvoke_structured runs outside the agent graph, so
    LLMAccountingMiddleware never sees it — this is the only place auxiliary
    COGS is recorded. record_llm_call is the persistence seam and is the only
    thing mocked; the real UsageMetadataCallbackHandler carries the usage.
    """

    @pytest.mark.regression
    async def test_a_one_shot_call_emits_exactly_one_completed_event_mirroring_its_ledger_row(
        self,
    ) -> None:
        """The one-shot emitter used to build its own event beside the ledger, without the row's cost_source or generation_id."""
        handler = _usage_handler(
            gemini={
                "input_tokens": 100,
                "output_tokens": 20,
                "input_token_details": {"cache_read": 40},
                "output_token_details": {"reasoning": 7},
            }
        )
        posthog = MagicMock()
        ledger = AsyncMock(side_effect=lambda doc: doc.model_copy(update={"id": "row-1"}))

        with (
            patch("app.services.analytics_service._get_posthog_client", return_value=posthog),
            patch("app.services.llm_metering.record_model_call_usage", new=AsyncMock()),
            patch("app.services.llm_metering.llm_calls_repository.create", new=ledger),
        ):
            await _record_auxiliary_usage(
                handler,
                "memory:extract",
                new_object_id(),
                context=replace(_AUX_CONTEXT, agent_name="memory:extract"),
                facts=ResponseFacts(cost=0.0042, generation_id="gen-aux-1"),
            )
            await asyncio.gather(
                *(t for t in asyncio.all_tasks() if t.get_name() == "llm_calls_ledger_insert")
            )

        row = last_await(ledger).args[0]
        completed = [
            c.kwargs
            for c in posthog.capture.call_args_list
            if c.kwargs["event"] == AiLlmCallCompleted.event
        ]
        assert len(completed) == 1
        props = completed[0]["properties"]
        assert props["cost_usd"] == row.cost_usd == 0.0042
        assert props["cost_source"] == row.cost_source == "provider"
        assert props["generation_id"] == row.generation_id == "gen-aux-1"
        assert (props["cached_tokens"], props["reasoning_tokens"]) == (40, 7)

    async def test_the_llm_call_event_carries_the_generation_id(self) -> None:
        """Structured calls used to lose the generation id (every follow-up/memory event read MISSING); the aux metering path must put it on the wide event."""
        handler = _usage_handler(m={"input_tokens": 10, "output_tokens": 2})

        with _metered_for_real(), emitted_log_records() as records:
            await _record_auxiliary_usage(
                handler,
                "follow_up_actions",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(generation_id="gen-abc123"),
            )

        assert [line["generation_id"] for line in _llm_call_lines(records)] == ["gen-abc123"]

    def test_the_generation_id_callback_reads_llm_output_then_generation_info(self) -> None:
        """ChatOpenRouter puts the id in llm_output non-streaming and generation_info when streaming; the callback must read both, else None."""
        from langchain_core.outputs import ChatGeneration, LLMResult

        from app.agents.llm.client import _GenerationIdCallback

        cb = _GenerationIdCallback()
        cb.on_llm_end(LLMResult(generations=[[]], llm_output={"id": "gen-nonstream"}))
        assert cb.generation_id == "gen-nonstream"

        cb = _GenerationIdCallback()
        cb.on_llm_end(
            LLMResult(
                generations=[
                    [
                        ChatGeneration(
                            message=AIMessage(content="x"),
                            generation_info={"id": "gen-streamed"},
                        )
                    ]
                ],
                llm_output=None,
            )
        )
        assert cb.generation_id == "gen-streamed"

        cb = _GenerationIdCallback()
        cb.on_llm_end(LLMResult(generations=[[]], llm_output={}))
        assert cb.generation_id is None

    async def test_ainvoke_llm_threads_the_generation_id_to_the_metering(self) -> None:
        """ainvoke_llm must attach the callback and forward its captured value to metering — a hardcoded None would pass unnoticed."""

        with (
            patch("app.agents.llm.client._GenerationIdCallback") as cb_cls,
            patch("app.agents.llm.client._record_auxiliary_usage", new=AsyncMock()) as rec,
        ):
            cb_cls.return_value.facts = ResponseFacts(generation_id="gen-wired")
            await ainvoke_llm(create_fake_llm(["ok"]), "hi", label="follow_up_actions")

        assert last_await(rec).kwargs["facts"].generation_id == "gen-wired"

    async def test_the_fallback_call_carries_the_generation_handler_too(self) -> None:
        """A fallback that drops the handler makes exactly the calls that changed provider unattributable; both invoke sites must attach it."""

        failing = NonCallableMagicMock()
        failing.ainvoke = AsyncMock(side_effect=ConnectionError("primary down"))

        with (
            patch("app.agents.llm.client._GenerationIdCallback") as cb_cls,
            patch("app.agents.llm.client._record_auxiliary_usage", new=AsyncMock()),
            patch(
                "app.agents.llm.client._with_usage_handler",
                side_effect=lambda config, handler: dict(config or {}),
            ) as attach,
        ):
            await ainvoke_llm(
                failing,
                "hi",
                label="follow_up_actions",
                fallback=create_fake_llm(["ok"]),
            )

        attached = [call.args[1] for call in attach.call_args_list]
        # primary: usage + generation handler; fallback: usage + generation handler
        assert attached.count(cb_cls.return_value) == 2

    async def test_books_reasoning_tokens_from_the_output_details(self) -> None:
        """Reasoning tokens are billed and priced separately; losing them under-reports the cost of every reasoning-model helper call."""
        handler = _usage_handler(
            gemini={
                "input_tokens": 100,
                "output_tokens": 20,
                "output_token_details": {"reasoning": 77},
            }
        )

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.5)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(),
            )

        assert rec.call_args.kwargs["usage"]["reasoning_tokens"] == 77

    async def test_the_llm_call_log_line_carries_the_calls_wall_time(self) -> None:
        handler = _usage_handler(gemini={"input_tokens": 100, "output_tokens": 20})

        with _metered_for_real(), emitted_log_records() as records:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=replace(_AUX_CONTEXT, duration_ms=812),
                facts=ResponseFacts(),
            )

        (line,) = _llm_call_lines(records)
        assert line["duration_ms"] == 812

    async def test_a_missing_count_books_zero_beside_a_present_one(self) -> None:
        """One absent token key must book 0, not a placeholder — a stand-in charges tokens that never existed."""
        handler = _usage_handler(gemini={"output_tokens": 20})

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.0)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(),
            )

        assert rec.call_args.kwargs["usage"]["input_tokens"] == 0
        assert rec.call_args.kwargs["usage"]["output_tokens"] == 20

        handler = _usage_handler(gemini={"input_tokens": 100})
        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.0)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(),
            )

        assert rec.call_args.kwargs["usage"]["input_tokens"] == 100
        assert rec.call_args.kwargs["usage"]["output_tokens"] == 0

    async def test_reasoning_defaults_to_zero_without_output_details(self) -> None:
        """A non-reasoning model sends no output_token_details at all; that must book zero rather than a placeholder."""
        handler = _usage_handler(gemini={"input_tokens": 100, "output_tokens": 20})

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.5)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(),
            )

        assert rec.call_args.kwargs["usage"]["reasoning_tokens"] == 0

    async def test_an_explicit_zero_reasoning_count_stays_zero(self) -> None:
        handler = _usage_handler(
            gemini={
                "input_tokens": 100,
                "output_tokens": 20,
                "output_token_details": {"reasoning": 0},
            }
        )

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.5)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(),
            )

        assert rec.call_args.kwargs["usage"]["reasoning_tokens"] == 0

    async def test_books_the_whole_token_breakdown_and_never_the_budget(self) -> None:
        """charge_to_budget=False is load-bearing: background work GAIA does on the user's behalf must not eat their chat allowance."""
        handler = _usage_handler(
            gemini={
                "input_tokens": 100,
                "output_tokens": 20,
                "input_token_details": {"cache_read": 40},
                "output_token_details": {"reasoning": 7},
            }
        )

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.5)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(),
            )

        assert rec.call_args.kwargs == {
            "user_id": USER_ID,
            "model_name": "gemini",
            "usage": {
                "input_tokens": 100,
                "output_tokens": 20,
                "cached_tokens": 40,
                "reasoning_tokens": 7,
            },
            # This lane reported no price, so metering falls back to the table.
            "provider_cost": None,
            # The model the handler keyed its usage by is what answered, so the
            # ledger records it as served; the upstream stays unknown here (the
            # raw response never reaches this seam) and is never guessed.
            "context": replace(_AUX_CONTEXT, model_served="gemini"),
        }

    async def test_a_call_that_burned_no_tokens_is_not_booked(self) -> None:
        handler = _usage_handler(gemini={"input_tokens": 0, "output_tokens": 0})

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock()) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(),
            )

        rec.assert_not_called()

    async def test_every_model_in_one_run_is_booked(self) -> None:
        """A retry that fell back to another provider leaves two models on the handler; booking only the first under-reports the run."""
        handler = _usage_handler(
            gemini={"input_tokens": 10, "output_tokens": 1},
            openrouter={
                "input_tokens": 20,
                "output_tokens": 2,
                "output_token_details": {"reasoning": 5},
            },
        )

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.1)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(),
            )

        booked = {
            c.kwargs["model_name"]: c.kwargs["usage"]["reasoning_tokens"]
            for c in rec.call_args_list
        }
        assert booked == {"gemini": 0, "openrouter": 5}

    async def test_spend_without_a_user_id_is_still_booked(self) -> None:
        """A threading gap must not silently drop the COGS — it is warned about and recorded against no user, never skipped."""
        handler = _usage_handler(gemini={"input_tokens": 100, "output_tokens": 20})

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.5)) as rec:
            await _record_auxiliary_usage(
                handler, "memory_extraction", None, context=_AUX_CONTEXT, facts=ResponseFacts()
            )

        assert rec.call_args.kwargs["user_id"] is None


class TestAuxiliaryMeteringWiring:
    """The plumbing between ainvoke_llm and the metering call: which config the provider is handed, and what reaches _record_auxiliary_usage."""

    @staticmethod
    def _reporting_runnable(usage: UsageMetadata) -> NonCallableMagicMock:
        """Build a runnable that reports token usage via the UsageMetadataCallbackHandler attached to its config, like a real provider."""

        async def _ainvoke(_messages: Any, config: RunnableConfig | None = None) -> AIMessage:
            for handler in _handlers(config):
                if isinstance(handler, UsageMetadataCallbackHandler):
                    handler.usage_metadata = {"gemini": usage}
            return AIMessage(content="ok")

        runnable = NonCallableMagicMock()
        runnable.ainvoke = AsyncMock(side_effect=_ainvoke)
        return runnable

    async def test_the_config_user_id_is_who_the_spend_is_booked_against(self) -> None:
        """configurable.user_id is the only thread to the COGS row; dropping it books every helper call against nobody."""
        primary = self._reporting_runnable(
            {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
        )

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.1)) as rec:
            await ainvoke_llm(
                primary,
                [HumanMessage(content="hi")],
                config=RunnableConfig(configurable={"user_id": USER_ID}),
                label="memory_extraction",
            )

        assert rec.call_args.kwargs["user_id"] == USER_ID

    async def test_unattributed_spend_is_warned_about_with_its_label(self) -> None:
        """The warning is the only trail to which helper leaked its user_id, so the label must be on the recorded event, not just the message."""
        log.reset()
        primary = self._reporting_runnable(
            {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
        )

        with patch("app.agents.llm.client.record_llm_call", new=AsyncMock(return_value=0.1)):
            await ainvoke_llm(
                primary,
                [HumanMessage(content="hi")],
                config=RunnableConfig(),
                label="memory_extraction",
            )

        warned = [w for w in log.get().get("warnings", []) if w.get("llm")]
        assert [w["llm"]["label"] for w in warned] == ["memory_extraction"]

    async def test_skipping_metering_still_forwards_the_caller_config(self) -> None:
        """meter_auxiliary=False means "attach no handler" only; replacing the config with a fresh one would strip the thread id, user id and run metadata."""
        primary = self._reporting_runnable(
            {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
        )

        await ainvoke_llm(
            primary,
            [HumanMessage(content="hi")],
            config=RunnableConfig(configurable={"user_id": USER_ID}),
            options=LLMInvokeOptions(meter_auxiliary=False),
        )

        forwarded = primary.ainvoke.call_args.kwargs["config"]
        assert forwarded["configurable"] == {"user_id": USER_ID}


class TestAinvokeStructured:
    """The one canonical one-shot structured call, on the model options.use resolves to."""

    class _Schema(BaseModel):
        answer: str

    async def test_the_schema_runs_on_the_model_its_use_resolves_to(self) -> None:
        """The use, temperature and reasoning all reach resolve_model: a dropped one silently re-defaults the lane."""
        structured = MagicMock(name="structured_runnable")
        model = MagicMock(name="resolved_model")

        with (
            patch(f"{_CLIENT}.resolve_model", return_value=model) as mock_resolve,
            patch(
                f"{_CLIENT}._structured_tool_runnable", return_value=structured
            ) as mock_structured_tool,
            patch(
                f"{_CLIENT}.ainvoke_llm", new=AsyncMock(return_value=self._Schema(answer="42"))
            ) as mock_invoke,
        ):
            result = await ainvoke_structured(
                self._Schema,
                "what is the answer?",
                label="the_judge",
                options=StructuredCallOptions(
                    temperature=0.3, use=ModelUse.JUDGE, reasoning=ReasoningLevel.OFF
                ),
            )

        assert mock_resolve.call_args.args == (ModelUse.JUDGE,)
        assert mock_resolve.call_args.kwargs == {
            "temperature": 0.3,
            "reasoning": ReasoningLevel.OFF,
            "exclude": None,
        }
        assert mock_structured_tool.call_args.args == (model, self._Schema)
        assert mock_invoke.call_args.args[0] is structured
        assert result.answer == "42"

    @pytest.fixture
    def _workers_ai_then_openai(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        """Production with Workers AI rate limiting us; return the providers a call was sent to."""
        monkeypatch.setattr(client_module, "OVERRIDE_PROVIDERS", (LLMProviderName.CLOUDFLARE,))
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
        monkeypatch.setattr(settings, "DEV_DEFAULT_MODEL", None)
        monkeypatch.setattr(settings, "ENV", "production")
        monkeypatch.setattr(settings, "AUTH_MODE", "workos")
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or")
        monkeypatch.setattr(settings, "GOOGLE_API_KEY", "g-key")
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-openai")
        monkeypatch.setattr(settings, "CLOUDFLARE_AI_ACCOUNT_ID", "acct-1")
        monkeypatch.setattr(settings, "CLOUDFLARE_AI_API_TOKEN", "cf-token")
        asked: list[str] = []
        request = httpx.Request("POST", "https://api.cloudflare.com/client/v4/accounts/a/ai/v1")
        throttled = RateLimitError(
            "rate limiting", response=httpx.Response(429, request=request), body=None
        )

        def _answer(model: BaseChatModel, schema: type[BaseModel], **_: object) -> Runnable:
            def _call(_prompt: object) -> BaseModel:
                asked.append(type(model).__name__)
                if isinstance(model, ChatWorkersAI):
                    raise throttled
                return schema.model_validate({"answer": "from-openai", "fact": "from-openai"})

            return RunnableLambda(_call)

        monkeypatch.setattr(client_module, "structured_runnable", _answer)
        monkeypatch.setattr(
            ChatOpenAI,
            "with_structured_output",
            lambda model, schema, **_: _answer(model, schema),
        )
        return asked

    async def test_a_rate_limited_workers_ai_one_shot_is_answered_by_another_provider(
        self, _workers_ai_then_openai: list[str]
    ) -> None:
        """Regression: 16 helper calls failed outright in prod when Workers AI answered 429."""
        result = await ainvoke_structured(
            self._Schema, "q", label="hil", options=StructuredCallOptions(max_attempts=1)
        )

        assert result.answer == "from-openai"
        assert _workers_ai_then_openai == ["ChatWorkersAI", "ChatOpenAI"]

    async def test_the_memory_fallback_leaves_the_provider_that_failed(
        self, _workers_ai_then_openai: list[str]
    ) -> None:
        """Regression: the memory lane's fallback resolved to Workers AI again and met the same 429."""
        result = await ainvoke_structured_gemini(
            _Extracted,
            "q",
            label="memory:extraction",
            options=StructuredCallOptions(max_attempts=1),
        )

        assert result.fact == "from-openai"
        assert _workers_ai_then_openai == ["ChatWorkersAI", "ChatOpenAI"]

    async def test_the_fallback_is_the_same_call_off_the_provider_that_failed(
        self, _workers_ai_then_openai: list[str]
    ) -> None:
        """The config carries the sticky session and the user the spend is booked to."""
        config = RunnableConfig(configurable={"user_id": USER_ID, "session_id": "s-1"})
        options = StructuredCallOptions(temperature=0.2)

        with (
            patch(f"{_CLIENT}._structured_runnable") as mock_runnable,
            patch(
                f"{_CLIENT}.ainvoke_llm", new=AsyncMock(return_value=self._Schema(answer="42"))
            ) as mock_invoke,
        ):
            await ainvoke_structured(self._Schema, "q", label="hil", config=config, options=options)
            fallback = mock_invoke.call_args.kwargs["fallback"]
            mock_runnable.reset_mock()
            built = fallback()

        assert built is mock_runnable.return_value
        assert mock_runnable.call_args.args == (self._Schema, config, options, "cloudflare")

    async def test_a_one_shot_with_one_provider_has_no_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
        monkeypatch.setattr(settings, "DEV_DEFAULT_MODEL", None)
        monkeypatch.setattr(settings, "ENV", "production")
        monkeypatch.setattr(settings, "AUTH_MODE", "workos")
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or")
        for unset in ("GOOGLE_API_KEY", "OPENAI_API_KEY", "CLOUDFLARE_AI_ACCOUNT_ID"):
            monkeypatch.setattr(settings, unset, None)

        with patch(
            f"{_CLIENT}.ainvoke_llm", new=AsyncMock(return_value=self._Schema(answer="42"))
        ) as mock_invoke:
            await ainvoke_structured(self._Schema, "q", label="hil")

        assert mock_invoke.call_args.kwargs["fallback"] is None

    async def test_reasoning_off_reaches_the_request_and_the_default_sends_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A call that turns reasoning off must say so on the wire; every other call keeps the model default."""
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
        monkeypatch.setattr(settings, "DEV_DEFAULT_MODEL", None)
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-test")
        sent: list[object] = []

        async def capture(runnable: RunnableSequence, *_: object, **__: object) -> BaseModel:
            binding = runnable.first
            assert isinstance(binding, RunnableBinding)
            assert isinstance(binding.bound, ChatOpenRouter)
            sent.append(binding.bound._default_params.get("reasoning"))
            return self._Schema(answer="ok")

        with patch(f"{_CLIENT}.ainvoke_llm", new=capture):
            await ainvoke_structured(
                self._Schema,
                "q",
                label="judge",
                options=StructuredCallOptions(reasoning=ReasoningLevel.OFF),
            )
            await ainvoke_structured(self._Schema, "q", label="judge")

        assert sent == [{"effort": "none"}, None]

    async def test_the_label_and_config_reach_the_invoke(self) -> None:
        """Label names the call in the COGS event and config carries the user attribution; losing either drops it."""
        config = RunnableConfig(configurable={"user_id": "user-3"})

        with (
            patch(f"{_CLIENT}._structured_runnable"),
            patch(
                f"{_CLIENT}.ainvoke_llm", new=AsyncMock(return_value=self._Schema(answer="ok"))
            ) as mock_invoke,
        ):
            await ainvoke_structured(
                self._Schema, "prompt", label="memory_extraction", config=config
            )

        assert mock_invoke.call_args.kwargs["label"] == "memory_extraction"
        assert mock_invoke.call_args.kwargs["config"] is config

    async def test_the_prompt_timeout_and_attempts_reach_the_invoke(self) -> None:
        """A dropped timeout or attempt budget silently reverts to the module default, defeating an interactive caller's tight budget."""
        prompt = [HumanMessage(content="classify this")]

        with (
            patch(f"{_CLIENT}._structured_runnable"),
            patch(
                f"{_CLIENT}.ainvoke_llm", new=AsyncMock(return_value=self._Schema(answer="ok"))
            ) as mock_invoke,
        ):
            await ainvoke_structured(
                self._Schema,
                prompt,
                label="classifier",
                options=StructuredCallOptions(timeout=12.0, max_attempts=1),
            )

        assert mock_invoke.call_args.args[1] is prompt
        assert mock_invoke.call_args.kwargs["options"] == LLMInvokeOptions(
            timeout=12.0, max_attempts=1
        )

    async def test_the_aux_lane_runs_on_its_own_sticky_session(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The session id must be suffixed and bound after bind_tools, which drops the outer binding's kwargs if bound before."""
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
        monkeypatch.setattr(settings, "DEV_DEFAULT_MODEL", None)
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-test")
        config = RunnableConfig(configurable={"session_id": "conv-1"})

        runnable = _structured_runnable(self._Schema, config, StructuredCallOptions())

        assert isinstance(runnable, RunnableBinding)
        assert runnable.kwargs == {"session_id": "conv-1-aux"}

    async def test_the_call_runs_on_the_conversations_aux_sticky_session(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The config has to reach the runnable too, not only the invoke, or the aux call loses its provider pin."""
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
        monkeypatch.setattr(settings, "DEV_DEFAULT_MODEL", None)
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-test")
        config = RunnableConfig(configurable={"session_id": "conv-1"})

        with patch(
            f"{_CLIENT}.ainvoke_llm", new=AsyncMock(return_value=self._Schema(answer="ok"))
        ) as mock_invoke:
            await ainvoke_structured(self._Schema, "prompt", label="judge", config=config)

        runnable = last_await(mock_invoke).args[0]
        assert isinstance(runnable, RunnableBinding)
        assert runnable.kwargs == {"session_id": "conv-1-aux"}

    def test_no_sticky_session_reaches_a_non_openrouter_endpoint(self) -> None:
        """session_id is an OpenRouter routing hint; the custom endpoint rejects it."""
        custom = ChatOpenAI(model="m", api_key=SecretStr("k"), base_url="https://x/v1")
        config = RunnableConfig(configurable={"session_id": "conv-1"})

        with patch(f"{_CLIENT}.resolve_model", return_value=custom):
            runnable = _structured_runnable(self._Schema, config, StructuredCallOptions())

        assert isinstance(runnable, RunnableSequence)


class _Closing(BaseModel):
    text: str
    achieved: bool


class _CappedNote(BaseModel):
    text: str = Field(min_length=1, max_length=40)


class _Capped(BaseModel):
    headline: str = Field(max_length=12)
    tags: list[str] = Field(max_length=2)
    note: _CappedNote


def _provider_replies_with(arguments: str, finish_reason: str = "tool_calls") -> Any:
    """Patch ChatOpenRouter's wire so both its streamed and unstreamed paths return one raw tool call.

    The raw arguments string is what the provider sent; everything after it
    (chunk merging, JSON parsing, schema validation) is the real code under test.
    """
    from langchain_core.messages import AIMessageChunk
    from langchain_core.messages.tool import tool_call_chunk
    from langchain_core.outputs import ChatGenerationChunk, ChatResult
    from langchain_openrouter.chat_models import _convert_dict_to_message

    name = _Closing.__name__

    async def _astream(self: Any, *args: Any, **kwargs: Any) -> Any:
        # Two deltas, split mid-string the way a provider streams arguments.
        cut = len(arguments) // 2
        for index, part in enumerate((arguments[:cut], arguments[cut:])):
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        tool_call_chunk(
                            name=name if index == 0 else None,
                            args=part,
                            id="call-1" if index == 0 else None,
                            index=0,
                        )
                    ],
                ),
                generation_info={"finish_reason": finish_reason} if index == 1 else None,
            )

    async def _agenerate(self: Any, *args: Any, **kwargs: Any) -> ChatResult:
        message = _convert_dict_to_message(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": name, "arguments": arguments},
                    }
                ],
            }
        )
        return ChatResult(
            generations=[
                ChatGeneration(message=message, generation_info={"finish_reason": finish_reason})
            ]
        )

    return patch.multiple(ChatOpenRouter, _astream=_astream, _agenerate=_agenerate)


def _error_line(error: MalformedStructuredOutputError) -> str:
    """Return the error's own message, without the troubleshooting link LangChain appends on a new line."""
    return str(error.args[0]).partition("\n")[0]


class TestStructuredReplyParsing:
    """A structured reply is the provider's whole answer or an error, never a shortened one.

    Seen live on the browser loop's closing answer: a provider's reply arrived
    as two JSON objects glued together, and the lenient partial-JSON parse kept
    the first, whose text stopped where the model had opened a quote.
    """

    @pytest.fixture(autouse=True)
    def _openrouter(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
        monkeypatch.setattr(settings, "DEV_DEFAULT_MODEL", None)
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-test")
        _build_default_llm.cache_clear()
        yield
        _build_default_llm.cache_clear()

    @staticmethod
    def _aux_runnable() -> Runnable:
        return _structured_runnable(_Closing, None, StructuredCallOptions(temperature=0.0))

    async def test_a_well_formed_reply_is_returned_whole(self) -> None:
        raw = '{"text": "The first question is: \\"Why does \\\\\\"foo\\\\\\" print?\\"", "achieved": true}'
        with _provider_replies_with(raw):
            result = await self._aux_runnable().ainvoke("prompt")

        assert result == _Closing(
            text='The first question is: "Why does \\"foo\\" print?"', achieved=True
        )

    async def test_two_glued_objects_raise_instead_of_keeping_the_first(self) -> None:
        # Verbatim shape of a captured Baidu reply (streamed, forced tool choice).
        raw = (
            '{"achieved": true, "text": "The first question listed is: "}'
            '{"achieved": true, "text": "The first question listed is: \'Why d'
        )
        with _provider_replies_with(raw), pytest.raises(MalformedStructuredOutputError):
            await self._aux_runnable().ainvoke("prompt")

    async def test_glued_objects_raise_even_under_a_streaming_callback(self) -> None:
        """A caller streaming events (a graph in messages mode) must not re-route the call through the lenient streamed parse."""
        raw = '{"achieved": true, "text": "is: "}{"achieved": true, "text": "is: \'Why d'
        with _provider_replies_with(raw), pytest.raises(MalformedStructuredOutputError):
            async for _ in self._aux_runnable().astream_events("prompt", version="v2"):
                pass

    async def test_arguments_cut_off_mid_string_raise(self) -> None:
        raw = '{"achieved": true, "text": "The page title is \\"Newest Quest'
        with _provider_replies_with(raw), pytest.raises(MalformedStructuredOutputError):
            await self._aux_runnable().ainvoke("prompt")

    async def test_a_reply_stopped_by_the_output_cap_raises(self) -> None:
        """Valid-looking JSON is still not the whole answer when the provider says it hit max_tokens."""
        raw = '{"achieved": true, "text": "The page title is"}'
        with (
            _provider_replies_with(raw, finish_reason="length"),
            pytest.raises(MalformedStructuredOutputError),
        ):
            await self._aux_runnable().ainvoke("prompt")

    async def test_arguments_that_miss_the_schema_raise(self) -> None:
        with (
            _provider_replies_with('{"achieved": true}'),
            pytest.raises(MalformedStructuredOutputError),
        ):
            await self._aux_runnable().ainvoke("prompt")

    async def test_unparseable_arguments_keep_the_whole_reply_and_quote_a_bounded_excerpt(
        self,
    ) -> None:
        """The error line quotes the first 300 characters; the whole reply rides llm_output for the trace."""
        raw = '{"achieved": true, "text": "' + "x" * 400 + "END"
        with _provider_replies_with(raw), pytest.raises(MalformedStructuredOutputError) as raised:
            await self._aux_runnable().ainvoke("prompt")

        assert raised.value.llm_output == raw
        assert _error_line(raised.value) == (
            f"_Closing: tool-call arguments are not valid JSON: {raw[:300]!r}"
        )

    def test_a_prose_reply_keeps_the_prose_and_quotes_a_bounded_excerpt(self) -> None:
        """A model that answered in prose instead of calling the tool: the error shows what it said."""
        prose = "I think the answer is yes. " * 20

        with pytest.raises(MalformedStructuredOutputError) as raised:
            _parse_structured_reply(AIMessage(content=prose), _Closing)

        assert raised.value.llm_output == prose
        assert _error_line(raised.value) == (
            f"_Closing: reply made no _Closing tool call (content: {prose[:200]!r})"
        )

    def test_a_reply_that_is_not_from_the_model_names_what_it_was(self) -> None:
        with pytest.raises(MalformedStructuredOutputError) as raised:
            _parse_structured_reply(HumanMessage(content="{}"), _Closing)

        assert _error_line(raised.value) == "_Closing: expected an AI reply, got HumanMessage"

    async def test_arguments_that_miss_the_schema_name_the_missing_field(self) -> None:
        with (
            _provider_replies_with('{"achieved": true}'),
            pytest.raises(MalformedStructuredOutputError) as raised,
        ):
            await self._aux_runnable().ainvoke("prompt")

        # The pydantic report follows on its own lines, naming the field the reply left out.
        assert _error_line(raised.value) == (
            "_Closing: tool-call arguments do not fit the schema: 1 validation error for _Closing"
        )
        assert "\ntext\n  Field required" in str(raised.value)

    async def test_the_trace_marks_the_call_as_structured_output_with_its_schema(self) -> None:
        """LangSmith reads ls_structured_output_format off the model start to show the call's schema and mode."""

        class _StartOptions(AsyncCallbackHandler):
            def __init__(self) -> None:
                self.options: list[dict[str, Any]] = []

            async def on_chat_model_start(self, *_: Any, **kwargs: Any) -> None:
                self.options.append(kwargs["options"])

        handler = _StartOptions()
        with _provider_replies_with('{"achieved": true, "text": "t"}'):
            await self._aux_runnable().ainvoke("prompt", config={"callbacks": [handler]})

        (options,) = handler.options
        structured = options["ls_structured_output_format"]
        assert structured["kwargs"] == {"method": "function_calling", "tool_choice": "auto"}
        assert structured["schema"]["title"] == "_Closing"

    async def test_the_parse_step_is_traced_under_the_schemas_tool_name(self) -> None:
        with _provider_replies_with('{"achieved": true, "text": "t"}'):
            names = [
                event["name"]
                async for event in self._aux_runnable().astream_events("prompt", version="v2")
                if event["event"] == "on_chain_end"
            ]

        assert "_Closing" in names

    def test_a_malformed_reply_is_re_asked_by_the_lane(self) -> None:
        """Sampling another reply is the remedy, so the lane's retry must cover it."""
        assert issubclass(MalformedStructuredOutputError, LLM_RETRYABLE_EXCEPTIONS)

    def test_the_tool_is_offered_not_forced(self) -> None:
        """A forced tool lets Baidu/Together end the string at the model's unescaped quote."""
        runnable = self._aux_runnable()
        assert isinstance(runnable, RunnableSequence)
        binding = runnable.first
        assert isinstance(binding, RunnableBinding)
        assert binding.kwargs["tool_choice"] == "auto"
        assert isinstance(binding.bound, ChatOpenRouter)
        assert binding.bound.model_name == AUX_MODEL_NAME
        assert binding.bound.max_tokens == HELPER_MAX_OUTPUT_TOKENS

    @pytest.mark.parametrize(
        ("base_url", "tool_choice"),
        [(None, "required"), ("https://nous.example/v1", "auto")],
    )
    def test_openais_own_chat_completions_api_is_forced_to_call_the_tool(
        self, base_url: str | None, tool_choice: str
    ) -> None:
        """Offered, gpt-5.6-luna on an OpenAI-only self-host answered follow-ups in prose."""
        llm = ChatOpenAI(model="gpt-5.6-luna", api_key=SecretStr("k"), base_url=base_url)

        runnable = client_module._structured_tool_runnable(llm, _Closing)

        assert isinstance(runnable, RunnableSequence)
        binding = runnable.first
        assert isinstance(binding, RunnableBinding)
        assert binding.kwargs["tool_choice"] == tool_choice

    @staticmethod
    def _tool_binding(runnable: Runnable) -> RunnableBinding:
        assert isinstance(runnable, RunnableSequence)
        assert isinstance(runnable.first, RunnableBinding)
        return runnable.first

    def test_the_tool_is_not_strict_unless_asked(self) -> None:
        llm = ChatOpenAI(model="gpt-5.6-luna", api_key=SecretStr("k"))

        binding = self._tool_binding(client_module._structured_tool_runnable(llm, _Closing))

        assert "strict" not in binding.kwargs["tools"][0]["function"]
        offered = binding.kwargs["ls_structured_output_format"]["schema"]
        assert "strict" not in offered["function"]

    def test_a_strict_tool_has_the_openai_wire_hold_the_arguments_to_the_schema(self) -> None:
        llm = ChatOpenAI(model="gpt-5.6-luna", api_key=SecretStr("k"))

        binding = self._tool_binding(
            client_module._structured_tool_runnable(llm, _Closing, strict=True)
        )

        assert binding.kwargs["tools"][0]["function"]["strict"] is True
        offered = binding.kwargs["ls_structured_output_format"]["schema"]
        assert offered["function"]["strict"] is True

    def test_a_schema_held_call_on_gemini_runs_on_the_response_schema(self) -> None:
        gemini = ChatGoogleGenerativeAI(model="gemini-x", api_key=SecretStr("k"))

        with patch(f"{_CLIENT}.resolve_model", return_value=gemini):
            runnable = _structured_runnable(_Closing, None, StructuredCallOptions(schema_held=True))

        binding = self._tool_binding(runnable)
        assert binding.bound is gemini
        assert binding.kwargs == {
            "response_mime_type": "application/json",
            "response_json_schema": _Closing.model_json_schema(),
        }

    def test_a_strict_tool_offers_no_size_cap_for_the_provider_to_cut_a_string_at(self) -> None:
        """Regression: a provider holding a strict maxLength cut a brief's headline mid-sentence."""
        llm = ChatOpenAI(model="gpt-5.6-luna", api_key=SecretStr("k"))

        binding = self._tool_binding(
            client_module._structured_tool_runnable(llm, _Capped, strict=True)
        )

        offered = json.dumps(binding.kwargs["tools"][0]["function"]["parameters"])
        assert "maxLength" not in offered
        assert "maxItems" not in offered
        assert '"minLength": 1' in offered
        assert binding.kwargs["tools"][0]["function"]["name"] == "_Capped"

    def test_a_gemini_response_schema_offers_no_size_cap(self) -> None:
        gemini = ChatGoogleGenerativeAI(model="gemini-x", api_key=SecretStr("k"))

        binding = self._tool_binding(client_module._gemini_schema_runnable(gemini, _Capped))

        held = json.dumps(binding.kwargs["response_json_schema"])
        assert "maxLength" not in held
        assert "maxItems" not in held

    def test_a_reply_past_a_cap_the_provider_was_not_held_to_is_malformed_naming_it(
        self,
    ) -> None:
        reply = AIMessage(
            content='{"headline": "Three things are on today", "tags": [], "note": {"text": "ok"}}'
        )

        with pytest.raises(MalformedStructuredOutputError) as raised:
            client_module._parse_json_reply(reply, _Capped)

        assert "at most 12 characters" in raised.value.reason

    def test_the_gemini_reply_is_read_as_the_schema_under_the_schemas_name(self) -> None:
        fake = GenericFakeChatModel(
            messages=iter([AIMessage(content='{"text": "done", "achieved": true}')])
        )

        runnable = client_module._gemini_schema_runnable(
            cast("ChatGoogleGenerativeAI", fake), _Closing
        )

        assert isinstance(runnable, RunnableSequence)
        assert runnable.last.name == "_Closing"
        assert runnable.invoke("prompt") == _Closing(text="done", achieved=True)

    def test_a_gemini_reply_that_does_not_fit_the_schema_is_malformed(self) -> None:
        fake = GenericFakeChatModel(messages=iter([AIMessage(content='{"text": "done"}')]))

        with pytest.raises(MalformedStructuredOutputError, match="does not fit the schema"):
            client_module._gemini_schema_runnable(
                cast("ChatGoogleGenerativeAI", fake), _Closing
            ).invoke("prompt")

    def test_a_json_reply_that_is_no_ai_message_is_malformed_naming_its_type(self) -> None:
        with pytest.raises(MalformedStructuredOutputError) as raised:
            client_module._parse_json_reply(HumanMessage(content="{}"), _Closing)

        assert raised.value.reason == "_Closing: expected an AI reply, got HumanMessage"

    def test_a_json_reply_cut_at_the_output_cap_is_malformed(self) -> None:
        cut = AIMessage(content='{"text": "do', response_metadata={"finish_reason": "length"})

        with pytest.raises(MalformedStructuredOutputError) as raised:
            client_module._parse_json_reply(cut, _Closing)

        assert raised.value.reason == "_Closing: reply stopped at the output cap"

    def test_a_json_reply_that_does_not_fit_keeps_its_text_for_the_retry(self) -> None:
        with pytest.raises(MalformedStructuredOutputError) as raised:
            client_module._parse_json_reply(AIMessage(content='{"text": "done"}'), _Closing)

        assert raised.value.llm_output == '{"text": "done"}'
        assert raised.value.reason.startswith("_Closing: the reply does not fit the schema: ")

    def test_a_call_on_gemini_that_holds_no_schema_runs_on_the_tool(self) -> None:
        gemini = ChatGoogleGenerativeAI(model="gemini-x", api_key=SecretStr("k"))

        with patch(f"{_CLIENT}.resolve_model", return_value=gemini):
            runnable = _structured_runnable(_Closing, None, StructuredCallOptions())

        assert "response_json_schema" not in self._tool_binding(runnable).kwargs

    def test_a_schema_held_call_off_gemini_runs_on_the_strict_tool(self) -> None:
        llm = ChatOpenAI(model="gpt-5.6-luna", api_key=SecretStr("k"))

        with patch(f"{_CLIENT}.resolve_model", return_value=llm):
            runnable = _structured_runnable(_Closing, None, StructuredCallOptions(schema_held=True))

        binding = self._tool_binding(runnable)
        assert "response_json_schema" not in binding.kwargs
        assert binding.kwargs["tools"][0]["function"]["strict"] is True


class TestStampFallback:
    """The marker that tells the rest of the system a downgrade happened.

    It is the only signal that a reply came from the fallback model rather than
    the one the user is paying for: the SSE layer surfaces it and accounting
    prices against it. A blanked key here is invisible — the answer still
    arrives, just attributed to the wrong model.
    """

    def test_a_fallback_message_is_marked_with_the_model_that_produced_it(self) -> None:
        message = AIMessage(content="hi")

        stamped = _stamp_fallback(message, "gemini-x")

        assert stamped is message
        assert message.response_metadata["gaia_fell_back"] is True
        assert message.response_metadata["gaia_fallback_model"] == "gemini-x"

    @pytest.mark.regression
    async def test_a_graph_fallback_reply_names_the_fallback_lanes_model(self) -> None:
        """The stamp said DEFAULT_MODEL_NAME whoever served, so accounting could not price the real one."""

        def _boom(_input: Any, config: RunnableConfig | None = None) -> AIMessage:
            raise ConnectionError("primary down")

        result = await ainvoke_llm(
            RunnableLambda(_boom),
            "hi",
            fallback=RunnableLambda(lambda _input: AIMessage(content="from-fallback")),
            options=LLMInvokeOptions(max_attempts=1, fallback_model="gemini-x"),
        )

        assert isinstance(result, AIMessage)
        assert result.response_metadata["gaia_fallback_model"] == "gemini-x"

    def test_existing_response_metadata_is_kept(self) -> None:
        # The provider's own metadata rides along; stamping must add to it, not
        # replace it, or the model/usage the provider reported is lost.
        message = AIMessage(content="hi", response_metadata={"finish_reason": "stop"})

        _stamp_fallback(message, "gemini-x")

        assert message.response_metadata["finish_reason"] == "stop"
        assert message.response_metadata["gaia_fell_back"] is True

    def test_a_result_that_is_not_a_message_passes_through_untouched(self) -> None:
        # ainvoke_llm also serves structured calls, whose result is a pydantic
        # model with no response_metadata at all.
        result = object()

        assert _stamp_fallback(result, "gemini-x") is result


# ---------------------------------------------------------------------------
# _record_auxiliary_usage
# ---------------------------------------------------------------------------


class TestProviderModelFieldId:
    """Both provider lanes must read the model from the SAME configurable key.

    They historically did not: Gemini bound "model_name" while OpenRouter
    bound "model" to the same flat namespace (prefix_keys=False), so a
    configurable carrying only one key silently resolved the wrong model.

    Scope: OpenRouter is exercised end-to-end via the real registry; Gemini
    is asserted on the field id directly, since the hermetic env blanks
    GOOGLE_API_KEY and there is no client to drive here.
    """

    @staticmethod
    def _resolved_model(llm: Any, configurable: dict[str, str]) -> str | None:
        runnable, _ = llm._prepare({"configurable": configurable})
        return getattr(runnable, "model", None)

    def test_openrouter_exposes_its_model_under_the_same_id(self) -> None:
        """Driven through the real wire helper, not the registry: the hermetic fence blanks OPENROUTER_API_KEY, so the client is built here with a dummy key."""
        llm = _openrouter_wire_configurables(
            ChatOpenRouter(model="vendor/default", api_key=SecretStr("test-key"))
        )

        assert self._resolved_model(llm, {"model": "vendor/probe-model"}) == "vendor/probe-model"
        assert self._resolved_model(llm, {"model_name": "legacy"}) != "legacy"

    def test_gemini_declares_its_model_under_the_same_id_as_openrouter(self) -> None:
        assert _MODEL_FIELD.id == "model"


class TestFallbackRunsOnTheOtherProvider:
    """The fallback must actually leave the failed lane.

    Regression: the fallback runnable carried its lane via with_config, but the
    invoke re-passed the run's own config — and LangChain merges a passed config
    OVER a bound one, so the just-failed provider, model and pin were all restored
    and the "failover" retried the same dead lane. Nothing caught it because no
    test drove the fallback path with a real config attached.
    """

    @pytest.mark.regression
    async def test_the_fallback_attempt_does_not_inherit_the_failed_lane(self) -> None:
        seen: dict[str, Any] = {}

        def _record(_input: Any, config: RunnableConfig | None = None) -> AIMessage:
            seen.update((config or {}).get("configurable", {}))
            return AIMessage(content="from-fallback")

        def _boom(_input: Any, config: RunnableConfig | None = None) -> AIMessage:
            raise ConnectionError("primary down")

        primary = RunnableLambda(_boom)
        failed_lane_config: RunnableConfig = {
            "configurable": {
                "provider": "openrouter",
                "model": "dead-model",
                "model_kwargs": {"provider": {"only": ["dead-vendor"]}},
            }
        }
        fallback_config: RunnableConfig = {
            "configurable": {"provider": "gemini", "model": "gemini-x"}
        }

        result = await ainvoke_llm(
            primary,
            "hi",
            fallback=RunnableLambda(_record),
            config=failed_lane_config,
            options=LLMInvokeOptions(fallback_config=fallback_config),
        )

        assert isinstance(result, AIMessage)
        assert result.content == "from-fallback"
        assert seen["provider"] == "gemini"
        assert seen["model"] == "gemini-x"
        # the dead lane's routing pin must not ride along to the new provider
        assert "model_kwargs" not in seen


class TestFallbackRunCarriesTheCallLabel:
    """The fallback attempt must publish the SAME call label as the primary.

    A turn's callback list is shared by the comms call and its title/follow-up/
    memory side calls, and the run-level agent name cannot tell them apart — so
    a fallback attempt that dropped the label would attribute its TTFT sample
    to the wrong call. Both the async and the sync fallback path label the
    config they pass to the fallback runnable, and each is asserted here.
    """

    @pytest.mark.regression
    async def test_the_async_fallback_run_carries_the_call_label(self) -> None:
        seen: dict[str, Any] = {}

        def _record(_input: Any, config: RunnableConfig | None = None) -> AIMessage:
            seen.update(config or {})
            return AIMessage(content="from-fallback")

        def _boom(_input: Any, config: RunnableConfig | None = None) -> AIMessage:
            raise ConnectionError("primary down")

        result = await ainvoke_llm(
            RunnableLambda(_boom),
            "hi",
            fallback=RunnableLambda(_record),
            options=LLMInvokeOptions(
                max_attempts=1,
                fallback_config={"configurable": {"provider": "gemini"}},
            ),
            label="memory_extraction",
        )

        assert isinstance(result, AIMessage)
        assert result.content == "from-fallback"
        assert seen.get("metadata", {}).get("llm_label") == "memory_extraction"
        assert seen["configurable"] == {"provider": "gemini"}

    @pytest.mark.regression
    def test_the_sync_path_labels_the_call_on_primary_and_fallback(self) -> None:
        """Labelling adds to each config rather than replacing it, on primary and fallback alike."""
        primary_seen: dict[str, Any] = {}
        fallback_seen: dict[str, Any] = {}

        def _primary(_input: Any, config: RunnableConfig | None = None) -> AIMessage:
            primary_seen.update(config or {})
            raise ConnectionError("primary down")

        def _fallback(_input: Any, config: RunnableConfig | None = None) -> AIMessage:
            fallback_seen.update(config or {})
            return AIMessage(content="from-fallback")

        result = invoke_llm(
            RunnableLambda(_primary),
            "hi",
            fallback=RunnableLambda(_fallback),
            config={"configurable": {"user_id": USER_ID}},
            options=LLMInvokeOptions(
                max_attempts=1,
                fallback_config={"configurable": {"provider": "gemini"}},
            ),
            label="memory_extraction",
        )

        assert isinstance(result, AIMessage)
        assert result.content == "from-fallback"
        assert primary_seen.get("metadata", {}).get("llm_label") == "memory_extraction"
        assert primary_seen["configurable"] == {"user_id": USER_ID}
        assert fallback_seen.get("metadata", {}).get("llm_label") == "memory_extraction"
        assert fallback_seen["configurable"] == {"provider": "gemini"}


class TestFallbackKeepsItsLanesStickySession:
    """Which sticky key the fallback binds depends on the lane it is serving.

    The graph lane must land back on the conversation's provider; an auxiliary
    one-shot must not, or a background call re-pins the conversation. Both
    resolve through one helper, so a fallback cannot silently drop the suffix.
    """

    def _bindable(self, answer: AIMessage) -> NonCallableMagicMock:
        return TestFallbackHandover._bindable_runnable(answer)

    async def test_the_graph_lane_falls_back_onto_the_conversation_session(self) -> None:
        primary = TestAinvokeLlm._runnable(side_effect=ConnectionError("provider down"))
        fallback = self._bindable(AIMessage(content="ok"))

        await ainvoke_llm(
            primary,
            [HumanMessage(content="hi")],
            fallback=fallback,
            config=RunnableConfig(configurable={"user_id": USER_ID, "session_id": "conv-1"}),
            options=LLMInvokeOptions(meter_auxiliary=False),
        )

        assert fallback.bind.call_args.kwargs == {"session_id": "conv-1"}

    async def test_a_run_without_a_session_binds_nothing(self) -> None:
        """No key to be sticky on — binding a placeholder would pin at random."""
        primary = TestAinvokeLlm._runnable(side_effect=ConnectionError("provider down"))
        fallback = self._bindable(AIMessage(content="ok"))

        await ainvoke_llm(
            primary,
            [HumanMessage(content="hi")],
            fallback=fallback,
            config=RunnableConfig(configurable={"user_id": USER_ID}),
            options=LLMInvokeOptions(meter_auxiliary=False),
        )

        fallback.bind.assert_not_called()


class TestTheSyncFallback:
    """invoke_llm's fallback branch: same session, label, error and served-model stamp as the async path."""

    @staticmethod
    def _failing_primary() -> NonCallableMagicMock:
        runnable = NonCallableMagicMock()
        runnable.invoke = MagicMock(side_effect=ConnectionError("provider down"))
        return runnable

    @staticmethod
    def _fallback() -> NonCallableMagicMock:
        runnable = TestFallbackHandover._bindable_runnable(AIMessage(content="ok"))
        # The binding names no model of its own; the client it wraps does.
        runnable.bound = ChatOpenRouter(model="fallback-model", api_key=SecretStr("k"))
        runnable.invoke = MagicMock(side_effect=lambda *_a, **_k: AIMessage(content="ok"))
        return runnable

    @patch("app.agents.llm.client.log")
    def test_the_fallback_binds_the_conversation_session_and_names_itself(
        self, mock_log: MagicMock
    ) -> None:
        fallback = self._fallback()

        result = invoke_llm(
            self._failing_primary(),
            "hi",
            fallback=fallback,
            config=RunnableConfig(configurable={"user_id": "u1", "session_id": "conv-1"}),
            label="memory_extraction",
            options=LLMInvokeOptions(max_attempts=1),
        )

        assert fallback.bind.call_args.kwargs == {"session_id": "conv-1"}
        assert isinstance(result, AIMessage)
        assert result.response_metadata["gaia_fallback_model"] == "fallback-model"
        assert mock_log.warning.call_args.kwargs["llm"] == {
            "label": "memory_extraction",
            "provider": "unknown",
            "model": "unknown",
            "fell_back": True,
        }
        assert mock_log.warning.call_args.kwargs["error_type"] == "ConnectionError"

    @pytest.mark.regression
    def test_the_downgrade_warning_never_carries_the_error_text(self) -> None:
        primary = self._failing_primary()
        primary.invoke = MagicMock(side_effect=ConnectionError(f"upstream reset on {USER_TEXT!r}"))

        with emitted_log_records() as records:
            invoke_llm(
                primary, "hi", fallback=self._fallback(), options=LLMInvokeOptions(max_attempts=1)
            )

        assert any("falling back" in record["message"] for record in records)
        assert USER_TEXT not in json.dumps(records)

    def test_an_explicit_sticky_session_outranks_the_runs(self) -> None:
        fallback = self._fallback()

        invoke_llm(
            self._failing_primary(),
            "hi",
            fallback=fallback,
            config=RunnableConfig(configurable={"user_id": "u1", "session_id": "conv-1"}),
            options=LLMInvokeOptions(max_attempts=1, sticky_session_id="explicit"),
        )

        assert fallback.bind.call_args.kwargs == {"session_id": "explicit"}

    def test_no_fallback_available_re_raises_the_primarys_error(self) -> None:
        with pytest.raises(ConnectionError, match="provider down"):
            invoke_llm(
                self._failing_primary(),
                "hi",
                fallback=lambda: None,
                options=LLMInvokeOptions(max_attempts=1),
            )

    def test_a_returned_call_counts_ok_for_its_lane_provider(self) -> None:
        primary = self._failing_primary()
        primary.invoke = MagicMock(return_value=AIMessage(content="ok"))
        before = _llm_call_counts("gemini")

        invoke_llm(primary, "hi", config=RunnableConfig(configurable={"provider": "gemini"}))

        assert _llm_call_counts("gemini") == {**before, "ok": before["ok"] + 1}

    def test_a_call_with_no_lane_counts_for_the_provider_its_client_talks_to(self) -> None:
        primary = NonCallableMagicMock(spec=ChatOpenRouter)
        primary.invoke = MagicMock(return_value=AIMessage(content="ok"))
        before = _llm_call_counts("openrouter")

        invoke_llm(primary, "hi")

        assert _llm_call_counts("openrouter") == {**before, "ok": before["ok"] + 1}

    def test_a_failed_call_counts_failed_for_its_lane_provider(self) -> None:
        before = _llm_call_counts("gemini")

        invoke_llm(
            self._failing_primary(),
            "hi",
            fallback=self._fallback(),
            config=RunnableConfig(configurable={"provider": "gemini"}),
        )

        assert _llm_call_counts("gemini") == {**before, "failed": before["failed"] + 1}

    def test_a_rate_limited_call_is_counted_apart_from_other_failures(self) -> None:
        rate_limited = _openrouter_429()
        primary = self._failing_primary()
        primary.invoke = MagicMock(side_effect=rate_limited)
        before = _llm_call_counts("openrouter")

        invoke_llm(
            primary,
            "hi",
            fallback=self._fallback(),
            config=RunnableConfig(configurable={"provider": "openrouter"}),
        )

        assert _llm_call_counts("openrouter") == {
            **before,
            "rate_limited": before["rate_limited"] + 1,
        }

    def test_one_attempt_means_the_provider_is_called_once(self) -> None:
        calls: list[object] = []

        def _down(prompt: object) -> AIMessage:
            calls.append(prompt)
            raise ConnectionError("provider down")

        with pytest.raises(ConnectionError, match="provider down"):
            invoke_llm(RunnableLambda(_down), "hi", options=LLMInvokeOptions(max_attempts=1))

        assert calls == ["hi"]


class TestAWorkersAiRateLimitSkipsTheRetries:
    """Workers AI limits per minute, so a retry seconds later fails again and only delays the fallback."""

    _REQUEST = httpx.Request("POST", "https://api.cloudflare.com/client/v4/accounts/a/ai/v1")
    _ON_WORKERS_AI = RunnableConfig(configurable={"provider": "cloudflare"})

    @classmethod
    def _rate_limited(cls) -> RateLimitError:
        return RateLimitError(
            "rate limiting",
            response=httpx.Response(429, request=cls._REQUEST),
            body={"errors": [{"message": "AiError: rate limiting", "code": 3040}]},
        )

    @classmethod
    def _server_error(cls) -> InternalServerError:
        return InternalServerError(
            "upstream error", response=httpx.Response(500, request=cls._REQUEST), body=None
        )

    @staticmethod
    def _failing(error: Exception) -> tuple[RunnableLambda[Any, AIMessage], list[int]]:
        attempts: list[int] = []

        def _call(_: Any) -> AIMessage:
            attempts.append(1)
            raise error

        return RunnableLambda(_call), attempts

    @staticmethod
    def _answering() -> RunnableLambda[Any, AIMessage]:
        return RunnableLambda(lambda _: AIMessage(content="fallback-ok"))

    @pytest.mark.regression
    async def test_a_rate_limit_is_tried_once_and_then_the_fallback_answers(self) -> None:
        primary, attempts = self._failing(self._rate_limited())

        reply = await ainvoke_llm(
            primary, "hi", fallback=self._answering(), config=self._ON_WORKERS_AI
        )

        assert len(attempts) == 1
        assert isinstance(reply, AIMessage)
        assert reply.content == "fallback-ok"

    @pytest.mark.regression
    def test_the_sync_call_tries_a_rate_limit_once_too(self) -> None:
        primary, attempts = self._failing(self._rate_limited())

        reply = invoke_llm(primary, "hi", fallback=self._answering(), config=self._ON_WORKERS_AI)

        assert len(attempts) == 1
        assert isinstance(reply, AIMessage)
        assert reply.content == "fallback-ok"

    async def test_a_server_error_is_still_retried_before_the_fallback(self) -> None:
        primary, attempts = self._failing(self._server_error())

        reply = await ainvoke_llm(
            primary, "hi", fallback=self._answering(), config=self._ON_WORKERS_AI
        )

        assert len(attempts) == LLM_RETRY_MAX_ATTEMPTS
        assert isinstance(reply, AIMessage)
        assert reply.content == "fallback-ok"

    async def test_a_rate_limit_with_no_fallback_is_still_retried(self) -> None:
        primary, attempts = self._failing(self._rate_limited())

        with pytest.raises(RateLimitError):
            await ainvoke_llm(primary, "hi", config=self._ON_WORKERS_AI)

        assert len(attempts) == LLM_RETRY_MAX_ATTEMPTS

    def test_the_sync_call_still_retries_a_rate_limit_with_no_fallback(self) -> None:
        primary, attempts = self._failing(self._rate_limited())

        with pytest.raises(RateLimitError):
            invoke_llm(primary, "hi", config=self._ON_WORKERS_AI)

        assert len(attempts) == LLM_RETRY_MAX_ATTEMPTS

    def test_the_retry_wrapper_retries_a_rate_limit_unless_told_not_to(self) -> None:
        """The fallback's own retries and the file summarizer take the default."""
        primary, attempts = self._failing(self._rate_limited())

        with pytest.raises(RateLimitError):
            with_llm_retry(primary).invoke("hi")

        assert len(attempts) == LLM_RETRY_MAX_ATTEMPTS

    async def test_another_providers_rate_limit_is_still_retried(self) -> None:
        primary, attempts = self._failing(self._rate_limited())

        await ainvoke_llm(
            primary,
            "hi",
            fallback=self._answering(),
            config=RunnableConfig(configurable={"provider": "openai"}),
        )

        assert len(attempts) == LLM_RETRY_MAX_ATTEMPTS


class TestTheInvokeTimeoutIsEnforced:
    """The caller's timeout is the ceiling on a whole attempt, retries included.

    Nothing else asserts it is applied: with the ceiling dropped, a provider
    that stops responding holds the turn open until the request dies somewhere
    upstream, and the user watches a chat that never finishes.
    """

    @staticmethod
    def _hanging_primary() -> NonCallableMagicMock:
        runnable = NonCallableMagicMock()
        runnable.ainvoke = AsyncMock(side_effect=never)
        return runnable

    async def test_a_provider_that_stops_answering_counts_as_a_failed_call(self) -> None:
        labels = {"provider": "gemini", "outcome": "failed"}
        before = REGISTRY.get_sample_value("gaia_llm_call_total", labels) or 0.0

        with pytest.raises(TimeoutError):
            await ainvoke_llm(
                self._hanging_primary(),
                [HumanMessage(content="hi")],
                config={"configurable": {"provider": "gemini"}},
                options=LLMInvokeOptions(timeout=0.05, meter_auxiliary=False),
            )

        assert REGISTRY.get_sample_value("gaia_llm_call_total", labels) == before + 1

    async def test_a_provider_that_stops_answering_hits_the_ceiling(self) -> None:
        with pytest.raises(TimeoutError):
            await ainvoke_llm(
                self._hanging_primary(),
                [HumanMessage(content="hi")],
                label="comms_agent",
                options=LLMInvokeOptions(timeout=0.05, meter_auxiliary=False),
            )


class _ReadTimeoutMidStream(httpx.AsyncByteStream):
    """A streamed reply whose socket read times out after the first SSE frame."""

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield _stream_frame("Hel")
        raise httpx.ReadTimeout("The read operation timed out")


def _stream_frame(content: str, finish: str | None = None) -> bytes:
    frame = {
        "id": "gen-1",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": DEFAULT_MODEL_NAME,
        "choices": [
            {
                "index": 0,
                "delta": {"role": "assistant", "content": content},
                "finish_reason": finish,
            }
        ],
    }
    return f"data: {json.dumps(frame)}\n\n".encode()


class TestAReadTimeoutMidStreamIsRetriedThenFallsBack:
    """The OpenRouter SDK lets a raw httpx.ReadTimeout escape a streamed reply; it is no TimeoutError.

    Drives the real streaming ChatOpenRouter and its SDK over an httpx mock
    transport, so the error surfaces exactly where the SDK raises it.
    """

    @staticmethod
    def _openrouter(replies: list[httpx.AsyncByteStream]) -> tuple[ChatOpenRouter, list[int]]:
        requests_served = [0]

        async def _reply(_request: httpx.Request) -> httpx.Response:
            requests_served[0] += 1
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, stream=replies.pop(0)
            )

        llm = without_sdk_retry(
            ChatOpenRouter(model=DEFAULT_MODEL_NAME, api_key=SecretStr("k"), streaming=True)
        )
        llm.client.sdk_configuration.async_client = httpx.AsyncClient(
            transport=httpx.MockTransport(_reply)
        )
        return llm, requests_served

    @pytest.mark.regression
    async def test_the_next_attempt_answers_after_a_mid_stream_read_timeout(self) -> None:
        whole_reply = httpx.ByteStream(_stream_frame("Hello", finish="stop") + b"data: [DONE]\n\n")
        llm, requests_served = self._openrouter([_ReadTimeoutMidStream(), whole_reply])

        result = await ainvoke_llm(
            llm, [HumanMessage(content="hi")], options=LLMInvokeOptions(meter_auxiliary=False)
        )

        assert isinstance(result, AIMessage)
        assert result.content == "Hello"
        assert requests_served[0] == 2

    @pytest.mark.regression
    async def test_the_fallback_answers_when_the_primary_read_times_out_mid_stream(self) -> None:
        llm, requests_served = self._openrouter([_ReadTimeoutMidStream()])

        result = await ainvoke_llm(
            llm,
            [HumanMessage(content="hi")],
            fallback=RunnableLambda(lambda _: AIMessage(content="fallback-ok")),
            options=LLMInvokeOptions(max_attempts=1, meter_auxiliary=False),
        )

        assert isinstance(result, AIMessage)
        assert result.content == "fallback-ok"
        assert requests_served[0] == 1

    @pytest.mark.parametrize(
        "error",
        [
            httpx.ConnectTimeout("connect"),
            httpx.ReadError("reset by peer"),
            httpx.RemoteProtocolError("peer closed connection mid-body"),
        ],
    )
    def test_a_dropped_connection_is_retried_and_then_falls_back(
        self, error: httpx.TransportError
    ) -> None:
        assert isinstance(error, LLM_RETRYABLE_EXCEPTIONS)
        assert isinstance(error, LLM_FALLBACK_EXCEPTIONS)

    @pytest.mark.parametrize(
        "error",
        [httpx.UnsupportedProtocol("ftp://"), httpx.LocalProtocolError("bad header")],
    )
    def test_a_misconfigured_request_is_neither_retried_nor_downgraded(
        self, error: httpx.TransportError
    ) -> None:
        assert not isinstance(error, LLM_RETRYABLE_EXCEPTIONS)
        assert not isinstance(error, LLM_FALLBACK_EXCEPTIONS)


def _completion_body(content: str) -> dict[str, object]:
    return {
        "id": "gen-1",
        "object": "chat.completion",
        "created": 1,
        "model": "@cf/test/model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }


class TestAStalledStreamFailsFastToTheFallback:
    """Workers AI held comms calls 236 s with no first token, then sent a 408; the fallback then answered in 3 s.

    Drives the real streaming ChatWorkersAI over an httpx mock transport, on a clock the stream
    moves: a silence lasts past the outer ceiling, so a call only that ends fails.
    """

    _DEADLINE = 20.0
    _REPLY_DEADLINE = 60.0
    _CEILING = 300.0
    _ON_WORKERS_AI = RunnableConfig(configurable={"provider": "cloudflare"})

    @pytest.fixture
    async def clock(self, monkeypatch: pytest.MonkeyPatch) -> LoopClock:
        clock = LoopClock(monkeypatch)
        clock.read_by(client_module)
        return clock

    @pytest.fixture
    def silence(self, clock: LoopClock) -> Callable[[], Awaitable[None]]:
        """Let the stall deadline pass, then the ceiling, each on its own."""

        async def silence() -> None:
            clock.move(self._DEADLINE)
            await quiet()
            clock.move(self._CEILING)
            await never()

        return silence

    @pytest.fixture
    def hung(self, clock: LoopClock) -> Callable[[], Awaitable[None]]:
        """Let a whole reply's deadline pass, then the ceiling, each on its own."""

        async def hung() -> None:
            clock.move(self._REPLY_DEADLINE)
            await quiet()
            clock.move(self._CEILING)
            await never()

        return hung

    @pytest.fixture(autouse=True)
    def _deadlines(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # raising=False: the regression proof runs these tests on a base without the deadlines.
        monkeypatch.setattr(
            client_module, "LLM_FIRST_CHUNK_DEADLINE_SECONDS", self._DEADLINE, raising=False
        )
        monkeypatch.setattr(
            client_module, "LLM_CHUNK_IDLE_DEADLINE_SECONDS", self._DEADLINE, raising=False
        )
        monkeypatch.setattr(
            client_module, "LLM_REPLY_DEADLINE_SECONDS", self._REPLY_DEADLINE, raising=False
        )

    async def _ask(self, clock: LoopClock, llm: Runnable, **kwargs: Any) -> tuple[Any, float]:
        started = clock.now()
        reply = await ainvoke_llm(
            llm,
            [HumanMessage(content="hi")],
            config=self._ON_WORKERS_AI,
            options=LLMInvokeOptions(timeout=self._CEILING, meter_auxiliary=False),
            **kwargs,
        )
        return reply, clock.now() - started

    @pytest.mark.regression
    async def test_a_stream_with_no_first_chunk_falls_back_within_the_deadline(
        self, clock: LoopClock, silence: Callable[[], Awaitable[None]]
    ) -> None:
        llm, requests_served = workers_ai_over([sse_response(SilentAfterStream(silent=silence))])
        labels = {"provider": "cloudflare", "outcome": "failed"}
        before = REGISTRY.get_sample_value("gaia_llm_call_total", labels) or 0.0

        with emitted_log_records() as records:
            reply, elapsed = await self._ask(
                clock, llm, fallback=RunnableLambda(lambda _: AIMessage(content="fallback-ok"))
            )

        assert reply.content == "fallback-ok"
        assert elapsed == pytest.approx(self._DEADLINE)
        assert requests_served[0] == 1
        assert REGISTRY.get_sample_value("gaia_llm_call_total", labels) == before + 1
        (downgrade,) = [r for r in records if "falling back" in r["message"]]
        assert downgrade["extra"]["error_type"] == "LLMStallError"
        assert downgrade["extra"]["error_family"] == "timeout"

    @pytest.mark.regression
    async def test_a_stream_that_goes_silent_mid_reply_falls_back_within_the_deadline(
        self, clock: LoopClock, silence: Callable[[], Awaitable[None]]
    ) -> None:
        llm, _ = workers_ai_over(
            [sse_response(SilentAfterStream(_stream_frame("Hel"), silent=silence))]
        )

        reply, elapsed = await self._ask(
            clock, llm, fallback=RunnableLambda(lambda _: AIMessage(content="fallback-ok"))
        )

        assert reply.content == "fallback-ok"
        assert elapsed == pytest.approx(self._DEADLINE)

    async def test_a_stall_with_no_fallback_is_retried_then_raised(
        self, clock: LoopClock, silence: Callable[[], Awaitable[None]]
    ) -> None:
        llm, requests_served = workers_ai_over(
            [sse_response(SilentAfterStream(silent=silence)) for _ in range(LLM_RETRY_MAX_ATTEMPTS)]
        )

        with pytest.raises(llm_exceptions.LLMStallError):
            await self._ask(clock, llm)

        assert requests_served[0] == LLM_RETRY_MAX_ATTEMPTS

    async def test_a_slow_steady_stream_outlasting_the_first_deadline_still_answers(
        self, clock: LoopClock
    ) -> None:
        async def slowly() -> None:
            clock.move(self._DEADLINE / 2)
            await quiet()

        frames = [_stream_frame(part) for part in ("He", "l", "l", "o")]
        steady = SilentAfterStream(
            *frames,
            _stream_frame("", finish="stop"),
            b"data: [DONE]\n\n",
            before_frame=slowly,
        )
        llm, _ = workers_ai_over([sse_response(steady)])

        reply, elapsed = await self._ask(clock, llm)

        assert reply.content == "Hello"
        assert elapsed > self._DEADLINE

    async def test_an_unstreamed_call_is_not_held_to_the_chunk_deadline(
        self, clock: LoopClock
    ) -> None:
        async def late() -> None:
            clock.move(self._DEADLINE * 2)
            await quiet()

        reply_body = httpx.Response(200, json=_completion_body("whole"))
        llm, _ = workers_ai_over([reply_body], streaming=False, before_reply=late)

        reply, _ = await self._ask(clock, llm)

        assert reply.content == "whole"

    @pytest.mark.regression
    async def test_an_unstreamed_call_that_never_answers_falls_back_within_its_own_deadline(
        self, clock: LoopClock, hung: Callable[[], Awaitable[None]]
    ) -> None:
        """Regression: a one-shot held the mail job 300 s, the whole call's ceiling, and it failed."""
        reply_body = httpx.Response(200, json=_completion_body("too late"))
        llm, requests_served = workers_ai_over([reply_body], streaming=False, before_reply=hung)

        reply, _ = await self._ask(
            clock, llm, fallback=RunnableLambda(lambda _: AIMessage(content="fallback-ok"))
        )

        assert reply.content == "fallback-ok"
        assert requests_served[0] == 1

    @pytest.mark.regression
    async def test_a_fallback_that_never_answers_is_asked_again(
        self, hung: Callable[[], Awaitable[None]]
    ) -> None:
        """Regression: the first provider refused at once and the second hung, so nothing was left to try."""
        answered = httpx.Response(200, json=_completion_body("second try"))
        silent, _ = workers_ai_over([answered], streaming=False, before_reply=hung)
        prompt, _ = workers_ai_over([answered], streaming=False)
        attempts = iter([silent, prompt])

        async def _second_provider(_: object) -> object:
            return await next(attempts).ainvoke([HumanMessage(content="hi")])

        def _refuses(_: object) -> object:
            raise httpx.ConnectError("no credit")

        reply = await ainvoke_llm(
            RunnableLambda(_refuses),
            [HumanMessage(content="hi")],
            fallback=RunnableLambda(_refuses, _second_provider),
            config=self._ON_WORKERS_AI,
            options=LLMInvokeOptions(timeout=self._CEILING, max_attempts=1, meter_auxiliary=False),
        )

        assert cast(AIMessage, reply).content == "second try"

    async def test_the_retry_wrapper_retries_a_stall_unless_told_not_to(
        self, silence: Callable[[], Awaitable[None]]
    ) -> None:
        """The fallback's own retries take the default: with no lane left, retrying is all it has."""
        llm, requests_served = workers_ai_over(
            [sse_response(SilentAfterStream(silent=silence)) for _ in range(LLM_RETRY_MAX_ATTEMPTS)]
        )

        with pytest.raises(llm_exceptions.LLMStallError):
            await with_llm_retry(llm).ainvoke([HumanMessage(content="hi")])

        assert requests_served[0] == LLM_RETRY_MAX_ATTEMPTS

    @pytest.mark.parametrize("asynchronous", [True, False])
    async def test_an_attempt_reaches_the_model_with_its_config_and_arguments(
        self, *, asynchronous: bool
    ) -> None:
        model = NonCallableMagicMock()
        model.ainvoke = AsyncMock(return_value=AIMessage(content="ok"))
        model.invoke = MagicMock(return_value=AIMessage(content="ok"))
        config = RunnableConfig(configurable={"thread_id": "t-1"})

        if asynchronous:
            await with_llm_retry(model).ainvoke("hi", config=config, stop=["END"])
            sent = model.ainvoke.call_args
        else:
            with_llm_retry(model).invoke("hi", config=config, stop=["END"])
            sent = model.invoke.call_args

        assert sent.kwargs["config"]["configurable"] == {"thread_id": "t-1"}
        assert sent.kwargs["stop"] == ["END"]

    def test_a_stall_is_a_timeout_that_is_retried_or_downgraded(self) -> None:
        stall = llm_exceptions.LLMStallError("silent")

        assert isinstance(stall, LLM_RETRYABLE_EXCEPTIONS)
        assert isinstance(stall, LLM_FALLBACK_EXCEPTIONS)


class TestTheStickyKeyNeverReachesANonOpenRouterFallback:
    """Binding OpenRouter's sticky session_id onto a Google client raises ValidationError before the request even leaves the process.

    Reachable two ways: the graph lane falls OpenRouter -> Gemini by
    LLM_PROVIDER_PRIORITY, and the memory lane's fallback is Gemini by design.
    Verified live against the real API: the memory fallback failed with
    "session_id: Extra inputs are not permitted".
    """

    @staticmethod
    def _non_openrouter_fallback(result: AIMessage) -> NonCallableMagicMock:
        """Build a fallback shaped like production's but on another provider.

        A real ChatGoogleGenerativeAI would be higher fidelity but its gRPC
        dependency segfaults mutmut's forking workers; the real client is
        covered by the live probe in the commit message instead.
        """

        runnable = NonCallableMagicMock(spec=RunnableBinding)
        runnable.bound = create_fake_llm(["ok"])
        runnable.bind = MagicMock(return_value=runnable)
        runnable.ainvoke = AsyncMock(return_value=result)
        return runnable

    def test_an_openrouter_runnable_is_recognised_through_its_wrappers(self) -> None:
        """The predicate must see through with_structured_output/bind_tools — a fallback is never a bare client."""
        from app.agents.llm.wire import is_openrouter_wire

        client = ChatOpenRouter(model="m", api_key=SecretStr("k"))

        assert is_openrouter_wire(client) is True
        assert is_openrouter_wire(client.bind_tools([])) is True
        assert is_openrouter_wire(client.with_structured_output(_Extracted)) is True

    @pytest.mark.regression
    def test_a_chatopenrouter_at_a_non_openrouter_base_is_not_openrouter_wire(self) -> None:
        """OpenAI rejects the unknown session_id kwarg, so only OpenRouter's own endpoint is wire."""
        from app.agents.llm.wire import is_openrouter_wire

        custom_openai = ChatOpenRouter(
            model="gpt-4.1-mini", api_key=SecretStr("k"), base_url="https://api.openai.com/v1"
        )

        assert is_openrouter_wire(custom_openai) is False
        assert is_openrouter_wire(custom_openai.bind_tools([])) is False

    @pytest.mark.regression
    def test_bind_session_id_skips_a_custom_openai_lane(self) -> None:
        """The endpoint, not the provider, gates binding session_id — OpenAI 400s the whole turn if bound."""
        from app.constants.llm import LLMProviderName
        from app.override.langgraph_bigtool.create_agent import _bind_session_id

        custom = ChatOpenRouter(
            model="gpt-4.1-mini", api_key=SecretStr("k"), base_url="https://api.openai.com/v1"
        ).bind_tools([])
        real = ChatOpenRouter(model="m", api_key=SecretStr("k")).bind_tools([])

        skipped = _bind_session_id(
            custom, {"provider": LLMProviderName.CUSTOM, "session_id": "conv-1"}, "comms"
        )
        bound = _bind_session_id(
            real, {"provider": LLMProviderName.OPENROUTER, "session_id": "conv-1"}, "comms"
        )

        assert getattr(skipped, "kwargs", {}).get("session_id") is None
        assert getattr(bound, "kwargs", {}).get("session_id") == "conv-1-comms"

    def test_another_provider_is_not_mistaken_for_openrouter(self) -> None:
        from app.agents.llm.wire import is_openrouter_wire

        other = create_fake_llm(["ok"])

        assert is_openrouter_wire(other) is False
        assert is_openrouter_wire(other.bind()) is False

    def test_the_walk_terminates_on_a_self_generating_object(self) -> None:
        from app.agents.llm.wire import is_openrouter_wire

        """A mock invents a fresh child for every attribute access, so an
        open-ended walk never converges — it hung this file's suite for eight
        minutes. The walk follows only the two real wrapper types, bounded."""
        assert is_openrouter_wire(NonCallableMagicMock()) is False

    def test_a_wrapper_stack_deeper_than_the_bound_is_not_assumed_openrouter(self) -> None:
        """Running out of hops means the walk never saw an OpenRouter client, so answering yes would bind session_id onto an unknown provider and fail."""
        from app.agents.llm.wire import _WIRE_WALK_MAX_HOPS, is_openrouter_wire

        node: Runnable = create_fake_llm(["ok"])
        for _ in range(_WIRE_WALK_MAX_HOPS + 1):
            binding = NonCallableMagicMock(spec=RunnableBinding)
            binding.bound = node
            node = binding

        assert is_openrouter_wire(node) is False

    async def test_a_gemini_fallback_is_invoked_without_the_sticky_key(self) -> None:
        """The regression itself: a Gemini structured fallback with a session on the config must reach the model, not raise on an unsupported argument."""
        primary = TestAinvokeLlm._runnable(side_effect=ConnectionError("aux down"))
        fallback = self._non_openrouter_fallback(AIMessage(content="ok"))

        await ainvoke_llm(
            primary,
            [HumanMessage(content="hi")],
            config=RunnableConfig(configurable={"user_id": USER_ID, "session_id": "memory-u1"}),
            fallback=fallback,
        )

        fallback.ainvoke.assert_awaited()
        fallback.bind.assert_not_called()

    async def test_an_openrouter_fallback_still_gets_its_sticky_key(self) -> None:
        """The gate must not disarm the behaviour it guards: a same-wire fallback still lands back on the conversation's provider."""
        primary = TestAinvokeLlm._runnable(side_effect=ConnectionError("provider down"))
        fallback = TestFallbackHandover._bindable_runnable(AIMessage(content="ok"))

        await ainvoke_llm(
            primary,
            [HumanMessage(content="hi")],
            fallback=fallback,
            config=RunnableConfig(configurable={"user_id": USER_ID, "session_id": "conv-1"}),
            options=LLMInvokeOptions(meter_auxiliary=False),
        )

        assert fallback.bind.call_args.kwargs == {"session_id": "conv-1"}


def _result(
    *,
    llm_output: dict[str, Any] | None = None,
    message: AIMessage | None = None,
) -> LLMResult:
    """One provider reply in the shape the callback contract delivers it."""
    generations = [[ChatGeneration(message=message)]] if message is not None else [[]]
    return LLMResult(generations=cast(Any, generations), llm_output=llm_output)


class TestReportedCost:
    """What OpenRouter says a call cost, dug out of whichever shape carries it.

    This is the number that replaces the flat pricing table, and the table is
    wrong by more than 10x depending on which upstream served the request — so
    every shape that can carry a price has to be read, and anything that is not
    a price has to come back as None rather than as a wrong number.
    """

    def test_a_non_streaming_reply_carries_the_price_in_llm_output(self) -> None:
        assert _reported_cost(_result(llm_output={"cost": 0.0042})) == 0.0042

    def test_the_price_is_also_read_from_the_token_usage_block(self) -> None:
        """The OpenAI-wire shape nests usage accounting under token_usage; a reader missing that level falls back to the table and mislogs the source."""
        assert _reported_cost(_result(llm_output={"token_usage": {"cost": 0.007}})) == 0.007

    def test_the_top_level_price_wins_over_the_nested_one(self) -> None:
        result = _result(llm_output={"cost": 0.001, "token_usage": {"cost": 0.009}})
        assert _reported_cost(result) == 0.001

    def test_a_streamed_reply_carries_the_price_on_the_message_instead(self) -> None:
        """Streaming leaves llm_output empty; ChatOpenRouter copies the figure onto the message's response_metadata."""
        streamed = AIMessage(content="x", response_metadata={"cost": 0.0055})
        assert _reported_cost(_result(llm_output={}, message=streamed)) == 0.0055

    def test_zero_is_a_real_price_and_is_not_confused_with_no_price(self) -> None:
        """Free and promotional routes genuinely cost 0; reading that as "no price reported" would fall back to the table and invent spend."""
        assert _reported_cost(_result(llm_output={"cost": 0})) == 0.0

    def test_a_reply_that_reported_no_price_returns_none(self) -> None:
        assert _reported_cost(_result(llm_output={})) is None
        assert _reported_cost(_result(llm_output=None)) is None
        assert _reported_cost(_result(llm_output={"token_usage": {}})) is None

    def test_an_unparseable_price_falls_through_to_the_next_shape(self) -> None:
        """A non-numeric value is not a price; it must not crash metering or be booked — the next shape, then the table, answers."""
        streamed = AIMessage(content="x", response_metadata={"cost": 0.002})
        assert _reported_cost(_result(llm_output={"cost": "n/a"}, message=streamed)) == 0.002
        assert _reported_cost(_result(llm_output={"cost": "n/a"})) is None
        # A structured value is a TypeError out of float(), not a ValueError —
        # catching only one of the two turns a malformed price into a crash on
        # a call the provider already served and charged for.
        assert _reported_cost(_result(llm_output={"cost": {"amount": 1}})) is None
        assert _reported_cost(_result(llm_output={"token_usage": {"cost": ["1"]}})) is None

    def test_a_generation_without_a_message_is_skipped_not_crashed(self) -> None:
        """Generations also holds plain Generation objects, which have no message at all."""
        assert _reported_cost(LLMResult(generations=[[Generation(text="x")]])) is None

    @pytest.mark.parametrize("poison", [float("inf"), float("-inf"), float("nan"), -0.5])
    def test_a_price_that_is_not_a_real_number_is_no_price(self, poison: float) -> None:
        """A negative or non-finite price would be summed across retries and land in a budget window; fall through to the table instead."""
        response = LLMResult(generations=[], llm_output={"cost": poison})

        assert _reported_cost(response) is None


class TestTheGenerationCallbackAccumulatesCostAcrossAttempts:
    """A retry or a fallback invokes the model more than once under ONE handler pair, so cost must accumulate like tokens do.

    Keeping only the last attempt's cost would book one attempt's dollars
    against several attempts' tokens, silently under-counting spend on
    exactly the calls that went wrong.
    """

    def test_one_attempt_reports_that_attempts_price(self) -> None:
        cb = _GenerationIdCallback()
        cb.on_llm_end(_result(llm_output={"cost": 0.004}))
        assert cb.cost == 0.004

    def test_a_retry_books_the_sum_of_every_attempt_not_just_the_last(self) -> None:
        cb = _GenerationIdCallback()
        cb.on_llm_end(_result(llm_output={"cost": 0.004}))
        cb.on_llm_end(_result(llm_output={"cost": 0.006}))
        assert cb.cost == pytest.approx(0.010)

    def test_an_unpriced_attempt_disqualifies_the_whole_call(self) -> None:
        """A partial sum is not the call's cost — booking it would confidently under-report spend, so the caller falls back to the table."""
        cb = _GenerationIdCallback()
        cb.on_llm_end(_result(llm_output={"cost": 0.004}))
        cb.on_llm_end(_result(llm_output={}))
        assert cb.cost is None

    def test_a_handler_that_never_ran_reports_no_price(self) -> None:
        assert _GenerationIdCallback().cost is None

    def test_capturing_a_price_never_costs_the_generation_id(self) -> None:
        """Both are read off the same reply; a mistake in one must not eat the other."""
        cb = _GenerationIdCallback()
        cb.on_llm_end(_result(llm_output={"id": "gen-1", "cost": 0.004}))
        assert (cb.generation_id, cb.cost) == ("gen-1", 0.004)


class TestAuxiliaryCostSource:
    """The auxiliary lane books a provider price only where it can honestly attribute one, and the llm_call event says which price it booked."""

    async def test_a_single_model_call_books_the_reported_price(self) -> None:
        handler = _usage_handler(gemini={"input_tokens": 10, "output_tokens": 2})

        with _metered_for_real() as rec, emitted_log_records() as records:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(cost=0.008),
            )

        assert rec.call_args.kwargs["provider_cost"] == 0.008
        assert [line["cost_source"] for line in _llm_call_lines(records)] == ["provider"]

    async def test_a_fan_out_across_models_falls_back_to_the_table(self) -> None:
        """One reported figure cannot attribute to one of several models, so every row prices from the table and the event must say so."""
        handler = _usage_handler(
            gemini={"input_tokens": 10, "output_tokens": 2},
            openrouter={"input_tokens": 20, "output_tokens": 4},
        )

        with _metered_for_real() as rec, emitted_log_records() as records:
            await _record_auxiliary_usage(
                handler,
                "memory_extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(cost=0.008),
            )

        assert [c.kwargs["provider_cost"] for c in rec.call_args_list] == [None, None]
        assert [line["cost_source"] for line in _llm_call_lines(records)] == ["table", "table"]

    async def test_no_reported_price_is_logged_as_the_table(self) -> None:
        handler = _usage_handler(gemini={"input_tokens": 10, "output_tokens": 2})

        with _metered_for_real() as rec, emitted_log_records() as records:
            await _record_auxiliary_usage(
                handler, "memory_extraction", USER_ID, context=_AUX_CONTEXT, facts=ResponseFacts()
            )

        assert rec.call_args.kwargs["provider_cost"] is None
        assert [line["cost_source"] for line in _llm_call_lines(records)] == ["table"]

    async def test_ainvoke_llm_hands_the_accumulated_price_to_the_metering(self) -> None:
        """The handler being right is worth nothing unless its value is forwarded — a hardcoded None would pass a kwarg-presence check."""

        with (
            patch("app.agents.llm.client._GenerationIdCallback") as cb_cls,
            patch("app.agents.llm.client._record_auxiliary_usage", new=AsyncMock()) as rec,
        ):
            cb_cls.return_value.facts = ResponseFacts(cost=0.0123)
            await ainvoke_llm(create_fake_llm(["ok"]), "hi", label="follow_up_actions")

        assert last_await(rec).kwargs["facts"].cost == 0.0123


class TestAuxiliaryGenerationIdAttribution:
    """Which upstream generation each auxiliary ledger row names.

    generation_id is the ONLY handle back to the upstream that served a
    call, and the ledger exists to be spot-audited against OpenRouter's
    generation-metadata endpoint. A row whose id is missing cannot be audited
    at all; a row carrying a NEIGHBOUR's id audits clean against a call that
    was never it, which is worse than carrying nothing. So each row must name
    its own call's generation or none.
    """

    async def test_the_ledger_row_carries_the_generation_id_its_log_line_reports(self) -> None:
        """Observed live: every auxiliary doc had no generation_id while its matching llm_call log line carried one — dropped on the way to the ledger."""
        handler = _usage_handler(gemini={"input_tokens": 10, "output_tokens": 2})

        with patch(f"{_CLIENT}.record_llm_call", new=AsyncMock(return_value=0.0)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory:extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(generation_id="gen-its-own"),
            )

        assert rec.call_args.kwargs["context"].generation_id == "gen-its-own"

    async def test_a_fan_out_across_models_attributes_the_generation_id_to_none_of_them(
        self,
    ) -> None:
        """One id cannot name two provider calls; stamping the single captured id onto every row would misattribute a generation it never served."""
        handler = _usage_handler(
            gemini={"input_tokens": 10, "output_tokens": 2},
            deepseek={"input_tokens": 5, "output_tokens": 1},
        )

        with patch(f"{_CLIENT}.record_llm_call", new=AsyncMock(return_value=0.0)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory:extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(generation_id="gen-one-of-them"),
            )

        assert [call.kwargs["context"].generation_id for call in rec.call_args_list] == [None, None]

    async def test_two_concurrent_auxiliary_calls_each_record_their_own_generation(self) -> None:
        """The cross-attribution guard: two one-shots in flight at once must not hand each other's generation ids to the ledger."""
        seen: dict[str, str | None] = {}

        async def _record(**kwargs: Any) -> float:
            # Yield mid-flight so the two calls genuinely interleave rather than
            # running to completion one after the other.
            await asyncio.sleep(0)
            seen[kwargs["context"].agent_name] = kwargs["context"].generation_id
            return 0.0

        with patch(f"{_CLIENT}.record_llm_call", new=AsyncMock(side_effect=_record)):
            await asyncio.gather(
                _record_auxiliary_usage(
                    _usage_handler(gemini={"input_tokens": 10, "output_tokens": 2}),
                    "memory:extraction",
                    USER_ID,
                    context=replace(_AUX_CONTEXT, agent_name="memory:extraction"),
                    facts=ResponseFacts(generation_id="gen-extraction"),
                ),
                _record_auxiliary_usage(
                    _usage_handler(gemini={"input_tokens": 7, "output_tokens": 3}),
                    "follow_up_actions",
                    USER_ID,
                    context=replace(_AUX_CONTEXT, agent_name="follow_up_actions"),
                    facts=ResponseFacts(generation_id="gen-followup"),
                ),
            )

        assert seen == {
            "memory:extraction": "gen-extraction",
            "follow_up_actions": "gen-followup",
        }


class TestFailedCallsReachTheLedger:
    """A provider call that never answered is still a fact about the system.

    Without error rows the ledger describes only the calls that worked, so a
    provider outage reads as a quiet dip in traffic instead of a spike in
    failures — and the one question you actually want answered during an
    incident ("what is failing, and how?") has no data behind it.
    """

    @staticmethod
    def _runnable(side_effect: Any) -> NonCallableMagicMock:
        runnable = NonCallableMagicMock()
        runnable.ainvoke = AsyncMock(side_effect=side_effect)
        return runnable

    async def test_a_failing_call_books_one_error_row_and_still_raises(self) -> None:
        """One row per call, not per attempt — the retry wrapper is already exhausted by the time this seam sees the exception; the caller still sees the error."""
        primary = self._runnable(TimeoutError("provider never answered"))

        with patch(f"{_CLIENT}.record_failed_llm_call", autospec=True) as failed:
            with pytest.raises(TimeoutError):
                await ainvoke_llm(primary, [HumanMessage(content="hi")], label="memory:extraction")

        failed.assert_called_once()
        context = failed.call_args.kwargs["context"]
        assert context.agent_name == "memory:extraction"
        # A failure is described like a success or the two cannot be compared.
        assert context.channel == "system"
        assert context.charge_to_budget is False

    async def test_the_error_row_names_the_surface_and_the_model_it_asked_for(self) -> None:
        """A failed call has no reply, so the row names only the intended model — and needs the surface to tell an outage from one broken client."""
        primary = self._runnable(TimeoutError("no answer"))
        primary.model_name = "deepseek/deepseek-v4-flash"
        config = RunnableConfig(
            configurable={"user_id": USER_ID, "conversation_source": "telegram"}
        )

        with patch(f"{_CLIENT}.record_failed_llm_call", autospec=True) as failed:
            with pytest.raises(TimeoutError):
                await ainvoke_llm(primary, [HumanMessage(content="hi")], config=config)

        assert failed.call_args.kwargs["model_name"] == "deepseek/deepseek-v4-flash"
        assert failed.call_args.kwargs["context"].channel == "telegram"

    async def test_the_error_row_classifies_the_failure_and_times_it(self) -> None:
        """error_family is what an operator groups by, and latency tells a fast death from a hang; the clock is pinned to avoid noise-scale ambiguity."""
        primary = self._runnable(TimeoutError("deadline exceeded"))
        clock = iter([100.0])
        config = RunnableConfig(configurable={"user_id": "u-7"})

        with (
            patch(f"{_CLIENT}.record_failed_llm_call", autospec=True) as failed,
            patch.object(time, "monotonic", lambda: next(clock, 100.4994)),
        ):
            with pytest.raises(TimeoutError):
                await ainvoke_llm(primary, [HumanMessage(content="hi")], config=config)

        assert isinstance(failed.call_args.kwargs["error"], TimeoutError)
        # Whose call failed — an error rate with no user cannot be triaged.
        assert failed.call_args.kwargs["user_id"] == "u-7"
        assert failed.call_args.kwargs["context"].duration_ms == 499

    async def test_a_failure_with_no_user_records_none_rather_than_a_string(self) -> None:
        """System lanes fail too. "None" would look like a real user id."""
        primary = self._runnable(TimeoutError("x"))

        with patch(f"{_CLIENT}.record_failed_llm_call", autospec=True) as failed:
            with pytest.raises(TimeoutError):
                await ainvoke_llm(primary, [HumanMessage(content="hi")])

        assert failed.call_args.kwargs["user_id"] is None

    async def test_a_cancelled_turn_is_not_recorded_as_a_provider_failure(self) -> None:
        """The user closing the tab is not the provider failing; recording it would inflate the error rate with our own cancellations."""
        primary = self._runnable(asyncio.CancelledError())

        with patch(f"{_CLIENT}.record_failed_llm_call", autospec=True) as failed:
            with pytest.raises(asyncio.CancelledError):
                await ainvoke_llm(primary, [HumanMessage(content="hi")])

        failed.assert_not_called()

    async def test_a_call_the_fallback_rescued_books_no_error_row(self) -> None:
        """The fallback answering IS the call succeeding; an error row here would double-count a turn the user got a reply for."""
        primary = self._runnable(ConnectionError("provider down"))
        fallback = NonCallableMagicMock()
        fallback.ainvoke = AsyncMock(return_value=AIMessage(content="rescued"))
        fallback.bind = MagicMock(return_value=fallback)

        with patch(f"{_CLIENT}.record_failed_llm_call", autospec=True) as failed:
            result = await ainvoke_llm(primary, [HumanMessage(content="hi")], fallback=fallback)

        assert isinstance(result, AIMessage)
        assert result.content == "rescued"
        failed.assert_not_called()


class TestRequestedModel:
    """What a failed call says it was going to ask for.

    There is no reply to read the served model off, so this is the only model
    identity an error row can carry — and a row that cannot name its model
    cannot answer "is one model failing, or all of them".
    """

    def test_a_chat_model_reports_its_model_name(self) -> None:
        runnable = NonCallableMagicMock()
        runnable.model_name = "deepseek/deepseek-v4-flash"

        assert _requested_model(runnable) == "deepseek/deepseek-v4-flash"

    def test_a_runnable_that_only_carries_model_is_still_read(self) -> None:
        """The auxiliary lane's with_structured_output wrapper exposes the model name under a different attribute than a bare chat model."""
        runnable = NonCallableMagicMock(spec=["model"])
        runnable.model = "gemini-3-pro"

        assert _requested_model(runnable) == "gemini-3-pro"

    def test_a_structured_output_sequence_reports_its_chat_models_name(self) -> None:
        """Regression: the sequence names no model, so a failed structured call was booked and logged as unknown."""
        structured = ChatOpenAI(model="gpt-x", api_key=SecretStr("k")).with_structured_output(
            _Extracted
        )

        assert _requested_model(structured) == "gpt-x"

    def test_a_runnable_that_names_no_model_is_unknown_not_a_crash(self) -> None:
        """Metering a failure must not itself fail — an unnameable model is recorded as unknown, which is still a row."""
        assert _requested_model(NonCallableMagicMock(spec=[])) == UNKNOWN_MODEL_NAME

    def test_a_blank_model_name_is_unknown_rather_than_empty(self) -> None:
        """An empty string would land in the ledger as a real-looking model that groups with nothing."""
        runnable = NonCallableMagicMock(spec=["model_name"])
        runnable.model_name = ""

        assert _requested_model(runnable) == UNKNOWN_MODEL_NAME


class TestAuxiliaryResponseFacts:
    """What the auxiliary seam learns from the provider's own reply.

    Three fields have now been lost at this exact seam in turn — the cost, the
    generation id, and the upstream name — each because the callback captured
    only what someone needed that week. Live evidence: all 27 calls in a session
    were served by Baidu and the ledger knew it for 11, because the 16 auxiliary
    rows had no provider at all. The callback reads the whole reply once so the
    next field is not a fourth incident.
    """

    @staticmethod
    def _llm_result(**metadata: Any) -> LLMResult:
        message = AIMessage(content="hi", response_metadata=dict(metadata))
        return LLMResult(generations=cast(Any, [[ChatGeneration(message=message)]]))

    def test_a_callback_that_never_ran_reports_nothing_known(self) -> None:
        """Every field must start as None, not empty string, so the ledger can distinguish "the provider did not say" from a real blank value."""
        facts = _GenerationIdCallback().facts

        assert facts.generation_id is None
        assert facts.provider is None
        assert facts.finish_reason is None
        assert facts.cost is None

    def test_the_upstream_name_is_read_off_the_reply(self) -> None:
        callback = _GenerationIdCallback()

        callback.on_llm_end(self._llm_result(**{PROVIDER_NAME_METADATA_KEY: "Baidu"}))

        assert callback.provider == "Baidu"

    def test_the_aggregator_is_still_not_an_upstream(self) -> None:
        callback = _GenerationIdCallback()

        callback.on_llm_end(self._llm_result(**{PROVIDER_NAME_METADATA_KEY: "openrouter"}))

        assert callback.provider is None

    def test_a_reply_that_names_no_upstream_reports_none(self) -> None:
        callback = _GenerationIdCallback()

        callback.on_llm_end(self._llm_result())

        assert callback.provider is None

    def test_the_finish_reason_is_read_from_generation_info_alone(self) -> None:
        """The non-streaming path leaves finish_reason in generation_info, never the message — reading only the message reports nothing here."""
        message = AIMessage(content="hi")
        generation = ChatGeneration(message=message, generation_info={"finish_reason": "length"})
        callback = _GenerationIdCallback()

        callback.on_llm_end(LLMResult(generations=cast(Any, [[generation]])))

        assert callback.finish_reason == "length"

    def test_a_generation_carrying_no_message_does_not_stop_the_scan(self) -> None:
        """Completion-model generations have no message; stopping at the first would skip the chat generation behind it that names the upstream."""
        plain = Generation(text="raw")
        chat = ChatGeneration(
            message=AIMessage(content="hi", response_metadata={PROVIDER_NAME_METADATA_KEY: "Baidu"})
        )
        callback = _GenerationIdCallback()

        callback.on_llm_end(LLMResult(generations=cast(Any, [[plain, chat]])))

        assert callback.provider == "Baidu"

    def test_the_finish_reason_is_read_off_the_reply(self) -> None:
        """The non-streaming path leaves it in generation_info, which never reaches an AIMessage — but the LLMResult here has it."""
        callback = _GenerationIdCallback()

        callback.on_llm_end(self._llm_result(finish_reason="length"))

        assert callback.finish_reason == "length"

    async def test_the_auxiliary_ledger_row_records_the_upstream(self) -> None:
        """End to end through the aux route: the seam that already extracts cost and generation id now hands the provider through too."""
        handler = UsageMetadataCallbackHandler()
        handler.usage_metadata = {
            "gemini": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
        }

        with patch(f"{_CLIENT}.record_llm_call", new=AsyncMock(return_value=0.0)) as rec:
            await _record_auxiliary_usage(
                handler,
                "memory:extraction",
                USER_ID,
                context=_AUX_CONTEXT,
                facts=ResponseFacts(generation_id="gen-1", provider="Baidu", finish_reason="stop"),
            )

        context = rec.call_args.kwargs["context"]
        assert context.provider == "Baidu"
        assert context.finish_reason == "stop"


class TestWithUsageHandler:
    """Attaching the metering handler without disturbing the caller's config.

    Every auxiliary call is metered through the handler this attaches, so a
    branch that drops it makes that call's spend invisible — and one that
    mutates the caller's object corrupts a config shared across calls.
    """

    def test_a_config_with_no_callbacks_gets_the_handler(self) -> None:
        handler = UsageMetadataCallbackHandler()

        merged = _with_usage_handler(RunnableConfig(), handler)

        assert merged["callbacks"] == [handler]

    def test_an_existing_callback_list_is_appended_to_not_replaced(self) -> None:
        """Replacing it would silently drop the caller's own callbacks — tracing, streaming — while still metering correctly, so nothing fails."""
        existing = UsageMetadataCallbackHandler()
        handler = UsageMetadataCallbackHandler()

        merged = _with_usage_handler(RunnableConfig(callbacks=[existing]), handler)

        assert merged["callbacks"] == [existing, handler]

    def test_the_callers_config_is_never_mutated(self) -> None:
        """Several callers pass a shared module-level constant; mutating it would attach one call's handler to every later call."""
        original = RunnableConfig(callbacks=[])
        handler = UsageMetadataCallbackHandler()

        _with_usage_handler(original, handler)

        assert original["callbacks"] == []

    def test_a_live_manager_is_copied_and_extended(self) -> None:
        """Graph nodes forward a config whose callbacks is a live manager; mutating it in place would leak this call's handler into the graph run."""
        manager = MagicMock(spec=BaseCallbackManager)
        copied = MagicMock()
        manager.copy.return_value = copied
        handler = UsageMetadataCallbackHandler()

        merged = _with_usage_handler(RunnableConfig(callbacks=manager), handler)

        manager.copy.assert_called_once()
        copied.add_handler.assert_called_once_with(handler, inherit=True)
        assert merged["callbacks"] is copied

    def test_no_handler_returns_the_config_untouched(self) -> None:
        """The graph lane meters itself and passes None — attaching anything here would book every graph call a second time."""
        config = RunnableConfig(callbacks=[])

        assert _with_usage_handler(config, None) is config

    def test_no_handler_and_no_config_still_yields_a_config(self) -> None:
        assert _with_usage_handler(None, None) == RunnableConfig()


@pytest.mark.unit
class TestIsOpenAIWire:
    """is_openai_wire decides whether prompt_cache_key may be bound; only OpenAI's own API takes it."""

    def test_default_base_is_openai(self) -> None:
        assert wire_module.is_openai_wire(ChatOpenAI(model="m", api_key=SecretStr("k")))

    def test_an_explicit_openai_base_is_openai(self) -> None:
        node = ChatOpenAI(model="m", api_key=SecretStr("k"), base_url="https://api.openai.com/v1")
        assert wire_module.is_openai_wire(node) is True

    def test_another_openai_compatible_base_is_not_openai(self) -> None:
        node = ChatOpenAI(model="m", api_key=SecretStr("k"), base_url="http://127.0.0.1:8787/v1")
        assert wire_module.is_openai_wire(node) is False

    def test_a_proxy_path_naming_openai_is_not_openai(self) -> None:
        node = ChatOpenAI(
            model="m", api_key=SecretStr("k"), base_url="https://proxy.example/api.openai.com/v1"
        )
        assert wire_module.is_openai_wire(node) is False

    def test_a_non_openai_client_is_not_openai(self) -> None:
        assert (
            wire_module.is_openai_wire(ChatOpenRouter(model="m", api_key=SecretStr("k"))) is False
        )


@pytest.mark.unit
class TestBindStickySession:
    """Each endpoint gets the sticky key in the one form it speaks, read through tool-bound wrappers."""

    @staticmethod
    def _bound(runnable: object) -> dict[str, object]:
        assert isinstance(runnable, RunnableBinding)
        return dict(runnable.kwargs)

    def test_an_openai_client_gets_the_key_as_its_prompt_cache_key(self) -> None:
        node = ChatOpenAI(model="m", api_key=SecretStr("k")).bind_tools([])

        bound = wire_module.bind_sticky_session(node, "conv-1")

        assert self._bound(bound)["prompt_cache_key"] == "conv-1"

    def test_an_openai_cache_key_at_the_limit_is_bound_as_it_is(self) -> None:
        key = "k" * OPENAI_PROMPT_CACHE_KEY_MAX_CHARS

        bound = wire_module.bind_sticky_session(ChatOpenAI(model="m", api_key=SecretStr("k")), key)

        assert self._bound(bound)["prompt_cache_key"] == key

    def test_an_openai_cache_key_past_the_limit_is_bound_as_its_digest(self) -> None:
        key = "k" * (OPENAI_PROMPT_CACHE_KEY_MAX_CHARS + 1)

        bound = wire_module.bind_sticky_session(ChatOpenAI(model="m", api_key=SecretStr("k")), key)

        assert self._bound(bound)["prompt_cache_key"] == hashlib.sha256(key.encode()).hexdigest()

    def test_opencodes_gateway_gets_the_key_as_its_session_header(self) -> None:
        node = ChatOpenAI(
            model="m", api_key=SecretStr("k"), base_url=f"https://{OPENCODE_HOST}/zen/v1"
        ).bind_tools([])

        bound = wire_module.bind_sticky_session(node, "conv-1")

        assert self._bound(bound) == {
            "tools": [],
            "extra_headers": {OPENCODE_SESSION_HEADER: "conv-1"},
        }

    def test_a_client_that_marks_its_shared_prefix_gets_no_key(self) -> None:
        """Regression: a key per conversation gave every conversation a cache of its own, so each began cold."""
        node = ChatOpenAIDirect(model="gpt-6-luna", api_key=SecretStr("k")).bind_tools([])

        assert wire_module.bind_sticky_session(node, "conv-1") is node

    def test_a_model_without_breakpoints_keeps_its_key(self) -> None:
        node = ChatOpenAIDirect(model="gpt-5.5", api_key=SecretStr("k")).bind_tools([])

        bound = wire_module.bind_sticky_session(node, "conv-1")

        assert self._bound(bound)["prompt_cache_key"] == "conv-1"

    def test_an_endpoint_that_speaks_none_of_them_is_left_unbound(self) -> None:
        node = ChatOpenAI(model="m", api_key=SecretStr("k"), base_url="http://127.0.0.1:8787/v1")

        assert wire_module.bind_sticky_session(node, "conv-1") is node


@pytest.mark.unit
class TestBindToolPlacements:
    """Only OpenAI's Responses API takes a tool mid-input; every other client reads it from the tools list."""

    PLACED: ClassVar[dict[str, str]] = {"get_weather": "message-1"}

    def test_the_direct_openai_client_is_told_where_each_tool_goes(self) -> None:
        node = ChatOpenAIDirect(model="gpt-6-luna", api_key=SecretStr("k")).bind_tools([])

        bound = wire_module.bind_tool_placements(node, self.PLACED)

        assert isinstance(bound, RunnableBinding)
        assert bound.kwargs == {"tools": [], "tool_placements": self.PLACED}
        assert wire_module.bind_tool_placements(node, {}) is node

    @pytest.mark.parametrize(
        "client",
        [
            ChatOpenRouter(model="openai/gpt-6-luna", api_key=SecretStr("k")),
            ChatWorkersAI(model="m", api_key=SecretStr("k"), base_url="https://workers.example/v1"),
            ChatGoogleGenerativeAI(model="gemini-x", google_api_key=SecretStr("k")),
            ChatOpenAI(model="llama", api_key=SecretStr("k"), base_url="http://127.0.0.1:11434/v1"),
            ChatOpenAI(model="gpt-6-luna", api_key=SecretStr("k")),
            ChatOpenAIDirect(model="gpt-5.5", api_key=SecretStr("k")),
        ],
        ids=["openrouter", "workers-ai", "gemini", "ollama", "chat-completions", "older-openai"],
    )
    def test_every_other_client_is_sent_nothing_it_does_not_know(
        self, client: BaseChatModel
    ) -> None:
        node = client.bind_tools([_Closing])

        assert wire_module.bind_tool_placements(node, self.PLACED) is node


@pytest.mark.unit
class TestIsOpenrouterWire:
    """is_openrouter_wire decides whether the sticky session_id may be bound.

    Only true when the client talks to OpenRouter's own endpoint — a ChatOpenRouter
    aimed at another OpenAI-compatible base (the DEV_LLM_* lane) must say no, since
    that endpoint rejects the unknown session_id argument.
    """

    def test_default_base_is_openrouter(self) -> None:
        # No base set = OpenRouter's own default endpoint.
        node = ChatOpenRouter(model="m", api_key=SecretStr("k"))
        assert wire_module.is_openrouter_wire(node) is True

    def test_explicit_openrouter_base_is_openrouter(self) -> None:
        # base set but pointing at openrouter.ai — exercises the substring match,
        # which the default-None case never reaches.
        node = ChatOpenRouter(
            model="m", api_key=SecretStr("k"), base_url="https://openrouter.ai/api/v1"
        )
        assert wire_module.is_openrouter_wire(node) is True

    def test_non_openrouter_base_is_not_openrouter(self) -> None:
        # A ChatOpenRouter aimed at another OpenAI-compatible endpoint is NOT
        # OpenRouter — kills the getattr-name and base-is-None-only mutants.
        node = ChatOpenRouter(
            model="m", api_key=SecretStr("k"), base_url="https://api.openai.com/v1"
        )
        assert wire_module.is_openrouter_wire(node) is False

    def test_a_proxy_path_naming_openrouter_is_not_openrouter(self) -> None:
        node = ChatOpenRouter(
            model="m", api_key=SecretStr("k"), base_url="https://proxy.example/openrouter.ai/v1"
        )
        assert wire_module.is_openrouter_wire(node) is False

    def test_walks_through_a_binding_to_a_non_openrouter_client(self) -> None:
        inner = ChatOpenRouter(
            model="m", api_key=SecretStr("k"), base_url="https://api.openai.com/v1"
        )
        binding = NonCallableMagicMock(spec=RunnableBinding)
        binding.bound = inner
        assert wire_module.is_openrouter_wire(binding) is False


_NO_LANE: RunnableConfig | None = None


@pytest.mark.unit
class TestCallProvider:
    """_call_provider names the provider a call's counter is labelled with."""

    @staticmethod
    def _on(provider: str) -> RunnableConfig:
        return {"configurable": {"provider": provider}}

    def test_the_lane_named_in_the_config_outranks_the_client(self) -> None:
        client = ChatOpenRouter(model="m", api_key=SecretStr("k"))
        assert client_module._call_provider(client, self._on("custom")) is LLMProviderName.CUSTOM

    def test_a_lane_name_that_is_no_provider_falls_back_to_the_client(self) -> None:
        client = ChatOpenRouter(model="m", api_key=SecretStr("k"))
        provider = client_module._call_provider(client, self._on("not-a-provider"))
        assert provider is LLMProviderName.OPENROUTER

    @pytest.mark.parametrize(
        ("client", "provider"),
        [
            (ChatOpenRouter(model="m", api_key=SecretStr("k")), LLMProviderName.OPENROUTER),
            (ChatGoogleGenerativeAI(model="m", api_key=SecretStr("k")), LLMProviderName.GEMINI),
            (
                ChatWorkersAI(
                    model="m", api_key=SecretStr("k"), base_url="https://api.cloudflare.com/v1"
                ),
                LLMProviderName.CLOUDFLARE,
            ),
            (ChatOpenAI(model="m", api_key=SecretStr("k")), LLMProviderName.OPENAI),
            (
                ChatOpenAI(model="m", api_key=SecretStr("k"), base_url="http://127.0.0.1:8787/v1"),
                None,
            ),
            (RunnableLambda(lambda prompt: prompt), None),
        ],
    )
    def test_with_no_lane_the_client_class_names_the_provider(
        self, client: Runnable, provider: LLMProviderName | None
    ) -> None:
        assert client_module._call_provider(client, _NO_LANE) is provider

    def test_a_tool_bound_client_is_still_named_by_the_model_under_it(self) -> None:
        bound = ChatOpenRouter(model="m", api_key=SecretStr("k")).bind(stop=["x"])
        assert client_module._call_provider(bound, _NO_LANE) is LLMProviderName.OPENROUTER


class TestInvokeContextCauseSeq:
    def test_an_auxiliary_call_in_a_chat_step_is_stamped_with_the_seq_that_caused_it(self) -> None:
        step = {"epoch": 1, "batch_start": 2, "cause_through": 9, "answers": [], "asked": True}

        context = client_module._invoke_context(
            {"configurable": {"conversation_step": step}},
            "memory_extraction",
            background=True,
            duration_ms=None,
        )

        assert context.cause_seq == 9

    def test_an_auxiliary_call_outside_a_chat_step_has_none(self) -> None:
        context = client_module._invoke_context(
            {"configurable": {}}, "memory_extraction", background=True, duration_ms=None
        )

        assert context.cause_seq is None


def test_openrouter_without_a_key_fails_naming_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module.settings, "GAIA_SIM_MODE", False)
    config = MagicMock(base_url=None, model="a-model", api_key=None)
    monkeypatch.setattr(client_module, "_require_provider_config", MagicMock(return_value=config))

    with pytest.raises(RuntimeError, match=r"^OPENROUTER_API_KEY is not set$"):
        client_module.init_openrouter_llm().loader_func()


def test_a_provider_with_no_chat_model_says_so() -> None:
    with pytest.raises(RuntimeError, match=r"^this provider has no chat model$"):
        client_module._named(None)


def test_a_silent_metered_call_still_names_who_pays() -> None:
    assert client_module.silent_metered_config("u-1")["configurable"] == {"user_id": "u-1"}
