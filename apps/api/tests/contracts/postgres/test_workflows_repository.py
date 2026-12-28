"""WorkflowsRepository on real Postgres: steps and trigger composed back, owner guards, the scheduler's claims."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.factories import run_outcome
from tests.helpers import ensure_postgres_conversation, present

from app.constants.briefing import BRIEFING_RHYTHM_WORKFLOW_KEYS
from app.constants.notifications import NotificationChannel
from app.constants.trigger_gates import SystemGatePreset
from app.constants.triggers import TRIGGER_EVENT_STAMP_INTERVAL
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.workflow_executions import WorkflowExecutionsRepository
from app.db.repositories.workflows import WorkflowsRepository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.scheduler_models import DeactivationReason, ScheduledTaskStatus, TaskRearm
from app.models.trigger_configs import GmailNewMessageConfig
from app.models.trigger_gate_models import GateSkipRecord, SystemGate
from app.models.workflow_execution_models import WorkflowExecutionDocument, WorkflowExecutionStatus
from app.models.workflow_models import (
    ExploreTemplate,
    SystemWorkflowDefinition,
    TriggerConfig,
    TriggerType,
    WorkflowDocument,
    WorkflowOrigin,
    WorkflowStep,
    WorkflowUpdate,
)
from app.services.system_workflows.registry import UNLISTED_KEYS, UNPAUSABLE_KEYS
from app.services.workflow.scheduler import WorkflowScheduler
from app.utils.errors import EmptyUpdateError
from app.utils.occurrence import parse_occurrence_stamp
from shared.py.ids import new_object_id

OWNER = "6812f0b3c9a14e2b7d5a9c01"
OTHER = "6812f0b3c9a14e2b7d5a9c02"
CREATOR = "6812f0b3c9a14e2b7d5a9c03"
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
_STEP = WorkflowStep(id="s1", title="step", category="gmail", description="d")

pytestmark = pytest.mark.usefixtures("pg_engine")


def _workflow(**overrides: object) -> WorkflowDocument:
    data: dict[str, object] = {
        "user_id": OWNER,
        "title": "Test Workflow",
        "prompt": "do the thing",
        "steps": [_STEP],
        "trigger_config": TriggerConfig(type=TriggerType.MANUAL),
        "delivery": WorkflowDelivery.NOW,
    }
    if overrides.get("is_explore"):
        data["activated"] = False
    data.update(overrides)
    return WorkflowDocument.model_validate(data)


def _scheduled(
    next_run: datetime | None, cron: str | None = "0 9 * * *", **overrides: object
) -> WorkflowDocument:
    """Build a cron workflow whose schedule lives in trigger_config alone."""
    trigger = TriggerConfig(type=TriggerType.SCHEDULE, cron_expression=cron, next_run=next_run)
    return _workflow(trigger_config=trigger, **overrides)


def _integration(name: str = "gmail_new_message", ids: list[str] | None = None) -> TriggerConfig:
    return TriggerConfig(type=TriggerType.INTEGRATION, trigger_name=name, composio_trigger_ids=ids)


@pytest.fixture
async def repo(make_user: MakeUser) -> WorkflowsRepository:
    for user in (OWNER, OTHER):
        await make_user(user)
    return WorkflowsRepository()


async def _sql(engine: AsyncEngine, sql: str, **params: object) -> list[tuple[object, ...]]:
    async with engine.begin() as connection:
        result = await connection.execute(text(sql), params)
        return [tuple(row) for row in result.fetchall()] if result.returns_rows else []


async def _age(engine: AsyncEngine, workflow_ids: list[str], at: datetime) -> None:
    """Set updated_at behind the repository; the rollback trigger stamps now() on UPDATE, so bypass it."""
    async with engine.begin() as connection:
        await connection.execute(text("SET LOCAL session_replication_role = replica"))
        await connection.execute(
            text("UPDATE workflows SET updated_at = :at WHERE id = ANY(:ids)"),
            {"at": at, "ids": workflow_ids},
        )


async def _stored(repo: WorkflowsRepository, workflow_id: str) -> WorkflowDocument:
    stored = await repo.get(workflow_id)
    assert stored is not None
    return stored


async def _ran(
    workflow_id: str,
    times: int = 1,
    *,
    status: WorkflowExecutionStatus = "success",
    at: datetime = NOW,
) -> None:
    """Record times runs of the workflow, so its run statistics have something to count."""
    for _ in range(times):
        await WorkflowExecutionsRepository().create(
            WorkflowExecutionDocument(
                execution_id=f"exec_{new_object_id()}",
                workflow_id=workflow_id,
                user_id=OWNER,
                status=status,
                started_at=at,
                **run_outcome(status, at),
            )
        )


async def _todo_of(engine: AsyncEngine, user_id: str = OWNER) -> str:
    """Insert a todo of the user behind the repository, and return its id."""
    todo_id = new_object_id()
    await _sql(
        engine,
        "INSERT INTO todos (id, user_id, title, created_at) VALUES (:id, :user_id, 't', now())",
        id=todo_id,
        user_id=user_id,
    )
    return todo_id


class TestRoundTrip:
    async def test_a_workflow_that_has_run_reads_back_with_its_last_run_time(
        self, repo: WorkflowsRepository
    ) -> None:
        created = await repo.create(_workflow())
        await _ran(created.id, at=NOW - timedelta(days=1))
        await _ran(created.id, at=NOW)

        assert (await _stored(repo, created.id)).last_executed_at == NOW

    async def test_steps_read_back_in_position_order_not_storage_order(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        doc = _workflow(
            steps=[
                WorkflowStep(title="first", description="d1"),
                WorkflowStep(title="second", description="d2"),
            ]
        )
        await repo.create(doc)
        # rewriting both rows stores "first" before "second" again, at swapped positions
        await _sql(
            pg_engine,
            "UPDATE workflow_steps SET position = CASE WHEN position = 0 THEN 11 ELSE 10 END"
            " WHERE workflow_id = :w",
            w=doc.id,
        )

        stored = await repo.get(doc.id)

        assert stored is not None
        assert [step.title for step in stored.steps] == ["second", "first"]

    async def test_a_workflow_reads_back_exactly_as_it_was_created(
        self, repo: WorkflowsRepository
    ) -> None:
        doc = _workflow(
            description="desc",
            steps=[_STEP, WorkflowStep(title="second", description="d2")],
            trigger_config=TriggerConfig(
                type=TriggerType.INTEGRATION,
                trigger_name="gmail_new_message",
                trigger_data=GmailNewMessageConfig(),
                composio_trigger_ids=["ti_1"],
                timezone="Asia/Kolkata",
            ),
            gate=SystemGate(preset=SystemGatePreset.INBOX_DESK),
            integration_ids=["gmail"],
        )

        created = await repo.create(doc)

        assert created == await repo.get(doc.id)
        assert created.model_dump(exclude={"created_at", "updated_at"}) == doc.model_dump(
            exclude={"created_at", "updated_at"}
        )
        assert [step.title for step in created.steps] == ["step", "second"]
        assert created.steps[1].category == "general"

    async def test_a_null_trigger_id_list_stays_apart_from_an_empty_one(
        self, repo: WorkflowsRepository
    ) -> None:
        unset = await repo.create(_workflow())
        empty = await repo.create(_workflow(trigger_config=_integration(ids=[])))

        assert unset.trigger_config.composio_trigger_ids is None
        assert empty.trigger_config.composio_trigger_ids == []

    async def test_a_gaia_template_is_stored_and_read_with_no_owner(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        template = await repo.create(_workflow(user_id=None, is_explore=True))

        assert await _sql(
            pg_engine, "SELECT user_id FROM workflows WHERE id = :id", id=template.id
        ) == [(None,)]
        assert template.user_id is None
        assert await repo.get(template.id) == template
        assert await repo.get_for_user(template.id, OWNER) is None

    async def test_get_of_a_missing_workflow_is_none(self, repo: WorkflowsRepository) -> None:
        assert await repo.get("wf_missing") is None


class TestOwnedCrud:
    async def test_get_for_user_isolates(self, repo: WorkflowsRepository) -> None:
        created = await repo.create(_workflow())
        assert await repo.get_for_user(created.id, OWNER) == created
        assert await repo.get_for_user(created.id, OTHER) is None

    async def test_update_for_user_sets_the_fields_given_and_keeps_the_rest(
        self, repo: WorkflowsRepository
    ) -> None:
        created = await repo.create(_workflow(title="Old", prompt="keep"))

        updated = await repo.update_for_user(created.id, OWNER, WorkflowUpdate(title="New"))

        assert updated is not None
        assert (updated.title, updated.prompt, updated.steps) == ("New", "keep", [_STEP])
        assert await repo.update_for_user(created.id, OTHER, WorkflowUpdate(title="X")) is None
        assert (await _stored(repo, created.id)).title == "New"

    async def test_an_update_of_the_trigger_and_steps_rewrites_both(
        self, repo: WorkflowsRepository
    ) -> None:
        created = await repo.create(_workflow())
        steps = [
            WorkflowStep(title="a", description="da"),
            WorkflowStep(title="b", description="db"),
        ]

        updated = await repo.update_for_user(
            created.id,
            OWNER,
            WorkflowUpdate(trigger_config=_integration(ids=["ti_9"]), steps=steps),
        )

        assert updated is not None
        assert updated.trigger_config == _integration(ids=["ti_9"])
        assert [step.title for step in updated.steps] == ["a", "b"]
        assert await repo.get(created.id) == updated

    async def test_another_users_update_leaves_the_steps_alone(
        self, repo: WorkflowsRepository
    ) -> None:
        created = await repo.create(_workflow())

        refused = await repo.update_for_user(
            created.id, OTHER, WorkflowUpdate(steps=[WorkflowStep(title="x", description="x")])
        )

        assert refused is None
        assert (await _stored(repo, created.id)).steps == [_STEP]

    async def test_an_empty_update_is_refused(self, repo: WorkflowsRepository) -> None:
        created = await repo.create(_workflow())
        with pytest.raises(EmptyUpdateError):
            await repo.update_for_user(created.id, OWNER, WorkflowUpdate())

    async def test_deactivate_records_the_blockers_in_the_same_write(
        self, repo: WorkflowsRepository
    ) -> None:
        """A pause on missing integrations carries them; a plain deactivation leaves the list alone."""
        created = await repo.create(_workflow(trigger_config=_integration(ids=["ti_1"])))

        paused = await repo.deactivate(
            created.id,
            OWNER,
            reason=DeactivationReason.INTEGRATION_NEVER_CONNECTED,
            blocked_on_integrations=["github", "slack"],
        )
        assert paused is not None
        assert (paused.activated, paused.deactivated_reason, paused.blocked_on_integrations) == (
            False,
            DeactivationReason.INTEGRATION_NEVER_CONNECTED,
            ["github", "slack"],
        )
        assert paused.trigger_config.composio_trigger_ids == []
        assert paused.deactivated_at is not None

        plain = await repo.deactivate(created.id, OWNER)
        assert plain is not None
        # Already off: the time it went off is the first deactivation's.
        assert plain.deactivated_at == paused.deactivated_at
        assert (plain.deactivated_reason, plain.blocked_on_integrations) == (
            None,
            ["github", "slack"],
        )
        assert await repo.deactivate(created.id, OTHER) is None

    async def test_activate_rearms_the_trigger_and_the_schedule(
        self, repo: WorkflowsRepository
    ) -> None:
        live = await repo.create(_workflow())
        created = await repo.deactivate(live.id, OWNER, reason=DeactivationReason.USER_DORMANT)
        assert created is not None and created.deactivated_at is not None

        activated = await repo.activate(created.id, OWNER, trigger_ids=["t1"], next_run=NOW)

        assert activated is not None
        assert (activated.activated, activated.status, activated.due_at) == (
            True,
            ScheduledTaskStatus.SCHEDULED,
            NOW,
        )
        assert activated.deactivated_reason is None
        assert (
            activated.deactivated_at,
            activated.trigger_config.composio_trigger_ids,
            activated.trigger_config.next_run,
        ) == (None, ["t1"], NOW)
        assert await repo.activate(created.id, OTHER, trigger_ids=[], next_run=None) is None

    async def test_every_write_that_switches_a_workflow_off_stamps_when(
        self, repo: WorkflowsRepository
    ) -> None:
        by_edit = await repo.create(_workflow())
        by_error = await repo.create(_workflow())
        by_steps = await repo.create(_workflow())

        edited = await repo.update_for_user(by_edit.id, OWNER, WorkflowUpdate(activated=False))
        errored = await repo.mark_error(by_error.id, OWNER, deactivate=True)
        regenerated = await repo.set_steps(by_steps.id, OWNER, [_STEP], deactivate=True)

        for switched_off in (edited, errored, regenerated):
            assert switched_off is not None
            assert (switched_off.activated, switched_off.deactivated_at is not None) == (
                False,
                True,
            )
        back_on = await repo.update_for_user(by_edit.id, OWNER, WorkflowUpdate(activated=True))
        assert back_on is not None and back_on.deactivated_at is None

    async def test_a_workflow_created_off_never_went_off(self, repo: WorkflowsRepository) -> None:
        created = await repo.create(_workflow(activated=False))

        assert (created.activated, created.deactivated_at) == (False, None)

    async def test_a_live_workflow_cannot_carry_the_time_it_went_off(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        created = await repo.create(_workflow())

        with pytest.raises(IntegrityError, match="deactivated_at_only_while_off"):
            await _sql(
                pg_engine,
                "UPDATE workflows SET deactivated_at = now() WHERE id = :id",
                id=created.id,
            )

    async def test_a_workflow_keeps_the_chat_app_its_results_go_to(
        self, repo: WorkflowsRepository
    ) -> None:
        created = await repo.create(_workflow(delivery_channel=NotificationChannel.WHATSAPP))

        stored = await repo.get_for_user(created.id, OWNER)
        assert stored is not None and stored.delivery_channel is NotificationChannel.WHATSAPP

    async def test_a_channel_on_a_workflow_that_sends_nothing_is_refused(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        created = await repo.create(_workflow(delivery=WorkflowDelivery.BRIEF))

        with pytest.raises(IntegrityError, match="delivery_channel_only_now"):
            await _sql(
                pg_engine,
                "UPDATE workflows SET delivery_channel = 'whatsapp' WHERE id = :id",
                id=created.id,
            )

    async def test_a_todo_workflow_without_its_todo_is_refused(
        self, repo: WorkflowsRepository
    ) -> None:
        # Prod 2026-12-16: 103 "Todo: ..." workflows whose todo was gone showed as never-run.
        with pytest.raises(RepositoryError, match="todo_workflow_has_its_todo"):
            await repo.create(_workflow(created_via=WorkflowOrigin.TODO_REQUESTED))

    async def test_a_workflow_keeps_what_created_it_and_the_conversation_it_came_from(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        await ensure_postgres_conversation(pg_engine, "conv_asked", OWNER)

        created = await repo.create(
            _workflow(created_via=WorkflowOrigin.CHAT_AGENT, source_conversation_id="conv_asked")
        )

        assert (created.created_via, created.source_conversation_id) == (
            WorkflowOrigin.CHAT_AGENT,
            "conv_asked",
        )
        await _sql(pg_engine, "DELETE FROM conversations WHERE conversation_id = 'conv_asked'")
        kept = await _stored(repo, created.id)
        assert (kept.created_via, kept.source_conversation_id) == (WorkflowOrigin.CHAT_AGENT, None)

    async def test_a_workflow_cannot_name_another_users_conversation(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        await ensure_postgres_conversation(pg_engine, "conv_theirs", OTHER)

        with pytest.raises(RepositoryError, match="source_conversation_id"):
            await repo.create(_workflow(source_conversation_id="conv_theirs"))

    async def test_run_statistics_count_the_finished_runs_of_the_workflow_alone(
        self, repo: WorkflowsRepository
    ) -> None:
        """Regression: the stored counters were written in a separate transaction and drifted from the runs."""
        created = await repo.create(_workflow())
        other = await repo.create(_workflow())
        await _ran(created.id, 2)
        await _ran(created.id, status="failed")
        await _ran(created.id, 3, status="skipped")
        await _ran(created.id, status="running")
        await _ran(created.id, status="stopped")
        await _ran(other.id, 5)

        fetched = await _stored(repo, created.id)

        assert (fetched.total_executions, fetched.successful_executions) == (3, 2)
        assert (await _stored(repo, other.id)).total_executions == 5

    async def test_a_workflow_that_never_ran_has_no_statistics(
        self, repo: WorkflowsRepository
    ) -> None:
        fetched = await _stored(repo, (await repo.create(_workflow())).id)

        assert (fetched.total_executions, fetched.successful_executions) == (0, 0)
        assert fetched.last_executed_at is None

    async def test_set_steps_replaces_every_step_and_can_deactivate(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        created = await repo.create(
            _workflow(
                steps=[
                    _STEP,
                    WorkflowStep(title="b", description="d"),
                    WorkflowStep(title="c", description="d"),
                ]
            )
        )

        updated = await repo.set_steps(
            created.id,
            OWNER,
            [WorkflowStep(title="new", category="todos", description="d")],
            deactivate=True,
            integration_ids=["gmail"],
        )

        assert updated is not None
        assert [(s.title, s.category) for s in updated.steps] == [("new", "todos")]
        assert (updated.activated, updated.integration_ids) == (False, ["gmail"])
        assert await _sql(
            pg_engine, "SELECT count(*) FROM workflow_steps WHERE workflow_id = :id", id=created.id
        ) == [(1,)]
        assert await repo.set_steps(created.id, OTHER, []) is None

    async def test_touch_mark_error_and_error_message(self, repo: WorkflowsRepository) -> None:
        created = await repo.create(_workflow())

        touched = await repo.touch(created.id, OWNER)
        assert touched is not None and touched.updated_at >= created.updated_at
        errored = await repo.mark_error(created.id, OWNER, deactivate=True)
        assert errored is not None and errored.activated is False
        with_message = await repo.set_error_message(created.id, OWNER, "boom")
        assert with_message is not None and with_message.error_message == "boom"
        assert await repo.touch("wf_missing", OWNER) is None
        assert await repo.touch(created.id, OTHER) is None

    async def test_a_skip_is_kept_on_the_gates_newest_five_and_counted(
        self, repo: WorkflowsRepository
    ) -> None:
        gated = await repo.create(
            _workflow(
                trigger_config=_integration(), gate=SystemGate(preset=SystemGatePreset.INBOX_DESK)
            )
        )
        ungated = await repo.create(_workflow(trigger_config=_integration()))
        skips = [
            GateSkipRecord(
                event=f"mail {n}", at=datetime(2026, 11, 5, n, tzinfo=UTC), certainty=0.5
            )
            for n in range(6)
        ]

        for skip in skips:
            await repo.remember_gate_skip(gated.id, OWNER, skip)
        await repo.remember_gate_skip(gated.id, OTHER, skips[0])
        await repo.remember_gate_skip(ungated.id, OWNER, skips[0])

        stored, untouched = await repo.get(gated.id), await repo.get(ungated.id)
        assert stored is not None and stored.gate is not None
        assert stored.gate.recent_skips == skips[1:]
        assert stored.gate.skipped_count == len(skips)
        assert untouched is not None and untouched.gate is None

    async def test_delete_takes_the_steps_runs_and_playbook_with_it(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        created = await repo.create(_workflow())
        await _sql(
            pg_engine,
            "INSERT INTO workflow_executions (execution_id, workflow_id, user_id, started_at)"
            " VALUES ('exec_1', :id, :user, now())",
            id=created.id,
            user=OWNER,
        )
        await _sql(
            pg_engine,
            "INSERT INTO playbooks (playbook_id, workflow_id, user_id, description, steps,"
            " workflow_hash, created_at) VALUES ('pb_1',"
            " :id, :user, 'd', '[]', 'h', now())",
            id=created.id,
            user=OWNER,
        )

        assert await repo.delete_for_user(created.id, OTHER) is False
        assert await repo.delete_for_user(created.id, OWNER) is True

        assert await repo.get(created.id) is None
        for count_children in (
            "SELECT count(*) FROM workflow_steps WHERE workflow_id = :id",
            "SELECT count(*) FROM workflow_executions WHERE workflow_id = :id",
            "SELECT count(*) FROM playbooks WHERE workflow_id = :id",
        ):
            assert await _sql(pg_engine, count_children, id=created.id) == [(0,)]


class TestListing:
    async def test_list_for_user_newest_first_excludes_todo_and_unlisted(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        older = await repo.create(_workflow(created_at=NOW - timedelta(hours=1)))
        newer = await repo.create(_workflow(created_at=NOW))
        todo = await repo.create(
            _workflow(source_todo_id=await _todo_of(pg_engine), created_at=NOW)
        )
        (unlisted_key,) = sorted(UNLISTED_KEYS)[:1]
        await repo.create(_workflow(system_workflow_key=unlisted_key, created_at=NOW))
        await repo.create(_workflow(user_id=OTHER))

        listed = await repo.list_for_user(OWNER, unlisted_keys=UNLISTED_KEYS)

        assert [w.id for w in listed] == [newer.id, older.id]
        assert await repo.count_for_user(OWNER, unlisted_keys=UNLISTED_KEYS) == 2
        with_todos = await repo.list_for_user(
            OWNER, unlisted_keys=UNLISTED_KEYS, exclude_todo_workflows=False
        )
        assert {w.id for w in with_todos} == {newer.id, older.id, todo.id}
        page = await repo.list_for_user(OWNER, unlisted_keys=UNLISTED_KEYS, limit=1, offset=1)
        assert [w.id for w in page] == [older.id]

    async def test_count_can_leave_out_the_provisioned_ones(
        self, repo: WorkflowsRepository
    ) -> None:
        await repo.create(_workflow())
        await repo.create(_workflow(system_workflow_key="gmail:triage"))

        assert await repo.count_for_user(OWNER, unlisted_keys=()) == 2
        assert (
            await repo.count_for_user(OWNER, unlisted_keys=(), exclude_system_workflows=True) == 1
        )

    async def test_find_by_ids_variants(self, repo: WorkflowsRepository) -> None:
        mine = await repo.create(_workflow())
        theirs = await repo.create(_workflow(user_id=OTHER))

        assert {w.id for w in await repo.find_by_ids([mine.id, theirs.id])} == {mine.id, theirs.id}
        assert [w.id for w in await repo.find_by_ids_for_user([mine.id, theirs.id], OWNER)] == [
            mine.id
        ]
        assert await repo.find_by_ids([]) == []
        assert await repo.find_by_ids_for_user([], OWNER) == []

    async def test_find_brief_delivery_for_user_newest_first(
        self, repo: WorkflowsRepository
    ) -> None:
        old = await repo.create(
            _workflow(delivery=WorkflowDelivery.BRIEF, created_at=NOW - timedelta(days=1))
        )
        new = await repo.create(_workflow(delivery=WorkflowDelivery.BRIEF, created_at=NOW))
        await repo.create(_workflow(delivery=WorkflowDelivery.NOW))
        await repo.create(_workflow(user_id=OTHER, delivery=WorkflowDelivery.BRIEF))

        assert [w.id for w in await repo.find_brief_delivery_for_user(OWNER)] == [new.id, old.id]

    async def test_paused_for_reason_is_only_the_systems_pause(
        self, repo: WorkflowsRepository
    ) -> None:
        dormant = await repo.create(
            _workflow(activated=False, deactivated_reason=DeactivationReason.USER_DORMANT)
        )
        await repo.create(_workflow(activated=False))
        await repo.create(
            _workflow(activated=False, deactivated_reason=DeactivationReason.SUBSCRIPTION_LAPSED)
        )

        found = await repo.find_paused_for_reason(OWNER, DeactivationReason.USER_DORMANT)

        assert [w.id for w in found] == [dormant.id]

    async def test_the_pause_set_leaves_out_the_workflows_declared_unpausable(
        self, repo: WorkflowsRepository
    ) -> None:
        """The sweep paused the brief of a user who read it in Telegram, so briefs stopped."""
        own = await repo.create(_workflow())
        triage = await repo.create(_workflow(system_workflow_key="triage"))
        for key in BRIEFING_RHYTHM_WORKFLOW_KEYS:
            await repo.create(_workflow(system_workflow_key=key))
        await repo.create(_workflow(activated=False))

        pausable = await repo.find_activated_for_user(OWNER, excluding_keys=UNPAUSABLE_KEYS)

        assert sorted(w.id for w in pausable) == sorted([own.id, triage.id])

    async def test_distinct_users_with_activated_workflows(self, repo: WorkflowsRepository) -> None:
        await repo.create(_workflow())
        await repo.create(_workflow())
        await repo.create(_workflow(user_id=OTHER, activated=False))
        await repo.create(_workflow(user_id=None, is_explore=True))

        assert await repo.distinct_users_with_activated_workflows() == [OWNER]


class TestScheduler:
    async def test_find_pending_before_is_only_due_recurring_live_workflows(
        self, repo: WorkflowsRepository
    ) -> None:
        past = NOW - timedelta(minutes=5)
        due = await repo.create(_scheduled(past))
        at_now = await repo.create(_scheduled(NOW))
        await repo.create(_scheduled(NOW + timedelta(hours=1)))
        await repo.create(_scheduled(past, cron=None))
        await repo.create(_scheduled(past, cron=""))
        await repo.create(_scheduled(past, activated=False))
        await repo.create(_scheduled(past, status=ScheduledTaskStatus.EXECUTING))

        pending = await repo.find_pending_before(NOW)

        assert sorted(w.id for w in pending) == sorted([due.id, at_now.id])

    async def test_a_claim_is_won_once(self, repo: WorkflowsRepository) -> None:
        created = await repo.create(_workflow())
        assert await repo.claim_for_execution(created.id) is True
        assert await repo.claim_for_execution(created.id) is False
        assert (await _stored(repo, created.id)).status == ScheduledTaskStatus.EXECUTING

    async def test_a_deactivated_workflow_is_never_claimed(self, repo: WorkflowsRepository) -> None:
        created = await repo.create(_workflow(activated=False))
        assert await repo.claim_for_execution(created.id) is False

    async def test_the_pin_refuses_a_stale_fire_after_a_reschedule(
        self, repo: WorkflowsRepository
    ) -> None:
        """A job armed for 16:00 firing after a reschedule to 21:00 is refused; the row stays claimable by 21:00."""
        old_fire = NOW + timedelta(hours=5)
        new_fire = old_fire + timedelta(hours=5)
        created = await repo.create(_scheduled(old_fire, cron="0 16 * * *"))
        assert await repo.set_status(
            created.id, ScheduledTaskStatus.SCHEDULED, rearm=TaskRearm(scheduled_at=new_fire)
        )

        assert await repo.claim_for_execution(created.id, expected_next_run=old_fire) is False
        assert (await _stored(repo, created.id)).status == ScheduledTaskStatus.SCHEDULED
        assert await repo.claim_for_execution(created.id, expected_next_run=new_fire) is True

    async def test_the_pin_survives_the_real_stamp_round_trip(
        self, repo: WorkflowsRepository
    ) -> None:
        """The pin matches through ARQ's whole-second stamp, not the sub-second instant stored."""
        armed = NOW + timedelta(hours=5, microseconds=465296)
        created = await repo.create(_scheduled(armed, cron="0 16 * * *"))
        _, context = WorkflowScheduler()._build_job_args(created.id, armed)

        expected = parse_occurrence_stamp(context["scheduled_for"], created.id)

        assert await repo.claim_for_execution(created.id, expected_next_run=expected) is True

    async def test_find_stale_executing(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        stale = await repo.create(_workflow(status=ScheduledTaskStatus.EXECUTING))
        idle = await repo.create(_workflow())
        deactivated = await repo.create(
            _workflow(status=ScheduledTaskStatus.EXECUTING, activated=False)
        )
        await _age(
            pg_engine, [stale.id, idle.id, deactivated.id], datetime.now(UTC) - timedelta(hours=2)
        )
        await repo.create(_workflow(status=ScheduledTaskStatus.EXECUTING))

        found = await repo.find_stale_executing(datetime.now(UTC) - timedelta(hours=1))

        assert [w.id for w in found] == [stale.id]

    async def test_set_status_writes_the_rearm_fields_and_guards_the_owner(
        self, repo: WorkflowsRepository
    ) -> None:
        created = await repo.create(
            _scheduled(None, cron="0 7 * * *", status=ScheduledTaskStatus.EXECUTING)
        )
        run_at = NOW + timedelta(hours=1)

        assert await repo.set_status(
            created.id,
            ScheduledTaskStatus.SCHEDULED,
            user_id=OWNER,
            rearm=TaskRearm(scheduled_at=run_at, occurrence_count=3),
        )
        fetched = await repo.get(created.id)
        assert fetched is not None
        assert (
            fetched.status,
            fetched.occurrence_count,
            fetched.due_at,
            fetched.recurrence,
            fetched.trigger_config.next_run,
        ) == (ScheduledTaskStatus.SCHEDULED, 3, run_at, "0 7 * * *", run_at)
        assert (
            await repo.set_status(created.id, ScheduledTaskStatus.COMPLETED, user_id=OTHER) is False
        )
        assert await repo.set_status("wf_missing", ScheduledTaskStatus.COMPLETED) is False

    async def test_an_unset_rearm_field_is_left_and_an_explicit_none_clears_it(
        self, repo: WorkflowsRepository
    ) -> None:
        created = await repo.create(_scheduled(NOW))

        assert await repo.set_status(created.id, ScheduledTaskStatus.EXECUTING)
        kept = await repo.get(created.id)
        assert kept is not None and (kept.due_at, kept.recurrence) == (NOW, "0 9 * * *")

        assert await repo.set_status(
            created.id, ScheduledTaskStatus.SCHEDULED, rearm=TaskRearm(scheduled_at=None)
        )
        assert (await _stored(repo, created.id)).due_at is None


class TestTriggersAndSystem:
    async def test_count_trigger_references(self, repo: WorkflowsRepository) -> None:
        first = await repo.create(_workflow(trigger_config=_integration(ids=["ti_a", "ti_b"])))
        await repo.create(_workflow(trigger_config=_integration(ids=["ti_a"])))

        assert await repo.count_trigger_references("ti_a") == 2
        assert await repo.count_trigger_references("ti_b") == 1
        assert await repo.count_trigger_references("ti_a", excluding_workflow_id=first.id) == 1
        assert await repo.count_trigger_references("ti_none") == 0

    async def test_find_active_integration_workflows(self, repo: WorkflowsRepository) -> None:
        match = await repo.create(_workflow(trigger_config=_integration()))
        await repo.create(_workflow(trigger_config=_integration("github_commit_event")))
        await repo.create(_workflow(activated=False, trigger_config=_integration()))
        await repo.create(_workflow(user_id=OTHER, trigger_config=_integration()))

        found = await repo.find_active_integration_workflows(OWNER, ["gmail_new_message"])

        assert [w.id for w in found] == [match.id]
        assert await repo.find_active_integration_workflows(OWNER, []) == []

    async def test_find_active_by_composio_trigger(self, repo: WorkflowsRepository) -> None:
        match = await repo.create(
            _workflow(trigger_config=_integration("gmail_poll_inbox", ["ti_1", "ti_2"]))
        )
        await repo.create(_workflow(activated=False, trigger_config=_integration(ids=["ti_1"])))
        await repo.create(
            _workflow(
                trigger_config=TriggerConfig(
                    type=TriggerType.SCHEDULE, composio_trigger_ids=["ti_1"]
                )
            )
        )

        found = await repo.find_active_by_composio_trigger("ti_2")

        assert [w.id for w in found] == [match.id]
        assert [w.id for w in await repo.find_active_by_composio_trigger("ti_1")] == [match.id]
        assert (
            await repo.find_active_by_composio_trigger("ti_1", trigger_name="gmail_poll_inbox")
            == found
        )
        assert await repo.find_active_by_composio_trigger("ti_1", trigger_name="other") == []
        assert await repo.find_active_by_composio_trigger("ti_none") == []

    async def test_set_composio_trigger_ids(self, repo: WorkflowsRepository) -> None:
        created = await repo.create(_workflow(trigger_config=_integration(ids=["old"])))
        updated = await repo.set_composio_trigger_ids(created.id, ["new1", "new2"])
        assert updated is not None
        assert updated.trigger_config.composio_trigger_ids == ["new1", "new2"]

    async def test_system_workflow_finders(self, repo: WorkflowsRepository) -> None:
        system = await repo.create(_workflow(system_workflow_key="k1"))
        plain = await repo.create(_workflow())

        assert await repo.find_system_workflow(OWNER, "k1") == system
        assert await repo.find_system_workflow(OTHER, "k1") is None
        assert [w.id for w in await repo.find_system_workflows(OWNER, ["k1", "absent"])] == [
            system.id
        ]
        assert await repo.find_system_workflows(OTHER, ["k1"]) == []
        assert await repo.get_system_workflow_for_user(system.id, OWNER) == system
        assert await repo.get_system_workflow_for_user(plain.id, OWNER) is None

    async def test_live_system_workflows_are_the_running_and_the_system_paused(
        self, repo: WorkflowsRepository
    ) -> None:
        running, paused, switched_off = [
            await repo.create(
                _workflow(
                    user_id=user,
                    system_workflow_key="k",
                    is_explore=user is None,
                )
            )
            for user in (OWNER, OTHER, None)
        ]
        await repo.create(_workflow(system_workflow_key="k2"))
        await repo.deactivate(paused.id, OTHER, reason=DeactivationReason.USER_DORMANT)

        assert {w.id for w in await repo.find_live_system_workflows("k")} == {running.id, paused.id}

    async def test_reset_system_workflow_rewrites_definition_steps_and_schedule(
        self, repo: WorkflowsRepository
    ) -> None:
        """Regression: the schedule is the trigger's, so a reset re-arms the one place the scheduler reads."""
        created = await repo.create(
            _scheduled(NOW - timedelta(days=1), cron="0 0 * * *", title="Old")
        )
        await _ran(created.id, 4)
        next_run = NOW + timedelta(hours=2)

        updated = await repo.reset_system_workflow(
            created.id,
            SystemWorkflowDefinition(
                title="Fresh",
                description="fresh desc",
                prompt="fresh prompt",
                steps=[WorkflowStep(title="s2", category="notion", description="d2")],
                trigger_config=TriggerConfig(
                    type=TriggerType.SCHEDULE, cron_expression="0 9 * * *", next_run=next_run
                ),
                composio_trigger_ids=["t1"],
            ),
        )

        assert updated is not None
        assert (updated.title, updated.description, updated.prompt) == (
            "Fresh",
            "fresh desc",
            "fresh prompt",
        )
        assert [s.title for s in updated.steps] == ["s2"]
        assert updated.trigger_config.composio_trigger_ids == ["t1"]
        assert (updated.due_at, updated.recurrence) == (next_run, "0 9 * * *")
        assert (updated.total_executions, updated.created_at) == (4, created.created_at)

    async def test_reset_to_a_non_schedule_definition_clears_the_schedule(
        self, repo: WorkflowsRepository
    ) -> None:
        """A non-schedule definition leaves nothing armable, or a stale cron keeps re-arming it."""
        created = await repo.create(_scheduled(NOW, cron="0 3 * * *", system_workflow_key="k"))

        updated = await repo.reset_system_workflow(
            created.id,
            SystemWorkflowDefinition(
                title="Fresh",
                description="d",
                prompt="p",
                steps=[_STEP],
                trigger_config=TriggerConfig(type=TriggerType.MANUAL),
                composio_trigger_ids=[],
            ),
        )

        assert updated is not None and (updated.due_at, updated.recurrence) == (None, None)


class TestTriggerLastEvent:
    async def _stamps(self, engine: AsyncEngine, *workflow_ids: str) -> list[datetime | None]:
        rows = await _sql(
            engine,
            "SELECT id, trigger_last_event_at FROM workflows WHERE id = ANY(:ids)",
            ids=list(workflow_ids),
        )
        stamps = {row[0]: row[1] for row in rows}
        found = [stamps[workflow_id] for workflow_id in workflow_ids]
        assert all(stamp is None or isinstance(stamp, datetime) for stamp in found)
        return [stamp if isinstance(stamp, datetime) else None for stamp in found]

    async def test_a_matched_event_stamps_its_workflows_and_no_other(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        matched = await repo.create(_workflow(trigger_config=_integration()))
        also = await repo.create(_workflow(trigger_config=_integration()))
        untouched = await repo.create(_workflow(trigger_config=_integration()))

        await repo.note_trigger_event([matched.id, also.id])

        first, second, third = await self._stamps(pg_engine, matched.id, also.id, untouched.id)
        assert first is not None and second is not None
        assert third is None
        assert (await _stored(repo, matched.id)).trigger_last_event_at == first

    async def test_a_stamp_inside_the_interval_is_left_and_one_past_it_is_renewed(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        recent = await repo.create(_workflow(trigger_config=_integration()))
        stale = await repo.create(_workflow(trigger_config=_integration()))
        just_inside = TRIGGER_EVENT_STAMP_INTERVAL - timedelta(minutes=1)
        just_past = TRIGGER_EVENT_STAMP_INTERVAL + timedelta(minutes=1)
        for workflow, age in ((recent, just_inside), (stale, just_past)):
            await _sql(
                pg_engine,
                "UPDATE workflows SET trigger_last_event_at = now() - CAST(:age AS interval) WHERE id = :id",
                age=age,
                id=workflow.id,
            )
        before_recent, before_stale = await self._stamps(pg_engine, recent.id, stale.id)

        await repo.note_trigger_event([recent.id, stale.id])

        after_recent, after_stale = await self._stamps(pg_engine, recent.id, stale.id)
        assert after_recent == before_recent
        assert present(after_stale) > present(before_stale)


class TestUniqueKeys:
    async def test_a_second_system_workflow_under_one_key_is_refused(
        self, repo: WorkflowsRepository
    ) -> None:
        await repo.create(_workflow(system_workflow_key="k"))
        await repo.create(_workflow(user_id=OTHER, system_workflow_key="k"))
        with pytest.raises(AlreadyExistsError):
            await repo.create(_workflow(system_workflow_key="k"))

    async def test_a_second_system_owned_template_under_one_key_is_refused(
        self, repo: WorkflowsRepository
    ) -> None:
        """NULLS NOT DISTINCT keeps GAIA's own keys unique, as the "system" owner value did."""
        template = {"user_id": None, "system_workflow_key": "k", "is_explore": True}
        await repo.create(_workflow(**template))
        with pytest.raises(AlreadyExistsError):
            await repo.create(_workflow(**template))

    async def test_publishing_onto_a_taken_public_slug_is_refused(
        self, repo: WorkflowsRepository
    ) -> None:
        first, second = await repo.create(_workflow()), await repo.create(_workflow())
        assert await repo.publish(first.id, created_by=OWNER, slug="morning") is not None
        with pytest.raises(AlreadyExistsError):
            await repo.publish(second.id, created_by=OWNER, slug="morning")

    async def test_the_slug_backfill_writes_once_and_refuses_a_taken_slug(
        self, repo: WorkflowsRepository
    ) -> None:
        await repo.create(_workflow(is_public=True, slug="taken"))
        pending = await repo.create(_workflow(is_public=True, slug=None))
        emptied = await repo.create(_workflow(is_public=True, slug=""))

        with pytest.raises(AlreadyExistsError):
            await repo.backfill_public_slug(pending.id, "taken")
        first = await repo.backfill_public_slug(pending.id, "fresh")
        assert first is not None and first.slug == "fresh"
        assert await repo.backfill_public_slug(pending.id, "other") is None
        blank = await repo.backfill_public_slug(emptied.id, "blank")
        assert blank is not None and blank.slug == "blank"

    async def test_find_public_slug_conflict(self, repo: WorkflowsRepository) -> None:
        public = await repo.create(_workflow(is_public=True, slug="s"))
        await repo.create(_workflow(is_public=False, slug="private"))

        assert await repo.find_public_slug_conflict("s") == public
        assert await repo.find_public_slug_conflict("s", exclude_id=public.id) is None
        assert await repo.find_public_slug_conflict("private") is None

    async def test_publish_and_unpublish(self, repo: WorkflowsRepository) -> None:
        created = await repo.create(_workflow())

        published = await repo.publish(created.id, created_by=OWNER, slug="mine")
        assert published is not None
        assert (published.is_public, published.slug, published.created_by) == (True, "mine", OWNER)
        unpublished = await repo.unpublish(created.id)
        assert unpublished is not None and unpublished.is_public is False


class TestRepeatedWording:
    @pytest.mark.parametrize(
        ("published", "title", "description"),
        [
            ({"title": "T"}, True, False),
            ({"description": "D"}, False, True),
            ({"title": "T", "description": "D", "is_public": False}, False, False),
            (
                {"title": "T", "description": "D", "is_explore": True, "user_id": None},
                False,
                False,
            ),
            ({"title": "T", "description": "D", "user_id": OWNER}, False, False),
        ],
    )
    async def test_only_someone_elses_community_workflow_counts(
        self,
        repo: WorkflowsRepository,
        published: dict[str, object],
        title: bool,
        description: bool,
    ) -> None:
        theirs: dict[str, object] = {
            "user_id": OTHER,
            "title": "x",
            "description": "y",
            "is_public": True,
            **published,
        }
        await repo.create(_workflow(**theirs))
        found = await repo.wording_repeated_in_community(OWNER, title="T", description="D")
        assert (found.title, found.description) == (title, description)

    async def test_a_blank_description_repeats_nobody(self, repo: WorkflowsRepository) -> None:
        await repo.create(_workflow(user_id=OTHER, title="x", description="", is_public=True))
        found = await repo.wording_repeated_in_community(OWNER, title="T", description="")
        assert (found.title, found.description) == (False, False)


class TestMarketplace:
    @pytest.fixture
    async def creator(self, pg_engine: AsyncEngine, make_user: MakeUser) -> str:
        await make_user(CREATOR)
        await _sql(
            pg_engine,
            "UPDATE users SET name = 'Ada', picture = 'https://example.com/a.png' WHERE id = :id",
            id=CREATOR,
        )
        return CREATOR

    async def test_get_public_with_creator_by_id_and_slug(
        self, repo: WorkflowsRepository, creator: str
    ) -> None:
        created = await repo.create(_workflow(is_public=True, slug="pub", created_by=creator))

        by_id = await repo.get_public_with_creator(created.id, by_slug=False)
        by_slug = await repo.get_public_with_creator("pub", by_slug=True)

        assert by_id is not None and by_id.id == created.id
        assert by_id.creator_info is not None
        assert (by_id.creator_info.name, by_id.creator_info.picture) == (
            "Ada",
            "https://example.com/a.png",
        )
        assert by_slug == by_id
        assert "creator_info" not in by_id.model_dump()

    async def test_get_public_with_creator_excludes_private_and_missing(
        self, repo: WorkflowsRepository
    ) -> None:
        private = await repo.create(_workflow(slug="hidden"))
        assert await repo.get_public_with_creator(private.id, by_slug=False) is None
        assert await repo.get_public_with_creator("hidden", by_slug=True) is None
        assert await repo.get_public_with_creator("wf_nope", by_slug=False) is None

    async def test_a_deleted_creator_reads_as_no_creator(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine, creator: str
    ) -> None:
        created = await repo.create(_workflow(is_public=True, slug="orphan", created_by=creator))
        await _sql(pg_engine, "DELETE FROM users WHERE id = :id", id=creator)

        row = await repo.get_public_with_creator(created.id, by_slug=False)

        assert row is not None and (row.created_by, row.creator_info) == (None, None)

    async def test_find_community_is_public_non_explore_newest_first(
        self, repo: WorkflowsRepository
    ) -> None:
        older = await repo.create(_workflow(is_public=True, created_at=NOW - timedelta(hours=1)))
        newer = await repo.create(_workflow(is_public=True, created_at=NOW))
        await repo.create(_workflow(is_public=True, is_explore=True))
        await repo.create(_workflow())

        assert [r.id for r in await repo.find_community(limit=20, offset=0)] == [newer.id, older.id]
        assert [r.id for r in await repo.find_community(limit=1, offset=1)] == [older.id]
        assert await repo.count_community() == 2

    async def test_find_explore_orders_by_recency_and_reads_categories(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        templates = [
            ExploreTemplate(
                workflow=_workflow(user_id=None, is_explore=True, slug=slug),
                categories=categories,
            )
            for slug, categories in (("cold", ["ops"]), ("hot", ["email", "ops"]))
        ]
        assert await repo.replace_explore_templates(templates, prune=False) == 0
        by_slug = {r.slug: r.id for r in await repo.find_explore(limit=20, offset=0)}
        bare = await repo.create(_workflow(is_explore=True, slug="bare"))
        await repo.create(_workflow(is_public=True))
        for slug, hours_ago in (("hot", 1), ("bare", 2), ("cold", 3)):
            await _age(
                pg_engine,
                [bare.id if slug == "bare" else by_slug[slug]],
                NOW - timedelta(hours=hours_ago),
            )

        rows = await repo.find_explore(limit=20, offset=0)

        assert [(r.slug, r.use_case_categories) for r in rows] == [
            ("hot", ["email", "ops"]),
            ("bare", ["featured"]),
            ("cold", ["ops"]),
        ]
        assert rows[1].id == bare.id
        assert await repo.count_explore() == 3

    async def test_seeding_replaces_templates_by_slug_and_prunes_the_rest(
        self, repo: WorkflowsRepository
    ) -> None:
        def template(slug: str, title: str) -> ExploreTemplate:
            return ExploreTemplate(
                workflow=_workflow(user_id=None, is_explore=True, slug=slug, title=title),
                categories=["featured"],
            )

        await repo.replace_explore_templates(
            [template("a", "First a"), template("gone", "Gone")], prune=False
        )
        pruned = await repo.replace_explore_templates(
            [template("a", "Second a"), template("b", "B")], prune=True
        )

        rows = await repo.find_explore(limit=0, offset=0)
        assert pruned == 1
        assert sorted((r.slug, r.title, r.user_id) for r in rows) == [
            ("a", "Second a", None),
            ("b", "B", None),
        ]
        assert all(r.steps == [_STEP] for r in rows)

    async def test_find_public_matching_searches_both_lists_literally(
        self, repo: WorkflowsRepository
    ) -> None:
        community = await repo.create(
            _workflow(is_public=True, title="Investor digest", description="weekly")
        )
        featured = await repo.create(
            _workflow(
                is_explore=True,
                title="Morning",
                description="inbox for INVESTORS",
            )
        )
        by_integration = await repo.create(
            _workflow(is_public=True, title="Sync", source_integration="linear")
        )
        await repo.create(_workflow(title="Investor secret"))

        assert [r.id for r in await repo.find_public_matching(["investor"], limit=10)] == [
            featured.id,
            community.id,
        ]
        assert [r.id for r in await repo.find_public_matching(["linear"], limit=10)] == [
            by_integration.id
        ]
        assert await repo.find_public_matching(["inve.tor"], limit=10) == []
        assert await repo.find_public_matching([], limit=10) == []
        assert len(await repo.find_public_matching(["investor"], limit=1)) == 1

    async def test_find_public_matching_ranks_explore_then_runs_then_recency(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        async def seed(*, explore: bool, runs: int, hours_ago: int) -> str:
            created = await repo.create(
                _workflow(is_public=not explore, is_explore=explore, title="token row")
            )
            await _ran(created.id, runs)
            await _age(pg_engine, [created.id], NOW - timedelta(hours=hours_ago))
            return created.id

        community_busy = await seed(explore=False, runs=3, hours_ago=48)
        community_idle = await seed(explore=False, runs=0, hours_ago=0)
        explore_stale = await seed(explore=True, runs=0, hours_ago=48)
        explore_fresh = await seed(explore=True, runs=0, hours_ago=24)

        rows = await repo.find_public_matching(["token"], limit=10)

        assert [r.id for r in rows] == [
            explore_fresh,
            explore_stale,
            community_busy,
            community_idle,
        ]

    async def test_find_public_by_step_category_matches_literally_with_creators(
        self, repo: WorkflowsRepository, creator: str
    ) -> None:
        gmail = await repo.create(
            _workflow(
                is_public=True,
                created_by=creator,
                steps=[WorkflowStep(title="s", category="Gmail_Send", description="d")],
            )
        )
        await _ran(gmail.id, 3)
        explore = await repo.create(
            _workflow(
                is_explore=True,
                steps=[_STEP, WorkflowStep(title="t", category="gmail", description="d")],
            )
        )
        await repo.create(
            _workflow(steps=[WorkflowStep(title="s", category="gmail", description="d")])
        )

        rows = await repo.find_public_by_step_category("gmail", limit=20, offset=0)

        assert [r.id for r in rows] == [gmail.id, explore.id]
        assert rows[0].creator_info is not None and rows[0].creator_info.name == "Ada"
        assert await repo.count_public_by_step_category("gmail") == 2
        assert [
            r.id for r in await repo.find_public_by_step_category("gmail", limit=1, offset=1)
        ] == [explore.id]
        assert await repo.count_public_by_step_category("g.ail") == 0
        await repo.create(
            _workflow(steps=[WorkflowStep(title="s", category="private_only", description="d")])
        )
        categories = await repo.public_step_categories()
        assert sorted(categories) == sorted({"Gmail_Send", _STEP.category, "gmail"})


class TestToolPayloadJsonSafety:
    async def test_a_read_workflow_dumps_to_json(self, repo: WorkflowsRepository) -> None:
        """Regression: tool payloads json.dumps the read, so it must use mode="json"."""
        created = await repo.create(_scheduled(NOW, cron="0 16 * * *"))
        doc = await repo.get_for_user(created.id, OWNER)
        assert doc is not None

        payload = json.loads(json.dumps({"data": doc.model_dump(mode="json")}))

        assert payload["data"]["trigger_config"]["next_run"].startswith("2026-12-05T09:00:00")
        with pytest.raises(TypeError, match="not JSON serializable"):
            json.dumps({"data": doc.model_dump()})


class TestWritesTouchOnlyTheirWorkflow:
    """Every write names its workflow: a sibling of the same owner is left exactly as it was."""

    async def test_a_status_write_leaves_the_owners_other_workflows_alone(
        self, repo: WorkflowsRepository
    ) -> None:
        target = await repo.create(_workflow())
        sibling = await repo.create(_workflow())

        await repo.mark_error(target.id, OWNER, deactivate=True)
        await repo.set_error_message(target.id, OWNER, "boom")
        await repo.update_for_user(target.id, OWNER, WorkflowUpdate(title="Renamed"))

        kept = await _stored(repo, sibling.id)
        assert (kept.activated, kept.error_message, kept.title) == (True, None, sibling.title)

    async def test_publishing_and_trigger_writes_leave_other_workflows_alone(
        self, repo: WorkflowsRepository
    ) -> None:
        target = await repo.create(
            _workflow(is_public=True, slug="t", trigger_config=_integration(ids=["old"]))
        )
        sibling = await repo.create(
            _workflow(is_public=True, slug="s", trigger_config=_integration(ids=["old"]))
        )

        await repo.set_composio_trigger_ids(target.id, ["new"])
        await repo.unpublish(target.id)

        kept = await _stored(repo, sibling.id)
        assert (kept.is_public, kept.trigger_config.composio_trigger_ids) == (True, ["old"])

    async def test_a_system_reset_rewrites_that_workflow_and_no_other(
        self, repo: WorkflowsRepository
    ) -> None:
        target = await repo.create(_workflow(title="Old", system_workflow_key="k1"))
        sibling = await repo.create(_workflow(title="Mine", steps=[_STEP]))

        await repo.reset_system_workflow(
            target.id,
            SystemWorkflowDefinition(
                title="Fresh",
                description="d",
                prompt="p",
                steps=[WorkflowStep(title="s2", category="notion", description="d2")],
                trigger_config=TriggerConfig(type=TriggerType.MANUAL),
                composio_trigger_ids=[],
            ),
        )

        assert await _stored(repo, sibling.id) == sibling

    async def test_a_system_workflow_is_the_owners_to_reset(
        self, repo: WorkflowsRepository
    ) -> None:
        system = await repo.create(_workflow(system_workflow_key="k1"))

        assert await repo.get_system_workflow_for_user(system.id, OTHER) is None


class TestWrittenValues:
    async def test_a_manual_workflow_stores_no_trigger_data_and_no_gate_skips(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        created = await repo.create(_workflow())

        assert await _sql(
            pg_engine,
            "SELECT trigger_data IS NULL, gate_skipped_count FROM workflows WHERE id = :id",
            id=created.id,
        ) == [(True, 0)]

    async def test_an_empty_update_names_what_was_wrong_and_how_to_fix_it(
        self, repo: WorkflowsRepository
    ) -> None:
        created = await repo.create(_workflow())

        with pytest.raises(EmptyUpdateError) as refused:
            await repo.update_for_user(created.id, OWNER, WorkflowUpdate())

        assert refused.value.to_dict() == {
            "message": "update contains no fields to set",
            "why": "a write that changes nothing is a bug (a typo'd or empty update)",
            "fix": "set at least one field on the update model",
        }

    async def test_a_workflow_that_vanishes_mid_write_is_named_in_the_error(
        self, repo: WorkflowsRepository
    ) -> None:
        with patch.object(repo, "_fetch", return_value=None):
            with pytest.raises(RepositoryError, match="workflow wf_gone vanished mid-write"):
                await repo._reread("wf_gone")

    async def test_a_gateless_workflow_counts_no_skip(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        created = await repo.create(_workflow())

        await repo.remember_gate_skip(
            created.id, OWNER, GateSkipRecord(event="mail", at=NOW, certainty=0.9)
        )

        assert await _sql(
            pg_engine, "SELECT gate_skipped_count FROM workflows WHERE id = :id", id=created.id
        ) == [(0,)]


class TestFiltersAndPages:
    async def test_a_page_of_a_users_workflows_holds_only_its_limit(
        self, repo: WorkflowsRepository
    ) -> None:
        made = [
            await repo.create(_workflow(created_at=NOW - timedelta(hours=hours)))
            for hours in range(3)
        ]

        newest_two = await repo.list_for_user(OWNER, unlisted_keys=UNLISTED_KEYS, limit=2)

        assert [w.id for w in newest_two] == [made[0].id, made[1].id]

    async def test_workflows_found_by_id_are_only_the_ones_named(
        self, repo: WorkflowsRepository
    ) -> None:
        named = await repo.create(_workflow())
        await repo.create(_workflow())

        assert [w.id for w in await repo.find_by_ids_for_user([named.id], OWNER)] == [named.id]

    async def test_trigger_references_count_the_other_workflows_only(
        self, repo: WorkflowsRepository
    ) -> None:
        first = await repo.create(_workflow(trigger_config=_integration(ids=["ti_a", "ti_b"])))

        assert await repo.count_trigger_references("ti_b", excluding_workflow_id=first.id) == 0

    async def test_a_slug_held_by_another_public_workflow_still_conflicts(
        self, repo: WorkflowsRepository
    ) -> None:
        public = await repo.create(_workflow(is_public=True, slug="s"))

        assert await repo.find_public_slug_conflict("s", exclude_id="wf_other") == public

    async def test_a_public_lookup_returns_the_one_asked_for(
        self, repo: WorkflowsRepository
    ) -> None:
        await repo.create(_workflow(is_public=True, slug="first"))
        wanted = await repo.create(_workflow(is_public=True, slug="second"))
        await repo.create(_workflow(is_public=True, slug="third"))

        by_slug = await repo.get_public_with_creator("second", by_slug=True)
        by_id = await repo.get_public_with_creator(wanted.id, by_slug=False)

        assert by_slug is not None and by_slug.id == wanted.id
        assert by_id is not None and by_id.id == wanted.id

    async def test_seeding_explore_templates_leaves_other_workflows_with_the_same_slug(
        self, repo: WorkflowsRepository
    ) -> None:
        mine = await repo.create(_workflow(slug="a"))
        other = await repo.create(_workflow(slug="elsewhere"))
        template = ExploreTemplate(
            workflow=_workflow(user_id=None, is_explore=True, slug="a"), categories=["featured"]
        )

        pruned = await repo.replace_explore_templates([template], prune=True)

        assert pruned == 0
        assert {w.id for w in await repo.find_by_ids([mine.id, other.id])} == {mine.id, other.id}


class TestMarketplacePages:
    async def _publics(self, repo: WorkflowsRepository, count: int) -> list[str]:
        return [
            (
                await repo.create(
                    _workflow(
                        is_public=True,
                        slug=f"p{number}",
                        created_at=NOW - timedelta(hours=number),
                        steps=[WorkflowStep(title="s", category="gmail", description="d")],
                    )
                )
            ).id
            for number in range(count)
        ]

    async def test_a_community_page_holds_only_its_limit(self, repo: WorkflowsRepository) -> None:
        newest, *_ = await self._publics(repo, 3)

        assert [r.id for r in await repo.find_community(limit=1, offset=0)] == [newest]

    async def test_an_explore_page_holds_its_limit_from_its_offset(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        made = [
            await repo.create(_workflow(is_explore=True, slug=f"e{number}")) for number in range(3)
        ]
        for number, workflow in enumerate(made):
            await _age(pg_engine, [workflow.id], NOW - timedelta(hours=number))

        page = await repo.find_explore(limit=1, offset=1)

        assert [r.id for r in page] == [made[1].id]

    async def test_a_step_category_page_lists_only_the_matching_busiest_first(
        self, repo: WorkflowsRepository
    ) -> None:
        idle, busy, _ = await self._publics(repo, 3)
        await _ran(busy, 2)
        await repo.create(
            _workflow(
                is_public=True,
                slug="slack-only",
                steps=[WorkflowStep(title="s", category="slack", description="d")],
            )
        )

        page = await repo.find_public_by_step_category("gmail", limit=2, offset=0)

        assert [r.id for r in page] == [busy, idle]
        assert await repo.count_public_by_step_category("gmail") == 3


class TestSchedulerBoundaries:
    async def test_a_workflow_stale_exactly_at_the_cutoff_is_not_yet_stale(
        self, repo: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        cutoff = datetime.now(UTC) - timedelta(hours=1)
        created = await repo.create(_workflow(status=ScheduledTaskStatus.EXECUTING))
        await _age(pg_engine, [created.id], cutoff)

        assert await repo.find_stale_executing(cutoff) == []

    async def test_a_claim_pinned_to_an_occurrence_claims_that_workflow_alone(
        self, repo: WorkflowsRepository
    ) -> None:
        fire = NOW + timedelta(hours=5)
        target = await repo.create(_scheduled(fire))
        sibling = await repo.create(_scheduled(fire))

        assert await repo.claim_for_execution(target.id, expected_next_run=fire) is True
        assert (await _stored(repo, sibling.id)).status == ScheduledTaskStatus.SCHEDULED

    async def test_a_claim_pinned_to_one_second_refuses_the_next_second(
        self, repo: WorkflowsRepository
    ) -> None:
        fire = NOW + timedelta(hours=5)
        created = await repo.create(_scheduled(fire + timedelta(seconds=1)))

        assert await repo.claim_for_execution(created.id, expected_next_run=fire) is False

    async def test_a_stamp_exactly_one_interval_old_is_not_renewed(
        self, repo: WorkflowsRepository
    ) -> None:
        created = await repo.create(_workflow(trigger_config=_integration()))
        age = {"age": TRIGGER_EVENT_STAMP_INTERVAL, "id": created.id}

        @unit_of_work
        async def age_then_note() -> object:
            uow = current_unit()
            await uow.execute(
                text(
                    "UPDATE workflows SET trigger_last_event_at = now() - CAST(:age AS interval)"
                    " WHERE id = :id"
                ).bindparams(**age)
            )
            await repo.note_trigger_event([created.id])
            kept = await uow.execute(
                text(
                    "SELECT trigger_last_event_at = now() - CAST(:age AS interval)"
                    " FROM workflows WHERE id = :id"
                ).bindparams(**age)
            )
            return kept.scalar_one()

        assert await age_then_note() is True
