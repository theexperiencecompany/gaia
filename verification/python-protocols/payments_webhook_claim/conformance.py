"""Replay the webhook-claim model on the real process_webhook, one Postgres statement at a time.

Real: PaymentWebhookService.process_webhook, its unit of work, the processed_webhooks repository,
asyncpg and a migrated Postgres (harness/postgres.py): the claim's wait on another delivery's
uncommitted row is Postgres's own. Stubbed: the after-commit effects (analytics capture, counted
as the payment's effect; the workspace account sync), which touch no database.
"""

from contextlib import ExitStack
from unittest.mock import MagicMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step

from app.constants.payments import CLAIMED_STATUS
from app.models.webhook_models import (
    DodoWebhookPayload,
    DodoWebhookProcessingResult,
    WebhookProcessingStatus,
)
from app.services.payments.payment_webhook_service import payment_webhook_service

MODULE = "app.services.payments.payment_webhook_service"
ANALYTICS_MODULE = "app.services.payments.payment_analytics"
WEBHOOK_ID = "wh_race"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
PAYLOAD: DodoWebhookPayload = {
    "business_id": "biz_1",
    "type": "payment.succeeded",
    "timestamp": "2026-12-05T10:30:00Z",
    "data": {
        "payment_id": "pay_1",
        "business_id": "biz_1",
        "brand_id": "brand_1",
        "customer": {"customer_id": "cus_1", "email": "payer@example.com", "name": "P"},
        "billing": {"country": "IN"},
        "currency": "INR",
        "total_amount": 299900,
        "settlement_amount": 3500,
        "settlement_currency": "USD",
        "created_at": "2026-12-05T00:00:00Z",
        "metadata": {"user_id": USER_ID},
    },
}

#: The model's delivery actions and the gate the real code parks on for each.
OPERATION = {
    "claim": "pg.insert processed_webhooks",
    "record": "pg.update processed_webhooks",
    "commit": "pg.commit",
    "rollback": "pg.rollback",
}
#: Where the real code is for each model phase between steps.
PHASE_AT = {
    **OPERATION,
    "waiting": f"blocked: {OPERATION['claim']}",
}
ANSWER = {
    WebhookProcessingStatus.PROCESSED: "processed",
    WebhookProcessingStatus.IGNORED: "ignored",
    WebhookProcessingStatus.FAILED: "failed",
}


async def replay(behaviour: Behaviour) -> None:
    """Drive the real deliveries through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()
    captured = MagicMock()

    async def take(step: Step) -> None:
        delivery = str(step.arguments[0])
        if step.action == "start":
            await scheduler.spawn(
                delivery, payment_webhook_service.process_webhook(PAYLOAD, WEBHOOK_ID)
            )
        elif step.action == "crash":
            await scheduler.crash(delivery)
        else:
            fault = step.arguments[1] if len(step.arguments) > 1 else "none"
            await scheduler.step(
                delivery, OPERATION[step.action], None if fault == "none" else fault
            )

    async with gated_postgres(scheduler) as db:
        with ExitStack() as stack:
            stack.enter_context(patch(f"{ANALYTICS_MODULE}.capture", captured))
            stack.enter_context(patch(f"{MODULE}.schedule_account_sync"))
            try:
                await follow(behaviour, take, lambda state: _check(state, db, scheduler, captured))
            finally:
                await scheduler.close()


async def _check(
    state: dict[str, object], db: PostgresWorld, scheduler: Scheduler, captured: MagicMock
) -> None:
    rows = await db.fetch("SELECT status FROM processed_webhooks WHERE webhook_id = $1", WEBHOOK_ID)
    row = "absent" if not rows else "claimed" if rows[0]["status"] == CLAIMED_STATUS else "recorded"
    _expect("row", state["row"], row)
    _expect("effects", state["effects"], captured.call_count)
    phases, answers = state["phase"], state["answer"]
    assert isinstance(phases, dict) and isinstance(answers, dict)
    for delivery, phase in phases.items():
        if phase == "idle":
            continue
        if phase == "crashed":
            _expect(f"{delivery} ended", "cancelled", _answer(scheduler.outcome(delivery)))
        elif phase == "done":
            _expect(f"{delivery}'s answer", answers[delivery], _answer(scheduler.outcome(delivery)))
        else:
            _expect(f"{delivery} is at", PHASE_AT[str(phase)], scheduler.at(delivery))


def _answer(outcome: object) -> str:
    if isinstance(outcome, BaseException):
        return "cancelled" if type(outcome).__name__ == "CancelledError" else repr(outcome)
    if not isinstance(outcome, DodoWebhookProcessingResult):
        raise ConformanceError(f"process_webhook returned {outcome!r}")
    return ANSWER.get(outcome.status, str(outcome.status))


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
