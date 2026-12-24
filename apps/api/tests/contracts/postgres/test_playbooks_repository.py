"""PlaybooksRepository on real Postgres: one playbook per task, and how many of them broke in a row.

The invariant the design rests on is one active playbook per task with no version history,
so an overwrite leaves exactly one row behind and a user can never reach another user's.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.tasks import TaskAssignee
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.playbooks import PlaybooksRepository
from app.db.repositories.tasks import task_repository
from app.models.playbook_models import (
    AskSlot,
    ForEachStep,
    PlaybookDocument,
    PlaybookRunOutcome,
    PlaybookRunStatus,
    PlaybookUpdate,
    ToolStep,
)
from app.models.task_models import TaskDocument
from app.utils.errors import EmptyUpdateError

TASK_ID = "task_contract01"
USER_ID = "6812f0b3c9a14e2b7d5a9e01"
ATTACKER = "6812f0b3c9a14e2b7d5a9e02"

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> PlaybooksRepository:
    for user in (USER_ID, ATTACKER):
        await make_user(user)
    await task_repository.create(
        TaskDocument(id=TASK_ID, user_id=USER_ID, title="Digest", assignee=TaskAssignee.GAIA)
    )
    return PlaybooksRepository()


def make_doc(**overrides: object) -> PlaybookDocument:
    now = datetime.now(UTC)
    data: dict[str, object] = {
        "task_id": TASK_ID,
        "user_id": USER_ID,
        "task_hash": "hash-1",
        "description": "first",
        "steps": [{"id": "one", "tool": "list_events", "args": {"calendar_id": "primary"}}],
        "created_at": now,
        "updated_at": now,
    }
    data.update(overrides)
    return PlaybookDocument.model_validate(data)


async def _rows(engine: AsyncEngine) -> int:
    async with engine.begin() as connection:
        count = (
            await connection.execute(
                text("SELECT count(*) FROM playbooks WHERE task_id = :id"), {"id": TASK_ID}
            )
        ).scalar_one()
    assert isinstance(count, int)
    return count


class TestReadAndOwnership:
    async def test_create_then_get_for_task_roundtrips_every_field(
        self, repo: PlaybooksRepository
    ) -> None:
        created = await repo.create(make_doc())
        assert await repo.get_for_task(TASK_ID, USER_ID) == created

    async def test_a_missing_or_another_users_playbook_is_none(
        self, repo: PlaybooksRepository
    ) -> None:
        await repo.create(make_doc())
        assert await repo.get_for_task("task_nothing", USER_ID) is None
        assert await repo.get_for_task(TASK_ID, ATTACKER) is None

    async def test_a_second_row_for_the_task_is_refused(self, repo: PlaybooksRepository) -> None:
        await repo.create(make_doc())
        with pytest.raises(AlreadyExistsError):
            await repo.create(make_doc(description="duplicate"))

    async def test_a_for_each_over_an_ask_slot_survives_the_write_and_the_read(
        self, repo: PlaybooksRepository
    ) -> None:
        """Regression: an AskSlot stored under its field name, not its alias, refused its own read."""
        stored = await repo.upsert_for_task(
            make_doc(
                steps=[
                    ToolStep(id="ls", tool="list_todos", args={}),
                    ForEachStep(
                        id="mark",
                        tool="update_todo",
                        args={"todo_id": "$item.id"},
                        for_each=AskSlot.model_validate({"$ask": "the overdue ones"}),
                        max_items=5,
                    ),
                ]
            )
        )

        read = await repo.get_for_task(TASK_ID, USER_ID)

        assert read is not None and read.steps == stored.steps
        loop = read.steps[1]
        assert isinstance(loop, ForEachStep) and isinstance(loop.for_each, AskSlot)
        assert loop.for_each.prompt == "the overdue ones"

    async def test_an_empty_update_is_refused(self, repo: PlaybooksRepository) -> None:
        created = await repo.create(make_doc())
        with pytest.raises(EmptyUpdateError):
            await repo.update(created.playbook_id, PlaybookUpdate())

    async def test_the_playbook_goes_with_its_task(
        self, repo: PlaybooksRepository, pg_engine: AsyncEngine
    ) -> None:
        await repo.create(make_doc())
        assert await task_repository.delete(TASK_ID, user_id=USER_ID)
        assert await _rows(pg_engine) == 0


class TestUpsert:
    async def test_a_first_write_inserts_revision_one(
        self, repo: PlaybooksRepository, pg_engine: AsyncEngine
    ) -> None:
        doc = make_doc()
        stored = await repo.upsert_for_task(doc)
        assert (stored.playbook_id, stored.revision, stored.breaks) == (doc.playbook_id, 1, 0)
        assert stored.last_run_status is PlaybookRunStatus.NOT_RUN
        assert await _rows(pg_engine) == 1

    async def test_a_first_write_ignores_the_outcome_the_caller_carried(
        self, repo: PlaybooksRepository
    ) -> None:
        carried = make_doc(
            last_run_status=PlaybookRunStatus.SUCCESS, last_run_reason="old", breaks=2
        )

        stored = await repo.upsert_for_task(carried)

        assert (stored.last_run_status, stored.last_run_reason, stored.breaks) == (
            PlaybookRunStatus.NOT_RUN,
            None,
            0,
        )

    async def test_an_upsert_that_returns_no_row_is_an_error(
        self, repo: PlaybooksRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(repo, "_one", AsyncMock(return_value=None))

        with pytest.raises(RepositoryError, match=f"task {TASK_ID} returned no row"):
            await repo.upsert_for_task(make_doc())

    async def test_a_rewrite_overwrites_in_place_keeping_the_id_and_created_at(
        self, repo: PlaybooksRepository, pg_engine: AsyncEngine
    ) -> None:
        first = await repo.upsert_for_task(make_doc())
        second = await repo.upsert_for_task(
            make_doc(description="second", task_hash="hash-2", authored_run_id="run_2")
        )

        assert (second.playbook_id, second.created_at, second.revision) == (
            first.playbook_id,
            first.created_at,
            2,
        )
        assert (second.description, second.task_hash, second.authored_run_id) == (
            "second",
            "hash-2",
            "run_2",
        )
        assert await _rows(pg_engine) == 1


class TestRunOutcome:
    @pytest.mark.parametrize("broke", [PlaybookRunStatus.FAILED, PlaybookRunStatus.SUSPECT])
    async def test_bodies_that_break_one_after_another_are_counted_until_one_holds(
        self, repo: PlaybooksRepository, broke: PlaybookRunStatus
    ) -> None:
        breaks: list[int] = []
        for body in ("first", "second", "third"):
            written = await repo.upsert_for_task(make_doc(description=body))
            # A new body starts trusted, and carries how many before it broke.
            assert (written.last_run_status, written.last_run_reason) == (
                PlaybookRunStatus.NOT_RUN,
                None,
            )
            replayed = await repo.record_run_outcome(
                TASK_ID, USER_ID, PlaybookRunOutcome(broke, reason="empty")
            )
            assert replayed is not None and replayed.last_run_reason == "empty"
            breaks.append(replayed.breaks)
        assert breaks == [1, 2, 3]

        await repo.upsert_for_task(make_doc(description="fourth"))
        held = await repo.record_run_outcome(
            TASK_ID, USER_ID, PlaybookRunOutcome(PlaybookRunStatus.SUCCESS, reason="ignored")
        )
        assert held is not None
        assert (held.breaks, held.last_run_reason) == (0, None)
        assert await repo.get_for_task(TASK_ID, USER_ID) == held

    async def test_an_outcome_is_scoped_to_the_replayed_body(
        self, repo: PlaybooksRepository
    ) -> None:
        """A rewrite keeps the id; a replay finishing after it must not stamp the new body."""
        replayed = await repo.upsert_for_task(make_doc())
        rewritten = await repo.upsert_for_task(make_doc(description="second"))

        stale = await repo.record_run_outcome(
            TASK_ID,
            USER_ID,
            PlaybookRunOutcome(PlaybookRunStatus.SUSPECT, reason="empty"),
            playbook_id=replayed.playbook_id,
            revision=replayed.revision,
        )
        other_id = await repo.record_run_outcome(
            TASK_ID,
            USER_ID,
            PlaybookRunOutcome(PlaybookRunStatus.FAILED),
            playbook_id="pb_not_this",
        )
        current = await repo.record_run_outcome(
            TASK_ID,
            USER_ID,
            PlaybookRunOutcome(PlaybookRunStatus.SUCCESS),
            playbook_id=rewritten.playbook_id,
            revision=rewritten.revision,
        )

        assert (stale, other_id) == (None, None)
        assert current is not None and current.last_run_status is PlaybookRunStatus.SUCCESS

    async def test_no_outcome_reaches_another_user_or_a_missing_playbook(
        self, repo: PlaybooksRepository
    ) -> None:
        created = await repo.create(make_doc())
        success = PlaybookRunOutcome(PlaybookRunStatus.SUCCESS)

        assert await repo.record_run_outcome(TASK_ID, ATTACKER, success) is None
        assert await repo.record_run_outcome("task_nothing", USER_ID, success) is None
        assert await repo.get_for_task(TASK_ID, USER_ID) == created


class TestDeletes:
    async def test_delete_revision_removes_only_the_body_it_was_told(
        self, repo: PlaybooksRepository
    ) -> None:
        """A rewrite keeps the row and bumps the revision; a discard of the old body leaves the new one."""
        created = await repo.upsert_for_task(make_doc())
        rewritten = await repo.upsert_for_task(make_doc(description="rewritten"))

        assert not await repo.delete_revision(
            TASK_ID, USER_ID, playbook_id=created.playbook_id, revision=created.revision
        )
        assert not await repo.delete_revision(
            TASK_ID, ATTACKER, playbook_id=rewritten.playbook_id, revision=rewritten.revision
        )
        assert await repo.get_for_task(TASK_ID, USER_ID) == rewritten
        assert await repo.delete_revision(
            TASK_ID, USER_ID, playbook_id=rewritten.playbook_id, revision=rewritten.revision
        )
        assert await repo.get_for_task(TASK_ID, USER_ID) is None
