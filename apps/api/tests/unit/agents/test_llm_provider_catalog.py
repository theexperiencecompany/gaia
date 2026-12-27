"""Every LLM role on a single configured provider, and production's routing pinned verbatim.

A self-hosted instance configured with only OpenAI, Gemini, Ollama or a custom
endpoint must run comms, the executor and every one-shot role on it — and fail
loud, naming the role, when none of them can. Production must not move at all.
"""

from collections.abc import Callable, Iterator
from typing import TypeVar, cast

from langchain_core.language_models import BaseChatModel, LanguageModelLike
from langchain_core.runnables.configurable import RunnableConfigurableFields
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from langchain_openrouter import ChatOpenRouter
from pydantic import SecretStr
import pytest

from app.agents.llm import client as client_module, lane as lane_module
from app.agents.llm.client import (
    _build_default_llm,
    _build_gemini_one_shot,
    _build_openai_wire_one_shot,
    _get_ordered_providers,
    chat_model,
    init_cloudflare_llm,
    init_custom_llm,
    init_gemini_llm,
    init_llm,
    init_ollama_llm,
    init_openai_llm,
    init_openrouter_llm,
    memory_lane_available,
    one_shot_route,
    provider_configured,
    resolve_model,
)
from app.agents.llm.exceptions import LLMNotConfiguredError
from app.agents.llm.lane import AgentRole, resolve_lane
from app.agents.llm.types import ProviderLLM
from app.agents.llm.workers_ai import ChatWorkersAI
from app.config.settings import settings
from app.constants.llm import (
    CLOUDFLARE_MAX_OUTPUT_TOKENS,
    DEFAULT_LLM_TEMPERATURE,
    DEFAULT_MAX_TOKENS,
    HELPER_MAX_OUTPUT_TOKENS,
    LLMProviderName,
    ModelUse,
    ReasoningLevel,
)
from app.constants.providers import (
    LLM_MODEL_PROFILES,
    LLM_PROVIDER_PRIORITY,
    CredentialProviderName,
)
from app.core.lazy_loader import LazyLoader
from app.models.payment_models import PlanType
from app.services.payments.payment_service import payment_service
from app.services.providers.provider_credentials_service import ProviderConfig, resolved_configs

_LLM_REGISTRY_KEYS = {
    LLMProviderName.OPENROUTER: "openrouter_llm",
    LLMProviderName.GEMINI: "gemini_llm",
    LLMProviderName.OPENAI: "openai_llm",
    LLMProviderName.OLLAMA: "ollama_llm",
    LLMProviderName.CUSTOM: "custom_llm",
    LLMProviderName.CLOUDFLARE: "cloudflare_llm",
}


def _config(
    api_key: str | None = None, base_url: str | None = None, model: str | None = None
) -> ProviderConfig:
    return ProviderConfig(api_key=api_key, base_url=base_url, model=model, preset=None)


_OPENROUTER = _config(api_key="sk-or")
_GEMINI = _config(api_key="g-key")
_OPENAI = _config(api_key="sk-openai")
_OLLAMA = _config(base_url="http://127.0.0.1:11434", model="qwen3:8b")
_CUSTOM = _config(api_key="sk-custom", base_url="https://llm.example.com/v1", model="my-model")


_ClientT = TypeVar("_ClientT", bound=BaseChatModel)


class _Registry:
    """The lazy-provider registry: one placeholder client per registered LLM name."""

    def get(self, key: str) -> object:
        if key not in _LLM_REGISTRY_KEYS.values():
            raise KeyError(key)
        return object()


def _default_client(lazy: LazyLoader[LanguageModelLike], kind: type[_ClientT]) -> _ClientT:
    """Load a provider's configurable client and return the concrete client it defaults to."""
    configurable = lazy.loader_func()
    assert isinstance(configurable, RunnableConfigurableFields)
    assert isinstance(configurable.default, kind)
    return configurable.default


@pytest.fixture(autouse=True)
def _instance(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Resolve every credential to nothing, so each test configures exactly what it names."""
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setattr(settings, "DEV_DEFAULT_MODEL", None)
    monkeypatch.setattr(client_module, "providers", _Registry())
    resolved_configs.clear()
    resolved_configs.update(dict.fromkeys(CredentialProviderName))
    for builder in (_build_default_llm, _build_gemini_one_shot, _build_openai_wire_one_shot):
        builder.cache_clear()
    yield
    resolved_configs.clear()


def _configure(env: str, monkeypatch: pytest.MonkeyPatch, **configs: ProviderConfig) -> None:
    monkeypatch.setattr(settings, "ENV", env)
    resolved_configs.update({CredentialProviderName(name): cfg for name, cfg in configs.items()})


class TestProductionRoutingIsPinned:
    """The hosted routing, spelled as literals so a catalog edit cannot move it silently."""

    @pytest.fixture(autouse=True)
    def _hosted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Production reads keys from the environment only, never the snapshot.
        monkeypatch.setattr(settings, "ENV", "production")
        monkeypatch.setattr(settings, "AUTH_MODE", "workos")
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or")
        monkeypatch.setattr(settings, "OPENROUTER_BASE_URL", None)
        monkeypatch.setattr(settings, "GOOGLE_API_KEY", "g-key")
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-openai")

    async def test_comms_runs_openai_gpt_5_6_luna(self) -> None:
        lane, _ = await resolve_lane(None, AgentRole.COMMS)

        assert (lane.provider, lane.model, lane.reasoning) == ("openai", "gpt-5.6-luna", None)

    @pytest.mark.parametrize("role", [AgentRole.EXECUTOR, AgentRole.SUBAGENT])
    async def test_work_tiers_run_openai_gpt_6_luna_at_medium_reasoning(
        self, role: AgentRole
    ) -> None:
        lane, _ = await resolve_lane(None, role)

        assert (lane.provider, lane.model, lane.reasoning) == (
            "openai",
            "gpt-6-luna",
            {"effort": "medium"},
        )

    async def test_a_paying_executor_runs_openai_gpt_6_luna(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _plan(_user_id: str) -> PlanType:
            return PlanType.PRO

        monkeypatch.setattr(payment_service, "get_cached_plan_type", _plan)

        lane, _ = await resolve_lane("u1", AgentRole.EXECUTOR)

        assert (lane.provider, lane.model) == ("openai", "gpt-6-luna")

    async def test_executor_falls_back_to_openrouter(self) -> None:
        lane, _ = await resolve_lane(None, AgentRole.EXECUTOR)
        fallback = lane.fallback()

        assert fallback is not None
        assert (fallback.provider, fallback.model) == ("openrouter", "openai/gpt-6-luna")

    async def test_comms_falls_back_to_openrouter(self) -> None:
        lane, _ = await resolve_lane(None, AgentRole.COMMS)
        fallback = lane.fallback()

        assert fallback is not None
        assert (fallback.provider, fallback.model) == (
            "openrouter",
            "openai/gpt-6-luna",
        )

    @pytest.mark.parametrize(
        ("use", "expected"),
        [
            (ModelUse.HELPER, ("openai", "gpt-6-luna")),
            (ModelUse.JUDGE, ("openrouter", "google/gemini-3.5-flash-lite")),
            (ModelUse.MEMORY, ("gemini", "gemini-3.1-flash-lite")),
            (ModelUse.VISION, ("gemini", "gemini-3.1-flash-lite")),
        ],
    )
    def test_one_shot_routes(self, use: ModelUse, expected: tuple[str, str]) -> None:
        assert one_shot_route(use) == expected

    def test_judge_keeps_its_openrouter_fallback_models(self) -> None:
        judge = resolve_model(ModelUse.JUDGE)

        assert isinstance(judge, ChatOpenRouter)
        assert (judge.model_kwargs or {})["models"] == [
            "google/gemini-3.5-flash-lite",
            "openai/gpt-6-luna",
        ]

    async def test_without_openai_the_executor_runs_openrouter(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "OPENAI_API_KEY", None)

        lane, _ = await resolve_lane(None, AgentRole.EXECUTOR)

        assert (lane.provider, lane.model) == ("openrouter", "openai/gpt-6-luna")

    async def test_a_paying_executor_without_an_openai_key_runs_a_configured_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _plan(_user_id: str) -> PlanType:
            return PlanType.PRO

        monkeypatch.setattr(payment_service, "get_cached_plan_type", _plan)
        monkeypatch.setattr(settings, "OPENAI_API_KEY", None)

        lane, plan = await resolve_lane("u1", AgentRole.EXECUTOR)

        assert (lane.provider, lane.model) == ("openrouter", "openai/gpt-6-luna")
        assert plan == PlanType.PRO

    def test_openai_is_registered_as_the_primary(self) -> None:
        available = {
            LLMProviderName(name): cast(ProviderLLM, object())
            for name in ("openai", "gemini", "openrouter")
        }

        ordered = _get_ordered_providers(available, None, True)

        assert [p.name for p in ordered] == ["openai", "openrouter", "gemini"]

    async def test_comms_ignores_a_stored_openai_model(self) -> None:
        resolved_configs[CredentialProviderName.OPENAI] = _config(
            api_key="sk-openai", model="gpt-4o"
        )

        lane, _ = await resolve_lane(None, AgentRole.COMMS)
        chat = _default_client(client_module.init_openai_llm(), ChatOpenAI)

        assert lane.model == "gpt-5.6-luna"
        assert chat.model_name == "gpt-6-luna"
        assert chat_model(LLMProviderName.OPENAI) == "gpt-6-luna"

    def test_a_missing_hosted_key_is_never_routed_around(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)

        assert one_shot_route(ModelUse.MEMORY) is None
        with pytest.raises(LLMNotConfiguredError, match="memory"):
            resolve_model(ModelUse.MEMORY)


# Vision stays on the model the catalog vetted for it; text roles take the chat model.
_OPENAI_ONE_SHOT_MODELS = {
    ModelUse.HELPER: "gpt-6-luna",
    ModelUse.JUDGE: "gpt-6-luna",
    ModelUse.MEMORY: "gpt-6-luna",
    ModelUse.VISION: "gpt-5.6-luna",
}

_CLOUDFLARE_MODEL = "@cf/deepseek-ai/deepseek-v4.1-flash-1017"
_CLOUDFLARE_URL = "https://api.cloudflare.com/client/v4/accounts/acct-1/ai/v1"


@pytest.fixture
def hosted_with_cloudflare(monkeypatch: pytest.MonkeyPatch) -> None:
    """Production with every hosted provider keyed, Workers AI credentials included."""
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "AUTH_MODE", "workos")
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or")
    monkeypatch.setattr(settings, "OPENROUTER_BASE_URL", None)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "g-key")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-openai")
    monkeypatch.setattr(settings, "CLOUDFLARE_AI_ACCOUNT_ID", "acct-1")
    monkeypatch.setattr(settings, "CLOUDFLARE_AI_API_TOKEN", "cf-token")


@pytest.mark.usefixtures("hosted_with_cloudflare")
class TestCloudflareConfiguredButNotOverriding:
    """Workers AI credentials alone change nothing: it serves only once listed as an override."""

    async def test_agent_tiers_keep_their_usual_providers(self) -> None:
        comms, _ = await resolve_lane(None, AgentRole.COMMS)
        executor, _ = await resolve_lane(None, AgentRole.EXECUTOR)

        assert provider_configured(LLMProviderName.CLOUDFLARE)
        assert (comms.model, executor.provider) == ("gpt-5.6-luna", "openai")

    @pytest.mark.parametrize("use", list(ModelUse))
    def test_one_shot_roles_keep_their_hosted_provider(self, use: ModelUse) -> None:
        route = one_shot_route(use)

        assert route is not None
        assert route[0] != LLMProviderName.CLOUDFLARE


@pytest.fixture
def cloudflare_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """List Workers AI as the override, exactly as the one-line constant change would."""
    overrides = (LLMProviderName.CLOUDFLARE,)
    priority = (
        *overrides,
        *(p for p in LLM_PROVIDER_PRIORITY if p not in overrides),
    )
    monkeypatch.setattr(client_module, "OVERRIDE_PROVIDERS", overrides)
    monkeypatch.setattr(lane_module, "OVERRIDE_PROVIDERS", overrides)
    monkeypatch.setattr(client_module, "LLM_PROVIDER_PRIORITY", priority)


@pytest.mark.usefixtures("hosted_with_cloudflare", "cloudflare_override")
class TestCloudflareOverridesProduction:
    """Workers AI listed as the override: every role on DeepSeek, every chat failover to direct OpenAI."""

    @pytest.mark.parametrize("role", [AgentRole.COMMS, AgentRole.EXECUTOR, AgentRole.SUBAGENT])
    async def test_every_agent_tier_runs_on_cloudflare(self, role: AgentRole) -> None:
        lane, _ = await resolve_lane(None, role)

        assert (lane.provider, lane.model, lane.reasoning) == (
            "cloudflare",
            _CLOUDFLARE_MODEL,
            None,
        )

    @pytest.mark.parametrize("plan", [PlanType.FREE, PlanType.PRO])
    async def test_every_plan_runs_on_cloudflare(
        self, plan: PlanType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _plan(_user_id: str) -> PlanType:
            return plan

        monkeypatch.setattr(payment_service, "get_cached_plan_type", _plan)

        lane, resolved_plan = await resolve_lane("u1", AgentRole.EXECUTOR)

        assert (lane.provider, lane.model) == ("cloudflare", _CLOUDFLARE_MODEL)
        assert resolved_plan == plan

    @pytest.mark.parametrize("role", [AgentRole.COMMS, AgentRole.EXECUTOR])
    async def test_a_failed_cloudflare_lane_falls_back_to_openai(self, role: AgentRole) -> None:
        """Every role shares comms' lane under an override, so each falls back to the comms model."""
        lane, _ = await resolve_lane(None, role)
        fallback = lane.fallback()

        assert fallback is not None
        assert (fallback.provider, fallback.model) == ("openai", "gpt-5.6-luna")

    async def test_without_openai_the_fallback_walks_the_priority_order(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
        lane, _ = await resolve_lane(None, AgentRole.EXECUTOR)
        fallback = lane.fallback()

        assert fallback is not None
        assert (fallback.provider, fallback.model) == ("openrouter", "openai/gpt-6-luna")

    def test_openai_is_registered_as_the_alternative_the_fallback_selects(self) -> None:
        available = {
            LLMProviderName(name): cast(ProviderLLM, object())
            for name in ("openai", "gemini", "openrouter", "cloudflare")
        }

        ordered = _get_ordered_providers(available, None, True)

        assert [p.name for p in ordered] == ["cloudflare", "openai", "openrouter", "gemini"]

    @pytest.mark.parametrize("use", list(ModelUse))
    def test_every_one_shot_role_runs_on_cloudflare(self, use: ModelUse) -> None:
        assert one_shot_route(use) == ("cloudflare", _CLOUDFLARE_MODEL)

    @pytest.mark.parametrize("use", list(ModelUse))
    def test_a_one_shot_that_failed_on_cloudflare_goes_to_openai(self, use: ModelUse) -> None:
        assert one_shot_route(use, LLMProviderName.CLOUDFLARE) == (
            "openai",
            _OPENAI_ONE_SHOT_MODELS[use],
        )

    def test_without_openai_a_failed_one_shot_goes_to_its_hosted_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "OPENAI_API_KEY", None)

        # HELPER's hosted provider IS OpenAI, so without it there is no hosted fallback.
        assert one_shot_route(ModelUse.HELPER, LLMProviderName.CLOUDFLARE) is None
        assert one_shot_route(ModelUse.JUDGE, LLMProviderName.CLOUDFLARE) == (
            "openrouter",
            "google/gemini-3.5-flash-lite",
        )
        assert one_shot_route(ModelUse.MEMORY, LLMProviderName.CLOUDFLARE) == (
            "gemini",
            "gemini-3.1-flash-lite",
        )

    def test_with_cloudflare_alone_a_failed_one_shot_has_nowhere_to_go(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for unset in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "GOOGLE_API_KEY"):
            monkeypatch.setattr(settings, unset, None)

        assert one_shot_route(ModelUse.HELPER, LLMProviderName.CLOUDFLARE) is None
        assert not memory_lane_available(LLMProviderName.CLOUDFLARE)
        assert memory_lane_available()

    def test_the_fallback_one_shot_is_built_on_the_other_provider(self) -> None:
        model = resolve_model(ModelUse.HELPER, exclude=LLMProviderName.CLOUDFLARE)

        assert not isinstance(model, ChatWorkersAI)
        assert isinstance(model, ChatOpenAI)
        assert model.model_name == "gpt-6-luna"

    def test_a_one_shot_talks_to_the_account_endpoint_with_reasoning_off(self) -> None:
        model = resolve_model(ModelUse.HELPER)

        assert isinstance(model, ChatWorkersAI)
        assert model.openai_api_base == _CLOUDFLARE_URL
        assert model.model_name == _CLOUDFLARE_MODEL
        assert model.reasoning_effort == "none"
        assert model.max_tokens == HELPER_MAX_OUTPUT_TOKENS

    def test_a_one_shot_carries_its_temperature_and_the_token(self) -> None:
        model = resolve_model(ModelUse.HELPER, temperature=0.3)

        assert isinstance(model, ChatWorkersAI)
        assert model.temperature == 0.3
        assert isinstance(model.openai_api_key, SecretStr)
        assert model.openai_api_key.get_secret_value() == "cf-token"

    def test_a_light_reasoning_one_shot_asks_for_low(self) -> None:
        model = resolve_model(ModelUse.HELPER, reasoning=ReasoningLevel.LIGHT)

        assert isinstance(model, ChatOpenAI)
        assert model.reasoning_effort == "low"

    def test_the_chat_client_streams_from_the_account_endpoint(self) -> None:
        chat = _default_client(init_cloudflare_llm(), ChatWorkersAI)

        assert chat.openai_api_base == _CLOUDFLARE_URL
        assert chat.model_name == _CLOUDFLARE_MODEL
        assert isinstance(chat.openai_api_key, SecretStr)
        assert chat.openai_api_key.get_secret_value() == "cf-token"
        assert chat.reasoning_effort == "low"
        assert chat.streaming
        assert chat.profile == {"max_input_tokens": DEFAULT_MAX_TOKENS}

    def test_the_chat_client_reports_usage_and_leaves_retries_to_the_lane(self) -> None:
        """stream_usage feeds metering; max_retries=0 keeps retries with with_llm_retry, not the SDK."""
        chat = _default_client(init_cloudflare_llm(), ChatWorkersAI)

        assert chat.temperature == DEFAULT_LLM_TEMPERATURE
        assert chat.stream_usage is True
        assert chat.max_tokens == CLOUDFLARE_MAX_OUTPUT_TOKENS
        assert chat.max_retries == 0

    @pytest.mark.parametrize("missing", ["CLOUDFLARE_AI_ACCOUNT_ID", "CLOUDFLARE_AI_API_TOKEN"])
    async def test_half_a_credential_leaves_production_routing_alone(
        self, missing: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, missing, None)

        comms, _ = await resolve_lane(None, AgentRole.COMMS)
        executor, _ = await resolve_lane(None, AgentRole.EXECUTOR)

        assert (comms.model, executor.model) == ("gpt-5.6-luna", "gpt-6-luna")
        assert one_shot_route(ModelUse.MEMORY) == ("gemini", "gemini-3.1-flash-lite")

    async def test_sim_mode_does_not_switch_the_override_on(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "CLOUDFLARE_AI_ACCOUNT_ID", None)
        monkeypatch.setattr(settings, "GAIA_SIM_MODE", True)

        assert not provider_configured(LLMProviderName.CLOUDFLARE)
        assert provider_configured(LLMProviderName.OPENROUTER)


class TestOpenAIOnly:
    @pytest.fixture(autouse=True)
    def _openai_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A credential-store key, not settings.OPENAI_API_KEY: the store must count.
        monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
        _configure("selfhost", monkeypatch, openai=_OPENAI)

    @pytest.mark.parametrize(
        ("role", "model", "reasoning"),
        [
            (AgentRole.COMMS, "gpt-5.6-luna", None),
            (AgentRole.EXECUTOR, "gpt-6-luna", {"effort": "medium"}),
            (AgentRole.SUBAGENT, "gpt-6-luna", {"effort": "medium"}),
        ],
    )
    async def test_every_agent_tier_runs_on_openai(
        self, role: AgentRole, model: str, reasoning: dict[str, str] | None
    ) -> None:
        lane, _ = await resolve_lane(None, role)

        assert (lane.provider, lane.model, lane.reasoning) == ("openai", model, reasoning)

    @pytest.mark.parametrize("use", list(ModelUse))
    def test_every_one_shot_role_runs_on_openai(self, use: ModelUse) -> None:
        model = resolve_model(use)

        assert isinstance(model, ChatOpenAI)
        assert model.model_name == _OPENAI_ONE_SHOT_MODELS[use]
        assert model.openai_api_base is None

    async def test_a_configured_model_is_honoured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        resolved_configs[CredentialProviderName.OPENAI] = _config(
            api_key="sk-openai", model="gpt-5.4"
        )

        lane, _ = await resolve_lane(None, AgentRole.COMMS)

        assert lane.model == "gpt-5.4"
        assert one_shot_route(ModelUse.HELPER) == ("openai", "gpt-5.4")
        assert chat_model(LLMProviderName.OPENAI) == "gpt-5.4"

    def test_a_one_shot_without_reasoning_keeps_its_temperature(self) -> None:
        model = cast(ChatOpenAI, resolve_model(ModelUse.HELPER, temperature=0.3))

        assert model.temperature == 0.3
        assert model.reasoning_effort == "none"
        assert model.max_tokens == HELPER_MAX_OUTPUT_TOKENS
        assert model.max_retries == 0
        assert isinstance(model.openai_api_key, SecretStr)
        assert model.openai_api_key.get_secret_value() == "sk-openai"
        assert model.profile == {"max_input_tokens": DEFAULT_MAX_TOKENS}

    def test_a_reasoning_one_shot_drops_the_temperature(self) -> None:
        model = cast(
            ChatOpenAI,
            resolve_model(ModelUse.HELPER, temperature=0.3, reasoning=ReasoningLevel.LIGHT),
        )

        assert model.temperature is None
        assert model.reasoning_effort == "low"


class TestGeminiOnly:
    @pytest.fixture(autouse=True)
    def _gemini_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _configure("selfhost", monkeypatch, gemini=_GEMINI)

    @pytest.mark.parametrize("role", [AgentRole.COMMS, AgentRole.EXECUTOR])
    async def test_agent_tiers_run_on_gemini(self, role: AgentRole) -> None:
        lane, _ = await resolve_lane(None, role)

        assert (lane.provider, lane.model) == ("gemini", "gemini-3.1-flash-lite")
        assert (lane.reasoning, lane.max_input_tokens) == (None, DEFAULT_MAX_TOKENS)

    @pytest.mark.parametrize("use", list(ModelUse))
    def test_every_one_shot_role_runs_on_gemini(self, use: ModelUse) -> None:
        assert isinstance(resolve_model(use), ChatGoogleGenerativeAI)

    def test_the_one_shot_client_carries_the_stored_key(self) -> None:
        model = cast(ChatGoogleGenerativeAI, resolve_model(ModelUse.MEMORY))

        assert model.google_api_key is not None
        assert model.google_api_key.get_secret_value() == "g-key"

    def test_a_configured_memory_provider_makes_the_lane_available(self) -> None:
        assert memory_lane_available() is True

    async def test_a_pro_user_runs_the_instances_own_lane_not_the_hosted_paid_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Self-host enforces no plans, and the paid lane is OpenRouter, which this instance lacks."""

        async def _pro(_user_id: str) -> PlanType:
            return PlanType.PRO

        monkeypatch.setattr(payment_service, "get_cached_plan_type", _pro)

        lane, plan = await resolve_lane("u1", AgentRole.EXECUTOR)

        assert (lane.provider, plan) == ("gemini", PlanType.PRO)

    def test_the_chat_client_runs_a_stored_model(self) -> None:
        resolved_configs[CredentialProviderName.GEMINI] = _config(api_key="g-key", model="gemini-x")

        assert _default_client(init_gemini_llm(), ChatGoogleGenerativeAI).model == "gemini-x"


class TestOllamaOnly:
    @pytest.fixture(autouse=True)
    def _ollama_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _configure("selfhost", monkeypatch, ollama=_OLLAMA)

    async def test_executor_runs_the_configured_local_model(self) -> None:
        lane, _ = await resolve_lane(None, AgentRole.EXECUTOR)

        assert (lane.provider, lane.model) == ("ollama", "qwen3:8b")

    @pytest.mark.parametrize("use", [ModelUse.HELPER, ModelUse.JUDGE, ModelUse.MEMORY])
    def test_text_roles_run_on_the_configured_local_model(self, use: ModelUse) -> None:
        model = resolve_model(use)

        assert isinstance(model, ChatOpenAI)
        assert (model.model_name, model.openai_api_base) == (
            "qwen3:8b",
            "http://127.0.0.1:11434/v1",
        )

    def test_vision_fails_loud_naming_the_role(self) -> None:
        with pytest.raises(LLMNotConfiguredError, match="vision"):
            resolve_model(ModelUse.VISION)

    def test_a_one_shot_keeps_its_temperature(self) -> None:
        model = cast(ChatOpenAI, resolve_model(ModelUse.HELPER, temperature=0.3))

        assert model.temperature == 0.3

    def test_only_trailing_slashes_are_stripped_from_the_endpoint(self) -> None:
        resolved_configs[CredentialProviderName.OLLAMA] = _config(
            base_url="http://OLLAMA-BOX//", model="qwen3:8b"
        )

        model = cast(ChatOpenAI, resolve_model(ModelUse.HELPER))

        assert model.openai_api_base == "http://OLLAMA-BOX/v1"

    def test_an_endpoint_saved_without_a_url_serves_nothing(self) -> None:
        resolved_configs[CredentialProviderName.OLLAMA] = _config(model="qwen3:8b")

        assert provider_configured(LLMProviderName.OLLAMA) is False
        with pytest.raises(LLMNotConfiguredError):
            init_ollama_llm().loader_func()


class TestCustomOnly:
    @pytest.fixture(autouse=True)
    def _custom_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _configure("selfhost", monkeypatch, custom=_CUSTOM)

    async def test_executor_runs_the_endpoint_model(self) -> None:
        lane, _ = await resolve_lane(None, AgentRole.EXECUTOR)

        assert (lane.provider, lane.model) == ("custom", "my-model")

    @pytest.mark.parametrize("use", [ModelUse.HELPER, ModelUse.JUDGE, ModelUse.MEMORY])
    def test_text_roles_run_on_the_endpoint(self, use: ModelUse) -> None:
        model = resolve_model(use)

        assert isinstance(model, ChatOpenAI)
        assert (model.model_name, model.openai_api_base) == (
            "my-model",
            "https://llm.example.com/v1",
        )

    def test_a_one_shot_carries_the_callers_temperature_cap_and_reasoning(self) -> None:
        model = cast(
            ChatOpenAI,
            resolve_model(ModelUse.HELPER, temperature=0.3, reasoning=ReasoningLevel.OFF),
        )

        assert model.temperature == 0.3
        assert model.max_tokens == HELPER_MAX_OUTPUT_TOKENS
        assert model.reasoning_effort == "none"

    @pytest.mark.parametrize(
        "saved",
        [
            _config(base_url="https://llm.example.com/v1", model="my-model"),
            _config(api_key="sk-custom", model="my-model"),
        ],
        ids=["no-key", "no-url"],
    )
    def test_an_endpoint_missing_its_key_or_url_serves_nothing(self, saved: ProviderConfig) -> None:
        resolved_configs[CredentialProviderName.CUSTOM] = saved

        assert provider_configured(LLMProviderName.CUSTOM) is False
        with pytest.raises(LLMNotConfiguredError):
            init_custom_llm().loader_func()

    def test_an_endpoint_saved_without_a_model_serves_nothing(self) -> None:
        resolved_configs[CredentialProviderName.CUSTOM] = _config(
            api_key="sk-custom", base_url="https://llm.example.com/v1"
        )

        with pytest.raises(LLMNotConfiguredError, match="helper"):
            resolve_model(ModelUse.HELPER)
        with pytest.raises(LLMNotConfiguredError):
            init_custom_llm().loader_func()


class TestNothingConfigured:
    def test_every_one_shot_role_fails_loud(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _configure("selfhost", monkeypatch)

        for use in ModelUse:
            with pytest.raises(LLMNotConfiguredError, match=use.value):
                resolve_model(use)


class TestOpenRouterOnly:
    @pytest.fixture(autouse=True)
    def _openrouter_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _configure(
            "selfhost",
            monkeypatch,
            openrouter=_config(api_key="sk-or", base_url="https://or.example.com/api/v1"),
        )

    def test_a_one_shot_talks_to_the_configured_endpoint(self) -> None:
        model = cast(ChatOpenRouter, resolve_model(ModelUse.HELPER))

        assert model.openrouter_api_base == "https://or.example.com/api/v1"

    def test_the_chat_client_runs_a_stored_model(self) -> None:
        resolved_configs[CredentialProviderName.OPENROUTER] = _config(
            api_key="sk-or", model="vendor/m"
        )

        assert _default_client(init_openrouter_llm(), ChatOpenRouter).model_name == "vendor/m"


class TestKeylessConfigs:
    """A stored row that names a model but no key is not a configured provider."""

    @pytest.mark.parametrize(
        ("provider", "factory"),
        [
            (LLMProviderName.GEMINI, init_gemini_llm),
            (LLMProviderName.OPENROUTER, init_openrouter_llm),
            (LLMProviderName.OPENAI, init_openai_llm),
        ],
    )
    def test_the_chat_client_refuses_to_build(
        self, provider: LLMProviderName, factory: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _configure("selfhost", monkeypatch, **{provider.value: _config(model="some-model")})

        with pytest.raises(LLMNotConfiguredError):
            cast(Callable[[], LazyLoader[object]], factory)().loader_func()


def test_nothing_configured_names_the_role_and_where_to_configure_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure("selfhost", monkeypatch)

    with pytest.raises(LLMNotConfiguredError) as refused:
        resolve_model(ModelUse.HELPER)

    assert str(refused.value) == (
        "No configured AI provider can serve helper calls. Configure openai "
        "(or, off production, any provider that serves it) in Settings → AI Providers "
        "or via its API-key env var."
    )


def test_an_unknown_preferred_provider_lists_the_valid_ones() -> None:
    with pytest.raises(ValueError) as refused:
        init_llm(preferred_provider="nope")

    assert str(refused.value) == (
        f"Invalid preferred_provider 'nope'. Valid providers are: {list(LLM_MODEL_PROFILES)}"
    )
