"""Composio toolkits users added beyond the code catalog and the admin's enabled ones.

Each stored definition becomes an OAuthIntegration that joins this pod's user layer
through oauth_config.set_user_toolkit_integrations. Loaded at startup by the API and
the worker, and again on every runtime-config update, so all pods see a save.
"""

from datetime import UTC, datetime

from app.config.oauth_config import (
    all_integrations,
    known_integrations,
    set_user_toolkit_integrations,
    shadowing_ids,
)
from app.constants.log_tags import LogTag
from app.db.repositories.composio_toolkits import InsertOutcome, composio_toolkits_repository
from app.db.repositories.integrations import integration_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.composio_toolkit_models import ComposioToolkitDoc, ToolkitRecord
from app.services.composio.instance_toolkits import build_toolkit_integration
from app.services.runtime.config_updates import USER_TOOLKITS_SCOPE, publish_config_update
from shared.py.wide_events import log


async def load_user_toolkits() -> None:
    """Install every stored user toolkit definition into this pod's integration catalog.

    A definition that now shadows a code or admin-enabled integration is skipped and
    logged, so one stale document never blocks the rest.
    """
    docs = await composio_toolkits_repository.list_all()
    integrations = [
        build_toolkit_integration(
            doc,
            origin="user",
            auth_config_id=doc.auth_config_id,
        )
        for doc in docs
    ]
    shadowed = shadowing_ids(integrations, all_integrations())
    if shadowed:
        log.warning(
            f"{LogTag.COMPOSIO} User toolkits now defined in code or enabled by the admin; skipping them",
            toolkits=shadowed,
        )
    set_user_toolkit_integrations([i for i in integrations if i.id not in shadowed])
    log.set_ns("user_toolkits", loaded=len(integrations) - len(shadowed))


@unit_of_work
async def save_user_toolkit(
    record: ToolkitRecord, *, auth_config_id: str, created_by: str
) -> InsertOutcome:
    """Store the definition unless another user got there first, then apply it on every pod.

    The returned outcome carries the stored definition (the winner's when this call lost
    the race) and whether this call created it; only the creator indexes its tools.
    """
    uow = current_unit()
    outcome = await composio_toolkits_repository.insert_if_absent(
        ComposioToolkitDoc(
            **record.model_dump(),
            auth_config_id=auth_config_id,
            created_by=created_by,
            created_at=datetime.now(UTC),
        )
    )
    await load_user_toolkits()
    # A toolkit Composio added since the release has no row yet.
    await integration_repository.register_platform(
        [i for i in known_integrations() if i.id == record.slug]
    )
    uow.after_commit(lambda: publish_config_update(USER_TOOLKITS_SCOPE))
    return outcome


async def delete_user_toolkit(slug: str) -> bool:
    """Drop one definition and apply that on every pod; return False when none was stored."""
    deleted = await composio_toolkits_repository.delete(slug)
    await load_user_toolkits()
    await publish_config_update(USER_TOOLKITS_SCOPE)
    return deleted
