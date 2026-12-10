"""Hourly renewal of MCP OAuth grants, so a token is refreshed before a call finds it dead."""

from datetime import UTC, datetime
from typing import Any

from app.constants.log_tags import LogTag
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.mcp.mcp_client import MCPClient
from app.services.mcp.mcp_token_store import grants_due_for_renewal
from shared.py.wide_events import log


async def renew_mcp_grants(_ctx: dict[str, Any]) -> str:
    """Refresh every connected OAuth grant that expires within a day or sat unused for a week.

    One grant failing never stops the others: a refresh the server rejects is
    already marked dead by the refresh itself, and a transient failure is due again next hour.
    """
    renewed = failed = 0
    for grant in await grants_due_for_renewal(datetime.now(UTC)):
        try:
            resolved = await IntegrationResolver.resolve(grant.integration_id)
            if resolved is None or resolved.mcp_config is None:
                raise LookupError("integration no longer resolves to an MCP server")
            ok = await MCPClient(grant.user_id).refresh_oauth_grant(
                grant.integration_id, resolved.mcp_config
            )
        except Exception as e:
            log.warning(
                f"{LogTag.MCP} grant renewal failed",
                user_id=grant.user_id,
                integration_id=grant.integration_id,
                error_type=type(e).__name__,
                error=str(e),
            )
            ok = False
        renewed += ok
        failed += not ok
    log.set(mcp_grants_renewed=renewed, mcp_grants_failed=failed)
    return f"renew_mcp_grants renewed {renewed}, failed {failed}"
