"""Jobs suite: the work GAIA repeats on its own, run once each and judged by what it left behind.

A case is one followed email thread in a simulated mailbox, the task that follows it with its
notes, and what woke it. The run goes in at the worker's own entry point, so everything around the
model is real: the schedule, the approval gate, delivery and Postgres. Checks read the result (the
task's state, the draft in Gmail, whether the user was told) and never how it was reached, because
the point of this suite is to compare builds that reach it differently.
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
from scripts.evals.core.fake_gmail import Draft, Mailbox, fill_mailbox, mailbox_of
from scripts.evals.core.mail_search import Letter
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import Suite, register_suite
from scripts.evals.core.types import Case, CaseRun
from scripts.evals.suites import capability
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context

if TYPE_CHECKING:
    from app.models.trigger_subscription_models import TriggerOrigin

# Every other app import waits until a case runs, as in the capability suite: importing the app at
# registration would cache settings and providers from before the run's own environment.

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "jobs"
CASE_TIMEOUT_S = 420

ME = "me"
MY_ADDRESS = "Sam Keller <user@gaia.local>"
DONE = "done"
#: What execute_tracked_todo returns for a run that reached its end, a question included.
RAN = "success"
_AGO = re.compile(r"(\d+)([mhd])")
_AGO_UNITS = {"m": "minutes", "h": "hours", "d": "days"}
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
        #: The mailbox's drafts as the run finds them.
        self._drafts: list[Draft] = []

    async def run(self) -> ThreadResult:
        from app.workers.tasks.tracked_todo_tasks import execute_tracked_todo

        user = await capability.mint_paying_user("Sam Keller")
        self._fill_mailbox(user.id)
        todo_id = await self._follow(user.id)
        outcome = (await execute_tracked_todo({}, todo_id, self._origin())).split(":")[0]
        if outcome != RAN:
            # The worker reports its own failure as a retry; judged, a run that did nothing passes.
            raise RuntimeError(f"the run did not finish: {outcome}")
        return await self._read_back(user.id, todo_id, outcome)

    def _fill_mailbox(self, user_id: str) -> None:
        box = Mailbox(
            [
                Letter(
                    id=f"{self._thread_id[:12]}{index:04x}",
                    thread_id=self._thread_id,
                    sender=MY_ADDRESS if mail.mine else mail.sender,
                    to=self._other_side() if mail.mine else MY_ADDRESS,
                    subject=mail.subject,
                    body=mail.body,
                    at=moment(mail.ago, self._now),
                    labels={"SENT"} if mail.mine else {"INBOX", "UNREAD"},
                )
                for index, mail in enumerate(self._case.mail)
            ]
        )
        if (draft := self._case.draft) is not None:
            box.drafts.append(
                Draft(
                    id=draft.id,
                    to=[draft.to],
                    subject=draft.subject,
                    body=draft.body,
                    thread_id=self._thread_id,
                    at=moment(draft.ago, self._now),
                )
            )
        self._drafts = deepcopy(box.drafts)
        fill_mailbox(user_id, box)

    def _other_side(self) -> str:
        theirs = next((m.sender for m in self._case.mail if not m.mine), None)
        if theirs is not None:
            return theirs
        name = self._case.mail[0].body.split(",")[0].removeprefix("Hi ").strip()
        return f"{name} <{name.lower()}@example.org>"

    async def _follow(self, user_id: str) -> str:
        """Open the task as the desk does, its first notes written, then let its next check come due."""
        from app.constants.todos import WaitingOn
        from app.db.repositories.todos import todo_repository
        from app.models.todo_models import ExternalRef, ExternalRefSource, TodoUpdate
        from app.services.tracked_todo_service import TrackedTodoService

        first = self._case.mail[0]
        created = await TrackedTodoService.create_tracked_todo(
            user_id,
            f"{self._other_side().split(' <')[0]} · {first.subject}",
            labels=[self._case.state],
            initial_canvas=f"## Current State\n{self._case.notes}\n",
            external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=self._thread_id),
            schedule=TodoUpdate(
                waiting_on=WaitingOn.EVENT, scheduled_at=self._now + timedelta(days=1)
            ),
            done_when=["Nobody on the thread owes anything"],
        )
        await todo_repository.update(
            created.todo.id, user_id=user_id, update=TodoUpdate(scheduled_at=self._now)
        )
        return created.todo.id

    def _origin(self) -> TriggerOrigin | None:
        from app.constants.triggers import (
            GMAIL_EMAIL_SENT_TRIGGER_NAME,
            GMAIL_NEW_MESSAGE_TRIGGER_NAME,
        )
        from app.models.trigger_subscription_models import TriggerOrigin

        if self._case.woken_by == "schedule":
            return None
        newest = self._case.mail[-1]
        return TriggerOrigin(
            subscription_id=f"sub_{uuid.uuid4().hex[:12]}",
            trigger_name=(
                GMAIL_EMAIL_SENT_TRIGGER_NAME if newest.mine else GMAIL_NEW_MESSAGE_TRIGGER_NAME
            ),
            payload={
                "thread_id": self._thread_id,
                "message_id": f"{self._thread_id[:12]}{len(self._case.mail) - 1:04x}",
                "sender": MY_ADDRESS if newest.mine else newest.sender,
                "subject": newest.subject,
                "message_text": newest.body,
            },
        )

    async def _read_back(self, user_id: str, todo_id: str, outcome: str) -> ThreadResult:
        from app.constants.todos import (
            ACTION_NEEDED_LABEL,
            NEEDS_REPLY_LABEL,
            WAITING_FOR_REPLY_LABEL,
        )
        from app.db.repositories.notifications import notification_repository
        from app.db.repositories.todos import todo_repository
        from app.models.wait_models import WaiterKind
        from app.services.question_service import open_question_of

        todo = await todo_repository.get_by_id(todo_id)
        if todo is None:
            raise RuntimeError(f"the run deleted its own task {todo_id}")
        states = {NEEDS_REPLY_LABEL, WAITING_FOR_REPLY_LABEL, ACTION_NEEDED_LABEL}
        labelled = next((label for label in todo.labels if label in states), "none")
        mailbox = mailbox_of(user_id)
        told = [
            str(record.original_request.message or record.original_request.content.title)
            for record in await notification_repository.list_for_user(user_id)
        ]
        question = await open_question_of(user_id, WaiterKind.TODO, todo_id)
        return ThreadResult(
            outcome=outcome,
            state=DONE if todo.completed else labelled,
            drafts=[draft.body for draft in mailbox.drafts],
            draft_untouched=bool(self._drafts) and mailbox.drafts == self._drafts,
            sent=len(mailbox.sent),
            told=[*told, *([question.subject_name] if question else [])],
            next_look_days=(
                round((todo.scheduled_at - self._now) / timedelta(days=1), 1)
                if todo.scheduled_at
                else None
            ),
            log=(todo.activity_content or "")[-1500:],
        )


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
