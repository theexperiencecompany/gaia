"""A skill's target as stored: the integration whose subagent runs it, or none for the executor.

Callers name a target by the agent_name the agent runs as; the skills table keys it by the
integration, so a skill scoped to an integration goes when the integration does.
"""

from app.config.oauth_config import get_integration_by_id, known_integrations
from app.constants.skills import EXECUTOR_SUBAGENT_ID


def subagent_integration_id(agent_name: str) -> str | None:
    """Return the id of the integration whose subagent runs as agent_name, or None if none does."""
    return next(
        (
            integration.id
            for integration in known_integrations()
            if integration.subagent_config
            and integration.subagent_config.has_subagent
            and integration.subagent_config.agent_name == agent_name
        ),
        None,
    )


def target_integration_id(target: str) -> str | None:
    """Return the integration a target runs under; None for the executor.

    Raises ValueError for a target no integration's subagent runs as.
    """
    if target == EXECUTOR_SUBAGENT_ID:
        return None
    integration_id = subagent_integration_id(target)
    if integration_id is None:
        raise ValueError(f"Target '{target}' is not the executor or an integration's agent.")
    return integration_id


def integration_target(integration_id: str | None) -> str:
    """Return the agent_name a skill stored under integration_id runs as."""
    if integration_id is None:
        return EXECUTOR_SUBAGENT_ID
    integration = get_integration_by_id(integration_id)
    if integration is None or not (
        integration.subagent_config and integration.subagent_config.has_subagent
    ):
        raise ValueError(f"Integration '{integration_id}' runs no subagent a skill can target.")
    return integration.subagent_config.agent_name
