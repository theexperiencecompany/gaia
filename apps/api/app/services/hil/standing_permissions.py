"""Standing permissions: the user's own grant to run calls without asking.

A TASK permission reaches only the runs of the todo it was granted in; an APP permission
reaches every run. Each names one tool or one integration, is granted on an approval card or
by a plain yes as the user's next message (hil.conversational), and never reaches a tool that
always asks.
"""

from uuid import uuid4

from app.agents.tools.core.registry import get_tool_registry
from app.config.oauth_config import (
    all_integrations,
    canonical_integration_id,
    get_integration_by_tool_slug,
)
from app.constants.hil import ALWAYS_ASK_TOOLS, PERMISSION_SCOPE_PHRASES, PermissionScope
from app.db.repositories.users import user_repository
from app.models.hil_models import StandingPermission
from app.services.hil.intent import GrantedPermission
from app.services.tools.tools_service import get_integration_tool_list
from app.utils.errors import AppError
from shared.py.wide_events import log


async def grant_standing_permission(
    user_id: str,
    *,
    scope: PermissionScope,
    grant: str,
    integration: str | None = None,
    tool: str | None = None,
    active_todo_id: str | None,
) -> StandingPermission:
    """Store a permission the user approved; a TASK one takes its todo from the run.

    Raises AppError for a TASK grant outside a task, a tool that always asks, or an
    unknown tool or integration.
    """
    if (integration is None) == (tool is None):
        raise AppError(
            message="A permission names exactly one of integration or tool",
            fix="Pass integration (e.g. 'gmail') for all its tools, or tool for one",
            status_code=400,
        )
    if not grant.strip():
        raise AppError(
            message="A permission keeps the user's own words, and none were given",
            fix="Pass the user's words granting it, verbatim",
            status_code=400,
        )
    if tool in ALWAYS_ASK_TOOLS:
        raise AppError(
            message=f"{tool} always asks; no permission can change that",
            why="it changes the user's account or rules, so it always needs their yes",
            status_code=400,
        )
    if scope is PermissionScope.TASK and not active_todo_id:
        raise AppError(
            message="A task permission can only be granted inside a task",
            fix="Grant it from the task's own run, or ask whether they mean everywhere",
            status_code=400,
        )
    if integration is not None:
        integration = _canonical_integration(integration)
    await _require_known_target(integration, tool)
    permission = StandingPermission(
        id=f"sp_{uuid4().hex[:12]}",
        scope=scope,
        todo_id=active_todo_id if scope is PermissionScope.TASK else None,
        integration=integration,
        tool=tool,
        grant=grant.strip(),
    )
    permission = await user_repository.add_standing_permission(user_id, permission)
    # The grant's words stay out of the audit trail: only who, which and where it reaches.
    log.audit(
        "standing permission granted",
        actor=user_id,
        permission_id=permission.id,
        scope=permission.scope.value,
        todo_id=permission.todo_id,
        target=permission.tool or permission.integration,
    )
    return permission


async def revoke_standing_permission(user_id: str, permission_id: str) -> None:
    """Remove one permission; raises AppError when the user has none by that id."""
    removed = await user_repository.remove_standing_permission(user_id, permission_id)
    if removed is None:
        raise AppError(message=f"No standing permission {permission_id}", status_code=404)
    log.audit(
        "standing permission revoked",
        actor=user_id,
        permission_id=permission_id,
        scope=removed.scope.value,
    )


def applicable_permissions(
    permissions: list[StandingPermission],
    *,
    tool_name: str,
    integration: str | None,
    active_todo_id: str | None,
) -> list[StandingPermission]:
    """Return the permissions that reach this call in this run, matched in code, never by the judge."""
    if tool_name in ALWAYS_ASK_TOOLS:
        return []
    return [
        p
        for p in permissions
        if (p.scope is PermissionScope.APP or p.todo_id == active_todo_id)
        and (p.tool == tool_name if p.tool else p.integration == integration)
    ]


def permissions_reaching(
    permissions: list[StandingPermission],
    *,
    tool_name: str,
    integration: str | None,
    active_todo_id: str | None,
) -> tuple[GrantedPermission, ...]:
    """Return the permissions that reach this call in this run, as the judge reads them."""
    return tuple(
        GrantedPermission(scope=p.scope, grant=p.grant)
        for p in applicable_permissions(
            permissions, tool_name=tool_name, integration=integration, active_todo_id=active_todo_id
        )
    )


def describe_scope(permission: StandingPermission) -> str:
    """Name where a permission reaches, in the words its card and reason use."""
    return PERMISSION_SCOPE_PHRASES[permission.scope]


def _canonical_integration(integration: str) -> str:
    """Return the id the gate compares against; an id the catalog does not list stays as given."""
    listed = next((i.id for i in all_integrations() if i.id.lower() == integration.lower()), None)
    return canonical_integration_id(listed or integration)


async def _require_known_target(integration: str | None, tool: str | None) -> None:
    if integration is not None and not await get_integration_tool_list(integration):
        raise AppError(
            message=f"No tools found for integration '{integration}'",
            fix="Use the integration's id as listed in the user's connected integrations",
            status_code=404,
        )
    if (
        tool is not None
        and (await get_tool_registry()).get_tool_meta(tool) is None
        and get_integration_by_tool_slug(tool) is None
    ):
        raise AppError(message=f"Unknown tool '{tool}'", status_code=404)
