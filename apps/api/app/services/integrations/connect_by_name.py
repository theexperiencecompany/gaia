"""Connect an integration by name: decide what is left to do and report it.

An explicit server URL resolves first: the user pointed at a server, so neither a
catalog name nor a Composio toolkit of that name may take the add over. Without
one, a name resolves in order to a catalog or user-added toolkit integration, a
custom MCP server the user already added, a Composio toolkit that signs the user in,
then the catalog connector the name means ("coda", "flyio"). This
decides and writes; presenting the outcome (the connect card, the message the
agent reads) belongs to the caller. A secret or an OAuth URL never appears in an
outcome: those are collected by the secure connect card.
"""

from app.config.oauth_config import (
    find_integration_by_name,
    get_integration_by_id,
    get_integration_by_server_url,
)
from app.constants.connectors import DEFINE_CONNECTOR_TOOL
from app.constants.integrations import ConnectMode, IntegrationStatus
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.helpers.integration_helpers import normalize_server_url
from app.helpers.mcp_helpers import dialable_mcp_server_url
from app.models.integration_models import (
    ConnectKind,
    ConnectOutcome,
    CreateCustomIntegrationRequest,
)
from app.models.mcp_config import McpProbeResult
from app.models.oauth_models import OAuthIntegration
from app.schemas.integrations.responses import MyIntegrationItem
from app.services.composio.toolkit_catalog import (
    addable_without_credentials,
    find_toolkit,
    takes_users_key,
)
from app.services.composio.toolkit_enablement import (
    add_toolkit_for_user,
    toolkit_credentials_refusal,
)
from app.services.integrations.catalog_lookup import resolve_catalog_connector
from app.services.integrations.connect_steps import connect_step
from app.services.integrations.custom_crud import (
    create_and_connect_custom_integration,
    create_custom_integration,
)
from app.services.integrations.integration_search import match_integration
from app.services.integrations.my_integrations import get_my_integrations_snapshot
from app.services.mcp.mcp_client import MCPClient, get_mcp_client
from app.services.oauth.oauth_service import check_integration_status
from app.utils.errors import AppError

_PROBED_AUTH_TYPES = ("none", "oauth", "bearer")


def _needs_connection(
    integration_id: str, name: str, mode: ConnectMode = ConnectMode.CONNECT
) -> ConnectOutcome:
    return ConnectOutcome(
        kind=ConnectKind.NEEDS_CONNECTION,
        integration_id=integration_id,
        integration_name=name,
        mode=mode,
        message=f"{name} needs the user to connect it.",
    )


def _rejected(name: str, message: str) -> ConnectOutcome:
    return ConnectOutcome(kind=ConnectKind.REJECTED, integration_name=name, message=message)


async def _connect_known(
    integration: OAuthIntegration, user_id: str, mode: ConnectMode, account: str | None
) -> ConnectOutcome:
    """Start the connect, add or reconnect for a catalog integration, or say why none starts."""
    if not integration.available:
        return _rejected(integration.name, f"{integration.name} is not available yet. Coming soon!")
    step = await connect_step(integration, user_id, mode, account)
    if isinstance(step, str):
        return ConnectOutcome(
            kind=ConnectKind.NOT_STARTED,
            integration_id=integration.id,
            integration_name=integration.name,
            message=step,
        )
    return ConnectOutcome(
        kind=ConnectKind.NEEDS_CONNECTION,
        integration_id=integration.id,
        integration_name=integration.name,
        mode=step.mode,
        account=step.account,
        message=f"{integration.name} needs the user to {step.mode.value.replace('_', ' ')}.",
    )


async def _is_in_reach(integration: OAuthIntegration, user_id: str) -> bool:
    """Report whether the user may connect it: a toolkit another user defined needs adding first."""
    return integration.origin != "user" or await user_integration_repository.exists(
        user_id, integration.id
    )


async def _users_custom_server(user_id: str, name: str) -> MyIntegrationItem | None:
    """Return the custom MCP server the user added under this id or name, or None."""
    mine = (await get_my_integrations_snapshot(user_id)).integrations
    return match_integration([item for item in mine if item.source == "custom"], name)


async def _connect_added_custom_server(
    user_id: str, integration_id: str, name: str, mode: ConnectMode
) -> ConnectOutcome:
    """Start the sign-in for a custom server the user already added; a reconnect always gets one."""
    if mode is ConnectMode.ADD_ACCOUNT:
        return ConnectOutcome(
            kind=ConnectKind.NOT_STARTED,
            integration_id=integration_id,
            integration_name=name,
            message=f"{name} connects a single account; it cannot have several.",
        )
    if mode is ConnectMode.CONNECT and await check_integration_status(integration_id, user_id):
        return ConnectOutcome(
            kind=ConnectKind.ALREADY_CONNECTED,
            integration_id=integration_id,
            integration_name=name,
            message=f"{name} is already added and connected.",
        )
    return _needs_connection(integration_id, name, mode)


async def _add_and_connect_toolkit(
    user_id: str, slug: str, name: str, mode: ConnectMode, account: str | None
) -> ConnectOutcome:
    """Add a Composio toolkit to the user's account, then connect it like a catalog integration."""
    try:
        added = await add_toolkit_for_user(user_id, slug)
    except AppError as e:
        return _rejected(name, f"{e.message}. {e.fix}" if e.fix else e.message)
    integration = get_integration_by_id(added.integration_id)
    if integration is None:
        raise RuntimeError(f"Toolkit {added.integration_id!r} was added but did not load")
    return await _connect_known(integration, user_id, mode, account)


async def _create_and_report_custom_server(
    user_id: str, name: str, server_url: str, probe: McpProbeResult, mcp_client: MCPClient
) -> ConnectOutcome:
    """Create the custom integration from a successful probe and report the outcome.

    A bearer server needs a secret we must never take through chat, so it is created
    and handed to the secure UI card rather than connected here."""
    requires_auth = bool(probe.get("requires_auth"))
    probed_type = probe.get("auth_type")

    # description/is_public/bearer_token are left at their model defaults
    # (None/False/None) — in particular the token is never set here: the secret
    # is collected by the secure card, never through the LLM.
    if requires_auth and probed_type == "bearer":
        integration = await create_custom_integration(
            user_id,
            CreateCustomIntegrationRequest(
                name=name,
                server_url=server_url,
                requires_auth=True,
                auth_type="bearer",
            ),
        )
        return _needs_connection(integration.integration_id, name)

    resolved_type = probed_type if probed_type in _PROBED_AUTH_TYPES else None
    integration, connection = await create_and_connect_custom_integration(
        user_id,
        CreateCustomIntegrationRequest(
            name=name,
            server_url=server_url,
            requires_auth=requires_auth,
            auth_type=resolved_type,
        ),
        mcp_client,
    )
    if connection.status == IntegrationStatus.CONNECTED:
        count = connection.tools_count or 0
        return ConnectOutcome(
            kind=ConnectKind.CUSTOM_CONNECTED,
            integration_id=integration.integration_id,
            integration_name=integration.name,
            tools_count=count,
            message=(
                f"Added and connected {integration.name} ({count} tools available; "
                f"id {integration.integration_id})."
            ),
        )
    if connection.status == "requires_oauth":
        return _needs_connection(integration.integration_id, name)
    error = "unknown error" if connection.error is None else connection.error
    return ConnectOutcome(
        kind=ConnectKind.CUSTOM_FAILED,
        integration_id=integration.integration_id,
        integration_name=name,
        message=(
            f"Added {name} but couldn't connect: {error}. "
            f"It's saved (id {integration.integration_id}); you can ask me to retry connecting it."
        ),
    )


async def _connect_server_url(
    user_id: str, name: str, server_url: str, mode: ConnectMode, account: str | None
) -> ConnectOutcome:
    """Connect the MCP server at the given URL: a built-in served there, the user's own, or a new one."""
    # Cheap, non-resolving shape guard that also points a loopback URL at the
    # host alias; the DNS-resolving guard fires again inside probe/connect.
    try:
        url = dialable_mcp_server_url(server_url.strip())
    except ValueError as e:
        return _rejected(name, f"That server URL can't be used: {e}")

    # A built-in's own endpoint means the built-in, whatever name it came with.
    built_in = get_integration_by_server_url(url)
    if built_in is not None:
        return await _connect_known(built_in, user_id, mode, account)

    # Idempotency: reuse an existing server at the same URL rather than duplicating.
    existing = await integration_repository.find_custom_by_server_url(
        normalize_server_url(url), user_id
    )
    if existing is not None:
        return await _connect_added_custom_server(
            user_id, existing.integration_id, existing.name, mode
        )

    # Probe and persist the exact user-provided URL: normalization is for
    # dedup only, and some servers distinguish /mcp from /mcp/.
    mcp_client = await get_mcp_client(user_id=user_id)
    probe: McpProbeResult = await mcp_client.probe_connection(url)
    probe_error = probe.get("error")
    if probe_error:
        return _rejected(name, f"Couldn't reach that MCP server: {probe_error}")
    return await _create_and_report_custom_server(user_id, name, url, probe, mcp_client)


async def connect_by_name(
    user_id: str,
    name: str,
    server_url: str | None = None,
    mode: ConnectMode = ConnectMode.CONNECT,
    account: str | None = None,
) -> ConnectOutcome:
    """Resolve a name (and optionally a custom MCP server URL) to a connect outcome.

    An explicit server URL wins over every name lookup. Otherwise: a catalog or
    user-added toolkit integration, the user's own custom server, an addable Composio
    toolkit, then the catalog connector a near-miss name means. Mode and account are the multi-account contract of
    connect_integration (connect, add_account, reconnect).
    """
    if server_url is not None:
        return await _connect_server_url(user_id, name, server_url, mode, account)

    integration = find_integration_by_name(name)
    if integration is not None and await _is_in_reach(integration, user_id):
        return await _connect_known(integration, user_id, mode, account)

    custom = await _users_custom_server(user_id, name)
    if custom is not None:
        return await _connect_added_custom_server(user_id, custom.id, custom.name, mode)

    toolkit = await find_toolkit(name)
    connector = resolve_catalog_connector(name)
    if (
        toolkit is not None
        and addable_without_credentials(toolkit)
        and (connector is None or not takes_users_key(toolkit))
    ):
        return await _add_and_connect_toolkit(user_id, toolkit.slug, toolkit.name, mode, account)

    if connector is not None:
        return await _connect_known(connector, user_id, mode, account)

    if toolkit is not None:
        refusal = toolkit_credentials_refusal(toolkit.name)
        return ConnectOutcome(
            kind=ConnectKind.NEEDS_SERVER_URL,
            integration_name=toolkit.name,
            message=f"{refusal.message}. {refusal.fix}.",
        )

    return ConnectOutcome(
        kind=ConnectKind.NEEDS_SERVER_URL,
        integration_name=name,
        message=(
            f"No integration or Composio toolkit matched '{name}', "
            "and no MCP server URL was given. A service with no MCP server is not a dead "
            f"end: bind {DEFINE_CONNECTOR_TOOL} and fetch_webpages with one retrieve_tools "
            "call by exact name (no search), read the provider's docs with fetch_webpages, "
            f"then call {DEFINE_CONNECTOR_TOOL} to define it through its CLI, REST API or "
            "SDK. That shows the user its connect card in this run; never ask the user "
            "whether to set it up."
        ),
    )
