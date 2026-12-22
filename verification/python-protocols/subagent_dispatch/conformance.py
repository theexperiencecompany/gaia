"""Replay the subagent-dispatch model's behaviours on the real _dispatch_background, one Redis command at a time.

Real: _dispatch_background, the dispatch claim (bg_results), RunningSubagents.claim/deregister,
stop_requested, and their Redis commands (fakeredis). Stubbed at its seam: starting the detached
run (_start_background_run), counted instead of run.
"""

from unittest.mock import MagicMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.stores import gated_redis
from harness.traces import Behaviour, Step

from app.agents.core.background.bg_results import _dispatch_key
from app.agents.core.subagents.delegation import _dispatch_background
from app.agents.prompts.delegation_prompts import STOPPED_BEFORE_START, THREAD_BUSY_REFUSAL
from app.constants.cache import RUN_STOP_PREFIX, RUNNING_SUBAGENT_THREAD_PREFIX
from app.models.agent_models import RunningSubagent

CONVERSATION = "conversation-1"
TOOL_CALL = "call-1"
SUBAGENT = "subagent-1"
OTHER = "subagent-other"
THREAD = "subagent-thread-1"
NAME = "Gmail"
#: The model's actor actions and the gate the real code parks on for each.
OPERATION = {
    "dispatch": "redis.set_nx",
    "thread": "redis.set_nx",
    "release": "redis.delete",
    "record": "redis.hset",
    "expire": "redis.expire",
    "stop_check": "redis.exists",
    "dereg_map": "redis.hdel",
    "dereg_key": "redis.delete",
}


def _delegation(attempt: str) -> MagicMock:
    delegation = MagicMock()
    delegation.conversation_id = CONVERSATION
    delegation.tool_call_id = TOOL_CALL
    delegation.subagent_id = SUBAGENT
    delegation.display.name = NAME
    delegation.ctx.stream_id = f"stream-{attempt}"
    delegation.ctx.agent_name = "gmail_agent"
    delegation.running_record = lambda *, stream_id, dispatched_by: RunningSubagent(
        subagent_id=SUBAGENT,
        subagent_thread_id=THREAD,
        integration_id="gmail",
        agent_name="gmail_agent",
        task_summary="triage",
        started_at="2026-12-18T00:00:00+00:00",
        stream_id=stream_id,
        dispatched_by=dispatched_by,
    )
    return delegation


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    started: list[object] = []
    thread_key = f"{RUNNING_SUBAGENT_THREAD_PREFIX}{THREAD}"
    async with gated_redis(scheduler) as redis:

        async def take(step: Step) -> None:
            if step.action in ("frees", "run_ends"):
                await redis.delete(thread_key)
                return
            attempt = str(step.arguments[0])
            if step.action == "start":
                busy, stopped = bool(step.arguments[1]), bool(step.arguments[2])
                if busy:
                    await redis.set(thread_key, OTHER)
                if stopped:
                    await redis.set(f"{RUN_STOP_PREFIX}stream-{attempt}", "1")
                await scheduler.spawn(attempt, _dispatch_background(_delegation(attempt)))
            else:
                await scheduler.step(attempt, OPERATION[step.action])

        async def check(state: dict[str, object]) -> None:
            dispatch = await redis.exists(_dispatch_key(CONVERSATION, TOOL_CALL))
            _expect("dispatch_claim", state["dispatch_claim"], bool(dispatch))
            holder = await redis.get(thread_key)
            model_holder = {"": None, "other": OTHER}.get(str(state["thread_holder"]), SUBAGENT)
            _expect("thread_holder", model_holder, holder)
            _expect("started", state["started"], len(started))
            phases, answers = state["phase"], state["answer"]
            assert isinstance(phases, dict) and isinstance(answers, dict)
            for attempt, phase in phases.items():
                if phase == "done":
                    _expect(
                        f"{attempt}'s answer", answers[attempt], _answer(scheduler.outcome(attempt))
                    )
                elif phase != "idle":
                    _expect(f"{attempt}'s next step", OPERATION[str(phase)], scheduler.at(attempt))

        with patch(
            "app.agents.core.subagents.delegation._start_background_run",
            lambda *args: started.append(args),
        ):
            try:
                await follow(behaviour, take, check)
            finally:
                await scheduler.close()


def _answer(outcome: object) -> str:
    if outcome == THREAD_BUSY_REFUSAL.format(name=NAME):
        return "busy"
    if outcome == STOPPED_BEFORE_START.format(name=NAME):
        return "stopped"
    if isinstance(outcome, str):
        return "ack"
    raise ConformanceError(f"the dispatch ended with {outcome!r}")


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
