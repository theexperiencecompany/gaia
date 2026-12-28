"""Application settings: one class, validated against the deployment's capabilities.

.env loads first, then Infisical secrets; Settings reads ENV and the rest, and
refuses to boot a real deployment missing a key its profile needs. Add a field
as optional here, and if a capability needs it, add it to
app/config/capability_requirements.py.
"""

from functools import lru_cache
import time
from typing import Literal, Self, TypedDict, cast
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import Field, ValidationInfo, computed_field, field_validator, model_validator
from pydantic_settings import SettingsConfigDict

from app.config.browser_host_settings import BrowserHostSettings
from app.config.capability_requirements import required_keys
from app.config.deployment import (
    BlobStoreKind,
    DeploymentKind,
    DeploymentProfile,
    LinkBase,
    deployment_profile,
)
from app.config.secrets import inject_infisical_secrets
from app.config.settings_validator import settings_validator
from app.constants.bot import (
    GAIA_CLOUD_DISCORD_CLIENT_ID,
    GAIA_CLOUD_SLACK_CLIENT_ID,
    GAIA_CLOUD_TELEGRAM_BOT_USERNAME,
    GAIA_CLOUD_WHATSAPP_NUMBER,
)
from app.constants.browser import BROWSER_RUN_CAP_SECONDS, BrowserProvider
from app.constants.email import BRIEF_SENDER, EmailProviderName, brief_sender
from app.constants.execute import SANDBOX_EXECUTE_TOKEN_SECRET_MIN_CHARS
from app.constants.files import S3AddressingStyle
from app.constants.integrations import COMPOSIO_CALLBACK_PATH
from app.constants.llm import DevLLMApi
from app.constants.log_tags import LogTag
from app.constants.platform_links import Platform, platform_callback_path
from app.constants.search import (
    CRAWL4AI_DEFAULT_MAX_BROWSERS,
    CRAWL4AI_MIN_MAX_BROWSERS,
)
from app.constants.short_links import SHORTLINK_WEB_ROUTE
from shared.py.wide_events import log

MIN_LINK_CONTENT_SIGNING_KEY_LENGTH = 32
#: The shortest HS256 secret takeover_token signs live-view takeover links with.
MIN_BROWSER_TAKEOVER_TOKEN_SECRET_LENGTH = 32

load_dotenv()


class _DeploymentSelection(TypedDict, total=False):
    """The fields validators read off pydantic's plain field-name-to-value mapping."""

    ENV: str
    AUTH_MODE: str


class Settings(BrowserHostSettings):
    """The one settings class: optional integrations, required by the capability table.

    What a deployment must set follows its profile (app/config/capability_requirements.py);
    a real deployment refuses to boot without it, development only warns.
    """

    SHOW_MISSING_KEY_WARNINGS: bool = True

    # Authentication & OAuth: workos (default, hosted/dev) or local (self-host
    # email+password sessions; the default under ENV=selfhost).
    AUTH_MODE: Literal["workos", "local"] = "workos"

    # Dev-only overrides; production code reads them (app/agents/llm/client.py
    # evaluates GAIA_SIM_MODE at import time), and a real deployment refuses to boot with one set.
    GAIA_SIM_MODE: bool = False  # every LLM factory resolves to the local scripted stub
    # Where the scripted stub lives when sim mode is on; every sim client (models,
    # artifacts, embeddings) asks it there (defaults to SIM_STUB_BASE_URL when unset).
    OPENROUTER_BASE_URL: str | None = None
    # tools/provider-sim's CA: a self-host call container trusts it, so a connector's real CLI or
    # SDK talks to the simulated provider over TLS (tests/e2e/connectors).
    CONNECTOR_SIM_CA_PATH: str | None = None
    # host:port the simulator answers this process on: every REST connector call dials it instead.
    CONNECTOR_SIM_ADDRESS: str | None = None
    # Every request authenticates as this user with no WorkOS session.
    DEV_AUTH_BYPASS_EMAIL: str | None = None
    # Dev-only: lift every per-user rate limit. Eval harnesses drive thousands
    # of requests/day against a free-plan dev user, which 429s at 200/day
    # otherwise. get_settings() refuses production boot when set.
    DEV_UNLIMITED_RATE_LIMITS: bool = False
    # Self-host opt-in for the local Docker-exec coding sandbox. Set only by the
    # docker-compose.sandbox.yml override (`gaia up --code-sandbox`), which is
    # also what mounts the Docker socket it needs.
    LOCAL_CODE_SANDBOX: bool = False
    # Answers every request 503 MAINTENANCE and closes every WebSocket with 1013 without
    # touching a database; flip with an env var and a restart (see MaintenanceMiddleware).
    MAINTENANCE_MODE: bool = False
    # False serves HTTP normally but starts no queue worker, cron, dead-letter tap or
    # boot-time job scheduling. Requests can still enqueue jobs, so a private copy that
    # must not act on user data needs its own Redis.
    BACKGROUND_WORK: bool = True
    # How long a stopping process lets its running work finish or hand itself to the next
    # process, counted from the stop request. Set it with the container's stop grace, which
    # must be longer by BACKGROUND_CANCEL_SECONDS and the teardown of the services.
    SHUTDOWN_DRAIN_SECONDS: float = 30.0
    # Where files live; unset is the deployment's default (see deployment_profile).
    BLOB_STORE: BlobStoreKind | None = None
    # Where blobs live under BLOB_STORE=local; the self-host compose mounts the
    # gaia-selfhost_files volume here.
    LOCAL_FILE_STORAGE_PATH: str = "/var/lib/gaia/files"
    # The bucket under BLOB_STORE=s3; on Railway, reference the bucket's
    # ENDPOINT, BUCKET, ACCESS_KEY_ID, SECRET_ACCESS_KEY and REGION variables.
    S3_ENDPOINT_URL: str | None = None
    S3_BUCKET: str | None = None
    S3_ACCESS_KEY_ID: str | None = None
    S3_SECRET_ACCESS_KEY: str | None = None
    # Unset signs requests for us-east-1, which MinIO and most S3-compatible services accept.
    S3_REGION: str | None = None
    S3_ADDRESSING_STYLE: S3AddressingStyle = S3AddressingStyle.VIRTUAL
    # Shared-link file snapshots. Under BLOB_STORE=local or s3 they share the
    # blob store; under cloudinary they go to this R2 bucket (R2_ACCOUNT_ID's keys).
    LINK_CONTENT_BUCKET: str | None = None
    # The content origin that serves snapshot bytes, with a {content_id}
    # placeholder: https://{content_id}.heygaia.link on GAIA Cloud. Unset, HTML
    # shows as source and other files as downloads (no active link content).
    LINK_CONTENT_URL_TEMPLATE: str | None = None
    # Signs the short-lived content tokens that origin checks (min 32 chars).
    LINK_CONTENT_SIGNING_KEY: str | None = None
    # Shared with GAIA Cloud's usercontent Worker, the only caller whose named content
    # host is believed. Unset (any self-host: its proxy keeps the Host), none is.
    LINK_CONTENT_EDGE_TOKEN: str | None = None
    # The bots' HMAC key for hashed platform ids in logs; the same value here
    # makes the API's user_hash join the bots'. Unset falls back like the bots.
    BOT_LOG_HASH_SECRET: str | None = None

    # ----------------------------------------------
    # Database Connections
    # ----------------------------------------------
    POSTGRES_URL: str
    # The role the release step runs DDL as (scripts/post_deploy.py), so the app's own
    # role needs only reads and writes. Unset where one role does both (development, self-host).
    POSTGRES_MIGRATION_URL: str | None = None
    # Engine + checkpointer = PgBouncer's 20 server connections (default_pool_size) per process,
    # so a burst queues in the app pool where gaia_db_pool_wait_seconds sees it. No overflow: an
    # idle client holds no server connection behind transaction pooling.
    POSTGRES_POOL_SIZE: int = 10
    POSTGRES_MAX_OVERFLOW: int = 0
    POSTGRES_CHECKPOINTER_POOL_SIZE: int = 10
    # Below the ~15 min after which Swarm's conntrack drops an idle TCP flow.
    POSTGRES_POOL_RECYCLE_SECONDS: int = 300
    REDIS_URL: str

    # WorkOS credentials only required in workos mode (see the AUTH_MODE
    # validator on the base).
    WORKOS_API_KEY: str | None = None
    WORKOS_CLIENT_ID: str | None = None
    WORKOS_COOKIE_PASSWORD: str | None = None

    @field_validator("WORKOS_API_KEY", "WORKOS_CLIENT_ID", "WORKOS_COOKIE_PASSWORD")
    @classmethod
    def _require_workos_credentials_when_selected(
        cls, v: str | None, info: ValidationInfo
    ) -> str | None:
        selection: _DeploymentSelection = cast(_DeploymentSelection, info.data)
        if selection.get("AUTH_MODE") == "workos" and not v:
            raise ValueError(f"{info.field_name} is required when AUTH_MODE=workos")
        return v

    # Instance-wide secret. Env wins; otherwise generated once and persisted in
    # Postgres by the secrets store (survives container recreation). Signs local
    # sessions and derives Fernet keys for stored provider credentials.
    INSTANCE_SECRET: str | None = None

    # Proves that whoever creates a self-host's first account, its administrator,
    # runs the server. Written by the CLI or the platform; unused once that account exists.
    SETUP_TOKEN: str | None = None

    # Ollama endpoint as seen from THIS process; unset means no Ollama lane.
    # Inside Docker the host is http://host.docker.internal:11434.
    OLLAMA_BASE_URL: str | None = None

    # Hostname that reaches the machine GAIA runs on from inside its container
    # (host.docker.internal under the self-host compose). When set, a custom MCP
    # server added as localhost/127.0.0.1 is dialed through it instead.
    LOOPBACK_HOST_ALIAS: str | None = None

    # ----------------------------------------------
    # Environment & Deployment
    # ----------------------------------------------
    HOST: str = "https://api.heygaia.io"
    FRONTEND_URL: str = "https://heygaia.io"
    # Where the API reaches the web server itself. Unset, it is FRONTEND_URL; a
    # self-host names the web container, since its public URL may not resolve from here.
    WEB_INTERNAL_URL: str = "https://heygaia.io"
    # Short-link base (heygaia.link/<slug> on GAIA Cloud). Unset elsewhere, it is
    # FRONTEND_URL/l, the instance's own route. No trailing slash.
    SHORTLINK_BASE_URL: str = "https://heygaia.link"
    # Sender of notification and brief email. Unset on a self-host, it is
    # brief@<FRONTEND_URL's host>: a domain its own Resend account must verify.
    EMAIL_FROM: str = BRIEF_SENDER
    ENABLE_LAZY_LOADING: bool = True
    # Code mode — bash-injected `gaia.execute` client letting sandbox scripts
    # call GAIA tools back server-side. On by default; off mints no token
    # (bash itself still runs; scripts just get no GAIA_EXECUTE_* env).
    ENABLE_CODE_MODE: bool = True
    # Inline each integration tool's return shape in the retrieve_tools doc so a
    # script can be written without a get_tool_schema call. App-wide, not per user.
    # Off by default: discovery docs carry args only and never read the observed-shape store.
    ENABLE_INLINE_TOOL_RETURNS: bool = False
    # Trigger gates skip a run JEV is sure its event does not need. The kill switch:
    # off still evaluates and records every gate, but every run goes ahead.
    ENABLE_TRIGGER_GATES: bool = True
    # Private agent lab — Claude Code / OpenCode CLIs inside the
    # per-user E2B sandbox, controllable from chat. Off by default; PostHog
    # targeting enables it for specific users.
    ENABLE_AGENT_LAB: bool = False
    # People deleting their own account from Settings. Off by default; PostHog
    # targeting enables it for specific users.
    ENABLE_ACCOUNT_DELETION: bool = False

    @field_validator("HOST", "FRONTEND_URL", "WEB_INTERNAL_URL", "SHORTLINK_BASE_URL", mode="after")
    @classmethod
    def _strip_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @property
    def deployment(self) -> DeploymentProfile:
        """Return the instance's capabilities; every deployment difference reads from here."""
        return deployment_profile(
            DeploymentKind(self.ENV),
            self.AUTH_MODE,
            unlimited_usage=self.DEV_UNLIMITED_RATE_LIMITS,
            local_code_sandbox=self.LOCAL_CODE_SANDBOX,
            blob_store=self.BLOB_STORE,
        )

    @property
    def background_work_enabled(self) -> bool:
        """Whether this process may start background work; the one owner of that decision."""
        return self.BACKGROUND_WORK and not self.MAINTENANCE_MODE

    @property
    def telegram_bot_username(self) -> str | None:
        """The Telegram bot for this instance, from env or the shared identity file."""
        return self.TELEGRAM_BOT_USERNAME

    # Outbound Email. EMAIL_PROVIDER keys the registry in
    # app/services/email/providers.
    EMAIL_PROVIDER: EmailProviderName = EmailProviderName.RESEND

    # Optional coupon surfaced alongside the checkout link in every 402
    # "subscription required" response. Unset means no code is advertised.
    PAYWALL_DISCOUNT_CODE: str | None = None
    # Coupon the founder's letter offers. Unset means the letter carries no offer.
    FOUNDER_LETTER_DISCOUNT_CODE: str | None = None

    # ----------------------------------------------
    # Observability
    # ----------------------------------------------
    POSTHOG_PROJECT_TOKEN: str | None = None
    POSTHOG_HOST: str | None = None
    # Erasing an account deletes its PostHog person and events, which the capture token
    # cannot do: a personal API key scoped to person:write on this project.
    POSTHOG_PERSONAL_API_KEY: str | None = None
    POSTHOG_PROJECT_ID: str | None = None
    # The private API's host; POSTHOG_HOST is the ingestion one.
    POSTHOG_API_HOST: str = "https://us.posthog.com"

    # Secret token Prometheus sends as "Authorization: Bearer <token>" when
    # scraping /metrics. Generate with: openssl rand -hex 32
    METRICS_TOKEN: str | None = None

    # Langfuse — opt-in self-hosted LLM observability. Traces ship only when
    # all three are set; missing any one is a silent no-op in every env.
    LANGFUSE_PUBLIC_KEY: str | None = None
    LANGFUSE_SECRET_KEY: str | None = None
    LANGFUSE_HOST: str | None = None

    # ----------------------------------------------
    # Profiling & Performance Monitoring
    # ----------------------------------------------
    ENABLE_PROFILING: bool = False  # Must be explicitly enabled via .env
    PROFILING_SAMPLE_RATE: float = 1.0  # 100% of requests by default

    # Concurrent jobs PER WORKER; sized via Little's Law (mean task 10.9s at
    # 0.72 tasks/s needs ~8). Fleet ceiling is 10 x M workers — scale this DOWN
    # (~ceil(8/M)) per worker added, since pools sum to 35 conns vs max 100.
    ARQ_MAX_JOBS: int = 10

    # Process-wide cap on concurrent Chromium instances (see constants/search.py).
    # Falls back to the default on non-integer input; clamped to at least
    # CRAWL4AI_MIN_MAX_BROWSERS so a 0/negative value can't deadlock all crawler access.
    CRAWL4AI_MAX_BROWSERS: int = CRAWL4AI_DEFAULT_MAX_BROWSERS

    @field_validator("CRAWL4AI_MAX_BROWSERS", mode="before")
    @classmethod
    def _normalize_crawl4ai_max_browsers(cls, value: int | str | None) -> int:
        if value is None:
            return CRAWL4AI_DEFAULT_MAX_BROWSERS
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return CRAWL4AI_DEFAULT_MAX_BROWSERS
        return max(CRAWL4AI_MIN_MAX_BROWSERS, parsed)

    # --- Browser providers: "local" (our servers) or "cloudflare", one switch per job ---

    # PDF exports and brief images; cloudflare opens a Browser Run session.
    RENDER_BROWSER_PROVIDER: BrowserProvider = BrowserProvider.LOCAL
    # Page fetch, deep research and profile crawls; cloudflare reads pages through Browser Run.
    CRAWL_BROWSER_PROVIDER: BrowserProvider = BrowserProvider.LOCAL
    # The agent's live browser; cloudflare gives each session its own Container.
    LIVE_BROWSER_PROVIDER: BrowserProvider = BrowserProvider.LOCAL
    # API token with "Browser Run - Edit", and its account when that is not R2_ACCOUNT_ID's.
    CLOUDFLARE_BROWSER_RUN_TOKEN: str | None = None
    CLOUDFLARE_BROWSER_RUN_ACCOUNT_ID: str | None = None
    # https origin of apps/browser-host-worker; it shares BROWSER_HOST_KEY with the API.
    BROWSER_CONTAINERS_URL: str = ""

    # --- Browser automation ---
    # Always on in every environment; an unreachable host fails loudly at task time.

    # Cloudflare R2, the fast edge store for browser step screenshots; Cloudinary
    # stays the durable store for arbitrary user files. Optional: any unset field
    # falls back to inline data URLs. Use a custom domain in prod, r2.dev is rate-limited.
    CLOUDFLARE_ACCOUNT_ID: str | None = None
    R2_ACCESS_KEY_ID: str | None = None
    R2_SECRET_ACCESS_KEY: str | None = None
    R2_PUBLIC_BASE_URL: str | None = None

    # --- Browser host (gaia-browser-host, our own low-RAM Chromium host) ---

    # One long-lived Chromium, one isolated context per session, proxied over
    # CDP with an authenticated screencast live view. Reached internally by
    # service name; override locally to http://localhost:8930.

    # The Chromium host every browser opens on when BROWSER_HOST_URL runs Obscura;
    # unset, browsers open on BROWSER_HOST_URL. It runs BROWSER_ENGINE=chromium with
    # its OWN address as BROWSER_HOST_URL, since a host builds its CDP/live URLs from it.
    BROWSER_CHROME_HOST_URL: str | None = None
    # Retired name of BROWSER_CHROME_HOST_URL, read only to refuse a deployment still setting it.
    BROWSER_FALLBACK_HOST_URL: str | None = None
    # How long one executor run may drive the browser (BROWSER_RUN_CAP_SECONDS); the
    # browser stack tier shortens it to reach the cap inside a test.
    BROWSER_RUN_CAP_SECONDS: int = BROWSER_RUN_CAP_SECONDS

    # Fernet key (32 url-safe base64 bytes) encrypting each user's saved browser
    # login (storage_state) at rest in Postgres. Infisical-provided in production;
    # persistence fails loud if a save/load is attempted while it's unset.
    BROWSER_STATE_ENCRYPTION_KEY: str | None = None
    # HMAC secret (>=32 chars) for the short-lived live-view takeover JWT handed
    # to a user's own bot channel so they can take over a handoff without a web login.
    BROWSER_TAKEOVER_TOKEN_SECRET: str | None = None
    # When false, a session's login is never persisted or restored (per-deployment
    # opt-out of "log in once, reuse next time").
    BROWSER_PERSIST_LOGINS: bool = True

    # Custom OpenRouter/OpenAI-compatible endpoint for cheap bulk dev/test usage.
    # All three must be set; the "custom" provider is registered exclusively in
    # development (see register_llm_providers), so these have no effect in production.
    DEV_LLM_BASE_URL: str | None = None
    DEV_LLM_API_KEY: str | None = None
    DEV_LLM_MODEL: str | None = None
    # Which API the endpoint is called through. OpenAI's reasoning models need
    # "responses": their chat completions reject function tools with reasoning on.
    DEV_LLM_API: DevLLMApi = DevLLMApi.CHAT_COMPLETIONS
    # Default model for every dev request that doesn't pick one in the chat-header
    # selector — any DEV_MODEL_OPTIONS key from app/constants/llm.py ("custom" =
    # the endpoint above). An explicit selector choice still wins.
    DEV_DEFAULT_MODEL: str | None = None
    # Integration id -> auth config id, as JSON, for a Composio project other than
    # production's, whose auth config ids the integration catalog hardcodes.
    # Point a local run at a stand-in server so it never reaches Composio itself.
    COMPOSIO_BASE_URL: str = "https://backend.composio.dev"
    COMPOSIO_AUTH_CONFIG_OVERRIDES: dict[str, str] = Field(default_factory=dict)
    # Integration id -> hosted MCP server id, as JSON, for the same project: the catalog
    # hardcodes production's server ids too (app/constants/mcp.py).
    COMPOSIO_MCP_SERVER_OVERRIDES: dict[str, str] = Field(default_factory=dict)

    # Deletes a workflow conversation's LangGraph checkpoint threads before every
    # run, so run N stops replaying runs 1..N-1 (one production workflow held
    # 1.39 MB across three threads). Kill switch: set false to disable without a deploy.
    WORKFLOW_THREAD_RESET_ENABLED: bool = True

    # Optional GitHub token (no scopes needed): 5,000 API requests/hour vs
    # 60/hour without, for discovering and installing skills from GitHub.
    GITHUB_TOKEN: str | None = None

    # Rejected rather than stripped because the e2b SDK reads os.environ verbatim —
    # "" there silently falls back to the US cluster, padding yields a broken URL.
    @field_validator("E2B_DOMAIN", mode="after")
    @classmethod
    def _reject_unusable_e2b_domain(cls, v: str | None) -> str | None:
        if v is not None and (not v or v != v.strip()):
            raise ValueError("E2B_DOMAIN must be non-empty and free of surrounding whitespace")
        return v

    # ----------------------------------------------
    # Computed Properties
    # ----------------------------------------------

    # OAuth Callback URLs
    @computed_field
    @property
    def WORKOS_REDIRECT_URI(self) -> str:
        """WorkOS OAuth callback URL."""
        return f"{self.HOST}/api/v1/oauth/workos/callback"

    @computed_field
    @property
    def WORKOS_DESKTOP_REDIRECT_URI(self) -> str:
        """WorkOS OAuth callback URL for desktop app."""
        return f"{self.HOST}/api/v1/oauth/workos/desktop/callback"

    @computed_field
    @property
    def WORKOS_MOBILE_REDIRECT_URI(self) -> str:
        """WorkOS OAuth callback URL for mobile app."""
        return f"{self.HOST}/api/v1/oauth/workos/mobile/callback"

    @computed_field
    @property
    def COMPOSIO_REDIRECT_URI(self) -> str:
        """Composio OAuth callback URL."""
        return f"{self.HOST}{COMPOSIO_CALLBACK_PATH}"

    @computed_field
    @property
    def DISCORD_OAUTH_REDIRECT_URI(self) -> str:
        """Discord OAuth callback URL."""
        return f"{self.HOST}{platform_callback_path(Platform.DISCORD)}"

    @computed_field
    @property
    def SLACK_OAUTH_REDIRECT_URI(self) -> str:
        """Slack OAuth callback URL; development goes through the redirectmeto proxy to localhost."""
        if self.deployment.dev_tools:
            return (
                "https://redirectmeto.com/http://localhost:8000/api/v1/platform-auth/slack/callback"
            )
        return f"{self.HOST}{platform_callback_path(Platform.SLACK)}"

    # Code mode (sandbox scripts calling GAIA tools via /sandbox/execute).
    # Both unset = code mode ships dark: bash injects no execute token. The callback
    # URL must be reachable FROM the E2B sandbox (public API base in prod).
    SANDBOX_EXECUTE_TOKEN_SECRET: str | None = None
    SANDBOX_EXECUTE_CALLBACK_URL: str | None = None
    # Sandbox run events (hooks POSTing to /api/v1/lab/events); must be reachable
    # from the E2B sandbox, so the public API base in prod. Unset = bash
    # run_todo_id refuses to launch, since the run could never report back.
    SANDBOX_LAB_EVENTS_CALLBACK_URL: str | None = None
    # The same receiver as a self-host local sandbox container reaches it: the
    # proxy's published port on the host gateway. Set by docker-compose.sandbox.yml.
    LOCAL_SANDBOX_LAB_EVENTS_CALLBACK_URL: str | None = None
    # Template for users with the AGENT_LAB flag: the default one's 1GB OOM-kills
    # coding-agent CLIs. Built with build_e2b_template.py --memory-mb 8192.
    E2B_AGENT_LAB_TEMPLATE_ID: str | None = None
    # Lab sandbox lifetime, at most the E2B team's cap: a create asking more is
    # rejected (dev/staging team: 1h). Production's Pro team allows 12h (43200).
    E2B_AGENT_LAB_LIFETIME_SECONDS: int = 3600

    # Rejected at startup rather than at mint time: the token's user_id is a
    # claim nothing else binds, so a guessable secret means running any user's
    # tools. A deploy that sets a short one must not boot.
    @field_validator("SANDBOX_EXECUTE_TOKEN_SECRET", mode="after")
    @classmethod
    def _reject_weak_sandbox_execute_secret(cls, v: str | None) -> str | None:
        # A blank value is how a templated deploy (compose, Infisical, k8s) spells
        # "unset" — code mode then ships dark. Only a SHORT but present secret is
        # worth refusing to boot for; failing on "" took the whole API down once.
        if not v:
            return None
        if len(v) < SANDBOX_EXECUTE_TOKEN_SECRET_MIN_CHARS:
            raise ValueError(
                "SANDBOX_EXECUTE_TOKEN_SECRET must be at least "
                f"{SANDBOX_EXECUTE_TOKEN_SECRET_MIN_CHARS} characters"
            )
        return v

    # ----------------------------------------------
    # Database & Message Queue Connections
    # ----------------------------------------------
    RABBITMQ_URL: str | None = None

    # ----------------------------------------------
    # External API Integration Keys
    # ----------------------------------------------
    TAVILY_API_KEY: str | None = None
    LLAMA_INDEX_KEY: str | None = None

    # AI & Machine Learning
    OPENAI_API_KEY: str | None = None
    GOOGLE_API_KEY: str | None = None
    OPENROUTER_API_KEY: str | None = None
    # Cloudflare Workers AI; set together, they configure it (routing: see OVERRIDE_PROVIDERS).
    CLOUDFLARE_AI_ACCOUNT_ID: str | None = None
    CLOUDFLARE_AI_API_TOKEN: str | None = None

    # Weather Services
    OPENWEATHER_API_KEY: str | None = None

    # Email & Communication
    RESEND_API_KEY: str | None = None
    # Cloudflare Email Sending, used when EMAIL_PROVIDER=cloudflare.
    CLOUDFLARE_EMAIL_ACCOUNT_ID: str | None = None
    CLOUDFLARE_EMAIL_API_TOKEN: str | None = None
    EMAIL_UNSUBSCRIBE_SECRET: str | None = None
    # Addresses a development instance may really email; every other email it owes is dropped.
    EMAIL_TEST_RECIPIENTS: frozenset[str] = frozenset()
    # Held by Mailroom, the founders' email dashboard; unset, broadcasts have no routes here.
    MAILROOM_TOKEN: str | None = None
    # Accounts a broadcast's test goes to, by address.
    BROADCAST_TEST_RECIPIENTS: frozenset[str] = frozenset()
    # Signs single-purpose file-share grants (fetched by Composio during tool
    # execution). Dedicated secret so share tokens are domain-separated from
    # unsubscribe links.
    SHARE_GRANT_SECRET: str | None = None

    # Media Storage
    CLOUDINARY_CLOUD_NAME: str | None = None
    CLOUDINARY_API_KEY: str | None = None
    CLOUDINARY_API_SECRET: str | None = None

    # External Service Integration
    COMPOSIO_KEY: str | None = None
    FIRECRAWL_API_KEY: str | None = None

    # Multi-provider failover, all optional. Exa is the primary free workhorse
    # (20k/mo free); SearXNG is the self-hosted unlimited floor; Brave is a budget-capped booster.
    EXA_API_KEY: str | None = None
    BRAVE_API_KEY: str | None = None
    SEARXNG_BASE_URL: str | None = None

    # Voice Agent Configuration
    LIVEKIT_URL: str | None = None
    LIVEKIT_API_KEY: str | None = None
    LIVEKIT_API_SECRET: str | None = None
    AGENT_SECRET: str | None = None
    DEEPGRAM_API_KEY: str | None = None
    ELEVENLABS_API_KEY: str | None = None
    ELEVENLABS_TTS_MODEL: str | None = None
    GAIA_BACKEND_URL: str | None = None
    ELEVENLABS_VOICE_ID: str | None = None
    # URL the SHARED voice agent uses to reach THIS backend. Unset keeps the
    # agent on its boot-time GAIA_BACKEND_URL — set in multi-backend deployments
    # (one agent, many preview APIs).
    VOICE_AGENT_BACKEND_URL: str | None = None

    # ----------------------------------------------
    # Webhook Secrets & Security
    # ----------------------------------------------
    COMPOSIO_WEBHOOK_SECRET: str | None = None
    DODO_WEBHOOK_PAYMENTS_SECRET: str | None = None
    # Cloudflare Turnstile secret; the public contact form is refused without it.
    TURNSTILE_SECRET_KEY: str | None = None

    # ----------------------------------------------
    # Content Management
    # ----------------------------------------------

    # ----------------------------------------------
    # Code Execution Environment
    # ----------------------------------------------
    E2B_API_KEY: str | None = None
    E2B_TEMPLATE_ID: str | None = None  # gaia-coder template ID (run scripts/build_e2b_template.py)
    E2B_DOMAIN: str | None = None
    # A paused sandbox pays a full JuiceFS remount on resume. 60s paused too
    # eagerly between turns; trade-off vs live-sandbox count is the E2B quota
    # (scalable fix: the warm pool, E2B_WARM_POOL_TARGET_RATIO).
    E2B_SANDBOX_IDLE_PAUSE_SECONDS: int = 300
    E2B_DEFAULT_BASH_TIMEOUT: int = 120
    E2B_SANDBOX_EVICT_DAYS: int = 14
    E2B_WARM_POOL_TARGET_RATIO: float = 2.0  # Phase 2
    ARTIFACT_WATCHER_INODE_CACHE_SIZE: int = 4096  # accesslog mode only

    # ----------------------------------------------
    # Persistent Workspace Storage (R2 + JuiceFS)
    # ----------------------------------------------
    R2_ACCOUNT_ID: str | None = None
    R2_BUCKET: str | None = None  # e.g. "gaia-workspaces"
    R2_ACCESS_KEY: str | None = None
    R2_SECRET_KEY: str | None = None
    # Templated metadata URL, {shard} substituted at mount time, e.g.
    # "rediss://:pass@jfs-meta.heygaia.io:6380/{shard}". Password is split out
    # into META_PASSWORD before reaching the sandbox (_split_meta_url in services/sandbox/lifecycle.py).
    JUICEFS_META_URL_TEMPLATE: str | None = None
    JUICEFS_NUM_SHARDS: int = 1  # Phase 1: 1, Phase 2: 16
    # JuiceFS RSA-4096 private key (PEM), written to disk by the entrypoint on
    # boot. Optional — leave empty to skip client-side encryption (R2 at-rest
    # encryption still applies).
    JFS_ENCRYPTION_KEY: str | None = None
    JUICEFS_HOST_MOUNT_PATH: str = "/mnt/jfs"  # API container's sidecar mount
    # JuiceFS bootstrap supervisor (tune per env without a code change):
    JUICEFS_MOUNT_READY_TIMEOUT: int = 90  # secs to wait for mount readiness
    JUICEFS_BOOTSTRAP_MAX_ATTEMPTS: int = 20  # retries on transient meta errors
    JUICEFS_BOOTSTRAP_RETRY_BACKOFF: int = 3  # base secs, exponential, cap 15
    SESSION_RETENTION_DAYS: int = 30  # prune sessions after this inactivity
    SESSION_PRUNE_BATCH_LIMIT: int = 1000  # safety cap per prune task run

    # ----------------------------------------------
    # Payment Processing
    # ----------------------------------------------
    DODO_PAYMENTS_API_KEY: str | None = None
    DODO_PAYMENTS_BASE_URL: str | None = None
    # The app's numeric Apple ID, from App Store Connect; unset, nothing Apple signed is accepted.
    APPLE_APP_ID: int | None = None
    # The In-App Purchase key App Store Connect issues, which asks Apple for the notifications GAIA
    # missed. Needed once APPLE_APP_ID is set.
    APPLE_IAP_KEY_ID: str | None = None
    APPLE_IAP_ISSUER_ID: str | None = None
    APPLE_IAP_PRIVATE_KEY: str | None = None
    # The certificate (base64 DER) Xcode's local test store signs with. Development only: set, a
    # purchase made in that store turns Pro on.
    APPLE_LOCAL_STORE_CERTIFICATE: str | None = None
    # The key (base64 PKCS#8 DER) of that certificate, for a server that plays the store itself, so
    # a phone can try buying with nobody paying (/dev/store). Development only.
    APPLE_LOCAL_STORE_KEY: str | None = None

    # ----------------------------------------------
    # Monitoring & Analytics
    # ----------------------------------------------
    SENTRY_DSN: str | None = None

    # ----------------------------------------------
    # MCP OAuth Credentials
    # ----------------------------------------------

    # The key ring sealing every stored credential (services/mcp/credential_cipher.py): this is
    # key id 1, MCP_ENCRYPTION_KEYS adds ids as JSON {"2": "<Fernet.generate_key()>"}, and new
    # writes seal under MCP_ENCRYPTION_KEY_ID while every listed key still reads.
    MCP_ENCRYPTION_KEY: str | None = None
    MCP_ENCRYPTION_KEYS: dict[int, str] = Field(default_factory=dict)
    MCP_ENCRYPTION_KEY_ID: int = 1
    VERCEL_MCP_CLIENT_ID: str | None = None
    NOTION_MCP_CLIENT_ID: str | None = None
    NOTION_MCP_CLIENT_SECRET: str | None = None
    FIGMA_MCP_CLIENT_ID: str | None = None
    FIGMA_MCP_CLIENT_SECRET: str | None = None

    # ----------------------------------------------
    # Eval / Skills Test Config (used by tests/skills via tests/conftest.py)
    # ----------------------------------------------
    EVAL_USER_ID: str | None = None
    EVAL_USER_EMAIL: str | None = None
    EVAL_USER_NAME: str | None = None

    # ----------------------------------------------
    # Debug Config
    # ----------------------------------------------
    DEBUG_EMAIL_PROCESSING: bool = False

    # ----------------------------------------------
    # Bot Configuration
    # ----------------------------------------------
    GAIA_BOT_API_KEY: str | None = None
    # Shared with the web app's server. Only rate limiting reads it: its requests count
    # against the token's ceiling and the viewer they name. Never grants auth.
    INTERNAL_API_TOKEN: str | None = None
    # The value being rotated out, still accepted until every web server sends the new one.
    INTERNAL_API_TOKEN_PREVIOUS: str | None = None
    DISCORD_BOT_TOKEN: str | None = None
    DISCORD_CLIENT_ID: str | None = None
    SLACK_BOT_TOKEN: str | None = None
    SLACK_SIGNING_SECRET: str | None = None
    SLACK_APP_TOKEN: str | None = None
    # The workspace a self-hosted instance's Slack bot is installed in (set by `gaia bots add slack`).
    SLACK_WORKSPACE_URL: str | None = None
    TELEGRAM_BOT_TOKEN: str | None = None
    KAPSO_API_KEY: str | None = None
    KAPSO_PHONE_NUMBER_ID: str | None = None
    WHATSAPP_PHONE_NUMBER: str | None = (
        None  # E.164 without +, e.g. "15551234567" — used for wa.me links
    )
    SPECTRUM_PROJECT_ID: str | None = None
    SPECTRUM_PROJECT_SECRET: str | None = None

    # ----------------------------------------------
    # Delivery Failure Alerts (internal Slack app, optional)
    # ----------------------------------------------
    SLACK_DELIVERY_ALERTS_BOT_TOKEN: str | None = None
    SLACK_DELIVERY_ALERTS_CHANNEL_ID: str | None = None

    # ----------------------------------------------
    # Bot OAuth Configuration (Optional)
    # ----------------------------------------------
    DISCORD_OAUTH_CLIENT_ID: str | None = None
    DISCORD_OAUTH_CLIENT_SECRET: str | None = None
    SLACK_OAUTH_CLIENT_ID: str | None = None
    SLACK_OAUTH_CLIENT_SECRET: str | None = None
    TELEGRAM_BOT_USERNAME: str | None = None

    # ----------------------------------------------
    # Bot Session Token Configuration
    # ----------------------------------------------
    BOT_SESSION_TOKEN_SECRET: str | None = None  # min 32 chars - DO NOT reuse GAIA_BOT_API_KEY
    BOT_SESSION_TOKEN_EXPIRY_MINUTES: int = 15

    @model_validator(mode="after")
    def _default_hosted_bot_identity(self) -> Self:
        """Fill the hosted handles from the shared identity file when env leaves them unset."""
        if not self.deployment.hosted_bots:
            return self
        self.WHATSAPP_PHONE_NUMBER = self.WHATSAPP_PHONE_NUMBER or GAIA_CLOUD_WHATSAPP_NUMBER
        self.DISCORD_OAUTH_CLIENT_ID = self.DISCORD_OAUTH_CLIENT_ID or GAIA_CLOUD_DISCORD_CLIENT_ID
        self.SLACK_OAUTH_CLIENT_ID = self.SLACK_OAUTH_CLIENT_ID or GAIA_CLOUD_SLACK_CLIENT_ID
        self.TELEGRAM_BOT_USERNAME = self.TELEGRAM_BOT_USERNAME or GAIA_CLOUD_TELEGRAM_BOT_USERNAME
        return self

    @model_validator(mode="after")
    def _short_links_on_the_instances_web_app(self) -> Self:
        """Point minted links at this instance's web app /l route unless it resolves heygaia.link."""
        if (
            self.deployment.link_base is LinkBase.INSTANCE_WEB_ROUTE
            and "SHORTLINK_BASE_URL" not in self.model_fields_set
        ):
            self.SHORTLINK_BASE_URL = f"{self.FRONTEND_URL}{SHORTLINK_WEB_ROUTE}"
        return self

    @model_validator(mode="after")
    def _web_server_at_the_frontend_url(self) -> Self:
        """Reach the web server at FRONTEND_URL unless WEB_INTERNAL_URL names another address."""
        if "WEB_INTERNAL_URL" not in self.model_fields_set:
            self.WEB_INTERNAL_URL = self.FRONTEND_URL
        return self

    @model_validator(mode="after")
    def _email_from_the_instances_domain(self) -> Self:
        """Send from the instance's own web domain unless it is GAIA Cloud's or EMAIL_FROM is set."""
        if not self.deployment.gaia_mail_domain and "EMAIL_FROM" not in self.model_fields_set:
            host = urlsplit(self.FRONTEND_URL).hostname
            if not host:
                raise ValueError(
                    f"FRONTEND_URL {self.FRONTEND_URL!r} names no host to send email from"
                )
            self.EMAIL_FROM = brief_sender(host)
        return self

    @model_validator(mode="after")
    def _chosen_email_provider_is_reachable(self) -> Self:
        """Refuse to boot on a provider that could send nothing: email would stop without a word."""
        if self.EMAIL_PROVIDER is EmailProviderName.CLOUDFLARE and not (
            self.CLOUDFLARE_EMAIL_ACCOUNT_ID and self.CLOUDFLARE_EMAIL_API_TOKEN
        ):
            raise ValueError(
                "EMAIL_PROVIDER=cloudflare needs CLOUDFLARE_EMAIL_ACCOUNT_ID and "
                "CLOUDFLARE_EMAIL_API_TOKEN"
            )
        return self

    @field_validator(
        "LINK_CONTENT_URL_TEMPLATE",
        "LINK_CONTENT_SIGNING_KEY",
        "LINK_CONTENT_EDGE_TOKEN",
        mode="after",
    )
    @classmethod
    def _blank_link_content_setting_is_unset(cls, v: str | None) -> str | None:
        # A templated deploy spells "unset" as blank; failing on "" once took the whole API down.
        return v or None

    @model_validator(mode="after")
    def _link_content_origin_is_complete(self) -> Self:
        """Turn off a content origin that cannot name a snapshot's host or sign its tokens.

        A self-host refuses to boot (its .env is CLI-written); GAIA Cloud logs the
        error and serves shared files as text or downloads until it is fixed.
        """
        template = self.LINK_CONTENT_URL_TEMPLATE
        if template is None:
            return self
        key = self.LINK_CONTENT_SIGNING_KEY
        problem = None
        if "{content_id}" not in template:
            problem = "LINK_CONTENT_URL_TEMPLATE must contain {content_id}"
        elif urlsplit(template).netloc.lower() in {
            urlsplit(self.HOST).netloc.lower(),
            urlsplit(self.FRONTEND_URL).netloc.lower(),
        }:
            # The API and app hosts carry the session; user bytes there are the stored XSS this origin exists to stop.
            problem = "LINK_CONTENT_URL_TEMPLATE must name a host other than HOST and FRONTEND_URL"
        elif key is None or len(key) < MIN_LINK_CONTENT_SIGNING_KEY_LENGTH:
            problem = (
                "LINK_CONTENT_URL_TEMPLATE is set but LINK_CONTENT_SIGNING_KEY is missing or "
                f"shorter than {MIN_LINK_CONTENT_SIGNING_KEY_LENGTH} characters"
            )
        if problem is None:
            return self
        if self.deployment.requires_complete_config:
            raise RuntimeError(problem)
        log.error(f"{LogTag.STARTUP} link content origin turned off", problem=problem)
        self.LINK_CONTENT_URL_TEMPLATE = None
        return self

    @model_validator(mode="after")
    def _refuse_the_retired_chrome_host_name(self) -> Self:
        """Refuse BROWSER_FALLBACK_HOST_URL: ignored, it silently moved every browser off the Chrome host."""
        if self.BROWSER_FALLBACK_HOST_URL is not None:
            raise RuntimeError(
                "BROWSER_FALLBACK_HOST_URL was renamed to BROWSER_CHROME_HOST_URL; "
                "set the new name and remove the old one."
            )
        return self

    @model_validator(mode="after")
    def _cloudflare_browsers_can_be_reached(self) -> Self:
        """Refuse a cloudflare browser provider whose keys are missing: every browser it opens would fail."""
        needed: dict[str, tuple[BrowserProvider, dict[str, str | None]]] = {
            "RENDER_BROWSER_PROVIDER": (self.RENDER_BROWSER_PROVIDER, self._browser_run_keys()),
            "CRAWL_BROWSER_PROVIDER": (self.CRAWL_BROWSER_PROVIDER, self._browser_run_keys()),
            "LIVE_BROWSER_PROVIDER": (
                self.LIVE_BROWSER_PROVIDER,
                {
                    "BROWSER_CONTAINERS_URL": self.BROWSER_CONTAINERS_URL,
                    "BROWSER_HOST_KEY": self.BROWSER_HOST_KEY,
                },
            ),
        }
        for setting, (provider, keys) in needed.items():
            missing = [name for name, value in keys.items() if not value]
            if provider is BrowserProvider.CLOUDFLARE and missing:
                raise RuntimeError(
                    f"{setting}=cloudflare needs {' and '.join(missing)}; "
                    f"set them, or set {setting}=local."
                )
        return self

    @property
    def browser_run_account_id(self) -> str | None:
        """The Cloudflare account Browser Run is billed to: its own setting, else the R2 one."""
        return self.CLOUDFLARE_BROWSER_RUN_ACCOUNT_ID or self.R2_ACCOUNT_ID

    def _browser_run_keys(self) -> dict[str, str | None]:
        return {
            "CLOUDFLARE_BROWSER_RUN_ACCOUNT_ID (or R2_ACCOUNT_ID)": self.browser_run_account_id,
            "CLOUDFLARE_BROWSER_RUN_TOKEN": self.CLOUDFLARE_BROWSER_RUN_TOKEN,
        }

    @model_validator(mode="after")
    def _browser_takeover_links_can_be_signed(self) -> Self:
        """Refuse a deployment with a browser host and no secret to sign its takeover links.

        Raises RuntimeError rather than ValueError so pydantic does not fold a
        boot refusal into a field ValidationError.
        """
        secret = self.BROWSER_TAKEOVER_TOKEN_SECRET or ""
        if (
            self.deployment.browser_automation
            and len(secret) < MIN_BROWSER_TAKEOVER_TOKEN_SECRET_LENGTH
        ):
            raise RuntimeError(
                f"BROWSER_TAKEOVER_TOKEN_SECRET must be set ({MIN_BROWSER_TAKEOVER_TOKEN_SECRET_LENGTH}+ "
                "characters) whenever a browser "
                "host runs: it signs the live-view takeover links. Generate one with "
                "`openssl rand -hex 32`."
            )
        return self

    @model_validator(mode="before")
    @classmethod
    def _selfhost_signs_in_locally_by_default(cls, data: object) -> object:
        """Default AUTH_MODE to local under ENV=selfhost; WorkOS would leave no way to sign in."""
        if not isinstance(data, dict):
            return data
        selection: _DeploymentSelection = cast(_DeploymentSelection, data)
        if selection.get("AUTH_MODE") or selection.get("ENV") != DeploymentKind.SELFHOST:
            return data
        log.info(f"{LogTag.STARTUP} AUTH_MODE unset under ENV=selfhost - defaulting to local")
        return {**data, "AUTH_MODE": "local"}

    @model_validator(mode="after")
    def _refuse_what_the_deployment_must_not_run(self) -> Self:
        """Refuse a real deployment that sets a development override, or a self-host missing a required key.

        Raises RuntimeError rather than ValueError so pydantic does not fold a
        boot refusal into a field ValidationError. Building the profile refuses
        an invalid ENV/AUTH_MODE/BLOB_STORE combination first.
        """
        profile = self.deployment
        if not profile.dev_tools:
            for name, is_set in self._development_overrides().items():
                if is_set:
                    raise RuntimeError(
                        f"{name} is set but ENV is not 'development' — "
                        "development overrides must never run in a real deployment."
                    )
        if profile.kind is DeploymentKind.PRODUCTION:
            for name, is_set in self._composio_project_overrides().items():
                if is_set:
                    raise RuntimeError(
                        f"{name} is set but ENV=production — "
                        "it points integrations at a non-production Composio project."
                    )
            if self.DODO_PAYMENTS_BASE_URL and not self.DODO_PAYMENTS_BASE_URL.startswith(
                "https://"
            ):
                # A ValueError: a malformed value, reported as a field error.
                raise ValueError("DODO_PAYMENTS_BASE_URL must use https:// in production")
        if profile.requires_complete_config:
            missing = sorted(key for key in required_keys(profile) if getattr(self, key) is None)
            if missing:
                raise RuntimeError(
                    f"{', '.join(missing)} must be set for ENV={profile.kind} "
                    f"with AUTH_MODE={self.AUTH_MODE} — see app/config/capability_requirements.py."
                )
        return self

    def _composio_project_overrides(self) -> dict[str, bool]:
        """Each override of the catalog's production Composio ids and whether it is set."""
        return {
            "COMPOSIO_AUTH_CONFIG_OVERRIDES": bool(self.COMPOSIO_AUTH_CONFIG_OVERRIDES),
            "COMPOSIO_MCP_SERVER_OVERRIDES": bool(self.COMPOSIO_MCP_SERVER_OVERRIDES),
        }

    def _development_overrides(self) -> dict[str, bool]:
        """Each development-only override and whether it is switched on."""
        return {
            "DEV_AUTH_BYPASS_EMAIL": bool(self.DEV_AUTH_BYPASS_EMAIL),
            "DEV_UNLIMITED_RATE_LIMITS": self.DEV_UNLIMITED_RATE_LIMITS,
            "OPENROUTER_BASE_URL": bool(self.OPENROUTER_BASE_URL),
            "GAIA_SIM_MODE": self.GAIA_SIM_MODE,
            "CONNECTOR_SIM_CA_PATH": bool(self.CONNECTOR_SIM_CA_PATH),
            "CONNECTOR_SIM_ADDRESS": bool(self.CONNECTOR_SIM_ADDRESS),
            "APPLE_LOCAL_STORE_CERTIFICATE": bool(self.APPLE_LOCAL_STORE_CERTIFICATE),
            "APPLE_LOCAL_STORE_KEY": bool(self.APPLE_LOCAL_STORE_KEY),
        }

    model_config = SettingsConfigDict(
        env_file_encoding="utf-8",
        extra="allow",
        validate_default=False,
        arbitrary_types_allowed=True,
    )


_infisical_secrets_loaded = False


def _ensure_infisical_loaded() -> None:
    """Ensure Infisical secrets are loaded exactly once."""
    global _infisical_secrets_loaded
    if _infisical_secrets_loaded:
        return
    infisical_start = time.time()
    inject_infisical_secrets()
    log.info(
        f"{LogTag.STARTUP} Infisical secrets loaded",
        duration_seconds=round(time.time() - infisical_start, 3),
    )
    _infisical_secrets_loaded = True


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached settings instance, built once from the environment."""
    log.info(f"{LogTag.STARTUP} Starting settings initialization...")
    _ensure_infisical_loaded()
    try:
        settings_obj = Settings()
    except Exception as e:
        log.error(
            f"{LogTag.STARTUP} Error initializing settings",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise
    log.info(f"{LogTag.STARTUP} Settings initialized", deployment_kind=str(settings_obj.ENV))

    settings_validator.configure(settings_obj.SHOW_MISSING_KEY_WARNINGS, settings_obj.deployment)
    settings_validator.validate_settings(settings_obj)
    if settings_obj.SHOW_MISSING_KEY_WARNINGS:
        settings_validator.log_validation_results()
    return settings_obj


settings = get_settings()
