"""Firing a briefing workflow runs the briefing pipeline, not a chat turn.

Briefing workflows share one ARQ entry point with every other workflow, separated only
by the run their system_workflow_key declares, so the key-to-pipeline mapping is
asserted per key and the execution record is asserted whole.
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from app.constants.briefing import (
    BRIEFING_RUN_SUMMARIES,
    DAILY_BRIEFING_WORKFLOW_KEY,
    WEEKLY_DIGEST_WORKFLOW_KEY,
    BriefingKind,
    BriefingRunOutcome,
)
from app.constants.workflows import WorkflowDelivery
from app.models.tell_models import RunBlock, RunNotDone, RunSubject
from app.models.user_models import UserDocument
from app.models.workflow_models import (
    TriggerConfig,
    TriggerType,
    Workflow,
    WorkflowStep,
)
from app.services.briefing.errors import BriefingGenerationError
from app.services.system_workflows.runs import SYSTEM_RUNS
from app.workers.tasks.workflow_tasks import execute_workflow_by_id
from tests.factories import make_user_id
from tests.helpers import captured_wide_event, last_await

MODULE = "app.workers.tasks.workflow_tasks"
RUNS = "app.services.system_workflows.definitions.briefing_runs"

#: What a briefing fire records: no conversation to thread, no tool calls to
#: replay, and the summary the execution history shows the user.
BRIEFING_SUMMARY = "Briefing delivered"


USER_ID = make_user_id()


def _briefing_workflow(system_workflow_key: str) -> Workflow:
    return Workflow(
        id="wf_brief",
        user_id=USER_ID,
        title="Daily brief",
        description="The morning brief",
        prompt="Brief me",
        steps=[
            WorkflowStep(
                id="s1",
                title="Curate",
                description="Curate the brief",
                category="general",
            )
        ],
        trigger_config=TriggerConfig(type=TriggerType.SCHEDULE),
        system_workflow_key=system_workflow_key,
        delivery=WorkflowDelivery.SILENT,
    )


class _Pipelines:
    """The one briefing entry point, replaced by a stub."""

    def __init__(self) -> None:
        self.run = AsyncMock(return_value=BriefingRunOutcome.SENT)
        self.release = AsyncMock()
        self.told_failed = AsyncMock(return_value=True)
        self.user = UserDocument(id=USER_ID, email="ada@example.com")
        self.users = AsyncMock(
            side_effect=lambda user_id: self.user if user_id == USER_ID else None
        )

    def patches(self) -> list:
        return [
            patch(f"{RUNS}.run_brief", self.run),
            patch(f"{RUNS}.release_after_daily_run", self.release),
            patch(f"{RUNS}.tell_brief_failed", self.told_failed),
            patch(f"{RUNS}.user_repository.get", self.users),
        ]


@pytest.fixture
def pipelines() -> _Pipelines:
    return _Pipelines()


@pytest.mark.unit
class TestKeyChoosesThePipeline:
    """Each briefing key's declared run is exactly one pipeline."""

    async def test_daily_key_runs_the_daily_brief_for_that_user(
        self, pipelines: _Pipelines
    ) -> None:
        workflow = _briefing_workflow(DAILY_BRIEFING_WORKFLOW_KEY)

        with ExitStack() as stack:
            for patcher in pipelines.patches():
                stack.enter_context(patcher)
            async with captured_wide_event() as event:
                summary = await SYSTEM_RUNS[DAILY_BRIEFING_WORKFLOW_KEY](workflow)

        pipelines.run.assert_awaited_once_with(USER_ID, BriefingKind.DAILY)
        assert summary == BRIEFING_SUMMARY
        assert event["workflow"] == {"briefing_outcome": "sent"}

    async def test_a_daily_run_hands_its_outcome_to_the_held_release(
        self, pipelines: _Pipelines
    ) -> None:
        pipelines.run.return_value = BriefingRunOutcome.WINBACK_BACKOFF

        with ExitStack() as stack:
            for patcher in pipelines.patches():
                stack.enter_context(patcher)
            await SYSTEM_RUNS[DAILY_BRIEFING_WORKFLOW_KEY](
                _briefing_workflow(DAILY_BRIEFING_WORKFLOW_KEY)
            )

        pipelines.release.assert_awaited_once_with(USER_ID, BriefingRunOutcome.WINBACK_BACKOFF)

    @pytest.mark.parametrize(
        ("key", "told"),
        [(DAILY_BRIEFING_WORKFLOW_KEY, True), (WEEKLY_DIGEST_WORKFLOW_KEY, False)],
    )
    async def test_a_daily_brief_that_could_not_be_written_says_so_once_and_still_fails(
        self, pipelines: _Pipelines, key: str, told: bool
    ) -> None:
        """Founder (Dec 19): after the retries, "Something went wrong with today's brief."."""
        pipelines.run.side_effect = BriefingGenerationError("the voice failed its check 3 times")

        with ExitStack() as stack:
            for patcher in pipelines.patches():
                stack.enter_context(patcher)
            with pytest.raises(BriefingGenerationError):
                await SYSTEM_RUNS[key](_briefing_workflow(key))

        assert pipelines.told_failed.await_args_list == (
            [call(pipelines.user, BriefingKind.DAILY)] if told else []
        )

    async def test_weekly_key_runs_the_weekly_digest_for_that_user(
        self, pipelines: _Pipelines
    ) -> None:
        workflow = _briefing_workflow(WEEKLY_DIGEST_WORKFLOW_KEY)

        with ExitStack() as stack:
            for patcher in pipelines.patches():
                stack.enter_context(patcher)
            summary = await SYSTEM_RUNS[WEEKLY_DIGEST_WORKFLOW_KEY](workflow)

        pipelines.run.assert_awaited_once_with(USER_ID, BriefingKind.WEEKLY)
        pipelines.release.assert_not_awaited()
        assert summary == BRIEFING_SUMMARY


class _FireHarness:
    """Every seam a fire touches around the run itself, mocked."""

    def __init__(self, workflow: Workflow) -> None:
        self.workflow = workflow
        self.scheduler = AsyncMock()
        self.scheduler.get_task = AsyncMock(return_value=workflow)
        self.execution = MagicMock()
        self.execution.execution_id = "exec_1"
        self.complete_execution = AsyncMock()
        self.chat = AsyncMock(return_value=("conv_1", []))

    def patches(self) -> list:
        return [
            patch(f"{MODULE}.workflow_scheduler", self.scheduler),
            patch(f"{MODULE}.enforce_cost_budget", AsyncMock()),
            patch(f"{MODULE}.create_execution", AsyncMock(return_value=self.execution)),
            patch(f"{MODULE}.complete_execution", self.complete_execution),
            patch(f"{MODULE}.distrust_fresh_playbook", AsyncMock()),
            patch(f"{MODULE}.execute_workflow_as_chat", self.chat),
            patch(f"{MODULE}.capture", MagicMock()),
            patch(f"{MODULE}._completed_onboarding", AsyncMock(return_value=True)),
            patch(f"{MODULE}._claim_scheduled_fire", AsyncMock(return_value=True)),
        ]


async def _fire(harness: _FireHarness, pipelines: _Pipelines) -> str:
    """Fire the workflow through the real ARQ entry point."""
    with ExitStack() as stack:
        for patcher in harness.patches() + pipelines.patches():
            stack.enter_context(patcher)
        return await execute_workflow_by_id(
            {}, harness.workflow.id or "", {"trigger_type": TriggerType.SCHEDULE.value}
        )


@pytest.mark.unit
class TestTheFireTakesTheBriefingPath:
    async def test_a_briefing_fire_never_runs_a_chat_turn(self, pipelines: _Pipelines) -> None:
        harness = _FireHarness(_briefing_workflow(DAILY_BRIEFING_WORKFLOW_KEY))

        await _fire(harness, pipelines)

        pipelines.run.assert_awaited_once_with(USER_ID, BriefingKind.DAILY)
        harness.chat.assert_not_awaited()

    async def test_the_execution_record_says_a_briefing_was_delivered(
        self, pipelines: _Pipelines
    ) -> None:
        """The record says a briefing owns its delivery: no conversation, no tool calls."""
        harness = _FireHarness(_briefing_workflow(WEEKLY_DIGEST_WORKFLOW_KEY))

        await _fire(harness, pipelines)

        assert last_await(harness.complete_execution).kwargs == {
            "execution_id": "exec_1",
            "status": "success",
            "summary": BRIEFING_SUMMARY,
            "conversation_id": None,
            "trace": [],
        }

    async def test_a_skipped_briefing_says_why_instead_of_claiming_delivery(
        self, pipelines: _Pipelines
    ) -> None:
        pipelines.run.return_value = BriefingRunOutcome.DORMANT
        harness = _FireHarness(_briefing_workflow(DAILY_BRIEFING_WORKFLOW_KEY))

        await _fire(harness, pipelines)

        summary = last_await(harness.complete_execution).kwargs["summary"]
        assert summary == BRIEFING_RUN_SUMMARIES[BriefingRunOutcome.DORMANT]
        assert summary != BRIEFING_SUMMARY

    async def test_an_ordinary_workflow_still_runs_the_chat_turn(
        self, pipelines: _Pipelines
    ) -> None:
        """A workflow without a system key still runs the ordinary chat turn."""
        harness = _FireHarness(_briefing_workflow(system_workflow_key="todo_followup"))

        await _fire(harness, pipelines)

        harness.chat.assert_awaited_once()
        pipelines.run.assert_not_awaited()

    @pytest.mark.regression
    @pytest.mark.parametrize("key", [DAILY_BRIEFING_WORKFLOW_KEY, WEEKLY_DIGEST_WORKFLOW_KEY])
    async def test_a_briefing_fire_never_opens_a_workflow_conversation(
        self, pipelines: _Pipelines, key: str
    ) -> None:
        """Every user's first brief left an empty chat titled after the workflow beside Briefings."""
        harness = _FireHarness(_briefing_workflow(key))
        find_conversation = AsyncMock(return_value=None)

        with patch(
            f"{MODULE}.conversation_repository.find_workflow_conversation_id", find_conversation
        ):
            await _fire(harness, pipelines)

        pipelines.run.assert_awaited_once()
        find_conversation.assert_not_awaited()

    async def test_a_briefing_fire_is_not_charged_a_workflow_run(
        self, pipelines: _Pipelines
    ) -> None:
        """The run quota meters the user's own workflows; a brief is GAIA's pipeline."""
        harness = _FireHarness(_briefing_workflow(DAILY_BRIEFING_WORKFLOW_KEY))
        quota = AsyncMock()

        with patch(f"{MODULE}.enforce_tiered_limit", quota):
            await _fire(harness, pipelines)

        pipelines.run.assert_awaited_once()
        quota.assert_not_awaited()

    async def test_an_ordinary_fire_is_admitted_to_its_workflow_conversation(
        self, pipelines: _Pipelines
    ) -> None:
        harness = _FireHarness(_briefing_workflow(system_workflow_key="todo_followup"))
        find_conversation = AsyncMock(return_value="conv_1")

        with patch(
            f"{MODULE}.conversation_repository.find_workflow_conversation_id", find_conversation
        ):
            await _fire(harness, pipelines)

        find_conversation.assert_any_await(USER_ID, "wf_brief")


@pytest.mark.unit
class TestAFailedBrief:
    """A failed brief once told the user its workflow failed, for a workflow they never see."""

    async def _fail(
        self, workflow: Workflow, pipelines: _Pipelines, raised: type[Exception]
    ) -> tuple[_FireHarness, AsyncMock]:
        pipelines.run.side_effect = BriefingGenerationError("the prose contradicts its items")
        harness = _FireHarness(workflow)
        harness.chat.side_effect = RuntimeError("the chat turn broke")
        notify = AsyncMock()
        with (
            patch(f"{MODULE}.tell_user", notify),
            pytest.raises(raised),
        ):
            await _fire(harness, pipelines)
        return harness, notify

    async def test_it_is_recorded_failed_and_never_notified_as_a_workflow(
        self, pipelines: _Pipelines
    ) -> None:
        harness, notify = await self._fail(
            _briefing_workflow(DAILY_BRIEFING_WORKFLOW_KEY), pipelines, BriefingGenerationError
        )

        notify.assert_not_awaited()
        assert last_await(harness.complete_execution).kwargs["status"] == "failed"
        assert last_await(harness.complete_execution).kwargs["error_message"] == (
            "the prose contradicts its items"
        )

    async def test_a_users_own_workflow_that_fails_still_tells_them(
        self, pipelines: _Pipelines
    ) -> None:
        _harness, notify = await self._fail(
            _briefing_workflow("todo_followup"), pipelines, RuntimeError
        )

        [call] = notify.await_args_list
        assert call.args[0].facts == (
            RunNotDone(
                subject=RunSubject.WORKFLOW,
                title="Daily brief",
                block=RunBlock.FAILED,
            ),
        )
