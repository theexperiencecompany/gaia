"""PlaybooksRepository on real Postgres: one playbook per workflow, its lifecycle written in SQL.

The invariant the design rests on is one active playbook per workflow with no version history,
so an overwrite leaves exactly one row behind and a user can never reach another user's. Each
write's lifecycle arithmetic is checked against lifecycle.transition for every stored status.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.workflows import WorkflowDelivery
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.playbooks import PlaybooksRepository
from app.db.repositories.workflows import workflow_repository
from app.models.playbook_models import (
    AskSlot,
    ForEachStep,
    PlaybookDocument,
    PlaybookRunOutcome,
    PlaybookRunStatus,
    PlaybookUpdate,
    ToolStep,
)
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument
from app.services.workflow.playbook.lifecycle import (
    PlaybookLifecycle,
    Replayed,
    Rewritten,
    transition,
)
from app.utils.errors import EmptyUpdateError

WORKFLOW_ID = "wf_contract01"
USER_ID = "6812f0b3c9a14e2b7d5a9e01"
ATTACKER = "6812f0b3c9a14e2b7d5a9e02"
_OUTCOMES = (
    PlaybookRunOutcome(PlaybookRunStatus.SUCCESS),
    PlaybookRunOutcome(PlaybookRunStatus.FAILED, reason="stopped"),
    PlaybookRunOutcome(PlaybookRunStatus.SUSPECT, reason="empty"),
    PlaybookRunOutcome(PlaybookRunStatus.SUSPECT, reason="opinion", counts_toward_streak=False),
)

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> PlaybooksRepository:
    for user in (USER_ID, ATTACKER):
        await make_user(user)
    await workflow_repository.create(
        WorkflowDocument(
            id=WORKFLOW_ID,
            user_id=USER_ID,
            title="Digest",
            prompt="p",
            steps=[],
            trigger_config=TriggerConfig(type=TriggerType.MANUAL),
            delivery=WorkflowDelivery.NOW,
        )
    )
    return PlaybooksRepository()


def make_doc(**overrides: object) -> PlaybookDocument:
    now = datetime.now(UTC)
    data: dict[str, object] = {
        "workflow_id": WORKFLOW_ID,
        "user_id": USER_ID,
        "workflow_hash": "hash-1",
        "description": "first",
        "steps": [{"id": "one", "tool": "list_events", "args": {"calendar_id": "primary"}}],
        "result_brief": "s",
        "created_at": now,
        "updated_at": now,
    }
    data.update(overrides)
    return PlaybookDocument.model_validate(data)


async def _rows(engine: AsyncEngine) -> int:
    async with engine.begin() as connection:
        count = (
            await connection.execute(
                text("SELECT count(*) FROM playbooks WHERE workflow_id = :id"), {"id": WORKFLOW_ID}
            )
        ).scalar_one()
    assert isinstance(count, int)
    return count


async def _stored_in(
    engine: AsyncEngine, status: PlaybookRunStatus, *, streak: int, attempts: int
) -> None:
    """Put the workflow's playbook in a lifecycle state behind the repository."""
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE playbooks SET last_run_status = :status, last_run_reason = 'old',"
                " suspect_streak = :streak, heal_attempts = :attempts WHERE workflow_id = :id"
            ),
            {"status": status.value, "streak": streak, "attempts": attempts, "id": WORKFLOW_ID},
        )


class TestReadAndOwnership:
    async def test_create_then_get_for_workflow_roundtrips_every_field(
        self, repo: PlaybooksRepository
    ) -> None:
        created = await repo.create(make_doc())
        assert await repo.get_for_workflow(WORKFLOW_ID, USER_ID) == created

    async def test_a_missing_or_another_users_playbook_is_none(
        self, repo: PlaybooksRepository
    ) -> None:
        await repo.create(make_doc())
        assert await repo.get_for_workflow("wf_nothing", USER_ID) is None
        assert await repo.get_for_workflow(WORKFLOW_ID, ATTACKER) is None

    async def test_a_second_row_for_the_workflow_is_refused(
        self, repo: PlaybooksRepository
    ) -> None:
        await repo.create(make_doc())
        with pytest.raises(AlreadyExistsError):
            await repo.create(make_doc(description="duplicate"))

    async def test_a_for_each_over_an_ask_slot_survives_the_write_and_the_read(
        self, repo: PlaybooksRepository
    ) -> None:
        """Regression: an AskSlot stored under its field name, not its alias, refused its own read."""
        stored = await repo.upsert_for_workflow(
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

        read = await repo.get_for_workflow(WORKFLOW_ID, USER_ID)

        assert read is not None and read.steps == stored.steps
        loop = read.steps[1]
        assert isinstance(loop, ForEachStep) and isinstance(loop.for_each, AskSlot)
        assert loop.for_each.prompt == "the overdue ones"

    async def test_an_empty_update_is_refused(self, repo: PlaybooksRepository) -> None:
        created = await repo.create(make_doc())
        with pytest.raises(EmptyUpdateError):
            await repo.update(created.playbook_id, PlaybookUpdate())

    async def test_the_playbook_goes_with_its_workflow(
        self, repo: PlaybooksRepository, pg_engine: AsyncEngine
    ) -> None:
        await repo.create(make_doc())
        assert await workflow_repository.delete_for_user(WORKFLOW_ID, USER_ID)
        assert await _rows(pg_engine) == 0


class TestUpsert:
    async def test_a_first_write_inserts_revision_one(
        self, repo: PlaybooksRepository, pg_engine: AsyncEngine
    ) -> None:
        doc = make_doc()
        stored = await repo.upsert_for_workflow(doc)
        assert (stored.playbook_id, stored.revision, stored.heal_attempts) == (
            doc.playbook_id,
            1,
            0,
        )
        assert stored.last_run_status is PlaybookRunStatus.NOT_RUN
        assert await _rows(pg_engine) == 1

    async def test_a_first_write_ignores_the_outcome_the_caller_carried(
        self, repo: PlaybooksRepository
    ) -> None:
        carried = make_doc(
            last_run_status=PlaybookRunStatus.SUCCESS, last_run_reason="old", heal_attempts=3
        )

        stored = await repo.upsert_for_workflow(carried)

        assert (stored.last_run_status, stored.last_run_reason, stored.heal_attempts) == (
            PlaybookRunStatus.NOT_RUN,
            None,
            0,
        )

    async def test_an_upsert_that_returns_no_row_is_an_error(
        self, repo: PlaybooksRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(repo, "_one", AsyncMock(return_value=None))

        with pytest.raises(RepositoryError, match=f"workflow {WORKFLOW_ID} returned no row"):
            await repo.upsert_for_workflow(make_doc())

    async def test_a_rewrite_overwrites_in_place_keeping_the_id_and_created_at(
        self, repo: PlaybooksRepository, pg_engine: AsyncEngine
    ) -> None:
        first = await repo.upsert_for_workflow(make_doc())
        second = await repo.upsert_for_workflow(
            make_doc(description="second", workflow_hash="hash-2", authored_run_id="run_2")
        )

        assert (second.playbook_id, second.created_at, second.revision) == (
            first.playbook_id,
            first.created_at,
            2,
        )
        assert (second.description, second.workflow_hash, second.authored_run_id) == (
            "second",
            "hash-2",
            "run_2",
        )
        assert await _rows(pg_engine) == 1

    @pytest.mark.parametrize("prior", list(PlaybookRunStatus))
    async def test_a_rewrite_lands_on_the_lifecycle_transition(
        self, repo: PlaybooksRepository, pg_engine: AsyncEngine, prior: PlaybookRunStatus
    ) -> None:
        await repo.upsert_for_workflow(make_doc())
        await _stored_in(pg_engine, prior, streak=2, attempts=1)
        before = PlaybookLifecycle(
            status=prior, reason="old", suspect_streak=2, heal_attempts=1, revision=1
        )

        stored = await repo.upsert_for_workflow(make_doc(description="rewritten"))

        expected = transition(before, Rewritten())
        assert PlaybookLifecycle.of(stored) == expected

    async def test_a_heal_and_its_trusted_follow_up(self, repo: PlaybooksRepository) -> None:
        await repo.upsert_for_workflow(make_doc())
        await repo.record_run_outcome(
            WORKFLOW_ID, USER_ID, PlaybookRunOutcome(PlaybookRunStatus.FAILED, reason="stopped")
        )
        healed = await repo.upsert_for_workflow(make_doc(description="second"))
        again = await repo.upsert_for_workflow(make_doc(description="second, fixed"))
        await repo.record_run_outcome(
            WORKFLOW_ID, USER_ID, PlaybookRunOutcome(PlaybookRunStatus.SUCCESS)
        )
        trusted = await repo.upsert_for_workflow(make_doc(description="third"))

        assert [(p.heal_attempts, p.revision) for p in (healed, again, trusted)] == [
            (1, 2),
            (1, 3),
            (0, 4),
        ]


class TestRunOutcome:
    @pytest.mark.parametrize(
        ("prior", "outcome"),
        [(prior, outcome) for prior in PlaybookRunStatus for outcome in _OUTCOMES],
    )
    async def test_recording_an_outcome_lands_on_the_lifecycle_transition(
        self,
        repo: PlaybooksRepository,
        pg_engine: AsyncEngine,
        prior: PlaybookRunStatus,
        outcome: PlaybookRunOutcome,
    ) -> None:
        await repo.create(make_doc())
        await _stored_in(pg_engine, prior, streak=1, attempts=1)
        before = PlaybookLifecycle(
            status=prior, reason="old", suspect_streak=1, heal_attempts=1, revision=0
        )

        stored = await repo.record_run_outcome(WORKFLOW_ID, USER_ID, outcome)

        assert stored is not None
        assert PlaybookLifecycle.of(stored) == transition(before, Replayed(outcome))

    async def test_suspect_runs_grow_the_streak_until_a_success_resets_it(
        self, repo: PlaybooksRepository
    ) -> None:
        await repo.create(make_doc())
        suspect = PlaybookRunOutcome(PlaybookRunStatus.SUSPECT, reason="empty")
        first = await repo.record_run_outcome(WORKFLOW_ID, USER_ID, suspect)
        repeated = await repo.record_run_outcome(WORKFLOW_ID, USER_ID, suspect)
        await repo.upsert_for_workflow(make_doc(description="healed"))
        second = await repo.record_run_outcome(WORKFLOW_ID, USER_ID, suspect)
        cleared = await repo.record_run_outcome(
            WORKFLOW_ID, USER_ID, PlaybookRunOutcome(PlaybookRunStatus.SUCCESS)
        )

        assert [p.suspect_streak for p in (first, repeated, second, cleared) if p] == [1, 1, 2, 0]
        assert cleared is not None and cleared.last_run_reason is None
        assert await repo.get_for_workflow(WORKFLOW_ID, USER_ID) == cleared

    async def test_an_outcome_is_scoped_to_the_replayed_body(
        self, repo: PlaybooksRepository
    ) -> None:
        """A rewrite keeps the id; a replay finishing after it must not stamp the new body."""
        replayed = await repo.upsert_for_workflow(make_doc())
        rewritten = await repo.upsert_for_workflow(make_doc(description="second"))

        stale = await repo.record_run_outcome(
            WORKFLOW_ID,
            USER_ID,
            PlaybookRunOutcome(PlaybookRunStatus.SUSPECT, reason="empty"),
            playbook_id=replayed.playbook_id,
            revision=replayed.revision,
        )
        other_id = await repo.record_run_outcome(
            WORKFLOW_ID,
            USER_ID,
            PlaybookRunOutcome(PlaybookRunStatus.FAILED),
            playbook_id="pb_not_this",
        )
        current = await repo.record_run_outcome(
            WORKFLOW_ID,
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

        assert await repo.record_run_outcome(WORKFLOW_ID, ATTACKER, success) is None
        assert await repo.record_run_outcome("wf_nothing", USER_ID, success) is None
        assert await repo.get_for_workflow(WORKFLOW_ID, USER_ID) == created


class TestHealAttemptsAndDeletes:
    async def test_a_heal_attempt_counts_on_the_body_it_healed_only(
        self, repo: PlaybooksRepository
    ) -> None:
        first = await repo.upsert_for_workflow(make_doc())
        counted = await repo.increment_heal_attempts(
            WORKFLOW_ID, USER_ID, playbook_id=first.playbook_id
        )
        second = await repo.upsert_for_workflow(make_doc(description="rewritten"))
        stale = await repo.increment_heal_attempts(
            WORKFLOW_ID, USER_ID, playbook_id=first.playbook_id, revision=first.revision
        )

        current = await repo.increment_heal_attempts(
            WORKFLOW_ID, USER_ID, playbook_id=second.playbook_id, revision=second.revision
        )

        assert counted is not None and counted.heal_attempts == 1
        assert current is not None and current.heal_attempts == 2
        assert stale is None
        assert (second.revision, second.heal_attempts) == (2, 1)
        assert (
            await repo.increment_heal_attempts(WORKFLOW_ID, USER_ID, playbook_id="pb_not_this")
            is None
        )
        assert (
            await repo.increment_heal_attempts(WORKFLOW_ID, ATTACKER, playbook_id=first.playbook_id)
            is None
        )

    async def test_delete_for_workflow_removes_it_then_reports_false(
        self, repo: PlaybooksRepository
    ) -> None:
        created = await repo.create(make_doc())
        assert await repo.delete_for_workflow(WORKFLOW_ID, ATTACKER) is False
        assert await repo.get_for_workflow(WORKFLOW_ID, USER_ID) == created
        assert await repo.delete_for_workflow(WORKFLOW_ID, USER_ID) is True
        assert await repo.get_for_workflow(WORKFLOW_ID, USER_ID) is None
        assert await repo.delete_for_workflow(WORKFLOW_ID, USER_ID) is False

    async def test_delete_revision_removes_only_the_body_it_was_told(
        self, repo: PlaybooksRepository
    ) -> None:
        """A heal rewrites in place and bumps the revision; a discard of the old body leaves the new one."""
        created = await repo.upsert_for_workflow(make_doc())
        rewritten = await repo.upsert_for_workflow(make_doc(description="rewritten"))

        assert not await repo.delete_revision(
            WORKFLOW_ID, USER_ID, playbook_id=created.playbook_id, revision=created.revision
        )
        assert not await repo.delete_revision(
            WORKFLOW_ID, ATTACKER, playbook_id=rewritten.playbook_id, revision=rewritten.revision
        )
        assert await repo.get_for_workflow(WORKFLOW_ID, USER_ID) == rewritten
        assert await repo.delete_revision(
            WORKFLOW_ID, USER_ID, playbook_id=rewritten.playbook_id, revision=rewritten.revision
        )
        assert await repo.get_for_workflow(WORKFLOW_ID, USER_ID) is None
