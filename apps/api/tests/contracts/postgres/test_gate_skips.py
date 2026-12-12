"""A gate's skips are a count and one row each, so skips at once are all counted and kept in order."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.trigger_gates import GATE_RECENT_SKIPS_KEPT, GateAuthor
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.todos import TodosRepository
from app.db.repositories.workflows import WorkflowsRepository
from app.models.todo_models import TodoDocument
from app.models.trigger_gate_models import AuthoredGate, GateSkipRecord
from app.models.trigger_subscription_models import (
    SubscriptionAction,
    SubscriptionResolution,
    TriggerSubscription,
)
from app.models.workflow_models import (
    TriggerConfig,
    TriggerType,
    WorkflowDocument,
    WorkflowStep,
    WorkflowUpdate,
)

OWNER = "6812f0b3c9a14e2b7d5a9d01"
NOON = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
CONDITION = "the email is from a customer about billing"

pytestmark = pytest.mark.usefixtures("pg_engine")


def _skip(number: int) -> GateSkipRecord:
    return GateSkipRecord(
        event=f"mail {number}", at=NOON + timedelta(minutes=number), certainty=0.9
    )


def _gate(**fields: object) -> AuthoredGate:
    return AuthoredGate.model_validate(
        {"condition": CONDITION, "author": GateAuthor.GAIA, **fields}
    )


@pytest.fixture
async def workflows(make_user: MakeUser) -> WorkflowsRepository:
    await make_user(OWNER)
    return WorkflowsRepository()


@pytest.fixture
async def todos(make_user: MakeUser) -> TodosRepository:
    await make_user(OWNER)
    return TodosRepository()


async def _workflow(repo: WorkflowsRepository, gate: AuthoredGate | None) -> str:
    created = await repo.create(
        WorkflowDocument(
            user_id=OWNER,
            title="Triage",
            prompt="triage the mail",
            delivery=WorkflowDelivery.NOW,
            steps=[WorkflowStep(id="s1", title="step", category="gmail", description="d")],
            trigger_config=TriggerConfig(
                type=TriggerType.INTEGRATION, trigger_name="gmail_new_message"
            ),
            gate=gate,
        )
    )
    return created.id


async def _gate_of_workflow(repo: WorkflowsRepository, workflow_id: str) -> AuthoredGate | None:
    stored = await repo.get_for_user(workflow_id, OWNER)
    assert stored is not None
    assert stored.gate is None or isinstance(stored.gate, AuthoredGate)
    return stored.gate


async def _watched(repo: TodosRepository, gate: AuthoredGate | None) -> tuple[str, str]:
    created = await repo.create(
        TodoDocument(
            user_id=OWNER,
            title="Watch mail",
            trigger_subscriptions=[
                TriggerSubscription(
                    trigger_name="gmail_new_message",
                    action=SubscriptionAction.EXECUTE,
                    resolution=SubscriptionResolution.ACCOUNT,
                    gate=gate,
                )
            ],
        )
    )
    return created.id, created.trigger_subscriptions[0].id


async def _gate_of_watch(repo: TodosRepository, todo_id: str) -> AuthoredGate | None:
    stored = await repo.get_by_id(todo_id)
    assert stored is not None
    gate = stored.trigger_subscriptions[0].gate
    assert gate is None or isinstance(gate, AuthoredGate)
    return gate


class TestWorkflowGate:
    async def test_skips_at_once_are_all_counted(self, workflows: WorkflowsRepository) -> None:
        workflow_id = await _workflow(workflows, _gate())

        await asyncio.gather(
            *(workflows.remember_gate_skip(workflow_id, OWNER, _skip(n)) for n in range(8))
        )

        gate = await _gate_of_workflow(workflows, workflow_id)
        assert gate is not None
        assert gate.skipped_count == 8
        assert len(gate.recent_skips) == GATE_RECENT_SKIPS_KEPT

    async def test_the_newest_skips_are_kept_oldest_first(
        self, workflows: WorkflowsRepository
    ) -> None:
        workflow_id = await _workflow(workflows, _gate())

        for number in range(7):
            await workflows.remember_gate_skip(workflow_id, OWNER, _skip(number))

        gate = await _gate_of_workflow(workflows, workflow_id)
        assert gate is not None
        assert gate.skipped_count == 7
        assert [skip.event for skip in gate.recent_skips] == [f"mail {n}" for n in range(2, 7)]

    async def test_a_workflow_without_a_gate_records_nothing(
        self, workflows: WorkflowsRepository
    ) -> None:
        workflow_id = await _workflow(workflows, None)

        await workflows.remember_gate_skip(workflow_id, OWNER, _skip(1))

        assert await _gate_of_workflow(workflows, workflow_id) is None

    async def test_turning_the_gate_off_keeps_its_skips(
        self, workflows: WorkflowsRepository
    ) -> None:
        workflow_id = await _workflow(workflows, _gate())
        await workflows.remember_gate_skip(workflow_id, OWNER, _skip(1))
        counted = await _gate_of_workflow(workflows, workflow_id)
        assert counted is not None

        await workflows.update_for_user(
            workflow_id,
            OWNER,
            WorkflowUpdate(
                gate=AuthoredGate.model_validate({**counted.model_dump(), "enabled": False})
            ),
        )

        gate = await _gate_of_workflow(workflows, workflow_id)
        assert gate is not None
        assert gate.enabled is False
        assert (gate.skipped_count, len(gate.recent_skips)) == (1, 1)

    async def test_a_new_condition_starts_with_no_skips(
        self, workflows: WorkflowsRepository
    ) -> None:
        workflow_id = await _workflow(workflows, _gate())
        await workflows.remember_gate_skip(workflow_id, OWNER, _skip(1))

        await workflows.update_for_user(
            workflow_id,
            OWNER,
            WorkflowUpdate(gate=_gate(condition="the email is from my landlord")),
        )

        gate = await _gate_of_workflow(workflows, workflow_id)
        assert gate is not None
        assert (gate.skipped_count, gate.recent_skips) == (0, [])

    async def test_a_gate_created_with_skips_keeps_them(
        self, workflows: WorkflowsRepository
    ) -> None:
        workflow_id = await _workflow(
            workflows, _gate(skipped_count=9, recent_skips=[_skip(1), _skip(2)])
        )

        gate = await _gate_of_workflow(workflows, workflow_id)
        assert gate is not None
        assert gate.skipped_count == 9
        assert [skip.event for skip in gate.recent_skips] == ["mail 1", "mail 2"]


class TestWatchGate:
    async def test_skips_at_once_are_all_counted(self, todos: TodosRepository) -> None:
        todo_id, watch_id = await _watched(todos, _gate())

        await asyncio.gather(
            *(
                todos.remember_subscription_gate_skip(
                    user_id=OWNER, subscription_id=watch_id, skip=_skip(n)
                )
                for n in range(8)
            )
        )

        gate = await _gate_of_watch(todos, todo_id)
        assert gate is not None
        assert gate.skipped_count == 8
        assert len(gate.recent_skips) == GATE_RECENT_SKIPS_KEPT

    async def test_a_watch_without_a_gate_records_nothing(
        self, todos: TodosRepository, pg_engine: AsyncEngine
    ) -> None:
        todo_id, watch_id = await _watched(todos, None)

        await todos.remember_subscription_gate_skip(
            user_id=OWNER, subscription_id=watch_id, skip=_skip(1)
        )

        async with pg_engine.connect() as connection:
            rows = await connection.execute(
                text(
                    "SELECT (SELECT count(*) FROM todo_watch_gate_skips WHERE todo_id = :todo),"
                    " gate_skipped_count FROM todo_trigger_subscriptions WHERE id = :watch"
                ),
                {"todo": todo_id, "watch": watch_id},
            )
        assert rows.one() == (0, 0)

    async def test_the_newest_skips_are_kept_oldest_first(self, todos: TodosRepository) -> None:
        todo_id, watch_id = await _watched(todos, _gate())

        for number in range(7):
            await todos.remember_subscription_gate_skip(
                user_id=OWNER, subscription_id=watch_id, skip=_skip(number)
            )

        gate = await _gate_of_watch(todos, todo_id)
        assert gate is not None
        assert gate.skipped_count == 7
        assert [skip.event for skip in gate.recent_skips] == [f"mail {n}" for n in range(2, 7)]

    async def test_a_new_condition_starts_with_no_skips(self, todos: TodosRepository) -> None:
        todo_id, watch_id = await _watched(todos, _gate())
        await todos.remember_subscription_gate_skip(
            user_id=OWNER, subscription_id=watch_id, skip=_skip(1)
        )

        await todos.set_subscription_gate(
            todo_id,
            user_id=OWNER,
            subscription_id=watch_id,
            gate=_gate(condition="the email is from my landlord"),
        )

        gate = await _gate_of_watch(todos, todo_id)
        assert gate is not None
        assert (gate.skipped_count, gate.recent_skips) == (0, [])

    async def test_a_gate_set_with_its_skips_keeps_them(self, todos: TodosRepository) -> None:
        todo_id, watch_id = await _watched(todos, _gate())
        await todos.remember_subscription_gate_skip(
            user_id=OWNER, subscription_id=watch_id, skip=_skip(1)
        )
        counted = await _gate_of_watch(todos, todo_id)
        assert counted is not None

        await todos.set_subscription_gate(
            todo_id,
            user_id=OWNER,
            subscription_id=watch_id,
            gate=AuthoredGate.model_validate({**counted.model_dump(), "enabled": False}),
        )

        gate = await _gate_of_watch(todos, todo_id)
        assert gate is not None
        assert (gate.enabled, gate.skipped_count, len(gate.recent_skips)) == (False, 1, 1)

    async def test_a_watch_created_with_skips_keeps_them(self, todos: TodosRepository) -> None:
        todo_id, _ = await _watched(todos, _gate(skipped_count=4, recent_skips=[_skip(1)]))

        gate = await _gate_of_watch(todos, todo_id)
        assert gate is not None
        assert (gate.skipped_count, [skip.event for skip in gate.recent_skips]) == (4, ["mail 1"])


class TestStorage:
    async def test_a_skip_is_a_row_and_never_part_of_the_stored_gate(
        self, workflows: WorkflowsRepository, pg_engine: AsyncEngine
    ) -> None:
        workflow_id = await _workflow(workflows, _gate())

        for number in range(3):
            await workflows.remember_gate_skip(workflow_id, OWNER, _skip(number))

        async with pg_engine.connect() as connection:
            rows = await connection.execute(
                text(
                    "SELECT (SELECT count(*) FROM workflow_gate_skips WHERE workflow_id = :id),"
                    " gate ? 'recent_skips', gate ? 'skipped_count', gate_skipped_count"
                    " FROM workflows WHERE id = :id"
                ),
                {"id": workflow_id},
            )
        assert rows.one() == (3, False, False, 3)
