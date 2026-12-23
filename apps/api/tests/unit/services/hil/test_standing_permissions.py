"""Standing permissions: the user's own grant to run calls without asking, task-wide or app-wide."""

import re
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError
import pytest

from app.constants import hil as hil_constants
from app.models import hil_models
from app.services.hil import standing_permissions
from app.utils.errors import AppError
from tests.helpers import last_await

pytestmark = pytest.mark.unit

MODULE = "app.services.hil.standing_permissions"
USER = "u1"
TASK = hil_constants.PermissionScope.TASK
APP = hil_constants.PermissionScope.APP


async def _stored(
    _user_id: str, permission: hil_models.StandingPermission
) -> hil_models.StandingPermission:
    """Hold the permission as given, as the repository does when none with its reach is held."""
    return permission


def _permission(**overrides: object) -> hil_models.StandingPermission:
    fields: dict[str, object] = {
        "id": "sp_1",
        "scope": TASK,
        "task_id": "task-outreach",
        "integration": "gmail",
        "grant": "for outreach you don't ask, just send",
        **overrides,
    }
    return hil_models.StandingPermission.model_validate(fields)


class TestAPermissionReachesExactlyOnePlace:
    TASK_MESSAGE = "Value error, a task permission names its task, and only a task permission does"
    TARGET_MESSAGE = "Value error, a permission names exactly one of integration or tool"

    def _refusal(self, **overrides: object) -> str:
        with pytest.raises(ValidationError) as refused:
            _permission(**overrides)
        (error,) = refused.value.errors()
        return error["msg"]

    def test_a_task_permission_without_its_task_is_refused(self) -> None:
        assert self._refusal(task_id=None) == self.TASK_MESSAGE

    def test_an_app_permission_naming_a_task_is_refused(self) -> None:
        assert self._refusal(scope=APP) == self.TASK_MESSAGE

    def test_it_names_one_tool_or_one_integration_never_both(self) -> None:
        assert self._refusal(tool="GMAIL_SEND_DRAFT") == self.TARGET_MESSAGE
        assert self._refusal(integration=None) == self.TARGET_MESSAGE


class TestWhichPermissionsReachACall:
    def _reach(
        self,
        *permissions: hil_models.StandingPermission,
        of_task: str | None,
        tool: str = "GMAIL_SEND_DRAFT",
    ) -> list[str]:
        found = standing_permissions.applicable_permissions(
            list(permissions), tool_name=tool, integration="gmail", active_task_id=of_task
        )
        return [p.id for p in found]

    def test_a_task_permission_reaches_only_runs_of_its_own_task(self) -> None:
        task = _permission()

        assert self._reach(task, of_task="task-outreach") == ["sp_1"]
        assert self._reach(task, of_task="task-other") == []
        assert self._reach(task, of_task=None) == []

    def test_an_app_permission_reaches_every_run(self) -> None:
        app = _permission(scope=APP, task_id=None)

        assert self._reach(app, of_task=None) == ["sp_1"]
        assert self._reach(app, of_task="task-other") == ["sp_1"]

    def test_a_permission_reaches_only_its_own_tool_or_integration(self) -> None:
        one_tool = _permission(id="sp_tool", integration=None, tool="GMAIL_SEND_DRAFT")
        notion = _permission(id="sp_notion", integration="notion")

        assert self._reach(one_tool, notion, of_task="task-outreach") == ["sp_tool"]
        assert self._reach(one_tool, of_task="task-outreach", tool="GMAIL_DELETE_THREAD") == []

    def test_no_permission_reaches_a_tool_that_always_asks(self) -> None:
        app = _permission(scope=APP, task_id=None, integration=None, tool="set_approval_rule")

        assert self._reach(app, of_task=None, tool="set_approval_rule") == []


class TestWhatTheJudgeReadsOfAReachingPermission:
    def test_it_reads_the_scope_and_the_words_of_each_permission_that_reaches(self) -> None:
        reaching = standing_permissions.permissions_reaching(
            [_permission(), _permission(id="sp_2", scope=APP, task_id=None, grant="never ask")],
            tool_name="GMAIL_SEND_DRAFT",
            integration="gmail",
            active_task_id="task-outreach",
        )

        assert [(p.scope, p.grant) for p in reaching] == [
            (TASK, "for outreach you don't ask, just send"),
            (APP, "never ask"),
        ]

    def test_it_matches_the_call_and_run_it_is_given(self) -> None:
        def reach(
            *, tool: str = "GMAIL_X", integration: str = "gmail", of_task: str = "task-outreach"
        ) -> tuple[object, ...]:
            return standing_permissions.permissions_reaching(
                [_permission()], tool_name=tool, integration=integration, active_task_id=of_task
            )

        assert reach()
        assert not reach(integration="notion")
        assert not reach(of_task="task-other")
        assert not reach(tool="set_approval_rule")


class TestGranting:
    async def test_a_task_grant_takes_its_task_from_the_run(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ) as add,
            patch(f"{MODULE}._require_known_target", new=AsyncMock()),
        ):
            granted = await standing_permissions.grant_standing_permission(
                USER,
                scope=TASK,
                grant="for outreach you don't ask, just send",
                integration="gmail",
                active_task_id="task-outreach",
            )

        stored = last_await(add).args[1]
        assert last_await(add).args[0] == USER
        assert (stored.scope, stored.task_id, stored.integration) == (
            TASK,
            "task-outreach",
            "gmail",
        )
        assert stored.id.startswith("sp_") and stored == granted

    async def test_a_task_grant_outside_any_task_is_refused(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ) as add,
            patch(f"{MODULE}._require_known_target", new=AsyncMock()),
            pytest.raises(AppError, match="inside a task"),
        ):
            await standing_permissions.grant_standing_permission(
                USER, scope=TASK, grant="just send", integration="gmail", active_task_id=None
            )
        add.assert_not_awaited()

    async def test_an_app_grant_never_carries_the_runs_task(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ) as add,
            patch(f"{MODULE}._require_known_target", new=AsyncMock()),
        ):
            await standing_permissions.grant_standing_permission(
                USER,
                scope=APP,
                grant="never ask me for notion",
                integration="notion",
                active_task_id="task-outreach",
            )

        assert last_await(add).args[1].task_id is None

    async def test_a_grant_for_a_tool_that_always_asks_is_refused(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ) as add,
            pytest.raises(AppError, match="always asks"),
        ):
            await standing_permissions.grant_standing_permission(
                USER,
                scope=APP,
                grant="just do it",
                tool="update_user_instructions",
                active_task_id=None,
            )
        add.assert_not_awaited()


class TestRevoking:
    async def test_revoking_removes_that_permission(self) -> None:
        with patch(
            f"{MODULE}.user_repository.remove_standing_permission",
            new=AsyncMock(return_value=_permission(scope=APP, task_id=None)),
        ) as remove:
            await standing_permissions.revoke_standing_permission(USER, "sp_1")

        remove.assert_awaited_once_with(USER, "sp_1")

    async def test_revoking_one_that_does_not_exist_says_so(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.remove_standing_permission",
                new=AsyncMock(return_value=None),
            ),
            pytest.raises(AppError, match="sp_9"),
        ):
            await standing_permissions.revoke_standing_permission(USER, "sp_9")


class TestARefusedGrantIsAnAppError:
    """The tool turns an AppError into a refusal the agent reads; anything else would crash it."""

    @pytest.mark.parametrize(("integration", "tool"), [(None, None), ("gmail", "GMAIL_SEND_DRAFT")])
    async def test_naming_no_target_or_both_is_refused(
        self, integration: str | None, tool: str | None
    ) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ) as add,
            pytest.raises(AppError, match="exactly one"),
        ):
            await standing_permissions.grant_standing_permission(
                USER,
                scope=APP,
                grant="just send",
                integration=integration,
                tool=tool,
                active_task_id=None,
            )
        add.assert_not_awaited()

    async def test_a_blank_grant_is_refused(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ) as add,
            pytest.raises(AppError, match="user's own words"),
        ):
            await standing_permissions.grant_standing_permission(
                USER, scope=APP, grant="   ", integration="gmail", active_task_id=None
            )
        add.assert_not_awaited()


class TestEveryChangeIsAudited:
    async def test_a_grant_is_audited_with_its_scope_never_its_words(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ),
            patch(f"{MODULE}._require_known_target", new=AsyncMock()),
            patch(f"{MODULE}.log") as log,
        ):
            granted = await standing_permissions.grant_standing_permission(
                USER,
                scope=TASK,
                grant="for outreach just send",
                integration="gmail",
                active_task_id="task-outreach",
            )

        log.audit.assert_called_once_with(
            "standing permission granted",
            actor=USER,
            permission_id=granted.id,
            scope="task",
            task_id="task-outreach",
            target="gmail",
        )

    async def test_a_revoke_is_audited(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.remove_standing_permission",
                new=AsyncMock(return_value=_permission(scope=APP, task_id=None)),
            ),
            patch(f"{MODULE}.log") as log,
        ):
            await standing_permissions.revoke_standing_permission(USER, "sp_1")

        log.audit.assert_called_once_with(
            "standing permission revoked", actor=USER, permission_id="sp_1", scope="app"
        )

    async def test_a_revoke_that_removed_nothing_is_not_audited(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.remove_standing_permission",
                new=AsyncMock(return_value=None),
            ),
            patch(f"{MODULE}.log") as log,
            pytest.raises(AppError),
        ):
            await standing_permissions.revoke_standing_permission(USER, "sp_9")

        log.audit.assert_not_called()


class TestARefusalSaysExactlyWhatToDo:
    """The agent reads message, why and fix verbatim and the API maps status_code, so each is pinned."""

    async def _refusal(
        self,
        *,
        scope: hil_constants.PermissionScope = APP,
        grant: str = "just send",
        integration: str | None = "gmail",
        tool: str | None = None,
    ) -> AppError:
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ),
            patch(f"{MODULE}._require_known_target", new=AsyncMock()),
            pytest.raises(AppError) as refused,
        ):
            await standing_permissions.grant_standing_permission(
                USER,
                scope=scope,
                grant=grant,
                integration=integration,
                tool=tool,
                active_task_id=None,
            )
        return refused.value

    async def test_naming_no_single_target_is_refused_with_its_fix(self) -> None:
        refused = await self._refusal(integration=None)

        assert refused == AppError(
            message="A permission names exactly one of integration or tool",
            fix="Pass integration (e.g. 'gmail') for all its tools, or tool for one",
            status_code=400,
        )

    async def test_a_blank_grant_is_refused_with_its_fix(self) -> None:
        refused = await self._refusal(grant=" ")

        assert refused == AppError(
            message="A permission keeps the user's own words, and none were given",
            fix="Pass the user's words granting it, verbatim",
            status_code=400,
        )

    async def test_a_tool_that_always_asks_is_refused_with_its_reason(self) -> None:
        refused = await self._refusal(integration=None, tool="update_user_instructions")

        assert refused == AppError(
            message="update_user_instructions always asks; no permission can change that",
            why="it changes the user's account or rules, so it always needs their yes",
            status_code=400,
        )

    async def test_a_task_grant_outside_a_task_is_refused_with_its_fix(self) -> None:
        refused = await self._refusal(scope=TASK)

        assert refused == AppError(
            message="A task permission can only be granted inside a task",
            fix="Grant it from the task's own run, or ask whether they mean everywhere",
            status_code=400,
        )

    async def test_revoking_an_unknown_id_is_a_404(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.remove_standing_permission",
                new=AsyncMock(return_value=None),
            ),
            pytest.raises(AppError) as refused,
        ):
            await standing_permissions.revoke_standing_permission(USER, "sp_9")

        assert refused.value == AppError(message="No standing permission sp_9", status_code=404)


class TestWhatAGrantStores:
    async def _grant(
        self, *, integration: str | None = None, tool: str | None = None
    ) -> tuple[hil_models.StandingPermission, AsyncMock]:
        known = AsyncMock()
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ),
            patch(f"{MODULE}._require_known_target", new=known),
        ):
            granted = await standing_permissions.grant_standing_permission(
                USER,
                scope=APP,
                grant="just send",
                integration=integration,
                tool=tool,
                active_task_id=None,
            )
        return granted, known

    async def test_an_integration_grant_checks_that_integration_and_stores_it(self) -> None:
        granted, known = await self._grant(integration="gmail")

        known.assert_awaited_once_with("gmail", None)
        assert (granted.integration, granted.tool) == ("gmail", None)

    async def test_a_tool_grant_checks_that_tool_and_stores_it(self) -> None:
        granted, known = await self._grant(tool="GMAIL_SEND_DRAFT")

        known.assert_awaited_once_with(None, "GMAIL_SEND_DRAFT")
        assert (granted.integration, granted.tool) == (None, "GMAIL_SEND_DRAFT")

    async def test_the_id_is_sp_and_twelve_hex_characters(self) -> None:
        granted, _known = await self._grant(integration="gmail")

        assert re.fullmatch(r"sp_[0-9a-f]{12}", granted.id)


class TestAGrantStoresTheIntegrationIdTheGateCompares:
    """The gate matches the canonical lowercase id, so a differently-cased grant must be stored as it."""

    async def test_a_cased_integration_is_stored_canonical_and_reaches_the_gate(self) -> None:
        tools = AsyncMock(return_value=["a gmail tool"])
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ),
            patch(f"{MODULE}.get_integration_tool_list", new=tools),
        ):
            granted = await standing_permissions.grant_standing_permission(
                USER, scope=APP, grant="just send", integration="GMAIL", active_task_id=None
            )

        tools.assert_awaited_once_with("gmail")
        assert granted.integration == "gmail"
        reaching = standing_permissions.permissions_reaching(
            [granted], tool_name="GMAIL_SEND_DRAFT", integration="gmail", active_task_id=None
        )
        assert [p.grant for p in reaching] == ["just send"]

    async def test_an_integration_that_resolves_to_nothing_is_refused(self) -> None:
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ) as add,
            patch(f"{MODULE}.get_integration_tool_list", new=AsyncMock(return_value=[])),
            pytest.raises(AppError, match="No tools found for integration"),
        ):
            await standing_permissions.grant_standing_permission(
                USER, scope=APP, grant="just send", integration="NOPE", active_task_id=None
            )
        add.assert_not_awaited()


class TestAToolIsKnownToTheCatalogToo:
    """The registry only knows tools whose subagent loaded in this process; the catalog knows them all."""

    async def _grant(self, tool: str) -> hil_models.StandingPermission:
        registry = AsyncMock()
        registry.get_tool_meta = lambda _name: None
        with (
            patch(
                f"{MODULE}.user_repository.add_standing_permission",
                new=AsyncMock(side_effect=_stored),
            ),
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
        ):
            return await standing_permissions.grant_standing_permission(
                USER, scope=APP, grant="just send", tool=tool, active_task_id=None
            )

    async def test_a_catalogued_tool_the_registry_has_not_loaded_is_accepted(self) -> None:
        granted = await self._grant("GMAIL_SEND_DRAFT")

        assert granted.tool == "GMAIL_SEND_DRAFT"

    async def test_a_tool_no_one_knows_is_refused(self) -> None:
        with pytest.raises(AppError, match="Unknown tool"):
            await self._grant("NOPE_DO_THING")


class TestARefusedTargetTellsTheAgentWhatToDo:
    async def test_an_unknown_integration_is_a_404_that_says_where_ids_come_from(self) -> None:
        with (
            patch(f"{MODULE}.get_integration_tool_list", new=AsyncMock(return_value=[])),
            pytest.raises(AppError) as refused,
        ):
            await standing_permissions.grant_standing_permission(
                USER, scope=APP, grant="just send", integration="nope", active_task_id=None
            )

        assert refused.value.status_code == 404
        assert refused.value.fix == (
            "Use the integration's id as listed in the user's connected integrations"
        )

    async def test_an_unknown_tool_is_a_404_and_the_registry_is_asked_about_that_tool(self) -> None:
        asked: list[str] = []
        registry = AsyncMock()
        registry.get_tool_meta = lambda name: asked.append(name)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            pytest.raises(AppError) as refused,
        ):
            await standing_permissions.grant_standing_permission(
                USER, scope=APP, grant="just send", tool="NOPE_DO_THING", active_task_id=None
            )

        assert refused.value.status_code == 404
        assert asked == ["NOPE_DO_THING"]
