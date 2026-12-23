"""Tasks as candidates: what waits on the user, their own open ones, GAIA's work, what got done."""

from collections.abc import Callable, Sequence
from datetime import datetime

from app.agents.prompts.brief_fact_prompts import (
    PAUSED_BECAUSE,
    STANDING_PAUSED,
    STANDING_TIMED_WAITS,
    STANDING_WAITING_ON_OTHERS,
    STANDING_WAITS,
)
from app.constants.briefing import (
    DUE_TASK_CANDIDATES_LIMIT,
    GAIA_APP_NAME,
    GAIA_SOURCE,
    THREAD_GIST_MAX_CHARS,
    UNDATED_TASK_CANDIDATES_LIMIT,
    BriefAction,
    BriefOutcome,
)
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.task_work import CANVAS_KEY_DETAILS_SECTION, WaitingOn
from app.constants.tasks import TaskFlag, TaskNeed
from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin, OutsideRef
from app.models.brief_item_models import ItemState
from app.models.brief_task_models import BriefTask
from app.models.external_ref_models import ExternalRefSource
from app.services.briefing.candidates.app_names import integration_name
from app.services.briefing.candidates.subjects import subject_key
from app.services.briefing.work import TrackedWork, finished_by
from app.services.canvas_markdown import section_body
from app.utils.general_utils import clip_text


def _source(doc: BriefTask) -> tuple[str, str]:
    """Name where a task came from: a mail thread the inbox desk opened is Gmail's, the rest GAIA's."""
    if doc.ref is not None and doc.ref.source is ExternalRefSource.GMAIL_THREAD:
        return GMAIL_INTEGRATION_ID, integration_name(GMAIL_INTEGRATION_ID)
    return GAIA_SOURCE, GAIA_APP_NAME


def _asked(doc: BriefTask) -> BriefAction:
    """Return what a waiting task asks of the user: a yes, an answer, or a look."""
    if doc.needs is TaskNeed.APPROVAL:
        return BriefAction.APPROVE
    if doc.needs is TaskNeed.QUESTION or TaskFlag.NEEDS_REPLY in doc.flags:
        return BriefAction.REPLY
    return BriefAction.REVIEW


def _retried(_doc: BriefTask) -> BriefAction:
    return BriefAction.RETRY


def _attended(_doc: BriefTask) -> BriefAction:
    return BriefAction.ATTEND


def _grouped(
    docs: Sequence[BriefTask],
    origin: CandidateOrigin,
    state: ItemState,
    *,
    action: Callable[[BriefTask], BriefAction] | None = None,
    outcome: Callable[[BriefTask], BriefOutcome | None] | None = None,
    stands: bool = False,
) -> list[BriefCandidate]:
    """One candidate per subject, counting the tasks it stands for, in first-seen order."""
    by_subject: dict[str, BriefCandidate] = {}
    for doc in docs:
        key = subject_key(doc)
        if key in by_subject:
            by_subject[key].count += 1
            continue
        source, app = _source(doc)
        ref = doc.ref
        by_subject[key] = BriefCandidate(
            origin=origin,
            source=source,
            app=app,
            ref=OutsideRef(integration_id=source, external_id=ref.id)
            if ref is not None and source != GAIA_SOURCE
            else None,
            state=state,
            title=doc.title,
            due_at=doc.due_at,
            todo_id=doc.id,
            action=action(doc) if action is not None else None,
            outcome=outcome(doc) if outcome is not None else None,
            finished_by=finished_by(doc) if doc.completed_at is not None else None,
            standing=standing(doc) if stands else None,
            back_at=back_at(doc) if stands else None,
        )
    return list(by_subject.values())


def waiting_candidates(work: TrackedWork) -> list[BriefCandidate]:
    """Return the tasks waiting on the user, then the ones that failed."""
    tracked = CandidateOrigin.TRACKED
    waiting = _grouped(work.blocked, tracked, ItemState.YOU, action=_asked)
    # Of a task the brief says the question GAIA asked the user, or for a mail thread what its
    # email says (its canvas's Key Details); its body is GAIA's brief to itself, never theirs.
    said = {doc.id: doc.question or thread_gist(doc) for doc in work.blocked}
    asked = [
        c.model_copy(update={"detail": said.get(c.todo_id) if c.todo_id else None}) for c in waiting
    ]
    return asked + _grouped(work.failed, tracked, ItemState.FAILED, action=_retried)


def thread_gist(doc: BriefTask) -> str | None:
    """Return what a mail thread's email says, as its canvas's Key Details hold it; None for any other task."""
    ref = doc.ref
    if ref is None or ref.source is not ExternalRefSource.GMAIL_THREAD:
        return None
    body = section_body(doc.canvas, CANVAS_KEY_DETAILS_SECTION)
    return clip_text(" ".join(body.split()), THREAD_GIST_MAX_CHARS) if body else None


def own_todo_candidates(
    open_own: Sequence[BriefTask], due_before: datetime, work: TrackedWork
) -> list[BriefCandidate]:
    """Return the user's own open tasks due before the cutoff, most overdue first, then their oldest undated ones.

    An undated one is backlog: on their list, never the brief's news. A task a tracked
    candidate already covers, by id or subject, is left to it. Ties keep creation order.
    """
    tracked = [*work.completed, *work.running, *work.blocked, *work.failed]
    tracked_ids = {doc.id for doc in tracked}
    tracked_subjects = {subject_key(doc) for doc in tracked}
    due = sorted(
        (d for d in open_own if d.due_at is not None and d.due_at < due_before),
        key=lambda d: (d.due_at, d.id),
    )[:DUE_TASK_CANDIDATES_LIMIT]
    undated = sorted((d for d in open_own if d.due_at is None), key=lambda d: (d.created_at, d.id))[
        :UNDATED_TASK_CANDIDATES_LIMIT
    ]
    own = [
        d
        for d in [*due, *undated]
        if d.id not in tracked_ids and subject_key(d) not in tracked_subjects
    ]
    return [
        c if c.due_at is not None else c.model_copy(update={"origin": CandidateOrigin.BACKLOG})
        for c in _grouped(own, CandidateOrigin.OWN_TODO, ItemState.YOU, action=_attended)
    ]


def standing(doc: BriefTask) -> str | None:
    """Say where open tracked work stands when it is not simply GAIA working: paused, waiting, unplanned."""
    if doc.pause_reason is not None:
        return STANDING_PAUSED.format(why=PAUSED_BECAUSE[doc.pause_reason])
    if TaskFlag.WAITING_FOR_REPLY in doc.flags:
        return STANDING_WAITING_ON_OTHERS
    return STANDING_WAITS.get(doc.waiting_on) if doc.waiting_on is not None else None


def back_at(doc: BriefTask) -> datetime | None:
    """Return when GAIA comes back to open work whose standing waits on a time; None for any other."""
    timed = (
        doc.waiting_on in STANDING_TIMED_WAITS
        and doc.pause_reason is None
        and TaskFlag.WAITING_FOR_REPLY not in doc.flags
    )
    return doc.next_at if timed else None


def _started(doc: BriefTask) -> BriefOutcome | None:
    """Open work GAIA took up is started; paused or never-planned work is not."""
    if doc.pause_reason is not None or doc.waiting_on is WaitingOn.UNPLANNED:
        return None
    return BriefOutcome.STARTED


def _finished(_doc: BriefTask) -> BriefOutcome:
    return BriefOutcome.FINISHED


def gaia_work_candidates(work: TrackedWork) -> list[BriefCandidate]:
    """Return what was done of GAIA's tracked work since the last brief, then what is still open."""
    tracked = CandidateOrigin.TRACKED
    return _grouped(work.completed, tracked, ItemState.LOOKBACK, outcome=_finished) + _grouped(
        work.running,
        tracked,
        ItemState.GAIA,
        outcome=_started,
        stands=True,
    )


def user_done_candidates(docs: list[BriefTask]) -> list[BriefCandidate]:
    """Return what the user finished themselves, one candidate per subject."""
    return _grouped(docs, CandidateOrigin.USER_DONE, ItemState.LOOKBACK, outcome=_finished)
