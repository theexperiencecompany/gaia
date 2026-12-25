"""The registered settings groups, exercised through a fresh validator.

The module-level settings_validator singleton registers its groups at
import time, so nothing that only imports the module ever runs the
registration again. These tests construct their own validator, which is what
makes the registration observable at all — and what lets the mutation gate
reach a verdict on it.
"""

from types import SimpleNamespace
from typing import NamedTuple

import pytest

from app.config.capability_requirements import unused_keys
from app.config.deployment import DeploymentKind, baseline_profile
from app.config.settings import Settings
from app.config.settings_validator import SettingsGroup, SettingsValidator
from tests.helpers import captured_wide_event

POSTHOG_GROUP = "Posthog Analytics"
INTERNAL_API_TOKEN_GROUP = "Web server rate-limit token"
SHARE_GROUP = "File Sharing"
#: Every PostHog setting with no default of its own, across the two PostHog groups.
POSTHOG_FIELDS = {
    name
    for name, field in Settings.model_fields.items()
    if name.startswith("POSTHOG_") and not field.default
}


class _ExpectedGroup(NamedTuple):
    """One predefined group's exact expected fields, in registration order."""

    name: str
    keys: list[str]
    description: str
    affected_features: str
    required_in_prod: bool
    all_required: bool
    docs_url: str | None
    alternative_group: str | None
    selfhost_setup: bool = True


# The full, in-order registration list `_register_predefined_groups()` builds.
# Every field of every group is asserted exactly below, so a mutated string,
# a flipped boolean, or an altered key list on any group fails a test.
EXPECTED_GROUPS: list[_ExpectedGroup] = [
    _ExpectedGroup(
        "Redis Connection",
        ["REDIS_URL"],
        "Redis cache and queue service",
        "Caching, rate limiting, and task scheduling",
        True,
        True,
        "https://redis.io/docs/connect/clients/",
        None,
    ),
    _ExpectedGroup(
        "PostgreSQL Connection",
        ["POSTGRES_URL"],
        "PostgreSQL database connection",
        "All database operations, user data, and application state",
        True,
        True,
        "https://www.postgresql.org/docs/current/libpq-connect.html#LIBPQ-CONNSTRING",
        None,
    ),
    _ExpectedGroup(
        "RabbitMQ Connection",
        ["RABBITMQ_URL"],
        "RabbitMQ message queue connection",
        "Asynchronous task processing and job queue",
        True,
        True,
        "https://www.rabbitmq.com/uri-spec.html",
        None,
    ),
    _ExpectedGroup(
        "WorkOS Authentication",
        ["WORKOS_API_KEY", "WORKOS_CLIENT_ID", "WORKOS_COOKIE_PASSWORD"],
        "WorkOS authentication service",
        "User authentication, login, and session management",
        True,
        True,
        "https://workos.com/docs/reference/api-keys",
        None,
        False,
    ),
    _ExpectedGroup(
        "Cloudinary Media Storage",
        ["CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET"],
        "Cloudinary media storage service",
        "File uploads, image storage, and support ticket attachments when "
        "BLOB_STORE is cloudinary (hosted, or a self-host that chose it)",
        True,
        True,
        "https://cloudinary.com/documentation/cloudinary_credentials",
        None,
        False,
    ),
    _ExpectedGroup(
        "S3 Blob Storage",
        ["S3_ENDPOINT_URL", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"],
        "S3-compatible bucket (AWS S3, Cloudflare R2, Railway, Backblaze B2, MinIO)",
        "File uploads, image storage, and support ticket attachments when BLOB_STORE is s3",
        False,
        True,
        "https://docs.heygaia.io/self-hosting/ai-models-and-tools#file-storage",
        None,
        False,
    ),
    _ExpectedGroup(
        "File Sharing",
        ["SHARE_GRANT_SECRET"],
        "HMAC signing secret for single-purpose file-share grants",
        "File attachments fetched by Composio during tool execution",
        True,
        True,
        None,
        None,
        False,
    ),
    _ExpectedGroup(
        "Speech Processing",
        ["DEEPGRAM_API_KEY"],
        "Speech-to-text transcription service",
        "Audio transcription and voice interaction",
        True,
        False,
        "https://deepgram.com/",
        None,
    ),
    _ExpectedGroup(
        "OpenAI Integration",
        ["OPENAI_API_KEY"],
        "OpenAI API integration (alternative to Google AI)",
        "AI chat, text generation, and language processing",
        True,
        True,
        "https://platform.openai.com/api-keys",
        "Google AI",
    ),
    _ExpectedGroup(
        "Google AI",
        ["GOOGLE_API_KEY"],
        "Google AI services (alternative to OpenAI)",
        "Google AI and ML capabilities",
        True,
        True,
        "https://console.cloud.google.com/apis/credentials",
        "OpenAI Integration",
    ),
    _ExpectedGroup(
        "Tavily Web Search",
        ["TAVILY_API_KEY"],
        "Tavily AI-powered web search integration",
        "Web search capabilities, image search, news search, and content extraction",
        True,
        True,
        "https://tavily.com/#api",
        None,
    ),
    _ExpectedGroup(
        "Firecrawl Web Scraping",
        ["FIRECRAWL_API_KEY"],
        "Firecrawl web scraping and content extraction service",
        "Advanced web content extraction, URL processing, and page scraping",
        True,
        True,
        "https://www.firecrawl.dev/",
        None,
    ),
    _ExpectedGroup(
        "Llama Index",
        ["LLAMA_INDEX_KEY"],
        "Llama Index for document processing and retrieval",
        "Advanced document indexing, RAG capabilities, and structured data retrieval",
        True,
        True,
        "https://docs.llamaindex.ai/",
        None,
        False,
    ),
    _ExpectedGroup(
        "Web server rate-limit token",
        ["INTERNAL_API_TOKEN"],
        "Shared secret the web app's server sends so the API counts it apart",
        "Without it, server-rendered pages share the anonymous per-address ceiling",
        True,
        True,
        None,
        None,
        False,
    ),
    _ExpectedGroup(
        "Resend Email Service",
        ["RESEND_API_KEY", "RESEND_AUDIENCE_ID", "EMAIL_UNSUBSCRIBE_SECRET", "EMAIL_FROM"],
        "Resend email delivery service",
        "Email notifications and communication",
        True,
        True,
        "https://resend.com/docs/api-reference/api-keys",
        None,
    ),
    _ExpectedGroup(
        "Weather Service",
        ["OPENWEATHER_API_KEY"],
        "OpenWeather API for weather data",
        "Weather forecasts and current conditions",
        True,
        True,
        "https://openweathermap.org/api",
        None,
        False,
    ),
    _ExpectedGroup(
        "Composio Integration",
        ["COMPOSIO_KEY", "COMPOSIO_WEBHOOK_SECRET"],
        "Composio integration service",
        "Composio platform integration and webhook processing",
        True,
        True,
        "https://docs.composio.dev/",
        None,
    ),
    _ExpectedGroup(
        "E2B Code Execution",
        ["E2B_API_KEY"],
        "E2B secure code execution environment",
        "Code execution and sandboxed environments",
        True,
        True,
        "https://e2b.dev/docs",
        None,
        False,
    ),
    _ExpectedGroup(
        "Browser Host",
        ["BROWSER_HOST_URL", "BROWSER_HOST_KEY", "BROWSER_CHROME_HOST_URL"],
        "gaia-browser-host: the BROWSER_ENGINE host + the Chromium host",
        "Browser automation (the executor's browser tools)",
        False,
        True,
        None,
        None,
        False,
    ),
    _ExpectedGroup(
        "Browser Takeover Links",
        ["BROWSER_TAKEOVER_TOKEN_SECRET"],
        "Signing secret for the browser live-view takeover links",
        "Taking over a running browser from chat",
        True,
        True,
        None,
        None,
        False,
    ),
    _ExpectedGroup(
        "Dodo Payments",
        ["DODO_PAYMENTS_API_KEY", "DODO_WEBHOOK_PAYMENTS_SECRET"],
        "Dodo payment processing service",
        "Payment processing and subscription management",
        True,
        True,
        "https://docs.dodopayments.com/",
        None,
        False,
    ),
    _ExpectedGroup(
        "Sentry Monitoring",
        ["SENTRY_DSN"],
        "Sentry error tracking and monitoring",
        "Error reporting and application monitoring",
        True,
        True,
        "https://docs.sentry.io/platforms/python/",
        None,
        False,
    ),
    _ExpectedGroup(
        "Posthog Analytics",
        ["POSTHOG_PROJECT_TOKEN", "POSTHOG_HOST"],
        "Posthog analytics and event tracking",
        "User behavior analytics and event tracking",
        False,
        True,
        "https://posthog.com/docs/api",
        None,
        False,
    ),
    _ExpectedGroup(
        "Posthog Erasure",
        ["POSTHOG_PERSONAL_API_KEY", "POSTHOG_PROJECT_ID"],
        "Deleting a person's analytics when their account is erased",
        "Account deletion: no account is erased until this is set",
        False,
        True,
        "https://posthog.com/docs/privacy/data-deletion",
        None,
        False,
    ),
]


def _missing_keys(
    missing: list[tuple[SettingsGroup, list[str]]], group_name: str
) -> list[str] | None:
    for group, keys in missing:
        if group.name == group_name:
            return keys
    return None


def test_predefined_groups_registered_count_and_order() -> None:
    """Catch a dropped, duplicated, or reordered register_group call by asserting count and name order."""
    groups = SettingsValidator().groups

    assert len(groups) == len(EXPECTED_GROUPS)
    assert [g.name for g in groups] == [e.name for e in EXPECTED_GROUPS]


@pytest.mark.parametrize("expected", EXPECTED_GROUPS, ids=[e.name for e in EXPECTED_GROUPS])
def test_predefined_group_fields_match_exactly(expected: _ExpectedGroup) -> None:
    """Every field of every registered group, asserted against its exact expected value — catches a mutated string literal, a flipped boolean, or an altered key list on any single group."""
    groups = {g.name: g for g in SettingsValidator().groups}

    group = groups[expected.name]

    assert group.keys == expected.keys
    assert group.description == expected.description
    assert group.affected_features == expected.affected_features
    assert (
        group.required_in(baseline_profile(DeploymentKind.PRODUCTION)) == expected.required_in_prod
    )
    assert group.all_required == expected.all_required
    assert group.docs_url == expected.docs_url
    assert group.alternative_group == expected.alternative_group
    assert group.selfhost_setup == expected.selfhost_setup


def test_a_configured_posthog_is_not_reported_missing() -> None:
    """The group's keys must be the settings attribute names verbatim, or the group reports missing however the app is configured."""
    settings_obj = SimpleNamespace(**dict.fromkeys(POSTHOG_FIELDS, "set"))

    missing = SettingsValidator().validate_settings(settings_obj)

    assert _missing_keys(missing, POSTHOG_GROUP) is None


def test_an_unconfigured_posthog_reports_every_posthog_setting() -> None:
    missing = SettingsValidator().validate_settings(SimpleNamespace())

    capturing = _missing_keys(missing, POSTHOG_GROUP) or []
    erasing = _missing_keys(missing, "Posthog Erasure") or []
    assert {*capturing, *erasing} == POSTHOG_FIELDS


async def test_missing_posthog_is_not_warned_about_in_production() -> None:
    """Analytics is optional in production — a missing token must not raise a CRITICAL on every boot, while a genuinely required group still does."""
    validator = SettingsValidator()
    validator.configure(show_warnings=True, profile=baseline_profile(DeploymentKind.PRODUCTION))
    validator.validate_settings(SimpleNamespace())

    async with captured_wide_event() as event:
        validator.log_validation_results()

    warned = {warning["group_name"]: warning["severity"] for warning in event["warnings"]}
    assert POSTHOG_GROUP not in warned
    assert warned["PostgreSQL Connection"] == "CRITICAL"


async def test_a_missing_chromium_host_override_is_not_critical_in_production() -> None:
    """BROWSER_CHROME_HOST_URL falls back to BROWSER_HOST_URL, so leaving it unset must not page anyone."""
    validator = SettingsValidator()
    validator.configure(show_warnings=True, profile=baseline_profile(DeploymentKind.PRODUCTION))
    validator.validate_settings(
        SimpleNamespace(
            BROWSER_HOST_URL="http://browser-host:8930",
            BROWSER_HOST_KEY="key",
            BROWSER_TAKEOVER_TOKEN_SECRET="x" * 64,
        )
    )

    async with captured_wide_event() as event:
        validator.log_validation_results()

    critical = {w["group_name"] for w in event["warnings"] if w["severity"] == "CRITICAL"}
    assert critical.isdisjoint({"Browser Host", "Browser Takeover Links"})


async def test_missing_posthog_is_warned_about_outside_production() -> None:
    validator = SettingsValidator()
    validator.configure(show_warnings=True, profile=baseline_profile(DeploymentKind.DEVELOPMENT))
    validator.validate_settings(SimpleNamespace())

    async with captured_wide_event() as event:
        validator.log_validation_results()

    posthog_warnings = [w for w in event["warnings"] if w["group_name"] == POSTHOG_GROUP]
    assert [set(w["missing_keys"]) for w in posthog_warnings] == [
        {"POSTHOG_PROJECT_TOKEN", "POSTHOG_HOST"}
    ]
    # Off GAIA Cloud nothing is CRITICAL, required groups included.
    assert "PostgreSQL Connection" in {w["group_name"] for w in event["warnings"]}
    assert {w["severity"] for w in event["warnings"]} == {"WARNING"}


def _group(validator: SettingsValidator, name: str) -> SettingsGroup:
    return next(group for group in validator.groups if group.name == name)


def test_the_share_group_publishes_the_prose_an_operator_reads() -> None:
    """Description reaches no runtime code path — scripts/dump_config_schema.py lifts it off this module's AST — so this is the only place it's checked."""
    group = _group(SettingsValidator(), SHARE_GROUP)

    assert group.description == "HMAC signing secret for single-purpose file-share grants"
    assert group.affected_features == "File attachments fetched by Composio during tool execution"


def test_a_configured_share_secret_is_not_reported_missing() -> None:
    """Same contract as the posthog group: the key must be the settings attribute name verbatim, or the group reports missing however configured."""
    settings_obj = SimpleNamespace(SHARE_GRANT_SECRET="set")

    missing = SettingsValidator().validate_settings(settings_obj)

    assert _missing_keys(missing, SHARE_GROUP) is None


def test_an_unconfigured_share_secret_is_reported_missing() -> None:
    missing = SettingsValidator().validate_settings(SimpleNamespace())

    assert _missing_keys(missing, SHARE_GROUP) == ["SHARE_GRANT_SECRET"]


async def test_a_missing_share_secret_names_what_it_breaks() -> None:
    """The warning is all an operator gets: without the affected-features line it says a key is missing but not that file attachments stop working."""
    validator = SettingsValidator()
    validator.configure(show_warnings=True, profile=baseline_profile(DeploymentKind.DEVELOPMENT))
    validator.validate_settings(SimpleNamespace())

    async with captured_wide_event() as event:
        validator.log_validation_results()

    warnings = [w for w in event["warnings"] if w["group_name"] == SHARE_GROUP]
    assert len(warnings) == 1
    assert warnings[0]["missing_keys"] == ["SHARE_GRANT_SECRET"]
    assert "attachments" in warnings[0]["affected_features"].lower()
    assert "Composio" in warnings[0]["affected_features"]


@pytest.mark.parametrize(
    "group_name",
    ["WorkOS Authentication", "Dodo Payments", "Cloudinary Media Storage", "S3 Blob Storage"],
)
def test_a_group_whose_capability_is_off_is_never_reported_missing(group_name: str) -> None:
    """A self-hosted instance signs in locally, bills nothing and keeps files on disk."""
    validator = SettingsValidator()
    validator.configure(show_warnings=True, profile=baseline_profile(DeploymentKind.SELFHOST))

    missing = validator.validate_settings(SimpleNamespace())

    assert _missing_keys(missing, group_name) is None


def test_production_still_reports_a_missing_workos_group() -> None:
    missing = SettingsValidator().validate_settings(SimpleNamespace())

    assert _missing_keys(missing, "WorkOS Authentication") is not None


def test_self_host_setup_never_prompts_for_a_key_its_profile_cannot_use() -> None:
    selfhost = baseline_profile(DeploymentKind.SELFHOST)
    unused = unused_keys(selfhost)

    prompted_but_unused = [
        group.name
        for group in SettingsValidator().groups
        if group.selfhost_setup and unused.issuperset(group.keys)
    ]

    assert prompted_but_unused == []


async def test_gaia_cloud_without_the_internal_api_token_warns_critically_at_boot() -> None:
    """Without it the edge web server's requests share one anonymous ceiling per Cloudflare address."""
    validator = SettingsValidator()
    validator.configure(show_warnings=True, profile=baseline_profile(DeploymentKind.PRODUCTION))
    validator.validate_settings(SimpleNamespace())

    async with captured_wide_event() as event:
        validator.log_validation_results()

    warned = {w["group_name"]: (w["severity"], w["missing_keys"]) for w in event["warnings"]}
    assert warned[INTERNAL_API_TOKEN_GROUP] == ("CRITICAL", ["INTERNAL_API_TOKEN"])


@pytest.mark.parametrize(
    ("all_required", "configured", "missing"),
    [
        (True, {"ONE"}, ["TWO"]),
        (True, {"ONE", "TWO"}, None),
        (False, {"ONE"}, None),
        (False, set[str](), ["ONE", "TWO"]),
    ],
)
def test_a_group_needing_any_key_is_missing_only_with_none_set(
    all_required: bool, configured: set[str], missing: list[str] | None
) -> None:
    validator = SettingsValidator()
    validator.groups = [
        SettingsGroup(
            name="Pair",
            keys=["ONE", "TWO"],
            description="",
            affected_features="",
            all_required=all_required,
        )
    ]
    found = validator.validate_settings(SimpleNamespace(**dict.fromkeys(configured, "set")))
    assert _missing_keys(found, "Pair") == missing
