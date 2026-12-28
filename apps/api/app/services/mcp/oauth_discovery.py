"""
OAuth Discovery for MCP integrations.

Handles OAuth 2.1 discovery flow per MCP specification:
- RFC 9728 Protected Resource Metadata discovery
- RFC 8414 Authorization Server Metadata discovery
"""

from mcp.shared.auth import OAuthMetadata
from mcp.shared.auth_utils import check_resource_allowed
from pydantic import AnyHttpUrl

from app.config.settings import settings
from app.constants.device_bridge import DEVICE_TRANSPORT
from app.constants.log_tags import LogTag
from app.models.mcp_config import (
    McpAuthChallenge,
    MCPConfig,
    McpProbeResult,
    OAuthDiscovery,
)
from app.services.mcp.mcp_token_store import MCPTokenStore
from app.utils.mcp_oauth_utils import (
    OAuthDiscoveryError,
    OAuthSecurityError,
    extract_auth_challenge,
    fetch_auth_server_metadata,
    fetch_protected_resource_metadata,
    find_protected_resource_metadata,
    is_composio_mcp_url,
    select_authorization_server,
    validate_https_url,
    validate_oauth_endpoints,
)
from app.utils.url_safety import assert_endpoint_url_allowed, http_origin
from shared.py.wide_events import log


async def _metadata_from_its_issuer(
    integration_id: str, issuer_url: str, issuer_name: str
) -> OAuthMetadata:
    """Fetch the metadata a URL serves, refusing it when it names another origin as its issuer."""
    as_metadata = await fetch_auth_server_metadata(issuer_url)
    if http_origin(str(as_metadata.issuer)) != http_origin(issuer_url):
        raise OAuthDiscoveryError(
            f"OAuth discovery failed for {integration_id}. "
            f"Authorization server metadata issuer does not match the {issuer_name} URL."
        )
    validate_oauth_endpoints(as_metadata)
    return as_metadata


async def discover_oauth_config(
    token_store: MCPTokenStore,
    integration_id: str,
    mcp_config: MCPConfig,
    challenge_data: McpAuthChallenge | None = None,
) -> OAuthDiscovery:
    """Full MCP OAuth discovery flow per specification."""
    cached = await token_store.get_oauth_discovery(integration_id)
    if cached:
        return cached

    if mcp_config.oauth_metadata:
        as_metadata = OAuthMetadata.model_validate(mcp_config.oauth_metadata)
        validate_oauth_endpoints(as_metadata)
        return OAuthDiscovery(
            as_metadata=as_metadata,
            resource=mcp_config.server_url.rstrip("/"),
        )

    server_url = mcp_config.server_url.rstrip("/")

    try:
        validate_https_url(server_url)
    except OAuthSecurityError as e:
        log.warning(
            f"{LogTag.MCP} Server URL security warning for",
            integration_id=integration_id,
            error=str(e),
            error_type=type(e).__name__,
        )

    challenge: McpAuthChallenge = challenge_data or await extract_auth_challenge(server_url)
    initial_scope = challenge.get("scope")

    # Try RFC 9728 Protected Resource Metadata
    prm = None
    prm_error = None

    try:
        prm_url = challenge.get("resource_metadata")
        if not prm_url:
            prm_url = await find_protected_resource_metadata(server_url)

        if prm_url:
            validate_https_url(prm_url)
            prm = await fetch_protected_resource_metadata(prm_url)

    except Exception as e:
        prm_error = str(e)

    if prm and prm.authorization_servers:
        # A hostile server could otherwise name another server's resource and be
        # handed the token issued for it. Both sides are spelled by AnyHttpUrl, which
        # drops a default port.
        if not check_resource_allowed(str(AnyHttpUrl(server_url)), str(prm.resource)):
            raise OAuthDiscoveryError(
                f"OAuth discovery failed for {integration_id}. "
                "Protected Resource Metadata resource does not match the MCP server URL."
            )

        auth_server_url = select_authorization_server(
            [str(s) for s in prm.authorization_servers],
        )
        validate_https_url(auth_server_url)

        as_metadata = await _metadata_from_its_issuer(
            integration_id, auth_server_url, "authorization server"
        )

        discovery = OAuthDiscovery(
            as_metadata=as_metadata,
            resource=str(prm.resource),
            initial_scope=initial_scope,
            prm=prm,
        )

        await token_store.store_oauth_discovery(integration_id, discovery)
        return discovery

    # Fallback: Direct OAuth Discovery (RFC 8414)
    try:
        as_metadata = await _metadata_from_its_issuer(integration_id, server_url, "MCP server")

        discovery = OAuthDiscovery(
            as_metadata=as_metadata,
            resource=server_url,
            initial_scope=initial_scope,
        )

        await token_store.store_oauth_discovery(integration_id, discovery)
        return discovery

    except (OAuthDiscoveryError, OAuthSecurityError):
        raise
    except Exception as direct_error:
        raise OAuthDiscoveryError(
            f"OAuth discovery failed for {integration_id}. "
            f"RFC 9728 PRM: {prm_error or 'no authorization_servers'}. "
            f"Direct OAuth (RFC 8414): {direct_error}"
        ) from direct_error


async def probe_mcp_connection(server_url: str) -> McpProbeResult:
    """Probe an MCP server to determine auth requirements."""
    # Device-tunnel servers are reached over the WebSocket, not HTTP: there is no
    # URL to auth-probe, and the SSRF guard below rightly rejects the device://
    # scheme. They are always unauthenticated from the cloud's side.
    if server_url.startswith(f"{DEVICE_TRANSPORT}://"):
        return {"requires_auth": False, "auth_type": "none"}
    try:
        # SSRF re-check before the outbound probe (DNS-rebinding defense). A raised
        # ValueError is caught below and surfaced through the existing error dict.
        await assert_endpoint_url_allowed(
            server_url, allow_private=settings.deployment.private_network_endpoints
        )

        challenge: McpAuthChallenge = await extract_auth_challenge(server_url)

        # Empty dict => the probe got a non-401 response: no auth required.
        if not challenge:
            return {"requires_auth": False, "auth_type": "none"}

        # Composio's hosted gateways always 401 a probe (no platform x-api-key is
        # sent during probing) but need no *user* auth — the key is injected at
        # connect time. Treat them as no-auth so we don't prompt the user.
        if is_composio_mcp_url(server_url):
            return {"requires_auth": False, "auth_type": "none"}

        # A 401 was returned. It's OAuth when the server gives a parseable
        # challenge (WWW-Authenticate header, resource_metadata, or scope);
        # otherwise it's a bare 401 = bearer / API-key auth the user must supply.
        is_oauth = bool(
            challenge.get("raw") or challenge.get("resource_metadata") or challenge.get("scope")
        )
        return {
            "requires_auth": True,
            "auth_type": "oauth" if is_oauth else "bearer",
            "oauth_challenge": challenge,
        }

    except Exception as e:
        return {
            "requires_auth": False,
            "auth_type": "unknown",
            "error": str(e),
        }
