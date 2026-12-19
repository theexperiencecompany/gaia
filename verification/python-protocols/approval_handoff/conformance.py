"""Replay the approval-handoff model's behaviours on the real _decide and hand_off_stale_decision.

Real: _decide, _carry_out and hand_off_stale_decision (services/hil/ledger_decide.py). Stood in,
each parking at a gate where the model steps: the ledger repository's claim_delivery, settle and
finish_delivery (an in-memory row with the same conditional updates as the SQL), the log's
first-decision-wins write and the sweep's read of it, and the hand-off to the waiting work
(counted). Not real: Postgres and the log's own transaction; the stand-ins copy their rules.
@unit_of_work is the identity (no database), and the clock is the replay's: a lapse moves it on
past the lease.
"""

from asyncio import CancelledError
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from harness.interleave import ConformanceError, Scheduler, current_actor, follow
from harness.traces import Behaviour, Step

from app.constants.hil import DECISION_HANDOFF_LEASE
from app.models.conversation_log_models import ApprovalDecided
from app.models.hil_models import ApprovalLedgerDocument
from app.services.conversation.work_log import DecisionTaken
from app.services.hil import ledger_decide
from app.services.hil.errors import LedgerDriftError
from shared.py.approvals import ApprovalDecider, ApprovalOutcome, ApprovalStatus

APPROVAL_ID = "ap_1"
CONVERSATION = "conv-1"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
OUTCOME = {"approve": ApprovalOutcome.APPROVED, "deny": ApprovalOutcome.DENIED}
CHOICE = {outcome: choice for choice, outcome in OUTCOME.items()}
#: The model's actions and the gate the real code parks on for each.
OPERATION = {
    "claim": "ledger.claim_delivery",
    "record": "log.record",
    "read": "log.read",
    "settle": "ledger.settle",
    "handoff": "handoff",
    "finish": "ledger.finish_delivery",
}
#: A phase whose gate the real code skips when the row already holds the logged outcome.
SETTLE_OR_HANDOFF = ("ledger.settle", "handoff")


class _Clock:
    """The replay's time: each reading is later than the last, and a lapse jumps past the lease."""

    def __init__(self) -> None:
        self.at = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

    def now(self, *_: object) -> datetime:
        self.at += timedelta(microseconds=1)
        return self.at

    def lapse(self) -> None:
        self.at += DECISION_HANDOFF_LEASE + timedelta(minutes=1)


class _Datetime:
    """Stands for the datetime the module reads the time with."""

    def __init__(self, clock: _Clock) -> None:
        self.now = clock.now


class _World:
    """The ledger row, the log's decision and the hand-offs the actors share."""

    def __init__(self, scheduler: Scheduler, clock: _Clock) -> None:
        self.scheduler = scheduler
        self.clock = clock
        self.row = ApprovalLedgerDocument(
            approval_id=APPROVAL_ID,
            conversation_id=CONVERSATION,
            user_id=USER_ID,
            fingerprint="f",
            tool_name="GMAIL_SEND_EMAIL",
        )
        self.logged: ApprovalDecided | None = None
        self.handoffs = 0
        self.holder_of: dict[datetime, str] = {}
        self.finish_unparked: set[str] = set()
        self.wants: dict[str, ApprovalOutcome] = {}

    async def claim_delivery(
        self, _approval_id: str, now: datetime, lease: timedelta
    ) -> ApprovalLedgerDocument | None:
        await self.scheduler.gate("ledger.claim_delivery")
        since = self.row.delivering_since
        free = (self.row.outcome is None and since is None) or (
            since is not None and since < now - lease
        )
        if not free:
            return None
        self.row.delivering_since = now
        self.holder_of[now] = current_actor()
        return self.row.model_copy()

    async def settle(self, _approval_id: str, outcome: ApprovalOutcome, **_: object) -> bool:
        await self.scheduler.gate("ledger.settle")
        if self.row.outcome is not None:
            return False
        self.row.outcome = outcome
        return True

    async def finish_delivery(self, _approval_id: str, since: datetime) -> None:
        if current_actor() in self.finish_unparked:
            self.finish_unparked.discard(current_actor())
        else:
            await self.scheduler.gate("ledger.finish_delivery")
        if self.row.delivering_since == since:
            self.row.delivering_since = None

    async def record(
        self,
        _conversation_id: str,
        _user_id: str,
        _approval_id: str,
        outcome: ApprovalOutcome,
        decider: ApprovalDecider | None,
        **_: object,
    ) -> DecisionTaken:
        await self.scheduler.gate("log.record")
        taken = self.logged is None
        if self.logged is None:
            self.logged = ApprovalDecided(
                id=f"approval:{APPROVAL_ID}:decided",
                approval_id=APPROVAL_ID,
                outcome=outcome,
                decider=decider,
            )
        return DecisionTaken(stands=self.logged, taken=taken)

    async def logged_decision(self, *_: object) -> ApprovalDecided | None:
        await self.scheduler.gate("log.read")
        if self.logged is None:
            self.finish_unparked.add(current_actor())
        return self.logged

    async def handoff(self, *_: object) -> None:
        await self.scheduler.gate("handoff")
        self.handoffs += 1


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    clock = _Clock()
    world = _World(scheduler, clock)

    async def take(step: Step) -> None:
        if step.action == "lapse":
            clock.lapse()
        elif step.action == "tap":
            who = str(step.arguments[0])
            world.wants[who] = OUTCOME["approve" if who == "t1" else "deny"]
            await scheduler.spawn(who, _tap(world, who))
        elif step.action == "sweep":
            who = str(step.arguments[0])
            await scheduler.spawn(who, _sweep(world, clock.now()))
        elif step.action == "crash":
            await scheduler.crash(str(step.arguments[0]))
        else:
            who = str(step.arguments[0])
            if step.action == "settle" and scheduler.at(who) == "handoff":
                return
            await scheduler.step(who, OPERATION[step.action])
            lost = step.action == "claim" and step.state["phase"][who] == "done"
            if lost and who in ("t1", "t2"):
                await scheduler.step(who, "log.record")

    async def check(state: dict[str, object]) -> None:
        await _check(state, world, scheduler)

    with ExitStack() as stack:
        _patch_the_seams(stack, world, clock)
        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


def _patch_the_seams(stack: ExitStack, world: _World, clock: _Clock) -> None:
    stack.enter_context(patch.object(ledger_decide, "unit_of_work", lambda function: function))
    stack.enter_context(patch.object(ledger_decide, "datetime", _Datetime(clock)))
    for name, stub in {
        "claim_delivery": world.claim_delivery,
        "settle": world.settle,
        "finish_delivery": world.finish_delivery,
    }.items():
        stack.enter_context(patch.object(ledger_decide.approval_ledger_repository, name, stub))
    for name, stub in {
        "record_approval_decided": world.record,
        "logged_decision": world.logged_decision,
        "_hand_off": world.handoff,
    }.items():
        stack.enter_context(patch.object(ledger_decide, name, stub))

    async def pending(*_: object) -> ApprovalStatus:
        return ApprovalStatus.WAITING

    async def not_stopped(*_: object) -> bool:
        return False

    stack.enter_context(patch.object(ledger_decide, "logged_status", pending))
    stack.enter_context(patch.object(ledger_decide, "stopped_since_decided", not_stopped))


async def _check(state: dict[str, object], world: _World, scheduler: Scheduler) -> None:
    _expect("the logged decision", state["log_decision"], _choice(world.logged))
    _expect("the row's outcome", state["row_outcome"], _choice_of(world.row.outcome))
    _expect("lease holder", state["lease"], _holder(world))
    _expect("lapsed", state["lapsed"], _lapsed(world))
    _expect("handoffs", state["handoffs"], world.handoffs)
    phases = state["phase"]
    assert isinstance(phases, dict)
    for who, phase in phases.items():
        if phase == "idle":
            continue
        outcome = scheduler.outcome(who) if scheduler.at(who) == "finished" else None
        if phase == "done":
            _expect(f"{who} finished", "finished", scheduler.at(who))
            if isinstance(outcome, BaseException):
                raise ConformanceError(f"{who} was meant to finish cleanly, raised {outcome!r}")
        elif phase == "crashed":
            _expect(f"{who} ended", True, _ended_by_error(outcome))
        elif phase == "settle":
            if scheduler.at(who) not in SETTLE_OR_HANDOFF:
                raise ConformanceError(
                    f"{who} should settle or hand off, it is at {scheduler.at(who)}"
                )
        else:
            if scheduler.at(who) == "finished":
                raise ConformanceError(f"{who} ended early with {outcome!r}")
            _expect(f"{who}'s next step", OPERATION[str(phase)], scheduler.at(who))


async def _tap(world: _World, who: str) -> DecisionTaken:
    return await ledger_decide._decide(
        world.row.model_copy(), world.wants[who], ApprovalDecider.USER
    )


async def _sweep(world: _World, now: datetime) -> bool:
    return await ledger_decide.hand_off_stale_decision(world.row.model_copy(), now)


def _choice(decided: ApprovalDecided | None) -> str:
    return "" if decided is None else CHOICE[decided.outcome]


def _choice_of(outcome: ApprovalOutcome | None) -> str:
    return "" if outcome is None else CHOICE[outcome]


def _holder(world: _World) -> str:
    since = world.row.delivering_since
    return "" if since is None else world.holder_of[since]


def _lapsed(world: _World) -> bool:
    since = world.row.delivering_since
    return since is not None and since < world.clock.at - DECISION_HANDOFF_LEASE


def _ended_by_error(outcome: object) -> bool:
    return isinstance(outcome, (LedgerDriftError, CancelledError))


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
