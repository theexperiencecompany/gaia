"""Run real async code one store operation at a time, in the order a model behaviour names.

Each actor is a task running the real code. Every operation it sends to a shared store (a Redis
command, a Postgres statement, a stubbed external call) first parks at a gate; step(actor) lets
exactly the parked operation run, then waits until every actor is quiet again: parked at its next
gate, finished, or blocked inside Postgres on a lock another actor holds. Only one actor is let
go at a time, so the operations interleave exactly as the model's actions do; an actor a step
unblocks (a commit releasing a row lock) runs on to its next gate within that same step.

Faults. step(actor, operation, fault=BEFORE) fails the operation before it runs (the connection
is lost) and fault=AFTER after it ran (the reply is lost: a timeout on a write that landed); each
store's gate turns that into the error its real client raises. At most MAX_FAULTS per behaviour,
as tla-py's --max-faults default, so a model carries a fault budget of the same size. crash(actor)
is a process dying where the actor is parked: it does no further I/O, and its open Postgres
connection drops, so the server rolls its transaction back.
"""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

from fakeredis.aioredis import FakeRedis
from harness.traces import Behaviour, Step
from redis.exceptions import ConnectionError as RedisConnectionError, TimeoutError as RedisTimeout

#: How long one operation may take to run and reach the next gate; a real store answers in ms.
SETTLE_SECONDS = 10.0
#: How often a settle asks whether the actors still moving are blocked inside a store.
POLL_SECONDS = 0.005
#: Faults one behaviour may inject: tla-py's --max-faults default.
MAX_FAULTS = 1

Fault = Literal["before", "after"]
BEFORE: Fault = "before"
AFTER: Fault = "after"
#: Given the actors still moving, return the ones a store reports stably blocked, by what.
BlockedProbe = Callable[[Iterable[str]], Awaitable[dict[str, str]]]
CrashHook = Callable[[str], Awaitable[None]]

_actor: ContextVar[str | None] = ContextVar("verification_actor", default=None)


def actor_name() -> str | None:
    """Name the actor whose task is running this code, or None outside every actor."""
    return _actor.get()


def current_actor() -> str:
    """Name the actor whose task is running this code; fails outside any actor."""
    name = _actor.get()
    if name is None:
        raise ConformanceError("a gated stub ran outside any actor")
    return name


class ConformanceError(AssertionError):
    """The real code did something the model's behaviour does not."""


@dataclass
class _Actor:
    task: asyncio.Task[object]
    settled: asyncio.Event = field(default_factory=asyncio.Event)
    parked_on: str | None = None
    in_flight: str | None = None
    blocked_on: str | None = None
    crashing: bool = False
    release: asyncio.Future[Fault | None] | None = None


class Scheduler:
    """The gates every actor's store operations pass through."""

    def __init__(self) -> None:
        self._actors: dict[str, _Actor] = {}
        self._faults = 0
        self._probes: list[BlockedProbe] = []
        self._crash_hooks: list[CrashHook] = []
        self._harness_errors: list[str] = []

    def harness_error(self, problem: str) -> None:
        """Record that a gate could not do what a step asked; the step that caused it then fails.

        Raised in the actor it would be caught by the code under check's own except clauses.
        """
        self._harness_errors.append(problem)

    def watch(self, probe: BlockedProbe, on_crash: CrashHook) -> None:
        """Let a store that can block an actor report it, and drop an actor's connections on crash."""
        self._probes.append(probe)
        self._crash_hooks.append(on_crash)

    async def gate(self, operation: str) -> Fault | None:
        """Park the calling actor on operation until step() lets it run; free outside any actor.

        Returns the fault step() asked for, which the calling store applies. A crashed actor's
        cleanup reaching a gate is cancelled there: a dead process sends nothing more.
        """
        name = _actor.get()
        if name is None:
            return None
        actor = self._actors[name]
        if actor.crashing:
            raise asyncio.CancelledError
        actor.parked_on = operation
        # A holder's crash can free this actor before anyone asks again whether it is blocked.
        actor.blocked_on = None
        actor.release = asyncio.get_running_loop().create_future()
        actor.settled.set()
        return await actor.release

    async def spawn(self, name: str, work: Coroutine[Any, Any, object]) -> None:
        """Start an actor and run it to its first gate (or its end)."""
        if name in self._actors:
            raise ConformanceError(f"actor {name} started twice")
        token = _actor.set(name)
        try:
            task: asyncio.Task[object] = asyncio.get_running_loop().create_task(work)
        finally:
            _actor.reset(token)
        actor = _Actor(task)
        self._actors[name] = actor
        task.add_done_callback(lambda _: actor.settled.set())
        await self._settle()

    async def step(self, name: str, operation: str, fault: Fault | None = None) -> None:
        """Run the operation actor name is parked on, which must be operation, then settle again.

        fault fails it before it runs or after it ran; at most MAX_FAULTS per behaviour.
        """
        actor = self._actor(name)
        if actor.parked_on != operation:
            ended = f" with {self.outcome(name)!r}" if actor.task.done() else ""
            raise ConformanceError(
                f"model steps {name} through {operation}; the code is at {self.at(name)}{ended}"
            )
        if fault is not None:
            self._faults += 1
            if self._faults > MAX_FAULTS:
                raise ConformanceError(f"the model injects more than {MAX_FAULTS} fault(s)")
        assert actor.release is not None
        release, actor.release = actor.release, None
        actor.in_flight, actor.parked_on = operation, None
        actor.settled.clear()
        release.set_result(fault)
        await self._settle()

    async def crash(self, name: str) -> None:
        """Stop an actor wherever it is, as its process dying there would, then settle the rest."""
        actor = self._actor(name)
        actor.crashing = True
        for hook in self._crash_hooks:
            await hook(name)
        actor.task.cancel()
        await asyncio.gather(actor.task, return_exceptions=True)
        actor.parked_on = actor.blocked_on = None
        await self._settle()

    def at(self, name: str) -> str:
        """Name where an actor is: the operation it is parked on or blocked in, or that it finished."""
        actor = self._actor(name)
        if actor.task.done():
            return "finished"
        if actor.blocked_on is not None:
            return f"blocked: {actor.blocked_on}"
        return actor.parked_on or "running"

    def outcome(self, name: str) -> object:
        """Return what a finished actor returned, or the exception it ended with."""
        actor = self._actor(name)
        # A dead process returns nothing: what its cleanup raised on a dropped connection is moot.
        if actor.crashing or actor.task.cancelled():
            return asyncio.CancelledError()
        return actor.task.exception() or actor.task.result()

    async def close(self) -> None:
        """Cancel every actor still parked, so a replay leaves no task behind."""
        for actor in self._actors.values():
            actor.crashing = True
            actor.task.cancel()
        await asyncio.gather(
            *(actor.task for actor in self._actors.values()), return_exceptions=True
        )

    def _actor(self, name: str) -> _Actor:
        if name not in self._actors:
            raise ConformanceError(f"model steps {name}, which the replay never started")
        return self._actors[name]

    async def _settle(self) -> None:
        """Wait until every actor is parked, finished, or stably blocked in a store; fail on a gate's error."""
        await self._quiet()
        if self._harness_errors:
            raise ConformanceError("the harness failed: " + "; ".join(self._harness_errors))

    async def _quiet(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SETTLE_SECONDS
        while True:
            moving = self._moving()
            if not moving:
                return
            # Wait first: most steps park their actor within a poll, needing no probe at all.
            waits = [asyncio.ensure_future(a.settled.wait()) for a in moving.values()]
            await asyncio.wait(
                waits,
                timeout=POLL_SECONDS if self._probes else None,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for wait in waits:
                wait.cancel()
            moving = self._moving()
            if not moving:
                return
            blocked: dict[str, str] = {}
            for probe in self._probes:
                blocked |= await probe(moving)
            if moving.keys() <= blocked.keys():
                for name, actor in moving.items():
                    actor.blocked_on = actor.in_flight or blocked[name]
                return
            if loop.time() > deadline:
                raise ConformanceError(
                    f"{', '.join(sorted(moving))} neither reached a gate, finished nor blocked "
                    f"within {SETTLE_SECONDS}s"
                )

    def _moving(self) -> dict[str, _Actor]:
        """Return the actors not parked or finished, forgetting where they were blocked."""
        moving = {name: a for name, a in self._actors.items() if not a.settled.is_set()}
        for actor in moving.values():
            actor.blocked_on = None
        return moving


class GatedPipeline:
    """Queue commands and run them as the one step they are, named redis.exec <command> <command>."""

    def __init__(self, scheduler: Scheduler, client: FakeRedis) -> None:
        self._scheduler = scheduler
        self._client = client
        self._queued: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    async def __aenter__(self) -> "GatedPipeline":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self._queued.clear()

    def __getattr__(self, name: str) -> object:
        def queue(*args: object, **kwargs: object) -> "GatedPipeline":
            self._queued.append((name, args, kwargs))
            return self

        return queue

    async def execute(self) -> list[object]:
        operation = " ".join(["redis.exec", *(name for name, _, _ in self._queued)])
        fault = await self._scheduler.gate(operation)
        if fault == BEFORE:
            raise RedisConnectionError(f"injected: connection lost before {operation}")
        async with self._client.pipeline(transaction=True) as pipe:
            for name, args, kwargs in self._queued:
                getattr(pipe, name)(*args, **kwargs)
            replies = await pipe.execute()
        if fault == AFTER:
            raise RedisTimeout(f"injected: reply to {operation} lost after it ran")
        return list(replies)


class GatedRedis:
    """A Redis client whose every command parks first; SET with nx=True parks as set_nx.

    A BEFORE fault raises redis-py's ConnectionError without sending the command; an AFTER fault
    runs it, then raises redis-py's TimeoutError.
    """

    def __init__(self, scheduler: Scheduler, client: FakeRedis) -> None:
        self._scheduler = scheduler
        self._client = client

    def pipeline(self, transaction: bool = True) -> "GatedPipeline":
        """Open a MULTI/EXEC batch; it parks once, at EXEC."""
        if not transaction:
            raise NotImplementedError(
                "only MULTI/EXEC pipelines are gated: a plain one is not atomic"
            )
        return GatedPipeline(self._scheduler, self._client)

    def __getattr__(self, name: str) -> object:
        command = getattr(self._client, name)
        if not callable(command):
            return command

        async def run(*args: object, **kwargs: object) -> object:
            operation = f"redis.{name}_nx" if kwargs.get("nx") else f"redis.{name}"
            fault = await self._scheduler.gate(operation)
            if fault == BEFORE:
                raise RedisConnectionError(f"injected: connection lost before {operation}")
            result = await command(*args, **kwargs)
            if fault == AFTER:
                raise RedisTimeout(f"injected: reply to {operation} lost after it ran")
            return result

        return run


async def follow(
    behaviour: Behaviour,
    take: Callable[[Step], Awaitable[None]],
    check: Callable[[dict[str, object]], Awaitable[None]],
) -> None:
    """Take each step on the real code and check its state against the model's after it."""
    for index, step in enumerate(behaviour.steps, 1):
        try:
            await take(step)
            await check(step.state)
        except AssertionError as diverged:
            raise ConformanceError(
                f"after step {index}, {step.action}{step.arguments!r}: {diverged}"
            ) from diverged
