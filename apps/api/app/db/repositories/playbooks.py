"""Repository for the playbooks table: one active playbook per workflow.

Global, keyed by the business playbook_id. There is no version history: the agent revises a
playbook by writing the whole body again, so upsert_for_workflow overwrites the workflow's one row
in place and a stale sequence can never be replayed by accident. UNIQUE (workflow_id, user_id)
makes "one per workflow" a property of the data rather than of the callers' timing. Each write is
one statement whose lifecycle arithmetic reads the stored status in SQL.

Uncached: a playbook is read once per run, and the overwrite-on-revise shape is exactly what an
entity cache would misrepresent.
"""

from sqlalchemy import ColumnElement, case, update as sql_update

from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.automation import PlaybookRow
from app.db.typed_sql import typed_sql
from app.models.playbook_models import (
    PlaybookDocument,
    PlaybookRunOutcome,
    PlaybookRunStatus,
    PlaybookUpdate,
)
from app.services.workflow.playbook.lifecycle import HEAL_STATUSES, grows_from_untrusted

#: What a rewrite replaces; playbook_id, created_at and suspect_streak survive it.
_BODY_COLUMNS = (
    "description",
    "steps",
    "workflow_hash",
    "authored_run_id",
    "last_run_status",
    "last_run_reason",
    "updated_at",
)
_HEALING = sorted(status.value for status in HEAL_STATUSES)


def _of_workflow(workflow_id: str, user_id: str) -> list[ColumnElement[bool]]:
    return [PlaybookRow.workflow_id == workflow_id, PlaybookRow.user_id == user_id]


def _heal_attempts_after_rewrite() -> ColumnElement[int]:
    """Return the stored body's heal count after a rewrite, as lifecycle.transition(Rewritten) sets it.

    A heal run's rewrite spends one attempt; a rewrite of a body never replayed keeps the count
    (it is the heal run's, not the body's); any other rewrite starts the count over.
    """
    return typed_sql(
        case(
            (PlaybookRow.last_run_status.in_(_HEALING), PlaybookRow.heal_attempts + 1),
            (
                PlaybookRow.last_run_status == PlaybookRunStatus.NOT_RUN.value,
                PlaybookRow.heal_attempts,
            ),
            else_=0,
        )
    )


def _suspect_streak_after(outcome: PlaybookRunOutcome) -> ColumnElement[int] | int | None:
    """Return the streak a replay outcome leaves, or None when it leaves the stored one.

    A success clears the streak; an outcome that grows an untrusted body's streak grows it only
    when the stored body is not already suspect.
    """
    if outcome.status is PlaybookRunStatus.SUCCESS:
        return 0
    if not grows_from_untrusted(outcome):
        return None
    return typed_sql(
        case(
            (
                PlaybookRow.last_run_status != PlaybookRunStatus.SUSPECT.value,
                PlaybookRow.suspect_streak + 1,
            ),
            else_=PlaybookRow.suspect_streak,
        )
    )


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

    async def get_for_workflow(self, workflow_id: str, user_id: str) -> PlaybookDocument | None:
        """Return the workflow's active playbook, or None when it has never been written."""
        return await self._find_one(*_of_workflow(workflow_id, user_id))

    async def upsert_for_workflow(self, playbook: PlaybookDocument) -> PlaybookDocument:
        """Write the workflow's playbook, replacing whatever it had, in one statement.

        A revision resets the run outcome (status and reason) and bumps the revision; its heal
        count follows the stored status (see _heal_attempts_after_rewrite). The suspect streak
        survives a rewrite on purpose: a playbook that keeps coming back suspect must still
        reach the limit. playbook_id and created_at are only ever set on insert.
        """
        fresh = playbook.model_copy(
            update={
                "last_run_status": PlaybookRunStatus.NOT_RUN,
                "last_run_reason": None,
                "suspect_streak": 0,
                "heal_attempts": 0,
                "revision": 1,
            }
        )
        insert = self._insert_statement(fresh)
        statement = insert.on_conflict_do_update(
            index_elements=[PlaybookRow.workflow_id, PlaybookRow.user_id],
            set_={
                **{name: insert.excluded[name] for name in _BODY_COLUMNS},
                "revision": PlaybookRow.revision + 1,
                "heal_attempts": _heal_attempts_after_rewrite(),
            },
        ).returning(*self._document_columns())
        stored = await self._one(statement)
        if stored is None:
            raise RepositoryError(
                f"playbook upsert for workflow {playbook.workflow_id} returned no row"
            )
        return stored

    async def record_run_outcome(
        self,
        workflow_id: str,
        user_id: str,
        outcome: PlaybookRunOutcome,
        *,
        playbook_id: str | None = None,
        revision: int | None = None,
    ) -> PlaybookDocument | None:
        """Record how the replay that just finished went.

        A suspect outcome does not move the playbook toward deletion (only the deterministic
        record check does). playbook_id and revision scope the write to the body that was
        actually replayed: a rewrite keeps the id but bumps the revision.
        """
        where = _of_workflow(workflow_id, user_id)
        if playbook_id is not None:
            where.append(PlaybookRow.playbook_id == playbook_id)
        if revision is not None:
            where.append(PlaybookRow.revision == revision)
        values: dict[str, object] = {
            "last_run_status": outcome.status.value,
            "last_run_reason": (
                None if outcome.status is PlaybookRunStatus.SUCCESS else outcome.reason
            ),
        }
        streak = _suspect_streak_after(outcome)
        if streak is not None:
            values["suspect_streak"] = streak
        return await self._set(values, *where)

    async def increment_heal_attempts(
        self, workflow_id: str, user_id: str, *, playbook_id: str, revision: int | None = None
    ) -> PlaybookDocument | None:
        """Count one completed heal run against the body it was healing.

        revision scopes the count to that body: a heal run that rewrote the playbook bumped the
        revision, and its attempt must not land on the new body. None when the body is no
        longer the workflow's.
        """
        where = [*_of_workflow(workflow_id, user_id), PlaybookRow.playbook_id == playbook_id]
        if revision is not None:
            where.append(PlaybookRow.revision == revision)
        return await self._set({"heal_attempts": PlaybookRow.heal_attempts + 1}, *where)

    async def delete_for_workflow(self, workflow_id: str, user_id: str) -> bool:
        """Drop the workflow's playbook. False when there was none."""
        return await self._delete_where(*_of_workflow(workflow_id, user_id)) > 0

    async def delete_revision(
        self, workflow_id: str, user_id: str, *, playbook_id: str, revision: int
    ) -> bool:
        """Drop one body the worker has given up on, and only that body.

        Keyed on the revision as well as the id: a heal run rewrites in place and bumps the
        revision, so a discard decided against the old body must not take the replacement with
        it. False when that body is already gone, replaced or not.
        """
        return await self._remove(
            playbook_id, *_of_workflow(workflow_id, user_id), PlaybookRow.revision == revision
        )


playbook_repository = PlaybooksRepository()
