"""Create or update a user's connector from a spec, keeping a published connector's reach honest.

A user holds one connector per provider domain. A changed spec needs no fan-out:
each connected user approved a fingerprint, and the next call asks again on a mismatch.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
import uuid

from app.constants.connectors import CONNECTOR_CATEGORY, MANAGED_BY_CONNECTOR
from app.constants.log_tags import LogTag
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.integrations import integration_repository
from app.db.unit_of_work import unit_of_work
from app.models.connector_models import ConnectorSpec
from app.models.integration_models import Integration, IntegrationUpdate, connector_tools
from app.services.analytics_service import capture
from app.services.integrations.custom_crud import insert_custom_integration
from app.services.integrations.publish_service import unpublish_custom_integration
from app.services.integrations.user_integrations import invalidate_integration_users_caches
from app.utils.favicon_utils import fetch_favicon_from_url
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnectorDefined
from shared.py.wide_events import log


@dataclass(frozen=True)
class DefinedConnector:
    doc: Integration
    created: bool
    reach_changed: bool
    # It was in the marketplace and this change took it out until its owner publishes it again.
    unpublished: bool = False


@unit_of_work
async def _store_spec(
    integration_id: str, update: IntegrationUpdate, spec: ConnectorSpec
) -> Integration:
    """Write a connector's new spec and the tools it lists together."""
    updated = await integration_repository.update(integration_id, update)
    if updated is None:
        raise LookupError(f"connector {integration_id} vanished during update")
    await integration_repository.store_tools(integration_id, connector_tools(spec))
    return updated


async def _update_existing(
    user_id: str, existing: Integration, name: str, description: str, spec: ConnectorSpec
) -> DefinedConnector:
    old_spec = existing.connector_config
    reach_changed = old_spec is None or old_spec.trust_fingerprint() != spec.trust_fingerprint()
    update = IntegrationUpdate(
        name=name,
        description=description,
        connector_config=spec,
        updated_at=datetime.now(UTC),
        connector_verified_at=None if reach_changed else existing.connector_verified_at,
    )
    updated = await _store_spec(existing.integration_id, update, spec)
    reworded = (name, description) != (existing.name, existing.description)
    unpublished = existing.is_public and (reach_changed or reworded)
    if unpublished:
        # Publishing vouched for the old reach and words; the new ones have to pass its checks again.
        await unpublish_custom_integration(existing.integration_id, user_id)
    await invalidate_integration_users_caches(existing.integration_id)
    log.set_ns(
        "connector", id=existing.integration_id, action="update", reach_changed=reach_changed
    )
    return DefinedConnector(
        doc=updated, created=False, reach_changed=reach_changed, unpublished=unpublished
    )


async def define_connector(
    user_id: str, name: str, description: str, spec: ConnectorSpec
) -> DefinedConnector:
    """Upsert the user's private connector for the spec's provider and add it to their workspace."""
    existing = await integration_repository.find_custom_connector(user_id, spec.provider_domain)
    if existing is not None:
        defined = await _update_existing(user_id, existing, name, description, spec)
    else:
        defined = await _create(user_id, name, description, spec)
    capture(
        UserId(user_id),
        IntegrationConnectorDefined(
            integration_id=defined.doc.integration_id,
            kind=spec.kind.value,
            created=defined.created,
            reach_changed=defined.reach_changed,
        ),
    )
    return defined


async def _create(
    user_id: str, name: str, description: str, spec: ConnectorSpec
) -> DefinedConnector:
    doc = Integration(
        integration_id=str(uuid.uuid4()),
        name=name,
        description=description,
        category=CONNECTOR_CATEGORY,
        managed_by=MANAGED_BY_CONNECTOR,
        created_by=user_id,
        connector_config=spec,
        tools=connector_tools(spec),
        icon_url=await fetch_favicon_from_url(f"https://{spec.provider_domain}"),
    )
    try:
        await insert_custom_integration(user_id, doc)
    except AlreadyExistsError:
        winner = await integration_repository.find_custom_connector(user_id, spec.provider_domain)
        if winner is None:
            raise
        log.info(
            f"{LogTag.INTEGRATION} Connector define raced; updating the winner",
            integration_id=winner.integration_id,
        )
        return await _update_existing(user_id, winner, name, description, spec)
    log.set_ns("connector", id=doc.integration_id, action="create", kind=spec.kind)
    return DefinedConnector(doc=doc, created=True, reach_changed=False)
