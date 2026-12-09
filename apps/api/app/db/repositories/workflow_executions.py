"""Repository for the workflow_executions table.

Identity is the business key execution_id; the id column is an incidental ObjectId. Global:
completion is keyed by execution_id alone with no user in context, while history listing filters
by workflow and user. A workflow's runs are deleted with it (ON DELETE CASCADE).
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Unpack

from sqlalchemy import (
    ColumnElement,
    func,
    literal_column,
    select,
    true,
    update as sql_update,
)

from app.constants.workflows import WorkflowDelivery
from app.db.day_buckets import day_of, in_window, per_day
from app.db.repositories.postgres_base import ASCENDING, DESCENDING, PostgresRepository
from app.db.tables.automation import TRACED_RUN, PlaybookRow, WorkflowExecutionRow
from app.models.brief_pool_models import RunsPerDay
from app.models.workflow_execution_models import (
    RunCompletion,
    RunEndReason,
    RunMode,
    RunPathReason,
    WorkflowExecution,
    WorkflowExecutionDocument,
    WorkflowExecutionStatus,
    WorkflowExecutionUpdate,
)

_Run = WorkflowExecutionRow
_NEWEST_FIRST = [("started_at", DESCENDING)]
_TOTAL = "total"
#: The finished runs a later run may learn from: a failed run still ran steps with side effects.
_FINISHED: tuple[WorkflowExecutionStatus, ...] = ("success", "failed")


def _of_workflow(workflow_id: str, user_id: str) -> tuple[ColumnElement[bool], ...]:
    return (_Run.workflow_id == workflow_id, _Run.user_id == user_id)


def _since(
    user_id: str, since: datetime, exclude_workflow_ids: Sequence[str]
) -> tuple[ColumnElement[bool], ...]:
    return (
        _Run.user_id == user_id,
        _Run.started_at >= since,
        _Run.workflow_id.not_in(list(exclude_workflow_ids)),
    )


def _now() -> datetime:
    # pragma: no mutate start — a naive stamp reads as local time and stores the same instant
    return datetime.now(UTC)
    # pragma: no mutate end


class WorkflowExecutionsRepository(
    PostgresRepository[WorkflowExecutionDocument, WorkflowExecutionUpdate]
):
    table = WorkflowExecutionRow
    document_model = WorkflowExecutionDocument
    update_model = WorkflowExecutionUpdate
    uses_object_id = True
    identity_field = "execution_id"

    async def close_interrupted(
        self, execution_ids: Sequence[str], error_message: str
    ) -> list[WorkflowExecutionDocument]:
        """Fail those of execution_ids still running; a run that already closed keeps its outcome."""
        closed_at = _now()
        statement = (
            sql_update(_Run)
            .where(_Run.execution_id.in_(list(execution_ids)), _Run.status == "running")
            .values(
                status="failed",
                completed_at=closed_at,
                error_message=error_message,
                end_reason=RunEndReason.INTERRUPTED.value,
            )
            .returning(*self._document_columns())
        )
        return await self._all(statement)

    async def complete(
        self,
        execution_id: str,
        *,
        status: WorkflowExecutionStatus,
        **completion: Unpack[RunCompletion],
    ) -> WorkflowExecutionDocument | None:
        """Mark an execution finished, its duration derived from started_at; None if not found."""
        end_reason = completion.get("end_reason")
        trace = completion.get("trace")
        added: dict[str, object] = {
            "summary": completion.get("summary"),
            "error_message": completion.get("error_message"),
            "conversation_id": completion.get("conversation_id"),
            "trace": [call.model_dump(mode="json") for call in trace] if trace else None,
        }
        values: dict[str, object] = {
            "status": status,
            "completed_at": _now(),
            "end_reason": None if end_reason is None else end_reason.value,
            **{column: value for column, value in added.items() if value},
        }
        statement = (
            sql_update(_Run)
            .where(self._identity_is(execution_id))
            .values(values)
            .returning(*self._document_columns())
        )
        return await self._one(statement)

    async def record_skipped(
        self, skipped: WorkflowExecutionDocument
    ) -> WorkflowExecutionDocument | None:
        """Insert a fire that never ran, already closed; None when its execution id is on record."""
        # pragma: no mutate start — execution_id is the table's only unique key
        statement = (
            self._insert_statement(skipped)
            .on_conflict_do_nothing(index_elements=[_Run.execution_id])
            .returning(*self._document_columns())
        )
        # pragma: no mutate end
        return await self._one(statement)

    async def record_run_path(
        self,
        execution_id: str,
        *,
        run_mode: RunMode,
        playbook_id: str | None,
        playbook_reason: RunPathReason,
    ) -> None:
        """Record which path carries the run and why, once the playbook check has decided.

        A playbook discarded since it was read is recorded as none: the key names a live row.
        """
        on_file = (
            select(PlaybookRow.playbook_id)
            .where(PlaybookRow.playbook_id == playbook_id)
            .scalar_subquery()
        )
        await self._rowcount(
            sql_update(_Run)
            .where(self._identity_is(execution_id))
            .values(
                run_mode=run_mode.value,
                playbook_id=on_file,
                playbook_reason=playbook_reason.value,
            )
        )

    async def record_delivery(
        self, execution_id: str, *, delivery: WorkflowDelivery, notification_id: str | None
    ) -> None:
        """Record how the run's result reached the user, and the notification that carried it."""
        await self._rowcount(
            sql_update(_Run)
            .where(self._identity_is(execution_id))
            .values(delivery=delivery.value, notification_id=notification_id)
        )

    async def get_for_user(
        self, execution_id: str, user_id: str
    ) -> WorkflowExecutionDocument | None:
        """One execution, only when user_id owns it."""
        return await self._fetch(execution_id, _Run.user_id == user_id)

    async def find_recent_with_trace(
        self, workflow_id: str, user_id: str, *, limit: int
    ) -> list[WorkflowExecutionDocument]:
        """Return the workflow's most recent finished runs that recorded a trace, newest first.

        Runs with no trace are skipped, since an empty one would hide the last run that had
        something to say. A FAILED run still counts: hiding it would repeat its side effects.
        """
        return await self._find(
            *_of_workflow(workflow_id, user_id),
            _Run.status.in_(_FINISHED),
            literal_column(TRACED_RUN),
            sort=_NEWEST_FIRST,
            limit=limit,
        )

    async def list_for_workflow(
        self, workflow_id: str, user_id: str, *, limit: int, offset: int
    ) -> tuple[list[WorkflowExecution], int]:
        """Return a page of a workflow's executions (most recent first) plus the total, in one statement.

        The page leaves each run's trace out: the history list never shows it.

        limit=0 reads every execution. A page past the end still reports the total: the count is
        joined to the page, not read from it.
        """
        where = _of_workflow(workflow_id, user_id)
        total = select(func.count().label(_TOTAL)).where(*where).subquery()
        page_select = (
            select(*(self._columns[name] for name in WorkflowExecution.model_fields))
            .where(*where)
            .order_by(*self._order_by(_NEWEST_FIRST))
            .offset(offset)
        )
        page = (page_select.limit(limit) if limit else page_select).lateral()
        rows = await self._rows(
            select(total.c[_TOTAL], page).select_from(total.outerjoin(page, true()))
        )
        executions = [
            WorkflowExecution.model_validate(
                {name: row[page.c[name]] for name in WorkflowExecution.model_fields}
            )
            for row in rows
            if row[page.c.execution_id] is not None
        ]
        return executions, int(rows[0][_TOTAL])

    async def list_since(
        self,
        user_id: str,
        since: datetime,
        *,
        exclude_workflow_ids: Sequence[str],
        limit: int,
        status: WorkflowExecutionStatus | None = None,
    ) -> list[WorkflowExecutionDocument]:
        """Return a user's executions started at or after since, newest first, only of status when given.

        The briefing engine's look-back read, which leaves out the briefing workflows' own runs
        via exclude_workflow_ids.
        """
        where = list(_since(user_id, since, exclude_workflow_ids))
        if status is not None:
            where.append(_Run.status == status)
        return await self._find(*where, sort=_NEWEST_FIRST, limit=limit)

    async def find_calling_since(
        self, tool_name: str, since: datetime
    ) -> list[WorkflowExecutionDocument]:
        """Return every user's executions started at or after since whose trace calls tool_name, oldest first."""
        return await self._find(
            _Run.started_at >= since,
            _Run.trace.contains([{"tool_name": tool_name}]),
            sort=[("started_at", ASCENDING)],
        )

    async def count_runs_by_day(
        self, user_id: str, day_starts: Sequence[datetime], *, exclude_workflow_ids: Sequence[str]
    ) -> RunsPerDay:
        """Return how many of the user's runs succeeded and failed on each day of the window."""
        day = day_of(_Run.started_at, day_starts)
        count = func.count()
        rows = await self._rows(
            select(day, _Run.status, count)
            .where(
                _Run.user_id == user_id,
                in_window(_Run.started_at, day_starts),
                _Run.workflow_id.not_in(list(exclude_workflow_ids)),
            )
            .group_by(day, _Run.status)
        )

        def of_status(status: WorkflowExecutionStatus) -> list[int]:
            return per_day(
                [(row[day], row[count]) for row in rows if row[_Run.__table__.c.status] == status],
                day_starts,
            )

        return RunsPerDay(succeeded=of_status("success"), failed=of_status("failed"))


workflow_executions_repository = WorkflowExecutionsRepository()
