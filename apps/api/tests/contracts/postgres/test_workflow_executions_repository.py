"""WorkflowExecutionsRepository on real Postgres: completion, the trace a next run reads, history pages."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.factories import run_outcome
from tests.helpers import ensure_postgres_conversation

from app.constants.workflows import WorkflowDelivery
from app.db.repositories.errors import RepositoryError
from app.db.repositories.workflow_executions import WorkflowExecutionsRepository
from app.db.repositories.workflows import workflow_repository
from app.models.workflow_execution_models import (
    SKIP_END_REASONS,
    RecordedCall,
    RunEndReason,
    RunMode,
    RunPathReason,
    WorkflowExecutionDocument,
    WorkflowExecutionStatus,
)
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument

OWNER = "6812f0b3c9a14e2b7d5a9d01"
OTHER = "6812f0b3c9a14e2b7d5a9d02"
SINCE = datetime(2026, 10, 14, 6, 0, tzinfo=UTC)
_CALL = RecordedCall(tool_name="GMAIL_FETCH", result_digest="12 messages")

pytestmark = pytest.mark.usefixtures("pg_engine")


async def _workflow_of(user_id: str) -> str:
    stored = await workflow_repository.create(
        WorkflowDocument(
            user_id=user_id,
            title="Digest",
            prompt="p",
            steps=[],
            trigger_config=TriggerConfig(type=TriggerType.MANUAL),
            delivery=WorkflowDelivery.NOW,
        )
    )
    return stored.id


@pytest.fixture
async def repo(make_user: MakeUser) -> WorkflowExecutionsRepository:
    for user in (OWNER, OTHER):
        await make_user(user)
    return WorkflowExecutionsRepository()


@pytest.fixture
async def workflow_id(repo: WorkflowExecutionsRepository) -> str:
    return await _workflow_of(OWNER)


_counter = iter(range(10**6))


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _playbook_of(engine: AsyncEngine, workflow_id: str, playbook_id: str) -> None:
    await _execute(
        engine,
        "INSERT INTO playbooks (playbook_id, workflow_id, user_id, description, steps,"
        " workflow_hash, created_at)"
        " VALUES (:playbook, :workflow, :user, 'd', '[]', 'h', now())",
        playbook=playbook_id,
        workflow=workflow_id,
        user=OWNER,
    )


def _execution(
    workflow_id: str,
    *,
    user_id: str = OWNER,
    started_at: datetime = SINCE,
    status: WorkflowExecutionStatus = "running",
    trace: list[RecordedCall] | None = None,
) -> WorkflowExecutionDocument:
    return WorkflowExecutionDocument(
        execution_id=f"exec_{next(_counter)}",
        workflow_id=workflow_id,
        user_id=user_id,
        status=status,
        started_at=started_at,
        trace=trace or [],
        **run_outcome(status, started_at),
    )


class TestCore:
    async def test_create_reads_back_by_execution_id_under_an_object_id(
        self, repo: WorkflowExecutionsRepository, workflow_id: str, pg_engine: AsyncEngine
    ) -> None:
        created = await repo.create(_execution(workflow_id, trace=[_CALL]))

        assert await repo.get(created.execution_id) == created
        assert created.trace == [_CALL]

    async def test_a_run_of_no_stored_workflow_is_refused(
        self, repo: WorkflowExecutionsRepository
    ) -> None:
        with pytest.raises(RepositoryError):
            await repo.create(_execution("wf_missing"))

    async def test_get_for_user_reads_only_the_owners_execution(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        created = await repo.create(_execution(workflow_id))
        assert await repo.get_for_user(created.execution_id, OWNER) == created
        assert await repo.get_for_user(created.execution_id, OTHER) is None

    async def test_complete_writes_the_outcome_and_the_duration_from_the_start(
        self, repo: WorkflowExecutionsRepository, workflow_id: str, pg_engine: AsyncEngine
    ) -> None:
        await ensure_postgres_conversation(pg_engine, "conv_1", OWNER)
        started = datetime.now(UTC) - timedelta(seconds=90)
        created = await repo.create(_execution(workflow_id, started_at=started))

        updated = await repo.complete(
            created.execution_id,
            status="success",
            summary="done",
            conversation_id="conv_1",
            trace=[_CALL],
        )

        assert updated is not None
        assert (updated.status, updated.summary, updated.conversation_id, updated.trace) == (
            "success",
            "done",
            "conv_1",
            [_CALL],
        )
        assert updated.completed_at is not None and updated.duration_seconds is not None
        assert updated.duration_seconds == pytest.approx(
            (updated.completed_at - started).total_seconds()
        )
        assert updated.duration_seconds >= 90
        assert await repo.get(created.execution_id) == updated

    async def test_a_stored_duration_is_derived_from_the_timestamps_not_written(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        started = datetime(2026, 10, 14, 6, 0, tzinfo=UTC)
        document = _execution(workflow_id, started_at=started, status="success").model_copy(
            update={"completed_at": started + timedelta(seconds=42), "duration_seconds": 999.0}
        )

        created = await repo.create(document)

        assert created.duration_seconds == 42.0

    async def test_an_empty_completion_field_keeps_what_was_stored(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        created = await repo.create(_execution(workflow_id, trace=[_CALL]))
        failed = RunEndReason.AGENT_ERROR
        await repo.complete(
            created.execution_id, status="failed", end_reason=failed, error_message="boom"
        )

        updated = await repo.complete(
            created.execution_id, status="failed", end_reason=failed, error_message=""
        )

        assert updated is not None
        assert (updated.error_message, updated.trace) == ("boom", [_CALL])

    async def test_complete_of_a_missing_execution_is_none(
        self, repo: WorkflowExecutionsRepository
    ) -> None:
        assert await repo.complete("exec_missing", status="success") is None

    async def test_close_interrupted_leaves_running_runs_it_was_not_given(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        named = await repo.create(_execution(workflow_id))
        unnamed = await repo.create(_execution(workflow_id))

        await repo.close_interrupted([named.execution_id], "stopped partway")

        assert await repo.get(unnamed.execution_id) == unnamed

    async def test_a_trace_call_with_a_timestamp_argument_is_stored_as_json(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        created = await repo.create(_execution(workflow_id))
        call = RecordedCall(tool_name="CALENDAR_CREATE", args={"starts_at": SINCE})

        done = await repo.complete(created.execution_id, status="success", trace=[call])

        assert done is not None
        assert done.trace[0].args == {"starts_at": SINCE.isoformat().replace("+00:00", "Z")}

    @pytest.mark.regression
    async def test_close_interrupted_fails_only_the_runs_still_running(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        dead = await repo.create(_execution(workflow_id))
        finished = await repo.create(_execution(workflow_id, status="success"))

        closed = await repo.close_interrupted(
            [dead.execution_id, finished.execution_id, "exec_never_opened"], "stopped partway"
        )

        assert [run.execution_id for run in closed] == [dead.execution_id]
        assert (closed[0].status, closed[0].error_message) == ("failed", "stopped partway")
        assert closed[0].end_reason is RunEndReason.INTERRUPTED
        assert closed[0].completed_at is not None
        assert await repo.get(dead.execution_id) == closed[0]
        assert await repo.get(finished.execution_id) == finished


class TestHowARunEnded:
    async def test_a_failed_run_keeps_why_it_ended_and_a_success_keeps_none(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        timed_out = await repo.create(_execution(workflow_id))
        fine = await repo.create(_execution(workflow_id))

        failed = await repo.complete(
            timed_out.execution_id, status="failed", end_reason=RunEndReason.TIMED_OUT
        )
        succeeded = await repo.complete(fine.execution_id, status="success")

        assert failed is not None and failed.end_reason is RunEndReason.TIMED_OUT
        assert succeeded is not None and succeeded.end_reason is None

    @pytest.mark.parametrize(
        ("status", "fields", "constraint"),
        [
            ("running", {"completed_at": SINCE}, "running_until_completed"),
            ("success", {"completed_at": None}, "running_until_completed"),
            ("failed", {"end_reason": None}, "end_reason_unless_running_or_success"),
            (
                "success",
                {"end_reason": RunEndReason.AGENT_ERROR},
                "end_reason_unless_running_or_success",
            ),
            ("running", {"end_reason": RunEndReason.AGENT_ERROR}, "end_reason_unless_running"),
            ("skipped", {"end_reason": RunEndReason.AGENT_ERROR}, "skip_reason_only_when_skipped"),
            ("failed", {"end_reason": RunEndReason.UNPAID}, "skip_reason_only_when_skipped"),
            ("skipped", {"completed_at": SINCE + timedelta(seconds=1)}, "skipped_never_ran"),
            ("stopped", {"end_reason": RunEndReason.AGENT_ERROR}, "stopped_only_by_user"),
            ("failed", {"end_reason": RunEndReason.STOPPED_BY_USER}, "stopped_only_by_user"),
        ],
        ids=[
            "running-but-closed",
            "closed-without-its-time",
            "failed-without-a-reason",
            "success-with-a-reason",
            "running-with-a-reason",
            "skipped-for-a-run-reason",
            "failed-for-a-skip-reason",
            "skipped-after-it-began",
            "stopped-by-a-failure",
            "failed-by-the-users-stop",
        ],
    )
    async def test_a_run_whose_status_and_ending_disagree_is_refused(
        self,
        repo: WorkflowExecutionsRepository,
        workflow_id: str,
        status: WorkflowExecutionStatus,
        fields: dict[str, object],
        constraint: str,
    ) -> None:
        impossible = _execution(workflow_id, status=status).model_copy(update=fields)

        with pytest.raises(RepositoryError, match=constraint):
            await repo.create(impossible)

    @pytest.mark.parametrize("reason", sorted(SKIP_END_REASONS))
    async def test_a_skipped_run_is_stored_closed_under_each_skip_reason(
        self, repo: WorkflowExecutionsRepository, workflow_id: str, reason: RunEndReason
    ) -> None:
        skipped = _execution(workflow_id, status="skipped").model_copy(
            update={"end_reason": reason, "scheduled_for": SINCE, "summary": "Skipped"}
        )

        stored = await repo.record_skipped(skipped)

        assert stored is not None
        assert (stored.status, stored.end_reason, stored.completed_at) == ("skipped", reason, SINCE)
        assert (stored.scheduled_for, stored.run_mode) == (SINCE, RunMode.AGENT)
        assert await repo.get(skipped.execution_id) == stored

    async def test_a_skip_under_an_execution_id_already_on_record_adds_nothing(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        running = await repo.create(_execution(workflow_id))
        again = _execution(workflow_id, status="skipped").model_copy(
            update={"execution_id": running.execution_id}
        )

        assert await repo.record_skipped(again) is None
        assert await repo.get(running.execution_id) == running


class TestRunPathAndDelivery:
    async def test_the_run_path_names_its_mode_its_playbook_and_why(
        self, repo: WorkflowExecutionsRepository, workflow_id: str, pg_engine: AsyncEngine
    ) -> None:
        await _playbook_of(pg_engine, workflow_id, "pb_1")
        run = await repo.create(_execution(workflow_id))

        await repo.record_run_path(
            run.execution_id,
            run_mode=RunMode.REPLAY,
            playbook_id="pb_1",
            playbook_reason=RunPathReason.WORKFLOW_HASH_MATCH,
        )

        stored = await repo.get(run.execution_id)
        assert stored is not None
        assert (stored.run_mode, stored.playbook_id, stored.playbook_reason) == (
            RunMode.REPLAY,
            "pb_1",
            RunPathReason.WORKFLOW_HASH_MATCH,
        )

    async def test_a_playbook_discarded_since_it_was_read_is_recorded_as_none(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        run = await repo.create(_execution(workflow_id))

        await repo.record_run_path(
            run.execution_id,
            run_mode=RunMode.AGENT,
            playbook_id="pb_gone",
            playbook_reason=RunPathReason.STALE_WORKFLOW_HASH,
        )

        stored = await repo.get(run.execution_id)
        assert stored is not None
        assert (stored.run_mode, stored.playbook_id, stored.playbook_reason) == (
            RunMode.AGENT,
            None,
            RunPathReason.STALE_WORKFLOW_HASH,
        )

    async def test_a_deleted_playbook_leaves_its_runs_naming_none(
        self, repo: WorkflowExecutionsRepository, workflow_id: str, pg_engine: AsyncEngine
    ) -> None:
        await _playbook_of(pg_engine, workflow_id, "pb_1")
        run = await repo.create(_execution(workflow_id))
        await repo.record_run_path(
            run.execution_id,
            run_mode=RunMode.REPLAY,
            playbook_id="pb_1",
            playbook_reason=RunPathReason.WORKFLOW_HASH_MATCH,
        )

        await _execute(pg_engine, "DELETE FROM playbooks WHERE playbook_id = 'pb_1'")

        stored = await repo.get(run.execution_id)
        assert stored is not None
        assert (stored.playbook_id, stored.user_id) == (None, OWNER)

    async def test_the_delivery_names_the_notification_that_carried_the_result(
        self, repo: WorkflowExecutionsRepository, workflow_id: str, pg_engine: AsyncEngine
    ) -> None:
        await _execute(
            pg_engine,
            "INSERT INTO notifications (notification_id, user_id, request_source, request_content)"
            " VALUES ('notif_1', :user, 'ai_agent', '{}')",
            user=OWNER,
        )
        run = await repo.create(_execution(workflow_id))

        await repo.record_delivery(
            run.execution_id, delivery=WorkflowDelivery.NOW, notification_id="notif_1"
        )

        stored = await repo.get(run.execution_id)
        assert stored is not None
        assert (stored.delivery, stored.notification_id) == (WorkflowDelivery.NOW, "notif_1")
        await _execute(pg_engine, "DELETE FROM notifications WHERE notification_id = 'notif_1'")
        cleared = await repo.get(run.execution_id)
        assert cleared is not None
        assert (cleared.delivery, cleared.notification_id) == (WorkflowDelivery.NOW, None)

    async def test_a_result_kept_silent_or_held_names_no_notification(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        run = await repo.create(_execution(workflow_id))

        await repo.record_delivery(
            run.execution_id, delivery=WorkflowDelivery.BRIEF, notification_id=None
        )

        stored = await repo.get(run.execution_id)
        assert stored is not None
        assert (stored.delivery, stored.notification_id) == (WorkflowDelivery.BRIEF, None)


class TestTraceReads:
    async def test_find_recent_with_trace_is_the_newest_finished_runs_that_recorded_one(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        older = await repo.create(
            _execution(workflow_id, started_at=SINCE, status="success", trace=[_CALL])
        )
        await repo.create(
            _execution(workflow_id, started_at=SINCE + timedelta(hours=1), status="success")
        )
        failed = await repo.create(
            _execution(
                workflow_id, started_at=SINCE + timedelta(hours=2), status="failed", trace=[_CALL]
            )
        )
        stopped = await repo.create(
            _execution(
                workflow_id, started_at=SINCE + timedelta(hours=3), status="stopped", trace=[_CALL]
            )
        )
        await repo.create(
            _execution(
                workflow_id, started_at=SINCE + timedelta(hours=4), status="running", trace=[_CALL]
            )
        )
        await repo.create(
            _execution(
                workflow_id, started_at=SINCE + timedelta(hours=5), status="skipped", trace=[_CALL]
            )
        )
        other_workflow = await _workflow_of(OTHER)
        await repo.create(
            _execution(other_workflow, user_id=OTHER, status="success", trace=[_CALL])
        )

        newest = await repo.find_recent_with_trace(workflow_id, OWNER, limit=1)
        window = await repo.find_recent_with_trace(workflow_id, OWNER, limit=5)

        assert [e.execution_id for e in newest] == [stopped.execution_id]
        assert [e.execution_id for e in window] == [
            stopped.execution_id,
            failed.execution_id,
            older.execution_id,
        ]
        assert await repo.find_recent_with_trace(workflow_id, OTHER, limit=5) == []

    async def test_find_calling_since_reads_every_users_runs_that_called_the_tool(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        write = RecordedCall(tool_name="write_playbook", args={"steps": []})
        first = await repo.create(_execution(workflow_id, started_at=SINCE, trace=[_CALL, write]))
        other_workflow = await _workflow_of(OTHER)
        second = await repo.create(
            _execution(
                other_workflow, user_id=OTHER, started_at=SINCE + timedelta(hours=1), trace=[write]
            )
        )
        await repo.create(_execution(workflow_id, started_at=SINCE, trace=[_CALL]))
        await repo.create(
            _execution(workflow_id, started_at=SINCE - timedelta(seconds=1), trace=[write])
        )

        found = await repo.find_calling_since("write_playbook", SINCE)

        assert [e.execution_id for e in found] == [first.execution_id, second.execution_id]


class TestHistory:
    async def test_list_for_workflow_pages_newest_first_with_the_total(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        older = await repo.create(_execution(workflow_id, started_at=SINCE))
        newer = await repo.create(_execution(workflow_id, started_at=SINCE + timedelta(hours=1)))
        await repo.create(_execution(await _workflow_of(OWNER)))
        await repo.create(_execution(await _workflow_of(OTHER), user_id=OTHER))

        page, total = await repo.list_for_workflow(workflow_id, OWNER, limit=10, offset=0)
        first, _ = await repo.list_for_workflow(workflow_id, OWNER, limit=1, offset=0)
        second, _ = await repo.list_for_workflow(workflow_id, OWNER, limit=1, offset=1)
        everything, _ = await repo.list_for_workflow(workflow_id, OWNER, limit=0, offset=0)

        assert (total, [e.execution_id for e in page]) == (
            2,
            [newer.execution_id, older.execution_id],
        )
        assert [e.execution_id for e in everything] == [e.execution_id for e in page]
        assert [e.execution_id for e in first] == [newer.execution_id]
        assert [e.execution_id for e in second] == [older.execution_id]

    async def test_the_history_page_leaves_each_runs_trace_in_the_table(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        stored = await repo.create(_execution(workflow_id, status="success", trace=[_CALL]))

        [listed], _ = await repo.list_for_workflow(workflow_id, OWNER, limit=10, offset=0)
        [with_trace] = await repo.find_recent_with_trace(workflow_id, OWNER, limit=1)

        assert not hasattr(listed, "trace")
        assert listed.execution_id == stored.execution_id
        assert with_trace.trace == [_CALL]

    async def test_a_page_past_the_end_still_reports_the_total(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        await repo.create(_execution(workflow_id))
        await repo.create(_execution(workflow_id))

        assert await repo.list_for_workflow(workflow_id, OWNER, limit=10, offset=5) == ([], 2)
        assert await repo.list_for_workflow("wf_none", OWNER, limit=10, offset=0) == ([], 0)

    async def test_list_since_is_the_users_runs_from_the_cutoff_newest_first(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        at_cutoff = await repo.create(_execution(workflow_id, started_at=SINCE, status="failed"))
        later = await repo.create(
            _execution(workflow_id, started_at=SINCE + timedelta(hours=1), status="success")
        )
        await repo.create(_execution(workflow_id, started_at=SINCE - timedelta(seconds=1)))
        await repo.create(_execution(await _workflow_of(OTHER), user_id=OTHER))
        briefing = await _workflow_of(OWNER)
        await repo.create(_execution(briefing, started_at=SINCE + timedelta(hours=2)))

        found = await repo.list_since(OWNER, SINCE, exclude_workflow_ids=[briefing], limit=10)
        newest = await repo.list_since(OWNER, SINCE, exclude_workflow_ids=[], limit=1)
        failed = await repo.list_since(
            OWNER, SINCE, exclude_workflow_ids=[], limit=10, status="failed"
        )

        assert [e.execution_id for e in found] == [later.execution_id, at_cutoff.execution_id]
        assert len(newest) == 1 and newest[0].workflow_id == briefing
        assert [e.execution_id for e in failed] == [at_cutoff.execution_id]

    async def test_count_runs_by_day_counts_finished_runs_on_each_local_day(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        left_out = await _workflow_of(OWNER)
        day_starts = [SINCE + timedelta(days=n) for n in range(4)]
        runs: tuple[tuple[datetime, WorkflowExecutionStatus], ...] = (
            (SINCE, "success"),
            (SINCE + timedelta(hours=23, minutes=59), "success"),
            (SINCE + timedelta(days=1), "failed"),
            (SINCE + timedelta(days=2), "running"),
            (SINCE + timedelta(days=2), "skipped"),
            (SINCE - timedelta(seconds=1), "success"),
            (SINCE + timedelta(days=3), "success"),
        )
        for started_at, status in runs:
            await repo.create(_execution(workflow_id, started_at=started_at, status=status))
        await repo.create(_execution(left_out, started_at=SINCE, status="success"))
        await repo.create(
            _execution(await _workflow_of(OTHER), user_id=OTHER, started_at=SINCE, status="success")
        )

        counts = await repo.count_runs_by_day(OWNER, day_starts, exclude_workflow_ids=[left_out])

        assert (counts.succeeded, counts.failed) == ([2, 0, 0], [0, 1, 0])

    async def test_count_runs_by_day_follows_the_callers_day_boundaries(
        self, repo: WorkflowExecutionsRepository, workflow_id: str
    ) -> None:
        short_day = [SINCE, SINCE + timedelta(hours=23), SINCE + timedelta(hours=47)]
        await repo.create(
            _execution(
                workflow_id, started_at=SINCE + timedelta(hours=23, minutes=30), status="success"
            )
        )

        counts = await repo.count_runs_by_day(OWNER, short_day, exclude_workflow_ids=[])

        assert counts.succeeded == [0, 1]
