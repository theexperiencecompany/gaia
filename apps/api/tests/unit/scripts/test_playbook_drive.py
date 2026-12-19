"""The drive harness's own rules: a held lock is a failure, a budget is a number."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from scripts.playbook_drive.observe import Store
from scripts.playbook_drive.survey import _budget

from app.models.workflow_execution_models import WorkflowExecutionDocument

pytestmark = pytest.mark.unit

_LATEST_RUN = WorkflowExecutionDocument(
    execution_id="exec_1",
    workflow_id="wf_1",
    user_id="u_1",
    started_at=datetime(2026, 12, 1, tzinfo=UTC),
    conversation_id="conv_1",
)


@pytest.fixture
def store() -> Iterator[Store]:
    """Build a store on its own loop, with no database or Redis behind it."""
    built = Store.__new__(Store)
    built.user_id = "u_1"
    built.redis = MagicMock()
    built._loop = asyncio.new_event_loop()
    yield built
    built._loop.close()


def _latest_runs(runs: list[WorkflowExecutionDocument]) -> AsyncMock:
    return AsyncMock(return_value=(runs, len(runs)))


class TestWaitForExecutorLock:
    def test_a_lock_still_held_at_the_deadline_is_a_failure_not_a_fire(self, store: Store) -> None:
        """Firing into a still-held lock is recorded as skipped, not as a scenario result."""
        store.redis = MagicMock(**{"exists.return_value": 1})

        with (
            patch(
                "scripts.playbook_drive.observe.workflow_executions_repository.list_for_workflow",
                _latest_runs([_LATEST_RUN]),
            ),
            patch("scripts.playbook_drive.observe.time.sleep"),
            pytest.raises(TimeoutError),
        ):
            store.wait_for_executor_lock("wf_1", limit=0)

    def test_a_workflow_that_never_ran_has_no_lock_to_wait_on(self, store: Store) -> None:
        redis = MagicMock()
        store.redis = redis
        with patch(
            "scripts.playbook_drive.observe.workflow_executions_repository.list_for_workflow",
            _latest_runs([]),
        ):
            store.wait_for_executor_lock("wf_1", limit=0)

        redis.exists.assert_not_called()


class TestBudget:
    @pytest.mark.parametrize("text", ["nan", "inf", "-1"])
    def test_a_budget_that_passes_every_comparison_is_refused(self, text: str) -> None:
        with pytest.raises(argparse.ArgumentTypeError):
            _budget(text)

    def test_a_plain_amount_is_kept(self) -> None:
        assert _budget("0.5") == 0.5
