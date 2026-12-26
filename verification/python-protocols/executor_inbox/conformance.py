"""Replay the executor-inbox model's behaviours on the real inbox, busy lock and carry code.

Real: deliver_to_executor, leave_for_executor and wake_executor_for_inbox, ExecutorInbox and apply_drain,
claim_conversation and release_lock_if_owned, _start_executor_run and
_carry_pending_into_new_run, with their Redis commands (fakeredis); the writes park at a gate where
the model steps. Stood in: preparing a run (claim_conversation is real, the rest of the run's
set-up is not), the log's WorkStarted, spawning the run, the thread the model node commits to
(the replay's own list), and each run's model calls (the replay steps a run's drain, commit and
release itself, in the order the behaviour names). Not real: the agent graph.
"""

from collections.abc import Callable, Coroutine
from contextlib import ExitStack
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
from harness.interleave import ConformanceError, GatedRedis, Scheduler, follow
from harness.traces import Behaviour, Step
from langchain_core.messages import AnyMessage

from app.agents.core.background import executor_runner
from app.agents.core.background.executor_channel import ExecutorInbox, apply_drain, as_interjection
from app.agents.core.background.executor_queue import build_lock_value, claim_conversation
from app.constants.agents import REQUEST_AGENT_TAGS, AgentTag, leading_agent_tag
from app.constants.cache import EXECUTOR_BUSY_PREFIX
from app.constants.executor import INBOX_ENTRY_ID
from app.db.redis import redis_cache
from app.models.user_models import AuthenticatedUser

CONVERSATION = "conv-1"
USER = AuthenticatedUser(user_id="6812f0b3c9a14e2b7d5a91cc")
LOCK_KEY = f"{EXECUTOR_BUSY_PREFIX}{CONVERSATION}"
#: The commands the model steps; every other command (reads of the lock, expiry) runs through.
GATED = frozenset({"rpush", "lrem", "lrange", "delete"})
ACTION_GATE = {
    "drain": "redis.lrange",
    "commit": "commit",
    "read": "redis.lrange",
    "retire": "redis.lrem",
    "carry": "redis.set_nx",
}
PHASE_GATE = {
    "staged": "commit",
    "release": "redis.delete",
    "read": "redis.lrange",
    "retire": "redis.lrem",
    "carry": "redis.set_nx",
}
READ_AS = {"result": AgentTag.SUBAGENT_RESULT, "decision": AgentTag.HIL_DECISION}


class _Writes(GatedRedis):
    """A GatedRedis that parks only the commands the model has steps for."""

    def __getattr__(self, name: str) -> object:
        command = getattr(self._client, name)
        if not callable(command):
            return command

        async def run(*args: object, **kwargs: object) -> object:
            if name in GATED or (name == "set" and kwargs.get("nx")):
                await self._scheduler.gate(
                    f"redis.{name}_nx" if kwargs.get("nx") else f"redis.{name}"
                )
            if name == "rpush":
                self.pushed = json.loads(str(args[1]))["id"]
            return await command(*args, **kwargs)

        return run


class _World:
    """The conversation's thread, the runs that hold it, and the entry delivered."""

    def __init__(self, scheduler: Scheduler) -> None:
        self.scheduler = scheduler
        self.thread: list[AnyMessage] = []
        self.entry_id: str | None = None
        #: The task each run was started with.
        self.tasks: list[str] = []
        self.lock_runs: dict[str, str] = {build_lock_value("stream-r1", "task-r1"): "r1"}
        self.started = 0

    def run_value(self, name: str) -> str:
        return build_lock_value(f"stream-{name}", f"task-{name}")

    async def prepare(
        self, conversation_id: str, _user: object, task: str, _task_id: str, **_: object
    ) -> object:
        name = ("r2", "r3")[self.started]
        if not await claim_conversation(conversation_id, self.run_value(name)):
            return None
        self.started += 1
        self.tasks.append(task)
        self.lock_runs[self.run_value(name)] = name
        return MagicMock()

    def _run(self, name: str) -> object:
        return SimpleNamespace(
            conversation_id=CONVERSATION,
            user=USER,
            workflow_execution_id=None,
            task_id=f"task-{name}",
            stream_id=f"stream-{name}",
        )

    async def script(self, name: str, sections: list[str]) -> None:
        """Do a run's own work, in the order the model steps it."""
        inbox = ExecutorInbox(CONVERSATION)
        for section in sections:
            if section == "drain":
                _, injected = await apply_drain(
                    inbox, {"messages": self.thread}, log_key="executor_inbox_injected"
                )
                if injected:
                    await self.scheduler.gate("commit")
                    self.thread.extend(as_interjection(entry) for entry in injected)
            elif section == "release":
                await executor_runner.release_lock_if_owned(
                    CONVERSATION, f"stream-{name}", f"task-{name}"
                )
            else:
                await executor_runner._carry_pending_into_new_run(self._run(name), MagicMock())

    async def thread_messages(self, *_: object) -> list[AnyMessage]:
        return list(self.thread)


def _sections(behaviour: Behaviour, name: str) -> list[str]:
    """Return the real work a run does in order: its model-call steps, its release, then its carry."""
    sections: list[str] = []
    for step in behaviour.steps:
        if not step.arguments or step.arguments[0] != name:
            continue
        action = "carry" if step.action in ("read", "retire", "carry") else step.action
        if action == "drain" or (action in ("release", "carry") and sections[-1:] != [action]):
            sections.append(action)
    finished = any(s.action == "finish_run" and s.arguments[0] == name for s in behaviour.steps)
    if finished and "release" not in sections:
        sections.append("release")
    if "release" in sections and "carry" not in sections:
        sections.append("carry")
    return sections


class _Replay:
    """The model's steps, each taken on the real code."""

    def __init__(self, behaviour: Behaviour, scheduler: Scheduler, gated: _Writes) -> None:
        self.behaviour = behaviour
        self.scheduler = scheduler
        self.gated = gated
        self.world = _World(scheduler)
        self.spawned: set[str] = set()

    async def take(self, step: Step) -> None:
        if step.action == "offer":
            await self._deliver(
                executor_runner.deliver_to_executor, "DECISION", AgentTag.HIL_DECISION
            )
            await self.scheduler.step("d", "redis.set_nx")
        elif step.action == "append":
            # A decision whose offer lost is appended by the delivery already under way.
            if "d" not in self.spawned:
                await self._deliver(
                    executor_runner.leave_for_executor, "result", AgentTag.SUBAGENT_RESULT
                )
            await self.scheduler.step("d", "redis.rpush")
            self.world.entry_id = self.gated.pushed
        elif step.action == "wake":
            await self.scheduler.step("d", "redis.set_nx")
        else:
            await self._take_in_a_run(step.action, str(step.arguments[0]))

    async def _deliver(
        self, deliver: Callable[..., Coroutine[object, object, None]], task: str, tag: AgentTag
    ) -> None:
        self.spawned.add("d")
        await self.scheduler.spawn("d", deliver(CONVERSATION, USER, task, tag=tag))

    async def _take_in_a_run(self, action: str, name: str) -> None:
        if name not in self.spawned:
            self.spawned.add(name)
            sections = _sections(self.behaviour, name)
            await self.scheduler.spawn(name, self.world.script(name, sections))
        if action == "crash":
            await self.scheduler.crash(name)
        elif action == "release":
            # Owning the lock takes two deletes (the lock, its progress); not owning it, none.
            while self.scheduler.at(name) == "redis.delete":
                await self.scheduler.step(name, "redis.delete")
        elif action != "finish_run":
            await self.scheduler.step(name, ACTION_GATE[action])
            if action == "drain" and self.scheduler.at(name) == "redis.lrem":
                await self.scheduler.step(name, "redis.lrem")


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    gated = _Writes(scheduler, client)
    await client.set(LOCK_KEY, build_lock_value("stream-r1", "task-r1"))
    steps = _Replay(behaviour, scheduler, gated)
    world = steps.world

    async def check(state: dict[str, object]) -> None:
        await _check(state, world, scheduler, client)

    redis_patch = patch.object(redis_cache, "redis", gated)
    with ExitStack() as stack:
        stack.enter_context(redis_patch)
        stack.enter_context(patch.object(executor_runner, "_prepare_executor_run", world.prepare))
        stack.enter_context(
            patch.object(executor_runner, "record_work_carried", AsyncMock(return_value=True))
        )
        stack.enter_context(patch.object(executor_runner, "_spawn_detached_run", MagicMock()))
        stack.enter_context(patch.object(executor_runner, "thread_messages", world.thread_messages))
        try:
            await follow(behaviour, steps.take, check)
        finally:
            await scheduler.close()
            await client.aclose()


async def _check(
    state: dict[str, object],
    world: _World,
    scheduler: Scheduler,
    client: fakeredis.aioredis.FakeRedis,
) -> None:
    holder = await client.get(LOCK_KEY)
    _expect("the busy lock", state["lock"], world.lock_runs.get(holder, "") if holder else "")
    waiting = await client.llen(f"executor:inbox:{CONVERSATION}")
    inbox = "pending" if waiting else ("absent" if world.entry_id is None else "retired")
    _expect("the inbox", state["inbox"], inbox)
    held = sum(1 for m in world.thread if m.additional_kwargs.get(INBOX_ENTRY_ID) == world.entry_id)
    _expect("commits", state["committed"], held)
    _check_what_runs_read(state, world, held)
    phases = state["phase"]
    assert isinstance(phases, dict)
    for name, phase in phases.items():
        if phase == "done":
            _expect(f"{name} finished", "finished", scheduler.at(name))
        elif phase == "release":
            if scheduler.at(name) not in ("redis.delete", "redis.lrange"):
                raise ConformanceError(f"{name} should release, it is at {scheduler.at(name)}")
        elif phase in PHASE_GATE:
            _expect(f"{name}'s next step", PHASE_GATE[str(phase)], scheduler.at(name))


def _check_what_runs_read(state: dict[str, object], world: _World, held: int) -> None:
    """Check the delivered work is framed as the model says, and that no run opens on a new request."""
    opened = [leading_agent_tag(task) for task in world.tasks]
    if any(tag is None or tag in REQUEST_AGENT_TAGS for tag in opened):
        raise ConformanceError(f"a run was opened on a new request: {world.tasks}")
    offered_a_run = AgentTag.HIL_DECISION in opened
    if not (held or offered_a_run):
        return
    read = opened if offered_a_run else [leading_agent_tag(str(m.content)) for m in world.thread]
    _expect("the work is read as", READ_AS[str(state["read_as"])], read[0])


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
