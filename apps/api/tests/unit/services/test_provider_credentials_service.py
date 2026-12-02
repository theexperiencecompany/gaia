"""Unit tests for the provider credentials service (app.services.providers).

Covers the contract: sealed JSON payloads in Mongo, DB credential →
env fallback → None resolution with a 60s TTL cache, and invalidate() clearing
the cache + resetting the LLM registry + aux LLM caches + Redis publish.
invalidate_locally is the shared pod-local half of that fan-out — it is what
the runtime-config subscriber runs when another pod's update arrives.
"""

import json
import time
from typing import Any

from cryptography.fernet import Fernet
import pytest

from app.agents.llm.client import reset_aux_llm_caches
from app.config.deployment import DeploymentKind
from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.constants.providers import CredentialProviderName, CredentialSource
from app.core.lazy_loader import providers as provider_registry
from app.db.redis import redis_cache
from app.services.envelope import sealing
from app.services.envelope.cipher import ProviderCredentialCell, UnreadableReason
from app.services.envelope.sealing import CREDENTIAL_OPENED_AUDIT
import app.services.providers.provider_credentials_service as service_module
from app.services.providers.provider_credentials_service import (
    CloudinaryAccount,
    CredentialResolution,
    ProviderConfig,
    cloudinary_account,
    delete,
    env_config,
    inspect_credential,
    invalidate,
    is_usable,
    resolve,
    upsert,
)
from app.services.runtime.config_updates import RUNTIME_CONFIG_CHANNEL
from app.services.runtime.secrets_store import fernet_key_from
from tests.credential_helpers import opened, test_data_key as sealing_data_key
from tests.helpers import captured_wide_event

INSTANCE_SECRET = "test-instance-secret"


class _FakeDoc:
    """Minimal stand-in for ProviderCredentialDocument."""

    def __init__(self, provider: str, data_encrypted: str) -> None:
        self.provider = provider
        self.data_encrypted = data_encrypted


class FakeCredentialsRepo:
    """In-memory fake of the three repository methods the service uses."""

    def __init__(self) -> None:
        self.ciphertexts: dict[str, str] = {}
        self.find_calls = 0
        self.upsert_calls: list[tuple[str, str]] = []
        self.delete_calls: list[str] = []

    async def find_by_provider(self, provider: str) -> _FakeDoc | None:
        self.find_calls += 1
        if provider in self.ciphertexts:
            return _FakeDoc(provider, self.ciphertexts[provider])
        return None

    async def upsert_encrypted(self, provider: str, data_encrypted: str) -> None:
        self.upsert_calls.append((provider, data_encrypted))
        self.ciphertexts[provider] = data_encrypted

    async def delete(self, provider: str) -> bool:
        self.delete_calls.append(provider)
        return self.ciphertexts.pop(provider, None) is not None


class FakeRedis:
    """Records publishes; can be told to fail them (Redis outage mid-call)."""

    def __init__(self) -> None:
        self.published: list[tuple[str, str]] = []
        self.fail_publish = False

    async def publish(self, channel: str, message: str) -> int:
        if self.fail_publish:
            raise ConnectionError("redis down")
        self.published.append((channel, message))
        return 1


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    """Isolate every test: empty cache, neutral env fields, fixed instance secret."""
    service_module._cache.clear()
    for field in (
        "OPENROUTER_API_KEY",
        "OPENROUTER_BASE_URL",
        "GOOGLE_API_KEY",
        "TAVILY_API_KEY",
        "DEV_LLM_BASE_URL",
        "DEV_LLM_API_KEY",
        "DEV_LLM_MODEL",
        "COMPOSIO_KEY",
        "E2B_API_KEY",
        "OPENAI_API_KEY",
        "RESEND_API_KEY",
        "CLOUDINARY_CLOUD_NAME",
        "CLOUDINARY_API_KEY",
        "CLOUDINARY_API_SECRET",
        "FIRECRAWL_API_KEY",
        "INSTANCE_SECRET",
    ):
        monkeypatch.setattr(settings, field, None)
    # The store is live only where runtime credentials are; production is
    # pinned env-only in test_prod_isolation.
    monkeypatch.setattr(settings, "ENV", "selfhost")
    # The snapshot is one dict shared with the LLM client; restore it in place
    # so resolves here never leak stored configs into later test modules.
    saved_snapshot = dict(service_module.resolved_configs)
    yield
    service_module._cache.clear()
    service_module.resolved_configs.clear()
    service_module.resolved_configs.update(saved_snapshot)


@pytest.fixture(autouse=True)
def _stub_aux_llm_reset(monkeypatch):
    """Drop the registered invalidation hooks so no test rebuilds real LLM clients.

    Tests asserting on the hook run override this with their own recorder (aux_cache_calls).
    """
    monkeypatch.setattr(service_module, "_local_invalidation_hooks", [])


@pytest.fixture
def repo(monkeypatch) -> FakeCredentialsRepo:
    fake = FakeCredentialsRepo()
    monkeypatch.setattr(service_module, "provider_credentials_repository", fake)
    return fake


@pytest.fixture
def fixed_secret(monkeypatch, credential_key):
    """Stub get_instance_secret (the pre-envelope Fernet key) and the data keys, so no Mongo or Postgres is touched."""

    async def _fake_get_instance_secret() -> str:
        return INSTANCE_SECRET

    monkeypatch.setattr(sealing, "get_instance_secret", _fake_get_instance_secret)


@pytest.fixture
def redis_fake(monkeypatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(redis_cache, "redis", fake)
    return fake


@pytest.fixture
def registry_reset_calls(monkeypatch) -> list[str]:
    """Replace ProviderRegistry.reset with a recorder (same singleton the service uses)."""
    calls: list[str] = []

    def _record(name: str) -> None:
        calls.append(name)

    monkeypatch.setattr(provider_registry, "reset", _record)
    return calls


@pytest.fixture
def aux_cache_calls(monkeypatch) -> list[int]:
    """Record every pod-local invalidation hook run."""
    calls: list[int] = []
    monkeypatch.setattr(service_module, "_local_invalidation_hooks", [lambda: calls.append(1)])
    return calls


def test_the_llm_client_rebuilds_its_caches_on_every_invalidation(monkeypatch) -> None:
    monkeypatch.undo()  # see the real hook list, not the autouse stub
    assert reset_aux_llm_caches in service_module._local_invalidation_hooks


@pytest.fixture
def clock(monkeypatch):
    """Provide a controllable monotonic clock for TTL-cache assertions."""

    class FakeClock:
        def __init__(self) -> None:
            self.now = 1000.0

        def __call__(self) -> float:
            return self.now

        def advance(self, seconds: float) -> None:
            self.now += seconds

    fake_clock = FakeClock()
    monkeypatch.setattr(service_module, "monotonic", fake_clock)
    return fake_clock


def decrypt_payload(provider: str, ciphertext: str) -> dict[str, Any]:
    cell = ProviderCredentialCell(provider)
    result: dict[str, Any] = json.loads(opened(cell, ciphertext))
    return result


# ---------------------------------------------------------------------------
# upsert / resolve — roundtrip + secrecy
# ---------------------------------------------------------------------------


class TestUpsertResolveRoundtrip:
    async def test_stored_config_resolves_back(self, repo, fixed_secret) -> None:
        await upsert(
            CredentialProviderName.OPENROUTER,
            ProviderConfig(
                api_key="sk-or-live-1",
                base_url="https://or.example/v1",
                model="m1",
            ),
        )

        config = await resolve(CredentialProviderName.OPENROUTER)

        assert config == ProviderConfig(
            api_key="sk-or-live-1",
            base_url="https://or.example/v1",
            model="m1",
        )

    async def test_preset_only_config_roundtrips(self, repo, fixed_secret) -> None:
        await upsert(CredentialProviderName.CUSTOM, ProviderConfig(preset="opencode"))

        config = await resolve(CredentialProviderName.CUSTOM)

        assert config == ProviderConfig(
            preset="opencode",
        )

    async def test_ciphertext_never_contains_raw_api_key(self, repo, fixed_secret) -> None:
        await upsert(CredentialProviderName.GEMINI, ProviderConfig(api_key="AIzaSUPERSECRET-VALUE"))

        ciphertext = repo.ciphertexts["gemini"]
        assert "AIzaSUPERSECRET-VALUE" not in ciphertext
        # And what is stored decrypts back to exactly the configured payload.
        assert decrypt_payload("gemini", ciphertext)["api_key"] == "AIzaSUPERSECRET-VALUE"

    async def test_upsert_overwrites_previous_value(self, repo, fixed_secret) -> None:
        await upsert(CredentialProviderName.TAVILY, ProviderConfig(api_key="tvly-old"))
        await upsert(CredentialProviderName.TAVILY, ProviderConfig(api_key="tvly-new"))

        assert len(repo.upsert_calls) == 2
        assert decrypt_payload("tavily", repo.ciphertexts["tavily"])["api_key"] == "tvly-new"

    async def test_a_row_written_in_the_typeddict_shape_round_trips_byte_for_byte(
        self, repo, fixed_secret
    ) -> None:
        fernet = Fernet(fernet_key_from(INSTANCE_SECRET))
        legacy = {
            "api_key": "sk-legacy",
            "base_url": "https://gw.example/v1",
            "model": "m-1",
            "preset": "opencode",
            "account_id": None,
            "api_secret": None,
        }
        repo.ciphertexts["custom"] = fernet.encrypt(json.dumps(legacy).encode()).decode()

        config = await resolve(CredentialProviderName.CUSTOM)
        assert config is not None
        await upsert(CredentialProviderName.CUSTOM, config)

        assert decrypt_payload("custom", repo.ciphertexts["custom"]) == legacy

    async def test_a_row_predating_the_account_fields_resolves_them_as_none(
        self, repo, fixed_secret
    ) -> None:
        fernet = Fernet(fernet_key_from(INSTANCE_SECRET))
        legacy = {"api_key": "sk-old", "base_url": None, "model": None, "preset": None}
        repo.ciphertexts["openrouter"] = fernet.encrypt(json.dumps(legacy).encode()).decode()

        assert await resolve(CredentialProviderName.OPENROUTER) == ProviderConfig(api_key="sk-old")

    async def test_a_row_with_unknown_or_non_string_fields_resolves_without_them(
        self, repo, fixed_secret
    ) -> None:
        fernet = Fernet(fernet_key_from(INSTANCE_SECRET))
        row = {"api_key": "sk-row", "region": "eu", "model": 7}
        repo.ciphertexts["openrouter"] = fernet.encrypt(json.dumps(row).encode()).decode()

        assert await resolve(CredentialProviderName.OPENROUTER) == ProviderConfig(api_key="sk-row")


# ---------------------------------------------------------------------------
# resolve — DB vs env precedence and per-provider fallbacks
# ---------------------------------------------------------------------------


class TestResolvePrecedenceAndFallbacks:
    async def test_db_credential_beats_env(self, repo, fixed_secret) -> None:
        settings.OPENROUTER_API_KEY = "sk-env-key"
        await upsert(CredentialProviderName.OPENROUTER, ProviderConfig(api_key="sk-db-key"))

        config = await resolve(CredentialProviderName.OPENROUTER)

        assert config is not None and config.api_key == "sk-db-key"

    async def test_openrouter_env_fallback_includes_base_url(self, repo) -> None:
        settings.OPENROUTER_API_KEY = "sk-env-key"
        settings.OPENROUTER_BASE_URL = "http://localhost:9999/v1"

        config = await resolve(CredentialProviderName.OPENROUTER)

        assert config == ProviderConfig(
            api_key="sk-env-key",
            base_url="http://localhost:9999/v1",
        )

    async def test_gemini_env_fallback(self, repo) -> None:
        settings.GOOGLE_API_KEY = "g-emini-key"

        config = await resolve(CredentialProviderName.GEMINI)

        assert config is not None and config.api_key == "g-emini-key"

    async def test_ollama_env_fallback_returns_base_url(self, repo, monkeypatch) -> None:
        monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434")
        config = await resolve(CredentialProviderName.OLLAMA)

        assert config == ProviderConfig(
            base_url="http://localhost:11434",
        )

    async def test_ollama_without_an_endpoint_is_not_configured(self, repo, monkeypatch) -> None:
        """A guessed default endpoint would die on connect from a bare instance."""
        monkeypatch.setattr(settings, "OLLAMA_BASE_URL", None)
        assert await resolve(CredentialProviderName.OLLAMA) is None

    async def test_tavily_env_fallback(self, repo) -> None:
        settings.TAVILY_API_KEY = "tvly-env-key"

        config = await resolve(CredentialProviderName.TAVILY)

        assert config is not None and config.api_key == "tvly-env-key"

    async def test_custom_dev_env_fallback(self, repo) -> None:
        settings.ENV = DeploymentKind.DEVELOPMENT
        settings.DEV_LLM_BASE_URL = "http://llm.example/v1"
        settings.DEV_LLM_API_KEY = "sk-dev"
        settings.DEV_LLM_MODEL = "deepseek-x"

        config = await resolve(CredentialProviderName.CUSTOM)

        assert config == ProviderConfig(
            api_key="sk-dev",
            base_url="http://llm.example/v1",
            model="deepseek-x",
        )

    async def test_custom_outside_development_is_none(self, repo) -> None:
        assert await resolve(CredentialProviderName.CUSTOM) is None

    async def test_unconfigured_provider_is_none(self, repo) -> None:
        assert await resolve(CredentialProviderName.OPENROUTER) is None


class TestToolProviderEnvFallbacks:
    """Resolve tool/integration lanes all-or-nothing.

    Single-key providers resolve from their one env var; the multi-variable
    cloudinary account resolves ONLY when every variable is present, so a
    half-set env must never report the provider as configured.
    """

    @pytest.mark.parametrize(
        ("provider", "field", "value"),
        [
            ("composio", "COMPOSIO_KEY", "ck-test"),
            ("e2b", "E2B_API_KEY", "e2b-test"),
            ("openai", "OPENAI_API_KEY", "sk-oai-test"),
            ("resend", "RESEND_API_KEY", "re-test"),
            ("firecrawl", "FIRECRAWL_API_KEY", "fc-test"),
        ],
    )
    async def test_single_key_env_fallback(self, repo, provider, field, value) -> None:
        setattr(settings, field, value)

        config = await resolve(provider)

        assert config is not None and config.api_key == value

    async def test_cloudinary_resolves_with_all_three_fields(self, repo) -> None:
        settings.CLOUDINARY_CLOUD_NAME = "my-cloud"
        settings.CLOUDINARY_API_KEY = "cl-key"
        settings.CLOUDINARY_API_SECRET = "cl-secret"

        config = await resolve(CredentialProviderName.CLOUDINARY)

        assert config is not None and config.api_key == "cl-key"

    @pytest.mark.parametrize(
        ("cloud_name", "key", "secret"),
        [
            (None, "cl-key", "cl-secret"),
            ("my-cloud", None, "cl-secret"),
            ("my-cloud", "cl-key", None),
        ],
    )
    async def test_cloudinary_partial_env_is_not_configured(
        self, repo, cloud_name, key, secret
    ) -> None:
        settings.CLOUDINARY_CLOUD_NAME = cloud_name
        settings.CLOUDINARY_API_KEY = key
        settings.CLOUDINARY_API_SECRET = secret

        assert await resolve(CredentialProviderName.CLOUDINARY) is None


# ---------------------------------------------------------------------------
# resolve — 60s TTL cache
# ---------------------------------------------------------------------------


class TestCardSavedAccounts:
    """Cloudinary works from what its Settings card saves, with no .env."""

    @pytest.fixture(autouse=True)
    def _no_env_halves(self) -> None:
        for name in ("CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET"):
            setattr(settings, name, None)

    async def test_a_saved_cloudinary_account_works_without_env(self, repo, fixed_secret) -> None:
        await upsert(
            CredentialProviderName.CLOUDINARY,
            ProviderConfig(
                api_key="cl-key",
                account_id="my-cloud",
                api_secret="cl-secret",  # pragma: allowlist secret
            ),
        )

        config = await resolve(CredentialProviderName.CLOUDINARY)

        assert is_usable(CredentialProviderName.CLOUDINARY, config)
        assert cloudinary_account(config) == CloudinaryAccount(
            cloud_name="my-cloud", api_key="cl-key", api_secret="cl-secret"
        )

    @pytest.mark.parametrize(
        ("provider", "fields"),
        [
            (CredentialProviderName.CLOUDINARY, {"api_key": "k", "account_id": "c"}),
            (CredentialProviderName.CLOUDINARY, {"api_key": "k", "api_secret": "s"}),
        ],
    )
    async def test_a_partial_saved_account_is_not_usable(
        self, repo, fixed_secret, provider: CredentialProviderName, fields: dict[str, str]
    ) -> None:
        await upsert(provider, ProviderConfig.model_validate(fields))

        assert not is_usable(provider, await resolve(provider))


@pytest.mark.parametrize(
    ("fields", "usable"),
    [
        ({"base_url": "http://gw/v1"}, False),
        ({"base_url": "http://gw/v1", "api_key": "k"}, False),
        ({"api_key": "k", "model": "m"}, False),
        ({"base_url": "http://gw/v1", "api_key": "k", "model": "m"}, True),
    ],
)
def test_a_custom_endpoint_is_usable_only_with_key_endpoint_and_model(
    fields: dict[str, str], usable: bool
) -> None:
    assert is_usable(CredentialProviderName.CUSTOM, ProviderConfig.model_validate(fields)) is usable


@pytest.mark.parametrize(
    "provider",
    [
        CredentialProviderName.OPENROUTER,
        CredentialProviderName.TAVILY,
        CredentialProviderName.CUSTOM,
        CredentialProviderName.CLOUDINARY,
    ],
)
def test_an_unresolved_provider_is_never_usable(provider: CredentialProviderName) -> None:
    assert is_usable(provider, None) is False


class TestResolveCache:
    async def test_hits_within_ttl_and_expires_after(self, repo, fixed_secret, clock) -> None:
        await upsert(CredentialProviderName.TAVILY, ProviderConfig(api_key="tvly-key"))

        await resolve(CredentialProviderName.TAVILY)
        await resolve(CredentialProviderName.TAVILY)
        assert repo.find_calls == 1  # second read served from cache

        clock.advance(61)
        await resolve(CredentialProviderName.TAVILY)
        assert repo.find_calls == 2  # entry expired → DB re-read

    async def test_negative_result_cached_too(self, repo, clock) -> None:
        await resolve(CredentialProviderName.GEMINI)  # unconfigured → None
        await resolve(CredentialProviderName.GEMINI)
        assert repo.find_calls == 1


# ---------------------------------------------------------------------------
# invalidate
# ---------------------------------------------------------------------------


class TestInvalidate:
    async def test_clears_cache_and_fans_out(
        self, repo, fixed_secret, redis_fake, registry_reset_calls, aux_cache_calls, clock
    ) -> None:
        await resolve(CredentialProviderName.OPENROUTER)  # populate the cache from env fallback
        assert "openrouter" in service_module._cache

        await invalidate(CredentialProviderName.OPENROUTER)

        assert "openrouter" not in service_module._cache
        assert registry_reset_calls == ["openrouter_llm"]
        assert aux_cache_calls == [1]
        assert redis_fake.published == [
            (RUNTIME_CONFIG_CHANNEL, json.dumps({"scope": "provider:openrouter"}))
        ]

    async def test_non_llm_provider_skips_registry_reset_but_still_fans_out(
        self, redis_fake, registry_reset_calls, aux_cache_calls
    ) -> None:
        await invalidate(CredentialProviderName.TAVILY)

        assert registry_reset_calls == []  # tavily has no LLM loader
        assert aux_cache_calls == [1]
        assert len(redis_fake.published) == 1

    async def test_missing_registry_entry_is_handled(
        self, monkeypatch, fixed_secret, redis_fake, aux_cache_calls
    ) -> None:
        """Handle an unregistered registry key and keep going; the fan-out still runs."""

        def _missing(_name: str) -> None:
            raise KeyError(_name)

        monkeypatch.setattr(provider_registry, "reset", _missing)

        await invalidate(CredentialProviderName.OLLAMA)  # must not raise

        assert aux_cache_calls == [1]
        assert len(redis_fake.published) == 1

    async def test_redis_publish_failure_does_not_break_invalidation(
        self, redis_fake, registry_reset_calls, aux_cache_calls
    ) -> None:
        """Cross-pod refresh degrades loudly; local consistency work already done."""
        redis_fake.fail_publish = True

        async with captured_wide_event() as event:
            await invalidate(CredentialProviderName.GEMINI)

        assert "gemini" not in service_module._cache
        assert aux_cache_calls == [1]
        assert event["errors"] == [
            {
                "msg": f"{LogTag.API} Failed to publish runtime-config update",
                "channel": RUNTIME_CONFIG_CHANNEL,
                "scope": "provider:gemini",
                "error": "redis down",
                "error_type": "ConnectionError",
            }
        ]

    async def test_without_redis_the_update_stays_local(self, monkeypatch) -> None:
        monkeypatch.setattr(redis_cache, "redis", None)

        async with captured_wide_event() as event:
            await invalidate(CredentialProviderName.GEMINI)

        assert "errors" not in event

    async def test_upsert_invalidates_its_own_cache(
        self, repo, fixed_secret, redis_fake, registry_reset_calls, aux_cache_calls
    ) -> None:
        """A save warms the snapshot with the value just written, not empty."""
        stale_at = time.monotonic()
        service_module._cache[CredentialProviderName.OPENROUTER] = (
            stale_at - 3600,
            ProviderConfig(api_key="sk-stale"),
        )

        await upsert(CredentialProviderName.OPENROUTER, ProviderConfig(api_key="sk-v1"))

        assert registry_reset_calls == ["openrouter_llm"]
        _, cached = service_module._cache[CredentialProviderName.OPENROUTER]
        assert cached.api_key == "sk-v1"

    async def test_delete_invalidates_too(
        self, repo, fixed_secret, redis_fake, registry_reset_calls, aux_cache_calls, monkeypatch
    ) -> None:
        await upsert(CredentialProviderName.OLLAMA, ProviderConfig(base_url="http://o/v1"))
        registry_reset_calls.clear()
        aux_cache_calls.clear()

        await delete(CredentialProviderName.OLLAMA)

        assert repo.delete_calls == ["ollama"]
        # After deletion: no store row AND no explicit OLLAMA_BASE_URL env →
        # the code default must NOT masquerade as a working endpoint.
        monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
        assert await resolve(CredentialProviderName.OLLAMA) is None
        assert registry_reset_calls == ["ollama_llm"]


# ---------------------------------------------------------------------------
# invalidate_locally — the pod-local half shared with the remote subscriber
# ---------------------------------------------------------------------------


class TestInvalidateLocally:
    async def test_drops_caches_and_fans_out_without_publishing(
        self, repo, fixed_secret, redis_fake, registry_reset_calls, aux_cache_calls
    ) -> None:
        """Run a remote pod update with no publish; publishing would echo the update forever."""
        await resolve(CredentialProviderName.OPENROUTER)
        assert "openrouter" in service_module._cache

        service_module.invalidate_locally(CredentialProviderName.OPENROUTER)

        assert "openrouter" not in service_module._cache
        assert registry_reset_calls == ["openrouter_llm"]
        assert aux_cache_calls == [1]
        assert redis_fake.published == []


# ---------------------------------------------------------------------------
# inspect_credential — where the active credential comes from
# ---------------------------------------------------------------------------


class TestInspectCredential:
    async def test_a_stored_key_over_a_different_env_key_is_flagged(
        self, repo, fixed_secret
    ) -> None:
        settings.GOOGLE_API_KEY = "env-key"
        await upsert(CredentialProviderName.GEMINI, ProviderConfig(api_key="saved-key"))

        async with captured_wide_event() as event:
            resolution = await inspect_credential(CredentialProviderName.GEMINI)

        assert resolution.source is CredentialSource.STORED
        assert resolution.shadows_env is True
        assert [w["provider"] for w in event["warnings"]] == ["gemini"]

    async def test_a_stored_key_equal_to_the_env_key_is_not_flagged(
        self, repo, fixed_secret
    ) -> None:
        settings.GOOGLE_API_KEY = "same-key"
        await upsert(CredentialProviderName.GEMINI, ProviderConfig(api_key="same-key"))

        resolution = await inspect_credential(CredentialProviderName.GEMINI)

        assert resolution == CredentialResolution(
            config=resolution.config, source=CredentialSource.STORED, shadows_env=False
        )

    async def test_an_undecryptable_row_reports_the_env_key_that_actually_serves(
        self, repo, fixed_secret
    ) -> None:
        settings.GOOGLE_API_KEY = "env-key"
        repo.ciphertexts["gemini"] = "not-a-fernet-token"

        resolution = await inspect_credential(CredentialProviderName.GEMINI)

        assert resolution.source is CredentialSource.ENV
        assert resolution.config is not None and resolution.config.api_key == "env-key"

    async def test_without_runtime_credentials_the_store_is_never_reported(
        self, repo, fixed_secret, monkeypatch
    ) -> None:
        settings.GOOGLE_API_KEY = "env-key"
        await upsert(CredentialProviderName.GEMINI, ProviderConfig(api_key="saved-key"))
        monkeypatch.setattr(settings, "ENV", "production")
        monkeypatch.setattr(settings, "AUTH_MODE", "workos")
        repo.find_calls = 0

        resolution = await inspect_credential(CredentialProviderName.GEMINI)

        assert resolution.source is CredentialSource.ENV
        assert resolution.shadows_env is False
        assert repo.find_calls == 0


# ---------------------------------------------------------------------------
# Exact shapes, refusals and the warnings an operator reads
# ---------------------------------------------------------------------------


class TestEnvConfigShapes:
    """Every env fallback is the full config the consumers index into."""

    def test_searxng(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "SEARXNG_BASE_URL", "http://searx:8080")

        assert env_config(CredentialProviderName.SEARXNG) == ProviderConfig(
            base_url="http://searx:8080"
        )

    def test_cloudinary(self) -> None:
        settings.CLOUDINARY_CLOUD_NAME = "cloud"
        settings.CLOUDINARY_API_KEY = "ck"
        settings.CLOUDINARY_API_SECRET = "cs"  # pragma: allowlist secret

        assert env_config(CredentialProviderName.CLOUDINARY) == ProviderConfig(
            api_key="ck",
            account_id="cloud",
            api_secret="cs",  # pragma: allowlist secret
        )

    def test_a_single_key_tool(self) -> None:
        settings.TAVILY_API_KEY = "tvly"

        assert env_config(CredentialProviderName.TAVILY) == ProviderConfig(api_key="tvly")

    @pytest.mark.parametrize(
        "present",
        [("DEV_LLM_BASE_URL",), ("DEV_LLM_BASE_URL", "DEV_LLM_API_KEY"), ("DEV_LLM_MODEL",)],
    )
    def test_the_custom_lane_needs_all_three_of_its_settings(
        self, present: tuple[str, ...]
    ) -> None:
        settings.ENV = DeploymentKind.DEVELOPMENT
        for field in present:
            setattr(settings, field, "set")

        assert env_config(CredentialProviderName.CUSTOM) is None


class TestOperatorFacingFailures:
    async def test_a_shadowed_env_key_warning_names_the_fix(self, repo, fixed_secret) -> None:
        settings.GOOGLE_API_KEY = "env-key"
        await upsert(CredentialProviderName.GEMINI, ProviderConfig(api_key="saved-key"))

        async with captured_wide_event() as event:
            await inspect_credential(CredentialProviderName.GEMINI)

        assert event["warnings"] == [
            {
                "msg": f"{LogTag.API} A stored provider credential overrides a different env value",
                "provider": "gemini",
                "fix": "delete the stored credential in Settings to use the env value, "
                "or remove the env value",
            }
        ]

    async def test_an_undecryptable_row_is_an_error_naming_the_fix(
        self, repo, fixed_secret
    ) -> None:
        repo.ciphertexts["gemini"] = "not-a-fernet-token"

        async with captured_wide_event() as event:
            await inspect_credential(CredentialProviderName.GEMINI)

        [error] = [
            e
            for e in event["errors"]
            if e["msg"] == f"{LogTag.API} Stored provider credential cannot be decrypted"
        ]
        assert error["reason"] == UnreadableReason.REJECTED
        assert error["fix"] == "re-enter the provider credentials; the old ciphertext is unreadable"

    async def test_a_decrypted_payload_that_is_not_an_object_is_refused(
        self, repo, fixed_secret
    ) -> None:
        cell = ProviderCredentialCell("gemini")
        repo.ciphertexts["gemini"] = sealing_data_key(cell.user_id).seal(
            cell, '["not", "an", "object"]'
        )

        with pytest.raises(ValueError) as refused:
            await inspect_credential(CredentialProviderName.GEMINI)

        assert str(refused.value) == "decrypted provider credential payload is not a JSON object"

    async def test_an_env_only_deployment_refuses_writes(
        self, repo, fixed_secret, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "production")
        monkeypatch.setattr(settings, "AUTH_MODE", "workos")

        with pytest.raises(RuntimeError) as refused:
            await upsert(CredentialProviderName.GEMINI, ProviderConfig(api_key="sk-x"))

        assert str(refused.value) == (
            "This deployment reads provider credentials from the environment only; "
            "the credential store is not writable here"
        )


class TestCacheLifecycle:
    async def test_an_entry_expires_at_exactly_the_ttl(self, repo, fixed_secret, clock) -> None:
        await resolve(CredentialProviderName.TAVILY)
        clock.advance(service_module._CACHE_TTL_SECONDS)
        await resolve(CredentialProviderName.TAVILY)

        assert repo.find_calls == 2

    async def test_a_delete_leaves_the_cache_warm(self, repo, fixed_secret, redis_fake) -> None:
        await upsert(CredentialProviderName.TAVILY, ProviderConfig(api_key="tvly-key"))
        await delete(CredentialProviderName.TAVILY)
        reads = repo.find_calls

        assert await resolve(CredentialProviderName.TAVILY) is None
        assert repo.find_calls == reads

    def test_a_registered_hook_runs_on_every_local_invalidation(self) -> None:
        runs: list[str] = []
        service_module.on_local_invalidation(lambda: runs.append("ran"))

        service_module.invalidate_locally(CredentialProviderName.GEMINI)

        assert runs == ["ran"]


class TestSealedProviderRows:
    async def test_a_row_is_sealed_to_the_instance_and_its_provider(
        self, repo, fixed_secret
    ) -> None:
        await upsert(CredentialProviderName.GEMINI, ProviderConfig(api_key="AIza-key"))
        stored = repo.ciphertexts["gemini"]

        assert stored.startswith("v3.1.")
        repo.ciphertexts["tavily"] = stored
        assert (await inspect_credential(CredentialProviderName.TAVILY)).source is not (
            CredentialSource.STORED
        )

    async def test_every_open_is_audited_with_the_instance_as_actor(
        self, repo, fixed_secret
    ) -> None:
        await upsert(CredentialProviderName.GEMINI, ProviderConfig(api_key="AIza-key"))

        async with captured_wide_event() as event:
            await inspect_credential(CredentialProviderName.GEMINI)

        [audit] = [a for a in event["audit"] if a["msg"] == CREDENTIAL_OPENED_AUDIT]
        assert audit["actor"] == "instance"
        assert audit["provider"] == "gemini"
        assert audit["outcome"] == "ok"
        assert audit["purpose"] == "run"

    async def test_a_row_written_under_the_instance_secret_still_opens_and_is_audited_as_fernet(
        self, repo, fixed_secret
    ) -> None:
        legacy = Fernet(fernet_key_from(INSTANCE_SECRET)).encrypt(b'{"api_key": "sk-old"}')
        repo.ciphertexts["gemini"] = legacy.decode()

        async with captured_wide_event() as event:
            resolution = await inspect_credential(CredentialProviderName.GEMINI)

        assert resolution.config == ProviderConfig(api_key="sk-old")
        [audit] = [a for a in event["audit"] if a["msg"] == CREDENTIAL_OPENED_AUDIT]
        assert audit["format"] == "fernet"
