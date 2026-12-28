"""
Cache Constants.

Centralized cache-related constants including TTL values and key prefixes.
Import these instead of defining local constants in services.
"""

from datetime import timedelta

# TTL values (in seconds)
ONE_YEAR_TTL = 31_536_000
SIX_MONTH_TTL = 15_552_000
ONE_DAY_TTL = 86_400
TWELVE_HOUR_TTL = 43_200
SIX_HOUR_TTL = 21_600
ONE_HOUR_TTL = 3_600
THIRTY_MINUTES_TTL = 1_800
TEN_MINUTES_TTL = 600
FIVE_MINUTES_TTL = 300


# TTL Aliases
DEFAULT_CACHE_TTL = ONE_HOUR_TTL
# Subscription plan tier, cached for hot paths (rate limiting, per-request model
# routing). Eventually consistent: a plan change takes effect within the TTL.
SUBSCRIPTION_PLAN_CACHE_PREFIX = "subscription:"
SUBSCRIPTION_PLAN_CACHE_TTL = FIVE_MINUTES_TTL
# The day of month a subscription bills on: anchors the Pro allowance month. Same TTL.
SUBSCRIPTION_BILLING_DAY_CACHE_PREFIX = "subscription_billing_day:"
# The plan catalogue itself, keyed by whether inactive plans are included. Seeded
# by scripts/payment_setup.py, which drops every key after writing.
ACTIVE_PLANS_CACHE_KEY = "plans:active"
ALL_PLANS_CACHE_KEY = "plans:all"
PLANS_CACHE_KEYS = (ACTIVE_PLANS_CACHE_KEY, ALL_PLANS_CACHE_KEY)
# The result page retries payment verification 8 times over ~50s
# (verifyPaymentWithRetry.ts); this TTL covers that window so each retry
# doesn't re-ask Dodo about every session. Minting a new session drops the key.
CHECKOUT_SCAN_MISS_CACHE_PREFIX = "checkout_scan_miss:"
CHECKOUT_SCAN_MISS_TTL = 60
OAUTH_STATE_TTL = TEN_MINUTES_TTL
OAUTH_DISCOVERY_TTL = ONE_DAY_TTL
MCP_TOOLS_CACHE_TTL = ONE_DAY_TTL
USER_SKILLS_CACHE_TTL = TWELVE_HOUR_TTL
USER_INSTRUCTIONS_CACHE_TTL = ONE_DAY_TTL
COMMUNITY_CACHE_TTL = FIVE_MINUTES_TTL
PUBLISH_REVIEW_TTL = SIX_MONTH_TTL
# One marketplace review, by the hash of the words it read.
PUBLISH_REVIEW_KEY = "publish_review:{digest}"
FAVICON_CACHE_TTL = SIX_MONTH_TTL
RUN_STOP_TTL = FIVE_MINUTES_TTL
STATE_TOKEN_TTL = TEN_MINUTES_TTL
MOBILE_REDIRECT_TTL = FIVE_MINUTES_TTL
LOGIN_STATE_TTL = TEN_MINUTES_TTL

# Long TTLs with event-driven invalidation — short TTLs are a symptom of
# missing invalidation, not a safety net.
WEB_SEARCH_CACHE_TTL = TEN_MINUTES_TTL
WEBPAGE_FETCH_CACHE_TTL = THIRTY_MINUTES_TTL

SUBAGENT_GRAPH_CLEANUP_INTERVAL_SECONDS = 60

# Repository layer aliases: entity rows are hot/long-lived; query caches are
# shorter (fan out per argument set). The generation counter, not the TTL,
# actually invalidates them — these bounds only cap worst-case staleness.
REPO_ENTITY_TTL = ONE_DAY_TTL
REPO_QUERY_TTL = ONE_HOUR_TTL
# Scope segment for non-user-scoped (global) repositories.
REPO_GLOBAL_SCOPE = "global"
# Debounce window for mark_user_seen — one last_active_at write per user per
# minute, so per-request recording never storms Postgres.
LAST_ACTIVE_DEBOUNCE_SECONDS = 60

# Per-repository cache-key prefixes (one namespace per domain).
NOTE_CACHE_PREFIX = "note"
TODO_CACHE_PREFIX = "todo"
USER_INTEGRATION_CACHE_PREFIX = "user_integration"
INTEGRATION_CACHE_PREFIX = "integration"
PROJECT_CACHE_PREFIX = "project"
USER_CACHE_PREFIX = "user"
BOT_USER_CACHE_PREFIX = "bot_user"
# A user's paired devices and the servers they expose. Generation scoped (see
# CachePolicy): every structural device/server write orphans the old query key.
# Mutable status (online, sync state, last-seen) is deliberately not part of it.
DEVICE_MANIFEST_CACHE_PREFIX = "device_manifest"
# Redis gate key that debounces mark_user_seen.
LAST_ACTIVE_GATE_PREFIX = "last_active_gate"
# Redis hash per user: surface -> epoch seconds of the user's last inbound message there.
USER_PRESENCE_PREFIX = "user_presence"

# Cache key prefixes
OAUTH_STATE_PREFIX = "mcp_oauth_state"
OAUTH_EXCLUDED_SCOPES_PREFIX = "mcp_oauth_excluded_scopes"
# v3: entries cached before the resource, issuer and HTTPS checks existed must miss.
OAUTH_DISCOVERY_PREFIX = "mcp_oauth_discovery_v3"
OAUTH_STATUS_KEY = "OAUTH_STATUS"

# Composio's toolkit catalog, shared by every admin; refreshed from Composio after the TTL.
COMPOSIO_TOOLKIT_CATALOG_KEY = "composio:toolkit_catalog"
COMPOSIO_TOOLKIT_CATALOG_TTL = SIX_HOUR_TTL
MY_INTEGRATIONS_SNAPSHOT_KEY = "tools:user:{user_id}:my_snapshot"
# Every user's integration-derived caches; a change to the integration catalog stales them all.
ALL_USERS_TOOLS_CACHE_PATTERN = "tools:user:*"

# Every cache derived from a user's integration set; ALL must be busted
# together on any change or the views diverge (a stale OAUTH_STATUS once hid a
# freshly-connected MCP). `{user_id}` is substituted by CacheInvalidator at call time.
USER_INTEGRATION_CACHE_PATTERNS = [
    "tools:user:{user_id}:*",
    "tool_namespaces:{user_id}",
    f"{OAUTH_STATUS_KEY}:{{user_id}}",
]
MCP_TOOLS_CACHE_KEY = "mcp:tools:all"
USER_SKILLS_CACHE_KEY = "skills:user:{user_id}:agent:{agent_name}"
USER_INSTRUCTIONS_CACHE_KEY = "user_instructions:{user_id}"
# A user's uploaded-file listings; busted on every file upload/update/delete.
FILES_CACHE_PATTERN = "files:{user_id}:*"
# A run's stop mark, keyed by the run's stream id: run_stop.py.
RUN_STOP_PREFIX = "run:stop:"
STATE_KEY_PREFIX = "oauth_state"
# Single-use login-free integration-connect codes: code -> {user_id, integration_id}.
CONNECT_LINK_PREFIX = "connect_link"
CONNECT_LINK_CONFIRM_PREFIX = "connect_link_confirm"
EMAIL_CODE_SENDS_PREFIX = "email_code_sends"
EMAIL_CODE_ATTEMPTS_PREFIX = "email_code_attempts"
CONNECT_HANDBACK_PREFIX = "connect_handback"
PLATFORM_LINK_TOKEN_PREFIX = "platform_link_token"  # nosec B105
PLATFORM_LINK_TOKEN_TTL = TEN_MINUTES_TTL
# Opposite direction to the token above: the WEB mints this at the
# platform-pick step, the BOT redeems it on first contact. code -> {user_id, first_message}.
PLATFORM_LINK_CODE_PREFIX = "platform_link_code"  # nosec B105
PLATFORM_LINK_CODE_TTL = THIRTY_MINUTES_TTL
# Held for one redemption, not for the code's life: it makes a redemption
# single-use while the record survives a refusal. The TTL is the recovery bound —
# a redeemer that died mid-link frees the code again once it lapses.
PLATFORM_LINK_CODE_CLAIM_TTL = FIVE_MINUTES_TTL
# The claim key's two values. Spending a code overwrites the held marker for the
# record's whole life, so a record whose delete failed stays unredeemable, and a
# later tap is told the code is dead rather than answered as an in-flight twin.
PLATFORM_LINK_CODE_CLAIM_HELD = "1"
PLATFORM_LINK_CODE_CLAIM_SPENT = "spent"
# A lost claim whose marker is gone by the time it is read (a twin released, or
# its claim lapsed) is retried this many times before it is answered as in flight.
PLATFORM_LINK_CODE_CLAIM_ATTEMPTS = 3
# The code a platform account presented, waiting for its yes: platform_link_offer:<platform>:<id>.
PLATFORM_LINK_OFFER_PREFIX = "platform_link_offer"
PLATFORM_LINK_OFFER_TTL = TEN_MINUTES_TTL
# Desktop tool bridge — request ownership keys + per-request result channels.
# A request key expiring means the desktop never answered; the result endpoint
# rejects late POSTs whose key is gone.
DESKTOP_REQUEST_PREFIX = "desktop:request:"
DESKTOP_RESULT_CHANNEL_PREFIX = "desktop:result:"
# Latest desktop (Electron) release resolved from GitHub for the download page.
# Infrequent releases, so 30 min keeps the page fresh without hammering GitHub.
DESKTOP_RELEASE_CACHE_KEY = "desktop:release:latest"
DESKTOP_RELEASE_CACHE_TTL = THIRTY_MINUTES_TTL
# The last release GitHub returned, served while GitHub fails (a rate limit) once the fresh copy expires.
DESKTOP_RELEASE_STALE_KEY = "desktop:release:stale"
# The ownership key's TTL is derived per-call from the awaiting tool's timeout
# plus this grace, so it always outlives the wait. The tool deletes the key as
# soon as it resolves, so this only bounds the orphaned-on-crash case.
DESKTOP_REQUEST_TTL_GRACE_SECONDS = 15
# One workflow's "out of runs / budget" notice, keyed by user+workflow. The
# daily wall it reports is worth exactly one message, not one per fire (a production thread ran to six).
WORKFLOW_LIMIT_NOTICE_PREFIX = "workflow:limit-notice:"
WORKFLOW_LIMIT_NOTICE_TTL = ONE_DAY_TTL

# Every tool call one run made, in order, keyed by the run's stream id. Outlives
# the longest run (a parked approval) so the trace and a playbook write read it whole.
RUN_RECORD_PREFIX = "run_record:"
RUN_RECORD_TTL = ONE_DAY_TTL * 2
# The integrations a run already showed a connect card for; calls to them are refused.
RUN_BLOCKED_INTEGRATIONS_PREFIX = "run_blocked_integrations:"

EXECUTOR_BUSY_PREFIX = "executor:busy:"
#: How to continue a run whose process died (see run_recovery), kept as long as its calls' claims.
EXECUTOR_RECOVERY_PREFIX = "executor:recovery:"
EXECUTOR_RECOVERY_TTL = 2 * ONE_DAY_TTL
#: Past this many dead processes the run itself is taken to be what kills them, and its work ends.
MAX_EXECUTOR_RECOVERIES = 2
# A workflow fire's admission to its conversation: taken before the fire spends quota, given back
# when it ends. Short on purpose: the conversation log keeps the fire's run apart from other work.
WORKFLOW_FIRE_ADMISSION_PREFIX = "workflow:fire_admission:"
WORKFLOW_FIRE_ADMISSION_TTL = 120
EXECUTOR_BUSY_TTL = THIRTY_MINUTES_TTL
# Keyed by holder: whatever holds the busy lock renews this while its process lives (a parked
# run for as long as its park); a lock without it is a dead holder, reclaimable by anyone.
EXECUTOR_ALIVE_PREFIX = "executor:alive:"
EXECUTOR_ALIVE_TTL = 60
EXECUTOR_ALIVE_BEAT_SECONDS = 20
EXECUTOR_ALIVE_TASK_NAME = "executor_alive_beat"
# What a live holder has done so far (see executor_progress). Keyed by holder like the
# alive key and renewed by the same beat, so it lives exactly as long as its run.
EXECUTOR_PROGRESS_PREFIX = "executor:progress:"
# A holder that has not proven it lives for this long could lapse before its next
# renewal lands, so it stops rather than run beside whoever reclaims its lock.
EXECUTOR_ALIVE_GIVE_UP_SECONDS = EXECUTOR_ALIVE_TTL - EXECUTOR_ALIVE_BEAT_SECONDS
# A lock this young may be a run between taking it and its first beat: never reclaimed.
EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS = 30
# Pending messages for a conversation's executor (see executor_channel). Not a
# queue of runs: an entry is text some executor run will read into its history.
EXECUTOR_INBOX_PREFIX = "executor:inbox:"
# Per-subagent mailbox (see subagent_channel). Keyed by the subagent's own
# thread_id, written ONLY by the executor's message_subagent tool, drained by
# that subagent's own pre-model hook — never a broadcast, never read by peers.
SUBAGENT_INBOX_PREFIX = "subagent:inbox:"
SUBAGENT_INBOX_TTL = ONE_HOUR_TTL
# Integrations one conversation activated in-context (see active_integrations);
# retrieve_tools discovery searches these namespaces too. Stamped only after a
# successful activation, so membership implies entitlement; a lost key degrades.
ACTIVATION_ACTIVE_PREFIX = "activation:active:"
ACTIVATION_ACTIVE_TTL = ONE_DAY_TTL
# Targeted cancel flag for one running subagent, keyed by its thread_id, checked
# in the subagent stream loop so a cancel stops that subagent alone.
SUBAGENT_CANCEL_PREFIX = "subagent:cancel:"
SUBAGENT_CANCEL_TTL = ONE_HOUR_TTL
# Registry of a conversation's currently-running subagents (Redis hash keyed by
# conversation_id, field = subagent_id) so the executor can enumerate and
# address live subagents by a stable id.
RUNNING_SUBAGENTS_PREFIX = "subagents:running:"
RUNNING_SUBAGENTS_TTL = ONE_HOUR_TTL
# One live run per subagent checkpoint thread (SET NX, value = subagent_id): two
# runs on one LangGraph thread corrupt its checkpoint. Held for the run's lifetime.
RUNNING_SUBAGENT_THREAD_PREFIX = "subagents:thread:"
#: Shorter than the worker's job timeout on purpose: waiting as long as the job
#: means the job gets cut first mid-bookkeeping. Seen live: a stopped-mid-run
#: executor left a record stuck 'running'.
BACKGROUND_EXECUTOR_WAIT_TIMEOUT = 25 * 60
#: An executor run's time slot: past it the run pauses at its next step and a fresh job
#: continues its thread. Inside the wait above, so the job that waits sees it pause.
EXECUTOR_TIME_SLOT_SECONDS = BACKGROUND_EXECUTOR_WAIT_TIMEOUT - 5 * 60
#: How long a continuation that found its conversation busy waits before each retry.
EXECUTOR_CONTINUE_BACKOFF: tuple[timedelta, ...] = (
    timedelta(0),
    timedelta(minutes=1),
    timedelta(minutes=3),
    timedelta(minutes=10),
)
#: The paused todo's job lets go of the todo's lock right after queueing its continuation, which
#: another server may pick up at once: found held, it would wait a whole minute.
TODO_CONTINUATION_DELAY = timedelta(seconds=2)
#: A cancelled todo job's stop request, then its run's finalize.
TODO_RUN_STOP_REQUEST_SECONDS = 2
TODO_RUN_STOP_FINALIZE_SECONDS = 5
# ElevenLabs voice lists (account + shared library) cached for the voice picker.
ELEVENLABS_VOICES_CACHE_KEY = "voice:elevenlabs_voices:v2"
ELEVENLABS_SHARED_VOICES_CACHE_KEY = "voice:elevenlabs_shared_voices"

# One-shot gate (SET NX) for the heads-up at PRO_MONTHLY_BUDGET_HEADS_UP_FRACTION of
# the month, so a pro user is told once per month, not once per request.
COST_BUDGET_NEAR_NOTIFIED_KEY = "cost_budget_near_notified:{user_id}:{window}"

#: Prefix of the tiered rate limiter's per-user counters: ``{prefix}:{user_id}:{feature}:{period}:{window}``.
#: Named so a dev tool can clear one user's counters without knowing the rest of the key.
RATE_LIMIT_KEY_PREFIX = "rate_limit"

# What a button on a bot card does, stored under the opaque id the button
# carries (app.services.bot.card_actions). A card is acted on within days, not
# months; past this the button answers that it expired.
BOT_CARD_ACTION_PREFIX = "bot:card-action:"
BOT_CARD_ACTION_TTL = 7 * ONE_DAY_TTL
# The card those buttons sit on, as it stands after each tap, so the bot redraws
# it; kept as long as its buttons.
BOT_CARD_PREFIX = "bot:card:"
