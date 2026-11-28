"""The agent's way to grant or revoke a standing permission, each behind its own approval card."""

from unittest.mock import AsyncMock, patch

import pytest

from app.agents.tools import account_tools
from app.constants import hil as hil_constants
from app.models import hil_models
from app.utils.errors import AppError

pytestmark = pytest.mark.unit

SERVICE = "app.agents.tools.account_tools"


def _config(**configurable: object) -> dict[str, object]:
    return {"configurable": {"user_id": "u1", **configurable}}


def _granted(
    scope: hil_constants.PermissionScope, todo: str | None
) -> hil_models.StandingPermission:
    return hil_models.StandingPermission(
        id="sp_1", scope=scope, todo_id=todo, integration="gmail", grant="just send outreach"
    )


async def test_a_task_grant_is_scoped_to_the_runs_own_todo() -> None:
    grant = AsyncMock(return_value=_granted(hil_constants.PermissionScope.TASK, "todo-outreach"))
    with patch(f"{SERVICE}.grant_permission", new=grant):
        reply = await account_tools.grant_standing_permission.ainvoke(
            {"scope": "task", "grant": "just send outreach", "integration": "gmail"},
            config=_config(active_todo_id="todo-outreach"),
        )

    grant.assert_awaited_once_with(
        "u1",
        scope=hil_constants.PermissionScope.TASK,
        grant="just send outreach",
        integration="gmail",
        tool=None,
        active_todo_id="todo-outreach",
    )
    assert "sp_1" in reply and "in this task only" in reply


async def test_the_model_cannot_name_another_task() -> None:
    assert "todo_id" not in account_tools.grant_standing_permission.args


async def test_an_app_grant_says_it_reaches_everywhere() -> None:
    grant = AsyncMock(return_value=_granted(hil_constants.PermissionScope.APP, None))
    with patch(f"{SERVICE}.grant_permission", new=grant):
        reply = await account_tools.grant_standing_permission.ainvoke(
            {"scope": "app", "grant": "never ask me for gmail", "integration": "gmail"},
            config=_config(),
        )

    assert "everywhere in GAIA" in reply


async def test_a_refused_grant_tells_the_agent_why() -> None:
    refused = AsyncMock(
        side_effect=AppError(
            message="A task permission can only be granted inside a task", fix="Grant it there"
        )
    )
    with patch(f"{SERVICE}.grant_permission", new=refused):
        reply = await account_tools.grant_standing_permission.ainvoke(
            {"scope": "task", "grant": "just send", "integration": "gmail"}, config=_config()
        )

    assert reply == (
        "Error: A task permission can only be granted inside a task Fix: Grant it there"
    )


async def test_revoking_removes_the_named_permission() -> None:
    revoke = AsyncMock()
    with patch(f"{SERVICE}.revoke_permission", new=revoke):
        reply = await account_tools.revoke_standing_permission.ainvoke(
            {"permission_id": "sp_1"}, config=_config()
        )

    revoke.assert_awaited_once_with("u1", "sp_1")
    assert "sp_1" in reply
