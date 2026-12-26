"""Weeks of a chaotic user against the real engine: whatever happens, the rules below hold after every step."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta
import os
from random import Random
from types import MethodType
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Text, column, literal, select, text, union_all
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import (
    DAY,
    HARMFUL,
    HARMLESS,
    HOUR,
    ME,
    MINUTE,
    OK,
    World,
    resume_paused_for,
)

from app.db.repositories.task_events import task_event_repository
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import RunResult, TaskAnswer
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import writing
from app.services.tasks.engine.finishing import begin
from app.services.tasks.engine.pausing import pause_for
from app.services.tasks.engine.starting import run_now
from app.services.tasks.reading import require_task
from app.utils.errors import AppError

#: Set TASK_CHAOS_LIVES to play more lives than the usual ones.
SEEDS = range(int(os.environ.get("TASK_CHAOS_LIVES", "8")))
STEPS = 120
LAPSED = DeactivationReason.SUBSCRIPTION_LAPSED

#: What must never be true, each as a query that finds nothing.
NEVER = {
    "two runs of one task at once": """
        SELECT task_id AS id FROM task_runs WHERE status = 'running' GROUP BY task_id HAVING count(*) > 1""",
    "something scheduled on a task that is off or done": """
        SELECT g.id FROM task_triggers g JOIN tasks t ON t.id = g.task_id
        WHERE g.next_fire_at IS NOT NULL AND NOT t.is_live""",
    "a retry waiting on a task that is off or done": """
        SELECT r.id FROM task_runs r JOIN tasks t ON t.id = r.task_id
        WHERE r.retry_at IS NOT NULL AND NOT t.is_live""",
    "a second try of a run that may have sent something": """
        SELECT r.id FROM task_runs r JOIN task_runs f ON f.id = r.retry_of_id
        WHERE f.changed_something""",
    "more than three tries": "SELECT id FROM task_runs WHERE attempt > 3",
    "one scheduled time run twice": """
        SELECT trigger_id AS id FROM task_runs WHERE retry_of_id IS NULL AND scheduled_for IS NOT NULL
        GROUP BY trigger_id, scheduled_for HAVING count(*) > 1""",
    "a repeat that is on but will never come round again": """
        SELECT g.id FROM task_triggers g JOIN tasks t ON t.id = g.task_id
        WHERE g.kind = 'schedule' AND g.status = 'active' AND t.is_live AND g.next_fire_at IS NULL""",
    "an email on a task that is on, with nothing left to read it": """
        SELECT e.id FROM task_events e JOIN tasks t ON t.id = e.task_id
        WHERE e.handled_at IS NULL AND e.run_id IS NULL AND t.is_live AND e.ready_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM task_triggers g WHERE g.task_id = t.id AND g.next_fire_at IS NOT NULL)
          AND NOT EXISTS (SELECT 1 FROM task_runs r WHERE r.task_id = t.id
                          AND (r.retry_at IS NOT NULL OR r.status = 'running'))""",
    "an email held by a run that is over": """
        SELECT e.id FROM task_events e JOIN task_runs r ON r.id = e.run_id
        WHERE e.handled_at IS NULL AND r.status <> 'running'""",
    "a run that mixes an answer with anything else": """
        SELECT run_id AS id FROM task_events WHERE run_id IS NOT NULL
        GROUP BY run_id HAVING count(*) > 1 AND count(*) FILTER (WHERE ready_at IS NOT NULL) > 0""",
    "a watch that is on but will never look again": """
        SELECT g.id FROM task_triggers g JOIN tasks t ON t.id = g.task_id
        WHERE g.kind = 'watch' AND g.status = 'active' AND t.is_live AND g.next_fire_at IS NULL""",
    "a watch that has ended and still looks": """
        SELECT id FROM task_triggers
        WHERE kind = 'watch' AND status <> 'active' AND next_fire_at IS NOT NULL""",
    "a run of the user's own to-do": """
        SELECT r.id FROM task_runs r JOIN tasks t ON t.id = r.task_id WHERE t.assignee = 'user'""",
    "a reminder chased more than once, or without ringing first": """
        SELECT o.id FROM outbox o WHERE o.effect = 'task_reminder'
          AND (o.payload ->> 'is_follow_up')::boolean
          AND NOT EXISTS (SELECT 1 FROM outbox r WHERE r.effect = 'task_reminder'
                          AND r.payload ->> 'task_id' = o.payload ->> 'task_id'
                          AND r.payload ->> 'rang_at' = o.payload ->> 'rang_at'
                          AND NOT (r.payload ->> 'is_follow_up')::boolean)""",
    "a run with no worker owed": """
        SELECT r.id FROM task_runs r WHERE r.status <> 'skipped'
          AND NOT (r.cause = 'watch' AND r.run_mode = 'system')
          AND NOT EXISTS (SELECT 1 FROM outbox o WHERE o.payload ->> 'run_id' = r.id)""",
    "something a watch saw that nobody is told": """
        SELECT r.id FROM task_runs r WHERE r.cause = 'watch' AND r.run_mode = 'system'
          AND r.delivery IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM outbox o WHERE o.effect = 'task_message'
                          AND o.payload ->> 'about' = 'watch:' || r.id)""",
}

#: Every rule in one round trip, each row led by its rule's place in NEVER.
_ANY_BROKEN = union_all(
    *(
        select(literal(number), text(query).columns(column("id", Text)).subquery().c.id)
        for number, query in enumerate(NEVER.values())
    )
)


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, datetime(2027, 3, 1, tzinfo=UTC))
    await here.move_to(here.zone)
    return here


class Life:
    """A user who does anything at any time, and an agent that can end any way."""

    def __init__(self, world: World, seed: int) -> None:
        self.world = world
        self.dice = Random(seed)
        self.tasks: list[str] = []
        self.listeners: list[str] = []
        self.reminders: list[str] = []
        self.watches: list[str] = []
        #: Every email a listener accepted, by what happened to it is checked at the end.
        self.accepted: list[tuple[str, str]] = []
        self.told: list[str] = []
        self.sent = 0

    async def step(self) -> None:
        moves: list[tuple[int, MethodType]] = [
            (3, self.make),
            (2, self.make_watch),
            (6, self.web_changes),
            (2, self.make_reminder),
            (14, self.mail),
            (14, self.wait),
            (12, self.play),
            (6, self.run_it),
            (4, self.toggle),
            (3, self.tick_off),
            (2, self.delete),
            (2, self.lapse),
            (3, self.pay),
            (2, self.fly),
            (3, self.crash),
            (6, self.answer),
            (3, self.everything_at_once),
        ]
        ((_, move),) = self.dice.choices(moves, weights=[weight for weight, _ in moves])
        self.told.append(move.__name__)
        try:
            await move()
        except AppError as refused:
            self.told[-1] += f" (refused: {refused.message})"

    def any_task(self) -> str | None:
        return self.dice.choice(self.tasks) if self.tasks else None

    async def make(self) -> None:
        if len(self.tasks) >= 12:
            return
        kind = self.dice.randrange(5)
        now = self.world.now
        if kind == 0:
            cron = self.dice.choice(["0 * * * *", "0 9 * * *", "30 2 * * *", "0 9 * * 1-5"])
            trigger: dict[str, object] = {"kind": "schedule", "cron": cron}
            if self.dice.random() < 0.3:
                trigger["max_fires"] = self.dice.randint(1, 4)
            task = await self.world.make(trigger)
        elif kind == 1:
            at = now + timedelta(minutes=self.dice.randint(1, 4000))
            task = await self.world.make({"kind": "at", "run_at": at.isoformat()})
        elif kind == 2 and self.tasks:
            task = await self.world.make(
                {"kind": "task", "after_task_id": self.dice.choice(self.tasks)}
            )
        else:
            task = await self.world.make()
            limit = self.dice.choice([None, None, 1, 3])
            ends = self.dice.choice([None, None, now + 5 * DAY])
            self.listeners.append(await self.world.listen(task, max_fires=limit, expires_at=ends))
        self.tasks.append(task)

    async def make_watch(self) -> None:
        if len(self.watches) >= 4:
            return
        url = f"https://shop{len(self.watches)}.example/"
        self.world.web.put(url, "<b>$120</b>")
        self.watches.append(url)
        source = {"rung": "page", "label": "Desk", "url": url, "reads": "$120"}
        self.tasks.append(
            await self.world.watch(
                sentence="tell me when the desk is under $100",
                template="threshold",
                source=source,
                condition={"direction": "below", "value": 100},
                every_minutes=60,
                max_fires=self.dice.choice([None, 3, 50]),
            )
        )

    async def web_changes(self) -> None:
        """Move a price, or take its page away."""
        if self.watches:
            self.world.web.says[self.dice.choice(self.watches)] = self.dice.choice(
                [(200, "<b>$80</b>"), (200, "<b>$130</b>"), (403, "no"), (200, "<p>new</p>")]
            )

    async def make_reminder(self) -> None:
        if len(self.reminders) >= 6:
            return
        local = (self.world.now + timedelta(minutes=self.dice.randint(1, 3000))).astimezone(
            ZoneInfo(self.world.zone)
        )
        when: dict[str, object] = self.dice.choice(
            [
                {"due": {"on": local.date(), "time": local.time().replace(second=0)}},
                {"triggers": [{"kind": "schedule", "cron": "0 9 * * *"}]},
            ]
        )
        request = {"title": "Call mum", "assignee": "user", "is_reminder": True, **when}
        with self.world.clock():
            made = await writing.create_task(
                ME, TaskCreateRequest.model_validate(request), self.world.zone
            )
        self.reminders.append(made.id)

    async def mail(self) -> None:
        if not self.listeners:
            return
        listener = self.dice.choice(self.listeners)
        for _ in range(self.dice.choice([1, 1, 2, 5, 70])):
            self.sent += 1
            key = f"m{self.sent}"
            how: dict[str, object] = self.dice.choice(
                [
                    {},
                    {},
                    {"interrupts_because": "urgent"},
                    {"not_before": self.world.now + 7 * HOUR},
                ]
            )
            copies = await asyncio.gather(
                *(self.world.mail(listener, key, **how) for _ in range(self.dice.choice([1, 3])))
            )
            assert sum(copies) <= 1, "one email was taken twice"
            if any(copies):
                self.accepted.append((listener, key))

    async def wait(self) -> None:
        self.world.now += self.dice.choice(
            [timedelta(seconds=20), MINUTE, 20 * MINUTE, 3 * HOUR, 2 * DAY]
        )
        await self.world.tick(schedulers=self.dice.choice([1, 3]))

    async def play(self) -> None:
        for task in await self.world.running():
            if self.dice.random() < 0.8:
                await self.world.play(task, self.ending())

    def ending(self) -> RunResult:
        again = self.world.now + self.dice.choice([5 * MINUTE, 5 * HOUR])
        return self.dice.choice(
            [
                OK, OK, OK, HARMLESS, HARMLESS, HARMFUL,
                RunResult(status="success", is_waiting=True),
                RunResult(status="stopped", end_reason=RunEndReason.STOPPED_BY_USER),
                RunResult(status="skipped", end_reason=RunEndReason.OVERLAPPED, again_at=again),
                RunResult(status="skipped", end_reason=RunEndReason.COST_BUDGET, again_at=again),
            ]
        )  # fmt: skip

    async def answer(self) -> None:
        """Give a task something it asked for, sometimes twice."""
        task = self.any_task()
        if task is None:
            return
        self.sent += 1
        for _ in range(self.dice.choice([1, 2])):
            await task_event_repository.answer(
                ME, task, f"a{self.sent}", TaskAnswer(note="yes"), self.world.now
            )

    async def run_it(self) -> None:
        if task := self.any_task():
            await run_now(ME, task, self.world.now)

    async def toggle(self) -> None:
        if task := self.dice.choice([*self.tasks, *self.reminders, None]):
            await self.world.change(task, is_paused=self.dice.random() < 0.4)

    async def tick_off(self) -> None:
        if task := self.dice.choice([*self.tasks, *self.reminders, None]):
            await self.world.change(task, is_done=self.dice.random() < 0.4)

    async def delete(self) -> None:
        if len(self.tasks) > 3 and (task := self.any_task()):
            self.tasks.remove(task)
            await writing.delete_task(ME, task)

    async def lapse(self) -> None:
        for task in self.tasks:
            await pause_for(await require_task(ME, task), LAPSED, self.world.now)

    async def pay(self) -> None:
        await resume_paused_for(ME, LAPSED, self.world.zone, self.world.now)

    async def fly(self) -> None:
        await self.world.move_to(
            self.dice.choice(["America/New_York", "Asia/Kolkata", "Pacific/Auckland", "UTC"])
        )

    async def crash(self) -> None:
        """Have a worker take a run and die; it is noticed after a while."""
        for task in (await self.world.running())[:1]:
            run = await self.world.live(task)
            await begin(run.id, self.world.now)
        self.world.now += 10 * MINUTE

    async def everything_at_once(self) -> None:
        """Do several things to one task in the same instant, as two devices and a scheduler would."""
        task = self.any_task()
        if task is None:
            return
        results = await asyncio.gather(
            self.world.tick(),
            run_now(ME, task, self.world.now),
            self.world.change(task, is_paused=True),
            self.world.change(task, is_paused=False),
            self.world.tick(),
            return_exceptions=True,
        )
        broken = [r for r in results if isinstance(r, Exception) and not isinstance(r, AppError)]
        assert broken == [], broken


async def _broken_rules(db: AsyncEngine) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    async with db.connect() as connection:
        for number, row in await connection.execute(_ANY_BROKEN):
            found.setdefault(list(NEVER)[number], []).append(str(row))
    return found


@pytest.mark.parametrize("seed", SEEDS)
async def test_no_rule_breaks_whatever_a_user_does(world: World, seed: int) -> None:
    life = Life(world, seed)
    for _ in range(STEPS):
        await life.step()
        broken = await _broken_rules(world.db)
        assert broken == {}, f"seed {seed} after {life.told[-6:]}"
    await _settle(life)


async def _settle(life: Life) -> None:
    """Switch everything on and let it run dry: no accepted email may be left unread, or read after it was dealt with."""
    world = life.world
    await life.pay()
    for task in [*life.tasks, *life.reminders]:
        await world.change(task, is_done=False, is_paused=False)
    await world.live_through(3 * DAY)
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT e.trigger_id, e.event_key, e.handled_at IS NOT NULL FROM task_events e"
                " JOIN task_triggers g ON g.id = e.trigger_id WHERE g.kind = 'event'"
            )
        )
        left = {(str(row[0]), str(row[1])): bool(row[2]) for row in rows}
    kept = [each for each in life.accepted if each[0].removeprefix("mail-") in life.tasks]
    async with world.db.connect() as connection:
        unread = await connection.execute(
            text(
                "SELECT event_key, payload::text FROM task_events"
                " WHERE ready_at IS NOT NULL AND handled_at IS NULL"
            )
        )
        unused = [tuple(row) for row in unread]
    assert unused == [], "an answer or a watched change was never used"
    assert Counter(left.keys()) == Counter(kept), "an email was lost"
    assert [each for each in kept if not left[each]] == [], "an email was never dealt with"
    async with world.db.connect() as connection:
        silent = await connection.scalar(
            text(
                "SELECT count(*) FROM tasks WHERE assignee = 'user' AND is_live"
                " AND due_at <= :now AND reminded_at IS NULL"
            ),
            {"now": world.now},
        )
    assert silent == 0, "a reminder never rang"
    assert await _broken_rules(world.db) == {}
