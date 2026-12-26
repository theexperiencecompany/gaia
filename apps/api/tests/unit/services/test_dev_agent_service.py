"""A direct dev run that parks on a HIL approval must fail loud, not answer empty.

When a run pauses, SubagentOutcome.text is "" — returning it would present
an empty string as the agent's answer. A direct run has no approval channel to
resume on, so the only honest outcome is an error naming that.
"""

from collections.abc import Generator
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest

from app.agents.core.subagents.subagent_runner import SubagentOutcome
from app.agents.llm.lane import AgentRole, dev_option_for
from app.config.settings import settings
from app.constants.llm import DEV_MODEL_OPTIONS
from app.helpers.agent_helpers import AgentIdentity, AgentLane, AgentTurn
from app.models.user_models import OnboardingPreferences, OnboardingSubdocument
from app.schemas.dev_schemas import DevAgentRunResponse
from app.services.dev_agent_service import (
    _dev_base_configurable,
    run_executor_direct,
)
from app.utils.errors import AppError

MODULE = "app.services.dev_agent_service"


class TestTheParentConfigurableADirectRunBuilds:
    """A direct run is top-level, so it has to resolve its own lane.

    It resolved none at all before, which is why the dev harness quietly ran a
    different model than real chat — the one thing the harness exists to be
    faithful about.
    """

    async def _build(self, conversation_id: str | None) -> tuple[AsyncMock, str, str]:
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "t"}})
        with (
            patch(f"{MODULE}.require_dev_user", AsyncMock(return_value=_dev_user_doc())),
            patch(f"{MODULE}.build_agent_config", build_config),
        ):
            _, user_id, cid = await _dev_base_configurable(
                "dev@gaia.local", conversation_id, "executor_agent"
            )
        return build_config, user_id, cid

    async def test_it_resolves_a_lane_as_the_executor_tier(self) -> None:
        build_config, _, cid = await self._build("conv-1")

        assert build_config.call_args.kwargs == {
            "identity": AgentIdentity(
                conversation_id=cid,
                user={"user_id": "u1", "email": "dev@gaia.local", "name": "Dev"},
                agent_name="executor_agent",
            ),
            # No model key passed, so the lane resolves the env DEV_DEFAULT_MODEL
            # pin — the same one real chat runs — rather than leaving it None and
            # silently falling to the plan-resolved lane.
            "lane": AgentLane(
                role=AgentRole.EXECUTOR,
                dev_option=dev_option_for(None, use_defaults=True),
            ),
            "turn": AgentTurn(
                user_preferences=None,
                writing_style=None,
                stream_id=build_config.call_args.kwargs["turn"].stream_id,
            ),
        }

    async def test_a_passed_conversation_id_is_reused_so_turns_share_a_thread(self) -> None:
        _, _, cid = await self._build("conv-1")

        assert cid == "conv-1"

    async def test_a_missing_conversation_id_is_minted(self) -> None:
        _, _, cid = await self._build(None)

        assert cid and cid != "conv-1"


async def test_the_dev_users_onboarding_data_reaches_the_configurable() -> None:
    """_dev_base_configurable must thread onboarding into build_agent_config like comms does, not leave a direct run blind to it."""
    # name is MagicMock's own constructor argument, so it is set afterwards.
    user_doc = MagicMock(
        id="dev-user-1",
        email="dev@gaia.local",
        onboarding=OnboardingSubdocument(
            preferences=OnboardingPreferences(profession="engineer"),
            writing_style={"summary": "terse"},
        ),
    )
    user_doc.name = "Dev User"
    with patch(f"{MODULE}.require_dev_user", AsyncMock(return_value=user_doc)):
        configurable, user_id, _ = await _dev_base_configurable("dev@gaia.local", None, "executor")

    assert user_id == "dev-user-1"
    assert configurable["user_preferences"] == {"profession": "engineer"}
    assert configurable["writing_style"] == {"summary": "terse"}


async def test_a_direct_run_carries_the_stream_identity_the_approval_gate_requires() -> None:
    user_doc = MagicMock(id="dev-user-1", email="dev@gaia.local", onboarding=None)
    user_doc.name = "Dev User"
    with patch(f"{MODULE}.require_dev_user", AsyncMock(return_value=user_doc)):
        configurable, _, cid = await _dev_base_configurable("dev@gaia.local", None, "executor")
        again, _, _ = await _dev_base_configurable("dev@gaia.local", None, "executor")

    # Each run streams on its own id, as a chat turn does.
    assert UUID(str(configurable.get("stream_id"))) != UUID(str(again.get("stream_id")))
    assert (configurable.get("user_id"), configurable.get("conversation_id")) == ("dev-user-1", cid)


def _dev_user_doc() -> MagicMock:
    # onboarding=None explicitly: a bare MagicMock attribute is truthy, unlike a never-onboarded user's.
    user_doc = MagicMock(id="u1", email="dev@gaia.local", onboarding=None)
    user_doc.name = "Dev"
    return user_doc


PARENT_CONFIGURABLE = {"thread_id": "parent-thread"}


@contextmanager
def _direct_run(
    prepare_target: str, prepared: tuple[object, ...], outcome: SubagentOutcome
) -> Generator[SimpleNamespace]:
    """Stand in for the dev user lookup, the config build and the graph run of a direct run."""
    seams = SimpleNamespace(
        dev_user=AsyncMock(return_value=_dev_user_doc()),
        build=AsyncMock(return_value={"configurable": PARENT_CONFIGURABLE}),
        prepare=AsyncMock(return_value=prepared),
        execute=AsyncMock(return_value=outcome),
        exists=AsyncMock(return_value=False),
        create=AsyncMock(),
    )
    with (
        patch(f"{MODULE}.require_dev_user", seams.dev_user),
        patch(f"{MODULE}.build_agent_config", seams.build),
        patch(f"{MODULE}.{prepare_target}", seams.prepare),
        patch(f"{MODULE}.execute_subagent_stream", seams.execute),
        patch(f"{MODULE}.conversation_repository.exists", seams.exists),
        patch(f"{MODULE}.conversation_repository.create", seams.create),
    ):
        yield seams


class TestTheModelADirectRunIsAskedFor:
    """The endpoint's model field is the dev harness's one knob for picking a model."""

    async def _lane_for(self, model: str | None, dev_default: str | None) -> AgentLane:
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "t"}})
        with (
            patch(f"{MODULE}.require_dev_user", AsyncMock(return_value=_dev_user_doc())),
            patch(f"{MODULE}.build_agent_config", build_config),
            patch.object(settings, "DEV_DEFAULT_MODEL", dev_default),
        ):
            await _dev_base_configurable("dev@gaia.local", "conv-1", "executor_agent", model)
        return build_config.call_args.kwargs["lane"]

    @pytest.mark.regression
    async def test_an_explicit_model_wins_over_the_env_default(self) -> None:
        lane = await self._lane_for("glm-5.2", dev_default="minimax-m3")

        assert lane.dev_option == DEV_MODEL_OPTIONS["glm-5.2"]

    @pytest.mark.regression
    async def test_an_explicit_model_is_honoured_with_no_env_default(self) -> None:
        lane = await self._lane_for("glm-5.2", dev_default=None)

        assert lane.dev_option == DEV_MODEL_OPTIONS["glm-5.2"]

    async def test_no_model_falls_back_to_the_env_default(self) -> None:
        lane = await self._lane_for(None, dev_default="minimax-m3")

        assert lane.dev_option == DEV_MODEL_OPTIONS["minimax-m3"]

    async def test_the_executor_run_forwards_its_model(self) -> None:
        ctx = SimpleNamespace(agent_name="executor_agent", configurable={"thread_id": "t"})
        with (
            _direct_run("prepare_executor_execution", (ctx, None), SubagentOutcome("ok")) as seams,
            patch.object(settings, "DEV_DEFAULT_MODEL", None),
        ):
            await run_executor_direct("dev@gaia.local", "task", "conv-1", model="glm-5.2")

        assert seams.build.call_args.kwargs["lane"].dev_option == DEV_MODEL_OPTIONS["glm-5.2"]


class TestRunExecutorDirect:
    async def test_it_returns_the_executors_answer_on_the_prepared_thread(self) -> None:
        ctx = SimpleNamespace(agent_name="executor_agent", configurable={"thread_id": "exec-t"})
        with _direct_run(
            "prepare_executor_execution", (ctx, None), SubagentOutcome("the answer")
        ) as seams:
            response = await run_executor_direct("dev@gaia.local", "do it", "conv-1")

        assert response == DevAgentRunResponse(
            user_id="u1",
            conversation_id="conv-1",
            thread_id="exec-t",
            agent="executor_agent",
            message="the answer",
        )
        seams.prepare.assert_awaited_once_with(task="do it", configurable=PARENT_CONFIGURABLE)
        seams.execute.assert_awaited_once_with(ctx)
        seams.dev_user.assert_awaited_once_with("dev@gaia.local")
        assert seams.build.call_args.kwargs["identity"].agent_name == "executor_agent"

    async def test_what_the_run_makes_has_a_chat_to_point_at_made_once(self) -> None:
        """A task keeps the chat it was asked in, so with no such row every task was refused."""
        ctx = SimpleNamespace(agent_name="executor_agent", configurable={})
        with _direct_run("prepare_executor_execution", (ctx, None), SubagentOutcome("ok")) as seams:
            await run_executor_direct("dev@gaia.local", "do it", "conv-1")
            seams.exists.return_value = True
            await run_executor_direct("dev@gaia.local", "and this", "conv-1")

        (made,) = [call.args[0] for call in seams.create.await_args_list]
        assert (made.user_id, made.conversation_id) == ("u1", "conv-1")
        seams.exists.assert_awaited_with("conv-1", user_id="u1")

    async def test_a_stalled_run_is_reported_as_not_converged(self) -> None:
        ctx = SimpleNamespace(agent_name="executor_agent", configurable={"thread_id": "exec-t"})
        stalled = SubagentOutcome("<run_stalled>report</run_stalled>", stalled=True)
        with _direct_run("prepare_executor_execution", (ctx, None), stalled):
            response = await run_executor_direct("dev@gaia.local", "do it", "conv-1")

        assert response.converged is False

    async def test_a_context_without_a_thread_reports_an_empty_thread_id(self) -> None:
        ctx = SimpleNamespace(agent_name="executor_agent", configurable={})
        with _direct_run("prepare_executor_execution", (ctx, None), SubagentOutcome("ok")):
            response = await run_executor_direct("dev@gaia.local", "do it", "conv-1")

        assert response.thread_id == ""

    async def test_an_unavailable_executor_is_a_503_naming_the_cause(self) -> None:
        with (
            _direct_run("prepare_executor_execution", (None, "no model"), SubagentOutcome("")),
            pytest.raises(AppError) as excinfo,
        ):
            await run_executor_direct("dev@gaia.local", "do it", "conv-1")

        assert excinfo.value.status_code == 503
        assert excinfo.value.message == "Executor agent unavailable"
        assert excinfo.value.why == "no model"

    async def test_an_unavailable_executor_with_no_cause_still_says_why(self) -> None:
        with (
            _direct_run("prepare_executor_execution", (None, None), SubagentOutcome("")),
            pytest.raises(AppError) as excinfo,
        ):
            await run_executor_direct("dev@gaia.local", "do it", "conv-1")

        assert excinfo.value.why == "prepare_executor_execution returned no context"
