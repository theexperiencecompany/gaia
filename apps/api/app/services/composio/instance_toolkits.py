"""Composio toolkits this instance's admin enabled beyond the code catalog.

Stored as one instance_settings document; each record becomes an OAuthIntegration
with a generic in-context config and joins the catalog through
oauth_config.set_instance_integrations. Loaded at startup by the API and the
worker, and again on every runtime-config update, so all pods see a save.
"""

from pydantic import TypeAdapter

from app.agents.prompts.subagent_prompts import composio_toolkit_system_prompt
from app.config.app_logos import own_logo
from app.config.oauth_config import (
    OAUTH_INTEGRATIONS,
    get_integration_by_toolkit,
    set_instance_integrations,
)
from app.config.settings import settings
from app.constants.composio_categories import COMPOSIO_CATEGORIES
from app.constants.log_tags import LogTag
from app.db.repositories.instance_settings import instance_settings_repository
from app.db.repositories.integrations import integration_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.composio_toolkit_models import ToolkitRecord
from app.models.mcp_config import ComposioConfig, SubAgentConfig
from app.models.oauth_models import IntegrationOrigin, OAuthIntegration
from app.services.runtime.config_updates import INSTANCE_TOOLKITS_SCOPE, publish_config_update
from shared.py.wide_events import log

TOOLKITS_SETTING_KEY = "composio_toolkits"

_STORED_TOOLKITS = TypeAdapter(dict[str, ToolkitRecord])


def build_toolkit_integration(
    record: ToolkitRecord, *, origin: IntegrationOrigin, auth_config_id: str | None = None
) -> OAuthIntegration:
    """Turn a stored toolkit into a Composio integration with generic, in-context config."""
    return OAuthIntegration(
        id=record.slug,
        name=record.name,
        description=record.description,
        # A toolkit stored before GAIA had its own categories holds Composio's name.
        category=COMPOSIO_CATEGORIES.get(record.category.lower(), record.category),
        provider=record.slug,
        managed_by="composio",
        origin=origin,
        icon_url=own_logo(record.slug) or record.logo,
        composio_config=ComposioConfig(auth_config_id=auth_config_id, toolkit=record.slug.upper()),
        subagent_config=SubAgentConfig(
            has_subagent=True,
            agent_name=f"{record.slug}_agent",
            tool_space=record.slug,
            domain=record.name,
            capabilities=record.description,
            use_cases=f"working with {record.name}",
            system_prompt=composio_toolkit_system_prompt(record.name, record.description),
        ),
    )


def shadows_code_integration(slug: str) -> bool:
    """Whether a toolkit slug is already a code integration's id or toolkit."""
    lowered = slug.lower()
    return any(
        i.id == lowered
        or (i.composio_config is not None and i.composio_config.toolkit.lower() == lowered)
        for i in OAUTH_INTEGRATIONS
    )


async def stored_toolkits() -> dict[str, ToolkitRecord]:
    """Return every stored toolkit record keyed by slug; empty where the deployment has none."""
    if not settings.deployment.instance_toolkits:
        return {}
    doc = await instance_settings_repository.find_by_key(TOOLKITS_SETTING_KEY)
    return _STORED_TOOLKITS.validate_python(doc.value) if doc else {}


async def load_instance_toolkits() -> None:
    """Install the stored toolkits into this pod's integration catalog."""
    records = await stored_toolkits()
    # A toolkit GAIA later ships in code takes over: the stored auth config is
    # keyed by the same id, so connections keep working through the code entry.
    shadowed = sorted(slug for slug in records if shadows_code_integration(slug))
    if shadowed:
        log.warning(
            f"{LogTag.COMPOSIO} Instance toolkits now defined in code; using the code entries",
            toolkits=shadowed,
        )
    set_instance_integrations(
        [
            build_toolkit_integration(record, origin="instance")
            for slug, record in sorted(records.items())
            if slug not in shadowed
        ]
    )
    log.set_ns("instance_toolkits", loaded=len(records) - len(shadowed))


@unit_of_work
async def save_toolkit(record: ToolkitRecord) -> OAuthIntegration:
    """Persist one toolkit, apply it on this pod and tell the others; return its integration."""
    if shadows_code_integration(record.slug):
        raise ValueError(f"{record.slug!r} is already a built-in integration")
    records = await stored_toolkits()
    await _write({**records, record.slug: record})
    integration = get_integration_by_toolkit(record.slug)
    if integration is None:
        raise RuntimeError(f"Toolkit {record.slug!r} was saved but did not load")
    await integration_repository.register_platform([integration])
    return integration


async def remove_toolkit(slug: str) -> bool:
    """Drop one toolkit; return False when it was not enabled."""
    records = await stored_toolkits()
    if slug not in records:
        return False
    await _write({k: v for k, v in records.items() if k != slug})
    return True


@unit_of_work
async def _write(records: dict[str, ToolkitRecord]) -> None:
    if not settings.deployment.instance_toolkits:
        raise RuntimeError("This deployment does not enable Composio toolkits at runtime")
    uow = current_unit()
    await instance_settings_repository.set_value(
        TOOLKITS_SETTING_KEY, {slug: r.model_dump() for slug, r in records.items()}
    )
    await load_instance_toolkits()
    uow.after_commit(lambda: publish_config_update(INSTANCE_TOOLKITS_SCOPE))
