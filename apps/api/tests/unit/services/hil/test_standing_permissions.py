"""Standing permissions: the user's own grant to run calls without asking, task-wide or app-wide."""

from unittest.mock import AsyncMock, patch

from pydantic import ValidationError
import pytest

from app.constants import hil as hil_constants
from app.models import hil_models
from app.services.hil import standing_permissions
from app.utils.errors import AppError

pytestmark = pytest.mark.unit

MODULE = "app.services.hil.standing_permissions"
USER = "u1"
TASK = hil_constants.PermissionScope.TASK
APP = hil_constants.PermissionScope.APP


def _permission(**overrides: object) -> hil_models.StandingPermission:
    fields: dict[str, object] = {
        "id": "sp_1",
        "scope": TASK,
        "todo_id": "todo-outreach",
        "integration": "gmail",
        "grant": "for outreach you don't ask, just send",
        **overrides,
    }
    return hil_models.StandingPermission.model_validate(fields)


class TestAPermissionReachesExactlyOnePlace:
    def test_a_task_permission_without_its_task_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="names its todo"):
            _permission(todo_id=None)

    def test_an_app_permission_naming_a_task_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="names its todo"):
            _permission(scope=APP)

    def test_it_names_one_tool_or_one_integration_never_both(self) -> None:
        with pytest.raises(ValidationError, match="exactly one"):
            _permission(tool="GMAIL_SEND_DRAFT")
        with pytest.raises(ValidationError, match="exactly one"):
            _permission(integration=None)


class TestWhichPermissionsReachACall:
    def _reach(
        self,
        *permissions: hil_models.StandingPermission,
        todo: str | None,
        tool: str = "GMAIL_SEND_DRAFT",
    ) -> list[str]:
        found = standing_permissions.applicable_permissions(
            list(permissions), tool_name=tool, integration="gmail", active_todo_id=todo
        )
        return [p.id for p in found]

    def test_a_task_permission_reaches_only_runs_of_its_own_task(self) -> None:
        task = _permission()

        assert self._reach(task, todo="todo-outreach") == ["sp_1"]
        assert self._reach(task, todo="todo-other") == []
        assert self._reach(task, todo=None) == []

    def test_an_app_permission_reaches_every_run(self) -> None:
        app = _permission(scope=APP, todo_id=None)

        assert self._reach(app, todo=None) == ["sp_1"]
        assert self._reach(app, todo="todo-other") == ["sp_1"]

    def test_a_permission_reaches_only_its_own_tool_or_integration(self) -> None:
        one_tool = _permission(id="sp_tool", integration=None, tool="GMAIL_SEND_DRAFT")
        notion = _permission(id="sp_notion", integration="notion")

        assert self._reach(one_tool, notion, todo="todo-outreach") == ["sp_tool"]
        assert self._reach(one_tool, todo="todo-outreach", tool="GMAIL_DELETE_THREAD") == []

    def test_no_permission_reaches_a_tool_that_always_asks(self) -> None:
        app = _permission(scope=APP, todo_id=None, integration=None, tool="set_approval_rule")

        assert self._reach(app, todo=None, tool="set_approval_rule") == []


class TestGranting:
    async def test_a_task_grant_takes_its_task_from_the_run(self) -> None:
        with (
            patch(f"{MODULE}.user_repository.add_standing_permission", new=AsyncMock()) as add,
            patch(f"{MODULE}._require_known_target", new=AsyncMock()),
        ):
            granted = await standing_permissions.grant_standing_permission(
                USER,
                scope=TASK,
                grant="for outreach you don't ask, just send",
                integration="gmail",
                active_todo_id="todo-outreach",
            )

        stored = add.await_args.args[1]
        assert add.await_args.args[0] == USER
        assert (stored.scope, stored.todo_id, stored.integration) == (
            TASK,
            "todo-outreach",
            "gmail",
        )
        assert stored.id.startswith("sp_") and stored == granted

    async def test_a_task_grant_outside_any_task_is_refused(self) -> None:
        with (
            patch(f"{MODULE}.user_repository.add_standing_permission", new=AsyncMock()) as add,
            patch(f"{MODULE}._require_known_target", new=AsyncMock()),
            pytest.raises(AppError, match="inside a task"),
        ):
            await standing_permissions.grant_standing_permission(
                USER, scope=TASK, grant="just send", integration="gmail", active_todo_id=None
            )
        add.assert_not_awaited()

    async def test_an_app_grant_never_carries_the_runs_task(self) -> None:
        with (
            patch(f"{MODULE}.user_repository.add_standing_permission", new=AsyncMock()) as add,
            patch(f"{MODULE}._require_known_target", new=AsyncMock()),
        ):
            await standing_permissions.grant_standing_permission(
                USER,
                scope=APP,
                grant="never ask me for notion",
                integration="notion",
                active_todo_id="todo-outreach",
            )

        assert add.await_args.args[1].todo_id is None

    async def test_a_grant_for_a_tool_that_always_asks_is_refused(self) -> None:
        with (
            patch(f"{MODULE}.user_repository.add_standing_permission", new=AsyncMock()) as add,
            pytest.raises(AppError, match="always asks"),
        ):
            await standing_permissions.grant_standing_permission(
                USER,
                scope=APP,
                grant="just do it",
                tool="update_user_instructions",
                active_todo_id=None,
            )
        add.assert_not_awaited()


class TestRevoking:
    async def test_revoking_removes_that_permission(self) -> None:
        with patch(
            f"{MODULE}.user_repository.remove_standing_permission", new=AsyncMock(return_value=True)
        ) as remove:
            await standing_permissions.revoke_standing_permission(USER, "sp_1")

        remove.assert_awaited_once_with(USER, "sp_1")

    async def test_revoking_one_that_does_not_exist_says_so(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.remove_standing_permission",
                new=AsyncMock(return_value=False),
            ),
            pytest.raises(AppError, match="sp_9"),
        ):
            await standing_permissions.revoke_standing_permission(USER, "sp_9")
