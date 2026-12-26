"""A pretend user's life for the task engine: a clock that jumps, emails, crashes, and an agent that obeys the script."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any, Protocol, Self
from unittest.mock import patch

from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import at
from tests.watched_web import Web

from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.tables.tasks import TaskTriggerRow
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import RunResult, TaskRunDocument, TaskTriggerDocument
from app.models.watch_models import WatchPick
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import TaskCreateRequest, TaskUpdateRequest, TriggerInput
from app.services.tasks import listeners, making, reading, writing
from app.services.tasks.engine import arriving
from app.services.tasks.engine.expiring import end_expired
from app.services.tasks.engine.finishing import begin, close_lost, finish
from app.services.tasks.engine.pausing import resume_one
from app.services.tasks.engine.reminding import ring_due
from app.services.tasks.engine.starting import start_due
from app.services.tasks.watching import rehoming
from app.services.tasks.watching.checking import check_due
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.lists import lists_on
from app.services.tasks.watching.telling import tell_the_blind
from app.services.tasks.watching.value_look import spots_for

ME = "6812f0b3c9a14e2b7d5a9b01"
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
#: What marks, among all a watch had to say, what it gave a run instead of the user.
_WORK = "work: "
OK = RunResult(status="success", summary="Done")
HARMLESS = RunResult(status="failed", end_reason=RunEndReason.AGENT_ERROR, changed_something=False)
HARMFUL = RunResult(status="failed", end_reason=RunEndReason.AGENT_ERROR, changed_something=True)


class _Row(Protocol):
    id: str


@dataclass(frozen=True)
class Find:
    """One read: the rows it finds, in its order, and how a row just like the first can miss it."""

    read: Callable[[int], Awaitable[Sequence[_Row]]]
    finds: list[Mapping[str, object]]
    misses: list[Mapping[str, object]]
    #: The read takes only so many, the first of its order.
    is_limited: bool = False
    has_order: bool = True


async def finds_only_these(find: Find, make: Callable[..., Awaitable[str]]) -> None:
    """Hold a read to what it says it finds, make storing one row and returning its id."""
    near = {await make(**{**find.finds[0], **miss}): miss for miss in find.misses}
    # Made in the other order, so an order it did not ask for shows.
    wanted = [await make(**each) for each in reversed(find.finds)][::-1]

    found = [row.id for row in await find.read(100)]
    assert [near[each] for each in found if each in near] == []
    assert found == wanted if find.has_order else sorted(found) == sorted(wanted)
    if find.is_limited:
        assert [row.id for row in await find.read(1)] == wanted[:1]


async def resume_paused_for(
    user_id: str, reason: DeactivationReason, zone: str, now: datetime
) -> int:
    """Switch back on, at this world's time, what GAIA switched off for reason."""
    paused = await task_repository.paused_for(user_id, reason)
    for task in paused:
        await resume_one(task, zone, now)
    return len(paused)


@asynccontextmanager
async def changed_meanwhile(
    repository: object, finder: str, change: Callable[[], Awaitable[None]]
) -> AsyncGenerator[None]:
    """Have something change between a look's list of what is due and its handling of it."""
    read: Callable[..., Awaitable[list[Any]]] = getattr(repository, finder)

    async def _then_changed(*args: Any, **kwargs: Any) -> list[Any]:
        found = await read(*args, **kwargs)
        await change()
        return found

    with patch.object(repository, finder, _then_changed):
        yield


@dataclass
class World:
    """One user, their time zone, and the time it is; every run is played by the script, not a model."""

    db: AsyncEngine
    now: datetime
    zone: str = "Asia/Kolkata"
    #: The events each run was given, in the order runs were played.
    read: dict[str, list[str]] = field(default_factory=dict)
    web: Web = field(default_factory=Web)
    #: What each watch said, by its event.
    changes: dict[str, tuple[str, str]] = field(default_factory=dict)
    _in_clock: int = 0
    _clocks: list[Any] = field(default_factory=list)

    @contextmanager
    def clock(self) -> Generator[None]:
        """Make the services live at this world's time, for as long as anyone here still needs it.

        Two at once share one clock: patches undone in another order would leave one behind.
        """
        world = self
        self._in_clock += 1
        if self._in_clock > 1:
            try:
                yield
            finally:
                self._leave_clock()
            return

        class _Clock(datetime):
            @classmethod
            def now(cls, tz: tzinfo | None = None) -> Self:
                return cls.fromtimestamp(world.now.timestamp(), tz or UTC)

        self._clocks = [
            patch.object(module, "datetime", _Clock)
            for module in (writing, reading, listeners, rehoming)
        ]
        for clock in self._clocks:
            clock.start()
        try:
            yield
        finally:
            self._leave_clock()

    def _leave_clock(self) -> None:
        self._in_clock -= 1
        if not self._in_clock:
            for clock in self._clocks:
                clock.stop()

    async def make(self, *triggers: Mapping[str, object], **fields: object) -> str:
        request = TaskCreateRequest.model_validate(
            {"title": "Task", "assignee": "gaia", "triggers": list(triggers), **fields}
        )
        with self.clock():
            return (await writing.create_task(ME, request, self.zone)).id

    def pointed_at(self, source: dict[str, object]) -> dict[str, object]:
        """Turn what a test says to read (the words of a line, or a list) into the pick the planner makes."""
        reads = source.pop("reads", None)
        if reads is None:
            # Pointed at already, or nothing code reads.
            return source
        url = str(source["url"])
        said = self.web.says[url]
        assert not isinstance(said, Exception), f"{url} does not answer"
        page = read_page(said[1], url)
        if reads == "list":
            pick = WatchPick(title=page.title, list_path=lists_on(page)[0].path)
        else:
            [line, *_] = [n for n, line in enumerate(page.lines) if line.text == reads]
            number = 0 if any(char.isdigit() for char in str(reads)) else None
            pick = WatchPick(title=page.title, spots=spots_for(page, [line], number))
        return {**source, "pick": pick.model_dump()}

    async def watch(self, *, body: object = None, **watch: object) -> str:
        """Make a task that keeps an eye on something, reading it once as the real product does.

        A task with a body has work to do beyond telling the user what was seen.
        """
        watch["source"] = self.pointed_at(dict(at(watch, "source")))
        request = TaskCreateRequest.model_validate(
            {
                "title": "Watch",
                "assignee": "gaia",
                "body": body,
                "triggers": [{"kind": "watch", **watch}],
            }
        )
        with self.clock(), self.web.open():
            return (await making.make_task(ME, request, self.zone)).id

    def told(self, task_id: str) -> list[str]:
        """Return every message a watch owed the user, oldest first."""
        return [said for said in self._heard(task_id) if not said.startswith(_WORK)]

    def worked_on(self, task_id: str) -> list[str]:
        """Return everything a watch gave a run to work on, oldest first."""
        return [said.removeprefix(_WORK) for said in self._heard(task_id) if said.startswith(_WORK)]

    def _heard(self, task_id: str) -> list[str]:
        return [said for of_task, said in self.changes.values() if of_task == task_id]

    async def _note_changes(self) -> None:
        """Keep what watches owe the user, and what they gave runs: one that has read it lets the words go."""
        async with self.db.connect() as connection:
            rows = await connection.execute(
                text(
                    "SELECT * FROM (SELECT id::text, payload ->> 'task_id' AS task,"
                    " payload ->> 'message' AS said, created_at AS at FROM outbox"
                    " WHERE effect = 'task_message' AND payload ->> 'about' LIKE 'watch:%'"
                    " UNION ALL SELECT e.id, e.task_id, 'work: ' || coalesce(e.payload ->> 'change',"
                    " e.payload ->> 'why', 'look'), e.received_at FROM task_events e"
                    " JOIN task_triggers g ON g.id = e.trigger_id"
                    " WHERE g.kind = 'watch' AND e.handled_at IS NULL) heard ORDER BY at, id"
                )
            )
            for heard_id, task_id, said, _ in rows:
                # The page it was seen on follows the words, on a line of its own.
                self.changes[str(heard_id)] = (str(task_id), str(said).split("\nhttp")[0])

    async def change(self, task_id: str, **fields: object) -> None:
        with self.clock():
            await writing.update_task(
                ME, task_id, TaskUpdateRequest.model_validate(fields), self.zone
            )

    async def retime(self, task_id: str, trigger: TriggerInput) -> None:
        with self.clock():
            stored = await self.trigger(task_id)
            await writing.replace_trigger(ME, task_id, stored.id, trigger, self.zone)

    async def move_to(self, zone: str) -> None:
        self.zone = zone
        async with self.db.begin() as connection:
            await connection.execute(
                text("UPDATE users SET timezone = :zone WHERE id = :me"), {"zone": zone, "me": ME}
            )

    async def listen(self, task_id: str, name: str = "mail", **columns: object) -> str:
        """Give a task an email listener and return its id."""
        async with self.db.begin() as connection:
            await connection.execute(
                insert(TaskTriggerRow).values(
                    {
                        "id": f"{name}-{task_id}",
                        "task_id": task_id,
                        "user_id": ME,
                        "kind": "event",
                        "set_by": "user",
                        "trigger_name": "gmail_new_message",
                        "integration_id": "gmail",
                        **columns,
                    }
                )
            )
        return f"{name}-{task_id}"

    async def mail(self, listener_id: str, key: str, **pace: Any) -> bool:
        trigger = await task_trigger_repository.get(listener_id, user_id=ME)
        if trigger is None:
            return False
        return await arriving.receive(trigger, key, {"key": key}, self.now, arriving.Pace(**pace))

    async def trigger(self, task_id: str) -> TaskTriggerDocument:
        return (await task_trigger_repository.for_tasks(ME, [task_id]))[task_id][0]

    async def runs(self, task_id: str) -> list[TaskRunDocument]:
        """Return the task's runs, oldest first."""
        return (await task_run_repository.page(ME, task_id, limit=1000))[::-1]

    async def ran_at(self, task_id: str) -> list[datetime]:
        """Return when the task really ran, leaving out runs that were skipped."""
        return [run.started_at for run in await self.runs(task_id) if run.status != "skipped"]

    async def tick(self, schedulers: int = 1) -> int:
        """Let the schedulers look once, all at the same moment."""
        await close_lost(self.now)
        await end_expired(self.now)
        await asyncio.gather(*(ring_due(self.now) for _ in range(schedulers)))
        with self.web.open():
            await asyncio.gather(*(check_due(self.now) for _ in range(schedulers)))
        await asyncio.gather(*(tell_the_blind(self.now) for _ in range(schedulers)))
        await self._note_changes()
        return sum(await asyncio.gather(*(start_due(self.now) for _ in range(schedulers))))

    async def live(self, task_id: str) -> TaskRunDocument:
        run = await task_run_repository.live(task_id)
        assert run is not None, "nothing is running"
        return run

    async def play(self, task_id: str, result: RunResult = OK) -> TaskRunDocument:
        """Have a worker take the task's live run and end it with result."""
        run = await self.live(task_id)
        await begin(run.id, self.now)
        self.read[run.id] = [e.event_key for e in await task_event_repository.of_run(run.id)]
        await finish(run, result, self.now)
        return run

    async def live_through(
        self, span: timedelta, *, result: RunResult = OK, schedulers: int = 1
    ) -> None:
        """Let time pass, jumping to each moment something is due and ending every run with result."""
        until = self.now + span
        while (moment := await self._next_moment()) is not None and moment <= until:
            # Something due that did not start is looked at again a little later, as in real life.
            self.now = max(moment, self.now)
            started = await self.tick(schedulers)
            for task_id in await self.running():
                await self.play(task_id, result)
            if not started:
                self.now = min(self.now + timedelta(seconds=10), until)
                if self.now == until:
                    break
        self.now = until

    async def _next_moment(self) -> datetime | None:
        async with self.db.connect() as connection:
            return await connection.scalar(
                text(
                    "SELECT min(at) FROM (SELECT min(next_fire_at) AS at FROM task_triggers"
                    " UNION ALL SELECT min(retry_at) FROM task_runs"
                    " UNION ALL SELECT min(due_at) FROM tasks WHERE is_live AND reminded_at IS NULL"
                    " AND due_time IS NOT NULL AND delivery = 'now' AND assignee = 'user'"
                    " UNION ALL SELECT min(expires_at) FROM task_triggers WHERE status = 'active'"
                    " AND kind <> 'schedule'"
                    " UNION ALL SELECT min(ready_at) FROM task_events e JOIN tasks t ON t.id = e.task_id"
                    " WHERE e.handled_at IS NULL AND e.run_id IS NULL AND t.completed_at IS NULL"
                    " AND t.pause_reason IS NULL"
                    " UNION ALL SELECT min(w.prove_by) FROM task_watches w JOIN task_triggers g"
                    " ON g.id = w.trigger_id WHERE g.status = 'active' AND g.next_fire_at IS NOT NULL"
                    " AND w.blind_told_at IS NULL"
                    " UNION ALL SELECT min(lease_expires_at) + interval '1 second' FROM task_runs) due"
                )
            )

    async def running(self) -> list[str]:
        """Return the tasks with a run no worker has died on."""
        async with self.db.connect() as connection:
            live = await connection.execute(
                text("SELECT task_id FROM task_runs WHERE status = 'running' AND begun_at IS NULL")
            )
            return [str(row[0]) for row in live]
