"""Publish/unpublish service for community marketplace."""

from app.config.oauth_config import get_integration_by_server_url
from app.constants.integrations import PUBLISH_PROBLEM_MESSAGES
from app.constants.log_tags import LogTag
from app.constants.public_pages import PublicPageDomain
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.vector.public_integration_store import (
    index_public_integration,
    remove_public_integration,
)
from app.models.integration_models import Integration
from app.services.integrations.integration_content_fallback import build_fallback_content
from app.services.integrations.integration_inference_service import (
    infer_integration_category,
    infer_integration_content,
)
from app.services.integrations.publish_review import review_for_marketplace
from app.services.integrations.publish_validator import PublishIntegrationValidator
from app.services.integrations.user_integrations import invalidate_integration_users_caches
from app.services.public_pages import invalidate_public_pages
from shared.py.wide_events import log

INTEGRATION_NOT_FOUND = "Integration not found"


class PublishError(Exception):
    """Raised when publish/unpublish fails with a user-facing message."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def _refuse_unpublishable_connector(integration: Integration) -> None:
    """Raise PublishError for a connector reaching past its provider's domains or never verified."""
    spec = integration.connector_config
    if spec is None:
        return
    if outside := spec.hosts_outside_provider():
        raise PublishError(
            f"A published connector may reach only {spec.provider_domain} and its "
            f"subdomains; remove {', '.join(outside)}"
        )
    if integration.connector_verified_at is None:
        raise PublishError("Connect it once so GAIA can verify it before publishing")


async def _refuse_listed_server(integration_id: str, server_url: str) -> None:
    """Raise PublishError for a server the marketplace already lists, GAIA's own or one somebody published."""
    listed = get_integration_by_server_url(
        server_url
    ) or await integration_repository.published_at_server(server_url, except_id=integration_id)
    if listed is not None:
        raise PublishError(
            f"{listed.name} is already in the marketplace, so there's nothing to publish"
        )


async def _refuse_unsafe(integration: Integration, user_id: str) -> None:
    """Raise PublishError saying what the marketplace review found, or that it could not run."""
    try:
        problems = await review_for_marketplace(integration, user_id)
    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} The marketplace review could not run",
            integration_id=integration.integration_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        raise PublishError("GAIA couldn't check it just now. Try again in a minute", 503) from e
    if problems:
        raise PublishError(". ".join(PUBLISH_PROBLEM_MESSAGES[problem] for problem in problems))


async def publish_custom_integration(
    integration_id: str,
    user_id: str,
) -> str:
    """Publish a custom integration to the marketplace, returning its public URL.

    Raises PublishError on failure.
    """
    log.set(integration={"provider": integration_id, "action": "publish"})
    integration = await integration_repository.get(integration_id)
    if not integration:
        raise PublishError(INTEGRATION_NOT_FOUND, 404)

    if integration.created_by != user_id:
        raise PublishError("You can only publish integrations you created", 403)

    if integration.source != "custom":
        raise PublishError("Only custom integrations can be published")

    _refuse_unpublishable_connector(integration)

    if not await user_integration_repository.is_connected(user_id, integration_id):
        raise PublishError("Integration must be connected before publishing")

    tools = integration.tools
    if not tools:
        raise PublishError("Integration must be connected with tools before publishing")
    # The validator still reads the dumped shape.
    tool_dicts = [t.model_dump() for t in tools]

    server_url = integration.mcp_config.server_url if integration.mcp_config else ""

    validation_errors = PublishIntegrationValidator.validate_for_publish(
        name=integration.name,
        description=integration.description,
        tools=tool_dicts,
    )
    if validation_errors:
        raise PublishError("; ".join(validation_errors))

    if server_url:
        await _refuse_listed_server(integration_id, server_url)
    await _refuse_unsafe(integration, user_id)

    category = await infer_integration_category(
        name=integration.name,
        description=integration.description,
        tools=tools,
        server_url=server_url,
        user_id=user_id,
    )

    # mcp_config is authoritative for auth; the legacy mirror covers older documents.
    mcp_config = integration.mcp_config
    auth_type = (
        mcp_config.auth_type if mcp_config and mcp_config.auth_type else integration.auth_type
    )
    content = await infer_integration_content(
        integration, category=category, auth_type=auth_type, user_id=user_id
    )
    if content is None:
        # LLM best-effort failed: deterministic tool-grounded copy instead, so
        # the page never serves the generic frontend templates.
        content = build_fallback_content(
            name=integration.name,
            description=integration.description,
            tools=tools,
            category=category,
            auth_type=auth_type,
        )

    slug = await integration_repository.publish(
        integration_id,
        created_by=user_id,
        category=category,
        name=integration.name,
        content=content,
    )

    if slug is None:
        existing = await integration_repository.get_by_creator(integration_id, user_id)
        if existing and existing.is_public:
            raise PublishError("Integration is already published")
        raise PublishError(INTEGRATION_NOT_FOUND, 404)

    # Straight after the write: the integration is public even if indexing below fails.
    await invalidate_public_pages(PublicPageDomain.INTEGRATIONS)
    # is_public feeds every adopter's MyIntegrationItem (tools:user:*:my), the creator's included.
    await invalidate_integration_users_caches(integration_id)

    await index_public_integration(
        integration_id=integration_id,
        name=integration.name,
        description=integration.description,
        tools=tools,
    )
    log.info(f"{LogTag.INTEGRATION} Published integration", integration_id=integration_id)

    return f"/marketplace/{slug}"


async def unpublish_custom_integration(
    integration_id: str,
    user_id: str,
) -> None:
    """Unpublish a custom integration from the community marketplace.

    Raises PublishError on failure.
    """
    log.set(integration={"provider": integration_id, "action": "unpublish"})
    integration = await integration_repository.get(integration_id)
    if not integration:
        raise PublishError(INTEGRATION_NOT_FOUND, 404)

    if integration.created_by != user_id:
        raise PublishError("You can only unpublish integrations you created", 403)

    if not integration.is_public:
        raise PublishError("Integration is not currently published")

    await _withdraw(integration_id)


async def _withdraw(integration_id: str) -> None:
    """Take a published integration out of the marketplace; whoever added it keeps it."""
    if not await integration_repository.unpublish(integration_id):
        raise PublishError("Failed to update integration", 500)

    await remove_public_integration(integration_id)
    await invalidate_public_pages(PublicPageDomain.INTEGRATIONS)
    await invalidate_integration_users_caches(integration_id)
    log.info(f"{LogTag.INTEGRATION} Unpublished integration", integration_id=integration_id)


async def review_published(integration_id: str) -> list[str]:
    """Review a published integration as it is now, and take it out of the marketplace if it fails."""
    integration = await integration_repository.get_public(integration_id)
    if integration is None:
        return []
    problems = await review_for_marketplace(integration, integration.created_by)
    if problems:
        log.warning(
            f"{LogTag.INTEGRATION} A published integration failed its review and was taken down",
            integration_id=integration_id,
            problems=problems,
        )
        await _withdraw(integration_id)
    return [problem.value for problem in problems]
