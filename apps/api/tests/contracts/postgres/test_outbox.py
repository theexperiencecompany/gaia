"""The outbox on real Postgres: a row commits with its change, runs once, retries, then fails for good.

Regression: billing's post-commit effects (the welcome email, the workflow pause and resume, the
paid-state sync) were held in memory by uow.after_commit, so a crash after the commit, or one
raising step, lost the rest. They are outbox rows now, written in the change's own transaction.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests._harness.waits import never
from tests.contracts.postgres.conftest import MakeUser, await_lock_wait
from tests.contracts.postgres.test_payment_webhook_claim import _delivery

from app.constants.db import OUTBOX_ORDERING_LOCK_CLASS
from app.constants.outbox import (
    OUTBOX_BATCH_SIZE,
    OUTBOX_MAX_ATTEMPTS,
    OutboxEffect,
    OutboxOutcome,
)
from app.constants.payments import SubscriptionWorkflowSync
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.unit_of_work import unit_of_work
from app.models.email_models import EmailMessage
from app.models.outbox_models import (
    DeletedChats,
    OutboundEmail,
    OutboxDocument,
    OutboxPayload,
    Owed,
    SubscriptionAutomationSync,
    SupportEmails,
)
from app.models.webhook_models import WebhookProcessingStatus
from app.services.outbox import effects
from app.services.outbox.drain import drain_outbox
from app.services.outbox.metrics import OUTBOX_EFFECT_TOTAL, create_outbox_series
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

    everyone_claimed = asyncio.Barrier(3)
    claim_due = outbox_repository.claim_due

    async def claim_with_the_others(*args: Any) -> list[OutboxDocument]:
        claimed = await claim_due(*args)
        await everyone_claimed.wait()
        return claimed

    with patch.object(outbox_repository, "claim_due", claim_with_the_others):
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
        patch("app.services.payments.webhook_delivery.schedule_account_sync", MagicMock()),
    ):
        yield


@pytest.mark.usefixtures("pro_plan")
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
        ("seller_overlap", None, user_id),
        ("subscription_welcome_email", None, user_id),
        ("subscription_workflow_sync", SubscriptionWorkflowSync.PAUSE.value, user_id),
        ("subscription_workflow_sync", SubscriptionWorkflowSync.RESUME.value, user_id),
        ("subscription_workflow_sync", SubscriptionWorkflowSync.RESUME_PAUSED.value, user_id),
    ]

    [(pause_key,)] = await _rows(
        pg_engine, "SELECT key FROM outbox WHERE payload ->> 'sync' = 'pause'"
    )
    assert str(pause_key).endswith(":2099-01-01T00:00:00Z:pause")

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
    assert drained == [{done: 5}, {done: 1}, {done: 1}, {}]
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
        "create_if_absent",
        AsyncMock(side_effect=RuntimeError("database went away")),
    ):
        await payment_webhook_service.process_webhook(_delivery(user_id), "wh_outbox_crash")

    assert await _rows(pg_engine, "SELECT id FROM outbox") == []


@pytest.mark.usefixtures("pro_plan")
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
        ("seller_overlap", None),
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


def _move(user_id: str, sync: SubscriptionWorkflowSync) -> list[Owed]:
    move = SubscriptionAutomationSync(user_id=user_id, sync=sync)
    return [Owed(payload=move, key=f"{user_id}:{sync.value}")]


@pytest.mark.regression
async def test_a_later_row_of_one_ordering_key_cannot_commit_before_the_earlier_one(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    """A pause ran while the resume before it was still committing, and switched a payer off."""
    user_id, bystander = await make_user(new_object_id()), await make_user(new_object_id())
    written, release = asyncio.Event(), asyncio.Event()

    @unit_of_work
    async def resume_then_hold() -> None:
        await outbox_repository.add(
            _move(user_id, SubscriptionWorkflowSync.RESUME), user_id=user_id
        )
        written.set()
        await release.wait()

    earlier = asyncio.create_task(resume_then_hold())
    await written.wait()
    later = asyncio.create_task(
        outbox_repository.add(_move(user_id, SubscriptionWorkflowSync.PAUSE), user_id=user_id)
    )
    await await_lock_wait(pg_engine)
    waited_on = (
        "SELECT DISTINCT classid::int FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
        " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    )
    assert await _rows(pg_engine, waited_on) == [(OUTBOX_ORDERING_LOCK_CLASS,)]
    await outbox_repository.add(_move(bystander, SubscriptionWorkflowSync.PAUSE), user_id=bystander)
    assert await _rows(pg_engine, "SELECT user_id FROM outbox") == [(bystander,)]

    release.set()
    await asyncio.gather(earlier, later)

    in_order = "SELECT user_id, payload->>'sync' FROM outbox ORDER BY seq"
    moves = [sync for owner, sync in await _rows(pg_engine, in_order) if owner == user_id]
    assert moves == ["resume", "pause"]


class _Stamped(OutboxPayload):
    """A payload carrying a datetime, which only a JSON dump can store."""

    effect: ClassVar[OutboxEffect] = OutboxEffect.SUPPORT_EMAILS

    at: datetime


async def _claim_one(lease: timedelta = timedelta(minutes=5)) -> OutboxDocument:
    [row] = await outbox_repository.claim_due(10, lease)
    return row


async def test_owing_nothing_adds_nothing(pg_engine: AsyncEngine) -> None:
    assert await outbox_repository.add([], user_id=None) == 0
    assert await _rows(pg_engine, "SELECT id FROM outbox") == []


async def test_a_batch_counts_only_the_rows_that_were_new(pg_engine: AsyncEngine) -> None:
    await outbox_repository.add(_support_emails("T-old"), user_id=None)

    added = await outbox_repository.add(
        [*_support_emails("T-old"), *_support_emails("T-a"), *_support_emails("T-b")],
        user_id=None,
    )

    assert added == 2
    assert len(await _rows(pg_engine, "SELECT id FROM outbox")) == 3


async def test_a_payload_is_stored_as_json_whatever_its_python_types(
    pg_engine: AsyncEngine,
) -> None:
    stamped = _Stamped(at=datetime(2026, 8, 16, 9, 30, tzinfo=UTC))

    await outbox_repository.add([Owed(payload=stamped, key="stamped")], user_id=None)

    assert await _rows(pg_engine, "SELECT payload ->> 'at' FROM outbox") == [
        ("2026-08-16T09:30:00Z",)
    ]


async def test_a_claim_takes_the_limit_of_the_longest_due_rows_oldest_first(
    pg_engine: AsyncEngine,
) -> None:
    for key in ("T-new", "T-oldest", "T-old"):
        await outbox_repository.add(_support_emails(key), user_id=None)
    for key, age in (("T-new", 1), ("T-oldest", 3), ("T-old", 2)):
        async with pg_engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE outbox SET run_after = now() - make_interval(mins => :age)"
                    " WHERE key = :key"
                ),
                {"age": age, "key": key},
            )

    claimed = await outbox_repository.claim_due(2, timedelta(minutes=5))

    assert {row.key for row in claimed} == {"T-oldest", "T-old"}


async def test_a_row_due_at_the_instant_of_the_claim_is_claimed(pg_engine: AsyncEngine) -> None:
    @unit_of_work
    async def owe_and_claim() -> list[OutboxDocument]:
        await outbox_repository.add(_support_emails("T-now"), user_id=None)
        return await outbox_repository.claim_due(10, timedelta(minutes=5))

    claimed = await owe_and_claim()

    assert [row.key for row in claimed] == ["T-now"]


async def test_a_claim_leases_the_row_so_a_second_claim_finds_nothing(
    pg_engine: AsyncEngine,
) -> None:
    await outbox_repository.add(_support_emails("T-lease"), user_id=None)

    first = await outbox_repository.claim_due(10, timedelta(minutes=5))

    assert [(row.key, row.attempts) for row in first] == [("T-lease", 1)]
    assert await outbox_repository.claim_due(10, timedelta(minutes=5)) == []
    assert await _rows(
        pg_engine,
        "SELECT run_after BETWEEN now() + interval '4 minutes' AND now() + interval '6 minutes'"
        " FROM outbox",
    ) == [(True,)]


async def test_completing_a_row_clears_the_error_its_earlier_attempt_left(
    pg_engine: AsyncEngine,
) -> None:
    await outbox_repository.add(_support_emails("T-heal"), user_id=None)
    failed = await _claim_one()
    assert await outbox_repository.settle_failure(failed.id, failed.attempts, "boom", timedelta(0))
    retried = await _claim_one()

    assert await outbox_repository.complete(retried.id, retried.attempts)

    assert await _rows(pg_engine, "SELECT status, last_error FROM outbox") == [("done", None)]


async def test_a_settle_from_a_lapsed_attempt_changes_nothing(pg_engine: AsyncEngine) -> None:
    await outbox_repository.add(_support_emails("T-stale"), user_id=None)
    claimed = await _claim_one()
    stale = claimed.attempts - 1

    assert not await outbox_repository.complete(claimed.id, stale)
    assert not await outbox_repository.settle_failure(claimed.id, stale, "late", None)

    assert await _rows(pg_engine, "SELECT status, last_error FROM outbox") == [("pending", None)]


async def test_the_migrated_table_takes_every_effect_the_code_can_owe(
    pg_engine: AsyncEngine,
) -> None:
    """A migration rebuilds the effect check from a list of its own; one left out refuses every such row."""
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO outbox (id, effect, key, payload) VALUES (:id, :effect, 'k', '{}')"),
            [{"id": new_object_id(), "effect": effect.value} for effect in OutboxEffect],
        )

    assert len(await _rows(pg_engine, "SELECT 1 FROM outbox")) == len(OutboxEffect)


def test_every_effect_and_outcome_series_exists_at_zero_after_startup() -> None:
    create_outbox_series()

    created = set(OUTBOX_EFFECT_TOTAL._metrics)
    assert created == {
        (effect.value, outcome.value) for effect in OutboxEffect for outcome in OutboxOutcome
    }


def _series(effect: OutboxEffect, outcome: OutboxOutcome) -> float:
    return OUTBOX_EFFECT_TOTAL.labels(effect.value, outcome.value)._value.get()


async def test_one_drain_claims_at_most_a_batch_of_due_rows(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    for n in range(OUTBOX_BATCH_SIZE + 1):
        await outbox_repository.add(_support_emails(f"T-batch-{n}"), user_id=None)

    assert await drain_outbox() == {OutboxOutcome.DONE: OUTBOX_BATCH_SIZE}
    assert await drain_outbox() == {OutboxOutcome.DONE: 1}


async def test_an_effect_that_outruns_its_timeout_is_retried_with_the_timeout_as_its_error(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    ran.side_effect = never
    await outbox_repository.add(_support_emails("T-slow"), user_id=None)

    with patch("app.services.outbox.drain.OUTBOX_EFFECT_TIMEOUT", timedelta(milliseconds=50)):
        assert await drain_outbox() == {OutboxOutcome.RETRIED: 1}

    assert await _rows(pg_engine, "SELECT status, last_error FROM outbox") == [
        ("pending", "TimeoutError: ")
    ]


async def test_a_finished_effect_is_counted_under_its_own_effect_and_logs_nothing(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    await outbox_repository.add(_support_emails("T-done"), user_id=None)
    done_before = _series(OutboxEffect.SUPPORT_EMAILS, OutboxOutcome.DONE)

    with patch("app.services.outbox.drain.log") as log:
        await drain_outbox()

    assert _series(OutboxEffect.SUPPORT_EMAILS, OutboxOutcome.DONE) == done_before + 1
    log.warning.assert_not_called()


async def test_an_effect_that_finishes_after_its_claim_lapsed_is_logged_with_its_row(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    async def lapses(payload: object) -> None:
        async with pg_engine.begin() as connection:
            await connection.execute(text("UPDATE outbox SET attempts = attempts + 1"))

    ran.side_effect = lapses
    await outbox_repository.add(_support_emails("T-lapsed"), user_id=None)
    ((row_id,),) = await _rows(pg_engine, "SELECT id FROM outbox")

    with patch("app.services.outbox.drain.log") as log:
        await drain_outbox()

    (call,) = log.warning.call_args_list
    assert call.kwargs == {
        "outbox_id": str(row_id),
        "effect": OutboxEffect.SUPPORT_EMAILS.value,
        "attempt": 1,
    }


async def test_a_failed_attempt_logs_its_row_attempt_and_error_and_counts_by_effect(
    pg_engine: AsyncEngine, ran: AsyncMock
) -> None:
    ran.side_effect = RuntimeError("provider down")
    await outbox_repository.add(_support_emails("T-fail"), user_id=None)
    ((row_id,),) = await _rows(pg_engine, "SELECT id FROM outbox")
    retried_before = _series(OutboxEffect.SUPPORT_EMAILS, OutboxOutcome.RETRIED)

    with patch("app.services.outbox.drain.log") as log:
        await drain_outbox()

    (call,) = log.warning.call_args_list
    assert call.kwargs == {
        "outbox_id": str(row_id),
        "effect": OutboxEffect.SUPPORT_EMAILS.value,
        "attempt": 1,
        "error": "RuntimeError: provider down",
    }
    assert _series(OutboxEffect.SUPPORT_EMAILS, OutboxOutcome.RETRIED) == retried_before + 1


async def test_the_emails_naming_a_person_are_theirs_and_every_one_about_them(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    gone, kept = await make_user(new_object_id()), await make_user(new_object_id())
    address = "mira@example.com"

    async def owe(key: str, *, user_id: str | None = None, **fields: object) -> None:
        message = {"sender": "s@x.co", "to": ["team@x.co"], "subject": "s", "html": "h", **fields}
        email = OutboundEmail(message=EmailMessage.model_validate(message))
        await outbox_repository.add([Owed(payload=email, key=key)], user_id=user_id)

    await owe("their-own", user_id=gone, to=["an-older-address@example.com"])
    await owe("as-a-visitor", to=["team@x.co", address])
    await owe("the-teams-copy", reply_to=address)
    await owe("about-their-link", html=f"<p>Owner: {gone}.</p>")
    await owe("someone-elses", user_id=kept, to=["mira@example.com.au"], html=f"<p>{kept}</p>")
    await owe("a-longer-address", to=["kamira@example.com"], reply_to="mira@example.co")
    await outbox_repository.add(_support_emails("T-kept"), user_id=gone)

    naming = {"their-own", "as-a-visitor", "the-teams-copy", "about-their-link"}
    assert set(await outbox_repository.email_keys_naming(gone, address)) == naming
    assert await outbox_repository.delete_emails_naming(gone, address) == len(naming)
    left = set(await _rows(pg_engine, "SELECT key FROM outbox"))
    assert left == {("T-kept",), ("a-longer-address",), ("someone-elses",)}


async def test_a_day_is_used_up_by_the_emails_settled_in_it_and_those_still_to_go(
    pg_engine: AsyncEngine,
) -> None:
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO outbox (id, effect, key, payload, status, updated_at)"
                " SELECT lpad(to_hex(n), 24, '0'), effect, n::text, '{}', status, at::timestamptz"
                " FROM (VALUES (1, 'email', 'done', '2026-12-25 00:00Z'),"
                " (2, 'account_deletion_email', 'failed', '2026-12-25 09:00Z'),"
                " (3, 'email', 'pending', '2026-12-24 23:59:59Z'),"
                " (4, 'email', 'done', '2026-12-24 23:59:59Z'),"
                " (7, 'email', 'failed', '2026-12-24 09:00Z'),"
                " (5, 'support_emails', 'done', '2026-12-25 09:00Z'),"
                " (6, 'support_emails', 'pending', '2026-12-25 09:00Z'))"
                " AS owed (n, effect, status, at)"
            )
        )

    assert await outbox_repository.emails_using_day(datetime(2026, 12, 25, tzinfo=UTC)) == 3


async def test_what_an_account_still_owes_for_its_deleted_chats_is_only_its_own_unfinished_rows(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user, someone_else = await make_user(new_object_id()), await make_user(new_object_id())

    def owed(owner: str, chat: str) -> list[Owed]:
        return [Owed(payload=DeletedChats(user_id=owner, conversation_ids=[chat]), key=chat)]

    for owner, chat in ((user, "done"), (user, "waiting"), (user, "given-up")):
        await outbox_repository.add(owed(owner, chat), user_id=owner)
    await outbox_repository.add(owed(someone_else, "theirs"), user_id=someone_else)
    await outbox_repository.add(_support_emails("T-1"), user_id=user)
    async with pg_engine.begin() as connection:
        for chat, status in (("done", "done"), ("given-up", "failed")):
            await connection.execute(
                text("UPDATE outbox SET status = :status WHERE key = :chat"),
                {"status": status, "chat": chat},
            )

    found = await outbox_repository.unfinished_deleted_chats(user)

    assert sorted(chat for row in found for chat in row.conversation_ids) == ["given-up", "waiting"]
