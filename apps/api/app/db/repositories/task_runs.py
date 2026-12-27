"""Repository for task_runs: every run of a GAIA task, newest first."""

from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy import (
    ColumnElement,
    Text,
    column,
    exists,
    func,
    inspect,
    lateral,
    select,
    true,
    update,
    values,
)

from app.db.day_buckets import day_of, in_window, per_day
from app.db.repositories.postgres_base import ASCENDING, DESCENDING, UserScopedPostgresRepository
from app.db.tables.tasks import TaskRow, TaskRunRow
from app.models.brief_pool_models import RunsPerDay
from app.models.task_models import LatestRun, TaskRunDocument, TaskRunUpdate
from app.models.workflow_execution_models import DONE_BY_AGENT, WorkflowExecutionStatus

#: A run of something the user would call their own task: not a brief, the desk, or a mail thread.
_IS_THE_USERS = exists().where(
    TaskRow.id == TaskRunRow.task_id,
    TaskRow.system_key.is_(None),
    TaskRow.external_ref_source.is_(None),
)


def _done_by_agent(task_id: str, user_id: str, task_hash: str) -> list[ColumnElement[bool]]:
    return [
        TaskRunRow.task_id == task_id,
        TaskRunRow.user_id == user_id,
        TaskRunRow.task_hash == task_hash,
        TaskRunRow.status == "success",
        TaskRunRow.run_mode.in_([mode.value for mode in DONE_BY_AGENT]),
        func.jsonb_array_length(TaskRunRow.trace) > 0,
    ]


#: The columns rows are read by.
_RUN = inspect(TaskRunRow).columns


class TaskRunRepository(UserScopedPostgresRepository[TaskRunDocument, TaskRunUpdate]):
    table = TaskRunRow
    document_model = TaskRunDocument
    update_model = TaskRunUpdate
    uses_object_id = False
    auto_stamp_timestamps = False

    async def page(
        self, user_id: str, task_id: str, *, limit: int, before: datetime | None = None
    ) -> list[TaskRunDocument]:
        """Return a task's runs, newest first, older than before when given."""
        older = () if before is None else (TaskRunRow.started_at < before,)
        return await self._find(
            TaskRunRow.task_id == task_id,
            TaskRunRow.user_id == user_id,
            *older,
            sort=[("started_at", DESCENDING), ("id", DESCENDING)],
            limit=limit,
        )

    async def that_ran(
        self, user_id: str, task_id: str, *, limit: int, besides: str = ""
    ) -> list[TaskRunDocument]:
        """Return a task's newest runs that did or tried the work, however many were skipped since."""
        return await self._find(
            TaskRunRow.task_id == task_id,
            TaskRunRow.user_id == user_id,
            TaskRunRow.id != besides,
            TaskRunRow.status.in_(("failed", "stopped", "success")),
            sort=[("started_at", DESCENDING), ("id", DESCENDING)],
            limit=limit,
        )

    async def recent_of(
        self, user_id: str, task_ids: Collection[str], *, each: int
    ) -> list[TaskRunDocument]:
        """Return the newest runs that did or tried the work of every one of these tasks, each of them each."""
        nth = (
            func.row_number()
            .over(partition_by=TaskRunRow.task_id, order_by=TaskRunRow.started_at.desc())
            .label("nth")
        )
        ranked = (
            select(TaskRunRow.id, nth)
            .where(
                TaskRunRow.user_id == user_id,
                TaskRunRow.task_id.in_(sorted(task_ids)),
                TaskRunRow.status.in_(("failed", "stopped", "success")),
            )
            .subquery()
        )
        return await self._find(
            TaskRunRow.user_id == user_id,
            TaskRunRow.id.in_(select(ranked.c.id).where(ranked.c.nth <= each)),
            sort=[("started_at", DESCENDING), ("id", DESCENDING)],
        )

    async def latest(self, user_id: str, task_ids: Collection[str]) -> dict[str, LatestRun]:
        """Return each task's newest run and how many it has had, one index lookup a task."""
        if not task_ids:
            return {}
        # pragma: no mutate start — names inside one statement, read by nothing else
        named = values(column("task_id", Text), name="wanted")
        # pragma: no mutate end
        wanted = named.data([(task_id,) for task_id in sorted(task_ids)])
        mine = (TaskRunRow.task_id == wanted.c.task_id, TaskRunRow.user_id == user_id)
        newest = lateral(
            select(
                TaskRunRow.id,
                TaskRunRow.status,
                TaskRunRow.started_at,
                TaskRunRow.completed_at,
                func.coalesce(TaskRunRow.told, TaskRunRow.summary).label("summary"),
                TaskRunRow.changed_something,
                TaskRunRow.retry_at,
            )
            .where(*mine)
            .order_by(TaskRunRow.started_at.desc())
            .limit(1)
        )
        counted = lateral(select(func.count().label("run_count")).where(*mine))
        rows = await self._rows(
            select(wanted.c.task_id, newest, counted.c.run_count).select_from(
                wanted.join(newest, true()).join(counted, true())
            )
        )
        return {str(row[wanted.c.task_id]): LatestRun.model_validate(dict(row)) for row in rows}

    async def of_user_since(
        self, user_id: str, since: datetime, *, limit: int
    ) -> list[TaskRunDocument]:
        """Return the runs of the user's tasks since a moment, newest first, leaving GAIA's own out."""
        return await self._find(
            TaskRunRow.user_id == user_id,
            TaskRunRow.started_at >= since,
            _IS_THE_USERS,
            sort=[("started_at", DESCENDING), ("id", DESCENDING)],
            limit=limit,
        )

    async def count_by_day(self, user_id: str, day_starts: Sequence[datetime]) -> RunsPerDay:
        """Return how many runs of the user's tasks worked and failed on each day."""
        day = day_of(TaskRunRow.started_at, day_starts).label(None)
        count = func.count()
        rows = await self._rows(
            select(day, TaskRunRow.status, count)
            .where(
                TaskRunRow.user_id == user_id,
                in_window(TaskRunRow.started_at, day_starts),
                _IS_THE_USERS,
            )
            .group_by(day, TaskRunRow.status)
        )

        def ended(status: WorkflowExecutionStatus) -> list[int]:
            return per_day(
                [(row[day], row[count]) for row in rows if row[_RUN.status] == status],
                day_starts,
            )

        return RunsPerDay(succeeded=ended("success"), failed=ended("failed"))

    async def recent_with_trace(
        self, task_id: str, user_id: str, *, limit: int
    ) -> list[TaskRunDocument]:
        """Return a task's newest finished runs that made a call, a failed one too: its calls happened."""
        return await self._find(
            TaskRunRow.task_id == task_id,
            TaskRunRow.user_id == user_id,
            TaskRunRow.status.in_(("failed", "stopped", "success")),
            func.jsonb_array_length(TaskRunRow.trace) > 0,
            sort=[("started_at", DESCENDING), ("id", DESCENDING)],
            limit=limit,
        )

    async def done_by_agent(
        self, task_id: str, user_id: str, task_hash: str, *, limit: int
    ) -> list[TaskRunDocument]:
        """Return a task's newest runs the agent did well for the same words, their calls on record."""
        return await self._find(
            *_done_by_agent(task_id, user_id, task_hash),
            sort=[("started_at", DESCENDING), ("id", DESCENDING)],
            limit=limit,
        )

    async def count_done_by_agent(self, task_id: str, user_id: str, task_hash: str) -> int:
        """Count the runs done_by_agent reads from."""
        return await self._count(*_done_by_agent(task_id, user_id, task_hash))

    async def live(self, task_id: str) -> TaskRunDocument | None:
        """Return the run a task is in the middle of."""
        return await self._find_one(TaskRunRow.task_id == task_id, TaskRunRow.status == "running")

    async def get_any(self, run_id: str) -> TaskRunDocument | None:
        """Read a run by its id alone, for the worker that was handed only that."""
        return await self._find_one(TaskRunRow.id == run_id)

    async def begin(
        self, run_id: str, *, now: datetime, lease_expires_at: datetime
    ) -> TaskRunDocument | None:
        """Take a started run for this worker; None when another took it or it has ended."""
        return await self._update_one(
            TaskRunUpdate(begun_at=now, lease_expires_at=lease_expires_at),
            TaskRunRow.id == run_id,
            TaskRunRow.status == "running",
            TaskRunRow.begun_at.is_(None),
        )

    async def renew(self, run_id: str, lease_expires_at: datetime) -> bool:
        """Say a run is still alive; False when it has been closed under its worker."""
        renewed = await self._update_one(
            TaskRunUpdate(lease_expires_at=lease_expires_at),
            TaskRunRow.id == run_id,
            TaskRunRow.status == "running",
        )
        return renewed is not None

    async def close(self, run_id: str, end: TaskRunUpdate) -> TaskRunDocument | None:
        """End a live run; None when something else already ended it."""
        return await self._update_one(end, TaskRunRow.id == run_id, TaskRunRow.status == "running")

    async def lost(self, now: datetime, *, limit: int) -> list[TaskRunDocument]:
        """Return the live runs whose worker has gone quiet."""
        return await self._find(
            TaskRunRow.lease_expires_at < now, sort=[("lease_expires_at", ASCENDING)], limit=limit
        )

    async def due_retries(self, now: datetime, *, limit: int) -> list[TaskRunDocument]:
        """Return the failed runs whose next try has come."""
        return await self._find(
            TaskRunRow.retry_at <= now, sort=[("retry_at", ASCENDING)], limit=limit
        )

    async def drop_retry(self, task_id: str) -> None:
        """Forget a task's waiting retry: something newer runs, or nothing should."""
        await self._rowcount(
            update(TaskRunRow)
            .where(TaskRunRow.task_id == task_id, TaskRunRow.retry_at.is_not(None))
            .values(retry_at=None)
        )


task_run_repository = TaskRunRepository()
