"""The capability table: what each deployment must set, pinned to what each one boots with today."""

import pytest

from app.config.capability_requirements import required_keys, unused_keys
from app.config.deployment import DeploymentKind, baseline_profile

# What a hosted production boot warns about when unset: every field
# ProductionSettings declared required, plus the WorkOS trio. Production boots
# without them, as it always has; only self-host refuses a missing key.
PRODUCTION_REQUIRED = frozenset(
    {
        "AGENT_SECRET", "BLOG_BEARER_TOKEN", "INFISICAL_MACHINE_IDENTITY_CLIENT_ID",
        "INFISICAL_MACHINE_IDENTITY_CLIENT_SECRET", "VAULT_KMS_KEY_ID", "BOT_SESSION_TOKEN_SECRET", "CHROMADB_HOST",
        "CHROMADB_PORT", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET",
        "CLOUDINARY_CLOUD_NAME", "COMPOSIO_KEY", "COMPOSIO_WEBHOOK_SECRET",
        "DEEPGRAM_API_KEY", "DODO_PAYMENTS_API_KEY", "DODO_WEBHOOK_PAYMENTS_SECRET",
        "E2B_API_KEY", "E2B_DOMAIN", "E2B_TEMPLATE_ID", "ELEVENLABS_API_KEY",
        "ELEVENLABS_TTS_MODEL", "ELEVENLABS_VOICE_ID", "EMAIL_UNSUBSCRIBE_SECRET",
        "FIGMA_MCP_CLIENT_ID", "FIGMA_MCP_CLIENT_SECRET", "FIRECRAWL_API_KEY",
        "GAIA_BACKEND_URL", "GOOGLE_API_KEY",
        "INTERNAL_API_TOKEN", "JUICEFS_META_URL_TEMPLATE", "LINK_CONTENT_BUCKET", "LIVEKIT_API_KEY",
        "LIVEKIT_API_SECRET",
        "LIVEKIT_URL", "LLAMA_INDEX_KEY", "CREDENTIAL_ENCRYPTION_KEY", "MONGO_DB",
        "NOTION_MCP_CLIENT_ID", "NOTION_MCP_CLIENT_SECRET", "OPENAI_API_KEY",
        "OPENROUTER_API_KEY", "OPENWEATHER_API_KEY", "POSTGRES_URL", "R2_ACCESS_KEY",
        "R2_ACCOUNT_ID", "R2_BUCKET", "R2_SECRET_KEY", "RABBITMQ_URL", "REDIS_URL",
        "RESEND_API_KEY", "RESEND_AUDIENCE_ID", "SENTRY_DSN", "SHARE_GRANT_SECRET",
        "TAVILY_API_KEY", "TURNSTILE_SECRET_KEY", "VERCEL_MCP_CLIENT_ID",
        "WORKOS_API_KEY", "WORKOS_CLIENT_ID", "WORKOS_COOKIE_PASSWORD",
    }
)  # fmt: skip

# What a self-host boot refuses to start without: infrastructure plus the CLI's machine secrets.
SELFHOST_REQUIRED = frozenset(
    {
        "AGENT_SECRET", "BOT_SESSION_TOKEN_SECRET", "CHROMADB_HOST", "CHROMADB_PORT",
        "EMAIL_UNSUBSCRIBE_SECRET", "INTERNAL_API_TOKEN", "CREDENTIAL_ENCRYPTION_KEY", "MONGO_DB",
        "POSTGRES_URL", "RABBITMQ_URL", "REDIS_URL",
    }
)  # fmt: skip


@pytest.mark.parametrize(
    "kind",
    # Production always required it; self-host is the regression.
    [
        DeploymentKind.PRODUCTION,
        pytest.param(DeploymentKind.SELFHOST, marks=pytest.mark.regression),
    ],
)
def test_every_real_deployment_needs_the_web_servers_token(kind: DeploymentKind) -> None:
    """Self-host's web server renders from one docker address too: without it every page is one anonymous viewer."""
    assert "INTERNAL_API_TOKEN" in required_keys(baseline_profile(kind))


@pytest.mark.parametrize(
    "kind",
    # Production always required it; self-host is the regression.
    [
        DeploymentKind.PRODUCTION,
        pytest.param(DeploymentKind.SELFHOST, marks=pytest.mark.regression),
    ],
)
def test_every_real_deployment_needs_the_key_that_seals_stored_credentials(
    kind: DeploymentKind,
) -> None:
    """Self-host booted without one, so it could store no MCP token or connector credential."""
    assert "CREDENTIAL_ENCRYPTION_KEY" in required_keys(baseline_profile(kind))


def test_production_requires_exactly_what_it_always_has() -> None:
    assert required_keys(baseline_profile(DeploymentKind.PRODUCTION)) == PRODUCTION_REQUIRED


def test_selfhost_requires_exactly_what_it_always_has() -> None:
    assert required_keys(baseline_profile(DeploymentKind.SELFHOST)) == SELFHOST_REQUIRED


def test_a_selfhost_instance_that_stores_files_in_cloudinary_needs_its_credentials() -> None:
    from app.config.deployment import BlobStoreKind, deployment_profile

    profile = deployment_profile(
        DeploymentKind.SELFHOST,
        "local",
        unlimited_usage=False,
        local_code_sandbox=False,
        blob_store=BlobStoreKind.CLOUDINARY,
    )

    assert {"CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET"} <= (
        required_keys(profile)
    )


def test_a_selfhost_instance_that_stores_files_in_s3_needs_the_bucket_settings() -> None:
    from app.config.deployment import BlobStoreKind, deployment_profile

    s3_keys = {"S3_ENDPOINT_URL", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"}
    profile = deployment_profile(
        DeploymentKind.SELFHOST,
        "local",
        unlimited_usage=False,
        local_code_sandbox=False,
        blob_store=BlobStoreKind.S3,
    )

    assert s3_keys <= required_keys(profile)
    assert s3_keys <= unused_keys(baseline_profile(DeploymentKind.SELFHOST))


@pytest.mark.parametrize("kind", list(DeploymentKind))
def test_a_key_is_never_both_required_and_unused(kind: DeploymentKind) -> None:
    profile = baseline_profile(kind)

    assert required_keys(profile).isdisjoint(unused_keys(profile))
