"""Public integration routes (no auth required for SEO/sharing)."""

import asyncio
import contextlib
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.config.oauth_config import all_integrations
from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.workflows import workflow_repository
from app.db.vector.public_integration_store import search_public_integrations
from app.helpers.integration_helpers import (
    format_public_integration_response,
    parse_integration_slug,
)
from app.helpers.slug_helpers import generate_integration_slug
from app.models.connector_cards import ConnectorCardInfo
from app.models.oauth_models import ConnectStart
from app.models.workflow_models import (
    PublicWorkflowCard,
    PublicWorkflowsResponse,
    public_workflow_steps,
)
from app.schemas.errors import error_responses
from app.schemas.integrations.requests import ConnectIntegrationRequest
from app.schemas.integrations.responses import (
    AddIntegrationResponse,
    IntegrationTool,
    PublicIntegrationDetailResponse,
    SearchIntegrationItem,
    SearchIntegrationsResponse,
    WrittenPagesResponse,
)
from app.services.analytics_service import capture
from app.services.integrations.addable_apps import AddableApp, app_at_page, apps_like
from app.services.integrations.integration_connection_service import (
    initiate_integration_connection,
)
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.integrations.user_integrations import add_user_integration
from app.services.mcp.mcp_tools_service import get_integration_tools
from app.services.workflow.service import ensure_public_workflow_slug
from app.utils.creator import format_creator
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from shared.py.wide_events import log

router = APIRouter()


@router.get(
    "/public/{identifier}",
    responses=error_responses({404: "Integration not found", 500: "Failed to fetch integration"}),
)
async def get_public_integration(
    identifier: str,
) -> PublicIntegrationDetailResponse:
    """Get public integration details by slug or native integration ID."""
    try:
        log.set(operation="get_public_integration", integration_id=identifier)

        # 1. Check platform (native) integrations first — in-memory, instant
        # Platform integrations use their ID as slug (e.g., "googlecalendar", "slack")
        native = next(
            (i for i in all_integrations() if i.id == identifier and i.managed_by != "internal"),
            None,
        )
        if native:
            stored_tools = await get_integration_tools(native.id)
            integration_tools = [
                IntegrationTool(name=t.name, description=t.description) for t in stored_tools
            ]

            log.set(integration_name=native.name)
            log.set(outcome="success")
            return PublicIntegrationDetailResponse(
                integration_id=native.id,
                slug=native.id,
                name=native.name,
                description=native.description,
                category=native.category,
                icon_url=None,
                creator=None,
                mcp_config=None,
                tools=integration_tools,
                clone_count=0,
                tool_count=len(integration_tools),
                published_at=None,
                source="platform",
                origin=native.origin,
                auth_type=native.auth_type,
                connector=ConnectorCardInfo.from_spec(native.connector_config, from_catalog=True)
                if native.connector_config
                else None,
                content=native.content or await integration_repository.page_content(native.id),
                similar=await apps_like(native.id),
            )

        # 2. Try direct slug match first (new format without hash)
        integration = await integration_repository.get_public_by_slug(identifier)

        # Fallback: legacy hash-based lookup
        if not integration:
            slug_parts = parse_integration_slug(identifier)
            short_id = slug_parts.shortid
            if short_id:
                integration = await integration_repository.get_public_by_id_prefix(short_id)

        # 3. Last, so no long-tail app takes over a published integration's page
        if not integration and (app := await app_at_page(identifier)):
            return await _app_page(app)

        if not integration:
            raise HTTPException(status_code=404, detail="Integration not found")

        response_data = format_public_integration_response(integration)
        log.set(integration_name=response_data.name)
        log.set(outcome="success")
        return response_data

    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error fetching public integration",
            identifier=identifier,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to fetch integration") from e


@router.get("/public-pages")
async def list_written_pages() -> WrittenPagesResponse:
    """List every app with a page of its own, for the sitemap and the A to Z."""
    log.set(operation="list_written_pages")
    pages = await integration_repository.written_pages()
    log.set(result_count=len(pages), outcome="success")
    return WrittenPagesResponse(pages=pages)


async def _app_page(app: AddableApp) -> PublicIntegrationDetailResponse:
    """Return the page of an app beyond the catalog; its tools are known once someone has connected it."""
    item = app.item
    stored_tools, content = await asyncio.gather(
        get_integration_tools(item.id), integration_repository.page_content(item.id)
    )
    log.set(integration_name=item.name, outcome="success")
    return PublicIntegrationDetailResponse(
        integration_id=item.id,
        slug=item.id,
        name=item.name,
        description=item.description,
        category=item.category,
        icon_url=item.icon_url,
        tools=[IntegrationTool(name=t.name, description=t.description) for t in stored_tools],
        tool_count=len(stored_tools) or item.tool_count,
        source="platform",
        origin=item.origin,
        auth_type=item.auth_type,
        content=content,
        similar=await apps_like(item.id),
    )


@router.post(
    "/public/{integration_id}/add",
    responses=error_responses({404: "Integration not found", 500: "Failed to add integration"}),
)
async def add_public_integration(
    integration_id: str,
    request: ConnectIntegrationRequest,
    user_id: Annotated[str, Depends(get_user_id)],
) -> AddIntegrationResponse:
    """Add a public integration to user's workspace and trigger connection."""
    try:
        log.set(
            operation="add_public_integration",
            integration_id=integration_id,
            user={"id": user_id},
            integration={"id": integration_id},
        )
        original = await integration_repository.get_public(integration_id)
        if not original:
            raise HTTPException(status_code=404, detail="Integration not found")

        integration_name = original.name

        existing = await user_integration_repository.get_for_user(user_id, integration_id)
        if existing:
            if existing.status == IntegrationStatus.CONNECTED:
                return AddIntegrationResponse(
                    integration_id=integration_id,
                    name=integration_name,
                    status="connected",
                    message="Integration already connected",
                )
            log.info(
                f"{LogTag.INTEGRATION} User re-attempting integration connection",
                user_id=user_id,
                integration_id=integration_id,
            )
        else:
            with contextlib.suppress(ValueError):
                await add_user_integration(
                    user_id=user_id,
                    integration_id=integration_id,
                    initial_status=IntegrationStatus.CREATED,
                )

            log.info(
                f"{LogTag.INTEGRATION} User added integration",
                user_id=user_id,
                integration_id=integration_id,
            )

        resolved = await IntegrationResolver.resolve(integration_id)
        if resolved is None:
            raise HTTPException(status_code=404, detail="Integration not found")

        # A connector's credential is its key fields (or a sign-in the card runs); an MCP server's a token.
        given = (
            request.connector_fields
            if resolved.managed_by == MANAGED_BY_CONNECTOR
            else request.mcp_token
        )
        if resolved.auth_type == "bearer" and resolved.requires_auth and not given:
            return AddIntegrationResponse(
                integration_id=integration_id,
                name=integration_name,
                status="error",
                error="bearer_required",
                message="Credentials required for this integration",
            )

        connect_result = await initiate_integration_connection(
            user_id,
            resolved,
            redirect_path=request.return_path,
            bearer_token=request.mcp_token,
            connector_fields=request.connector_fields,
            start=ConnectStart(through_link=request.return_to == "desktop"),
        )

        log.set(integration_name=integration_name)
        log.set(outcome="success")
        # A connector's connect is captured where its verify call passes.
        if connect_result.status == "connected" and resolved.managed_by != MANAGED_BY_CONNECTOR:
            capture(
                UserId(user_id),
                IntegrationConnected(integration_id=integration_id, source="marketplace"),
            )
        return AddIntegrationResponse(
            integration_id=integration_id,
            name=integration_name,
            status=connect_result.status,
            redirect_url=connect_result.redirect_url,
            tools_count=connect_result.tools_count,
            error=connect_result.error,
            message=connect_result.message or "Integration added successfully",
            credential_refused=connect_result.credential_refused,
        )

    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error adding integration",
            integration_id=integration_id,
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to add integration") from e


@router.get("/search", responses=error_responses({500: "Failed to search integrations"}))
async def search_integrations(q: str) -> SearchIntegrationsResponse:
    """Search public integrations using semantic search."""
    try:
        log.set(operation="search_integrations")
        if not q or not q.strip():
            log.set(result_count=0)
            log.set(outcome="success")
            return SearchIntegrationsResponse(integrations=[], query=q)

        results = await search_public_integrations(query=q.strip(), limit=20)
        if not results:
            log.set(result_count=0)
            log.set(outcome="success")
            return SearchIntegrationsResponse(integrations=[], query=q)

        relevance_map = {r.integration_id: r.relevance_score for r in results}
        integration_ids = list(relevance_map.keys())

        integrations = await integration_repository.community_by_ids(integration_ids)
        by_id = {i.integration_id: i for i in integrations}

        formatted = []
        for iid in integration_ids:
            integration = by_id.get(iid)
            if not integration:
                continue

            slug = generate_integration_slug(
                name=integration.name,
                category=integration.category,
            )

            formatted.append(
                SearchIntegrationItem(
                    integration_id=iid,
                    slug=slug,
                    name=integration.name,
                    description=integration.description,
                    category=integration.category,
                    relevance_score=relevance_map.get(iid, 0.0),
                    clone_count=integration.clone_count,
                    tool_count=len(integration.tools),
                    icon_url=integration.icon_url,
                )
            )

        log.set(result_count=len(formatted))
        log.set(outcome="success")
        return SearchIntegrationsResponse(integrations=formatted, query=q)

    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error searching integrations",
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to search integrations") from e


@router.get(
    "/public/{identifier}/workflows",
    responses=error_responses(
        {
            500: "Failed to fetch related workflows",
        }
    ),
)
async def get_related_workflows(
    identifier: str,
    limit: int = 10,
    offset: int = 0,
) -> PublicWorkflowsResponse:
    """Get public community workflows related to an integration by identifier (slug or native ID)."""
    try:
        log.set(operation="get_related_workflows", integration_id=identifier)

        # Normalize limit/offset
        limit = max(1, min(limit, 50))
        offset = max(0, offset)

        # Mix featured (is_explore) and community (is_public) workflows that use
        # this integration, most-run first. The repository regex-escapes the
        # identifier so it matches literally (ReDoS / injection guard).
        rows = await workflow_repository.find_public_by_step_category(
            identifier, limit=limit, offset=offset
        )
        total = await workflow_repository.count_public_by_step_category(identifier)

        for row in rows:
            await ensure_public_workflow_slug(row)
        formatted_workflows = [
            PublicWorkflowCard(
                id=row.id,
                title=row.title,
                description=row.description,
                slug=row.public_slug,
                prompt=row.prompt,
                steps=public_workflow_steps(row),
                total_executions=row.total_executions,
                created_at=row.created_at,
                creator=format_creator(row),
            )
            for row in rows
        ]

        log.set(result_count=len(formatted_workflows))
        log.set(outcome="success")
        return PublicWorkflowsResponse(workflows=formatted_workflows, total=total)

    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error fetching related workflows",
            identifier=identifier,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to fetch related workflows") from e
