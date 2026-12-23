"""The work a brief reports, read once per run: what got done and by whom, GAIA's open work, the user's own.

BriefReads is the run's one read of the user's tasks; every count and list the brief shows of
that work is derived from it, each task's finisher classified once. What repeats is reported
through its runs, and a reminder rings on its own, so neither counts as open work.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.constants.briefing import WEEK_LIST_LIMIT
from app.constants.task_work import TaskCompleter
from app.constants.tasks import TaskAssignee, TaskDocumentKind, TaskFlag, TaskNeed
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.brief_payload_models import BriefingEvent, BriefingWeek, BriefingWeekDay
from app.models.brief_task_models import BriefTask
from app.models.external_ref_models import ExternalRef
from app.models.task_models import LatestRun, TaskAsk, TaskDocument, TaskTriggerDocument
from app.services.briefing.candidates.subjects import subject_key
from app.services.briefing.clock import UserClock
from app.services.tasks.reading import asks_of, start_of
from app.services.tasks.state import is_repeating
from app.utils.timezone import Timezone

#: The tasks one brief reads at most, far past what anyone has.
_DONE_LIMIT = 1000
_OPEN_LIMIT = 2000
#: What GAIA read in a mail thread that puts it on the user.
_NEEDS_USER = frozenset({TaskFlag.NEEDS_REPLY, TaskFlag.ACTION_NEEDED})
# Open tasks of GAIA's the brief reports on (in progress / waiting on the user / failed).
_TRACKED_WORK_LIMIT = 20


def finished_by(doc: BriefTask) -> TaskCompleter | None:
    """Return who closed a finished task; None for one of GAIA's closed before that was recorded.

    Before completed_by existed only the user ever closed a task of their own.
    """
    if doc.completed_by is not None:
        return doc.completed_by
    return None if doc.is_gaia else TaskCompleter.USER


#: Who closed a task the brief reports as done, besides the user, who never reads as GAIA.
_REPORTED_CLOSERS: frozenset[TaskCompleter | None] = frozenset(
    {TaskCompleter.GAIA, TaskCompleter.TRIGGER, None}
)
#: A closure by an event it watched, or one made before who closed a task was recorded.
_CLOSED: frozenset[TaskCompleter | None] = frozenset({TaskCompleter.TRIGGER, None})


@dataclass(frozen=True)
class Finish:
    """One completed task and who closed it."""

    doc: BriefTask
    by: TaskCompleter | None


@dataclass(frozen=True)
class CompletedWork:
    """Tasks completed in a span, newest completion first, each with who closed it."""

    finished: list[Finish] = field(default_factory=list)

    @classmethod
    def of(cls, docs: list[BriefTask]) -> "CompletedWork":
        return cls([Finish(doc, finished_by(doc)) for doc in docs])

    def since(self, moment: datetime) -> "CompletedWork":
        """Return what was completed at or after moment."""
        return CompletedWork(
            [f for f in self.finished if (done := f.doc.completed_at) and done >= moment]
        )

    def by(self, closers: frozenset[TaskCompleter | None]) -> list[BriefTask]:
        return [f.doc for f in self.finished if f.by in closers]

    @property
    def docs(self) -> list[BriefTask]:
        return [f.doc for f in self.finished]

    @property
    def gaia(self) -> list[BriefTask]:
        return self.by(frozenset({TaskCompleter.GAIA}))

    @property
    def user(self) -> list[BriefTask]:
        return self.by(frozenset({TaskCompleter.USER}))

    @property
    def closed(self) -> list[BriefTask]:
        """Closed by an event it watched, or before who closed a task was recorded."""
        return self.by(_CLOSED)


@dataclass(frozen=True)
class OpenSubjects:
    """How many open things GAIA's tracked work holds in each state, each subject once."""

    running: int = 0
    blocked: int = 0
    failed: int = 0

    @property
    def total(self) -> int:
        return self.running + self.blocked + self.failed


@dataclass
class TrackedWork:
    """GAIA's one-off tasks by state — the deterministic world the brief reports."""

    completed: list[BriefTask] = field(default_factory=list)
    running: list[BriefTask] = field(default_factory=list)
    #: Waiting on the user: mail they owe a reply, an approval, a question.
    blocked: list[BriefTask] = field(default_factory=list)
    failed: list[BriefTask] = field(default_factory=list)
    #: Every open subject by state, however many: the lists above stop at a read limit.
    open_subjects: OpenSubjects = field(default_factory=lambda: OpenSubjects())

    @property
    def is_empty(self) -> bool:
        return not (self.completed or self.running or self.blocked or self.failed)


@dataclass(frozen=True)
class OwnTodos:
    """How many open tasks of their own the user has, and how many of those are past due."""

    open: int
    overdue: int


def _by_state(
    docs: list[BriefTask],
) -> tuple[list[BriefTask], list[BriefTask], list[BriefTask]]:
    """Split GAIA's open tasks into its open work, what waits on the user, and what failed."""
    running: list[BriefTask] = []
    blocked: list[BriefTask] = []
    failed: list[BriefTask] = []
    for doc in docs:
        if doc.needs is not None or _NEEDS_USER.intersection(doc.flags):
            blocked.append(doc)
        elif doc.has_failed:
            failed.append(doc)
        else:
            running.append(doc)
    return running, blocked, failed


@dataclass(frozen=True)
class BriefReads:
    """The run's one read of the user's tasks."""

    #: Completed since the earliest moment the run looks back to, newest completion first.
    completed: CompletedWork
    #: GAIA's open one-off tasks, most recently acted on first.
    open_tracked: list[BriefTask]
    #: The user's own open tasks, most recently acted on first; a repeating one is due at its next time.
    open_own: list[BriefTask]
    #: The user's reminders still to ring, each due when it does.
    reminders: list[BriefTask] = field(default_factory=list)

    def tracked_work(self, since: datetime) -> TrackedWork:
        """Return GAIA's one-off tasks: completed since the cutoff, plus every open one by state."""
        completed = [
            f.doc
            for f in self.completed.since(since).finished
            if f.doc.is_gaia and f.by in _REPORTED_CLOSERS
        ]
        # Every open one counts toward the totals; the brief reports on the newest.
        running, blocked, failed = _by_state(self.open_tracked[:_TRACKED_WORK_LIMIT])
        whole = _by_state(self.open_tracked)
        return TrackedWork(
            completed=completed,
            running=running,
            blocked=blocked,
            failed=failed,
            open_subjects=OpenSubjects(*(len({subject_key(d) for d in docs}) for docs in whole)),
        )

    def own_todos(self, clock: UserClock) -> OwnTodos:
        """Count the user's own open tasks, and those due before today began on their clock."""
        today = clock.day_start()
        overdue = [d for d in self.open_own if (due := d.due_at) and due < today]
        return OwnTodos(open=len(self.open_own), overdue=len(overdue))


async def read_work(user_id: str, since: datetime) -> BriefReads:
    """Read what the run reports of the user's work, once: completed since since, and everything open."""
    done = await task_repository.list_done(user_id, limit=_DONE_LIMIT, since=since)
    still_open = await task_repository.list_open(user_id, limit=_OPEN_LIMIT)
    facts = await _facts_of(user_id, [*done, *still_open])
    now = datetime.now(UTC)
    todo = sorted(
        (t for t in still_open if _is_open_now(t, now)), key=lambda t: t.activity_at, reverse=True
    )
    mine = [t for t in todo if t.assignee is TaskAssignee.USER]
    return BriefReads(
        completed=CompletedWork.of(
            [facts.of(t) for t in done if not (t.is_reminder and t.completed_by is None)]
        ),
        open_tracked=[
            facts.of(t)
            for t in todo
            if t.assignee is TaskAssignee.GAIA and facts.is_one_off(t) and not _stands_open(t)
        ],
        open_own=[facts.of(t) for t in mine if not t.is_reminder],
        reminders=[facts.of(t) for t in mine if t.is_reminder and t.reminded_at is None],
    )


def _is_open_now(task: TaskDocument, now: datetime) -> bool:
    """Whether a task is still to be done: not one the user switched off, nor one ticked for today."""
    if task.paused_at is not None and task.pause_reason is None:
        return False
    return task.done_until is None or task.done_until <= now


def _stands_open(task: TaskDocument) -> bool:
    """Whether a task is never finished, so the brief reports what it found instead of it."""
    return task.system_key is not None or (
        task.external_ref_source is not None and task.external_ref_source.stands_open
    )


@dataclass(frozen=True)
class _Facts:
    """What the tasks' own rows do not say, by task id."""

    triggers: Mapping[str, list[TaskTriggerDocument]]
    runs: Mapping[str, LatestRun]
    asks: Mapping[str, TaskAsk]
    canvases: Mapping[str, str]

    def is_one_off(self, task: TaskDocument) -> bool:
        """Whether it ends: neither a repeat, nor one only ever started by hand."""
        triggers = self.triggers.get(task.id, [])
        return not is_repeating(triggers) and (bool(triggers) or task.id not in self.runs)

    def of(self, task: TaskDocument) -> BriefTask:
        triggers = self.triggers.get(task.id, [])
        next_at = min((t.next_fire_at for t in triggers if t.next_fire_at), default=None)
        run, ask = self.runs.get(task.id), self.asks.get(task.id)
        is_gaia = task.assignee is TaskAssignee.GAIA
        return BriefTask(
            id=task.id,
            title=task.title,
            details=None if is_gaia else task.body,
            is_gaia=is_gaia,
            parent_id=task.parent_id,
            ref=ExternalRef(source=task.external_ref_source, id=task.external_ref_id)
            if task.external_ref_source is not None and task.external_ref_id is not None
            else None,
            flags=frozenset(task.flags),
            needs=ask.kind if ask is not None else None,
            question=ask.prompt if ask is not None and ask.kind is TaskNeed.QUESTION else None,
            has_failed=run is not None and run.status == "failed" and next_at is None,
            waiting_on=task.waiting_on,
            pause_reason=task.pause_reason,
            next_at=next_at,
            due_at=_due(task) or (None if is_gaia else next_at),
            completed_at=task.completed_at,
            completed_by=task.completed_by,
            created_at=task.created_at,
            activity_at=task.activity_at,
            canvas=self.canvases.get(task.id),
        )


async def _facts_of(user_id: str, tasks: list[TaskDocument]) -> _Facts:
    ids = [task.id for task in tasks]
    return _Facts(
        triggers=await task_trigger_repository.for_tasks(user_id, ids),
        runs=await task_run_repository.latest(user_id, ids),
        asks=await asks_of(user_id),
        canvases=await task_repository.notes_of(ids, TaskDocumentKind.CANVAS),
    )


def _due(task: TaskDocument) -> datetime | None:
    """Return when a task is due; a date with no time is due as that day begins."""
    if task.due_at is not None or task.due_on is None:
        return task.due_at
    return start_of(task.due_on, task.due_timezone or Timezone.utc().value)


def count_week(
    clock: UserClock, completed: CompletedWork, ahead: list[BriefingEvent]
) -> BriefingWeek:
    """Count this week's completions by owner and day, beside the week ahead's first events."""
    week = clock.whole_week()
    days = {on: BriefingWeekDay(you=0, gaia=0) for on in week.dates}
    for finish in completed.finished:
        if finish.by not in (TaskCompleter.GAIA, TaskCompleter.USER):
            continue
        if finish.doc.completed_at is None:
            continue
        on = week.day_of(finish.doc.completed_at)
        if on is None:
            continue
        if finish.by is TaskCompleter.GAIA:
            days[on].gaia += 1
        else:
            days[on].you += 1
    return BriefingWeek(days=list(days.values()), ahead=ahead[:WEEK_LIST_LIMIT])
