"""The outbox on real Postgres: a row commits with its change, runs once, retries, then fails for good.

Regression: billing's post-commit effects (the welcome email, the workflow pause and resume, the
paid-state sync) were held in memory by uow.after_commit, so a crash after the commit, or one
raising step, lost the rest. They are outbox rows now, written in the change's own transaction.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.test_payment_webhook_claim import _delivery

from app.constants.outbox import OUTBOX_MAX_ATTEMPTS, OutboxEffect, OutboxOutcome
from app.constants.payments import SubscriptionWorkflowSync
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import Owed, SubscriptionAutomationSync, SupportEmails
from app.models.webhook_models import WebhookProcessingStatus
from app.services.outbox import effects
from app.services.outbox.drain import drain_outbox
from app.services.outbox.metrics import OUTBOX_EFFECT_TOTAL
from app.services.payments import subscription_events
from app.services.payments.payment_webhook_service import payment_webhook_service
from app.services.workflow.subscription_pause import SYNC_ACTIONS
from shared.py.analytics import UserId
from shared.py.ids import new_object_id


class _Abort(Exception):
    """Raised inside a unit to roll it back."""


def _support_emails(ticket_id: str) -> list[Owed]:
    emails = SupportEmails(
        request_id=f"req-{ticket_id}", ticket_id=ticket_id, support_emails=["s@x"]
    )
    return [Owed(payload=emails, key=ticket_id)]


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[object, ...]]:
    async with engine.connect() as connection:
        return [tuple(row) for row in await connection.execute(text(sql))]


async def _make_due(engine: AsyncEngine) -> None:
    """Bring every pending row's retry forward to now, as the backoff's passing would."""
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE outbox SET run_after = now() WHERE status = 'pending'")
        )


@pytest.fixture
async def outbox_loses_a_deadlock_once(pg_engine: AsyncEngine) -> AsyncIterator[None]:
    """Make Postgres abort the first transaction that writes an outbox row with deadlock_detected."""
    async with pg_engine.begin() as connection:
        await connection.execute(text("CREATE SEQUENCE outbox_conflict_once"))
        await connection.execute(
            text(
                "CREATE FUNCTION outbox_conflict_once() RETURNS trigger LANGUAGE plpgsql AS $$"
                " BEGIN IF nextval('outbox_conflict_once') = 1 THEN"
                " RAISE EXCEPTION 'lost a lock cycle' USING ERRCODE = 'deadlock_detected';"
                " END IF; RETURN NULL; END $$"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER outbox_conflict_once AFTER INSERT ON outbox"
                " FOR EACH STATEMENT EXECUTE FUNCTION outbox_conflict_once()"
            )
        )
    yield
    async with pg_engine.begin() as connection:
        await connection.execute(text("DROP TRIGGER outbox_conflict_once ON outbox"))
        await connection.execute(text("DROP FUNCTION outbox_conflict_once()"))
        await connection.execute(text("DROP SEQUENCE outbox_conflict_once"))


@pytest.fixture
def ran() -> Iterator[AsyncMock]:
    """Stand in for the support-emails effect, recording each payload it is run with."""
    recorder = AsyncMock()
    with patch.dict(effects.EFFECTS, {OutboxEffect.SUPPORT_EMAILS: recorder}):
        yield recorder


async def test_a_row_written_in_a_rolled_back_unit_never_runs(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    @unit_of_work
    async def owe_then_abort() -> None:
        await outbox_repository.add(_support_emails("T-1"), user_id=None)
        raise _Abort

    with pytest.raises(_Abort):
        await owe_then_abort()

    outcomes = await drain_outbox()

    assert await _rows(pg_engine, "SELECT id FROM outbox") == []
    assert sum(outcomes.values()) == 0
    ran.assert_not_awaited()


async def test_rows_an_attempt_that_lost_a_conflict_wrote_do_not_exist(
    pg_engine: AsyncEngine, outbox_loses_a_deadlock_once: None
) -> None:
    attempts: list[int] = []

    @unit_of_work
    async def owe() -> None:
        attempts.append(len(attempts) + 1)
        await outbox_repository.add(_support_emails(f"attempt-{len(attempts)}"), user_id=None)

    await owe()

    assert attempts == [1, 2]
    assert await _rows(pg_engine, "SELECT key FROM outbox") == [("attempt-2",)]


async def test_a_committed_row_runs_once_across_concurrent_drainers(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    keys = [f"T-{n}" for n in range(12)]

    @unit_of_work
    async def owe() -> None:
        for key in keys:
            await outbox_repository.add(_support_emails(key), user_id=None)

    await owe()

    async def slow(payload: object) -> None:
        await asyncio.sleep(0.05)

    ran.side_effect = slow
    results = await asyncio.gather(drain_outbox(), drain_outbox(), drain_outbox())

    ran_for = sorted(str(call.args[0]["ticket_id"]) for call in ran.await_args_list)
    assert ran_for == sorted(keys)
    assert sum(result[OutboxOutcome.DONE] for result in results) == len(keys)
    assert await _rows(pg_engine, "SELECT DISTINCT status, attempts FROM outbox") == [("done", 1)]
    assert sum((await drain_outbox()).values()) == 0


async def test_a_row_another_drainer_holds_is_skipped_not_waited_on(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    await outbox_repository.add(_support_emails("T-held"), user_id=None)

    async with pg_engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT id FROM outbox FOR UPDATE"))
        outcomes = await asyncio.wait_for(drain_outbox(), timeout=10)
        await holder.rollback()

    assert sum(outcomes.values()) == 0
    ran.assert_not_awaited()
    assert (await drain_outbox())[OutboxOutcome.DONE] == 1


async def test_the_same_effect_owed_twice_for_one_fact_is_one_row(pg_engine: AsyncEngine) -> None:
    first = await outbox_repository.add(_support_emails("T-2"), user_id=None)
    again = await outbox_repository.add(_support_emails("T-2"), user_id=None)

    assert (first, again) == (1, 0)
    assert len(await _rows(pg_engine, "SELECT id FROM outbox")) == 1


async def test_a_failing_effect_retries_with_backoff_then_lands_in_failed(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    ran.side_effect = RuntimeError("provider down")
    await outbox_repository.add(_support_emails("T-3"), user_id=None)
    failed_before = OUTBOX_EFFECT_TOTAL.labels(
        OutboxEffect.SUPPORT_EMAILS.value, OutboxOutcome.FAILED.value
    )._value.get()

    first = await drain_outbox()
    ((status, attempts, error, waits),) = await _rows(
        pg_engine, "SELECT status, attempts, last_error, run_after > now() FROM outbox"
    )
    assert first == {OutboxOutcome.RETRIED: 1}
    assert (status, attempts, error, waits) == ("pending", 1, "RuntimeError: provider down", True)
    assert sum((await drain_outbox()).values()) == 0

    for _ in range(OUTBOX_MAX_ATTEMPTS - 1):
        await _make_due(pg_engine)
        await drain_outbox()

    assert await _rows(pg_engine, "SELECT status, attempts FROM outbox") == [
        ("failed", OUTBOX_MAX_ATTEMPTS)
    ]
    assert ran.await_count == OUTBOX_MAX_ATTEMPTS
    await _make_due(pg_engine)
    assert sum((await drain_outbox()).values()) == 0
    failed_after = OUTBOX_EFFECT_TOTAL.labels(
        OutboxEffect.SUPPORT_EMAILS.value, OutboxOutcome.FAILED.value
    )._value.get()
    assert failed_after - failed_before == 1


async def test_a_row_whose_drainer_died_every_time_fails_without_running_again(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    await outbox_repository.add(_support_emails("T-4"), user_id=None)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE outbox SET attempts = :attempts"), {"attempts": OUTBOX_MAX_ATTEMPTS}
        )

    assert await drain_outbox() == {OutboxOutcome.FAILED: 1}
    ran.assert_not_awaited()


@pytest.fixture
def after_commit_effects() -> Iterator[None]:
    """Keep the droppable after-commit steps (plan cache, analytics) and the account sync off Redis and PostHog."""
    with (
        patch.object(subscription_events, "_after_activation", AsyncMock()),
        patch.object(subscription_events, "_after_transition", AsyncMock()),
        patch("app.services.payments.payment_webhook_service.schedule_account_sync", MagicMock()),
    ):
        yield


async def test_billing_writes_its_outbox_rows_with_the_change_and_the_drain_runs_them(
    pg_engine: AsyncEngine, make_user: MakeUser, after_commit_effects: None
) -> None:
    user_id = await make_user(new_object_id())
    activation = _delivery(user_id)
    lapse = _delivery(user_id, "subscription.on_hold")
    lapse["timestamp"] = "2099-01-01T00:00:00Z"

    await payment_webhook_service.process_webhook(activation, "wh_outbox_active")
    await payment_webhook_service.process_webhook(lapse, "wh_outbox_hold")

    owed = await _rows(
        pg_engine,
        "SELECT effect, payload ->> 'sync', user_id FROM outbox ORDER BY effect, payload ->> 'sync'",
    )
    assert owed == [
        ("inbox_desk_provision", None, user_id),
        ("paid_person_sync", None, user_id),
        ("subscription_welcome_email", None, user_id),
        ("subscription_workflow_sync", SubscriptionWorkflowSync.PAUSE.value, user_id),
        ("subscription_workflow_sync", SubscriptionWorkflowSync.RESUME.value, user_id),
        ("subscription_workflow_sync", SubscriptionWorkflowSync.RESUME_PAUSED.value, user_id),
    ]

    moved = MagicMock()
    actions = {sync: AsyncMock(return_value=0) for sync in SubscriptionWorkflowSync}
    for sync, action in actions.items():
        moved.attach_mock(action, sync.value)
    with (
        patch.object(effects, "send_pro_subscription_email", AsyncMock()) as mailed,
        patch.object(effects, "queue_inbox_desk_provision", AsyncMock()) as desk,
        patch.object(subscription_events, "identify_user", MagicMock()) as identified,
        patch.dict(SYNC_ACTIONS, actions),
    ):
        drained = [await drain_outbox() for _ in range(4)]

    # The three automation moves share the user's ordering key: one per drain, in write order.
    done = OutboxOutcome.DONE
    assert drained == [{done: 4}, {done: 1}, {done: 1}, {}]
    assert [name for name, _, _ in moved.mock_calls] == [
        SubscriptionWorkflowSync.RESUME.value,
        SubscriptionWorkflowSync.RESUME_PAUSED.value,
        SubscriptionWorkflowSync.PAUSE.value,
    ]

    assert await _rows(pg_engine, "SELECT DISTINCT status FROM outbox") == [("done",)]
    assert mailed.await_args is not None
    assert (
        mailed.await_args.kwargs["idempotency_key"] == "pro-subscription-email:sub_claim_regression"
    )
    desk.assert_awaited_once_with(user_id)
    [paid] = identified.call_args_list
    assert paid.args[0] == UserId(user_id)
    assert paid.args[1]["is_subscribed"] is False
    for action in actions.values():
        action.assert_awaited_once_with(user_id)


async def test_a_billing_change_that_rolls_back_owes_nothing(
    pg_engine: AsyncEngine, make_user: MakeUser, after_commit_effects: None
) -> None:
    user_id = await make_user(new_object_id())

    with patch.object(
        subscription_repository,
        "create",
        AsyncMock(side_effect=RuntimeError("database went away")),
    ):
        await payment_webhook_service.process_webhook(_delivery(user_id), "wh_outbox_crash")

    assert await _rows(pg_engine, "SELECT id FROM outbox") == []


async def test_a_billing_change_that_loses_a_deadlock_is_re_run_whole_and_owes_each_effect_once(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    after_commit_effects: None,
    outbox_loses_a_deadlock_once: None,
) -> None:
    user_id = await make_user(new_object_id())

    result = await payment_webhook_service.process_webhook(_delivery(user_id), "wh_deadlock")

    assert result.status == WebhookProcessingStatus.PROCESSED
    assert await _rows(pg_engine, "SELECT webhook_id FROM processed_webhooks") == [("wh_deadlock",)]
    owed = await _rows(
        pg_engine,
        "SELECT effect, payload ->> 'sync' FROM outbox ORDER BY effect, payload ->> 'sync'",
    )
    assert owed == [
        ("inbox_desk_provision", None),
        ("subscription_welcome_email", None),
        ("subscription_workflow_sync", SubscriptionWorkflowSync.RESUME.value),
        ("subscription_workflow_sync", SubscriptionWorkflowSync.RESUME_PAUSED.value),
    ]


async def test_a_later_row_of_one_ordering_key_waits_for_the_earlier_one_across_its_retries(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    pause, resume = SubscriptionWorkflowSync.PAUSE, SubscriptionWorkflowSync.RESUME
    await outbox_repository.add(
        [
            Owed(payload=SubscriptionAutomationSync(user_id=user_id, sync=sync), key=sync.value)
            for sync in (pause, resume)
        ],
        user_id=user_id,
    )
    ran: list[SubscriptionWorkflowSync] = []

    def action(sync: SubscriptionWorkflowSync, failures: int) -> AsyncMock:
        async def run(_: str) -> int:
            ran.append(sync)
            if ran.count(sync) <= failures:
                raise RuntimeError("workflow store down")
            return 0

        return AsyncMock(side_effect=run)

    with patch.dict(
        SYNC_ACTIONS,
        {pause: action(pause, failures=1), resume: action(resume, failures=0)},
    ):
        assert await drain_outbox() == {OutboxOutcome.RETRIED: 1}
        await _make_due(pg_engine)
        assert await drain_outbox() == {OutboxOutcome.DONE: 1}
        assert await drain_outbox() == {OutboxOutcome.DONE: 1}

    assert ran == [pause, pause, resume]
