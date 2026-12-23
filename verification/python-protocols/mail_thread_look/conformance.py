"""Replay the mail-thread model on the real engine, job and repositories, one outside step at a time.

Real: the engine's starts, ends and lost-run recovery, the whole mail job, the morning sweep, their
repositories and a migrated Postgres. Pretend: Gmail and the model (tests/contracts/postgres/mail_world.py),
which always writes a draft and always has something to tell. Every statement between two of the
model's steps runs through at once: a run's own statements race with nothing, because the engine
gives a task one run at a time and _settle holds the task's lock.

Stubbed: who may run (engine/checks.py), what a look reads beside the thread, and what follows a
commit (search, folders, open pages, analytics).
"""

from collections.abc import Awaitable, Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step
from tests.contracts.postgres.mail_world import Mailbox, decision

from app.db.repositories.task_triggers import task_trigger_repository
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.task_models import DueTrigger, TaskDocument, TaskExtras
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import keeping_up, writing
from app.services.tasks.engine import running, starting
from app.services.tasks.engine.arriving import Pace, receive
from app.services.tasks.engine.finishing import close_lost
from app.services.tasks.engine.pipelines import do_the_work
from app.services.tasks.engine.running import carry_out
from app.services.tasks.jobs.mail_thread import acting, drafts, facts, sweep
from app.services.tasks.reading import require_task

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
THREAD = "18c2f0a9b7d4e611"
HEARS = "trigger-mail"
#: The model's run steps, each the gate the real run parks on before it.
GATE = {
    "read": "look",
    "think": "think",
    "change": "change",
    "settle": "settle",
    "finish": "finish",
}

_Call = Callable[..., Awaitable[object]]


class _Replay:
    """One task and its thread, driven step by step."""

    def __init__(self, scheduler: Scheduler, db: PostgresWorld, gmail: Mailbox) -> None:
        self.scheduler, self.db, self.gmail = scheduler, db, gmail
        self.task: TaskDocument | None = None
        self.messages: list[str] = []
        self.runs = 0

    @property
    def run(self) -> str:
        return f"run{self.runs}"

    @property
    def thread_task(self) -> TaskDocument:
        if self.task is None:
            raise ConformanceError("the replay has no task yet")
        return self.task

    async def seed(self) -> None:
        """Follow a thread whose first message has just been heard."""
        await self.db.execute(
            "INSERT INTO users (id, email, name, timezone) VALUES ($1, 'me@acme.dev', 'Me', 'UTC')",
            USER_ID,
        )
        made = await writing.create_task(
            USER_ID,
            TaskCreateRequest.model_validate({"title": "Priya", "assignee": "gaia"}),
            "UTC",
            extras=TaskExtras(
                external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=THREAD)
            ),
        )
        await self.db.execute(
            "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, trigger_name)"
            " VALUES ($1, $2, $3, 'event', 'gaia', 'gmail_new_message')",
            HEARS,
            made.id,
            USER_ID,
        )
        self.task = await require_task(USER_ID, made.id)
        await self.arrive(heard=True)

    async def take(self, step: Step) -> None:
        match step.action:
            case "arrive":
                await self.arrive(heard=bool(step.arguments[0]))
            case "dawn":
                await sweep._read_one(self.thread_task, datetime.now(UTC), zone=UTC)
            case "touch":
                self.touch()
            case "start":
                await self.start(str(step.arguments[0]))
            case "crash":
                await self.scheduler.crash(self.run)
                await self.db.execute(
                    "UPDATE task_runs SET lease_expires_at = now() - interval '1 minute'"
                    " WHERE status = 'running'"
                )
                await close_lost(datetime.now(UTC))
            case action:
                await self.scheduler.step(self.run, GATE[action])
                await self.run_on()

    async def arrive(self, *, heard: bool) -> None:
        self.messages.append(self.gmail.receive(THREAD, datetime.now(UTC)))
        if heard:
            trigger = await task_trigger_repository.get(HEARS, user_id=USER_ID)
            if trigger is None:
                raise ConformanceError("the task lost its listener")
            await receive(trigger, self.messages[-1], {}, datetime.now(UTC), Pace(is_urgent=True))

    def touch(self) -> None:
        """Edit the draft on the thread, or write one, as the user would."""
        if self.gmail.drafts(THREAD):
            self.gmail.edit_draft(THREAD)
        else:
            self.gmail.receive(THREAD, datetime.now(UTC), labels=("DRAFT",), body="Mine")
        self.gmail.drafts(THREAD)[0]["by"] = "user"

    async def start(self, what: str) -> None:
        """Start the run the model names, once its time has come."""
        await self.db.execute(
            "UPDATE task_triggers SET next_fire_at = now() - interval '1 second'"
            " WHERE next_fire_at IS NOT NULL"
        )
        await self.db.execute(
            "UPDATE task_runs SET retry_at = now() - interval '1 second' WHERE retry_at IS NOT NULL"
        )
        await self.db.execute(
            "UPDATE task_events SET ready_at = now() - interval '1 second'"
            " WHERE run_id IS NULL AND ready_at IS NOT NULL"
        )
        now = datetime.now(UTC)
        if what == "retry":
            (broken,) = await starting.task_run_repository.due_retries(now, limit=5)
            started = await starting._start_retry(broken, now)
        else:
            due = DueTrigger(id=HEARS, task_id=self.thread_task.id, user_id=USER_ID)
            started = await starting._start_trigger(due, now)
        if not started:
            raise ConformanceError(f"the engine would not start the {what}")
        (live,) = await self.db.fetch("SELECT id FROM task_runs WHERE status = 'running'")
        self.runs += 1
        await self.scheduler.spawn(self.run, carry_out(str(live["id"]), do_the_work))
        await self.run_on()

    async def run_on(self) -> None:
        """Let the run's own statements through to its next outside step."""
        while (at := self.scheduler.at(self.run)).startswith("pg."):
            await self.scheduler.step(self.run, at)

    async def check(self, state: dict[str, object]) -> None:
        """Hold the thread, the database and the run to the model."""
        (stored,) = await self.db.fetch(
            "SELECT (SELECT last_message_id FROM task_mail_threads) AS last,"
            " (SELECT count(*) FROM task_events WHERE run_id IS NULL AND handled_at IS NULL) AS events,"
            " (SELECT count(*) FROM task_runs WHERE retry_at IS NOT NULL) AS retries,"
            " (SELECT count(*) FROM outbox WHERE effect = 'task_message') AS told"
        )
        on_thread = self.gmail.drafts(THREAD)
        dealt = [state["dealt_1"], state["dealt_2"]]
        _expect("messages", state["newest"], len(self.messages))
        _expect(
            "last",
            state["last"],
            0 if stored["last"] is None else self.messages.index(stored["last"]) + 1,
        )
        _expect("draft", state["draft"], on_thread[0].get("by", "gaia") if on_thread else "none")
        _expect("drafts", int(state["draft"] != "none"), len(on_thread))
        _expect("event", state["event"], stored["events"] > 0)
        _expect("retry", state["retry"], stored["retries"] > 0)
        _expect("told", sum(int(str(each)) for each in dealt), stored["told"])
        phase = str(state["phase"])
        if phase == "idle":
            ended = self.scheduler.at(self.run) if self.runs else "finished"
            _expect("the run is at", "finished", ended)
        else:
            _expect("the run is at", GATE.get(phase, phase), self.scheduler.at(self.run))


async def replay(behaviour: Behaviour) -> None:
    """Drive the real run and all that happens around it through behaviour."""
    scheduler = Scheduler()
    gmail = Mailbox(
        says=[decision(draft="write", draft_text="Here.", tell_now=True, message="News.")]
    )

    def gated(gate: str, real: _Call) -> _Call:
        async def _parked(*arguments: object, **named: object) -> object:
            await scheduler.gate(gate)
            return await real(*arguments, **named)

        return _parked

    async with gated_postgres(scheduler) as db:
        with ExitStack() as stack, gmail.open():
            for module, name, gate in (
                (facts, "read_head", "look"),
                # The one read Gmail gets before a draft is touched; a draft not GAIA's has none.
                (drafts, "read_head", "change"),
                (acting, "_settle", "settle"),
                (running, "finish", "finish"),
            ):
                stack.enter_context(patch.object(module, name, gated(gate, getattr(module, name))))
            stack.enter_context(
                patch(
                    "app.services.checked_call.ainvoke_structured",
                    gated("think", gmail._answer),
                )
            )
            for module, name, value in (
                (running, "refusal", None),
                (facts, "_their_words", ((), "")),
                (facts, "user_profile", ""),
                (facts, "free_times", None),
                (facts, "open_question_of", None),
                (facts, "_own_address", None),
                (keeping_up, "_search_by_new_words", None),
                (keeping_up, "_show_in_folders", None),
                (keeping_up, "_tell_open_pages", None),
            ):
                stack.enter_context(patch.object(module, name, AsyncMock(return_value=value)))
            stack.enter_context(patch.object(keeping_up, "capture", MagicMock()))
            real = _Replay(scheduler, db, gmail)
            await real.seed()
            try:
                await follow(behaviour, real.take, real.check)
            finally:
                await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
