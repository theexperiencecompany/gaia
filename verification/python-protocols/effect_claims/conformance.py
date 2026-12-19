"""Replay the effect-claim model's behaviours on the real dispatch_tool, one Redis command at a time.

Real: dispatch_tool, EffectClaim and its Redis commands (fakeredis). Stubbed at their seams:
resolve_tool, choose_account and the tool's ainvoke, each parking at a gate so the model's
account and invoke steps land where the real awaits are.
"""

from collections.abc import Awaitable
from contextlib import ExitStack
import json
from unittest.mock import MagicMock, patch

from harness.interleave import ConformanceError, Scheduler, current_actor, follow
from harness.stores import gated_redis
from harness.traces import Behaviour, Step
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphInterrupt
from pydantic import BaseModel

from app.agents.tools.execute.dispatch import ToolExecutionResult, ToolSpace, dispatch_tool
from app.agents.tools.execute.effect_claims import EFFECT_CLAIM_KEY_PREFIX
from app.agents.tools.execute.resolver import ResolvedTool
from app.models.execute_models import (
    AccountChoice,
    AllowedEffect,
    DispatchError,
    DispatchErrorKind,
    Exposure,
)

MODULE = "app.agents.tools.execute.dispatch"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
THREAD = "thread-1"
CALL = "call-1"
CLAIM_KEY = f"{EFFECT_CLAIM_KEY_PREFIX}{THREAD}:{CALL}"
CONFIG: RunnableConfig = {
    "configurable": {"user_id": USER_ID, "thread_id": THREAD, "execute_call_id": CALL}
}
REFUSAL = DispatchError(
    kind=DispatchErrorKind.ACCOUNT_EXPIRED, detail="account expired", hint="reconnect"
)

#: The model's actor actions and the gate the real code parks on for each.
OPERATION = {
    "set_nx": "redis.set_nx",
    "get": "redis.get",
    "account": "account",
    "invoke": "tool.invoke",
    "release": "redis.delete",
    "keep": "redis.set",
}


class _SendArgs(BaseModel):
    recipient: str


class _World:
    """The runs' shared tool: what each run's call does, and how often it really acted."""

    def __init__(self, scheduler: Scheduler) -> None:
        self.scheduler = scheduler
        self.scenario: dict[str, str] = {}
        self.effects = 0
        self.acted: set[str] = set()
        self.tool = MagicMock()
        self.tool.name = "GMAIL_SEND_EMAIL"
        self.tool.tool_call_schema = _SendArgs
        self.tool.ainvoke = self._ainvoke

    async def _ainvoke(self, *_: object, **__: object) -> object:
        await self.scheduler.gate("tool.invoke")
        scenario = self.scenario[current_actor()]
        if scenario == "acts":
            self.effects += 1
            self.acted.add(current_actor())
            return {"status": "sent"}
        if scenario == "pauses":
            raise GraphInterrupt(())
        if scenario == "times_out_after_acting":
            self.effects += 1
            raise TimeoutError
        raise RuntimeError("provider failed before acting")

    async def choose_account(self, *_: object) -> AccountChoice | DispatchError | None:
        await self.scheduler.gate("account")
        return REFUSAL if self.scenario[current_actor()] == "account_refused" else None


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    world = _World(scheduler)

    async def take(step: Step) -> None:
        run = str(step.arguments[0])
        if step.action == "start":
            world.scenario[run] = str(step.arguments[1])
            await scheduler.spawn(run, _dispatch())
        elif step.action == "crash":
            await scheduler.crash(run)
        else:
            await scheduler.step(run, OPERATION[step.action])

    async with gated_redis(scheduler) as redis:
        with ExitStack() as stack:
            resolved = ResolvedTool(world.tool.name, world.tool, is_integration=False)
            stack.enter_context(patch(f"{MODULE}.resolve_tool", return_value=resolved))
            stack.enter_context(patch(f"{MODULE}.choose_account", world.choose_account))
            stack.enter_context(patch(f"{MODULE}.capture"))
            try:
                await follow(
                    behaviour,
                    take,
                    lambda state: _check(state, world, scheduler, redis.get(CLAIM_KEY)),
                )
            finally:
                await scheduler.close()


async def _dispatch() -> ToolExecutionResult:
    return await dispatch_tool(
        user_id=USER_ID,
        tool_name="GMAIL_SEND_EMAIL",
        data={"recipient": "a@b.c"},
        config=CONFIG,
        space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
    )


async def _check(
    state: dict[str, object], world: _World, scheduler: Scheduler, read: Awaitable[str | None]
) -> None:
    stored = await read
    claim = "absent" if stored is None else "in_flight" if _in_flight(stored) else "kept"
    _expect("claim", state["claim"], claim)
    _expect("effects", state["effects"], world.effects)
    phases = state["phase"]
    answers = state["answer"]
    assert isinstance(phases, dict) and isinstance(answers, dict)
    for run, phase in phases.items():
        if phase == "idle":
            continue
        if phase == "crashed":
            _expect(f"{run} ended", "cancelled", _answer(scheduler.outcome(run), world, run))
        elif phase == "done":
            _expect(f"{run}'s next step", "finished", scheduler.at(run))
            _expect(f"{run}'s answer", answers[run], _answer(scheduler.outcome(run), world, run))
        else:
            _expect(f"{run}'s next step", OPERATION[str(phase)], scheduler.at(run))


def _in_flight(stored: str) -> bool:
    """Tell a claim held by a running call from one holding its result: only the former is just a digest."""
    return stored == "" or json.loads(stored).keys() == {"call_digest"}


def _answer(outcome: object, world: _World, run: str) -> str:
    if isinstance(outcome, GraphInterrupt):
        return "paused"
    if isinstance(outcome, RuntimeError):
        return "raised"
    if isinstance(outcome, BaseException):
        return "cancelled"
    if not isinstance(outcome, ToolExecutionResult):
        raise ConformanceError(f"{run} returned {outcome!r}")
    if outcome.error is None:
        return "ran" if run in world.acted else "replayed"
    kinds = {
        DispatchErrorKind.INTERRUPTED: "interrupted",
        DispatchErrorKind.TIMEOUT: "timed_out",
        REFUSAL.kind: "account_refused",
    }
    return kinds[outcome.error.kind]


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
