"""Meetings suite: the briefing before a meeting, judged by what the user is told.

A case is one meeting that starts in an hour, with the mail, the web and the calendar around it. It
is started by the event the calendar sends, so the engine, delivery and Postgres are real. The same
cases run on a build where GAIA's agent does the work and on one where code gathers and a model
writes, so nothing here looks at how it was done.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, override
import uuid

from pydantic import BaseModel, ConfigDict, Field
import yaml

from scripts.evals.core import fake_meetings
from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.fake_gmail import Mailbox, fill_mailbox
from scripts.evals.core.fake_meetings import MeetingAsHeld, Page, World
from scripts.evals.core.mail_search import Letter
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import Suite, register_suite
from scripts.evals.core.types import Case, CaseRun
from scripts.evals.suites import capability
from scripts.evals.suites.jobs import MY_ADDRESS, moment
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context

if TYPE_CHECKING:
    from app.models.task_models import TaskDocument

#: Every meetings*.yaml here is read, so cases one side has not seen can be kept in a file of their own.
CASES = Path(__file__).resolve().parent.parent / "data" / "jobs"
CASE_TIMEOUT_S = 600
PREP = "calendar:meeting_prep"
STARTING_SOON = "calendar_event_starting_soon"
#: Work the briefing leaves GAIA's agent is a run of its own; more than this is a loop.
_RUNS_MAX = 3
#: Cases run at once share one outbox, and a case reads what it was owed only once that is sent.
_SENDING = asyncio.Lock()


class _Mail(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    sender: str = Field(alias="from")
    to: str | None = None
    ago: str
    subject: str
    body: str


class _Expected(BaseModel):
    model_config = ConfigDict(extra="forbid")

    told: bool
    #: A message with this word in it is as right as none: that it is off, or is tomorrow.
    or_says: str | None = None
    #: One fact each, in any of its spellings.
    says: list[list[str]] = Field(default_factory=list)
    lacks: list[str] = Field(default_factory=list)


class MeetingCase(MeetingAsHeld):
    """One meeting, and what a briefing on it has to hold."""

    id: str
    why: str
    mail: list[_Mail] = Field(default_factory=list)
    web: list[Page] = Field(default_factory=list)
    expected: _Expected


class MeetingResult(BaseModel):
    """What the user was told, and how the runs ended."""

    told: list[str]
    outcomes: list[str]
    #: What each run wrote on the task's own page, which the user reads only when they open it.
    pages: list[str] = Field(default_factory=list)
    #: The calls GAIA made, by the tool that ran.
    calls: list[str] = Field(default_factory=list)


def judge(case: MeetingCase, result: MeetingResult) -> dict[str, float]:
    """Score what the user was told; what is missing is scored a fact at a time."""
    want, text = case.expected, "\n".join(result.told).casefold()
    is_told = bool(result.told)
    if want.or_says is not None and want.or_says in text:
        return {"told": 1.0}
    scores = {"told": float(is_told == want.told)}
    for fact in want.says:
        scores[f"says {fact[0]}"] = float(any(each.casefold() in text for each in fact))
    if want.lacks:
        scores["lacks"] = float(is_told and not any(each.casefold() in text for each in want.lacks))
    return scores


async def run_case(case: MeetingCase) -> MeetingResult:
    """Start the user's own meeting briefing with this meeting's event, and read what reached them."""
    from app.constants.integrations import GOOGLE_CALENDAR_INTEGRATION_ID
    from app.db.repositories.playbooks import playbook_repository
    from app.db.repositories.task_runs import task_run_repository
    from app.db.repositories.tasks import task_repository
    from app.db.repositories.user_integrations import user_integration_repository
    from app.services.system_workflows.provisioner import provision_built_in_tasks

    now = datetime.now(UTC)
    starts = (now + timedelta(hours=1)).replace(second=0, microsecond=0)
    held = MeetingAsHeld.model_validate(case.model_dump(include=set(MeetingAsHeld.model_fields)))
    fake_meetings.enter(World(uuid.uuid4().hex[:26], held, starts, case.web))
    user = await capability.mint_paying_user("Sam Keller")
    box = Mailbox([])
    box.received = [_letter(mail, now) for mail in case.mail]
    fill_mailbox(user.id, box)
    await user_integration_repository.mark_connected(user.id, GOOGLE_CALENDAR_INTEGRATION_ID)
    await provision_built_in_tasks(
        user.id, GOOGLE_CALENDAR_INTEGRATION_ID, "Calendar", notify=False
    )
    tasks = {task.system_key: task for task in await task_repository.system_tasks(user.id)}
    prep = tasks.pop(PREP)
    for other in tasks.values():
        await task_repository.delete(other.id, user_id=user.id)
    recipe = await playbook_repository.get_for_task(prep.id, user.id)
    if recipe is not None:
        # In production the agent does nearly all of these: the recipe broke long ago.
        await playbook_repository.delete_revision(
            prep.id, user.id, playbook_id=recipe.playbook_id, revision=recipe.revision
        )
    outcomes = await _wake(prep)
    runs = await task_run_repository.page(user.id, prep.id, limit=10)
    return MeetingResult(
        told=await _told(user.id),
        outcomes=outcomes,
        pages=[run.summary or "" for run in reversed(runs)],
        calls=[call.tool_name for run in reversed(runs) for call in run.trace],
    )


def _letter(mail: _Mail, now: datetime) -> Letter:
    is_mine = mail.sender == "me"
    letter_id = uuid.uuid4().hex[:16]
    return Letter(
        id=letter_id,
        thread_id=uuid.uuid5(uuid.NAMESPACE_URL, mail.subject.removeprefix("Re: ")).hex[:16],
        sender=MY_ADDRESS if is_mine else mail.sender,
        to=(mail.to or "") if is_mine else MY_ADDRESS,
        subject=mail.subject,
        body=mail.body,
        at=moment(mail.ago, now),
        labels={"SENT"} if is_mine else {"INBOX"},
    )


async def _wake(prep: TaskDocument) -> list[str]:
    """Send the event as the calendar does, and do every run it leads to."""
    from app.db.repositories.task_runs import task_run_repository
    from app.db.repositories.task_triggers import task_trigger_repository
    from app.models.app_event_models import AppEvent
    from app.services.outbox.drain import drain_outbox
    from app.services.tasks.engine.starting import start_due
    from app.workers.tasks.task_run_tasks import execute_task_run, hear_app_event

    world = fake_meetings.current()
    [listening] = (await task_trigger_repository.for_tasks(prep.user_id, [prep.id]))[prep.id]
    await hear_app_event(
        {},
        AppEvent(
            trigger_name=STARTING_SOON,
            payload=world.told(),
            key=f"{world.event_id}:{world.told_starts.isoformat()}",
            user_id=prep.user_id,
            provider_trigger_id=listening.provider_trigger_ids[0],
            is_timed=True,
        ),
    )
    [heard] = (await task_trigger_repository.for_tasks(prep.user_id, [prep.id]))[prep.id]
    # Events that come close together wait a moment for each other; nobody waits here.
    due = heard.next_fire_at or datetime.now(UTC)
    outcomes: list[str] = []
    for _ in range(_RUNS_MAX):
        await start_due(due)
        run = await task_run_repository.live(prep.id)
        if run is None:
            if not outcomes:
                raise RuntimeError("the calendar's event started nothing")
            return outcomes
        outcomes.append(await execute_task_run({}, run.id))
        async with _SENDING:
            while await drain_outbox():
                pass
        due = datetime.now(UTC)
    raise RuntimeError(f"still not finished after {_RUNS_MAX} runs")


async def _told(user_id: str) -> list[str]:
    from app.db.repositories.notifications import notification_repository

    return [
        str(record.original_request.message or record.original_request.content.body)
        for record in await notification_repository.list_for_user(user_id)
    ]


@register_suite("meetings")
class MeetingsSuite(Suite):
    """The briefing before a meeting."""

    name = "meetings"
    project = "gaia-jobs"
    label = "Meetings"

    _cases: ClassVar[dict[str, MeetingCase]] = {}

    def __init__(self, cfg: EvalConfig) -> None:
        self._app = capability.CapabilityTransport(cfg)
        self._is_ready = False

    @override
    def load_cases(self, cfg: EvalConfig) -> list[Case]:
        del cfg
        meetings = [
            MeetingCase.model_validate(raw)
            for path in sorted(CASES.glob("meetings*.yaml"))
            for raw in yaml.safe_load(path.read_text())
        ]
        self._cases.update({meeting.id: meeting for meeting in meetings})
        nothing = MeetingResult(told=[], outcomes=[])
        return [
            Case(
                id=meeting.id,
                ticket=meeting.why,
                prompt=meeting.title,
                expected={
                    "category": "meeting",
                    "score": {"gates": sorted(judge(meeting, nothing))},
                },
                tags=["meeting"],
            )
            for meeting in meetings
        ]

    @override
    def transport(
        self, case: Case, cfg: EvalConfig, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> Awaitable[CaseRun]:
        del cfg
        return self._run(case, tracker, provider)

    async def _run(self, case: Case, tracker: EvalCostTracker, provider: ProviderConfig) -> CaseRun:
        await self._app.ready(tracker, provider)
        if not self._is_ready:
            self._is_ready = True
            fake_meetings.install()
        async with asyncio.timeout(CASE_TIMEOUT_S):
            with analytics_context(worker_context(Trigger.INTEGRATION_TRIGGER)):
                result = await run_case(self._cases[case.written_as])
        return CaseRun(
            case_id=case.id,
            end_state=result.model_dump(),
            text="\n".join(result.told) or f"[told nothing] {result.outcomes}",
        )

    @override
    def score(self, case: Case, run: CaseRun) -> dict[str, float]:
        scores = judge(self._cases[case.written_as], MeetingResult.model_validate(run.end_state))
        return {**scores, "overall": round(sum(scores.values()) / len(scores), 3)}
