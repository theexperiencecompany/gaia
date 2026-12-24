"""Replay the unit-of-work model on the real @unit_of_work, its repositories and a real Postgres.

Real: unit_of_work, UnitOfWork, the processed_webhooks repository, asyncpg and a migrated Postgres,
whose silent rollback after a failed statement is its own. Driven here: the body and its parallel
step, which take one command each at a time, so every statement lands where the model puts it.
"""

import asyncio
from contextlib import suppress
from datetime import UTC, datetime

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import gated_postgres
from harness.traces import Behaviour, Step

from app.constants.payments import CLAIMED_STATUS
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.processed_webhooks import ProcessedWebhooksRepository
from app.db.unit_of_work import UnitFailedError, current_unit, unit_of_work
from app.models.payment_models import ProcessedWebhookDocument

TAKEN = "taken"
webhooks = ProcessedWebhooksRepository()


async def _write(webhook_id: str) -> None:
    await webhooks.create(
        ProcessedWebhookDocument(
            webhook_id=webhook_id,
            event_type="subscription.active",
            status=CLAIMED_STATUS,
            processed_at=datetime.now(UTC),
        )
    )


class _Commands:
    """One actor's next command, handed over and waited for, so the replay owns the order."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._waiting = asyncio.Event()

    async def run(self, command: str) -> None:
        await self._waiting.wait()
        self._waiting.clear()
        self._queue.put_nowait(command)
        await self._waiting.wait()

    async def next(self) -> str:
        """Report the last command finished and wait for the next."""
        self._waiting.set()
        return await self._queue.get()

    def finished(self) -> None:
        self._waiting.set()


class _RealUnit:
    """One real unit of work: a body and a parallel step, each driven by its own commands."""

    def __init__(self) -> None:
        self.body_commands, self.step_commands = _Commands(), _Commands()
        self.effects = 0
        self.step_refused = False
        self._writes = 0
        self._step: asyncio.Task[None] | None = None
        self.body = asyncio.create_task(self._outcome())

    async def _run_step(self) -> None:
        while await self.step_commands.next():
            self._writes += 1
            try:
                await _write(f"step-{self._writes}")
            except UnitFailedError:
                self.step_refused = True

    async def _effect(self) -> None:
        self.effects += 1

    @unit_of_work
    async def _run_body(self) -> None:
        self._step = asyncio.create_task(self._run_step())
        current_unit().after_commit(self._effect)
        while (command := await self.body_commands.next()) != "end":
            if command == "ok":
                await _write("body")
            elif command == "caught":
                with suppress(AlreadyExistsError):
                    await _write(TAKEN)
            else:
                raise ConnectionError("a parallel step failed")

    async def _outcome(self) -> str:
        try:
            await self._run_body()
        except (ConnectionError, UnitFailedError):
            return "undone"
        finally:
            self.body_commands.finished()
        return "saved"

    async def take(self, step: Step) -> None:
        """Take one of the model's steps on the real unit."""
        if step.action == "step_write":
            await self.step_commands.run("write")
        elif self.body.done():
            return
        elif step.action == "body_write":
            await self.body_commands.run(str(step.arguments[0]))
        else:
            await self.body_commands.run("end" if step.action == "body_ends" else "raise")
            await self.body

    async def stop(self) -> None:
        tasks = [task for task in (self.body, self._step) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def replay(behaviour: Behaviour) -> None:
    """Drive the real unit through behaviour, checking what it saved after every step."""
    async with gated_postgres(Scheduler()) as db:
        await _write(TAKEN)
        unit = _RealUnit()

        async def check(state: dict[str, object]) -> None:
            rows = await db.fetch(
                "SELECT webhook_id FROM processed_webhooks WHERE webhook_id <> $1", TAKEN
            )
            saved = state["saved"]
            for what, model, actual in (
                ("unit", state["unit"], unit.body.result() if unit.body.done() else "open"),
                ("rows saved", len(saved) if isinstance(saved, list) else saved, len(rows)),
                ("effects", state["effects"], unit.effects),
                ("step refused", state["step_refused"], unit.step_refused),
            ):
                if model != actual:
                    raise ConformanceError(
                        f"{what}: model has {model!r}, the real code has {actual!r}"
                    )

        try:
            await follow(behaviour, unit.take, check)
        finally:
            await unit.stop()
