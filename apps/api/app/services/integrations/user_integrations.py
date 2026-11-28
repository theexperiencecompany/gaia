"""User integration management functions."""

import asyncio
from datetime import UTC, datetime
from typing import Any, Literal, TypedDict, cast

from app.config.oauth_config import canonical_integration_id, get_integration_by_id
from app.constants.cache import USER_INTEGRATION_CACHE_PATTERNS
from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.db.redis import delete_cache
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.users import user_repository
from app.decorators.caching import CacheInvalidator
from app.models.integration_models import (
    IntegrationResponse,
    IntegrationToolsRecord,
    StoredIntegrationTool,
    UserIntegration,
    UserIntegrationDocument,
    UserIntegrationResponse,
    UserIntegrationsListResponse,
)
from app.services.integrations.marketplace import (
    CreatorDoc,
    assemble_integration_response,
    get_integration_details,
)
from app.services.mcp.mcp_token_store import MCPTokenStore
from shared.py.wide_events import log


class ConnectedIntegration(TypedDict):
    """One connected integration: its id and its display name."""

    id: str
    name: str


class _StoredIntegrationDoc(TypedDict, total=False):
    """Stored-integration fields this module reads (dumped Integration shape)."""

    created_by: str | None
    tools: list[dict[str, Any]] | None


async def get_custom_auth_mcp_ids(candidate_ids: list[str]) -> list[str]:
    """Return custom MCP ids (absent from the platform catalog) that require auth.

    Custom integrations live in Mongo, so platform-only filters never see
    them — without this, a custom MCP whose credential died keeps reading as
    connected. One batched catalog read; empty in the common case.
    """
    if not candidate_ids:
        return []
    docs = await integration_repository.find_by_ids(candidate_ids)
    return [doc.integration_id for doc in docs if doc.managed_by == "mcp" and doc.requires_auth]


def _build_integration_response(
    integration_id: str,
    doc: _StoredIntegrationDoc | None,
    creators: dict[str, CreatorDoc],
) -> IntegrationResponse | None:
    """Build an IntegrationResponse from prefetched data — no per-item DB queries.

    The batch-prefetched counterpart to get_integration_details: platform metadata
    from the in-memory catalog, custom metadata + stored MCP tools from doc,
    creator from the prefetched creators map. Shares the assembly step with
    get_integration_details via assemble_integration_response.
    """
    created_by = doc.get("created_by") if doc else None
    creator_doc = creators.get(created_by) if created_by else None
    return assemble_integration_response(
        get_integration_by_id(integration_id),
        cast("dict[str, object] | None", doc),
        [StoredIntegrationTool.model_validate(t) for t in doc.get("tools") or []] if doc else None,
        creator_doc,
    )


async def get_user_integrations(user_id: str) -> UserIntegrationsListResponse:
    """Get all integrations a user has added to their workspace."""
    parsed = await user_integration_repository.list_for_user_newest_first(user_id)

    ids = [ui.integration_id for ui in parsed]

    # One query for every integration's stored doc (custom metadata + stored MCP
    # tools). Platform metadata comes from the in-memory catalog, so there are no
    # per-integration DB round trips.
    int_docs: dict[str, _StoredIntegrationDoc] = {}
    connector_fingerprints: dict[str, str] = {}
    if ids:
        for doc_model in await integration_repository.find_by_ids(ids):
            int_docs[doc_model.integration_id] = cast(_StoredIntegrationDoc, doc_model.model_dump())
            if doc_model.connector_config is not None:
                connector_fingerprints[doc_model.integration_id] = (
                    doc_model.connector_config.trust_fingerprint()
                )

    # One query for all creators referenced by the user's custom integrations.
    creator_ids = [doc["created_by"] for doc in int_docs.values() if doc.get("created_by")]
    creators: dict[str, CreatorDoc] = {}
    for creator in await user_repository.find_by_ids(creator_ids):
        creators[creator.id] = CreatorDoc(name=creator.name, picture=creator.picture)

    user_integrations: list[UserIntegrationResponse] = []
    for ui in parsed:
        if (platform := get_integration_by_id(ui.integration_id)) and platform.connector_config:
            connector_fingerprints[ui.integration_id] = (
                platform.connector_config.trust_fingerprint()
            )
        integration = _build_integration_response(
            ui.integration_id, int_docs.get(ui.integration_id), creators
        )
        if not integration:
            continue
        user_integrations.append(
            UserIntegrationResponse(
                integration_id=ui.integration_id,
                status=_effective_status(ui, connector_fingerprints.get(ui.integration_id)),
                created_at=ui.created_at,
                connected_at=ui.connected_at,
                expired_at=ui.expired_at,
                tools_setup=ui.tools_setup,
                integration=integration,
            )
        )

    return UserIntegrationsListResponse(
        integrations=user_integrations,
        total=len(user_integrations),
    )


def _effective_status(
    record: UserIntegrationDocument, connector_fingerprint: str | None
) -> IntegrationStatus:
    """Read a connector the user approved under an older spec as expired: only a reconnect approves this one."""
    if (
        connector_fingerprint is not None
        and record.status == IntegrationStatus.CONNECTED
        and not record.approves_connector(connector_fingerprint)
    ):
        return IntegrationStatus.EXPIRED
    return record.status


async def get_user_integration_records(user_id: str) -> list[UserIntegrationDocument]:
    """Return the user's integration records; an auth-required MCP whose credential died reads as created."""
    records = await user_integration_repository.list_for_user(user_id)
    connected_ids = [r.integration_id for r in records if r.status == IntegrationStatus.CONNECTED]
    integration_ids = [
        iid
        for iid in connected_ids
        if (integration := get_integration_by_id(iid))
        and integration.managed_by == "mcp"
        and integration.mcp_config
        and integration.mcp_config.requires_auth
    ]
    unresolved_ids = [iid for iid in connected_ids if get_integration_by_id(iid) is None]
    integration_ids += await get_custom_auth_mcp_ids(unresolved_ids)
    if not integration_ids:
        return records

    token_store = MCPTokenStore(user_id)
    connected_map = await token_store.are_connected(integration_ids)
    stale_ids = {iid for iid, ok in connected_map.items() if not ok}
    if not stale_ids:
        return records

    return [
        record.model_copy(update={"status": IntegrationStatus.CREATED})
        if record.integration_id in stale_ids
        else record
        for record in records
    ]


async def get_connected_integration_ids(user_id: str) -> set[str]:
    """Return the integration ids the user has actually *connected*.

    Single source of the connected filter shared by the workspace materializers
    (chat path, registration, integration sync, bulk sync) so they can never
    disagree on what connected means.
    """
    return {
        record.integration_id
        for record in await get_user_integration_records(user_id)
        if record.status == IntegrationStatus.CONNECTED
    }


async def connected_tool_records(user_id: str) -> list[IntegrationToolsRecord]:
    """Return the stored server tool lists of the integrations the user is connected to."""
    connected = await get_connected_integration_ids(user_id)
    return await integration_repository.tools_by_ids(connected) if connected else []


async def get_connected_integrations_named(user_id: str) -> list[ConnectedIntegration]:
    """Return connected integration ids paired with their display name."""
    return await _named(await get_connected_integration_ids(user_id))


async def get_signed_out_integrations_named(user_id: str) -> list[ConnectedIntegration]:
    """Return the expired integrations, paired with their display name: each needs a reconnect."""
    return await _named(
        {
            record.integration_id
            for record in await get_user_integration_records(user_id)
            if record.status == IntegrationStatus.EXPIRED
        }
    )


async def _named(integration_ids: set[str]) -> list[ConnectedIntegration]:
    """Pair each integration id with its display name, in id order.

    Platform names resolve from the in-memory OAuth config; custom MCP names
    (UUIDs, absent from that config) come from a single batched catalog query. A retired id
    reads as the integration it was renamed to; one naming no integration is left out.
    """
    connected = sorted({canonical_integration_id(iid) for iid in integration_ids})
    if not connected:
        return []

    names: dict[str, str] = {}
    unresolved: list[str] = []
    for iid in connected:
        integration = get_integration_by_id(iid)
        if integration:
            names[iid] = integration.name
        else:
            unresolved.append(iid)

    if unresolved:
        for custom in await integration_repository.find_by_ids(unresolved):
            if custom.name:
                names[custom.integration_id] = custom.name

    unnamed = [iid for iid in connected if iid not in names]
    if unnamed:
        # A record naming no integration is not an app the user has; never show its raw id.
        log.warning("integrations.unnamed_connection_records", integration_ids=unnamed)
    return [ConnectedIntegration(id=iid, name=names[iid]) for iid in connected if iid in names]


async def invalidate_user_integration_caches(user_id: str) -> None:
    """Bust every cache derived from this user's integration set.

    Uses the same USER_INTEGRATION_CACHE_PATTERNS as the canonical
    @CacheInvalidator mutators, for paths that bypass them. Best-effort: a
    Redis hiccup must not flip a succeeded operation into an error; stale
    entries self-heal at their TTL (≤ 1 day).
    """
    results = await asyncio.gather(
        *(
            delete_cache(pattern.format(user_id=user_id))
            for pattern in USER_INTEGRATION_CACHE_PATTERNS
        ),
        return_exceptions=True,
    )
    for pattern, result in zip(USER_INTEGRATION_CACHE_PATTERNS, results):
        if isinstance(result, Exception):
            log.warning(
                "user_integration_cache_invalidation_failed",
                user_id=user_id,
                cache_key=pattern.format(user_id=user_id),
                error_type=type(result).__name__,
                error=str(result),
            )


async def invalidate_integration_users_caches(integration_id: str) -> None:
    """Bust the cached catalog of every user who added this integration, after its row changed."""
    for user_id in await user_integration_repository.user_ids_with_integration(integration_id):
        await invalidate_user_integration_caches(user_id)


@CacheInvalidator(key_patterns=USER_INTEGRATION_CACHE_PATTERNS)
async def add_user_integration(
    user_id: str,
    integration_id: str,
    initial_status: Literal[IntegrationStatus.CREATED, IntegrationStatus.CONNECTED] | None = None,
) -> UserIntegration:
    """Add an integration to user's workspace."""
    log.set(integration={"provider": integration_id, "action": "add_user_integration"})
    integration = await get_integration_details(integration_id)
    if not integration:
        raise ValueError(f"Integration '{integration_id}' not found")

    if await user_integration_repository.exists(user_id, integration_id):
        raise ValueError(f"Integration '{integration_id}' already added to workspace")

    status = initial_status or (
        IntegrationStatus.CREATED if integration.requires_auth else IntegrationStatus.CONNECTED
    )
    now = datetime.now(UTC)
    connected_at = now if status == IntegrationStatus.CONNECTED else None

    await user_integration_repository.create(
        UserIntegrationDocument(
            user_id=user_id,
            integration_id=integration_id,
            status=status,
            created_at=now,
            connected_at=connected_at,
        )
    )
    log.info(
        f"{LogTag.INTEGRATION} User added integration with status",
        user_id=user_id,
        integration_id=integration_id,
        status=status,
    )

    return UserIntegration(
        user_id=user_id,
        integration_id=integration_id,
        status=status,
        created_at=now,
        connected_at=connected_at,
    )


@CacheInvalidator(key_patterns=USER_INTEGRATION_CACHE_PATTERNS)
async def remove_user_integration(user_id: str, integration_id: str) -> bool:
    """Remove an integration from user's workspace."""
    log.set(integration={"provider": integration_id, "action": "remove_user_integration"})
    deleted = await user_integration_repository.delete_for_user(user_id, integration_id)
    if deleted:
        log.info(
            f"{LogTag.INTEGRATION} User removed integration",
            user_id=user_id,
            integration_id=integration_id,
        )
    return deleted


async def check_user_has_integration(user_id: str, integration_id: str) -> bool:
    """Check if a user has added a specific integration."""
    return await user_integration_repository.exists(user_id, integration_id)
