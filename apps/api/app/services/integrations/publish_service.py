"""Publish/unpublish service for community marketplace."""

from app.constants.log_tags import LogTag
from app.constants.public_pages import PublicPageDomain
from app.db.chroma.public_integrations_store import (
    index_public_integration,
    remove_public_integration,
)
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import Integration
from app.services.integrations.integration_content_fallback import build_fallback_content
from app.services.integrations.integration_inference_service import (
    infer_integration_category,
    infer_integration_content,
)
from app.services.integrations.publish_validator import PublishIntegrationValidator
from app.services.integrations.user_integrations import invalidate_integration_users_caches
from app.services.public_pages import invalidate_public_pages
from shared.py.wide_events import log


class PublishError(Exception):
    """Raised when publish/unpublish fails with a user-facing message."""

    def __init__(self, message: str, status_code: int = 400):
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
        raise PublishError("Integration not found", 404)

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
    # The validator and the Chroma index still read the dumped shape.
    tool_dicts = [t.model_dump() for t in tools]

    server_url = integration.mcp_config.server_url if integration.mcp_config else ""

    validation_errors = await PublishIntegrationValidator.validate_for_publish(
        name=integration.name,
        description=integration.description,
        tools=tool_dicts,
    )
    if validation_errors:
        raise PublishError("; ".join(validation_errors))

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

    slug = await integration_repository.ensure_unique_slug(
        name=integration.name,
        category=category,
        integration_id=integration_id,
    )

    published = await integration_repository.publish(
        integration_id,
        created_by=user_id,
        category=category,
        slug=slug,
        content=content,
        clone_count=integration.clone_count,
    )

    if not published:
        existing = await integration_repository.get_by_creator(integration_id, user_id)
        if existing and existing.is_public:
            raise PublishError("Integration is already published")
        raise PublishError("Integration not found", 404)

    # Straight after the write: the integration is public even if indexing below fails.
    await invalidate_public_pages(PublicPageDomain.INTEGRATIONS)
    # is_public feeds every adopter's MyIntegrationItem (tools:user:*:my), the creator's included.
    await invalidate_integration_users_caches(integration_id)

    await index_public_integration(
        integration_id=integration_id,
        name=integration.name,
        description=integration.description,
        tools=tool_dicts,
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
        raise PublishError("Integration not found", 404)

    if integration.created_by != user_id:
        raise PublishError("You can only unpublish integrations you created", 403)

    if not integration.is_public:
        raise PublishError("Integration is not currently published")

    if not await integration_repository.unpublish(integration_id):
        raise PublishError("Failed to update integration", 500)

    await remove_public_integration(integration_id)
    await invalidate_public_pages(PublicPageDomain.INTEGRATIONS)
    await invalidate_integration_users_caches(integration_id)
    log.info(f"{LogTag.INTEGRATION} Unpublished integration", integration_id=integration_id)
