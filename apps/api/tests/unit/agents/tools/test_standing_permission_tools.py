"""The agent's way to grant or revoke a standing permission, on a card or in the user's own words."""

from unittest.mock import AsyncMock, patch

from langchain_core.runnables.config import RunnableConfig
import pytest

from app.agents.tools import account_tools
from app.constants import hil as hil_constants
from app.models import hil_models
from app.utils.errors import AppError

pytestmark = pytest.mark.unit

SERVICE = "app.agents.tools.account_tools"


def _config(**configurable: object) -> RunnableConfig:
    return RunnableConfig(configurable={"user_id": "u1", **configurable})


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


async def test_a_tool_grant_passes_the_tool_through_and_names_it_as_what_it_covers() -> None:
    granted = hil_models.StandingPermission(
        id="sp_2",
        scope=hil_constants.PermissionScope.APP,
        tool="GMAIL_SEND_DRAFT",
        grant="never ask me before sending drafts",
    )
    grant = AsyncMock(return_value=granted)
    with patch(f"{SERVICE}.grant_permission", new=grant):
        reply = await account_tools.grant_standing_permission.ainvoke(
            {
                "scope": "app",
                "grant": "never ask me before sending drafts",
                "tool": "GMAIL_SEND_DRAFT",
            },
            config=_config(),
        )

    assert grant.await_args.kwargs["tool"] == "GMAIL_SEND_DRAFT"
    assert reply == hil_constants.STANDING_PERMISSION_SAVED.format(
        id="sp_2", covers="GMAIL_SEND_DRAFT", where="everywhere in GAIA"
    )
    assert "'ask me again'" in reply


@pytest.mark.parametrize(
    ("configurable", "scope"),
    [
        ({"active_todo_id": "todo-inbox"}, hil_constants.PermissionScope.TASK),
        ({}, hil_constants.PermissionScope.APP),
    ],
)
async def test_an_unscoped_grant_reaches_the_runs_task_else_every_run(
    configurable: dict[str, object], scope: hil_constants.PermissionScope
) -> None:
    grant = AsyncMock(return_value=_granted(hil_constants.PermissionScope.APP, None))
    with patch(f"{SERVICE}.grant_permission", new=grant):
        await account_tools.grant_standing_permission.ainvoke(
            {"grant": "stop asking permission for gmail drafts", "integration": "gmail"},
            config=_config(**configurable),
        )

    assert grant.await_args.kwargs["scope"] is scope


async def test_an_integration_grant_names_the_integration_as_what_it_covers() -> None:
    grant = AsyncMock(return_value=_granted(hil_constants.PermissionScope.APP, None))
    with patch(f"{SERVICE}.grant_permission", new=grant):
        reply = await account_tools.grant_standing_permission.ainvoke(
            {"scope": "app", "grant": "never ask me for gmail", "integration": "gmail"},
            config=_config(),
        )

    assert reply.startswith("Standing permission sp_1 saved: gmail runs without asking ")


async def test_a_grant_without_a_signed_in_user_is_refused() -> None:
    grant = AsyncMock()
    with patch(f"{SERVICE}.grant_permission", new=grant):
        reply = await account_tools.grant_standing_permission.ainvoke(
            {"scope": "app", "grant": "never ask me for gmail", "integration": "gmail"},
            config=RunnableConfig(configurable={}),
        )

    assert reply == "Error: user authentication required."
    grant.assert_not_awaited()


async def test_a_revoke_without_a_signed_in_user_is_refused() -> None:
    revoke = AsyncMock()
    with patch(f"{SERVICE}.revoke_permission", new=revoke):
        reply = await account_tools.revoke_standing_permission.ainvoke(
            {"permission_id": "sp_1"}, config=RunnableConfig(configurable={})
        )

    assert reply == "Error: user authentication required."
    revoke.assert_not_awaited()


async def test_a_revoke_confirms_with_the_permission_id() -> None:
    with patch(f"{SERVICE}.revoke_permission", new=AsyncMock()):
        reply = await account_tools.revoke_standing_permission.ainvoke(
            {"permission_id": "sp_1"}, config=_config()
        )

    assert reply == "Standing permission sp_1 removed."


async def test_a_refused_revoke_tells_the_agent_why() -> None:
    refused = AsyncMock(side_effect=AppError(message="No standing permission sp_9"))
    with patch(f"{SERVICE}.revoke_permission", new=refused):
        reply = await account_tools.revoke_standing_permission.ainvoke(
            {"permission_id": "sp_9"}, config=_config()
        )

    assert reply == "Error: No standing permission sp_9"
