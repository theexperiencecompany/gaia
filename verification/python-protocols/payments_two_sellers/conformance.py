"""Replay the two-seller model on the real reducer and the real outbox drain, on a real Postgres.

Real: apply_subscription_event for a Dodo and an Apple subscription of one user, its unit of work
and outbox rows; drain_outbox with its claim, the pause and resume effects, WorkflowService and
every repository; Postgres's own row and advisory locks. One model step runs every statement up
to the next one the model names. Stubbed: the after-commit effects (the plan-cache drop and
analytics). Dropped before the drain sees them: the owed effects that move no workflow (the
welcome, the Inbox desk, paused reminders, the paid-person sync).
"""

from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step

from app.constants.workflows import WorkflowDelivery
from app.db.repositories.workflows import workflow_repository
from app.models.payment_models import Seller
from app.models.subscription_snapshot import SubscriptionSnapshot
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument, WorkflowStep
from app.services.outbox import drain
from app.services.payments import subscription_events
from app.services.payments.subscription_events import (
    SubscriptionEvent,
    SubscriptionEventKind,
    apply_subscription_event,
)

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
START = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
PERIOD_END = datetime(2027, 1, 18, 10, 0, tzinfo=UTC)

#: Where the real code is parked for each phase a drained effect can be in.
EFFECT_AT = {
    "look": "pg.select subscriptions",
    "switch_off": "pg.select workflows",
    "switch_on": "pg.select workflows",
    "settle": "pg.update outbox",
}
#: The gates each drain step may stop at.
STOPS = {
    "claim": {EFFECT_AT["look"], EFFECT_AT["switch_on"]},
    "look": {EFFECT_AT["switch_off"], EFFECT_AT["settle"]},
    "switch_off": {EFFECT_AT["settle"]},
    "switch_on": {EFFECT_AT["settle"]},
    "settle": set[str](),
}
WAITS_FOR_THE_LOCK = "blocked: pg.select"


def _event(seller: Seller, kind: SubscriptionEventKind, minute: int) -> SubscriptionEvent:
    return SubscriptionEvent(
        kind=kind,
        occurred_at=START + timedelta(minutes=minute),
        data=SubscriptionSnapshot(
            seller=seller,
            subscription_id=f"sub_{seller.value}",
            product_id="pro",
            user_id=USER_ID,
            payer_email=None,
            customer_id=None,
            quantity=1,
            currency="USD",
            recurring_pre_tax_amount=None,
            price_amount=3000,
            payment_frequency_count=1,
            payment_frequency_interval="Month",
            subscription_period_count=1,
            subscription_period_interval="Month",
            next_billing_date=PERIOD_END,
            previous_billing_date=START,
            cancel_at_next_billing_date=False,
            cancelled_at=None,
            discount_id=None,
            next_product_id=None,
            grace_until=None,
            is_test=False,
        ),
    )


class _World:
    """The real reports and drains of one behaviour, and which of them stands for which change."""

    def __init__(self, scheduler: Scheduler, db: PostgresWorld) -> None:
        self.scheduler = scheduler
        self.db = db
        self.workflow_id = ""
        self.started = 0
        self.reporter: dict[str, str] = {}  # each seller's newest report
        self.drainer = ""  # the newest drain; one user's effects run one at a time
        self.paying: dict[str, bool] = {}

    async def seed(self, both: bool) -> None:
        await self.db.execute(
            "INSERT INTO users (id, email) VALUES ($1, $2)", USER_ID, "payer@example.com"
        )
        for seller in Seller:
            await apply_subscription_event(_event(seller, SubscriptionEventKind.ACTIVATED, 0))
        if not both:
            await apply_subscription_event(_event(Seller.DODO, SubscriptionEventKind.EXPIRED, 1))
        await self.db.execute("DELETE FROM outbox")
        self.paying = {"dodo": both, "apple": True}
        workflow = await workflow_repository.create(
            WorkflowDocument(
                user_id=USER_ID,
                title="Morning digest",
                prompt="summarise my inbox",
                steps=[WorkflowStep(id="s1", title="step", category="general", description="d")],
                trigger_config=TriggerConfig(type=TriggerType.MANUAL),
                delivery=WorkflowDelivery.NOW,
            )
        )
        self.workflow_id = workflow.id

    async def report(self, seller: str) -> None:
        self.started += 1
        name = f"{seller}-{self.started}"
        lapses = self.paying[seller]
        kind = SubscriptionEventKind.EXPIRED if lapses else SubscriptionEventKind.RENEWED
        event = _event(Seller(seller), kind, self.started + 1)
        await self.scheduler.spawn(name, apply_subscription_event(event))
        self.reporter[seller] = name
        await self.run_to(name, {"pg.commit"})

    async def end_report(self, seller: str, *, crashes: bool) -> None:
        """Commit or kill the report holding the lock, and take the one waiting on it to its own commit."""
        name = self.reporter[seller]
        if crashes:
            await self.scheduler.crash(name)
        else:
            await self.scheduler.step(name, "pg.commit")
            self.paying[seller] = not self.paying[seller]
            await self.db.execute(
                "DELETE FROM outbox WHERE coalesce(payload->>'sync', '') NOT IN ('pause', 'resume')"
            )
        for other, waiting in self.reporter.items():
            if other != seller:
                await self.run_to(waiting, {"pg.commit"})

    async def drain(self, action: str) -> None:
        if action == "claim":
            self.started += 1
            self.drainer = f"drain-{self.started}"
            await self.scheduler.spawn(self.drainer, drain.drain_outbox())
        else:
            await self.scheduler.step(self.drainer, EFFECT_AT[action])
        await self.run_to(self.drainer, STOPS[action])

    async def crash_drain(self) -> None:
        await self.scheduler.crash(self.drainer)
        await self.db.execute("UPDATE outbox SET run_after = now() WHERE status = 'pending'")

    async def run_to(self, name: str, stops: set[str]) -> None:
        """Run an actor's statements until it is parked at one of stops, waits for a lock, or ends."""
        while (at := self.scheduler.at(name)) not in stops | {"finished", WAITS_FOR_THE_LOCK}:
            await self.scheduler.step(name, at)


async def replay(behaviour: Behaviour) -> None:
    """Drive the real reports and drains through behaviour, checking them after every step."""
    scheduler = Scheduler()

    async with gated_postgres(scheduler) as db:
        world = _World(scheduler, db)

        async def take(step: Step) -> None:
            argument = step.arguments[0]
            if step.action == "seed":
                await world.seed(bool(argument))
            elif step.action == "report":
                await world.report(str(argument))
            elif step.action == "commit":
                await world.end_report(_seller_of(step), crashes=False)
            elif step.action != "crash":
                await world.drain(step.action)
            elif _by_change(step.state, "phase")[argument] == "lost":
                await world.end_report(_seller_of(step), crashes=True)
            else:
                await world.crash_drain()

        with ExitStack() as stack:
            for effect in ("_after_activation", "_after_transition"):
                stack.enter_context(patch.object(subscription_events, effect, AsyncMock()))
            stack.enter_context(patch.object(drain, "OUTBOX_BATCH_SIZE", 1))
            try:
                await follow(behaviour, take, lambda state: _check(state, world))
            finally:
                await scheduler.close()


def _by_change(state: dict[str, object], name: str) -> dict[object, str]:
    values = state[name]
    assert isinstance(values, dict)
    return values


def _seller_of(step: Step) -> str:
    return _by_change(step.state, "seller")[step.arguments[0]]


async def _check(state: dict[str, object], world: _World) -> None:
    statuses = await world.db.fetch(
        "SELECT status, apple_original_transaction_id IS NULL AS is_dodo FROM subscriptions"
    )
    paying = {"dodo" if row["is_dodo"] else "apple": row["status"] == "active" for row in statuses}
    _expect("who is paid", state["paying"], paying)
    [stored] = await world.db.fetch(
        "SELECT activated FROM workflows WHERE id = $1", world.workflow_id
    )
    _expect("the workflow", state["workflow"], "on" if stored["activated"] else "off")

    phases, sellers = _by_change(state, "phase"), _by_change(state, "seller")
    effects = _by_change(state, "effect")
    owed = await world.db.fetch("SELECT payload->>'sync' AS sync, status FROM outbox ORDER BY seq")
    _expect(
        "the outbox",
        [
            (effects[change], "done" if phase == "done" else "pending")
            for change, phase in phases.items()
            if phase not in ("none", "written", "lost")
        ],
        [(row["sync"], row["status"]) for row in owed],
    )
    for change, phase in phases.items():
        if phase == "written":
            _expect(
                f"{change} is at", "pg.commit", world.scheduler.at(world.reporter[sellers[change]])
            )
        elif phase in EFFECT_AT:
            _expect(f"{change} is at", EFFECT_AT[phase], world.scheduler.at(world.drainer))
    if state["waiting"]:
        name = world.reporter[str(state["waiting"])]
        _expect(f"{name} is at", WAITS_FOR_THE_LOCK, world.scheduler.at(name))


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
