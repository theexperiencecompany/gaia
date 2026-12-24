"""Repository for the playbooks table: one active playbook per task.

Global, keyed by the business playbook_id. There is no version history: a playbook is revised by
writing the whole body again, so upsert_for_task overwrites the task's one row in place and a
stale sequence can never be replayed by accident. UNIQUE (task_id, user_id) makes "one per task" a
property of the data rather than of the callers' timing.

Uncached: a playbook is read once per run, and the overwrite-on-revise shape is exactly what an
entity cache would misrepresent.
"""

from sqlalchemy import ColumnElement, update as sql_update

from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.automation import PlaybookRow
from app.models.playbook_models import (
    PlaybookDocument,
    PlaybookRunOutcome,
    PlaybookRunStatus,
    PlaybookUpdate,
)

#: What a rewrite replaces; playbook_id, created_at and breaks survive it.
_BODY_COLUMNS = (
    "description",
    "steps",
    "task_hash",
    "authored_run_id",
    "last_run_status",
    "last_run_reason",
    "updated_at",
)


def _of_task(task_id: str, user_id: str) -> list[ColumnElement[bool]]:
    return [PlaybookRow.task_id == task_id, PlaybookRow.user_id == user_id]


class PlaybooksRepository(PostgresRepository[PlaybookDocument, PlaybookUpdate]):
    table = PlaybookRow
    document_model = PlaybookDocument
    update_model = PlaybookUpdate
    uses_object_id = True
    identity_field = "playbook_id"

    async def _set(
        self, values: dict[str, object], *where: ColumnElement[bool]
    ) -> PlaybookDocument | None:
        statement = (
            sql_update(PlaybookRow)
            .where(*where)
            .values(dict(values))
            .returning(*self._document_columns())
        )
        return await self._one(statement)

    async def get_for_task(self, task_id: str, user_id: str) -> PlaybookDocument | None:
        """Return the task's active playbook, or None when it has never been written."""
        return await self._find_one(*_of_task(task_id, user_id))

    async def upsert_for_task(self, playbook: PlaybookDocument) -> PlaybookDocument:
        """Write the task's playbook, replacing whatever it had, in one statement.

        A rewrite resets the run outcome and bumps the revision. The breaks survive it on
        purpose: bodies that keep breaking must reach the limit. playbook_id and created_at are
        only ever set on insert.
        """
        fresh = playbook.model_copy(
            update={
                "last_run_status": PlaybookRunStatus.NOT_RUN,
                "last_run_reason": None,
                "breaks": 0,
                "revision": 1,
            }
        )
        insert = self._insert_statement(fresh)
        statement = insert.on_conflict_do_update(
            index_elements=[PlaybookRow.task_id, PlaybookRow.user_id],
            set_={
                **{name: insert.excluded[name] for name in _BODY_COLUMNS},
                "revision": PlaybookRow.revision + 1,
            },
        ).returning(*self._document_columns())
        stored = await self._one(statement)
        if stored is None:
            raise RepositoryError(f"playbook upsert for task {playbook.task_id} returned no row")
        return stored

    async def record_run_outcome(
        self,
        task_id: str,
        user_id: str,
        outcome: PlaybookRunOutcome,
        *,
        playbook_id: str | None = None,
        revision: int | None = None,
    ) -> PlaybookDocument | None:
        """Record how the replay that just finished went: a clean one clears the breaks, any other adds one.

        playbook_id and revision scope the write to the body that was actually replayed: a rewrite
        keeps the id but bumps the revision.
        """
        where = _of_task(task_id, user_id)
        if playbook_id is not None:
            where.append(PlaybookRow.playbook_id == playbook_id)
        if revision is not None:
            where.append(PlaybookRow.revision == revision)
        went_well = outcome.status is PlaybookRunStatus.SUCCESS
        return await self._set(
            {
                "last_run_status": outcome.status.value,
                "last_run_reason": None if went_well else outcome.reason,
                "breaks": 0 if went_well else PlaybookRow.breaks + 1,
            },
            *where,
        )

    async def delete_revision(
        self, task_id: str, user_id: str, *, playbook_id: str, revision: int
    ) -> bool:
        """Drop one body the worker has given up on, and only that body.

        Keyed on the revision as well as the id, so a discard decided against the old body does
        not take its replacement with it. False when that body is already gone, replaced or not.
        """
        return await self._remove(
            playbook_id, *_of_task(task_id, user_id), PlaybookRow.revision == revision
        )


playbook_repository = PlaybooksRepository()
