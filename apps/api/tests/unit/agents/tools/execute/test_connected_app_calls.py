"""An outside app's calls through dispatch: its idempotency keys, what it is told, and what GAIA's callers keep."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field
import pytest

from app.agents.tools.execute.dispatch import (
    ToolExecutionResult,
    ToolSpace,
    dispatch_config_for,
    dispatch_tool,
)
from app.agents.tools.execute.resolver import ResolvedTool
from app.models.execute_models import (
    AllowedEffect,
    ApprovalLink,
    ConnectedApp,
    DispatchError,
    DispatchErrorKind,
    Exposure,
)
from app.services.hil.connected_app import AppPending
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import ToolExecuteFailed

MODULE = "app.agents.tools.execute.dispatch"
pytestmark = pytest.mark.usefixtures("no_stored_home_timezone")

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CLAUDE = ConnectedApp(grant_id="grant-claude", name="Claude")
CURSOR = ConnectedApp(grant_id="grant-cursor", name="Cursor")
INTERNAL = ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL)


def _app_space(app: ConnectedApp = CLAUDE) -> ToolSpace:
    return ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.EXTERNAL, app=app)


class _CreateTodoArgs(BaseModel):
    title: str = Field(min_length=1)


def _tool() -> MagicMock:
    tool = MagicMock()
    tool.name = "create_todo"
    tool.tool_call_schema = _CreateTodoArgs
    tool.get_input_schema = MagicMock(return_value=_CreateTodoArgs)
    tool.ainvoke = AsyncMock(return_value={"id": "todo-1"})
    return tool


@pytest.fixture
def todo_tool() -> Iterator[MagicMock]:
    """Resolve create_todo to a recorded tool an outside app may call."""
    tool = _tool()
    resolved = ResolvedTool(tool.name, tool, is_integration=False, exposed=True)
    with (
        patch(f"{MODULE}.resolve_tool", AsyncMock(return_value=resolved)),
        patch(f"{MODULE}.capture"),
        patch(
            "app.agents.tools.execute.account_choice.get_account_record",
            AsyncMock(return_value=None),
        ),
    ):
        yield tool


@pytest.fixture
def verdict() -> Iterator[AsyncMock]:
    """Stand in for the user's approval of an outside app's call; None lets it run now."""
    with patch(
        "app.services.hil.connected_app.app_call_verdict", AsyncMock(return_value=None)
    ) as decided:
        yield decided


async def _call(
    space: ToolSpace, *, key: str | None = None, data: dict[str, object] | None = None
) -> ToolExecutionResult:
    return await dispatch_tool(
        user_id=USER_ID,
        tool_name="create_todo",
        data={"title": "Buy milk"} if data is None else data,
        config=await dispatch_config_for(USER_ID, idempotency_key=key),
        space=space,
    )


async def _ask_turn_call(
    config: RunnableConfig, tool_name: str = "create_todo"
) -> ToolExecutionResult:
    """Dispatch as GAIA's run in a conversation an app's ask opened: in the app's space."""
    return await dispatch_tool(
        user_id=USER_ID,
        tool_name=tool_name,
        data={"title": "Buy milk"},
        config=config,
        space=_app_space(),
    )


async def test_an_unknown_tool_in_an_apps_ask_points_gaias_run_at_retrieve_tools() -> None:
    config = await dispatch_config_for(USER_ID)
    config["configurable"]["conversation_id"] = "conv-ask"
    with patch(f"{MODULE}.resolve_tool", AsyncMock(return_value=None)), patch(f"{MODULE}.capture"):
        result = await _ask_turn_call(config, "no_such_tool")

    assert result.error is not None
    assert "retrieve_tools(query=...)" in result.error.hint


@pytest.mark.usefixtures("fake_redis", "verdict")
class TestAnIdempotencyKey:
    async def test_a_retry_under_the_same_key_returns_the_first_result_and_runs_once(
        self, todo_tool: MagicMock
    ) -> None:
        first = await _call(_app_space(), key="k-1")
        retried = await _call(_app_space(), key="k-1")

        todo_tool.ainvoke.assert_awaited_once()
        assert retried == first
        assert retried.output == {"id": "todo-1"}

    async def test_another_key_runs_again(self, todo_tool: MagicMock) -> None:
        await _call(_app_space(), key="k-1")
        await _call(_app_space(), key="k-2")

        assert todo_tool.ainvoke.await_count == 2

    async def test_another_app_using_the_same_key_runs_its_own_call(
        self, todo_tool: MagicMock
    ) -> None:
        await _call(_app_space(CLAUDE), key="k-1")
        await _call(_app_space(CURSOR), key="k-1")

        assert todo_tool.ainvoke.await_count == 2

    async def test_another_user_of_the_same_app_under_the_same_key_runs_their_own_call(
        self, todo_tool: MagicMock
    ) -> None:
        other_user = "6812f0b3c9a14e2b7d5a91dd"
        await _call(_app_space(), key="k-1")
        await dispatch_tool(
            user_id=other_user,
            tool_name="create_todo",
            data={"title": "Buy milk"},
            config=await dispatch_config_for(other_user, idempotency_key="k-1"),
            space=_app_space(),
        )

        assert todo_tool.ainvoke.await_count == 2

    async def test_calls_without_a_key_each_run(self, todo_tool: MagicMock) -> None:
        await _call(_app_space())
        await _call(_app_space())

        assert todo_tool.ainvoke.await_count == 2

    async def test_a_key_still_running_is_reported_unknown_and_not_run_again(
        self, todo_tool: MagicMock
    ) -> None:
        retried: list[ToolExecutionResult] = []

        async def retry_while_running(*_: object, **__: object) -> dict[str, str]:
            retried.append(await _call(_app_space(), key="k-1"))
            return {"id": "todo-1"}

        todo_tool.ainvoke.side_effect = retry_while_running
        await _call(_app_space(), key="k-1")

        todo_tool.ainvoke.assert_awaited_once()
        assert retried[0].error == DispatchError(
            kind=DispatchErrorKind.INTERRUPTED,
            detail=(
                "A call to 'create_todo' under this idempotency key is still running, "
                "or stopped before it returned."
            ),
            hint=(
                "It may or may not have taken effect. Check its effect with a read before "
                "running it again: an identical retry can duplicate it."
            ),
        )

    async def test_a_key_whose_run_timed_out_is_reported_unknown_and_not_run_again(
        self, todo_tool: MagicMock
    ) -> None:
        with patch(f"{MODULE}.invoke_tool", AsyncMock(side_effect=TimeoutError)):
            await _call(_app_space(), key="k-1")

        retried = await _call(_app_space(), key="k-1")

        todo_tool.ainvoke.assert_not_awaited()
        assert retried.error is not None
        assert retried.error.kind is DispatchErrorKind.INTERRUPTED

    async def test_a_key_whose_tool_raised_is_given_back_so_the_retry_runs(
        self, todo_tool: MagicMock
    ) -> None:
        with patch(f"{MODULE}.invoke_tool", AsyncMock(side_effect=RuntimeError("crashed"))):
            with pytest.raises(RuntimeError):
                await _call(_app_space(), key="k-1")

        retried = await _call(_app_space(), key="k-1")

        todo_tool.ainvoke.assert_awaited_once()
        assert retried.output == {"id": "todo-1"}

    async def test_a_key_whose_approval_ask_raised_is_given_back_so_the_retry_runs(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        verdict.side_effect = RuntimeError("the Connected apps chat refused the ask")
        with pytest.raises(RuntimeError):
            await _call(_app_space(), key="k-1")
        verdict.side_effect = None

        retried = await _call(_app_space(), key="k-1")

        todo_tool.ainvoke.assert_awaited_once()
        assert retried.output == {"id": "todo-1"}

    @pytest.mark.parametrize(
        ("data", "account"),
        [
            pytest.param({"title": "Wire the rent"}, None, id="other-args"),
            pytest.param({"title": "Buy milk"}, "work@example.com", id="other-account"),
        ],
    )
    async def test_a_key_reused_for_another_call_is_refused_and_runs_nothing(
        self, todo_tool: MagicMock, data: dict[str, object], account: str | None
    ) -> None:
        await _call(_app_space(), key="k-1")

        reused = await dispatch_tool(
            user_id=USER_ID,
            tool_name="create_todo",
            data=data,
            config=await dispatch_config_for(USER_ID, idempotency_key="k-1"),
            account=account,
            space=_app_space(),
        )

        todo_tool.ainvoke.assert_awaited_once()
        assert reused == ToolExecutionResult(
            ok=False,
            resolved_name="create_todo",
            error=DispatchError(
                kind=DispatchErrorKind.IDEMPOTENCY_KEY_REUSED,
                detail=(
                    "This idempotency key was already used for a different call; "
                    "'create_todo' was not run."
                ),
                hint=(
                    "Use a new idempotency key for each distinct call. Reuse a key only "
                    "to retry the exact same call with the same arguments."
                ),
            ),
        )

    async def test_a_reused_key_is_counted_as_a_failure_for_its_user(
        self, todo_tool: MagicMock
    ) -> None:
        await _call(_app_space(), key="k-1")

        with patch(f"{MODULE}.capture") as captured:
            await _call(_app_space(), key="k-1", data={"title": "Wire the rent"})

        captured.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(
                tool_name="create_todo", reason=str(DispatchErrorKind.IDEMPOTENCY_KEY_REUSED)
            ),
        )

    async def test_a_key_reused_while_its_first_call_runs_is_refused_as_reused(
        self, todo_tool: MagicMock
    ) -> None:
        reused: list[ToolExecutionResult] = []

        async def reuse_while_running(*_: object, **__: object) -> dict[str, str]:
            reused.append(await _call(_app_space(), key="k-1", data={"title": "Wire the rent"}))
            return {"id": "todo-1"}

        todo_tool.ainvoke.side_effect = reuse_while_running
        await _call(_app_space(), key="k-1")

        todo_tool.ainvoke.assert_awaited_once()
        assert reused[0].error is not None
        assert reused[0].error.kind is DispatchErrorKind.IDEMPOTENCY_KEY_REUSED

    async def test_a_key_reused_for_another_call_is_counted_as_the_users_failed_call(
        self, todo_tool: MagicMock
    ) -> None:
        await _call(_app_space(), key="k-1")

        with patch(f"{MODULE}.capture") as captured:
            await _call(_app_space(), key="k-1", data={"title": "Wire the rent"})

        captured.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(tool_name="create_todo", reason="idempotency_key_reused"),
        )

    async def test_a_cut_off_call_in_an_apps_ask_is_reported_to_gaias_run(
        self, todo_tool: MagicMock
    ) -> None:
        config = await dispatch_config_for(USER_ID, idempotency_key="call-1")
        config["configurable"]["conversation_id"] = "conv-ask"
        with patch(f"{MODULE}.invoke_tool", AsyncMock(side_effect=TimeoutError)):
            await _ask_turn_call(config)

        retried = await _ask_turn_call(config)

        assert retried.error is not None
        assert retried.error.detail == (
            "'create_todo' was sent before this run restarted, and its result was lost."
        )

    async def test_gaias_own_off_graph_callers_never_claim_on_a_key(
        self, todo_tool: MagicMock
    ) -> None:
        await _call(INTERNAL, key="k-1")
        await _call(INTERNAL, key="k-1")

        assert todo_tool.ainvoke.await_count == 2


@pytest.mark.usefixtures("fake_redis")
class TestAnApprovalAnswer:
    """What dispatch does with the user's approval of an outside app's call."""

    PENDING = AppPending(
        link=ApprovalLink(approval_id="ap_1", url="https://gaia.test/c/conv-apps"),
        error=DispatchError(kind=DispatchErrorKind.APPROVAL_PENDING, detail="d", hint="h"),
    )

    async def test_a_pending_call_runs_nothing_and_carries_its_link(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        verdict.return_value = self.PENDING

        result = await _call(_app_space())

        todo_tool.ainvoke.assert_not_awaited()
        assert result == ToolExecutionResult(
            ok=False,
            resolved_name="create_todo",
            error=self.PENDING.error,
            approval=self.PENDING.link,
        )

    async def test_a_pending_call_is_counted_as_a_failure_for_its_user(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        verdict.return_value = self.PENDING

        with patch(f"{MODULE}.capture") as captured:
            await _call(_app_space())

        captured.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(
                tool_name="create_todo", reason=str(DispatchErrorKind.APPROVAL_PENDING)
            ),
        )

    async def test_a_pending_call_gives_its_key_back_so_the_retry_after_approval_runs(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        verdict.return_value = self.PENDING
        await _call(_app_space(), key="k-1")
        verdict.return_value = None

        retried = await _call(_app_space(), key="k-1")

        todo_tool.ainvoke.assert_awaited_once()
        assert retried.ok is True

    async def test_an_approved_run_is_kept_under_its_key(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        ran = ToolExecutionResult(
            ok=True,
            resolved_name="create_todo",
            output={"id": "todo-9"},
            account="work@example.com",
        )
        verdict.return_value = ran
        await _call(_app_space(), key="k-1")
        verdict.return_value = self.PENDING

        retried = await _call(_app_space(), key="k-1")

        assert retried == ran
        assert verdict.await_count == 1

    async def test_the_verdict_reads_the_validated_call(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        await _call(_app_space(), data={"title": "Buy milk"})

        [call] = [awaited.args[0] for awaited in verdict.await_args_list]
        assert (call.user_id, call.app, call.args, call.account) == (
            USER_ID,
            CLAUDE,
            {"title": "Buy milk"},
            None,
        )

    async def test_the_verdict_reads_the_call_as_its_schema_parsed_it(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        await _call(_app_space(), data={"title": "Buy milk", "colour": "blue"})

        [call] = [awaited.args[0] for awaited in verdict.await_args_list]
        assert call.args == {"title": "Buy milk"}

    async def test_the_verdict_reads_the_account_and_run_the_app_named(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        config = await dispatch_config_for(USER_ID, idempotency_key="k-1")

        await dispatch_tool(
            user_id=USER_ID,
            tool_name="create_todo",
            data={"title": "Buy milk"},
            config=config,
            account="work@example.com",
            space=_app_space(),
        )

        [call] = [awaited.args[0] for awaited in verdict.await_args_list]
        assert (call.account, call.config) == ("work@example.com", config)

    async def test_a_refused_call_is_reported_and_counted_as_a_failure(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        refusal = DispatchError(kind=DispatchErrorKind.APPROVAL_DENIED, detail="d", hint="h")
        verdict.return_value = refusal

        with patch(f"{MODULE}.capture") as captured:
            result = await _call(_app_space())

        todo_tool.ainvoke.assert_not_awaited()
        assert result == ToolExecutionResult(
            ok=False, resolved_name="create_todo", error=refusal, approval=None
        )
        captured.assert_called_once_with(
            UserId(USER_ID),
            ToolExecuteFailed(
                tool_name="create_todo", reason=str(DispatchErrorKind.APPROVAL_DENIED)
            ),
        )

    async def test_an_outside_apps_call_made_for_no_user_fails_loud(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        with pytest.raises(
            ValueError, match=r"^Only an outside app's call, made for a user, is asked in GAIA\.$"
        ):
            await dispatch_tool(
                user_id=None,
                tool_name="create_todo",
                data={"title": "Buy milk"},
                config=await dispatch_config_for(USER_ID),
                space=_app_space(),
            )

        verdict.assert_not_awaited()
        todo_tool.ainvoke.assert_not_awaited()

    async def test_gaias_own_callers_are_never_asked_here(
        self, todo_tool: MagicMock, verdict: AsyncMock
    ) -> None:
        verdict.return_value = self.PENDING

        result = await _call(INTERNAL)

        verdict.assert_not_awaited()
        assert result.ok is True


class TestWhatACallerIsToldToUse:
    async def test_an_outside_app_is_pointed_at_search_tools_for_an_unknown_name(self) -> None:
        with (
            patch(f"{MODULE}.resolve_tool", AsyncMock(return_value=None)),
            patch(f"{MODULE}.capture"),
        ):
            result = await _call(_app_space())

        assert result.error is not None
        assert result.error.hint == (
            "The name must be an exact tool name. Find tools with search_tools(query=...) "
            "and use the name it returns verbatim."
        )

    async def test_gaias_agent_keeps_retrieve_tools_for_an_unknown_name(self) -> None:
        with (
            patch(f"{MODULE}.resolve_tool", AsyncMock(return_value=None)),
            patch(f"{MODULE}.capture"),
        ):
            result = await _call(INTERNAL)

        assert result.error is not None
        assert result.error.hint == (
            "The name must be an exact tool name. Discover tools with "
            "retrieve_tools(query=...) and use the name it returns verbatim."
        )

    @pytest.mark.parametrize(
        ("space", "source"),
        [
            pytest.param(_app_space(), "get_tool_schema", id="outside-app"),
            pytest.param(INTERNAL, "retrieve_tools", id="gaia"),
        ],
    )
    async def test_invalid_data_names_where_the_schema_is_read(
        self, todo_tool: MagicMock, space: ToolSpace, source: str
    ) -> None:
        result = await _call(space, data={"title": ""})

        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.INVALID_ARGS
        assert result.error.hint == (
            f"Fix `data` to match the create_todo schema shown by {source}, then retry."
        )


@pytest.mark.parametrize(
    ("exposure", "app"),
    [
        pytest.param(Exposure.EXTERNAL, None, id="outside-app-without-its-app"),
        pytest.param(Exposure.INTERNAL, CLAUDE, id="gaia-naming-an-app"),
    ],
)
def test_only_an_outside_apps_space_names_its_app(
    exposure: Exposure, app: ConnectedApp | None
) -> None:
    with pytest.raises(ValueError, match="outside app"):
        ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=exposure, app=app)
