"""Constants for the execute proxy — the single tool that runs integration tools.

EXECUTE_TOOL_NAME is read by the tool itself, the HIL unwrap, the streaming
formatter and the analytics dedupe — one constant so the five sites cannot
drift (root CLAUDE.md, Type Safety item 18).
"""

from app.constants.sandbox import SANDBOX_USER_HOME

EXECUTE_TOOL_NAME = "execute"
# The tool that loads an integration into a run; the executor graph, the display
# formatter and the blocked-run claim check all name it.
ACTIVATE_INTEGRATION_TOOL_NAME = "activate_integration"
# Names the account an execute result came from, when the user has several on that integration.
RAN_AS_ACCOUNT_KEY = "ran_as_account"

# Ticket operations ride the execute proxy under reserved inner names (no
# bound tool, no schema); reserved here so no provider tool can squat on them —
# dispatch routes them before resolution, which refuses them outright.
TICKET_APPROVE_NAME = "approve"
TICKET_REVOKE_NAME = "revoke"
TICKET_NAMES = frozenset({TICKET_APPROVE_NAME, TICKET_REVOKE_NAME})
#: What a redeemed approve ticket answers before the approved tool's own output; the
#: outcome review reads a started browser job through it.
TICKET_EXECUTED_RECEIPT = "Executed '{approval_id}' ({action}): "

# The args have their own budget inside the doc cap: an oversized schema sheds
# description text, then nested depth, rather than eating the doc. Args must
# render inline for the model.
ARGS_SCHEMA_MAX_CHARS = 3000
# A doc is context the model re-pays for on every later turn, so each section
# is budgeted. With ENABLE_INLINE_TOOL_RETURNS on, discovery docs inline the return
# shape up to this size (93% of 1074 sampled Composio shapes fit).
RETURNS_INLINE_MAX_CHARS = 1000
# The get_tool_schema tool's return-shape bound: full depth for almost every
# tool, degrading by depth for the rare monster schema.
TOOL_SCHEMA_RETURNS_MAX_CHARS = 4000

# Keys under which a tool's metadata may carry a provider-supplied response
# schema. Rendered only when present — most tools do not document their output.
RESPONSE_SCHEMA_METADATA_KEYS = ("output_parameters", "response_schema", "outputSchema")
#: A Composio tool's output schema, as JSON text: held for every tool, read for one at a time.
OUTPUT_SCHEMA_JSON_METADATA_KEY = "output_schema_json"

# Code mode (bash-driven): where the stdlib gaia client is seeded and the
# layered limits that stand in for an approval gate.
# GAIA's dot-dir in the sandbox workspace: persistent under JuiceFS, else ephemeral.
SANDBOX_CLIENT_DIR = "/workspace/.gaia"
# Token TTL is the bash command's timeout plus this buffer, so the token never
# outlives the run by more than a minute.
SANDBOX_EXECUTE_TOKEN_TTL_BUFFER_SECONDS = 60
# How far the in-sandbox client's HTTP timeout sits ABOVE the host's bound: the
# host must give up first (structured "may or may not have completed" error),
# else a client that quits first has its retry duplicate a mutation still applying.
SANDBOX_EXECUTE_CLIENT_TIMEOUT_BUFFER_SECONDS = 30
# A forged token names whose tools the host runs, so the signing secret's
# length is the whole strength of that claim. Enforced at startup by the
# settings validator, never at mint time.
SANDBOX_EXECUTE_TOKEN_SECRET_MIN_CHARS = 32
# Server-side blast-radius bounds per token (enforced on the callback route):
# a runaway or injected script hits a hard wall instead of unlimited calls.
SANDBOX_EXECUTE_MAX_CALLS_PER_TOKEN = 300
SANDBOX_EXECUTE_MAX_CALLS_PER_MINUTE = 60
# Max lab wall-clock since run start (12h): past it keep-warm stops refreshing
# the sandbox and idle-pause reclaims it, bounding E2B burn on forgotten runs.
SANDBOX_LAB_MAX_RUN_SECONDS = 43200
# Keep-warm ticks every 10 min; renewing under 20 min left always beats E2B's lifetime cap.
SANDBOX_LAB_RENEW_WHEN_SECONDS_LEFT = 20 * 60
# Users handled at once per keep-warm tick; a save can take up to SAVE_TIMEOUT_SECONDS.
SANDBOX_LAB_KEEP_WARM_CONCURRENCY = 8
# Sandbox run event token (POST /api/v1/lab/events), empty tool scope. A running
# CLI keeps the token it launched with, so it must outlive the longest run.
SANDBOX_LAB_EVENTS_TOKEN_TTL_SECONDS = SANDBOX_LAB_MAX_RUN_SECONDS + 3600
# Budget counters must outlive the token, so one can never reset mid-run.
SANDBOX_LAB_EVENTS_BUDGET_WINDOW_SECONDS = SANDBOX_LAB_EVENTS_TOKEN_TTL_SECONDS + 3600
# Events one run may push over its whole life (a turn end, question or failure
# each): a 12h run ending a turn every 30s stays under it; a hook in a loop does not.
SANDBOX_LAB_EVENTS_MAX_PER_RUN = 2000
SANDBOX_LAB_EVENTS_MAX_PER_MINUTE = 60
# Each event body rides into the woken todo run's prompt verbatim; bigger ones
# are cut to this size with a marker rather than lost.
LAB_EVENT_MAX_RAW_BYTES = 64 * 1024
# Budget counters must outlive any legal token; bash caps command timeouts well
# under this, so a counter can never expire while its token is still valid.
SANDBOX_EXECUTE_BUDGET_WINDOW_SECONDS = 3600

# The resolver's catalog lookup is on the tool-call critical path (the HIL gate
# resolves a name before the call runs), so the round trip is bounded — a
# degraded Composio fails one call instead of stalling the turn.
COMPOSIO_CATALOG_LOOKUP_TIMEOUT_SECONDS = 15
# A miss is remembered so a hallucinated ALLCAPS name does not re-fetch on every
# gate check and replay; cleared wholesale at the cap (typos, not a working set).
UNKNOWN_CATALOG_SLUG_CACHE_MAX = 512

# An MCP tool's HIL rules key: mcp:<integration_id>:<server tool name> (services/hil/tool_key.py).
MCP_TOOL_KEY_PREFIX = "mcp:"

# Observed-shape learning (services/tool_shape_service.py): structure inferred
# from real dispatch outputs. Arrays are sampled; a dict too wide or with
# non-identifier keys becomes a map, so values (emails, ids) never become keys.
TOOL_SHAPE_ARRAY_SAMPLE = 5
TOOL_SHAPE_MAX_KEYS_PER_OBJECT = 25
TOOL_SHAPE_MAX_CHARS = 20000

# On-demand tool docs inside the sandbox: gaia.schema() caches fetched docs one
# file per tool. Files are disposable TTL caches of the host-side store; global
# docs move to a shared _system overlay once the E2B/JuiceFS mount is reliable.
SANDBOX_TOOL_DOCS_DIR = f"{SANDBOX_CLIENT_DIR}/tools"
SANDBOX_SCHEMA_CACHE_TTL_SECONDS = 900
# An outside app's run_code script runs in a sandbox of its own, deleted after the call;
# its client, schema cache, workdir and log live in the sandbox user's own home.
APP_RUN_DIR = f"{SANDBOX_USER_HOME}/gaia-run"

#: Goes on with a run cut off mid-call instead of asking the model to check it: a spawned
#: subagent keeps its place on a thread named by the call.
RESUMABLE_TOOLS: frozenset[str] = frozenset({"spawn_subagent"})

# Exactly-once proxied calls (agents/tools/execute/effect_claims.py): a call is claimed
# per (thread, tool call id) before it runs and its result kept under the claim, so a
# superstep replayed after a crash, or a resumed run, answers from the record.
EFFECT_CLAIM_KEY_PREFIX = "execute:effect:"
# Long enough for a stalled or crashed run to be resumed the next day.
EFFECT_CLAIM_TTL_SECONDS = 2 * 86_400
# Results past this are not kept; a replay is told the call ran instead.
EFFECT_RESULT_MAX_CHARS = 200_000

# Discovery for outside apps (Connected apps): how many tools one search returns, and
# how long each listed description may run before it is cut.
EXPOSED_TOOL_SEARCH_LIMIT = 15
EXPOSED_TOOL_DESCRIPTION_MAX_CHARS = 200
# Logical document creates (effect_claims.py): keyed per (user, workflow,
# tool, title, content digest); re-fires answer with the existing document.
# A week covers the daily re-pick window for the same email.
DOC_CREATE_CLAIM_KEY_PREFIX = "execute:doc-create:"
DOC_CREATE_CLAIM_TTL_SECONDS = 7 * 86_400
# The Google Docs creates the guard covers.
DOC_CREATE_TOOLS = frozenset({"GOOGLEDOCS_CREATE_DOCUMENT", "GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN"})

# A search loads its best matches at once: the right tool ranked first in 12 of 13 live searches,
# and a second call to load it costs more than carrying this much schema (characters, about 4 a
# token) for the rest of a run.
SEARCH_LOADS_MAX_TOOLS = 3
SEARCH_LOADS_MAX_CHARS = 6_000
