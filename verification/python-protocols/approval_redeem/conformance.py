"""Replay the approval-redeem model's behaviours on the real redeem_approved and reconciler.

Real: redeem_approved with its refusal checks, _dispatch_and_finish, _finish_and_settle and
reconcile_conversation_ledger (services/hil/ledger_decide.py). Stood in, each parking at a gate
where the model steps: the ledger repository's claim_executing and finish_action (an in-memory
row with the same conditional updates as the SQL), the log's decision read, the log's restating
of the card, and the tool call. The decision and the Stop are placed in the log by the replay
itself (the approval_handoff area proves how a decision lands). Not real: Postgres, the tool.
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, current_actor, follow
from harness.traces import Behaviour, Step

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.models.conversation_log_models import ApprovalDecided
from app.models.hil_models import ApprovalLedgerDocument
from app.services.hil import ledger_decide
from shared.py.approvals import ActionResult, ApprovalOutcome

APPROVAL_ID = "ap_1"
CONVERSATION = "conv-1"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
OWNER = "executor_conv-1"
OUTCOME = {"approve": ApprovalOutcome.APPROVED, "cancel": ApprovalOutcome.CANCELLED}
CHOICE = {outcome: choice for choice, outcome in OUTCOME.items()}
RESULT = {ActionResult.EXECUTING: "executing", ActionResult.EXECUTED: "executed"}
OPERATION = {
    "check": "log.read",
    "claim": "ledger.claim_executing",
    "dispatch": "tool.dispatch",
    "finish": "ledger.finish_action",
    "settle": "log.restate",
    "reconciler_finish": "ledger.finish_action",
    "reconciler_settle": "log.restate",
}


class _World:
    """The ledger row, the log's decision and Stop, and how often the tool acted."""

    def __init__(self, scheduler: Scheduler) -> None:
        self.scheduler = scheduler
        self.row = ApprovalLedgerDocument(
            approval_id=APPROVAL_ID,
            conversation_id=CONVERSATION,
            user_id=USER_ID,
            fingerprint="f",
            tool_name="GMAIL_SEND_EMAIL",
            owner_agent=OWNER,
        )
        self.logged: ApprovalDecided | None = None
        self.stopped = False
        self.dispatches = 0
        self.finishes = 0
        self.tool: dict[str, str] = {}

    async def get_by_approval_id(self, *_: object) -> ApprovalLedgerDocument:
        return self.row.model_copy()

    async def logged_decision(self, *_: object) -> ApprovalDecided | None:
        await self.scheduler.gate("log.read")
        return self.logged

    async def stopped_since_decided(self, *_: object) -> bool:
        return self.stopped

    async def claim_executing(self, *_: object) -> bool:
        await self.scheduler.gate("ledger.claim_executing")
        if self.row.outcome is not ApprovalOutcome.APPROVED or self.row.action is not None:
            return False
        self.row.action = ActionResult.EXECUTING
        return True

    async def dispatch(self, **_: object) -> ToolExecutionResult:
        await self.scheduler.gate("tool.dispatch")
        self.dispatches += 1
        if self.tool[current_actor()] == "raises":
            raise RuntimeError("provider failed")
        return ToolExecutionResult(ok=True, resolved_name="GMAIL_SEND_EMAIL", output="sent")

    async def finish_action(self, _: str, result: ActionResult, *_mail: object) -> bool:
        await self.scheduler.gate("ledger.finish_action")
        if self.row.action is not ActionResult.EXECUTING:
            return False
        self.row.action = result
        self.finishes += 1
        return True

    async def restate(self, *_: object) -> None:
        await self.scheduler.gate("log.restate")

    async def list_stalled_executing(self, *_: object) -> list[ApprovalLedgerDocument]:
        executing = self.row.action is ActionResult.EXECUTING
        return [self.row.model_copy()] if executing else []


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    world = _World(scheduler)

    async def take(step: Step) -> None:
        if step.action == "decide":
            if world.logged is None:
                outcome = OUTCOME["approve" if step.arguments[0] == "d1" else "cancel"]
                world.logged = ApprovalDecided(
                    id=f"approval:{APPROVAL_ID}:decided",
                    approval_id=APPROVAL_ID,
                    outcome=outcome,
                )
                world.row.outcome = outcome
        elif step.action == "stop":
            world.stopped = True
        elif step.action == "redeem":
            who = str(step.arguments[0])
            world.tool[who] = str(step.arguments[1])
            await scheduler.spawn(who, _redeem())
        elif step.action == "reconcile":
            await scheduler.spawn("z", ledger_decide.reconcile_conversation_ledger(CONVERSATION))
        elif step.action == "crash":
            await scheduler.crash(str(step.arguments[0]))
        else:
            who = "z" if step.action.startswith("reconciler") else str(step.arguments[0])
            await scheduler.step(who, OPERATION[step.action])

    async def check(state: dict[str, object]) -> None:
        _expect("the logged decision", state["log_decision"], _choice(world.logged))
        _expect("the row's outcome", state["row_outcome"], _outcome(world.row.outcome))
        _expect("the action", state["action"], RESULT.get(world.row.action, _action(world)))
        _expect("dispatches", state["dispatches"], world.dispatches)
        _expect("finishes", state["finishes"], world.finishes)
        phases = state["phase"]
        assert isinstance(phases, dict)
        for who, phase in phases.items():
            if phase == "idle":
                continue
            if phase == "done":
                _expect(f"{who} finished", "finished", scheduler.at(who))
            elif phase == "crashed":
                _expect(f"{who} ended", "finished", scheduler.at(who))
            else:
                if scheduler.at(who) == "finished":
                    raise ConformanceError(f"{who} ended early with {scheduler.outcome(who)!r}")
                gate = (
                    OPERATION["reconciler_" + str(phase)] if who == "z" else OPERATION[str(phase)]
                )
                _expect(f"{who}'s next step", gate, scheduler.at(who))

    repository = ledger_decide.approval_ledger_repository
    with ExitStack() as stack:
        for name, stub in {
            "get_by_approval_id": world.get_by_approval_id,
            "claim_executing": world.claim_executing,
            "finish_action": world.finish_action,
            "list_stalled_executing": world.list_stalled_executing,
        }.items():
            stack.enter_context(patch.object(repository, name, stub))
        for name, stub in {
            "logged_decision": world.logged_decision,
            "stopped_since_decided": world.stopped_since_decided,
            "dispatch_tool": world.dispatch,
            "record_approved_action_ended": world.restate,
            "stamped": AsyncMock(side_effect=lambda _tool, args, *_: args),
            "dispatch_config_for": AsyncMock(return_value={}),
            "_wake_agent": AsyncMock(),
        }.items():
            stack.enter_context(patch.object(ledger_decide, name, stub))
        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


async def _redeem() -> object:
    return await ledger_decide.redeem_approved(
        APPROVAL_ID, user_id=USER_ID, conversation_id=CONVERSATION, caller=OWNER, run_config={}
    )


def _choice(decided: ApprovalDecided | None) -> str:
    return "" if decided is None else CHOICE[decided.outcome]


def _outcome(outcome: ApprovalOutcome | None) -> str:
    return "" if outcome is None else CHOICE[outcome]


def _action(world: _World) -> str:
    action = world.row.action
    return "" if action is None else ("unknown" if action is ActionResult.UNKNOWN else str(action))


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
