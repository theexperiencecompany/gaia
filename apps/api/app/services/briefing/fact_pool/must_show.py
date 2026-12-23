"""What a brief must show: the facts no composer's choice, repeat or quiet day may leave out."""

from collections.abc import Mapping

from app.constants.briefing import BRIEF_MUST_SHOW_LIMIT, BriefAction
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin, MustShowReason
from app.models.brief_item_models import ItemState
from app.models.scout_models import SignalImportance
from app.services.briefing.clock import UserClock

_TODO_ORIGINS = frozenset({CandidateOrigin.TRACKED, CandidateOrigin.OWN_TODO})
_BY_URGENCY: tuple[MustShowReason, ...] = (
    MustShowReason.FAILED,
    MustShowReason.DUE_TODAY,
    MustShowReason.PERSON_WAITING,
    MustShowReason.REAL_PROBLEM,
    MustShowReason.APPROVAL,
)


def must_show_reason(candidate: BriefCandidate, clock: UserClock) -> MustShowReason | None:
    """Return why the brief must show it, or None.

    A failure, and a task waiting on the reader that falls due today, show however often they
    were shown. A reply owed on a mail thread, an important scout row and an approval show while they are news.
    """
    if candidate.state is ItemState.FAILED:
        return MustShowReason.FAILED
    due = candidate.due_at
    if (
        due is not None
        and candidate.origin in _TODO_ORIGINS
        and candidate.state.needs_you
        and clock.day_of(due) == clock.today
    ):
        return MustShowReason.DUE_TODAY
    if not candidate.is_news:
        return None
    if candidate.origin is CandidateOrigin.APPROVAL:
        return MustShowReason.APPROVAL
    if candidate.origin is CandidateOrigin.APP_SIGNAL and (
        candidate.importance is SignalImportance.HIGH
    ):
        return MustShowReason.REAL_PROBLEM
    owes_reply = (
        candidate.origin is CandidateOrigin.TRACKED
        and candidate.source == GMAIL_INTEGRATION_ID
        and candidate.action is BriefAction.REPLY
    )
    return MustShowReason.PERSON_WAITING if owes_reply else None


def marked_must_show(
    items: Mapping[int, BriefCandidate], clock: UserClock
) -> dict[int, BriefCandidate]:
    """Return the items with each one the brief must show marked with why, ids kept.

    No more are marked than one brief can place, the most pressing reason first; the rest stay
    ordinary candidates, so a flood of approvals never makes every composition fail.
    """
    reasons = {i: r for i, c in items.items() if (r := must_show_reason(c, clock)) is not None}
    pressing = sorted(reasons, key=lambda i: _BY_URGENCY.index(reasons[i]))
    kept = set(pressing[:BRIEF_MUST_SHOW_LIMIT])
    return {
        i: c.model_copy(update={"must_show": reasons[i]}) if i in kept else c
        for i, c in items.items()
    }
