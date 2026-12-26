"""Repository for the task_asks table: what each task has ready for the user to say yes to, or to read."""

from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import exists, func
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.task_work import TaskCompleter
from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.tasks import TaskAskRow, TaskRow
from app.models.task_ask_models import AskDraft, KeptAsk, KeptAskUpdate


class TaskAskRepository(UserScopedPostgresRepository[KeptAsk, KeptAskUpdate]):
    table = TaskAskRow
    document_model = KeptAsk
    update_model = KeptAskUpdate
    uses_object_id = False
    identity_field = "task_id"

    async def of_open_tasks(self, user_id: str) -> dict[str, KeptAsk]:
        """Return what each of the user's unfinished tasks has ready, by task."""
        is_open = exists().where(TaskRow.id == TaskAskRow.task_id, TaskRow.completed_at.is_(None))
        found = await self._find(TaskAskRow.user_id == user_id, is_open)
        return {ask.task_id: ask for ask in found}

    async def of_tasks(self, user_id: str, task_ids: Sequence[str]) -> list[KeptAsk]:
        """Return what these tasks have ready, or had when the user last answered them."""
        return await self._find(TaskAskRow.user_id == user_id, TaskAskRow.task_id.in_(task_ids))

    async def to_read(self, user_id: str, finished_since: datetime) -> dict[str, KeptAsk]:
        """Return what GAIA made and the user has not read yet, by the task it finished."""
        gaia_finished = exists().where(
            TaskRow.id == TaskAskRow.task_id,
            TaskRow.completed_by == TaskCompleter.GAIA.value,
            TaskRow.completed_at >= finished_since,
        )
        found = await self._find(
            TaskAskRow.user_id == user_id, TaskAskRow.result.is_not(None), gaia_finished
        )
        return {ask.task_id: ask for ask in found}

    async def was_read(self, user_id: str, task_id: str) -> bool:
        """Put away what GAIA made once it was read; False when nothing was there to read."""
        gone = await self._delete_where(
            TaskAskRow.user_id == user_id,
            TaskAskRow.task_id == task_id,
            TaskAskRow.result.is_not(None),
        )
        return gone > 0

    async def keep(self, ask: KeptAsk) -> None:
        """Keep a task's ask in place of the one it had, unless that is a mail on its way out.

        What the user answered before stays with it, and the message that began it unless this one has its own.
        """
        row = self._insert_values(ask)
        kept = pg_insert(TaskAskRow).values(row)
        stays = {
            "answered": TaskAskRow.answered,
            "mail": func.coalesce(kept.excluded.mail, TaskAskRow.mail),
        }
        await self._execute(
            kept.on_conflict_do_update(
                index_elements=[TaskAskRow.task_id],
                set_={name: kept.excluded[name] for name in row if name != self.identity_field}
                | stays,
                where=TaskAskRow.send_at.is_(None),
            )
        )

    async def going_out(self, user_id: str, after: datetime) -> dict[str, KeptAsk]:
        """Return the mails that leave later than after unless they are stopped, by task."""
        found = await self._find(TaskAskRow.user_id == user_id, TaskAskRow.send_at > after)
        return {ask.task_id: ask for ask in found}

    async def is_going_out(self, user_id: str, task_id: str) -> bool:
        """Whether the user said yes to a task's mail and it has not left yet."""
        return await self._exists(
            TaskAskRow.user_id == user_id,
            TaskAskRow.task_id == task_id,
            TaskAskRow.send_at.is_not(None),
        )

    async def hold_to_send(self, ask: KeptAsk, draft: AskDraft, wait: timedelta) -> KeptAsk | None:
        """Have an ask's draft go out once the hold is over; None when it is on its way already."""
        said_yes = self._update_statement(
            KeptAskUpdate(draft=draft, problem=None),
            TaskAskRow.task_id == ask.task_id,
            TaskAskRow.user_id == ask.user_id,
            TaskAskRow.send_at.is_(None),
        )
        return await self._one(said_yes.values(send_at=func.now() + wait))

    async def take_back(self, user_id: str, task_id: str) -> bool:
        """Stop a draft that is still held; False once it is on its way."""
        kept = await self._update_one(
            KeptAskUpdate(send_at=None),
            TaskAskRow.task_id == task_id,
            TaskAskRow.user_id == user_id,
            TaskAskRow.send_at > func.now(),
        )
        return kept is not None


task_ask_repository = TaskAskRepository()
