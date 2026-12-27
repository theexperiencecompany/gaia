"""Repository for task_events: what reached a task from outside, kept until a run has dealt with it."""

from collections.abc import Collection
from datetime import datetime, timedelta

from sqlalchemy import case, exists, func, inspect, null, or_, select, update

from app.db.repositories.postgres_base import ASCENDING, UserScopedPostgresRepository
from app.db.tables.tasks import TaskEventRow, TaskRow, TaskRunRow
from app.models.task_models import TaskAnswer, TaskEventDocument, TaskEventUpdate
from shared.py.ids import new_object_id

#: The columns rows are read by.
_EVENT = inspect(TaskEventRow).columns
#: Events no run has taken that go together into the next one.
_WAITING = (
    TaskEventRow.handled_at.is_(None),
    TaskEventRow.run_id.is_(None),
    TaskEventRow.ready_at.is_(None),
)
#: Answers, and changes a watch saw.
_WAITING_ANSWER = (
    TaskEventRow.handled_at.is_(None),
    TaskEventRow.run_id.is_(None),
    TaskEventRow.ready_at.is_not(None),
)


class TaskEventRepository(UserScopedPostgresRepository[TaskEventDocument, TaskEventUpdate]):
    table = TaskEventRow
    document_model = TaskEventDocument
    update_model = TaskEventUpdate
    uses_object_id = True
    auto_stamp_timestamps = False

    async def receive(self, event: TaskEventDocument) -> bool:
        """Keep an event; False when its trigger already had it."""
        statement = self._insert_statement(event).on_conflict_do_nothing(
            index_elements=[TaskEventRow.trigger_id, TaskEventRow.event_key]
        )
        return await self._rowcount(statement) > 0

    async def answer(
        self,
        user_id: str,
        task_id: str,
        key: str,
        answer: TaskAnswer,
        now: datetime,
        *,
        wait: timedelta = timedelta(0),
    ) -> bool:
        """Keep what the user gave a task; False when this very answer is already kept.

        Its run starts after wait, so what comes in a burst goes on in one.
        """
        kept = TaskEventDocument(
            id=new_object_id(),
            user_id=user_id,
            task_id=task_id,
            event_key=key,
            payload=answer.model_dump(),
            received_at=now,
            ready_at=now + wait,
        )
        return await self._rowcount(self._insert_statement(kept).on_conflict_do_nothing()) > 0

    async def due_answers(self, now: datetime, *, limit: int) -> list[TaskEventDocument]:
        """Return the answers whose run may start, oldest first.

        A task the user switched off still gets what they answered; one GAIA had to switch off
        waits until its reason is gone.
        """
        is_open = exists().where(
            TaskRow.id == TaskEventRow.task_id,
            TaskRow.completed_at.is_(None),
            TaskRow.pause_reason.is_(None),
        )
        is_running = exists().where(
            TaskRunRow.task_id == TaskEventRow.task_id, TaskRunRow.status == "running"
        )
        return await self._find(
            TaskEventRow.ready_at <= now,
            *_WAITING_ANSWER,
            is_open,
            ~is_running,
            sort=[("ready_at", ASCENDING), ("id", ASCENDING)],
            limit=limit,
        )

    async def waiting_answers(self, task_id: str, *, limit: int) -> list[TaskEventDocument]:
        """Return what the user answered a task that no run has taken, oldest first."""
        return await self._find(
            TaskEventRow.task_id == task_id,
            TaskEventRow.trigger_id.is_(None),
            *_WAITING_ANSWER,
            sort=[("received_at", ASCENDING), ("id", ASCENDING)],
            limit=limit,
        )

    async def answered_tasks(self, task_ids: Collection[str]) -> dict[str, datetime]:
        """Return which of these tasks have an answer that no run has gone on with yet, and when one may."""
        soonest = func.min(TaskEventRow.ready_at).label("soonest")
        rows = await self._rows(
            select(_EVENT.task_id, soonest)
            .where(
                TaskEventRow.task_id.in_(sorted(task_ids)),
                TaskEventRow.trigger_id.is_(None),
                TaskEventRow.tries == 0,
                *_WAITING_ANSWER,
            )
            .group_by(TaskEventRow.task_id)
        )
        return {str(row[_EVENT.task_id]): row[soonest] for row in rows}

    async def given_back(self, task_ids: Collection[str]) -> dict[str, datetime]:
        """Return when each of these tasks goes on again with an answer or a change a run failed over."""
        soonest = func.min(TaskEventRow.ready_at).label("soonest")
        rows = await self._rows(
            select(_EVENT.task_id, soonest)
            .where(
                TaskEventRow.task_id.in_(sorted(task_ids)), TaskEventRow.tries > 0, *_WAITING_ANSWER
            )
            .group_by(TaskEventRow.task_id)
        )
        return {str(row[_EVENT.task_id]): row[soonest] for row in rows}

    async def oldest_given_back(self, task_id: str, soon: datetime) -> TaskEventDocument | None:
        """Return the first answer, or change a watch saw, that a run failed over or that goes on only after soon."""
        return await self._find_one(
            TaskEventRow.task_id == task_id,
            or_(TaskEventRow.tries > 0, TaskEventRow.ready_at > soon),
            *_WAITING_ANSWER,
            sort=[("received_at", ASCENDING), ("id", ASCENDING)],
        )

    async def take_answers(self, event_ids: Collection[str], run_id: str) -> None:
        """Give a run the answers it goes on from. The caller holds the task's lock."""
        await self._rowcount(
            update(TaskEventRow)
            .where(TaskEventRow.id.in_(sorted(event_ids)), *_WAITING_ANSWER)
            .values(run_id=run_id, tries=TaskEventRow.tries + 1)
        )

    async def is_anything_waiting(self, task_id: str) -> bool:
        """Whether an event or answer still waits for a run of the task."""
        return await self._exists(
            TaskEventRow.task_id == task_id,
            TaskEventRow.handled_at.is_(None),
            TaskEventRow.run_id.is_(None),
        )

    async def ready_now(self, task_id: str, now: datetime) -> None:
        """Let a task's waiting answers start at once."""
        await self._rowcount(
            update(TaskEventRow)
            .where(TaskEventRow.task_id == task_id, *_WAITING_ANSWER)
            .values(ready_at=now)
        )

    async def first_waiting(self, task_id: str) -> datetime | None:
        """Return when the oldest event no run has taken arrived."""
        (oldest,) = await self._scalars(
            select(func.min(TaskEventRow.received_at)).where(
                TaskEventRow.task_id == task_id,
                *_WAITING,
            )
        )
        return oldest if isinstance(oldest, datetime) else None

    async def take(self, task_id: str, run_id: str, *, limit: int) -> int:
        """Give a run the oldest waiting events; return how many. The caller holds the task's lock."""
        oldest = (
            select(TaskEventRow.id)
            .where(
                TaskEventRow.task_id == task_id,
                *_WAITING,
            )
            .order_by(TaskEventRow.received_at, TaskEventRow.id)
            .limit(limit)
        )
        return await self._rowcount(
            update(TaskEventRow)
            .where(TaskEventRow.id.in_(oldest.scalar_subquery()))
            .values(run_id=run_id, tries=TaskEventRow.tries + 1)
        )

    async def of_run(self, run_id: str) -> list[TaskEventDocument]:
        """Return the events a run is dealing with, in the order they came."""
        return await self._find(
            TaskEventRow.run_id == run_id, sort=[("received_at", ASCENDING), ("id", ASCENDING)]
        )

    async def can_wait(self, run_id: str) -> bool:
        """Whether nobody waits for what a run finds or asks, so it comes with the user's next brief."""
        answers = [event for event in await self.of_run(run_id) if event.trigger_id is None]
        return any(TaskAnswer.model_validate(answer.payload).can_wait for answer in answers)

    async def handled(self, run_id: str, now: datetime) -> None:
        """Mark a run's events dealt with, which drops what they said."""
        await self._rowcount(
            update(TaskEventRow)
            .where(TaskEventRow.run_id == run_id, TaskEventRow.handled_at.is_(None))
            .values(handled_at=now, payload=null())
        )

    async def give_back(
        self, run_id: str, answers_at: datetime, *, max_tries: int | None = None
    ) -> None:
        """Let a later run take the events this one did not deal with.

        A run that never really started costs them nothing; one that failed used up a try of each,
        and max_tries keeps back the ones that have none left. An answer is due again at answers_at.
        """
        started = max_tries is not None
        within = (TaskEventRow.tries < max_tries,) if max_tries is not None else ()
        await self._rowcount(
            update(TaskEventRow)
            .where(TaskEventRow.run_id == run_id, TaskEventRow.handled_at.is_(None), *within)
            .values(
                run_id=None,
                tries=TaskEventRow.tries - (0 if started else 1),
                ready_at=case((TaskEventRow.ready_at.is_not(None), answers_at)),
            )
        )

    async def waiting_triggers(self, task_ids: Collection[str]) -> set[str]:
        """Return the triggers of task_ids with an event no run has taken."""
        found = await self._scalars(
            select(TaskEventRow.trigger_id)
            .where(
                TaskEventRow.task_id.in_(sorted(task_ids)),
                *_WAITING,
            )
            .distinct()
        )
        return {str(trigger_id) for trigger_id in found}


task_event_repository = TaskEventRepository()
