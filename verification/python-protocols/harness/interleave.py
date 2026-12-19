"""Run real async code one store operation at a time, in the order a model behaviour names.

Each actor is a task running the real code. Every operation it sends to a shared store (a Redis
command, a repository statement, a stubbed external call) first parks at a gate; step(actor) lets
exactly the parked operation run, then waits until the actor parks again or finishes. Only one
actor moves at a time, so the operations interleave exactly as the model's actions do.
"""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from harness.traces import Behaviour, Step

#: How long one operation may take to run and reach the next gate; a real store answers in ms.
SETTLE_SECONDS = 10.0

_actor: ContextVar[str | None] = ContextVar("verification_actor", default=None)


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
    release: asyncio.Future[None] | None = None


class Scheduler:
    """The gates every actor's store operations pass through."""

    def __init__(self) -> None:
        self._actors: dict[str, _Actor] = {}

    async def gate(self, operation: str) -> None:
        """Park the calling actor on operation until step() lets it run; free outside any actor."""
        name = _actor.get()
        if name is None:
            return
        actor = self._actors[name]
        actor.parked_on = operation
        actor.release = asyncio.get_running_loop().create_future()
        actor.settled.set()
        await actor.release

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
        await self._settle(name)

    async def step(self, name: str, operation: str) -> None:
        """Run the operation actor name is parked on, which must be operation, then settle again."""
        actor = self._actor(name)
        if actor.parked_on != operation:
            raise ConformanceError(
                f"model steps {name} through {operation}; the code is at {self.at(name)}"
            )
        assert actor.release is not None
        release, actor.release, actor.parked_on = actor.release, None, None
        actor.settled.clear()
        release.set_result(None)
        await self._settle(name)

    async def crash(self, name: str) -> None:
        """Stop an actor wherever it is parked, as a process dying there would."""
        actor = self._actor(name)
        actor.task.cancel()
        await asyncio.gather(actor.task, return_exceptions=True)
        actor.parked_on = None

    def at(self, name: str) -> str:
        """Name where an actor is: the operation it is parked on, or that it finished."""
        actor = self._actor(name)
        if actor.task.done():
            return "finished"
        return actor.parked_on or "running"

    def outcome(self, name: str) -> object:
        """Return what a finished actor returned, or the exception it ended with."""
        actor = self._actor(name)
        if actor.task.cancelled():
            return asyncio.CancelledError()
        return actor.task.exception() or actor.task.result()

    async def close(self) -> None:
        """Cancel every actor still parked, so a replay leaves no task behind."""
        for actor in self._actors.values():
            actor.task.cancel()
        await asyncio.gather(
            *(actor.task for actor in self._actors.values()), return_exceptions=True
        )

    def _actor(self, name: str) -> _Actor:
        if name not in self._actors:
            raise ConformanceError(f"model steps {name}, which the replay never started")
        return self._actors[name]

    async def _settle(self, name: str) -> None:
        actor = self._actors[name]
        try:
            await asyncio.wait_for(actor.settled.wait(), SETTLE_SECONDS)
        except TimeoutError as stuck:
            raise ConformanceError(
                f"{name} neither reached a gate nor finished within {SETTLE_SECONDS}s"
            ) from stuck


class GatedRedis:
    """A Redis client whose every command parks first; SET with nx=True parks as set_nx."""

    def __init__(self, scheduler: Scheduler, client: object) -> None:
        self._scheduler = scheduler
        self._client = client

    def __getattr__(self, name: str) -> object:
        command = getattr(self._client, name)
        if not callable(command):
            return command

        async def run(*args: object, **kwargs: object) -> object:
            await self._scheduler.gate(f"redis.{name}_nx" if kwargs.get("nx") else f"redis.{name}")
            return await command(*args, **kwargs)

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
