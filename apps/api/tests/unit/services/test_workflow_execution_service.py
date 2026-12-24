"""Unit tests for app.services.workflow.execution_service — wide-event contract."""

from datetime import UTC, datetime
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.models.workflow_execution_models import FireAttempt, RunEndReason
from app.models.workflow_models import TriggerType
from app.services.workflow.execution_service import (
    WorkflowFireInterrupted,
    complete_execution,
    create_execution,
    new_execution_id,
    record_skipped_execution,
)
from shared.py.wide_events import log
from tests.helpers import last_await

_MOD = "app.services.workflow.execution_service"


@pytest.mark.unit
class TestExecutionWideEventFields:
    # No regression marker: #995 fixed log.set to merge namespaces instead of replacing them (the old
    # whole-dict log.set(workflow={...}) had erased trigger_type from 34,247 of 34,413 production fires),
    # so these pass on base now. Kept as gap-fill for the create -> complete path the generic fix doesn't assert.
    async def test_completing_an_execution_keeps_the_trigger_type_the_caller_stamped(self):
        """Fields stamped by the caller survive the completion write."""
        log.reset()
        log.set_ns("workflow", id="wf_1", trigger_type="schedule", steps_count=3)

        with patch(
            f"{_MOD}.workflow_executions_repository.complete",
            new_callable=AsyncMock,
            return_value=SimpleNamespace(workflow_id="wf_1", duration_seconds=1.5),
        ):
            assert await complete_execution(execution_id="exec_1", status="success") is True

        workflow = log.get()["workflow"]
        assert workflow["trigger_type"] == "schedule"
        assert workflow["steps_count"] == 3
        assert workflow["status"] == "success"
        assert workflow["duration_ms"] == 1500

    async def test_creating_an_execution_keeps_the_steps_count_the_caller_stamped(self):
        log.reset()
        log.set_ns("workflow", id="wf_1", steps_count=3)

        execution = SimpleNamespace(execution_id="exec_1")
        with patch(
            f"{_MOD}.workflow_executions_repository.create",
            new_callable=AsyncMock,
            return_value=execution,
        ):
            await create_execution(workflow_id="wf_1", user_id="u1", trigger_type="integration")

        workflow = log.get()["workflow"]
        assert workflow["steps_count"] == 3
        assert workflow["trigger_type"] == "integration"
        assert workflow["execution_id"] == "exec_1"


@pytest.mark.unit
class TestTheExecutionRecordsTheFireThatMadeIt:
    async def test_a_started_execution_is_stored_under_the_trigger_that_fired_it(self) -> None:
        with patch(
            f"{_MOD}.workflow_executions_repository.create",
            new_callable=AsyncMock,
            return_value=SimpleNamespace(execution_id="exec_1"),
        ) as create:
            await create_execution(workflow_id="wf_1", user_id="u1", trigger_type="integration")

        stored = last_await(create).args[0]
        assert stored.trigger_type is TriggerType.INTEGRATION

    async def test_a_skipped_fire_is_recorded_closed_with_its_occurrence_and_reason(self) -> None:
        occurrence = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
        attempt = FireAttempt(workflow_id="wf_1", execution_id="exec_1", scheduled_for=occurrence)

        with patch(
            f"{_MOD}.workflow_executions_repository.record_skipped", new_callable=AsyncMock
        ) as record:
            await record_skipped_execution(
                attempt,
                "u1",
                "schedule",
                end_reason=RunEndReason.OVERLAPPED,
                summary="a run was already in flight",
            )

        stored = last_await(record).args[0]
        assert (stored.execution_id, stored.workflow_id, stored.user_id) == ("exec_1", "wf_1", "u1")
        assert (stored.status, stored.end_reason) == ("skipped", RunEndReason.OVERLAPPED)
        assert stored.trigger_type is TriggerType.SCHEDULE
        assert stored.scheduled_for == occurrence
        assert stored.summary == "a run was already in flight"


@pytest.mark.unit
def test_an_interrupted_fire_tells_the_user_the_server_restarted_and_work_may_have_happened() -> (
    None
):
    assert str(WorkflowFireInterrupted()) == (
        "This run stopped partway because the server running it restarted. "
        "Anything it had started before then may already have happened."
    )


@pytest.mark.unit
class TestNewExecutionId:
    def test_each_fire_gets_its_own_twelve_hex_id(self) -> None:
        first, second = new_execution_id(), new_execution_id()

        assert re.fullmatch(r"exec_[0-9a-f]{12}", first)
        assert re.fullmatch(r"exec_[0-9a-f]{12}", second)
        assert first != second
