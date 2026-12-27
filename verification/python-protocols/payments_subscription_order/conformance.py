"""Replay the subscription-order model on the real reducer, one Postgres statement at a time.

Real: apply_subscription_event, its unit of work, the subscriptions and outbox repositories,
asyncpg and a migrated Postgres (harness/postgres.py): the wait on a held row and on another
report's uncommitted insert are Postgres's own. Stubbed: the after-commit effects (the plan-cache
drop and analytics), which touch no database.
"""

from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step

from app.models.webhook_models import DodoSubscriptionData
from app.services.payments import subscription_events
from app.services.payments.dodo_snapshot import dodo_snapshot
from app.services.payments.subscription_events import (
    SubscriptionEvent,
    SubscriptionEventKind,
    SubscriptionEventResult,
    apply_subscription_event,
)
from shared.py.ids import new_object_id

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
SUBSCRIPTION_ID = "sub_order"
START = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
KIND = {"active": SubscriptionEventKind.ACTIVATED, "on_hold": SubscriptionEventKind.ON_HOLD}
CLOCK = {"seed": 0, "old": 1, "new": 2}
DATA = dodo_snapshot(
    DodoSubscriptionData.model_validate(
        {
            "subscription_id": SUBSCRIPTION_ID,
            "product_id": "pdt_pro",
            "customer": {"customer_id": "cus_1", "email": "payer@example.com", "name": "P"},
            "billing": {"country": "US"},
            "status": "active",
            "currency": "USD",
            "quantity": 1,
            "recurring_pre_tax_amount": 3000,
            "payment_frequency_count": 1,
            "payment_frequency_interval": "Month",
            "subscription_period_count": 10,
            "subscription_period_interval": "Year",
            "created_at": START,
            "metadata": {"user_id": USER_ID},
        }
    )
)

#: The model's report actions and the gate the real code parks on for each.
OPERATION = {
    "read": "pg.select subscriptions",
    "insert": "pg.insert subscriptions",
    "update": "pg.update subscriptions",
    "owe": "pg.select",
    "finish": "pg.commit",
}
#: A read of the plan catalogue on the way to the insert; nothing here writes it, so no model step.
PLAN_LOOKUP = "pg.select subscription_plans"
#: Where the real code is for each model phase between steps.
PHASE_AT = {
    **OPERATION,
    "read_waits": f"blocked: {OPERATION['read']}",
    "insert_waits": f"blocked: {OPERATION['insert']}",
}


def _event(report: str, kind: str) -> SubscriptionEvent:
    return SubscriptionEvent(
        kind=KIND[kind], occurred_at=START + timedelta(minutes=CLOCK[report]), data=DATA
    )


async def replay(behaviour: Behaviour) -> None:
    """Drive the real reports through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()

    async with gated_postgres(scheduler) as db:
        await db.execute(
            "INSERT INTO users (id, email) VALUES ($1, $2)", USER_ID, "payer@example.com"
        )
        await db.execute(
            "INSERT INTO subscription_plans "
            "(id, name, plan_type, dodo_product_id, amount, currency, duration, created_at, updated_at) "
            "VALUES ($1, 'Pro', 'pro', $2, 3000, 'USD', 'monthly', $3, $3)",
            new_object_id(),
            DATA.product_id,
            START,
        )

        async def take(step: Step) -> None:
            if step.action == "seed":
                if step.arguments[0]:
                    await apply_subscription_event(_event("seed", "active"))
                return
            report = str(step.arguments[0])
            if step.action == "start":
                event = _event(report, str(step.arguments[1]))
                await scheduler.spawn(report, apply_subscription_event(event))
            elif step.action == "crash":
                await scheduler.crash(report)
            else:
                await scheduler.step(report, OPERATION[step.action])
                if scheduler.at(report) == PLAN_LOOKUP:
                    await scheduler.step(report, PLAN_LOOKUP)
                if step.action == "owe":
                    await scheduler.step(report, "pg.insert outbox")

        with ExitStack() as stack:
            for effect in ("_after_activation", "_after_transition"):
                stack.enter_context(patch.object(subscription_events, effect, AsyncMock()))
            try:
                await follow(behaviour, take, lambda state: _check(state, db, scheduler))
            finally:
                await scheduler.close()


async def _check(state: dict[str, object], db: PostgresWorld, scheduler: Scheduler) -> None:
    rows = await db.fetch(
        "SELECT status, last_event_at FROM subscriptions WHERE dodo_subscription_id = $1",
        SUBSCRIPTION_ID,
    )
    _expect("row", state["row"], rows[0]["status"] if rows else "absent")
    if rows:
        minutes = int((rows[0]["last_event_at"] - START).total_seconds() // 60)
        _expect("clock", state["clock"], minutes)
    phases, answers = state["phase"], state["answer"]
    assert isinstance(phases, dict) and isinstance(answers, dict)
    for report, phase in phases.items():
        if phase == "idle":
            continue
        if phase == "crashed":
            _expect(f"{report} ended", "cancelled", _answer(scheduler.outcome(report)))
        elif phase == "done":
            _expect(f"{report}'s answer", answers[report], _answer(scheduler.outcome(report)))
        else:
            _expect(f"{report} is at", PHASE_AT[str(phase)], scheduler.at(report))


def _answer(outcome: object) -> str:
    if isinstance(outcome, BaseException):
        return "cancelled" if type(outcome).__name__ == "CancelledError" else repr(outcome)
    if not isinstance(outcome, SubscriptionEventResult):
        raise ConformanceError(f"apply_subscription_event returned {outcome!r}")
    return outcome.outcome.value


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
