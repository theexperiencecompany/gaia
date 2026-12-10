"""Hourly renewal of MCP OAuth grants, so a token is refreshed before a call finds it dead."""

from datetime import UTC, datetime

from app.constants.mcp import RENEW_MCP_GRANT_TASK
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.mcp.mcp_client import MCPClient
from app.services.mcp.mcp_token_store import grants_due_for_renewal
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


def renew_grant_job_id(user_id: str, integration_id: str) -> str:
    """Name one grant's renewal job, so a slow one is never queued twice."""
    return f"{RENEW_MCP_GRANT_TASK}:{user_id}:{integration_id}"


async def renew_mcp_grants(_ctx: ArqJobContext) -> str:
    """Queue one renewal job per connected OAuth grant whose access token expires within a day.

    Each grant is its own job, so a provider that hangs delays only its own grants.
    """
    due = await grants_due_for_renewal(datetime.now(UTC))
    pool = await RedisPoolManager.get_pool()
    queued = 0
    for grant in due:
        job = await enqueue_worker_job(
            pool,
            RENEW_MCP_GRANT_TASK,
            grant.user_id,
            grant.integration_id,
            _job_id=renew_grant_job_id(grant.user_id, grant.integration_id),
        )
        queued += job is not None
    log.set(mcp_grants_due=len(due), mcp_grants_queued=queued)
    return f"renew_mcp_grants queued {queued} of {len(due)} due grant(s)"


async def renew_mcp_grant(_ctx: ArqJobContext, user_id: str, integration_id: str) -> str:
    """Refresh one grant; a refresh the server rejects already marks the grant dead."""
    resolved = await IntegrationResolver.resolve(integration_id)
    if resolved is None or resolved.mcp_config is None:
        raise LookupError(f"{integration_id} no longer resolves to an MCP server")
    renewed = await MCPClient(user_id).refresh_oauth_grant(integration_id, resolved.mcp_config)
    log.set(mcp_grant_renewed=renewed)
    return f"renew_mcp_grant {integration_id}: {'renewed' if renewed else 'not renewed'}"
