"""What a brief must show: the facts no composer's choice, repeat or quiet day may leave out."""

from collections.abc import Mapping

from app.agents.prompts.brief_fact_prompts import MUST_SHOW_DUE_TODAY, MUST_SHOW_FAILED
from app.models.brief_candidate_models import BriefCandidate, CandidateOrigin
from app.models.brief_item_models import ItemState
from app.services.briefing.clock import UserClock

_TODO_ORIGINS = frozenset({CandidateOrigin.TRACKED, CandidateOrigin.OWN_TODO})


def is_must_show(candidate: BriefCandidate, clock: UserClock) -> bool:
    """Say whether it is a failure, or a todo that still waits on the reader and falls due today."""
    if candidate.state is ItemState.FAILED:
        return True
    due = candidate.due_at
    return (
        due is not None
        and candidate.origin in _TODO_ORIGINS
        and candidate.state.needs_you
        and clock.day_of(due) == clock.today
    )


def marked_must_show(
    items: Mapping[int, BriefCandidate], clock: UserClock
) -> dict[int, BriefCandidate]:
    """Return the items with each one the brief must show marked, ids kept."""
    return {
        i: c.model_copy(update={"must_show": True}) if is_must_show(c, clock) else c
        for i, c in items.items()
    }


def must_show_reason(candidate: BriefCandidate) -> str:
    """Say why a must-show item must show, as the composer's line marks it."""
    return MUST_SHOW_FAILED if candidate.state is ItemState.FAILED else MUST_SHOW_DUE_TODAY
