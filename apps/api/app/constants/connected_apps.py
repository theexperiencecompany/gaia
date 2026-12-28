"""Constants for connected apps: outside AI apps a user lets act on their GAIA over MCP."""

from datetime import timedelta
from typing import Final

from app.constants.comms import ANSWERED_TOOL_NAME, REACT_TOOL_NAME, STAY_SILENT_TOOL_NAME
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.general import ASK_USER_TOOL_NAME

CONNECTED_APP_GRANT_IDLE_EXPIRY: Final[timedelta] = timedelta(days=90)

# Redis records of the authorization flow; each key ends in the request id or a sha256 digest.
CONNECTED_APP_PENDING_PREFIX: Final[str] = "connectedapp:pending:"
CONNECTED_APP_CODE_PREFIX: Final[str] = "connectedapp:code:"
CONNECTED_APP_ACCESS_PREFIX: Final[str] = "connectedapp:access:"

CONNECTED_APP_PENDING_TTL: Final[timedelta] = timedelta(minutes=10)
CONNECTED_APP_CODE_TTL: Final[timedelta] = timedelta(minutes=5)
CONNECTED_APP_ACCESS_TOKEN_TTL: Final[timedelta] = timedelta(hours=1)
# Request ids, authorization codes and access tokens: 256 bits each.
CONNECTED_APP_SECRET_BYTES: Final[int] = 32
#: The tiered-limit feature an app's run_code charges, apart from the user's own agent's bash.
CONNECTED_APP_RUN_CODE_FEATURE_KEY: Final[str] = "connected_app_run_code"

# Client ID Metadata Documents (an https client_id whose document describes the app).
CIMD_DOCUMENT_TTL: Final[timedelta] = timedelta(hours=24)
#: Limits a fetched document and the metadata an app registers itself with alike.
CIMD_DOCUMENT_MAX_BYTES: Final[int] = 5 * 1024
CIMD_FETCH_TIMEOUT_SECONDS: Final[float] = 5.0
#: The token endpoint auth method of a public client: it proves itself with PKCE, never a secret.
PUBLIC_CLIENT_AUTH_METHOD: Final = "none"
#: The token endpoint auth methods of a registered app holding a secret (RFC 7591 section 2).
CLIENT_SECRET_BASIC_AUTH_METHOD: Final = "client_secret_basic"
CLIENT_SECRET_POST_AUTH_METHOD: Final = "client_secret_post"
#: Redirect schemes a browser runs or reads itself instead of handing to an app; never a redirect target.
REFUSED_REDIRECT_SCHEMES: Final[frozenset[str]] = frozenset(
    {"javascript", "data", "vbscript", "file", "blob", "about"}
)
# A client with no active grant is forgotten this long after its last registration or fetch.
UNUSED_CLIENT_RETENTION: Final[timedelta] = timedelta(days=30)

# The MCP resource the tool track mounts; the authorization server names it in its metadata.
MCP_RESOURCE_PATH: Final[str] = "/mcp"
CONSENT_PAGE_PATH: Final[str] = "/connected-apps/consent"
CONSENT_REQUEST_PARAM: Final[str] = "request"
AUTHORIZATION_SERVER_METADATA_PATH: Final[str] = "/.well-known/oauth-authorization-server"
# The library owns these paths; authorization_server_routes asserts at mount that they still match.
AUTHORIZATION_SERVER_PATHS: Final[frozenset[str]] = frozenset(
    {
        AUTHORIZATION_SERVER_METADATA_PATH,
        f"/.well-known/oauth-protected-resource{MCP_RESOURCE_PATH}",
        "/authorize",
        "/token",
        "/register",
        "/revoke",
    }
)
# AuthenticatedUser.auth_provider for a request a connected app makes on /mcp.
CONNECTED_APP_AUTH_PROVIDER: Final[str] = "connected_app"
# The consent page's entry naming the user's connected integrations, whose tools an app reaches too.
CONNECTED_INTEGRATIONS_CONSENT_PREFIX: Final[str] = "Your connected apps: "

# How long ask_gaia waits for GAIA's reply before it answers pending. GAIA's own overhead on a
# scripted turn is about 0.2 s (tests/e2e/test_mcp_ask_gaia_e2e.py); work parked on an approval
# runs the whole wait. No outside client's tool-call timeout was measured.
ASK_GAIA_WAIT_SECONDS: Final[float] = 25.0
# How long ask_gaia_status waits for a pending reply to settle before it answers pending again.
ASK_GAIA_STATUS_WAIT_SECONDS: Final[float] = 5.0
# The name an ask is claimed under in the app's idempotency keys, beside execute's tool names.
ASK_GAIA_TOOL_NAME: Final[str] = "ask_gaia"

# What the graphs bind outside the tool registry to run a turn (replying, delegating, the task
# list). Every app's ask runs these, so a new member must reach no user data of its own.
ASK_TURN_GRAPH_PLUMBING: Final[frozenset[str]] = frozenset(
    {
        ACTIVATE_INTEGRATION_TOOL_NAME,
        ANSWERED_TOOL_NAME,
        ASK_USER_TOOL_NAME,
        "call_executor",
        "cancel_executor",
        "cancel_subagent",
        "list_running_subagents",
        "message_subagent",
        "plan_tasks",
        REACT_TOOL_NAME,
        "retrieve_tools",
        "search_public_workflows",
        "spawn_subagent",
        STAY_SILENT_TOOL_NAME,
        "update_tasks",
    }
)

CONNECTED_APP_REFRESH_RETRY_PREFIX: Final[str] = "connectedapp:refreshretry:"


def is_mcp_path(path: str) -> bool:
    """Whether path is the MCP resource; /api/v1/mcp is a different surface and never matches."""
    return path == MCP_RESOURCE_PATH or path.startswith(f"{MCP_RESOURCE_PATH}/")
