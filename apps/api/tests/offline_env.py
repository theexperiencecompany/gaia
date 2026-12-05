"""Boot the API with no services and no vault, before any app import.

Shared by the test suite's root conftest and scripts/export_openapi.py:
both need create_app() to resolve settings from fake, hermetic values and
never dial Infisical. Everything here runs at import time by design — the
settings singleton is built the moment app.config.settings is imported,
so the environment has to be in place first.
"""

import os
from unittest.mock import patch

os.environ["ENV"] = "development"
# A dev .env's DEV_AUTH_BYPASS_EMAIL would short-circuit WorkOSAuthMiddleware here too.
# Forced empty, not popped: load_dotenv(override=False) at settings import won't
# re-inject over a key that already exists.
os.environ["DEV_AUTH_BYPASS_EMAIL"] = ""
# Same fix for other bool-typed dev overrides get_settings() resolves too early to catch.
# DEV_UNLIMITED_RATE_LIMITS causes 11 false rate-limiter failures if set; GAIA_SIM_MODE
# routes LLM calls to the stub; "" would be a pydantic bool_parsing error, so "false".
os.environ["DEV_UNLIMITED_RATE_LIMITS"] = "false"
os.environ["GAIA_SIM_MODE"] = "false"
# A dev project's auth config ids would replace the production ids tests pin.
os.environ["COMPOSIO_AUTH_CONFIG_OVERRIDES"] = "{}"
os.environ["COMPOSIO_MCP_SERVER_OVERRIDES"] = "{}"
# Code mode mints per-invocation tokens; pin it off so a developer's .env
# cannot leak execute env into hermetic bash tests. Opt in per test.
os.environ["ENABLE_CODE_MODE"] = "false"
# The console sink enqueues to a background thread, which only races the tests that
# assert on captured stdout/stderr. Write inline instead.
os.environ["LOG_ENQUEUE"] = "false"
os.environ.setdefault(
    "MONGO_DB",
    "mongodb://localhost:27017/gaia_test?serverSelectionTimeoutMS=100&connectTimeoutMS=100",
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("WORKOS_API_KEY", "sk_test_fake")
os.environ.setdefault("WORKOS_CLIENT_ID", "client_fake")
os.environ.setdefault("WORKOS_COOKIE_PASSWORD", "a" * 32)
os.environ.setdefault("RESEND_API_KEY", "re_test_fake")
os.environ.setdefault("RESEND_AUDIENCE_ID", "aud_fake")
os.environ.setdefault("EMAIL_UNSUBSCRIBE_SECRET", "test-unsubscribe-secret-" + "x" * 16)
os.environ.setdefault(
    "MCP_ENCRYPTION_KEY",
    "dGVzdF9lbmNyeXB0aW9uX2tleV8zMl9ieXRlcw==",  # pragma: allowlist secret
)
os.environ.setdefault("AGENT_SECRET", "test-agent-secret-" + "x" * 32)  # pragma: allowlist secret
# Signs brief edition URLs, which every brief view carries; env wins over the Mongo-held secret.
os.environ.setdefault(
    "INSTANCE_SECRET", "test-instance-secret-" + "x" * 32
)  # pragma: allowlist secret
# The self-host profile's infra-only required set (capability_requirements.py): the
# schema export boots under ENV=selfhost, so these need hermetic values too.
# setdefault-only — a test or export that sets them wins.
os.environ.setdefault("CHROMADB_HOST", "localhost")
os.environ.setdefault("CHROMADB_PORT", "8001")
os.environ.setdefault(
    "INTERNAL_API_TOKEN", "test-internal-token-" + "x" * 32
)  # pragma: allowlist secret
# One test database: the fixtures dial DATABASE_URL, the app's engine POSTGRES_URL.
# Either one set names it for both (selfhost-smoke exports only POSTGRES_URL); neither
# defaults to the CI test container's (scripts/ci/test-services.sh exports both equal).
os.environ.setdefault(
    "DATABASE_URL",
    os.environ.get(
        "POSTGRES_URL",
        "postgresql://gaia:gaia@localhost:5432/gaia_test",  # pragma: allowlist secret
    ),
)
if os.environ.setdefault("POSTGRES_URL", os.environ["DATABASE_URL"]) != os.environ["DATABASE_URL"]:
    raise RuntimeError(
        "POSTGRES_URL and DATABASE_URL name different databases; the app would not see "
        "the fixtures' data. Export one of them, or both equal."
    )
os.environ.setdefault("RABBITMQ_URL", "amqp://localhost:5672")
os.environ.setdefault("E2B_DOMAIN", "e2b.local")
os.environ.setdefault("BOT_SESSION_TOKEN_SECRET", "test-bot-session-secret-" + "x" * 16)
# Forced: a shell that exports it blank or short would fail Settings at import, before any fixture.
os.environ["BROWSER_TAKEOVER_TOKEN_SECRET"] = "test-browser-takeover-secret-" + "x" * 16

# LangChain ships every graph run to LangSmith when these are truthy (a dev .env sets
# them): runs get rate-limited (429s), the exporter retries on shutdown, and every
# agent test pays the latency. Forced off (not setdefault) to override the .env.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

# Same reasoning for Langfuse: it activates only when all three of these are set
# (app/config/langfuse.py), so blanking one disables it and stops the exporter
# blocking on shutdown retrying spans against a host the suite never contacts.
os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["LANGFUSE_SECRET_KEY"] = ""
os.environ["LANGFUSE_HOST"] = ""

# chromadb's telemetry client is a background network thread that makes the process
# fork-hostile: mutmut forking a child hit SIGTRAP (exit -5) before it wrote a byte,
# so every mutant of a Chroma-backed module came back "suspicious" and was ungradeable.
os.environ["ANONYMIZED_TELEMETRY"] = "false"
# darwin getproxies() hits the non-fork-safe SystemConfiguration framework, segfaulting
# a mutmut child that builds an httpx client there. A non-empty proxy var short-circuits
# it; NO_PROXY=* is behavior-neutral — httpx returns no proxies for it either way.
os.environ["no_proxy"] = "*"
os.environ["NO_PROXY"] = "*"

# HOST leaks into the model's context: fetchers.py renders the public artifact URL
# from it, so a dev box's apps/api/.env value and CI's production default would
# otherwise diverge. Pinned to match the value the context snapshots were recorded against.
os.environ["HOST"] = "http://localhost:8000"

# Same reasoning for PostHog: forced off (not setdefault) before the settings import
# below, because the provider's required_keys bind at decoration time from the
# settings singleton — a developer's .env token must not leak in.
os.environ["POSTHOG_PROJECT_TOKEN"] = ""
os.environ["POSTHOG_HOST"] = ""

# Arm the Infisical fence before any app import — get_settings() runs at import time,
# so a later patch would be too late. Patching shared.py.secrets first means every
# re-export downstream (app/config/secrets.py, settings.py:25) binds the mock by construction.
_early_infisical_patch = patch("shared.py.secrets.inject_infisical_secrets", return_value=None)
_early_infisical_patch.start()
