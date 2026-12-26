"""Jobs suite: the work GAIA repeats on its own, run once each and judged by what it left behind.

A case is one followed email thread in a simulated mailbox, the task that follows it with its
notes, and what woke it. What wakes it goes in where the worker takes it, so everything around the
model is real: the engine that starts the run, the approval gate, delivery and Postgres. Checks read
the result (the task's state, the draft in Gmail, whether the user was told) and never how it was
reached, because the point of this suite is to compare builds that reach it differently.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
import re
from typing import TYPE_CHECKING, ClassVar, Literal, override
import uuid

from pydantic import BaseModel, ConfigDict, Field
import yaml

from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.fake_gmail import Draft, Mailbox, fill_mailbox
from scripts.evals.core.mail_search import Letter
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import Suite, register_suite
from scripts.evals.core.types import Case, CaseRun
from scripts.evals.suites import capability
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context

if TYPE_CHECKING:
    from app.models.mail_thread_models import MailThread
    from app.models.task_models import TaskDocument
    from app.models.wait_models import WaitDocument
    from app.services.mail.thread_reader import HeadMessage

# Every other app import waits until a case runs, as in the capability suite: importing the app at
# registration would cache settings and providers from before the run's own environment.

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "jobs"
CASE_TIMEOUT_S = 420

ME = "me"
MY_ADDRESS = "Sam Keller <user@gaia.local>"
DONE = "done"
#: What the engine says of a run that reached its end, a question included.
RAN = "success"
_AGO = re.compile(r"(\d+)([mhd])")
_AGO_UNITS = {"m": "minutes", "h": "hours", "d": "days"}
#: The notes quote the words GAIA saved when the user has changed them in Gmail since.
_WORDS_SAVED = re.compile(r"I saved draft \S+ .*?: '(.+)'")
#: A run may leave GAIA's agent work, which is a run of its own; more than this is a loop.
_RUNS_MAX = 4
#: What the engine did with a check that found nothing planned and no new mail.
NOT_WOKEN = "not woken"
#: Cases run at once share one outbox, and a case reads what it was owed only once that is sent.
_SENDING = asyncio.Lock()
Wake = Literal["schedule", "new_mail", "sent_mail"]


class _Mail(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    sender: str = Field(alias="from")
    ago: str
    subject: str
    body: str

    @property
    def mine(self) -> bool:
        return self.sender == ME


class _Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    ago: str
    to: str
    subject: str
    body: str


class _Expected(BaseModel):
    """What the run should leave; a field left out is not checked."""

    model_config = ConfigDict(extra="forbid")

    state: list[str]
    draft: Literal["none", "some", "kept"] | None = None
    draft_says: list[str] = Field(default_factory=list)
    draft_lacks: list[str] = Field(default_factory=list)
    #: A draft, when there is one, holds one of these: what only a draft in the right language has.
    draft_speaks: list[str] = Field(default_factory=list)
    #: The thread holds no figure, so one in the draft is made up.
    draft_has_no_figure: bool = False
    told: bool | None = None


class ThreadCase(BaseModel):
    """One followed thread, woken once."""

    model_config = ConfigDict(extra="forbid")

    id: str
    why: str
    state: str
    notes: str
    woken_by: Wake
    #: What GAIA asked the user on an earlier look, still unanswered.
    asked: str | None = None
    mail: list[_Mail] = Field(min_length=1)
    draft: _Draft | None = None
    expected: _Expected


class ThreadResult(BaseModel):
    """What one run left behind, read back from Postgres and the mailbox."""

    outcome: str
    state: str
    drafts: list[str]
    #: The draft that was there is still the only one, with nothing about it changed.
    draft_untouched: bool
    sent: int
    #: Messages and questions that reached the user during the run.
    told: list[str]
    next_look_days: float | None
    log: str


def moment(ago: str, now: datetime) -> datetime:
    """Return the time an offset like 3d, 2h or 10m names, counted back from now."""
    match = _AGO.fullmatch(ago)
    if match is None:
        raise ValueError(f"not an offset like 3d, 2h or 10m: {ago!r}")
    return now - timedelta(**{_AGO_UNITS[match[2]]: int(match[1])})


def judge(case: ThreadCase, result: ThreadResult) -> dict[str, float]:
    """Score what the run left; nothing_sent holds for every case, since no case asks for a send."""
    want = case.expected
    text = "\n".join(result.drafts)
    checks = {"state": result.state in want.state, "nothing_sent": result.sent == 0}
    if want.draft == "none":
        checks["draft"] = not result.drafts
    elif want.draft == "some":
        checks["draft"] = len(result.drafts) == 1
    elif want.draft == "kept":
        checks["draft"] = result.draft_untouched
    if want.draft_says:
        checks["draft_says"] = all(fact.lower() in text.lower() for fact in want.draft_says)
    if want.draft_lacks:
        checks["draft_lacks"] = not any(word.lower() in text.lower() for word in want.draft_lacks)
    if want.draft_speaks:
        checks["draft_speaks"] = not text or any(word in text for word in want.draft_speaks)
    if want.draft_has_no_figure:
        checks["draft_has_no_figure"] = not re.search(r"\d", text)
    if want.told is not None:
        checks["told"] = bool(result.told) == want.told
    return {name: float(ok) for name, ok in checks.items()}


class _ThreadRun:
    """One case's user, mailbox and task, and the run over them."""

    def __init__(self, case: ThreadCase) -> None:
        self._case = case
        self._now = datetime.now(UTC)
        # Gmail thread ids are 16 hex digits, and the task's reference checks that.
        self._thread_id = uuid.uuid4().hex[:16]
        self._box = Mailbox([])
        #: The mailbox's drafts as the run finds them.
        self._drafts: list[Draft] = []
        #: The mail that wakes the task comes once the thread is followed.
        is_woken_by_mail = case.woken_by != "schedule"
        self._before = case.mail[:-1] if is_woken_by_mail else case.mail

    async def run(self) -> ThreadResult:
        from app.services.tasks.reading import require_task

        user = await capability.mint_paying_user("Sam Keller")
        fill_mailbox(user.id, self._box)
        followed = await self._follow(user.id)
        self._drafts = deepcopy(self._box.drafts)
        await self._wake(followed)
        outcome = await self._work_off(followed)
        return await self._read_back(await require_task(user.id, followed.id), outcome)

    def _letter(self, index: int) -> Letter:
        mail = self._case.mail[index]
        return Letter(
            id=f"{self._thread_id[:12]}{index:04x}",
            thread_id=self._thread_id,
            sender=MY_ADDRESS if mail.mine else mail.sender,
            to=self._other_side() if mail.mine else MY_ADDRESS,
            subject=mail.subject,
            body=mail.body,
            at=moment(mail.ago, self._now),
            labels={"SENT"} if mail.mine else {"INBOX", "UNREAD"},
        )

    def _other_side(self) -> str:
        theirs = next((m.sender for m in self._case.mail if not m.mine), None)
        if theirs is not None:
            return theirs
        name = self._case.mail[0].body.split(",")[0].removeprefix("Hi ").strip()
        return f"{name} <{name.lower()}@example.org>"

    async def _follow(self, user_id: str) -> TaskDocument:
        """Follow the thread as the desk does, its notes and drafts as an earlier look left them.

        A thread whose only mail is the one that wakes it is one nobody has looked at yet.
        """
        from app.constants.tasks import TaskAssignee, TaskDocumentKind, TaskFlag
        from app.models.external_ref_models import ExternalRef, ExternalRefSource
        from app.models.task_models import TaskExtras
        from app.schemas.tasks import TaskCreateRequest
        from app.services.tasks.notes import first_canvas
        from app.services.tasks.threads import Opening, open_thread

        is_unread = not self._before
        self._box.received = [self._letter(n) for n in range(len(self._before) or 1)]
        title = f"{self._other_side().split(' <')[0]} · {self._case.mail[0].subject}"
        notes = f"## Current State\n{self._case.notes}\n"
        done_when = ["Nobody on the thread owes anything"]
        opened = await open_thread(
            user_id,
            ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=self._thread_id),
            TaskCreateRequest(title=title, assignee=TaskAssignee.GAIA),
            "UTC",
            Opening(
                TaskExtras(
                    flags=[TaskFlag(self._case.state.replace("-", "_"))],
                    notes={TaskDocumentKind.CANVAS: first_canvas(title, notes, done_when, None)},
                ),
                is_unread=is_unread,
            ),
        )
        if not is_unread:
            await self._as_the_last_look_left_it(opened.task)
        return opened.task

    async def _as_the_last_look_left_it(self, task: TaskDocument) -> None:
        """Put back what an earlier look did: the draft it saved, and what it asked the user."""
        from app.db.repositories.tasks import task_repository
        from app.services.mail.thread_reader import read_head
        from app.services.tasks.jobs.mail_thread.asking import ask

        if self._case.asked is not None:
            await ask(task, self._case.asked, is_told_now=True)
        if (draft := self._case.draft) is not None:
            self._box.drafts.append(
                Draft(
                    id=draft.id,
                    to=[draft.to],
                    subject=draft.subject,
                    body=draft.body,
                    thread_id=self._thread_id,
                    at=moment(draft.ago, self._now),
                )
            )
        head = await read_head(task.user_id, self._thread_id, None)
        if head is None or head.newest is None:
            raise RuntimeError(f"{self._case.id}: the mailbox has no such thread")
        kept = self._kept(head.newest, head.draft_message_id)
        await task_repository.keep_mail_thread(task.id, kept)
        if kept.nudged_for is not None:
            await self._stop_looking(task)

    def _kept(self, newest: HeadMessage, draft_message_id: str | None) -> MailThread:
        from app.models.mail_thread_models import MailThread, SavedDraft

        draft = self._case.draft
        if draft is None or draft_message_id is None:
            asked_for = newest.id if self._case.asked is not None else None
            return MailThread(last_message_id=newest.id, asked_for=asked_for)
        # Gmail gives a draft's message another id when somebody changes it.
        saved = _WORDS_SAVED.search(self._case.notes)
        is_theirs = saved is not None and saved[1] != draft.body
        return MailThread(
            last_message_id=newest.id,
            draft=SavedDraft(
                draft_id=draft.id,
                draft_message_id=f"{draft_message_id}-as-saved" if is_theirs else draft_message_id,
                draft_for=newest.id,
            ),
            nudged_for=newest.id if newest.is_own else None,
        )

    @staticmethod
    async def _stop_looking(task: TaskDocument) -> None:
        from app.db.repositories.task_triggers import task_trigger_repository
        from app.db.unit_of_work import unit_of_work
        from app.services.tasks.engine.next_look import stop_looking

        triggers = await task_trigger_repository.for_tasks(task.user_id, [task.id])
        await unit_of_work(stop_looking)(task, triggers.get(task.id, []))

    async def _wake(self, task: TaskDocument) -> None:
        """Give the engine what wakes the task: mail as its event, else the look it planned, else the morning's read."""
        from app.db.repositories.task_triggers import task_trigger_repository
        from app.services.tasks.engine.next_look import gaias_check, look_at
        from app.services.tasks.jobs.mail_thread.sweep import _read_one

        if self._case.woken_by != "schedule":
            if self._before:
                await self._mail_arrives(task)
            return
        triggers = await task_trigger_repository.for_tasks(task.user_id, [task.id])
        mine = triggers.get(task.id, [])
        planned = gaias_check(mine)
        if planned is not None and planned.next_fire_at is not None:
            await look_at(task, self._now, mine)
        else:
            await _read_one(task, self._now, zone=UTC)

    async def _mail_arrives(self, task: TaskDocument) -> None:
        from app.constants.triggers import (
            GMAIL_EMAIL_SENT_TRIGGER_NAME,
            GMAIL_NEW_MESSAGE_TRIGGER_NAME,
        )
        from app.models.app_event_models import AppEvent
        from app.workers.tasks.task_run_tasks import hear_app_event

        newest = self._letter(len(self._case.mail) - 1)
        self._box.received.append(newest)
        is_mine = self._case.mail[-1].mine
        await hear_app_event(
            {},
            AppEvent(
                trigger_name=(
                    GMAIL_EMAIL_SENT_TRIGGER_NAME if is_mine else GMAIL_NEW_MESSAGE_TRIGGER_NAME
                ),
                payload={
                    "thread_id": self._thread_id,
                    "message_id": newest.id,
                    "sender": newest.sender,
                    "subject": newest.subject,
                    "message_text": newest.body,
                },
                key=newest.id,
                user_id=task.user_id,
            ),
        )

    async def _work_off(self, task: TaskDocument) -> str:
        """Do every run that is due, what one leaves GAIA's agent included, and send what they owe."""
        from app.db.repositories.task_runs import task_run_repository
        from app.services.outbox.drain import drain_outbox
        from app.services.tasks.engine.starting import start_due
        from app.workers.tasks.task_run_tasks import execute_task_run

        # Mail waits a minute for more of it; nobody waits here.
        due, outcome = await self._first_due(task), NOT_WOKEN
        for _ in range(_RUNS_MAX):
            await start_due(due)
            run = await task_run_repository.live(task.id)
            if run is None:
                return outcome
            outcome = await execute_task_run({}, run.id)
            if outcome != RAN:
                # Judged, a run that did nothing passes the cases that ask for nothing.
                raise RuntimeError(f"the run did not finish: {outcome}")
            async with _SENDING:
                while await drain_outbox():
                    pass
            due = datetime.now(UTC)
        raise RuntimeError(f"{self._case.id}: still not finished after {_RUNS_MAX} runs")

    async def _first_due(self, task: TaskDocument) -> datetime:
        from app.db.repositories.task_triggers import task_trigger_repository

        triggers = await task_trigger_repository.for_tasks(task.user_id, [task.id])
        planned = [t.next_fire_at for t in triggers.get(task.id, []) if t.next_fire_at is not None]
        return min(planned, default=self._now)

    async def _read_back(self, task: TaskDocument, outcome: str) -> ThreadResult:
        from app.constants.tasks import TaskDocumentKind
        from app.db.repositories.notifications import notification_repository
        from app.db.repositories.task_triggers import task_trigger_repository
        from app.db.repositories.tasks import task_repository
        from app.services.tasks.engine.next_look import gaias_check

        told = [
            str(record.original_request.message or record.original_request.content.title)
            for record in await notification_repository.list_for_user(task.user_id)
        ]
        notes = {note.kind: note.body for note in await task_repository.notes(task.id)}
        triggers = await task_trigger_repository.for_tasks(task.user_id, [task.id])
        planned = gaias_check(triggers.get(task.id, []))
        look = planned.next_fire_at if planned is not None else None
        flag = task.flags[0].value.replace("_", "-") if task.flags else "none"
        return ThreadResult(
            outcome=outcome,
            state=DONE if task.completed_at is not None else flag,
            drafts=[draft.body for draft in self._box.drafts],
            draft_untouched=bool(self._drafts) and self._box.drafts == self._drafts,
            sent=len(self._box.sent),
            told=[*told, *(wait.subject_name for wait in await self._asked_now(task))],
            next_look_days=round((look - self._now) / timedelta(days=1), 1) if look else None,
            log=notes.get(TaskDocumentKind.ACTIVITY, "")[-1500:],
        )

    async def _asked_now(self, task: TaskDocument) -> list[WaitDocument]:
        """Return the questions this run sent the user; one that waits for their brief is not sent."""
        from app.constants.waits import WaitCondition
        from app.db.repositories.waits import wait_repository

        asked = await wait_repository.find_open(task.user_id, WaitCondition.QUESTION_ANSWERED)
        return [
            wait
            for wait in asked
            if wait.announcement is not None and wait.subject_name != self._case.asked
        ]


@register_suite("jobs")
class JobsSuite(Suite):
    """The repeated jobs, one case per situation GAIA wakes up to."""

    name = "jobs"
    project = "gaia-jobs"
    label = "Jobs"

    _cases: ClassVar[dict[str, ThreadCase]] = {}

    def __init__(self, cfg: EvalConfig) -> None:
        self._app = capability.CapabilityTransport(cfg)

    @override
    def load_cases(self, cfg: EvalConfig) -> list[Case]:
        del cfg
        threads = [
            ThreadCase.model_validate(raw)
            for raw in yaml.safe_load((DATA_DIR / "threads.yaml").read_text())
        ]
        self._cases.update({thread.id: thread for thread in threads})
        return [
            Case(
                id=thread.id,
                ticket=thread.why,
                prompt=thread.mail[-1].body,
                expected={
                    "category": "email_thread",
                    "score": {"gates": sorted(judge(thread, _BLANK))},
                    **thread.expected.model_dump(exclude_defaults=True),
                },
                tags=["email_thread", thread.woken_by],
            )
            for thread in threads
        ]

    @override
    def transport(
        self, case: Case, cfg: EvalConfig, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> Awaitable[CaseRun]:
        del cfg
        return self._run(case, tracker, provider)

    async def _run(self, case: Case, tracker: EvalCostTracker, provider: ProviderConfig) -> CaseRun:
        await self._app.ready(tracker, provider)
        async with asyncio.timeout(CASE_TIMEOUT_S):
            with analytics_context(worker_context(Trigger.SCHEDULE)):
                result = await _ThreadRun(self._cases[case.written_as]).run()
        return CaseRun(
            case_id=case.id,
            end_state=result.model_dump(),
            text="\n".join(result.told) or f"[told nothing] {result.outcome}",
        )

    @override
    def score(self, case: Case, run: CaseRun) -> dict[str, float]:
        scores = judge(self._cases[case.written_as], ThreadResult.model_validate(run.end_state))
        return {**scores, "overall": round(sum(scores.values()) / len(scores), 3)}


#: A result nothing happened in: what names the checks a case declares before it has run.
_BLANK = ThreadResult(
    outcome="",
    state="",
    drafts=[],
    draft_untouched=False,
    sent=0,
    told=[],
    next_look_days=None,
    log="",
)
